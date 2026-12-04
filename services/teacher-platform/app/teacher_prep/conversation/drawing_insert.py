"""Studio 绘图附件 → deck 定向插入。

这不是 LLM 生成 patch：目标页由确定性 resolver 从教师文本解析，图片字节由服务端
从受控 teacher-photos 附件复制到 teacher-assets，再复用 ppt_v2 的 proposal/apply。
LLM 只可能在后续对话里解释结果，永远不接触 asset bytes 或 patch operations。
"""

from __future__ import annotations

import hashlib
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError, ErrorCode
from app.storage.minio import get_storage
from app.ppt_v2.persistence.models import PptV2DeckAssetRecord, PptV2DeckSpecRecord
from app.ppt_v2.service import spec_edit

from ..specs.models import SpecProjectionRow
from .attachments import inspect_image_bytes
from .catalog import validate_component
from .models import ConversationMessageRow

_PAGE_RE = re.compile(r"第\s*(\d{1,3})\s*页")
_MAX_PNG_BYTES = 4 * 1024 * 1024


def resolve_drawing_target(message: str, slides: list[Any]) -> tuple[int, Any] | None:
    """返回 `(page_no, slide)`；只接受页码或页面标题/教学目标的唯一子串。"""
    text = (message or "").strip()
    hit = _PAGE_RE.search(text)
    if hit:
        page_no = int(hit.group(1))
        if 1 <= page_no <= len(slides):
            return page_no, slides[page_no - 1]
        return None
    matches = []
    for i, slide in enumerate(slides, 1):
        title = str(getattr(slide, "title", "") or "")
        goal = str(getattr(slide, "teaching_goal", "") or "")
        if (title and title in text) or (goal and goal in text):
            matches.append((i, slide))
    return matches[0] if len(matches) == 1 else None


async def _deck_for_session(
    session: AsyncSession, session_id: uuid.UUID
) -> tuple[PptV2DeckSpecRecord, Any]:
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
        raise ApiError(ErrorCode.CONFLICT, "当前备课还没有可插入的课件，请先生成课件")
    row = await session.get(PptV2DeckSpecRecord, projection.spec_target_id)
    if row is None:
        raise ApiError(ErrorCode.CONFLICT, "课件已不存在，请重新生成")
    return row, spec_edit.load_spec(row)


