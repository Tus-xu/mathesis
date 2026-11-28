"""只读工具 ``problem.inspect``：读取当前题目（计划 Task 5）。

薄适配器：**复用**引导式解题已落库的 :class:`app.models.tutor_session.TutorSession`
（``question_text`` 与 ``plan["image_file_ids"]`` 由 socratic 读题/附件 OCR 解析写回），
不新建第二套读题内核（AGENTS.md §2.4）。

隔离（AGENTS.md §20）：只允许读取 ``user_id == ctx.user_id`` 的题目；跨用户 ``problem_id``
返回 ``found=False``，**不回显任何题干/图片**（不泄露存在性）。

``revision`` 为派生值（设计 §3.11 R7）：TutorSession 用 ``(updated_at, current_step)``，
不是新列。
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult
from app.models.tutor_session import TutorSession


def _empty_payload() -> dict[str, object]:
    return {"found": False, "problem_text": "", "image_ids": [], "revision": None}


def _parse_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _revision_of(session: TutorSession) -> str | None:
    """派生 revision：``updated_at`` 与 ``current_step`` 的组合（R7，不加列）。"""
    updated = getattr(session, "updated_at", None)
    step = getattr(session, "current_step", None)
    if updated is None and step is None:
        return None
    updated_str = updated.isoformat() if updated is not None else ""
    return f"{updated_str}#{step if step is not None else ''}"


def _image_ids_of(session: TutorSession) -> list[str]:
    """从 socratic 已写回的 ``plan["image_file_ids"]`` 取题图 id。"""
    plan = getattr(session, "plan", None)
    if not isinstance(plan, dict):
        return []
    raw = plan.get("image_file_ids")
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw if x]


class ProblemInspectArgs(BaseModel):
    """题目读取参数：``problem_id`` = TutorSession id；缺省取会话内当前活跃题目。"""

    problem_id: str | None = None


class ProblemInspect:
    """读取当前题目的题干、题图与版本（只读、按 user 隔离）。"""

    name = "problem.inspect"
    kind = "read"
    requires_confirmation = False
    description = "读取当前题目的题干、题图与版本（只读）。"
    input_schema = ProblemInspectArgs

    async def run(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession
    ) -> ToolResult:
        session = await self._resolve_session(ctx, args, db)
        if session is None:
            return ToolResult(status="completed", data=_empty_payload())
        return ToolResult(
            status="completed",
            data={
                "found": True,
                "problem_text": session.question_text or "",
                "image_ids": _image_ids_of(session),
                "revision": _revision_of(session),
                "problem_id": str(session.id),
            },
        )

    async def _resolve_session(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession
    ) -> TutorSession | None:
        user_id = _parse_uuid(ctx.user_id)
        if user_id is None:
            return None

        problem_id = getattr(args, "problem_id", None)
        stmt = select(TutorSession).where(
            TutorSession.user_id == user_id,
            TutorSession.deleted_at.is_(None),
        )

        if problem_id:
            target = _parse_uuid(problem_id)
            if target is None:
                return None
            stmt = stmt.where(TutorSession.id == target)
            result = await db.execute(stmt)
            return result.scalar_one_or_none()

        conversation_id = _parse_uuid(ctx.conversation_id)
        if conversation_id is None:
            return None
        stmt = (
            stmt.where(
                TutorSession.conversation_id == conversation_id,
                TutorSession.status == "active",
            )
            .order_by(TutorSession.updated_at.desc())
            .limit(1)
        )
        result = await db.execute(stmt)
        return result.scalars().first()


__all__ = ["ProblemInspect", "ProblemInspectArgs"]
