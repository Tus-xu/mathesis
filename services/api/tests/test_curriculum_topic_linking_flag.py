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
            payload = json.loads((params or {}).get("payload") or "{}")
            self.pending.update(payload)
            self.updates.append(payload)
            return None
        return _FakeResult(_FakeRow(self.store.engine_name, self.store.problem))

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
