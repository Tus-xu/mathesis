"""AI 学习旅程 Task 3 安全回归：检索主体 ACL、任务幂等隔离、kb scope 收紧。

覆盖设计文档 §6 的三条 P0：
1. `RAGPipeline.retrieve(..., viewer_id=...)` 非空时三路召回与 fallback 都必须
   追加 `uploader_id IS NULL OR uploader_id = viewer`，防止同 scope 下读到其他
   学生/教师的私有上传文档；viewer_id=None 时 SQL 与旧版完全一致。
2. 任务幂等键按用户隔离：数据库唯一约束为 (user_id, idempotency_key)
   （jrn_003），`task_runner.create_task` 的幂等查询必须带 user_id，并发
   IntegrityError 后回查同用户同键；`task_router` 原样透传客户端 key
   （旧任务按原始 key 重试仍命中），A/B 同键不得互相复用任务。
3. `kb_router` 的客户端 scope 必须与角色允许集取交集，学生不能显式放宽到
   teacher/research。

真实数据库用例遵循 test_rag_trgm_scope.py 的模式：在测试库造唯一 token 的文档，
直接调用召回函数断言主体隔离；SQL 形状用例用 FakeSession 编译断言。
"""

import asyncio
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from app.kernel import rag as rag_module
from app.kernel.rag import RAGPipeline, RAGResult
from app.models.chunk import Chunk
from app.models.database import async_session_factory
from app.models.knowledge_doc import KnowledgeDoc
from app.models.knowledge_point import KnowledgePoint
from app.models.task import Task
from app.models.user import User
from app.services import task_runner

# ---------------------------------------------------------------- helpers


def _result(*, all_rows=None, scalars=None, fetchall_rows=None):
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


async def _new_user(db, prefix: str) -> User:
    user = User(id=uuid.uuid4(), phone=f"{prefix}{uuid.uuid4().int % 100000000:08d}")
    db.add(user)
    await db.flush()
    return user


async def _add_doc_chunk(db, *, title: str, uploader_id, token: str, source_kind: str = "TEXTBOOK"):
    doc = KnowledgeDoc(
        title=title,
        source_type="textbook",
        uploader_id=uploader_id,
        status="ready",
        meta_={"scope": "student"},
    )
    db.add(doc)
    await db.flush()
    chunk = Chunk(
        doc_id=doc.id,
        # 只含全库唯一 token，避免与其他 RAG 测试的教材检索语料互相污染
        content=f"{token} 主体隔离测试切片。",
        kp_ids=[],
        meta_={"source_kind": source_kind},
        chunk_index=0,
    )
    db.add(chunk)
    await db.flush()
    return doc, chunk


# ---------------------------------------------------------------- retrieve 透传


@pytest.mark.parametrize(
    ("mode", "attr"),
    [
        ("vector", "_vector_search"),
        ("fulltext", "_trgm_search"),
        ("kp", "_kp_tag_search"),
    ],
)
async def test_retrieve_forwards_viewer_id_to_every_route(monkeypatch, mode, attr):
    """viewer_id 必须显式传入每一条召回路线（Task 3 接口）。"""
    monkeypatch.setattr(
        "app.providers.embedding.resolve_embedding_config", AsyncMock(return_value=None)
    )
    pipe = RAGPipeline()
    route = AsyncMock(return_value=[])
    monkeypatch.setattr(pipe, attr, route)
    viewer = uuid.uuid4()

    await pipe.retrieve("题", db=MagicMock(), mode=mode, viewer_id=viewer)

    assert route.await_args.kwargs["viewer_id"] == viewer


async def test_retrieve_without_viewer_keeps_old_none(monkeypatch):
    """不传 viewer_id 时路线收到 None（旧调用点行为不变）。"""
    monkeypatch.setattr(
        "app.providers.embedding.resolve_embedding_config", AsyncMock(return_value=None)
    )
    pipe = RAGPipeline()
    route = AsyncMock(return_value=[])
    monkeypatch.setattr(pipe, "_kp_tag_search", route)

    await pipe.retrieve("题", db=MagicMock(), mode="kp")

    assert route.await_args.kwargs.get("viewer_id") is None


async def test_retrieve_accepts_viewer_id_as_string(monkeypatch):
    """接口允许 UUID | str；字符串主体必须规范化为 UUID 再下传。"""
    monkeypatch.setattr(
        "app.providers.embedding.resolve_embedding_config", AsyncMock(return_value=None)
    )
    pipe = RAGPipeline()
    route = AsyncMock(return_value=[])
    monkeypatch.setattr(pipe, "_kp_tag_search", route)
    viewer = uuid.uuid4()

    await pipe.retrieve("题", db=MagicMock(), mode="kp", viewer_id=str(viewer))

    assert route.await_args.kwargs["viewer_id"] == viewer


