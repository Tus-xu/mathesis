"""内部原子工具 ``learning.record_evidence``：记录一条学习证据事件（计划 Task 7）。

设计定位（设计规格 §3.6 / §3.11 R4 / R9）：

- ``kind="internal"``：**只**由编排层在内部调用，绝不进入模型工具目录
  （:meth:`app.agent.tools.base.StudentToolRegistry.all_schemas` 过滤 internal），
  模型看不到、也无法直接触发。
- **单一写入口**：本工具是 ``learning.record_evidence`` 的**唯一**写路径——所有
  证据事件只经 :class:`app.butler.event_bus.LearningEventBus` 的 ``emit`` 落库。
  绝不直接 ``db.add(LearningEvent(...))``、绝不另起第二套事件表或写入协议
  （AGENTS.md §2.4 禁止平行内核；§4.1 明确“LearningEvent 只走唯一 emit 入口”）。
- **原子 + 幂等**：``emit`` 以 ``idempotency_key`` 做幂等（同键只落一条）；本工具
  依据「同一证据」的稳定内容计算幂等键，因此重复提交同一证据不会新增行。写操作在
  独立 :data:`app.models.database.async_session_factory` 会话内完成并提交，不触碰
  请求级会话（R9），失败如实 ``status="failed"``，不伪造完成。

“证据”是什么：一次可回溯的教学/学习信号（例如某步提示等级、某知识点讲解、学生
掌握变化），以 ``payload`` 结构化承载，落 ``learning_events`` 供管家决策消费。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult
from app.butler.event_bus import get_event_bus
from app.models.database import async_session_factory

#: 默认事件类型/来源：学生 Agent 产出的教学证据事件。
_DEFAULT_EVENT_TYPE = "agent_evidence"
_DEFAULT_SOURCE_TYPE = "student_agent"

#: learning_events 列宽上限（见 app/models/learning_event.py）。
_MAX_EVENT_TYPE = 64
_MAX_SOURCE_TYPE = 32
_MAX_SOURCE_ID = 64


def _parse_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _canonical_payload(payload: dict[str, Any]) -> str:
    """把 payload 归一为稳定字符串（用于幂等键，保证“同一证据”键稳定）。"""
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


class LearningRecordEvidenceArgs(BaseModel):
    """``learning.record_evidence`` 输入。

    ``event_type`` / ``source_type`` 描述证据种类与来源；``payload`` 结构化承载证据
    内容；``client_msg_id`` 是当前用户回合 id（由服务端注入，不臆造），与
    ``evidence_key`` 一起参与幂等键，使同一回合的重复提交命中同一键。
    """

    model_config = ConfigDict(extra="forbid")

    event_type: str = Field(
        default=_DEFAULT_EVENT_TYPE,
        min_length=1,
        max_length=_MAX_EVENT_TYPE,
        description="证据事件类型（如 agent_evidence）",
    )
    source_type: str = Field(
        default=_DEFAULT_SOURCE_TYPE,
        min_length=1,
        max_length=_MAX_SOURCE_TYPE,
        description="证据来源（如 student_agent / chat / practice）",
    )
    source_id: str | None = Field(
        default=None, max_length=_MAX_SOURCE_ID, description="源记录 id（软引用）"
    )
    payload: dict[str, Any] = Field(default_factory=dict, description="结构化证据内容")
    evidence_key: str | None = Field(
        default=None, max_length=128, description="证据稳定标识（同证据去重）"
    )
    client_msg_id: str | None = Field(
        default=None, max_length=128, description="当前用户回合 id（服务端注入，参与幂等）"
    )


def build_evidence_idempotency_key(ctx: ActorContext, args: LearningRecordEvidenceArgs) -> str:
    """计算证据事件的幂等键（稳定、内容敏感）。

    key = sha256(conversation_id | event_type | source_type | source_id | evidence_key |
    client_msg_id | canonical(payload))。同一证据 → 同一键；内容不同 → 不同键。
    """
    raw = "|".join(
        (
            str(ctx.conversation_id or ""),
            str(args.event_type or ""),
            str(args.source_type or ""),
            str(args.source_id or ""),
            str(args.evidence_key or ""),
            str(args.client_msg_id or ""),
            _canonical_payload(args.payload or {}),
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class LearningRecordEvidence:
    """记录一条学习证据事件（internal；仅经 LearningEventBus.emit 单一入口写）。"""

    name = "learning.record_evidence"
    kind = "internal"
    requires_confirmation = False
    description = "记录一条结构化学习证据事件（内部原子事件，仅供编排层内部调用）。"
    input_schema = LearningRecordEvidenceArgs

    async def run(
        self,
        ctx: ActorContext,
        args: BaseModel,
        db: AsyncSession,  # noqa: ARG002 - internal 用独立会话
    ) -> ToolResult:
        # 1) 参数校验（开库前完成，非法输入不出库即失败）
        if not isinstance(args, LearningRecordEvidenceArgs):
            args = LearningRecordEvidenceArgs.model_validate(args)

        event_type = (args.event_type or "").strip()
        source_type = (args.source_type or "").strip()
        if not event_type:
            return ToolResult(status="failed", error="missing_event_type")
        if not source_type:
            return ToolResult(status="failed", error="missing_source_type")

        user_uuid = _parse_uuid(ctx.user_id)
        if user_uuid is None:
            return ToolResult(status="failed", error="invalid_user_id")

        idempotency_key = build_evidence_idempotency_key(ctx, args)

        # 2) 独立会话内统一经 event_bus.emit 落库并提交（单一写入口，绝不直接建表行）
        try:
            async with async_session_factory() as session:
                event = await get_event_bus().emit(
                    session,
                    user_id=user_uuid,
                    event_type=event_type,
                    source_type=source_type,
                    source_id=args.source_id,
                    payload=args.payload,
                    idempotency_key=idempotency_key,
                )
                if event is None:
                    # 命中幂等键：同一证据已存在，不新增（不重复 commit）
                    return ToolResult(
                        status="completed",
                        data={
                            "deduped": True,
                            "event_type": event_type,
                            "idempotency_key": idempotency_key,
                        },
                    )
                await session.commit()
                return ToolResult(
                    status="completed",
                    data={
                        "deduped": False,
                        "event_id": str(event.id),
                        "event_type": event_type,
                        "idempotency_key": idempotency_key,
                    },
                    object_ref={"event_id": str(event.id)},
                )
        except Exception as exc:  # noqa: BLE001 - 写失败如实报告，绝不假成功
            err = f"record_evidence_failed: {type(exc).__name__}: {exc}"[:200]
            return ToolResult(status="failed", error=err)


__all__ = [
    "LearningRecordEvidence",
    "LearningRecordEvidenceArgs",
    "build_evidence_idempotency_key",
]
