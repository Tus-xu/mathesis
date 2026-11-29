"""只读工具 ``practice.generate_variant``：生成同类型变式练习题（委托 smart_quiz）。

复用既有 :class:`app.skills.smart_quiz.main.SmartQuizExecutor`（变式链 + 质检闸 +
题库兜底 + 真实题卡），只做事件转交，不另写题库/生成器（AGENTS.md §2.4）。

- 只读预览：本工具不落库（不生成 QuizSet/Submission），正式写库的 `practice.create_variant`
  留待后续；先把「出一道变式」真实能力接上。
- 转交 ``card`` / ``action`` / ``figure`` / ``status`` 事件，丢弃 ``token/meta/done/
  _result_meta``；题卡由既有前端 QuizSetCard 渲染。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult
from app.agent.tools.tutor import _build_skill_context

_FORWARD_EVENT_TYPES = frozenset({"card", "action", "figure", "status"})


class PracticeGenerateVariantArgs(BaseModel):
    """变式出题参数：可选原题文本、数量、难度。"""

    source: str | None = Field(default=None, max_length=4000)
    count: int = Field(default=1, ge=1, le=5)
    difficulty: str | None = Field(default=None, max_length=16)


def _get_smart_quiz_executor() -> Any:
    from app.skills.registry import get_skill_registry
    from app.skills.smart_quiz.main import SmartQuizExecutor

    executor = get_skill_registry().get("smart_quiz")
    if executor is None:
        executor = SmartQuizExecutor()
    return executor


class PracticeGenerateVariant:
    """根据当前/指定题目生成同类型变式题（只读预览）。"""

    name = "practice.generate_variant"
    kind = "read"
    requires_confirmation = False
    description = "根据当前题目或给定题干，生成同类型的变式练习题（只读预览，不写库）。"
    input_schema = PracticeGenerateVariantArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: AsyncSession) -> ToolResult:
        source = str(getattr(args, "source", None) or "").strip()
        count = int(getattr(args, "count", 1) or 1)
        question = (
            f"举一反三，出一道同类型变式题：{source}"
            if source
            else "举一反三，再来一道同类型的变式题"
        )
        params: dict[str, Any] = {"question": question, "count": count}
        difficulty = getattr(args, "difficulty", None)
        if difficulty:
            params["difficulty"] = str(difficulty)

        skill_ctx = _build_skill_context(ctx, db)
        executor = _get_smart_quiz_executor()
        cards: list[dict[str, Any]] = []
        try:
            stream: AsyncIterator[dict[str, Any]] = executor.run(params, skill_ctx)
            async for event in stream:
                if not isinstance(event, dict):
                    continue
                if event.get("type") in _FORWARD_EVENT_TYPES:
                    cards.append(event)
        except Exception as exc:  # noqa: BLE001 - 委托失败如实报告，不伪造题
            return ToolResult(
                status="failed",
                error=f"variant_generate_failed: {type(exc).__name__}: {exc}"[:200],
                cards=cards,
            )

        quiz_cards = [c for c in cards if (c.get("data") or {}).get("card_type") == "quiz_set"]
        if not quiz_cards:
            return ToolResult(
                status="failed",
                error="variant_unavailable",
                cards=cards,
                data={"reason": "no_quiz_card"},
            )
        return ToolResult(status="completed", cards=cards, data={"count": len(quiz_cards)})


__all__ = ["PracticeGenerateVariant", "PracticeGenerateVariantArgs"]
