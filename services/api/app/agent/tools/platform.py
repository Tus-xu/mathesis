"""工具 ``platform.open_page``：平台页面直达（错题本/练题中心/学情报告等）。

复用 ``app.services.platform_context`` 的本地平台地图（与旧 precheck / 现有
butler 同一数据源），只把命中的页面翻译为前端可执行的 ``action(open_page)``。
不新增第二套路由表（AGENTS.md §2.4）。
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult
from app.services.platform_context import match_platform_item, match_practice_intent


class PlatformOpenPageArgs(BaseModel):
    """页面跳转参数：用户原话或平台页面名。"""

    query: str | None = Field(default=None, max_length=200)
    page: str | None = Field(default=None, max_length=64)


class PlatformOpenPage:
    """把“打开错题本/练题中心/学情报告”翻译为真实 open_page 动作（只读）。"""

    name = "platform.open_page"
    kind = "read"
    requires_confirmation = False
    description = "打开平台页面（错题本、练题中心、学情报告、知识图谱、任务中心等），返回可执行的页面跳转动作。"
    input_schema = PlatformOpenPageArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: AsyncSession) -> ToolResult:
        text = str(getattr(args, "query", None) or getattr(args, "page", None) or "").strip()
        if not text:
            return ToolResult(status="failed", error="empty_page_query")
        # 模型可能只传页面名（如 page="错题本"）；平台地图要求“动作词+页面名”，
        # 因此对纯页面名补一个“打开”再匹配，避免第一次工具调用无谓失败。
        item = (
            match_platform_item(text)
            or match_platform_item(f"打开{text}")
            or match_practice_intent(text)
            or match_practice_intent(f"打开{text}")
        )
        if not item:
            return ToolResult(
                status="completed",
                data={"found": False, "reason": "page_not_matched"},
            )
        action = {
            "kind": "open_page",
            "to": item.get("to", ""),
            "label": item.get("name", ""),
            "params": item.get("params", ""),
        }
        return ToolResult(
            status="completed",
            data={"found": True, "key": item.get("key"), "to": action["to"]},
            actions=[action],
        )


__all__ = ["PlatformOpenPage", "PlatformOpenPageArgs"]
