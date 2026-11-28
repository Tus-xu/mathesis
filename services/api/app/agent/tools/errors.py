"""写工具 ``error.save``：保存错题到错题本（计划 Task 6 / 设计 §3.4 §3.6 §3.11）。

职责单一：把“学生同意保存的错题”写入既有错题本，**复用** :func:`app.gateway.
student_router._upsert_error_record`（同用户同题干去重 upsert），绝不复制 SQL、
不新建第二套错题本内核（AGENTS.md §2.4 禁止平行内核）。

写正确性（设计 R4 / R9）：

- **确认门**：``kind="write"``，模型或编排层不得在未获用户确认时写库。未确认调用
  返回 ``ToolResult(status="pending", cards=[确认卡])``，**不触碰数据库**；确认卡携带
  真实预览数据（题干/错因/知识点）与可点击动作，不是死卡。
- **DB 级幂等**：已确认时用独立 :data:`app.models.database.async_session_factory`
  会话，先 :meth:`app.agent.ledger.ToolInvocationRepo.claim` 占位，再写，再
  ``complete``，最后提交；同一 ``(conversation_id, user_client_msg_id, tool, target)``
  重放命中既有回执、**不再写库**（R4：幂等键不含 args，模型改写参数也穿透不了）。
- **独立 session**：写操作全程使用独立会话，绝不触碰请求级 ``db``（R9），避免污染
  请求事务或断连时半写；写与账本处于同一事务，异常一律回滚并如实 ``status="failed"``。
- **如实回执**：成功返回真实 ``error_id``；失败如实报错，不伪造完成。

注意：``ActorContext`` 不携带 ``user_client_msg_id``（服务端请求上下文），本工具经
``args.client_msg_id`` 接收它用于幂等键；该字段由编排层从服务端请求注入，不由模型臆造。
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext, FocusRef
from app.agent.ledger import ToolInvocationRepo
from app.agent.tools.base import ToolResult
from app.models.agent_run import ToolInvocation
from app.models.database import async_session_factory

# 错因五枚举 / 收录渠道三枚举（与服务端错题本 SSOT 保持一致；此处仅做写入前校验，
# 真实权威定义仍在 app.gateway.student_router，运行期按需 import）。
_VALID_ERROR_TYPES = frozenset({"concept", "formula", "calculation", "logic", "reading"})
_VALID_SOURCE_CHANNELS = frozenset({"manual_photo", "auto_judge", "chat_command"})


def _parse_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


class ErrorSaveArgs(BaseModel):
    """``error.save`` 输入。

    ``client_msg_id`` 是当前用户回合 id（服务端注入），用于 DB 幂等键；``problem_id``
    可选，作为幂等 ``target``（来自 ``FocusRef``）——同一题的重放得到同一键。
    """

    confirmed: bool = Field(default=False, description="用户是否已明确确认保存")
    question_text: str = Field(min_length=1, max_length=4000, description="错题题干")
    answer_text: str | None = Field(default=None, max_length=1000, description="学生作答/正解")
    error_type: str | None = Field(
        default=None, description="错因：concept/formula/calculation/logic/reading"
    )
    kp_code: str | None = Field(default=None, max_length=30, description="知识点编码")
    note: str | None = Field(default=None, max_length=1000, description="学生备注")
    source_channel: str = Field(default="chat_command", description="收录渠道")
    origin: str = Field(default="student_agent", max_length=24, description="来源细分")
    client_msg_id: str = Field(
        min_length=1, max_length=128, description="当前用户回合 id（服务端注入，用于幂等）"
    )
    problem_id: str | None = Field(default=None, description="聚焦题目 id（幂等 target）")


class ErrorSave:
    """保存错题（写工具，需确认 + DB 幂等）。"""

    name = "error.save"
    kind = "write"
    requires_confirmation = True
    description = "把学生同意保存的错题写入错题本（需用户确认；同题仅一条活动记录）。"
    input_schema = ErrorSaveArgs

    async def run(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession  # noqa: ARG002 - 写用独立会话
    ) -> ToolResult:
        # 1) 参数校验（在开库前完成，绝大多数非法输入不出库即失败）
        question_text = str(getattr(args, "question_text", "") or "").strip()
        if not question_text:
            return ToolResult(status="failed", error="empty_question_text")

        error_type = getattr(args, "error_type", None)
        if error_type is not None and error_type not in _VALID_ERROR_TYPES:
            return ToolResult(status="failed", error=f"invalid_error_type: {error_type}")

        source_channel = str(getattr(args, "source_channel", "chat_command") or "chat_command")
        if source_channel not in _VALID_SOURCE_CHANNELS:
            return ToolResult(status="failed", error=f"invalid_source_channel: {source_channel}")

        user_uuid = _parse_uuid(ctx.user_id)
        if user_uuid is None:
            return ToolResult(status="failed", error="invalid_user_id")

        client_msg_id = str(getattr(args, "client_msg_id", "") or "").strip()
        if not client_msg_id:
            return ToolResult(status="failed", error="missing_client_msg_id")

        # 2) 未确认：返回 pending + 确认卡，绝不触库
        if getattr(args, "confirmed", False) is not True:
            return ToolResult(
                status="pending",
                data={
                    "requires_confirmation": True,
                    "preview": {
                        "question_text": question_text,
                        "error_type": error_type,
                        "kp_code": getattr(args, "kp_code", None),
                    },
                },
                cards=[_confirm_card(args, question_text=question_text)],
            )

        # 3) 已确认：独立 session 内 claim → 写入 → complete → commit（同事务）
        problem_id = getattr(args, "problem_id", None)
        target_ref = (
            FocusRef(kind="problem", id=str(problem_id)) if problem_id else None
        )
        conversation_uuid = _parse_uuid(ctx.conversation_id)

        async with async_session_factory() as session:
            try:
                row, is_new = await ToolInvocationRepo.claim(
                    session,
                    user_id=user_uuid,
                    conversation_id=ctx.conversation_id,
                    user_client_msg_id=client_msg_id,
                    tool=self.name,
                    target_ref=target_ref,
                    args=_args_payload(args),
                )
                if not is_new:
                    # 命中既有回执：不重复写库，按账本终态回放（R4 / I4）
                    return _replay_result(row)

                # 复用现有错题本 upsert（不复制 SQL）
                from app.gateway.student_router import _upsert_error_record

                record, created = await _upsert_error_record(
                    session,
                    user_uuid,
                    question_text=question_text,
                    answer_text=getattr(args, "answer_text", None),
                    source_channel=source_channel,
                    error_type=error_type,
                    kp_code=getattr(args, "kp_code", None),
                    conversation_id=conversation_uuid,
                    message_id=None,
                    origin=getattr(args, "origin", None),
                    note=getattr(args, "note", None),
                )
                await ToolInvocationRepo.complete(
                    session,
                    row,
                    status="completed",
                    result_ref={"error_id": str(record.id), "created": created},
                )
                await session.commit()
                return ToolResult(
                    status="completed",
                    data={"error_id": str(record.id), "created": bool(created)},
                    object_ref={"error_id": str(record.id)},
                )
            except Exception as exc:  # noqa: BLE001 - 写失败必须如实报告，绝不假成功
                await session.rollback()
                return ToolResult(status="failed", error=_short(exc))


def _confirm_card(args: BaseModel, *, question_text: str) -> dict[str, Any]:
    """构造可点击的保存确认卡（携带真实预览数据与动作）。"""
    return {
        "card_type": "error_save_confirm",
        "kind": "error_save",
        "question_text": question_text,
        "error_type": getattr(args, "error_type", None),
        "kp_code": getattr(args, "kp_code", None),
        "actions": [
            {"action": "error_save.confirm", "label": "保存到错题本", "style": "primary"},
            {"action": "error_save.cancel", "label": "先不保存", "style": "ghost"},
        ],
    }


def _replay_result(row: ToolInvocation) -> ToolResult:
    """把既有账本行映射为回执（不重新执行写）。"""
    status = {"completed": "completed", "failed": "failed"}.get(row.status, "unknown")
    return ToolResult(status=status, data={"replayed": True})


def _args_payload(args: BaseModel) -> dict[str, Any]:
    if isinstance(args, BaseModel):
        return args.model_dump()
    return dict(args)  # pragma: no cover - 协议保证为 BaseModel


def _short(exc: Exception) -> str:
    return f"error_save_failed: {type(exc).__name__}: {exc}"[:200]


__all__ = ["ErrorSave", "ErrorSaveArgs"]
