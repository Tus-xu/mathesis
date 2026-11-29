"""委托工具 ``tutor.start`` / ``tutor.continue``：委托 socratic 轮次处理（计划 Task 8）。

设计定位（设计规格 §3.8 / §3.11 R9）：

- **不重写 9989 行教学内核**：本工具是薄委托层，调用既有
  :class:`app.skills.socratic_solver.main.SocraticSolverExecutor` 的轮次入口
  （``run(params, ctx)``），保留其 ``TutorSession`` 状态机与域内事务。
- **只做事件转交，不二次发包**：把 socratic 产出的 ``card`` / ``figure`` /
  ``action`` / ``status`` 事件原样收集进 :attr:`ToolResult.cards`，交给编排层
  统一 yield；**丢弃** ``_result_meta``（内部元信息）与 ``token``（正文由模型
  回合统一生成），**不 yield** ``meta`` / ``done``，**不**重复落 envelope
  （meta/done/envelope 由网关主链路统一负责，见 R2）。
- **用请求会话复现今日行为**（R9）：``tutor.continue`` 委托 socratic 时沿用调用方
  传入的请求级 ``db``，不额外提交、不改事务边界，与今日 socratic 直连保持一致。
- **类型化回执**：返回 ``ToolResult(cards=[...], data={"tutor_session_id", "focus"})``，
  ``tutor_session_id`` 优先取 socratic 生成的 ``socratic_start`` 卡（新题）或入参
  透传（继续），``focus`` 为聚焦的 ``TutorSession`` 坐标（R7 派生定位，不是新列）。
- **失败如实报告**：socratic 抛错时返回 ``status="failed"``，不向上抛、不伪造完成。

复用而非平行内核：socratic executor 从 :func:`app.skills.registry.get_skill_registry`
取得（与主链路同一实例，保留其后台求解任务状态）；找不到时才新建实例兜底。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext, FocusRef
from app.agent.tools.base import ToolResult
from app.skills.base import SkillContext

#: 允许转交给编排层的 socratic 事件类型（R2：卡片/图形/动作/状态）。
_FORWARD_EVENT_TYPES = frozenset({"card", "figure", "action", "status"})

#: 非卡片字段：socratic_start 卡携带会话 id，用于“新题”场景回填 tutor_session_id。
_SESSION_CARD_TYPE = "socratic_start"


def _get_socratic_executor() -> Any:
    """取得 socratic executor（复用注册表单例；无则新建兜底）。

    延迟 import 9989 行的 socratic 主模块，避免工具目录 import 期成本；也作为
    测试注入 fake socratic 的接缝（monkeypatch 本函数）。
    """
    from app.skills.registry import get_skill_registry
    from app.skills.socratic_solver.main import SocraticSolverExecutor

    executor = get_skill_registry().get("socratic_solver")
    if executor is None:
        executor = SocraticSolverExecutor()
    return executor


def _build_skill_context(ctx: ActorContext, db: AsyncSession) -> SkillContext:
    """由 :class:`ActorContext` + 请求会话组装 socratic 所需的 :class:`SkillContext`。

    与网关主链路一致：注入 llm / rag / memory / context_assembler 单例，且
    ``db`` 为请求级会话（R9：tutor 委托沿用请求会话，复现今日行为）。
    """
    from app.kernel.context import get_context_assembler
    from app.kernel.memory import get_memory_manager
    from app.kernel.rag import get_rag_pipeline
    from app.providers.router import get_model_router

    return SkillContext(
        user_id=ctx.user_id,
        user_role=ctx.role,
        conversation_id=ctx.conversation_id,
        request_id=ctx.trace_id,
        db=db,
        llm=get_model_router(),
        rag=get_rag_pipeline(),
        memory=get_memory_manager(),
        context_assembler=get_context_assembler(),
    )


async def _delegate(
    params: dict[str, Any],
    ctx: ActorContext,
    db: AsyncSession,
    *,
    tutor_session_id: str | None = None,
) -> ToolResult:
    """核心委托：跑一轮 socratic，收集可转交事件，返回类型化回执。

    Args:
        params: 透传给 socratic ``run`` 的参数（question / tutor_action / ...）。
        ctx: 回合身份上下文。
        db: 请求级会话（R9）。
        tutor_session_id: 调用方已知的会话 id（continue 场景透传）；缺省时尝试从
            ``socratic_start`` 卡回填（start 场景）。
    """
    skill_ctx = _build_skill_context(ctx, db)
    executor = _get_socratic_executor()

    cards: list[dict[str, Any]] = []
    resolved_session_id = tutor_session_id
    try:
        stream: AsyncIterator[dict[str, Any]] = executor.run(params, skill_ctx)
        async for event in stream:
            if not isinstance(event, dict):
                continue
            event_type = event.get("type")
            if event_type not in _FORWARD_EVENT_TYPES:
                # 丢弃 _result_meta / token / meta / done 等：只转交 UI 事件。
                continue
            cards.append(event)
            if resolved_session_id is None and event_type == "card":
                data = event.get("data")
                if isinstance(data, dict):
                    sid = data.get("session_id")
                    if sid and data.get("card_type") == _SESSION_CARD_TYPE:
                        resolved_session_id = str(sid)
    except Exception as exc:  # noqa: BLE001 - 委托失败如实报告，绝不假成功
        return ToolResult(
            status="failed",
            error=f"tutor_delegate_failed: {type(exc).__name__}: {exc}"[:200],
            cards=cards,
        )

    focus = (
        FocusRef(kind="tutor_session", id=resolved_session_id)
        if resolved_session_id
        else None
    )
    return ToolResult(
        status="completed",
        cards=cards,
        data={
            "tutor_session_id": resolved_session_id,
            "focus": focus.model_dump() if focus is not None else None,
        },
    )


class TutorStartArgs(BaseModel):
    """``tutor.start`` 输入：新题入口。"""

    question: str = Field(min_length=1, max_length=4000, description="题目文本或学生消息")
    image_file_ids: list[str] = Field(default_factory=list, description="题图 file id 列表")
    attachment_context: str | None = Field(
        default=None, max_length=4000, description="附件 OCR 文本（如有）"
    )
    client_msg_id: str | None = Field(
        default=None, max_length=128, description="当前用户回合 id（服务端注入，学情幂等键）"
    )
    thinking: bool = Field(default=False, description="是否开启深度思考模式")


class TutorStart:
    """开始引导式解题（委托 socratic；返回教学卡片/图形/动作/状态事件）。"""

    name = "tutor.start"
    kind = "read"
    requires_confirmation = False
    description = "开始引导式解题：把一道新题交给 socratic 教学状态机，返回教学卡片与图形。"
    input_schema = TutorStartArgs

    async def run(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession
    ) -> ToolResult:
        question = str(getattr(args, "question", "") or "").strip()
        if not question:
            return ToolResult(status="failed", error="empty_question")

        params: dict[str, Any] = {
            "question": question,
            "thinking": bool(getattr(args, "thinking", False)),
        }
        image_file_ids = list(getattr(args, "image_file_ids", None) or [])
        if image_file_ids:
            params["image_file_ids"] = image_file_ids
        attachment_context = getattr(args, "attachment_context", None)
        if attachment_context:
            params["attachment_context"] = str(attachment_context)
        client_msg_id = getattr(args, "client_msg_id", None)
        if client_msg_id:
            params["client_msg_id"] = str(client_msg_id)

        return await _delegate(params, ctx, db)


class TutorContinueArgs(BaseModel):
    """``tutor.continue`` 输入：继续既有引导（学生作答 / 要提示 / 要答案 / 交互回传等）。"""

    tutor_session_id: str = Field(
        min_length=1, max_length=64, description="继续的 TutorSession id"
    )
    tutor_action: str = Field(
        default="attempt",
        description="教学动作：attempt/hint/answer/interact/transfer/...（透传 socratic）",
    )
    tutor_step_no: int | None = Field(default=None, description="目标步骤号（可选）")
    question: str | None = Field(
        default=None, max_length=4000, description="本轮学生消息（可选）"
    )
    tutor_interaction: dict[str, Any] | None = Field(
        default=None, description="交互卡回传（interaction_id/form/payload，可选）"
    )
    attachment_context: str | None = Field(
        default=None, max_length=4000, description="附件 OCR 文本（如有）"
    )
    image_file_ids: list[str] = Field(default_factory=list, description="题图 file id 列表")
    client_msg_id: str | None = Field(
        default=None, max_length=128, description="当前用户回合 id（服务端注入，学情幂等键）"
    )


class TutorContinue:
    """继续引导式解题（委托 socratic；返回教学卡片/图形/动作/状态事件）。"""

    name = "tutor.continue"
    kind = "read"
    requires_confirmation = False
    description = "继续既有引导式解题会话：把学生作答/提示/答案等动作交给 socratic 状态机处理。"
    input_schema = TutorContinueArgs

    async def run(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession
    ) -> ToolResult:
        tutor_session_id = str(getattr(args, "tutor_session_id", "") or "").strip()
        if not tutor_session_id:
            return ToolResult(status="failed", error="missing_tutor_session_id")

        params: dict[str, Any] = {
            "tutor_session_id": tutor_session_id,
            "tutor_action": str(getattr(args, "tutor_action", "attempt") or "attempt"),
        }
        question = getattr(args, "question", None)
        if question is not None:
            params["question"] = str(question)
        tutor_step_no = getattr(args, "tutor_step_no", None)
        if tutor_step_no is not None:
            params["tutor_step_no"] = int(tutor_step_no)
        tutor_interaction = getattr(args, "tutor_interaction", None)
        if tutor_interaction:
            params["tutor_interaction"] = tutor_interaction
        image_file_ids = list(getattr(args, "image_file_ids", None) or [])
        if image_file_ids:
            params["image_file_ids"] = image_file_ids
        attachment_context = getattr(args, "attachment_context", None)
        if attachment_context:
            params["attachment_context"] = str(attachment_context)
        client_msg_id = getattr(args, "client_msg_id", None)
        if client_msg_id:
            params["client_msg_id"] = str(client_msg_id)

        return await _delegate(
            params, ctx, db, tutor_session_id=tutor_session_id
        )


__all__ = [
    "TutorContinue",
    "TutorContinueArgs",
    "TutorStart",
    "TutorStartArgs",
]
