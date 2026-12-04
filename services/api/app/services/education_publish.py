"""教育科研知识包 → 统一知识库发布服务。

把通过审核的教育研究发现包（education pack）写入统一知识库
（``knowledge_docs`` + ``chunks``），供现有 RAG（1024 维）检索。

约束（见 Task 7 brief / KNOWLEDGE-FOUNDATION）：

- 只有 ``status="approved"`` 且真实性 / 数学正确性 / 适用性三项审核全为 True 的 pack 可发布；
- 发布来源标记为研究产出（``source_type="paper"``、``source_kind="RESEARCH_OUTPUT"``），
  绝不写入教材出处字段（book_name/volume/section、source_type=textbook、source_kind=TEXTBOOK）；
- ``kp_codes`` 必须命中真实 ``knowledge_points.code``，任一缺失即拒绝，禁止伪造知识点关联；
- 以 ``research_pack_id`` 幂等：同一 pack 重复发布直接返回既有 doc id；
- doc 与 chunk 在同一事务内写入（只 flush，不 commit，事务边界由调用方掌控）。
"""

from __future__ import annotations

import json
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chunk import Chunk
from app.models.knowledge_doc import KnowledgeDoc
from app.models.knowledge_point import KnowledgePoint
from app.providers.embedding import EmbeddingProvider

EMBEDDING_DIM = 1024
_REQUIRED_REVIEW_CHECKS = frozenset({"authenticity", "math_correctness", "applicability"})


class InvalidPackState(ValueError):
    """pack 未审核通过、审核项不完整，或引用了不存在的知识点。"""


def _validate_pack_state(pack: dict) -> dict:
    """校验发布门禁，返回规范化后的 review_checks。"""
    if pack.get("status") != "approved":
        raise InvalidPackState(
            f"pack status must be 'approved', got {pack.get('status')!r}"
        )

    checks = pack.get("review_checks")
    if not isinstance(checks, dict):
        raise InvalidPackState("pack review_checks must be an object")
    if set(checks) != _REQUIRED_REVIEW_CHECKS:
        raise InvalidPackState(
            "pack review_checks must contain exactly "
            f"{sorted(_REQUIRED_REVIEW_CHECKS)}, got {sorted(checks)}"
        )
    failed = [name for name in sorted(_REQUIRED_REVIEW_CHECKS) if checks.get(name) is not True]
    if failed:
        raise InvalidPackState(f"pack review checks not all true: {failed}")
    return dict(checks)


def _collect_kp_codes(pack: dict) -> list[str]:
    """收集顶层与 evidence 条目上的 kp_codes（去重保序）。

    pack 本身没有顶层 kp_codes 字段；若存在则视为扩展输入，evidence 条目
    （``item["kp_codes"]``）中的知识点同样纳入映射。
    """
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(codes) -> None:
        for code in codes or []:
            text = str(code).strip()
            if text and text not in seen:
                seen.add(text)
                ordered.append(text)

    _add(pack.get("kp_codes"))
    for item in pack.get("evidence") or []:
        if isinstance(item, dict):
            _add(item.get("kp_codes"))
    return ordered


def _render_items(items) -> str:
    lines: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            lines.append(json.dumps(item, ensure_ascii=False, sort_keys=True))
        else:
            lines.append(str(item))
    if not lines:
        return "- （无）"
    return "\n".join(f"- {line}" for line in lines)


def _build_content(pack: dict) -> str:
    """把 pack 的公开字段拼成可检索的发布文本。"""
    sections = [
        f"标题：{pack.get('title') or ''}",
        f"结论：{pack.get('claim') or ''}",
        f"证据：\n{_render_items(pack.get('evidence'))}",
        f"适用范围：{pack.get('applicability') or ''}",
        f"教学建议：\n{_render_items(pack.get('suggestions'))}",
        f"局限：\n{_render_items(pack.get('limitations'))}",
    ]
    return "\n\n".join(sections).strip()


async def _resolve_kp_ids(db: AsyncSession, codes: list[str]) -> list[uuid.UUID]:
    """把 kp_codes 解析为真实知识点 id；任一缺失即拒绝。"""
    if not codes:
        return []

    rows = await db.execute(
        select(KnowledgePoint.id, KnowledgePoint.code).where(KnowledgePoint.code.in_(codes))
    )
    mapping = {code: kp_id for kp_id, code in rows.all()}
    missing = [code for code in codes if code not in mapping]
    if missing:
        raise InvalidPackState(
            "kp_codes not found in knowledge_points: " + ", ".join(missing[:5])
        )
    return [mapping[code] for code in codes]


async def _find_published_doc_id(db: AsyncSession, pack_id: str) -> uuid.UUID | None:
    return await db.scalar(
        select(KnowledgeDoc.id).where(
            KnowledgeDoc.meta_["research_pack_id"].astext == pack_id,
            KnowledgeDoc.deleted_at.is_(None),
        )
    )


async def publish_pack_to_kb(
    db: AsyncSession,
    *,
    pack: dict,
    actor_id: uuid.UUID,
    embedder: EmbeddingProvider,
) -> uuid.UUID:
    """把一个已审核通过的教育研究 pack 发布到统一知识库。

    返回 ``knowledge_docs.id``；同一 ``research_pack_id`` 幂等返回既有 doc id。
    doc 与 chunk 在同一事务内写入，本函数只 flush，不 commit。
    """
    review_checks = _validate_pack_state(pack)
    pack_id = str(pack["id"])

    existing = await _find_published_doc_id(db, pack_id)
    if existing is not None:
        return existing

    kp_ids = await _resolve_kp_ids(db, _collect_kp_codes(pack))

    content = _build_content(pack)
    vectors = await embedder.embed([content], text_type="document")
    if len(vectors) != 1:
        raise ValueError(f"embedder returned {len(vectors)} vectors for 1 document")
    embedding = vectors[0]
    if len(embedding) != EMBEDDING_DIM:
        raise ValueError(
            f"embedding dimension must be {EMBEDDING_DIM}, got {len(embedding)}"
        )

    doc = KnowledgeDoc(
        title=str(pack.get("title") or "")[:255],
        source_type="paper",
        file_uri=None,
        uploader_id=actor_id,
        status="ready",
        meta_={
            "scope": "research",
            "research_pack_id": pack_id,
            "review": review_checks,
        },
    )
    db.add(doc)
    await db.flush()

    db.add(
        Chunk(
            doc_id=doc.id,
            content=content,
            embedding=list(embedding),
            kp_ids=kp_ids,
            meta_={
                "source_kind": "RESEARCH_OUTPUT",
                "research_pack_id": pack_id,
                "evidence": list(pack.get("evidence") or []),
            },
            chunk_index=0,
        )
    )
    await db.flush()

    return doc.id
