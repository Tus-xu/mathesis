"""教案图片：从 deck slide assets 复制为 plan figures（按 stage 锚定）。

版式约束：图片只进入 PlanDocument/PDF/DOCX 的“图带”，不塞进五列教学过程表。
Asset bytes 复制到 lesson-plans 前缀，避免 deck 删除后教案图失联。
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError, ErrorCode
from app.ppt_v2.persistence.models import PptV2DeckAssetRecord, PptV2DeckSpecRecord
from app.ppt_v2.service import spec_edit
from app.storage.minio import get_storage

from . import edit_service
from .lesson_plan_schema import LessonPlanFigure, LessonPlanSpec
from .models import LessonPlanSpecRow, SpecProjectionRow


def _stage_for_slide(slide: Any) -> str:
    title = str(getattr(slide, "title", "") or "")
    typ = str(getattr(slide, "type", "") or "")
    if typ in ("example", "worked-example") or any(k in title for k in ("例", "例题")):
        return "example"
    if typ in ("practice", "exercise") or any(k in title for k in ("练习", "变式")):
        return "exercise"
    if typ in ("summary",) or any(k in title for k in ("小结", "总结")):
        return "summary"
    if typ in ("homework",) or "作业" in title:
        return "homework"
    if typ in ("title", "introduction") or any(k in title for k in ("导入", "情境", "引入")):
        return "introduction"
    return "new_content"


async def _deck_for_session(session: AsyncSession, session_id: uuid.UUID) -> tuple[PptV2DeckSpecRecord, Any] | None:
    projection = (
        await session.execute(
            select(SpecProjectionRow)
            .where(
                SpecProjectionRow.session_id == session_id,
                SpecProjectionRow.kind == "deck",
                SpecProjectionRow.spec_target_id.is_not(None),
            )
            .order_by(SpecProjectionRow.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if projection is None or projection.spec_target_id is None:
        return None
    row = await session.get(PptV2DeckSpecRecord, projection.spec_target_id)
    if row is None:
        return None
    return row, spec_edit.load_spec(row)


async def sync_deck_figures_to_plan(
    session: AsyncSession,
    *,
    session_id: uuid.UUID,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """把 deck 当前页资产幂等追加到最新教案 figures；返回 {added, skipped, revision}."""
    plan_row = (
        await session.execute(
            select(LessonPlanSpecRow)
            .where(LessonPlanSpecRow.session_id == session_id)
            .order_by(LessonPlanSpecRow.revision.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if plan_row is None:
        raise ApiError(ErrorCode.CONFLICT, "当前会话还没有教案，先生成教案")
    deck = await _deck_for_session(session, session_id)
    if deck is None:
        raise ApiError(ErrorCode.CONFLICT, "当前会话还没有课件")
    _deck_row, deck_spec = deck
    spec = LessonPlanSpec.model_validate(plan_row.body)
    existing_assets = {f.asset_id for f in spec.figures}
    added: list[LessonPlanFigure] = []
    skipped = 0
    for page_no, slide in enumerate(deck_spec.slides, 1):
        for asset_id in slide.assets or []:
            if asset_id in existing_assets:
                skipped += 1
                continue
            asset = await session.get(PptV2DeckAssetRecord, uuid.UUID(str(asset_id))) if _is_uuid(asset_id) else None
            if asset is None:
                skipped += 1
                continue
            try:
                data = get_storage().get_bytes("teacher-assets", str(asset.object_key))
                digest = hashlib.sha256(data).hexdigest()
                object_key = f"lesson-plans/{session_id}/figures/{asset_id}-{digest[:12]}.png"
                get_storage().put_bytes("teacher-assets", object_key, data, "image/png")
            except Exception:  # noqa: BLE001 —— 缺图不阻断教案
                skipped += 1
                continue
            added.append(
                LessonPlanFigure(
                    asset_id=str(asset_id),
                    object_key=object_key,
                    sha256=digest,
                    width=asset.width or 1280,
                    height=asset.height or 960,
                    caption=f"对应 PPT 第 {page_no} 页：{slide.title or '课件图形'}",
                    anchor_stage=_stage_for_slide(slide),  # type: ignore[arg-type]
                    order=page_no * 10,
                    source_slide_id=slide.id,
                    source_page_no=page_no,
                )
            )
            existing_assets.add(str(asset_id))
    if not added:
        return {"added": 0, "skipped": skipped, "revision": plan_row.revision}
    from datetime import UTC, datetime
    from .lesson_plan_schema import ChangeLogEntry

    next_revision = plan_row.revision + 1
    new_changelog = [
        *spec.change_log,
        ChangeLogEntry(
            revision=next_revision,
            ts=datetime.now(UTC),
            kind="patch",
            summary=f"同步 {len(added)} 张 PPT 图片到教案",
        ),
    ]
    new_spec = spec.model_copy(
        update={
            "revision": next_revision,
            "figures": [*spec.figures, *added],
            "change_log": new_changelog,
        }
    )
    await edit_service.ensure_snapshot(session, plan_row)
    await edit_service._write_revision(  # noqa: SLF001 —— 与编辑服务共用唯一 revision 写入口
        session,
        plan_row,
        spec=new_spec,
        kind="patch",
        base_revision=plan_row.revision,
        summary=f"同步 {len(added)} 张 PPT 图片到教案",
        actor_id=actor_id,
    )
    return {"added": len(added), "skipped": skipped, "revision": next_revision}


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError):
        return False
