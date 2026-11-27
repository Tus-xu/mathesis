"""RAG 课标概念过滤（kb-problem-linking Task 5）

- `retrieve(topic_codes=...)` 透传到三路召回；`topic_codes=None` 时调用形状/SQL
  与旧版完全一致（13 个既有调用点不得受影响）。
- vector/trgm 路仅在传入 topic_codes 时追加 `chunk_topic_links`
  （`status='approved'`）过滤。
- kp 标签路新增 CurriculumTopic.name/aliases 命中（与 topic_codes 取交集），
  并保留旧 KnowledgePoint 别名路径（并集，按 chunk 去重）。

约束：不依赖真实数据库 / 网络 / 种子数据。SQL 形状通过 FakeSession 捕获后
编译断言（与 tests/test_rag_embedding_config.py 的 fake 风格一致）。
"""

import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.kernel import rag as rag_module
from app.kernel.rag import RAGPipeline
from app.models.chunk import Chunk
from app.models.curriculum import ChunkTopicLink, CurriculumTopic
from app.models.database import async_session_factory
from app.models.knowledge_doc import KnowledgeDoc
from app.models.knowledge_point import KnowledgePoint


def _result(*, all_rows=None, scalars=None, fetchall_rows=None):
    """构造 db.execute() 的返回：同时支持 .all()/.scalars().all()/.fetchall()。"""
    result = MagicMock()
    result.all.return_value = list(all_rows or [])
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = list(scalars or [])
    result.scalars.return_value = scalars_mock
    result.fetchall.return_value = list(fetchall_rows or [])
    return result


def _vector_db():
    db = MagicMock()
    db.execute = AsyncMock(return_value=_result())
    return db


def _trgm_db():
    db = MagicMock()
    nested = MagicMock()
    nested.__aenter__ = AsyncMock(return_value=None)
    nested.__aexit__ = AsyncMock(return_value=False)
    db.begin_nested.return_value = nested
    db.execute = AsyncMock(return_value=_result())
    return db


def _orm_sql(stmt) -> tuple[str, dict]:
    """把 ORM 语句编译成 postgres 方言 SQL，返回 (sql, params)。"""
    compiled = stmt.compile(dialect=postgresql.dialect())
    return str(compiled), compiled.params


@pytest.fixture(autouse=True)
def _patch_embedding_provider(monkeypatch):
    """向量路只需构造 EmbeddingProvider，不访问网络。"""
    import app.providers.embedding as embedding_module

    class FakeProvider:
        def __init__(self, config=None):
            self.config = config

        async def embed(self, texts, **kwargs):
            return [[0.1] * 4]

    monkeypatch.setattr(embedding_module, "EmbeddingProvider", FakeProvider)


@pytest.fixture(autouse=True)
def _patch_session_factory(monkeypatch):
    @asynccontextmanager
    async def _session():
        yield MagicMock()

    monkeypatch.setattr(rag_module, "async_session_factory", _session)


# ---------------------------------------------------------------- retrieve 透传


@pytest.mark.parametrize(
    ("mode", "attr"),
    [
        ("vector", "_vector_search"),
        ("fulltext", "_trgm_search"),
        ("kp", "_kp_tag_search"),
    ],
)
async def test_retrieve_forwards_topic_codes_to_route(monkeypatch, mode, attr):
    """topic_codes 必须显式传入每一条召回路线。"""
    monkeypatch.setattr(
        "app.providers.embedding.resolve_embedding_config", AsyncMock(return_value=None)
    )
    pipe = RAGPipeline()
    route = AsyncMock(return_value=[])
    monkeypatch.setattr(pipe, attr, route)

    await pipe.retrieve("题", db=MagicMock(), mode=mode, topic_codes=["cnm_h252"])

    assert route.await_args.kwargs["topic_codes"] == ["cnm_h252"]


@pytest.mark.parametrize(
    ("mode", "attr"),
    [
        ("vector", "_vector_search"),
        ("fulltext", "_trgm_search"),
        ("kp", "_kp_tag_search"),
    ],
)
async def test_retrieve_without_topic_codes_keeps_old_call_shape(monkeypatch, mode, attr):
    """不传 topic_codes 时，路线收到 None（既有调用点行为不变）。"""
    monkeypatch.setattr(
        "app.providers.embedding.resolve_embedding_config", AsyncMock(return_value=None)
    )
    pipe = RAGPipeline()
    route = AsyncMock(return_value=[])
    monkeypatch.setattr(pipe, attr, route)

    await pipe.retrieve("题", db=MagicMock(), mode=mode)

    assert route.await_args.kwargs.get("topic_codes") is None


