"""只读工具 ``knowledge.prerequisites``：知识点前置图谱查询。

复用 :mod:`app.services.kp_graph`（approved 先修边 + 分层前置 + 掌握度），
不新建第二套图谱内核（AGENTS.md §2.4）。返回类型化结果；查不到知识点或
图谱无数据时如实 ``failed``/``empty``，不得编造前置关系。
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult
from app.models.knowledge_point import KnowledgePoint
from app.services import kp_graph


class KnowledgePrerequisitesArgs(BaseModel):
    """图谱查询参数：给定知识点 code 或 topic 名称（二者至少一个）。"""

    kp_code: str | None = Field(default=None, max_length=32)
    topic: str | None = Field(default=None, max_length=64)
    depth: int = Field(default=3, ge=1, le=4)


class KnowledgePrerequisites:
    """查询某知识点的前置知识链与学生掌握度（只读）。"""

    name = "knowledge.prerequisites"
    kind = "read"
    requires_confirmation = False
    description = "查询知识图谱中某知识点的前置知识链（先修关系）及当前学生在该链上的掌握度。"
    input_schema = KnowledgePrerequisitesArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: AsyncSession) -> ToolResult:
        code = getattr(args, "kp_code", None)
        topic = getattr(args, "topic", None)
        depth = int(getattr(args, "depth", 3) or 3)

        stmt = select(KnowledgePoint.code, KnowledgePoint.name)
        if code:
            stmt = stmt.where(KnowledgePoint.code == code)
        elif topic:
            like = f"%{topic}%"
            stmt = stmt.where(or_(KnowledgePoint.name.ilike(like), KnowledgePoint.code.ilike(like)))
        else:
            return ToolResult(status="failed", error="missing_kp_code_or_topic")
        row = (await db.execute(stmt.limit(1))).first()
        if row is None:
            return ToolResult(
                status="completed",
                data={"found": False, "reason": "knowledge_point_not_found"},
            )
        kp_code, kp_name = row[0], row[1]

        try:
            layers = await kp_graph.prereq_layers(db, kp_code, max_depth=depth)
        except Exception as exc:  # noqa: BLE001 - 图谱缺失不应让整轮失败
            return ToolResult(
                status="completed",
                data={
                    "found": True,
                    "kp_code": kp_code,
                    "kp_name": kp_name,
                    "prerequisites": [],
                    "degraded": str(exc)[:120],
                },
            )

        codes = [kp_code] + [str(layer.get("kp_code")) for layer in layers if layer.get("kp_code")]
        names = await kp_graph.kp_name_map(db, codes)
        try:
            mastery = await kp_graph.load_mastery_by_code(db, uuid.UUID(str(ctx.user_id)))
        except Exception:  # noqa: BLE001
            mastery = {}

        prereqs = [
            {
                "depth": layer.get("depth"),
                "kp_code": layer.get("kp_code"),
                "kp_name": names.get(layer.get("kp_code")),
                "confidence": layer.get("confidence"),
                "has_material": layer.get("has_material"),
                "mastery": mastery.get(layer.get("kp_code")),
            }
            for layer in layers
        ]
        return ToolResult(
            status="completed",
            data={
                "found": True,
                "kp_code": kp_code,
                "kp_name": names.get(kp_code, kp_name),
                "self_mastery": mastery.get(kp_code),
                "prerequisites": prereqs,
            },
        )


__all__ = ["KnowledgePrerequisites", "KnowledgePrerequisitesArgs"]
