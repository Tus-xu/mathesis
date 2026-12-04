"""教育科研知识包发布到统一知识库（Task 7）。

覆盖：
- 只接受 `status="approved"` 且 authenticity/math_correctness/applicability 恰为 True 的 pack；
- 审核通过后写 knowledge_docs + chunks：research scope、RESEARCH_OUTPUT、1024 维向量；
- 不得写入教材出处字段（book_name/volume/section、source_type=textbook、source_kind=TEXTBOOK）；
- kp_codes 映射为 kp_ids；任一 code 缺失即拒绝（禁止伪造知识点关联）；
- 幂等：同一 research_pack_id 重复发布返回同一 doc，不重复写 chunk；
- 发布内容/metadata 不含 reviewer 等 PII。

使用 tests/conftest.py 的真实 PostgreSQL 测试库（test_math_arena），
运行：cd services/api && .venv/Scripts/python.exe -m pytest tests/test_education_publish.py -q
"""

from __future__ import annotations

import json
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.models.chunk import Chunk
from app.models.database import async_session_factory
from app.models.knowledge_doc import KnowledgeDoc
from app.models.knowledge_point import KnowledgePoint
from app.models.user import User
from app.services.education_publish import InvalidPackState, publish_pack_to_kb

REVIEW_CHECKS = {
    "authenticity": True,
    "math_correctness": True,
    "applicability": True,
}


