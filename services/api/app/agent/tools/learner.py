"""只读工具 ``learner.get_profile``：学生学情快照（计划 Task 5）。

薄适配器：**复用** :mod:`app.services.learning_profile` 的学情聚合（mastery / 错题 /
打卡 / 画像薄弱 等），不新建第二套学情内核（AGENTS.md §2.4 禁止平行内核）。

返回类型化 :class:`ToolResult`：``data`` 为学情快照，无数据时显式 ``available=False``，
不得用空 dict 冒充“查到了”。
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult
from app.services.learning_profile import get_learning_profile_service


class LearnerGetProfileArgs(BaseModel):
    """学情查询参数：可选回看窗口（天）。"""

    days: int | None = Field(default=None, ge=1, le=90)


class LearnerGetProfile:
    """读取当前学生学情快照（只读，身份取自 ctx）。"""

    name = "learner.get_profile"
    kind = "read"
    requires_confirmation = False
    description = "读取当前学生的学情快照（掌握度、薄弱点、错题统计、打卡等）。"
    input_schema = LearnerGetProfileArgs

    async def run(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession
    ) -> ToolResult:
        days = getattr(args, "days", None)
        kwargs: dict = {}
        if days is not None:
            kwargs["days"] = int(days)
        card = await get_learning_profile_service().build_profile_card(
            db, ctx.user_id, role="student", **kwargs
        )
        if not card:
            return ToolResult(status="completed", data={"available": False})
        return ToolResult(status="completed", data={"available": True, **card})


__all__ = ["LearnerGetProfile", "LearnerGetProfileArgs"]