# ---------------------------------------------------------------- 三路 SQL ACL


async def test_vector_search_adds_uploader_acl_when_viewer_is_set():
    pipe = RAGPipeline()
    pipe._embedding_available = AsyncMock(return_value=True)
    db = _vector_db()
    viewer = uuid.uuid4()

    await pipe._vector_search("函数", db, scope="student", viewer_id=viewer)

    sql, params = _orm_sql(db.execute.await_args.args[0])
    assert "knowledge_docs.uploader_id IS NULL" in sql
    assert "knowledge_docs.uploader_id =" in sql
    assert viewer in params.values()


async def test_vector_search_without_viewer_keeps_old_sql():
    pipe = RAGPipeline()
    pipe._embedding_available = AsyncMock(return_value=True)
    db = _vector_db()

    await pipe._vector_search("函数", db, scope="student")

    sql, _ = _orm_sql(db.execute.await_args.args[0])
    assert "uploader_id" not in sql


async def test_trgm_search_without_viewer_keeps_old_sql():
    db = _trgm_db()

    await RAGPipeline()._trgm_search("函数", db, scope="student")

    stmt, params = db.execute.await_args.args
    assert "uploader_id" not in str(stmt)
    assert "viewer_id" not in params


async def test_kp_tag_search_without_viewer_keeps_old_sql():
    kp = KnowledgePoint(id=uuid.uuid4(), code="kp-func", name="函数", aliases=["函数"])
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(scalars=[kp]),
            _result(all_rows=[]),
        ]
    )

    await RAGPipeline()._kp_tag_search("函数", db, scope="student")

    sql, _ = _orm_sql(db.execute.await_args_list[1].args[0])
    assert "uploader_id" not in sql


async def test_kp_tag_search_adds_uploader_acl_when_viewer_is_set():
    kp = KnowledgePoint(id=uuid.uuid4(), code="kp-func", name="函数", aliases=["函数"])
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(scalars=[kp]),
            _result(all_rows=[]),
        ]
    )
    viewer = uuid.uuid4()

    await RAGPipeline()._kp_tag_search("函数", db, scope="student", viewer_id=viewer)

    sql, params = _orm_sql(db.execute.await_args_list[1].args[0])
    assert "knowledge_docs.uploader_id IS NULL" in sql
    assert viewer in params.values()


async def test_trgm_search_excludes_other_users_private_doc():
    """同 scope 下，B 的检索不得命中 A 的私有上传；平台共享（uploader=None）可见。"""
    token = f"ViewerAclToken{uuid.uuid4().hex[:12]}"
    async with async_session_factory() as db:
        user_a = await _new_user(db, "137")
        user_b = await _new_user(db, "136")
        doc_a, _ = await _add_doc_chunk(db, title="A 私有题", uploader_id=user_a.id, token=token)
        doc_b, _ = await _add_doc_chunk(db, title="B 私有题", uploader_id=user_b.id, token=token)
        doc_shared, _ = await _add_doc_chunk(db, title="平台教材", uploader_id=None, token=token)
        # 不 commit：测试行只在本事务内可见，session 关闭即回滚，
        # 避免污染其他 RAG 测试的全局词召回断言。
        rows = await RAGPipeline()._trgm_search(token, db, scope="student", viewer_id=user_b.id)

    doc_ids = {row.doc_id for row in rows}
    assert str(doc_b.id) in doc_ids
    assert str(doc_shared.id) in doc_ids
    assert str(doc_a.id) not in doc_ids, "B 命中了 A 的私有文档"


# ---------------------------------------------------------------- fallback 过滤


async def test_fallback_text_search_applies_scope_and_viewer():
    """trgm 降级路径同样必须做主体隔离，不能成为旁路。"""
    token = f"FallbackAclToken{uuid.uuid4().hex[:12]}"
    async with async_session_factory() as db:
        user_a = await _new_user(db, "135")
        user_b = await _new_user(db, "134")
        doc_a, _ = await _add_doc_chunk(db, title="A 私有题", uploader_id=user_a.id, token=token)
        doc_b, _ = await _add_doc_chunk(db, title="B 私有题", uploader_id=user_b.id, token=token)
        doc_shared, _ = await _add_doc_chunk(db, title="平台教材", uploader_id=None, token=token)
        # 不 commit：session 关闭回滚，避免测试语料泄漏到其他文件。
        rows = await RAGPipeline()._fallback_text_search(
            token, db, scope="student", viewer_id=user_b.id
        )

    doc_ids = {row.doc_id for row in rows}
    assert str(doc_b.id) in doc_ids
    assert str(doc_shared.id) in doc_ids
    assert str(doc_a.id) not in doc_ids, "fallback 命中了 A 的私有文档"