async def test_retrieve_marks_topic_filter_applied_when_filtered_empty(monkeypatch):
    """过滤后全空：refuse_reason 仍是 no_knowledge，但必须带 topic_filter_applied。"""
    monkeypatch.setattr(
        "app.providers.embedding.resolve_embedding_config", AsyncMock(return_value=None)
    )
    pipe = RAGPipeline()
    monkeypatch.setattr(pipe, "_kp_tag_search", AsyncMock(return_value=[]))

    result = await pipe.retrieve("题", db=MagicMock(), mode="kp", topic_codes=["cnm_h252"])

    assert result.chunks == []
    assert result.answerable is False
    assert result.refuse_reason == "no_knowledge"
    assert result.topic_filter_applied is True


async def test_retrieve_without_topic_codes_marks_filter_not_applied(monkeypatch):
    """未过滤的空结果：标记 False（这才是「教材没有」）。"""
    monkeypatch.setattr(
        "app.providers.embedding.resolve_embedding_config", AsyncMock(return_value=None)
    )
    pipe = RAGPipeline()
    monkeypatch.setattr(pipe, "_kp_tag_search", AsyncMock(return_value=[]))

    result = await pipe.retrieve("题", db=MagicMock(), mode="kp")

    assert result.chunks == []
    assert result.answerable is False
    assert result.refuse_reason == "no_knowledge"
    assert result.topic_filter_applied is False


# ---------------------------------------------------------------- 向量路


async def test_vector_search_adds_approved_topic_filter():
    pipe = RAGPipeline()
    pipe._embedding_available = AsyncMock(return_value=True)
    db = _vector_db()

    await pipe._vector_search("函数", db, topic_codes=["cnm_h252"])

    sql, params = _orm_sql(db.execute.await_args.args[0])
    assert "chunk_topic_links" in sql
    assert "approved" in params.values()
    assert ["cnm_h252"] in params.values()


async def test_vector_search_without_topic_codes_keeps_old_sql():
    pipe = RAGPipeline()
    pipe._embedding_available = AsyncMock(return_value=True)
    db = _vector_db()

    await pipe._vector_search("函数", db)

    sql, params = _orm_sql(db.execute.await_args.args[0])
    assert "chunk_topic_links" not in sql
    assert "approved" not in params.values()


# ---------------------------------------------------------------- 全文路


async def test_trgm_search_adds_approved_topic_exists_filter():
    db = _trgm_db()

    await RAGPipeline()._trgm_search("函数", db, topic_codes=["cnm_h252"])

    stmt, params = db.execute.await_args.args
    sql = str(stmt)
    assert "EXISTS (SELECT 1 FROM chunk_topic_links" in sql
    assert "status = 'approved'" in sql
    assert params["topic_codes"] == ["cnm_h252"]


async def test_trgm_search_without_topic_codes_keeps_old_sql():
    db = _trgm_db()

    await RAGPipeline()._trgm_search("函数", db)

    stmt, params = db.execute.await_args.args
    sql = str(stmt)
    assert "chunk_topic_links" not in sql
    assert "topic_codes" not in params


async def test_empty_topic_list_is_an_explicit_empty_filter_not_unfiltered():
    """显式空列表 = 过滤到空集，绝不能退化成不过滤（防止越界召回）。"""
    pipe = RAGPipeline()
    pipe._embedding_available = AsyncMock(return_value=True)
    db = _vector_db()
    await pipe._vector_search("函数", db, topic_codes=[])
    vector_sql, _ = _orm_sql(db.execute.await_args.args[0])
    assert "chunk_topic_links" in vector_sql

    trgm_db = _trgm_db()
    await pipe._trgm_search("函数", trgm_db, topic_codes=[])
    assert "chunk_topic_links" in str(trgm_db.execute.await_args.args[0])
    assert trgm_db.execute.await_args.args[1]["topic_codes"] == []


# ---------------------------------------------------------------- kp 标签路


def _kp(code: str = "kp-func") -> KnowledgePoint:
    return KnowledgePoint(id=uuid.uuid4(), code=code, name="函数", aliases=["函数"])


def _chunk() -> Chunk:
    return Chunk(
        id=uuid.uuid4(),
        doc_id=uuid.uuid4(),
        content="函数的定义",
        kp_ids=[],
        meta_={},
        chunk_index=0,
    )


async def test_kp_tag_search_matches_topics_within_topic_codes():
    """无 KP 别名命中时，CurriculumTopic 名称/别名命中仍可召回（限定 topic_codes）。"""
    chunk = _chunk()
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(scalars=[]),  # KnowledgePoint 别名未命中
            _result(fetchall_rows=[("cnm_h252",)]),  # CurriculumTopic 命中
            _result(all_rows=[(chunk, "教材标题")]),
        ]
    )

    rows = await RAGPipeline()._kp_tag_search("函数", db, topic_codes=["cnm_h252"])

    assert [r.chunk_id for r in rows] == [str(chunk.id)]
    assert db.execute.await_count == 3

    topic_stmt, topic_params = db.execute.await_args_list[1].args
    topic_sql = str(topic_stmt)
    assert "curriculum_topics" in topic_sql
    assert "code = ANY(CAST(:topic_codes AS text[]))" in topic_sql
    assert topic_params["topic_codes"] == ["cnm_h252"]

    chunk_sql, chunk_params = _orm_sql(db.execute.await_args_list[2].args[0])
    assert "chunk_topic_links" in chunk_sql
    assert "approved" in chunk_params.values()
    assert ["cnm_h252"] in chunk_params.values()
    assert "knowledge_points" not in chunk_sql  # 走 chunk_topic_links，不 join KP


