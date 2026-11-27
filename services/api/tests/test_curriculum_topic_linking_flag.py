"""Task 8：课标标注 feature flag、后台标注与引擎 topics 接线。

覆盖：
- `settings.curriculum_topic_linking` 默认关闭（关 = 旧检索/回溯行为不变）；
- `merge_topic_tags` 只改 `g4_problem`（保留同层其它键）；
- 后台标注失败（tagger 抛异常）不破坏写回，不追加任何 plan 更新；
- DB 级失败（事务被中毒，甚至被 `tag_problem` 吞成 empty）/ 8s 超时 / 写回失败都由
  **独立 session** 隔离：只丢弃标注会话，求解写回仍能 commit（不是 solve failed）；
- 空 / error 标注结果保留旧 tags；
- 非 guided_v4 会话不标注；
- 引擎 `_plan_topics`：flag 关 → None（即使 plan 里有旧 topics）；flag 开 →
  只返回带非空 `code` 的 dict，坏条目忽略。

除 session/事务语义 fake 外不连数据库、不调用外部 API：FakeStore / FakeSessionFactory /
fake tagger。
"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy.exc import DBAPIError

from app.services.curriculum_topic_linker import (
    TopicTag,
    TopicTagResult,
    merge_topic_tags,
)
from app.skills.socratic_solver.guided_v4 import engine
from app.skills.socratic_solver.main import SocraticSolverExecutor

SESSION_ID = "00000000-0000-0000-0000-0000000000aa"


# --------------------------------------------------------------------------- #
# Fake DB：模拟独立 session / 共享库；commit 在 aborted 事务上静默回滚。
# --------------------------------------------------------------------------- #


class _FakeRow:
    def __init__(self, engine_name: str, problem: dict | None) -> None:
        self.engine = engine_name
        self.problem = problem


class _FakeResult:
    def __init__(self, row: _FakeRow) -> None:
        self._row = row

    def first(self) -> _FakeRow:
        return self._row


class _FakeStore:
    """共享的持久化库：不同 session 提交到同一份 committed 状态。"""

    def __init__(self, *, engine_name: str = "guided_v4", problem: dict | None = None) -> None:
        self.engine_name = engine_name
        self.problem = problem
        self.committed: dict = {}
        self.commits = 0


class _FakeSession:
    """模拟 PostgreSQL session：

    - 任一语句错误把事务标记为 aborted（整条事务不可用）；
    - 在 aborted 事务上 ``commit()`` 本身成功，但所有写入被静默回滚
      （这正是 re-review 指出的“solve 写回静默消失”行为）。
    """

    def __init__(self, store: _FakeStore, *, commit_error: bool = False) -> None:
        self.store = store
        self.pending: dict = {}
        self.aborted = False
        self.closed = False
        self.commit_error = commit_error
        self.updates: list[dict] = []

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "UPDATE tutor_sessions" in sql:
            if "jsonb_build_object" in sql:
                # 嵌套标注合并：只把 topics/topic_queries 并入**当前** DB 行，
                # 模拟 jsonb_set(g4_problem, 当前 || {topics, queries})。
                current = dict(
                    self.store.committed.get("g4_problem") or self.store.problem or {}
                )
                current["topics"] = json.loads((params or {}).get("topics") or "null")
                current["topic_queries"] = json.loads((params or {}).get("queries") or "null")
                self.pending["g4_problem"] = current
                self.updates.append({"g4_problem": current})
                return None
            payload = json.loads((params or {}).get("payload") or "{}")
            self.pending.update(payload)
            self.updates.append(payload)
            return None
        # SELECT 返回反序列化副本：模拟 DB 读隔离（标注期间的并发写入不会
        # 变成 Phase 1 读到的同一个对象）。
        problem = (
            dict(self.store.problem)
            if isinstance(self.store.problem, dict)
            else self.store.problem
        )
        return _FakeResult(_FakeRow(self.store.engine_name, problem))

    def poison(self) -> None:
        """模拟一条语句错误：PostgreSQL 会中止整条事务。"""
        self.aborted = True

    async def commit(self) -> None:
        if self.commit_error:
            raise DBAPIError("COMMIT", {}, Exception("commit failed"))
        if self.aborted:
            # PostgreSQL：COMMIT 在 aborted 事务上成功但静默回滚全部写入。
            self.pending = {}
            return
        self.store.committed.update(self.pending)
        self.store.commits += 1

    async def rollback(self) -> None:
        self.pending = {}
        self.aborted = False

    async def close(self) -> None:
        self.closed = True

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        # AsyncSession 上下文退出：回滚未提交事务并关闭，不掩盖异常。
        self.pending = {}
        self.aborted = False
        self.closed = True
        return False


class FakeSessionFactory:
    """可注入的 async_sessionmaker 替身：每次调用产出一个独立 session。"""

    def __init__(self, store: _FakeStore, *, commit_error: bool = False) -> None:
        self.store = store
        self.commit_error = commit_error
        self.sessions: list[_FakeSession] = []

    def __call__(self) -> _FakeSession:
        session = _FakeSession(self.store, commit_error=self.commit_error)
        self.sessions.append(session)
        return session

    @property
    def tag_sessions(self) -> list[_FakeSession]:
        return self.sessions


def _solve_session(store: _FakeStore) -> _FakeSession:
    """求解侧 session（模拟 `_bg_solve_and_writeback` 的 bg_db），与标注完全隔离。"""
    return _FakeSession(store)


async def _noop_chat(messages, *, temperature, max_tokens, thinking, scene):
    return None


async def _run_solve_write_then_tag(
    store: _FakeStore,
    tag_fn,
    *,
    commit_error: bool = False,
) -> tuple[_FakeSession, FakeSessionFactory]:
    """模拟写回顺序：belief 先写，标注在独立 session 上跑，最后 commit 求解 session。

    生产代码会先 commit 求解事务再标注（避免与 bg_db 未提交行锁自锁）；这里刻意让
    求解事务在标注期间保持未提交，以证明隔离更强：即使标注失败/被取消，也绝不触碰
    求解 session 的 pending 写入。
    """
    solve_db = _solve_session(store)
    factory = FakeSessionFactory(store, commit_error=commit_error)
    await SocraticSolverExecutor._write_plan_merge(
        solve_db, SESSION_ID, {"g4_belief": {"status": "ready"}}
    )
    await SocraticSolverExecutor._tag_and_merge_plan(
        factory, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=tag_fn
    )
    await solve_db.commit()
    return solve_db, factory


# --------------------------------------------------------------------------- #
# (a) flag 默认关
# --------------------------------------------------------------------------- #


def test_curriculum_topic_linking_defaults_off():
    from app.config import Settings

    assert Settings().curriculum_topic_linking is False


# --------------------------------------------------------------------------- #
# (b) merge_topic_tags 只触碰 g4_problem
# --------------------------------------------------------------------------- #


def test_merge_topic_tags_sets_g4_problem_only():
    plan = {"g4_problem": {"text": "题", "revision": 1}, "g4_belief": {"status": "ready"}}
    result = TopicTagResult(
        topics=[TopicTag("cnm_h252", "均值", 0.9, "E(X)")],
        queries=["均值 教材"],
        status="ok",
        taxonomy_version="v1",
    )

    merged = merge_topic_tags(plan, result)

    assert merged["g4_problem"]["topics"][0]["code"] == "cnm_h252"
    assert merged["g4_problem"]["topic_queries"] == ["均值 教材"]
    assert merged["g4_problem"]["text"] == "题"
    assert merged["g4_problem"]["revision"] == 1
    assert merged["g4_belief"] == {"status": "ready"}
    # 入参不被就地修改
    assert "topics" not in plan["g4_problem"]


# --------------------------------------------------------------------------- #
# (c) 后台标注失败不破坏求解写回（标注跑在独立 session 上）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_bg_topic_tag_failure_does_not_break_writeback():
    store = _FakeStore(problem={"text": "求最小值", "revision": 1})

    async def boom(*args, **kwargs):
        raise RuntimeError("tagger down")

    solve_db, factory = await _run_solve_write_then_tag(store, boom)

    assert store.committed["g4_belief"] == {"status": "ready"}
    assert "g4_problem" not in store.committed
    # 标注用自己的 session；求解事务从未执行标注语句。
    assert factory.tag_sessions and all(s is not solve_db for s in factory.tag_sessions)


@pytest.mark.asyncio
async def test_swallowed_db_error_does_not_poison_solve_writeback():
    """tag_problem 吞掉 DB 错误后返回 empty —— savepoint 版本会静默回滚写回。"""
    store = _FakeStore(problem={"text": "求最小值", "revision": 1})

    async def poisoned_empty_tag(tag_db, chat_fn_, problem_text, *, taxonomy_version):
        tag_db.poison()
        return TopicTagResult(
            topics=[], queries=[], status="empty", taxonomy_version=taxonomy_version
        )

    _solve_db, _factory = await _run_solve_write_then_tag(store, poisoned_empty_tag)

    assert store.committed["g4_belief"] == {"status": "ready"}
    assert "g4_problem" not in store.committed


@pytest.mark.asyncio
async def test_dbapi_error_in_tagger_does_not_poison_solve_writeback():
    store = _FakeStore(problem={"text": "求最小值", "revision": 1})

    async def raising_tag(tag_db, chat_fn_, problem_text, *, taxonomy_version):
        tag_db.poison()
        raise DBAPIError("SELECT broken", {}, Exception("current transaction is aborted"))

    _solve_db, _factory = await _run_solve_write_then_tag(store, raising_tag)

    assert store.committed["g4_belief"] == {"status": "ready"}
    assert "g4_problem" not in store.committed


@pytest.mark.asyncio
async def test_tagger_timeout_does_not_poison_solve_writeback(monkeypatch):
    """8s 超时（wait_for 取消）不得留下 invalid session 影响求解 commit。"""
    store = _FakeStore(problem={"text": "求最小值", "revision": 1})
    monkeypatch.setattr(SocraticSolverExecutor, "_TOPIC_TAG_TIMEOUT_S", 0.01)

    async def slow_tag(tag_db, chat_fn_, problem_text, *, taxonomy_version):
        await asyncio.sleep(5)  # 被 wait_for 取消

    _solve_db, factory = await _run_solve_write_then_tag(store, slow_tag)

    assert store.committed["g4_belief"] == {"status": "ready"}
    assert "g4_problem" not in store.committed
    assert all(session.closed for session in factory.tag_sessions)


@pytest.mark.asyncio
async def test_merge_phase_failure_does_not_poison_solve_writeback():
    store = _FakeStore(problem={"text": "求最小值", "revision": 1})

    async def ok_tag(tag_db, chat_fn_, problem_text, *, taxonomy_version):
        return TopicTagResult(
            topics=[TopicTag("cnm_h252", "均值", 0.9, "E(X)")],
            queries=["均值 教材"],
            status="ok",
            taxonomy_version=taxonomy_version,
        )

    _solve_db, factory = await _run_solve_write_then_tag(
        store, ok_tag, commit_error=True
    )

    # 写回 session commit 失败只丢弃标注；求解 belief 仍落库。
    assert store.committed["g4_belief"] == {"status": "ready"}
    assert "g4_problem" not in store.committed
    # Phase 1 + Phase 2 各一个 session。
    assert len(factory.tag_sessions) == 2


# --------------------------------------------------------------------------- #
# (d) 成功合并且只重写 topics
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_tag_and_merge_plan_only_rewrites_topics():
    store = _FakeStore(
        problem={
            "text": "求最小值",
            "revision": 3,
            "topics": [{"code": "old", "name": "旧"}],
            "topic_queries": ["旧查询"],
        }
    )
    factory = FakeSessionFactory(store)

    async def fake_tag(*args, **kwargs):
        return TopicTagResult(
            topics=[TopicTag("cnm_h252", "均值", 0.9, "E(X)")],
            queries=["均值 教材"],
            status="ok",
            taxonomy_version="v1",
        )

    await SocraticSolverExecutor._tag_and_merge_plan(
        factory, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=fake_tag
    )

    # Phase 1 读 + Phase 2 写，各一个独立 session。
    assert len(factory.tag_sessions) == 2
    problem = store.committed["g4_problem"]
    assert problem["text"] == "求最小值"
    assert problem["revision"] == 3
    assert problem["topics"][0]["code"] == "cnm_h252"
    assert problem["topic_queries"] == ["均值 教材"]


# --------------------------------------------------------------------------- #
# (e) 空 / error 结果保留旧 tags；非 v4 会话不标注
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["empty", "error"])
async def test_empty_or_error_tag_result_keeps_previous_tags(status):
    store = _FakeStore(
        problem={"text": "求最小值", "topics": [{"code": "old"}], "topic_queries": ["旧"]}
    )
    factory = FakeSessionFactory(store)

    async def empty_tag(*args, **kwargs):
        return TopicTagResult(topics=[], queries=[], status=status, taxonomy_version="v1")

    await SocraticSolverExecutor._tag_and_merge_plan(
        factory, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=empty_tag
    )

    # 只有 Phase 1（读+标注）；没有 topics 就不开写 session。
    assert len(factory.tag_sessions) == 1
    assert store.committed == {}


@pytest.mark.asyncio
async def test_non_v4_session_skips_tagging():
    calls: list[str] = []
    store = _FakeStore(engine_name="socratic_v2", problem={"text": "求最小值"})
    factory = FakeSessionFactory(store)

    async def fake_tag(*args, **kwargs):
        calls.append("tagged")
        return TopicTagResult(status="ok")

    await SocraticSolverExecutor._tag_and_merge_plan(
        factory, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=fake_tag
    )

    assert calls == []
    assert store.committed == {}


# --------------------------------------------------------------------------- #
# (f) 引擎 topic 解析 helper
# --------------------------------------------------------------------------- #


def _st_with_topics(topics):
    return {"problem": {"text": "题", "topics": topics}}


def test_plan_topics_flag_off_returns_none_even_with_topics():
    st = _st_with_topics([{"code": "cnm_h252", "name": "均值", "confidence": 0.9}])
    assert engine._plan_topics(st, enabled=False) is None


def test_plan_topics_flag_on_returns_dicts_with_code():
    st = _st_with_topics([{"code": "cnm_h252", "name": "均值", "confidence": 0.9}])
    assert engine._plan_topics(st, enabled=True) == [
        {"code": "cnm_h252", "name": "均值", "confidence": 0.9}
    ]


def test_plan_topics_ignores_malformed_entries():
    st = _st_with_topics(
        [
            None,
            "cnm_bad",
            {},
            {"code": "   "},
            {"name": "没有 code"},
            {"code": "cnm_h253", "name": "方差", "confidence": 0.5},
        ]
    )
    assert engine._plan_topics(st, enabled=True) == [
        {"code": "cnm_h253", "name": "方差", "confidence": 0.5}
    ]


@pytest.mark.parametrize(
    "problem",
    [
        {},
        {"topics": None},
        {"topics": []},
        {"topics": [{"name": "无 code"}]},
    ],
)
def test_plan_topics_returns_none_without_valid_topics(problem):
    assert engine._plan_topics({"problem": problem}, enabled=True) is None


def test_plan_confident_topics_drops_low_confidence():
    """F4：<0.6 的 tag 只留在 plan 缓存，不能进入检索/回溯的 topic 参数。"""
    st = _st_with_topics(
        [
            {"code": "cnm_weak", "name": "弱", "confidence": 0.2},
            {"code": "cnm_strong", "name": "强", "confidence": 0.9},
            {"code": "cnm_none", "name": "无置信度"},
        ]
    )

    assert engine._plan_confident_topics(st, enabled=True) == [
        {"code": "cnm_strong", "name": "强", "confidence": 0.9}
    ]


def test_plan_confident_topics_with_only_weak_returns_none():
    st = _st_with_topics([{"code": "cnm_weak", "name": "弱", "confidence": 0.2}])
    assert engine._plan_confident_topics(st, enabled=True) is None


def test_plan_confident_topics_flag_off_returns_none():
    st = _st_with_topics([{"code": "cnm_strong", "confidence": 0.9}])
    assert engine._plan_confident_topics(st, enabled=False) is None


def test_plan_topic_queries_reads_cached_queries_max_two():
    st = {
        "problem": {
            "text": "题",
            "topic_queries": ["第一条 教材", "", 3, "第二条 教材", "第三条 教材"],
        }
    }

    assert engine._plan_topic_queries(st, enabled=True) == ["第一条 教材", "第二条 教材"]


@pytest.mark.parametrize(
    "problem",
    [{}, {"topic_queries": None}, {"topic_queries": []}, {"topic_queries": "不是列表"}],
)
def test_plan_topic_queries_returns_none_without_usable_queries(problem):
    assert engine._plan_topic_queries({"problem": problem}, enabled=True) is None


def test_plan_topic_queries_flag_off_returns_none():
    st = {"problem": {"text": "题", "topic_queries": ["数学期望 教材"]}}
    assert engine._plan_topic_queries(st, enabled=False) is None


# --------------------------------------------------------------------------- #
# (g) Task 12：后台标注与请求侧 plan persist 的竞态
# --------------------------------------------------------------------------- #


class _PersistRow:
    def __init__(self, rev, topics, queries) -> None:
        self.rev = rev
        self.topics = topics
        self.queries = queries


class _NoopSavepoint:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


class _PersistResult:
    def __init__(self, row: _PersistRow) -> None:
        self._row = row

    def first(self) -> _PersistRow:
        return self._row


class _PersistDB:
    """`engine._persist` 的假 DB：只关心 `g4_problem` 标注读取。"""

    def __init__(
        self,
        *,
        rev=None,
        topics=None,
        queries=None,
        read_error: bool = False,
    ) -> None:
        self.rev = rev
        self.topics = topics
        self.queries = queries
        self.read_error = read_error
        self.selects = 0
        self.commits = 0
        self.select_sql = ""

    def begin_nested(self):
        return _NoopSavepoint()

    @property
    def no_autoflush(self):
        import contextlib

        return contextlib.nullcontext()

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "->>'revision'" in sql:
            self.selects += 1
            self.select_sql = sql
            if self.read_error:
                raise RuntimeError("select failed")
            return _PersistResult(_PersistRow(self.rev, self.topics, self.queries))
        return None

    async def commit(self) -> None:
        self.commits += 1


class _RollbackSavepoint:
    """真实 PostgreSQL SAVEPOINT 语义：只回滚 savepoint 内的改动与 aborted 标记。"""

    def __init__(self, db: "_PoisoningPersistDB") -> None:
        self.db = db

    async def __aenter__(self):
        self.db.savepoints += 1
        self._pending = dict(self.db.pending)
        self._aborted = self.db.aborted
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            self.db.pending = self._pending
            self.db.aborted = self._aborted
        return False


class _PoisoningPersistDB:
    """模拟 PostgreSQL：语句错误中止整条事务，savepoint 之外无法恢复。"""

    def __init__(self) -> None:
        self.pending: dict = {}
        self.committed: dict = {}
        self.aborted = False
        self.savepoints = 0
        self.commits = 0

    def begin_nested(self):
        return _RollbackSavepoint(self)

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "->>'revision'" in sql:
            # 语句错误 → 事务被中止（即使 Python 捕获异常也救不回）。
            self.aborted = True
            raise DBAPIError(
                "SELECT", {}, Exception("current transaction is aborted")
            )
        if "UPDATE tutor_sessions" in sql:
            if self.aborted:
                # aborted 事务上的后续语句一律失败。
                raise DBAPIError(
                    "UPDATE", {}, Exception("current transaction is aborted")
                )
            self.pending.update(json.loads((params or {}).get("payload") or "{}"))
            return None
        return None

    async def commit(self) -> None:
        if self.aborted:
            # PostgreSQL：COMMIT 在 aborted 事务上成功但静默回滚。
            self.pending = {}
            return
        self.committed.update(self.pending)
        self.commits += 1


class _PersistCtx:
    def __init__(self, db) -> None:
        self.db = db
        self.rag = None


class _PersistSession:
    def __init__(self) -> None:
        self.id = SESSION_ID
        self.plan: dict = {"engine": "guided_v4"}


class _RecordingExecutor:
    def __init__(self) -> None:
        self.payloads: list[dict] = []

    async def _write_plan_merge(self, db, session_id, payload):
        # 深拷贝：便于断言调用瞬间的 payload，不受后续原地修改影响。
        self.payloads.append(json.loads(json.dumps(payload, default=str)))


class _WritingExecutor(_RecordingExecutor):
    """把 `_write_plan_merge` 落到假 DB 上，模拟真实的 UPDATE + commit。"""

    async def _write_plan_merge(self, db, session_id, payload):
        await super()._write_plan_merge(db, session_id, payload)
        from sqlalchemy import text

        await db.execute(
            text(
                "UPDATE tutor_sessions "
                "SET plan = coalesce(plan, '{}'::jsonb) || CAST(:payload AS jsonb) "
                "WHERE id = :sid"
            ),
            {
                "payload": json.dumps(payload, ensure_ascii=False, default=str),
                "sid": session_id,
            },
        )


async def _run_persist(db: _PersistDB, st: dict, keys=("problem",)):
    executor = _RecordingExecutor()
    session = _PersistSession()
    await engine._persist(executor, session, _PersistCtx(db), st, keys)
    return executor, session


async def _ok_tag(tag_db, chat_fn_, problem_text, *, taxonomy_version):
    return TopicTagResult(
        topics=[TopicTag("cnm_h252", "均值", 0.9, "E(X)")],
        queries=["均值 教材"],
        status="ok",
        taxonomy_version=taxonomy_version,
    )


@pytest.mark.asyncio
async def test_bg_tag_phase2_merges_only_annotation_keys():
    """Phase 2 只合并 topics/topic_queries：并发写入的 focus 必须存活。"""
    store = _FakeStore(
        problem={"text": "求最小值", "revision": 1, "sub_questions": []}
    )
    factory = FakeSessionFactory(store)

    async def tag_after_concurrent_edit(tag_db, chat_fn_, problem_text, *, taxonomy_version):
        # 标注进行中，请求侧在同一行写入了 focus。
        store.problem["focus"] = "先配方"
        return await _ok_tag(
            tag_db, chat_fn_, problem_text, taxonomy_version=taxonomy_version
        )

    await SocraticSolverExecutor._tag_and_merge_plan(
        factory, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=tag_after_concurrent_edit
    )

    problem = store.committed["g4_problem"]
    assert problem["revision"] == 1
    assert problem["text"] == "求最小值"
    assert problem["sub_questions"] == []
    assert problem["focus"] == "先配方"  # 并发写入不被 Phase 2 覆盖
    assert problem["topics"][0]["code"] == "cnm_h252"
    assert problem["topic_queries"] == ["均值 教材"]


@pytest.mark.asyncio
async def test_persist_preserves_same_revision_tags():
    db = _PersistDB(
        rev="1",
        topics=[{"code": "cnm_h252", "name": "均值", "confidence": 0.9, "evidence": "E(X)"}],
        queries=["均值 教材"],
    )
    st = {
        "problem": {
            "revision": 1,
            "text": "题面",
            "focus": "本轮编辑",
            "sub_questions": [],
        }
    }

    executor, session = await _run_persist(db, st)

    payload = executor.payloads[0]
    problem = payload["g4_problem"]
    # 本轮 st 的键优先
    assert problem["text"] == "题面"
    assert problem["focus"] == "本轮编辑"
    assert problem["revision"] == 1
    # 同 revision 的后台标注被补回
    assert problem["topics"][0]["code"] == "cnm_h252"
    assert problem["topic_queries"] == ["均值 教材"]
    # 写回走的是普通 JSONB 合并，commit 一次
    assert db.commits == 1
    assert session.plan["g4_problem"]["topics"][0]["code"] == "cnm_h252"


@pytest.mark.asyncio
async def test_persist_annotation_read_locks_row_for_whole_write():
    """读→写之间不能留窗口：SELECT 必须 FOR UPDATE 锁到 commit。"""
    db = _PersistDB(rev="1", topics=[{"code": "cnm_h252"}], queries=["均值 教材"])
    st = {"problem": {"revision": 1, "text": "题面", "sub_questions": []}}

    await _run_persist(db, st)

    assert "for update" in db.select_sql.lower()


@pytest.mark.asyncio
async def test_persist_does_not_preserve_across_revision():
    db = _PersistDB(
        rev="1",
        topics=[{"code": "cnm_h252", "name": "均值", "confidence": 0.9, "evidence": "E(X)"}],
        queries=["均值 教材"],
    )
    st = {"problem": {"revision": 2, "text": "换了一道题", "sub_questions": []}}

    executor, _session = await _run_persist(db, st)

    problem = executor.payloads[0]["g4_problem"]
    assert problem["revision"] == 2
    assert "topics" not in problem
    assert "topic_queries" not in problem


@pytest.mark.asyncio
async def test_persist_read_failure_degrades_safely():
    db = _PersistDB(read_error=True)
    st = {"problem": {"revision": 1, "text": "题面", "sub_questions": []}}

    executor, _session = await _run_persist(db, st)

    problem = executor.payloads[0]["g4_problem"]
    assert problem == st["problem"]
    assert "topics" not in problem
    assert db.commits == 1  # persist 本身没有被读取失败拖垮


@pytest.mark.asyncio
async def test_persist_read_error_does_not_poison_request_transaction():
    """SELECT 报错中止事务；savepoint 回滚后本轮回写仍要落库。"""
    db = _PoisoningPersistDB()
    executor = _WritingExecutor()
    session = _PersistSession()
    st = {"problem": {"revision": 1, "text": "题面", "sub_questions": []}}

    await engine._persist(executor, session, _PersistCtx(db), st, ("problem",))

    # 读取被单独放进 savepoint，失败只回滚这一次读。
    assert db.savepoints == 1
    assert db.aborted is False
    # 请求事务未被毒化：普通写入 + commit 仍然生效。
    assert db.commits == 1
    assert db.committed["g4_problem"] == st["problem"]
    assert "topics" not in db.committed["g4_problem"]
    assert executor.payloads[0]["g4_problem"] == st["problem"]


@pytest.mark.asyncio
async def test_persist_flag_off_payload_unchanged():
    """flag 关：DB 没有任何标注 → payload 与 st 完全一致。"""
    db = _PersistDB(rev="1", topics=None, queries=None)
    st = {"problem": {"revision": 1, "text": "题面", "sub_questions": []}}

    executor, _session = await _run_persist(db, st)

    assert executor.payloads[0]["g4_problem"] == st["problem"]
    assert executor.payloads[0]["stage"] == ""
    assert executor.payloads[0]["phase"] == "guiding"


@pytest.mark.asyncio
async def test_persist_partial_keys_skips_annotation_read():
    """不含 g4_problem 的部分 persist 不做额外读。"""
    db = _PersistDB(rev="1", topics=[{"code": "cnm_h252"}], queries=["均值 教材"])
    st = {"dialogue": {"state": "guiding"}}

    executor, _session = await _run_persist(db, st, ("dialogue",))

    assert db.selects == 0
    assert "g4_problem" not in executor.payloads[0]


@pytest.mark.asyncio
async def test_persist_keeps_request_authored_topics():
    """本轮 payload 已有非空 topics 时，不被 DB 旧标注覆盖。"""
    db = _PersistDB(
        rev="1",
        topics=[{"code": "old", "name": "旧"}],
        queries=["旧查询"],
    )
    st = {
        "problem": {
            "revision": 1,
            "text": "题面",
            "sub_questions": [],
            "topics": [{"code": "new", "name": "新"}],
        }
    }

    executor, _session = await _run_persist(db, st)

    problem = executor.payloads[0]["g4_problem"]
    assert problem["topics"] == [{"code": "new", "name": "新"}]
    assert "topic_queries" not in problem


# --------------------------------------------------------------------------- #
# (h) F5：`_commit_plan_safely` 的整列提交同样不得擦掉后台标注
# --------------------------------------------------------------------------- #


class _CommitSession:
    def __init__(self, plan: dict) -> None:
        import uuid

        self.id = uuid.UUID(SESSION_ID)
        self.plan = plan


class _CommitCtx:
    def __init__(self, db) -> None:
        self.db = db
        self.rag = None


async def _run_commit_safely(db, plan: dict, monkeypatch) -> _CommitSession:
    # 假 session 没有 SQLAlchemy instrumentation；本测试只关心标注保留。
    monkeypatch.setattr(
        SocraticSolverExecutor, "_touch_plan", staticmethod(lambda session: None)
    )
    session = _CommitSession(plan)
    executor = SocraticSolverExecutor()
    await executor._commit_plan_safely(session, _CommitCtx(db))
    return session


@pytest.mark.asyncio
async def test_commit_plan_safely_preserves_same_revision_tags(monkeypatch):
    db = _PersistDB(
        rev="1",
        topics=[{"code": "cnm_h252", "name": "均值", "confidence": 0.9}],
        queries=["均值 教材"],
    )
    plan = {
        "engine": "guided_v4",
        "g4_problem": {"revision": 1, "text": "题面", "sub_questions": []},
        "g4_dialogue": {"state": "guiding"},
    }

    session = await _run_commit_safely(db, plan, monkeypatch)

    problem = session.plan["g4_problem"]
    assert problem["text"] == "题面"
    assert problem["topics"][0]["code"] == "cnm_h252"
    assert problem["topic_queries"] == ["均值 教材"]
    assert db.selects == 1
    assert "for update" in db.select_sql.lower()
    assert db.commits == 1


@pytest.mark.asyncio
async def test_commit_plan_safely_does_not_preserve_across_revision(monkeypatch):
    db = _PersistDB(
        rev="1",
        topics=[{"code": "cnm_h252", "name": "均值", "confidence": 0.9}],
        queries=["均值 教材"],
    )
    plan = {
        "engine": "guided_v4",
        "g4_problem": {"revision": 2, "text": "换了一道题", "sub_questions": []},
    }

    session = await _run_commit_safely(db, plan, monkeypatch)

    assert "topics" not in session.plan["g4_problem"]
    assert "topic_queries" not in session.plan["g4_problem"]
    assert db.commits == 1


@pytest.mark.asyncio
async def test_commit_plan_safely_read_failure_keeps_in_memory_plan(monkeypatch):
    db = _PersistDB(read_error=True)
    plan = {
        "engine": "guided_v4",
        "g4_problem": {"revision": 1, "text": "题面", "sub_questions": []},
    }

    session = await _run_commit_safely(db, plan, monkeypatch)

    assert session.plan["g4_problem"] == plan["g4_problem"]
    assert db.commits == 1