async def test_fallback_text_search_applies_all_content_filters():
    """fallback 必须补齐 content_type/source_kinds/kp/topic 过滤（与三路一致）。"""
    pipe = RAGPipeline()
    db = MagicMock()
    db.execute = AsyncMock(return_value=_result(all_rows=[]))
    viewer = uuid.uuid4()
    kp_id = str(uuid.uuid4())

    await pipe._fallback_text_search(
        "函数",
        db,
        content_type="question",
        kp_ids=[kp_id],
        scope="student",
        source_kinds="TEXTBOOK,CURRICULUM_STANDARD",
        topic_codes=["cnm_h252"],
        viewer_id=viewer,
    )

    sql, params = _orm_sql(db.execute.await_args.args[0])
    assert "knowledge_docs.source_type" in sql
    assert "kp_ids &&" in sql
    assert "chunk_topic_links" in sql
    assert "approved" in params.values()
    assert "knowledge_docs.uploader_id IS NULL" in sql
    assert "chunks.meta ->>" in sql
    assert viewer in params.values()
    assert ["cnm_h252"] in params.values()
    assert ["TEXTBOOK", "CURRICULUM_STANDARD"] in params.values()


async def test_fallback_text_search_without_viewer_keeps_no_acl_clause():
    pipe = RAGPipeline()
    db = MagicMock()
    db.execute = AsyncMock(return_value=_result(all_rows=[]))

    await pipe._fallback_text_search("函数", db, scope="student")

    sql, params = _orm_sql(db.execute.await_args.args[0])
    assert "uploader_id" not in sql
    assert "viewer_id" not in params


async def test_fallback_empty_topic_list_is_still_an_empty_filter():
    """显式空 topic_codes 仍是空集过滤，不得退化为不过滤（topic_filter 语义）。"""
    pipe = RAGPipeline()
    db = MagicMock()
    db.execute = AsyncMock(return_value=_result(all_rows=[]))

    await pipe._fallback_text_search("函数", db, topic_codes=[])

    sql, _ = _orm_sql(db.execute.await_args.args[0])
    assert "chunk_topic_links" in sql


# ---------------------------------------------------------------- 任务幂等隔离


async def test_create_task_idempotency_scoped_by_user():
    """A/B 使用同一幂等键 → 各自创建独立任务，B 不得复用 A 的行。

    数据库约束必须是 (user_id, idempotency_key)，不是全局 unique（jrn_003）。
    """
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    async with async_session_factory() as db:
        await _ensure_users(db, user_a, user_b)
        key = f"same-key-{uuid.uuid4()}"
        t1, created1 = await task_runner.create_task(
            db,
            user_id=user_a,
            role="student",
            kind="classroom.session",
            payload={"x": 1},
            idempotency_key=key,
        )
        t2, created2 = await task_runner.create_task(
            db,
            user_id=user_b,
            role="student",
            kind="classroom.session",
            payload={"x": 2},
            idempotency_key=key,
        )
        # 不 commit：session 关闭回滚，避免测试任务/用户泄漏到其他测试。

    assert created1 is True and created2 is True
    assert t1.id != t2.id, "B 复用了 A 的幂等任务"
    assert t1.user_id == user_a and t2.user_id == user_b


async def _ensure_users(db, *user_ids):
    for uid in user_ids:
        if await db.get(User, uid) is None:
            db.add(User(id=uid, phone=f"133{uuid.uuid4().int % 100000000:08d}"))
    await db.flush()


async def test_create_task_integrity_error_requeries_same_user_key():
    """并发同键插入撞唯一索引 → 回查同用户同键返回先到者，而不是抛 500。"""
    user_id = uuid.uuid4()
    existing = Task(
        id=uuid.uuid4(),
        user_id=user_id,
        role="student",
        kind="classroom.session",
        payload={"winner": True},
        idempotency_key="race-key",
    )
    miss = MagicMock()
    miss.scalar_one_or_none.return_value = None
    hit = MagicMock()
    hit.scalar_one_or_none.return_value = existing

    db = MagicMock()
    db.execute = AsyncMock(side_effect=[miss, hit])
    nested = MagicMock()
    nested.__aenter__ = AsyncMock(return_value=None)
    nested.__aexit__ = AsyncMock(return_value=False)
    db.begin_nested.return_value = nested
    db.add = MagicMock()
    flush_calls = {"n": 0}

    async def _flush():
        flush_calls["n"] += 1
        # 第一次是 savepoint 前的业务预落库；第二次（savepoint 内）撞唯一索引。
        if flush_calls["n"] >= 2:
            raise IntegrityError("INSERT INTO tasks", {}, Exception("uq violation"))

    db.flush = AsyncMock(side_effect=_flush)

    task, created = await task_runner.create_task(
        db,
        user_id=user_id,
        role="student",
        kind="classroom.session",
        payload={"loser": True},
        idempotency_key="race-key",
    )

    assert created is False
    assert task is existing
    # 回查同样带 user_id（不是全局按键查，避免串到他人任务）
    second_stmt = db.execute.await_args_list[1].args[0]
    sql, params = _orm_sql(second_stmt)
    assert "tasks.user_id =" in sql
    assert user_id in params.values()