async def test_kp_tag_search_topic_path_ignores_unmatched_topic_codes():
    """topic_codes 的 CurriculumTopic 均未命中 → 不得放开为全量 topic 召回。"""
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(scalars=[]),  # KP 别名未命中
            _result(fetchall_rows=[]),  # CurriculumTopic 未命中
        ]
    )

    rows = await RAGPipeline()._kp_tag_search("函数", db, topic_codes=["cnm_h252"])

    assert rows == []
    assert db.execute.await_count == 2  # 没有 chunk 查询（不会无过滤召回）


async def test_kp_tag_search_keeps_legacy_path_additive():
    """旧 KP 别名路径与新 topic 路径是并集（OR），不是互相替换。"""
    chunk = _chunk()
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(scalars=[_kp()]),  # KP 别名命中
            _result(fetchall_rows=[("cnm_h252",)]),  # CurriculumTopic 命中
            _result(all_rows=[(chunk, "教材标题")]),
        ]
    )

    rows = await RAGPipeline()._kp_tag_search("函数", db, topic_codes=["cnm_h252"])

    assert len(rows) == 1
    chunk_sql, chunk_params = _orm_sql(db.execute.await_args_list[2].args[0])
    assert "kp_ids &&" in chunk_sql
    assert "chunk_topic_links" in chunk_sql
    assert " OR " in chunk_sql
    assert "approved" in chunk_params.values()


async def test_kp_tag_search_without_topic_codes_keeps_old_shape():
    """topic_codes=None：只查 KnowledgePoint，chunk 查询不含 topic 子查询。"""
    chunk = _chunk()
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(scalars=[_kp()]),
            _result(all_rows=[(chunk, "教材标题")]),
        ]
    )

    rows = await RAGPipeline()._kp_tag_search("函数", db)

    assert len(rows) == 1
    assert db.execute.await_count == 2  # 没有 curriculum_topics 查询
    chunk_sql, params = _orm_sql(db.execute.await_args_list[1].args[0])
    assert "chunk_topic_links" not in chunk_sql
    assert "curriculum_topics" not in chunk_sql
    assert "kp_ids &&" in chunk_sql
    assert "approved" not in params.values()


async def test_kp_tag_search_without_topic_codes_and_no_kp_hit_returns_early():
    db = MagicMock()
    db.execute = AsyncMock(return_value=_result(scalars=[]))

    rows = await RAGPipeline()._kp_tag_search("题", db)

    assert rows == []
    assert db.execute.await_count == 1


async def test_kp_tag_search_topic_path_respects_kp_ids_restriction():
    """传入 kp_ids（guided 场景）时，topic 路径不得绕过该硬过滤。

    真实测试库验证（随机 token 隔离种子数据）：同一 topic 关联的两个切片，
    只有 kp_ids 与调用方 kp_ids 重叠的那个可被返回。
    """
    token = f"TopicKpGate{uuid.uuid4().hex[:12]}X"
    topic_code = f"cnm_test_{uuid.uuid4().hex[:8]}"
    kp_allowed = uuid.uuid4()
    kp_outside = uuid.uuid4()

    async with async_session_factory() as db:
        doc = KnowledgeDoc(
            title="topic kp-gate test",
            source_type="textbook",
            status="ready",
            meta_={"scope": "student"},
        )
        db.add(doc)
        await db.flush()
        inside = Chunk(
            doc_id=doc.id,
            content=f"{token} 与允许的 kp 重叠",
            kp_ids=[kp_allowed],
            meta_={},
            chunk_index=0,
        )
        outside = Chunk(
            doc_id=doc.id,
            content=f"{token} 与允许的 kp 不重叠",
            kp_ids=[kp_outside],
            meta_={},
            chunk_index=1,
        )
        db.add_all([inside, outside])
        await db.flush()
        db.add(
            CurriculumTopic(
                code=topic_code,
                name=token,
                aliases=[],
            )
        )
        db.add_all(
            [
                ChunkTopicLink(chunk_id=inside.id, topic_code=topic_code, status="approved"),
                ChunkTopicLink(chunk_id=outside.id, topic_code=topic_code, status="approved"),
            ]
        )
        await db.commit()

        rows = await RAGPipeline()._kp_tag_search(
            token, db, kp_ids=[str(kp_allowed)], topic_codes=[topic_code]
        )

    returned = {r.chunk_id for r in rows}
    assert str(inside.id) in returned
    assert str(outside.id) not in returned

