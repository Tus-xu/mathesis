"""教育科研知识包 → 统一知识库发布服务。

把通过审核的教育研究发现包（education pack）写入统一知识库
（``knowledge_docs`` + ``chunks``），供现有 RAG（1024 维）检索。

约束（见 Task 7 brief / KNOWLEDGE-FOUNDATION）：

- 只有 ``status="approved"`` 且真实性 / 数学正确性 / 适用性三项审核全为 True 的 pack 可发布；
- 发布来源标记为研究产出（``source_type="paper"``、``source_kind="RESEARCH_OUTPUT"``），
  绝不写入教材出处字段（book_name/volume/section、source_type=textbook、source_kind=TEXTBOOK）；
- ``kp_codes`` 必须命中真实 ``knowledge_points.code``，任一缺失即拒绝，禁止伪造知识点关联；
- 以 ``research_pack_id`` 幂等：同一 pack 重复发布直接返回既有 doc id；
  事务级 advisory lock 防并发 check-then-insert 竞争；
- evidence 递归脱敏：phone/mobile/email/name/student/user_id/nickname/school
  等嵌套 PII key 在进入正文与 chunk meta 前剔除；
- doc 与 chunk 在同一事务内写入（只 flush，不 commit，事务边界由调用方掌控）。
"""

from __future__ import annotations

import json
import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chunk import Chunk
from app.models.knowledge_doc import KnowledgeDoc
from app.models.knowledge_point import KnowledgePoint
from app.providers.embedding import EMBEDDING_DIMENSION, EmbeddingProvider

_REQUIRED_REVIEW_CHECKS = frozenset({"authenticity", "math_correctness", "applicability"})
_REQUIRED_TEXT_FIELDS = ("title", "claim", "applicability")
_REQUIRED_NONEMPTY_LIST_FIELDS = ("evidence", "suggestions", "limitations")
# 嵌套 evidence / meta 中的 PII key 片段（大小写不敏感，substring 匹配）
_PII_KEY_TOKENS = (
    "phone",
    "mobile",
    "email",
    "name",
    "student",
    "user_id",
    "nickname",
    "school",
)


class InvalidPackState(ValueError):
    """pack 未审核通过、审核项不完整，或引用了不存在的知识点。"""


def _validate_pack_state(pack: dict) -> dict:
    """校验发布门禁，返回规范化后的 review_checks。"""
    if not str(pack.get("id") or "").strip():
        raise InvalidPackState("pack id is required")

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

    # 发布正文的六个来源字段必须非空，避免把空壳 findings 写入共享知识库。
    for field in _REQUIRED_TEXT_FIELDS:
        value = pack.get(field)
        if not isinstance(value, str) or not value.strip():
            raise InvalidPackState(f"pack {field} must be a non-empty string")
    for field in _REQUIRED_NONEMPTY_LIST_FIELDS:
        value = pack.get(field)
        if not isinstance(value, (list, tuple)) or len(value) == 0:
            raise InvalidPackState(f"pack {field} must be a non-empty list")

    return dict(checks)


def _require_code_list(codes, field: str) -> list:
    """kp_codes 必须是 list/tuple；标量字符串/其它类型一律拒绝。"""
    if codes is None:
        return []
    if isinstance(codes, str) or not isinstance(codes, (list, tuple)):
        raise InvalidPackState(f"{field} must be a list of kp_codes, got {type(codes).__name__}")
    return list(codes)


def _collect_kp_codes(pack: dict) -> list[str]:
    """收集顶层与 evidence 条目上的 kp_codes（去重保序）。

    pack 本身没有顶层 kp_codes 字段；若存在则视为扩展输入，evidence 条目
    （``item["kp_codes"]``）中的知识点同样纳入映射。
    """
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(codes, field: str) -> None:
        for code in _require_code_list(codes, field):
            normalized = str(code).strip()
            if normalized and normalized not in seen:
                seen.add(normalized)
                ordered.append(normalized)

    _add(pack.get("kp_codes"), "pack.kp_codes")
    for item in pack.get("evidence") or []:
        if isinstance(item, dict):
            _add(item.get("kp_codes"), "evidence[].kp_codes")
    return ordered


def _sanitize_evidence(value):
    """递归剔除 evidence 中的 PII key（大小写不敏感，substring 匹配）。

    evidence 会被写入共享知识库的 embed 正文与 chunk meta，任何嵌套层级的
    phone/mobile/email/name/student/user_id/nickname/school 字段都必须丢弃，
    非 PII 字段原样保留。
    """
    if isinstance(value, dict):
        cleaned: dict = {}
        for key, item in value.items():
            token = str(key).lower()
            if any(marker in token for marker in _PII_KEY_TOKENS):
                continue
            cleaned[key] = _sanitize_evidence(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_sanitize_evidence(item) for item in value]
    return value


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


def _build_content(pack: dict, evidence) -> str:
    """把 pack 的公开字段拼成可检索的发布文本（evidence 已脱敏）。"""
    sections = [
        f"标题：{pack.get('title') or ''}",
        f"结论：{pack.get('claim') or ''}",
        f"证据：\n{_render_items(evidence)}",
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
    # 先做纯内存 shape 校验（标量 kp_codes 必须在任何写库/embed 前拒绝）。
    kp_codes = _collect_kp_codes(pack)
    pack_id = str(pack.get("id") or "").strip()

    # 事务级 advisory lock：把「查重 → 写入」串行化，避免并发 publish 双写。
    # 锁在调用方 commit/rollback 时自动释放；按 pack id 的 hashtext 取 64 位 key。
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": pack_id})

    existing = await _find_published_doc_id(db, pack_id)
    if existing is not None:
        return existing

    kp_ids = await _resolve_kp_ids(db, kp_codes)

    sanitized_evidence = _sanitize_evidence(list(pack.get("evidence") or []))
    content = _build_content(pack, sanitized_evidence)
    vectors = await embedder.embed([content], text_type="document")
    if len(vectors) != 1:
        raise ValueError(f"embedder returned {len(vectors)} vectors for 1 document")
    embedding = vectors[0]
    if len(embedding) != EMBEDDING_DIMENSION:
        raise ValueError(
            f"embedding dimension must be {EMBEDDING_DIMENSION}, got {len(embedding)}"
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
                "evidence": sanitized_evidence,
            },
            chunk_index=0,
        )
    )
    await db.flush()

    return doc.id