async def insert_drawing_message(
    service: Any,
    session: AsyncSession,
    *,
    actor_id: str,
    session_id: str,
    message: str,
    attachment: dict[str, Any],
    expected_revision: int,
    adapter: Any,
    token: str,
) -> dict[str, Any]:
    srow = await service._lock_session(session, session_id)
    await service._verify_membership(
        adapter,
        token=token,
        class_id=str(srow.class_id) if srow.class_id else None,
    )
    if expected_revision != srow.revision:
        raise ApiError(ErrorCode.CONFLICT, "会话已更新，请刷新后重试")
    deck_row, spec = await _deck_for_session(session, srow.id)
    target = resolve_drawing_target(message, spec.slides)
    if target is None:
        raise ApiError(
            ErrorCode.VALIDATION,
            "没找到要插入的页面，请写明“第 N 页”或页面标题",
        )
    page_no, slide = target
    key = str(attachment["key"])
    data = get_storage().get_bytes("teacher-photos", key)
    if len(data) > _MAX_PNG_BYTES:
        raise ApiError(ErrorCode.VALIDATION, "绘图图片超过 4MB，请简化后重试")
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ApiError(ErrorCode.VALIDATION, "绘图附件仅支持 PNG")
    try:
        _mime, width, height = inspect_image_bytes(data)
    except Exception as exc:  # noqa: BLE001
        raise ApiError(ErrorCode.VALIDATION, "绘图图片无法解析") from exc
    sha = hashlib.sha256(data).hexdigest()
    object_key = f"teacher-drawings/{deck_row.id}/{sha}.png"
    existing = (
        await session.execute(
            select(PptV2DeckAssetRecord).where(
                PptV2DeckAssetRecord.deck_id == deck_row.id,
                PptV2DeckAssetRecord.object_key == object_key,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        get_storage().put_bytes("teacher-assets", object_key, data, "image/png")
        asset_id = str(uuid.uuid4())
        session.add(
            PptV2DeckAssetRecord(
                id=uuid.UUID(asset_id),
                deck_id=deck_row.id,
                kind="TEACHER_UPLOAD",
                object_key=object_key,
                sha256=sha,
                mime_type="image/png",
                size_bytes=len(data),
                width=width,
                height=height,
                rights_status="ACTIVE",
                preserve_original=True,
                source_ref="drawboard:chat",
            )
        )
        await session.flush()
    else:
        asset_id = str(existing.id)

    old_assets = list(slide.assets or [])
    # 课件渲染层每页只展示 1 张资产（SlideElements 既有不变量）。追加会留下
    # “已插入但不可见”的资产，因此这里用替换语义：目标页最终只保留新图。
    assets = [asset_id]
    changed = asset_id not in old_assets or old_assets != assets
    if changed:
        summary = f"把绘图插入第 {page_no} 页「{slide.title or slide.id}」"
        operations: list[dict[str, Any]] = []
        # deck 级 assets 已存在（例如同一 SHA 的上一版绘图）时不能再 add_asset，
        # 否则 TeachingDeckSpec 的 asset id 唯一性会拒绝整个 patch。
        if asset_id not in {str(a.id) for a in (spec.assets or [])}:
            operations.append(
                {
                    "op": "add_asset",
                    "target": asset_id,
                    "value": {
                        "id": asset_id,
                        "kind": "TEACHER_UPLOAD",
                        "object_key": object_key,
                        "sha256": sha,
                        "mime_type": "image/png",
                        "size_bytes": len(data),
                        "width": width,
                        "height": height,
                        "rights_status": "ACTIVE",
                        "preserve_original": True,
                        "source_ref": "drawboard:chat",
                    },
                }
            )
        operations.append(
            {"op": "set_slide", "target": slide.id, "field": "assets", "value": assets}
        )
        proposal = await spec_edit.create_proposal(
            session,
            str(deck_row.id),
            expected_revision=deck_row.revision,
            summary=summary,
            source="human",
            operations=operations,
            actor_id=actor_id,
        )
        await spec_edit.apply_proposal_by_id(
            session,
            str(deck_row.id),
            proposal["patch_id"],
            expected_revision=deck_row.revision,
            actor_id=actor_id,
        )
    else:
        summary = f"绘图已存在第 {page_no} 页，未重复追加"

    # 教案图带与 deck 图片保持同源；没有教案 / 复制失败不阻断绘图插入。
    try:
        from ..specs.lesson_plan_figures import sync_deck_figures_to_plan

        await sync_deck_figures_to_plan(session, session_id=srow.id, actor_id=actor_id)
    except Exception:  # noqa: BLE001
        pass

    msg_seq = await service._next_message_seq(session, srow.id)
    user_props: dict[str, Any] = {"text": message, "attachments": [attachment]}
    user_msg = ConversationMessageRow(
        id=uuid.uuid4(),
        session_id=srow.id,
        seq=msg_seq,
        role="user",
        kind="text",
        component_type="user_text",
        component_props=validate_component("user_text", user_props),
        text=message,
        status="applied",
    )
    replaced = bool(old_assets) and old_assets != assets
    if asset_id in old_assets and not replaced:
        assistant_text = f"第 {page_no} 页已经有这张图，未重复插入。"
    elif replaced:
        assistant_text = f"已把绘图插入第 {page_no} 页「{slide.title or slide.id}」，替换了原有图片。"
    else:
        assistant_text = f"已把绘图插入第 {page_no} 页「{slide.title or slide.id}」。"
    assistant = ConversationMessageRow(
        id=uuid.uuid4(),
        session_id=srow.id,
        seq=msg_seq + 1,
        role="assistant",
        kind="text",
        component_type="assistant_text",
        component_props=validate_component("assistant_text", {"text": assistant_text}),
        text=assistant_text,
        status="applied",
    )
    session.add_all([user_msg, assistant])
    srow.revision += 1
    await session.commit()
    # 前端随后 reloadMessages/refreshCurrent；这里不再读取已 expire 的 ORM 关系，
    # 避免 async SQLAlchemy 在 commit 后同步访问过期属性触发 MissingGreenlet。
    return {
        "session_id": str(srow.id),
        "revision": srow.revision,
        "slide_id": slide.id,
        "page_no": page_no,
        "asset_id": asset_id,
        "user_message_id": str(user_msg.id),
        "assistant_message_id": str(assistant.id),
        "inserted": changed,
        "summary": summary,
    }