class FakeEmbedder:
    """确定性假 embedder：返回 1024 维向量并记录调用参数。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def embed(self, texts, *, request_id: str = "", text_type: str = "document"):
        self.calls.append({"texts": list(texts), "text_type": text_type})
        return [[(i % 17) / 1000 for i in range(1024)] for _ in texts]


@pytest_asyncio.fixture
async def db_session():
    """真实测试库会话；用例结束 rollback 清理全部写入。"""
    async with async_session_factory() as session:
        try:
            yield session
            await session.rollback()
        finally:
            await session.close()


@pytest_asyncio.fixture
async def actor_id(db_session) -> uuid.UUID:
    user = User(phone=f"1{uuid.uuid4().int % 10**10:010d}", nickname="")
    db_session.add(user)
    await db_session.flush()
    return user.id


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    return FakeEmbedder()


def _approved_pack(**overrides) -> dict:
    pack = {
        "id": str(uuid.uuid4()),
        "project_id": str(uuid.uuid4()),
        "finding_id": str(uuid.uuid4()),
        "title": "分层练习对二次函数掌握的影响",
        "claim": "分层练习能提升二次函数图像性质的平均掌握度。",
        "evidence": ["实验组平均掌握度提升 0.18（n=120）。"],
        "applicability": "适用于高一二次函数单元复习。",
        "suggestions": ["按掌握度分三层布置练习。"],
        "limitations": ["样本来自单一区域，外推需谨慎。"],
        "review_checks": dict(REVIEW_CHECKS),
        "status": "approved",
        "reviewer": "researcher-zhang",
        "knowledge_doc_id": None,
    }
    pack.update(overrides)
    return pack


@pytest.fixture
def approved_pack() -> dict:
    return _approved_pack()


async def _chunks_for(db_session, doc_id: uuid.UUID) -> list[Chunk]:
    rows = await db_session.execute(select(Chunk).where(Chunk.doc_id == doc_id))
    return list(rows.scalars().all())


# ------------------------------------------------------------------ #
# 状态 / 审核门禁
# ------------------------------------------------------------------ #


async def test_publish_rejects_unapproved_pack(db_session, fake_embedder, actor_id):
    pack = _approved_pack(status="review")

    with pytest.raises(InvalidPackState):
        await publish_pack_to_kb(
            db_session, pack=pack, actor_id=actor_id, embedder=fake_embedder
        )

    assert fake_embedder.calls == []
    assert await db_session.scalar(select(func.count()).select_from(KnowledgeDoc)) == 0


async def test_publish_rejects_failed_or_incomplete_review_checks(
    db_session, fake_embedder, actor_id
):
    for checks in (
        {"authenticity": True, "math_correctness": True, "applicability": False},
        {"authenticity": True, "math_correctness": True},
        {**REVIEW_CHECKS, "extra_check": True},
    ):
        pack = _approved_pack(review_checks=checks)
        with pytest.raises(InvalidPackState):
            await publish_pack_to_kb(
                db_session, pack=pack, actor_id=actor_id, embedder=fake_embedder
            )

    assert fake_embedder.calls == []


# ------------------------------------------------------------------ #
# 写入内容
# ------------------------------------------------------------------ #


async def test_publish_writes_1024_vectors_and_research_source(
    db_session, fake_embedder, actor_id, approved_pack
):
    doc_id = await publish_pack_to_kb(
        db_session, pack=approved_pack, actor_id=actor_id, embedder=fake_embedder
    )

    assert isinstance(doc_id, uuid.UUID)
    doc = await db_session.get(KnowledgeDoc, doc_id)
    assert doc is not None
    assert doc.title == approved_pack["title"]
    assert doc.source_type == "paper"
    assert doc.status == "ready"
    assert doc.uploader_id == actor_id
    assert doc.meta_["scope"] == "research"
    assert doc.meta_["research_pack_id"] == approved_pack["id"]
    assert doc.meta_["review"] == REVIEW_CHECKS

    chunks = await _chunks_for(db_session, doc_id)
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.chunk_index == 0
    assert all(len(c.embedding) == 1024 for c in chunks)
    assert chunk.meta_["source_kind"] == "RESEARCH_OUTPUT"
    assert chunk.meta_["research_pack_id"] == approved_pack["id"]
    assert chunk.meta_["evidence"] == approved_pack["evidence"]

    # 内容由 title/claim/evidence/applicability/suggestions/limitations 拼接而成
    for expected in (
        approved_pack["title"],
        approved_pack["claim"],
        approved_pack["evidence"][0],
        approved_pack["applicability"],
        approved_pack["suggestions"][0],
        approved_pack["limitations"][0],
    ):
        assert expected in chunk.content

    # embedder 以 document 类型被调用一次
    assert len(fake_embedder.calls) == 1
    assert fake_embedder.calls[0]["text_type"] == "document"

    # 无教材出处冒充
    for meta in (doc.meta_, chunk.meta_):
        for forbidden in ("book_name", "volume", "section", "textbook"):
            assert forbidden not in meta
        assert meta.get("source_kind") != "TEXTBOOK"
    assert doc.source_type != "textbook"


# ------------------------------------------------------------------ #
# 知识点映射
# ------------------------------------------------------------------ #


async def test_publish_maps_kp_codes_from_pack_and_evidence(
    db_session, fake_embedder, actor_id
):
    suffix = uuid.uuid4().hex[:8].upper()
    code_top = f"TSTPUBTOP{suffix}"
    code_evidence = f"TSTPUBEVD{suffix}"
    kp_top = KnowledgePoint(code=code_top, name="分层练习")
    kp_evidence = KnowledgePoint(code=code_evidence, name="二次函数")
    db_session.add_all([kp_top, kp_evidence])
    await db_session.flush()

    pack = _approved_pack(
        kp_codes=[code_top],
        evidence=[
            {"summary": "实验组提升显著", "kp_codes": [code_evidence]},
            "对照材料。",
        ],
    )

    doc_id = await publish_pack_to_kb(
        db_session, pack=pack, actor_id=actor_id, embedder=fake_embedder
    )

    chunks = await _chunks_for(db_session, doc_id)
    assert len(chunks) == 1
    assert set(chunks[0].kp_ids) == {kp_top.id, kp_evidence.id}


async def test_publish_rejects_unknown_kp_code_without_writing(
    db_session, fake_embedder, actor_id
):
    pack = _approved_pack(kp_codes=[f"TSTPUBMISSING{uuid.uuid4().hex[:8].upper()}"])

    with pytest.raises(InvalidPackState):
        await publish_pack_to_kb(
            db_session, pack=pack, actor_id=actor_id, embedder=fake_embedder
        )

    assert await db_session.scalar(select(func.count()).select_from(KnowledgeDoc)) == 0
    assert fake_embedder.calls == []


async def test_publish_without_kp_codes_writes_empty_kp_ids(
    db_session, fake_embedder, actor_id, approved_pack
):
    doc_id = await publish_pack_to_kb(
        db_session, pack=approved_pack, actor_id=actor_id, embedder=fake_embedder
    )
    chunks = await _chunks_for(db_session, doc_id)
    assert chunks[0].kp_ids == []


# ------------------------------------------------------------------ #
# 幂等 + PII
# ------------------------------------------------------------------ #


async def test_publish_is_idempotent_for_same_pack(
    db_session, fake_embedder, actor_id, approved_pack
):
    first = await publish_pack_to_kb(
        db_session, pack=approved_pack, actor_id=actor_id, embedder=fake_embedder
    )
    second = await publish_pack_to_kb(
        db_session, pack=approved_pack, actor_id=actor_id, embedder=fake_embedder
    )

    assert second == first
    assert await db_session.scalar(select(func.count()).select_from(KnowledgeDoc)) == 1
    assert len(await _chunks_for(db_session, first)) == 1


async def test_publish_persists_no_pii(db_session, fake_embedder, actor_id, approved_pack):
    doc_id = await publish_pack_to_kb(
        db_session, pack=approved_pack, actor_id=actor_id, embedder=fake_embedder
    )
    doc = await db_session.get(KnowledgeDoc, doc_id)
    chunks = await _chunks_for(db_session, doc_id)
    serialized = json.dumps(doc.meta_, ensure_ascii=False) + json.dumps(
        chunks[0].meta_, ensure_ascii=False
    )

    # reviewer / uploader 身份与联系方式不得进入发布内容或 metadata
    assert approved_pack["reviewer"] not in serialized
    assert approved_pack["reviewer"] not in chunks[0].content
    assert str(actor_id) not in serialized
    assert str(actor_id) not in chunks[0].content
    for forbidden in ("student_name", "phone", "email", "reviewer"):
        assert forbidden not in doc.meta_
        assert forbidden not in chunks[0].meta_