async def test_create_task_concurrent_same_user_key_returns_winner():
    """真实并发：同用户同键两个事务 → 只有一个 created，另一个复用同行。"""
    user_id = uuid.uuid4()
    key = f"race-real-{uuid.uuid4()}"
    async with async_session_factory() as db_a:
        await _ensure_users(db_a, user_id)
        await db_a.commit()
    async with async_session_factory() as db_a, async_session_factory() as db_b:
        first, created = await task_runner.create_task(
            db_a,
            user_id=user_id,
            role="student",
            kind="classroom.session",
            payload={"x": 1},
            idempotency_key=key,
        )
        assert created is True

        async def _second():
            return await task_runner.create_task(
                db_b,
                user_id=user_id,
                role="student",
                kind="classroom.session",
                payload={"x": 2},
                idempotency_key=key,
            )

        pending = asyncio.create_task(_second())
        await asyncio.sleep(0.2)  # 让第二个事务进入唯一索引等待
        await db_a.commit()
        second, created_second = await asyncio.wait_for(pending, timeout=10)
        # savepoint 回滚后不得残留待插入对象：提交第二个会话仍是同一行。
        await db_b.commit()

    assert created_second is False
    assert second.id == first.id
    assert second.user_id == user_id
    async with async_session_factory() as check_db:
        rows = (
            (
                await check_db.execute(
                    select(Task).where(Task.idempotency_key == key, Task.user_id == user_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1, "并发创建留下了重复任务行"


async def test_task_router_passes_raw_client_idempotency_key(monkeypatch):
    """客户端 key 必须原样落库：旧任务按原始 key 重试仍能命中（不再加 u: 前缀）。"""
    from app.gateway import task_router

    captured: dict = {}

    async def fake_create(db, **kwargs):
        captured.update(kwargs)
        return Task(kind=kwargs["kind"], role=kwargs["role"], payload=kwargs["payload"]), False

    monkeypatch.setattr(task_router.task_runner, "create_task", fake_create)
    db = MagicMock()
    db.commit = AsyncMock()
    user_id = uuid.uuid4()

    await task_router.create_task(
        task_router.TaskCreateRequest(
            kind="classroom.session", payload={"x": 1}, idempotency_key="client-key"
        ),
        user={"sub": str(user_id), "active_role": "student"},
        db=db,
    )

    assert captured["idempotency_key"] == "client-key"
    assert captured["user_id"] == user_id


# ---------------------------------------------------------------- kb scope 收紧


def test_kb_scope_intersection_caps_student_to_allowed_scope():
    from app.gateway.kb_router import intersect_scopes

    assert intersect_scopes("student", ["student", "teacher", "research"]) == ["student"]
    assert intersect_scopes("teacher", ["student", "teacher", "research"]) == [
        "student",
        "teacher",
    ]
    assert intersect_scopes("researcher", ["student", "research"]) == ["student", "research"]
    assert intersect_scopes("student", ["research"]) == []


async def test_kb_retrieve_route_intersects_client_scope_with_role(monkeypatch):
    """学生显式传 research 也不能放宽检索范围。"""
    from app.gateway import kb_router

    captured: dict = {}

    class FakePipe:
        async def retrieve(self, query, **kwargs):
            captured.update(kwargs)
            return RAGResult(chunks=[], answerable=False)

    monkeypatch.setattr("app.kernel.rag.get_rag_pipeline", lambda: FakePipe())
    user_id = uuid.uuid4()

    resp = await kb_router.kb_retrieve(
        kb_router.KbRetrieveRequest(query="函数", scope="student,teacher,research"),
        user={"sub": str(user_id), "roles": ["student"], "active_role": "student"},
        db=MagicMock(),
    )

    assert resp["code"] == 0
    assert captured["scope"] == "student"
    assert captured["viewer_id"] == user_id


async def test_kb_retrieve_route_keeps_teacher_scope_cap(monkeypatch):
    from app.gateway import kb_router

    captured: dict = {}

    class FakePipe:
        async def retrieve(self, query, **kwargs):
            captured.update(kwargs)
            return RAGResult(chunks=[], answerable=False)

    monkeypatch.setattr("app.kernel.rag.get_rag_pipeline", lambda: FakePipe())

    resp = await kb_router.kb_retrieve(
        kb_router.KbRetrieveRequest(query="函数", scope="student,teacher,research"),
        user={"sub": str(uuid.uuid4()), "roles": ["teacher"], "active_role": "teacher"},
        db=MagicMock(),
    )

    assert resp["code"] == 0
    assert captured["scope"] == "student,teacher"
