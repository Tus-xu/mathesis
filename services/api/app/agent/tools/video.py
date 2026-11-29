"""工具 ``video.recommend``：对话内 B 站讲解视频推荐。

复用既有 ``ChatSkill._video_recommend_events``（真实 bilibili 数据源 + 产卡 +
空结果降级），只转交 card 事件；不复制检索逻辑。
"""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult


class VideoRecommendArgs(BaseModel):
    """视频推荐参数：检索关键词/用户原话。"""

    query: str = Field(min_length=1, max_length=200)


def _get_chat_skill() -> object | None:
    from app.skills.registry import get_skill_registry

    return get_skill_registry().get("chat")


class VideoRecommend:
    """按当前问题检索真实 B 站讲解视频并返回视频卡片（只读）。"""

    name = "video.recommend"
    kind = "read"
    requires_confirmation = False
    description = "根据学生的问题检索真实 B 站讲解视频，返回视频推荐卡片。"
    input_schema = VideoRecommendArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: AsyncSession) -> ToolResult:
        query = str(getattr(args, "query", "") or "").strip()
        if not query:
            return ToolResult(status="failed", error="empty_query")
        skill = _get_chat_skill()
        if skill is None:
            return ToolResult(status="failed", error="video_service_unavailable")

        cards: list[dict] = []
        try:
            async for event in skill._video_recommend_events(query, []):  # type: ignore[attr-defined]
                if isinstance(event, dict) and event.get("type") == "card":
                    cards.append(event)
        except Exception as exc:  # noqa: BLE001 - 外部视频源失败如实降级
            return ToolResult(
                status="completed",
                data={"available": False, "reason": f"{type(exc).__name__}: {exc}"[:160]},
            )
        if not cards:
            return ToolResult(status="completed", data={"available": False, "items": 0})
        return ToolResult(
            status="completed", data={"available": True, "items": len(cards)}, cards=cards
        )


__all__ = ["VideoRecommend", "VideoRecommendArgs"]
