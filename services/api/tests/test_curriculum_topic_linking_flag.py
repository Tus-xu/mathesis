"""Task 8：课标标注 feature flag、后台标注与引擎 topics 接线。

覆盖：
- `settings.curriculum_topic_linking` 默认关闭（关 = 旧检索/回溯行为不变）；
- `merge_topic_tags` 只改 `g4_problem`（保留同层其它键）；
- 后台标注失败（tagger 抛异常）不破坏写回，不追加任何 plan 更新；
- DB 级失败（事务被中毒）被 savepoint 隔离，回滚只回滚标注，后续 commit 仍持久化
  求解写回（不是 solve failed）；
- 空 / error 标注结果保留旧 tags；
- 非 guided_v4 会话不标注；
- 引擎 `_plan_topics`：flag 关 → None（即使 plan 里有旧 topics）；flag 开 →
  只返回带非空 `code` 的 dict，坏条目忽略。

除 savepoint 语义 fake 外不连数据库、不调用外部 API：FakeDB / fake tagger。
"""

from __future__ import annotations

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
# Fake DB：区分 SELECT plan 与 UPDATE plan 两类 SQL，并模拟 SAVEPOINT 回滚。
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


class _FakeSavepoint:
    """模拟 PostgreSQL SAVEPOINT：异常时回滚快照，正常退出则保留。"""

    def __init__(self, db: "FakeBgDB") -> None:
        self._db = db
        self._snapshot: dict | None = None
        self._aborted_snapshot = False

    async def __aenter__(self) -> "_FakeSavepoint":
        self._snapshot = dict(self._db.pending)
        self._aborted_snapshot = self._db.aborted
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            # ROLLBACK TO SAVEPOINT：撤销本 savepoint 内的写入并恢复正常事务状态。
            self._db.pending = dict(self._snapshot or {})
            self._db.aborted = self._aborted_snapshot
            self._db.savepoints_rolled_back += 1
        return False


class FakeBgDB:
    def __init__(self, *, engine_name: str = "guided_v4", problem: dict | None = None) -> None:
        self.engine_name = engine_name
        self.problem = problem
        self.calls: list[tuple[str, dict | None]] = []
        self.pending: dict = {}
        self.committed: dict = {}
        self.aborted = False
        self.savepoints_rolled_back = 0

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.calls.append((sql, params))
        if "UPDATE tutor_sessions" in sql:
            payload = json.loads((params or {}).get("payload") or "{}")
            self.pending.update(payload)
            return None
        return _FakeResult(_FakeRow(self.engine_name, self.problem))

    def begin_nested(self) -> _FakeSavepoint:
        return _FakeSavepoint(self)

    def poison(self) -> None:
        """模拟一条语句错误：PostgreSQL 会中止整条事务。"""
        self.aborted = True

    async def commit(self) -> None:
        if self.aborted:
            raise RuntimeError("transaction is aborted")
        self.committed = dict(self.pending)

    def updates(self) -> list[dict]:
        """返回所有 plan merge 的 payload（JSON 已解码）。"""
        payloads = []
        for sql, params in self.calls:
            if "UPDATE tutor_sessions" in sql:
                payloads.append(json.loads((params or {}).get("payload") or "{}"))
        return payloads


async def _noop_chat(messages, *, temperature, max_tokens, thinking, scene):
    return None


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
# (c) 后台标注失败不破坏写回
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_bg_topic_tag_failure_does_not_break_writeback():
    db = FakeBgDB(problem={"text": "求最小值", "revision": 1})
    executor = SocraticSolverExecutor()

    async def boom(*args, **kwargs):
        raise RuntimeError("tagger down")

    # 模拟写回顺序：belief 先落，标注后跑且必须吞掉异常。
    await SocraticSolverExecutor._write_plan_merge(
        db, SESSION_ID, {"g4_belief": {"status": "ready"}}
    )
    await executor._tag_and_merge_plan(
        db, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=boom
    )

    updates = db.updates()
    assert updates and updates[0]["g4_belief"] == {"status": "ready"}
    # 标注失败绝不写 g4_problem（旧 tags / 旧题面原样保留）
    assert all("g4_problem" not in payload for payload in updates)


@pytest.mark.asyncio
async def test_db_level_tag_failure_isolated_by_savepoint():
    """DB 级标注失败只回滚 savepoint，绝不拖垮已验证的求解写回。

    PostgreSQL 中语句错误会中止整条事务（Python catch 无法恢复）；若标注与求解共用
    事务却不隔离，后续 commit 会回滚 belief，表现为 solve_failed。这里用带 savepoint
    语义的 fake 复现：标注把会话标成 aborted 后抛 DBAPIError，helper 必须让
    savepoint 回滚并恢复事务，调用方随后的 commit 仍持久化 belief。
    """
    db = FakeBgDB(problem={"text": "求最小值", "revision": 1})
    executor = SocraticSolverExecutor()

    async def poisoned_tag(db_, chat_fn_, problem_text, *, taxonomy_version):
        # 模拟一条语句导致事务中止（asyncpg：整条事务进入 aborted 状态）。
        db_.poison()
        raise DBAPIError(
            "SELECT broken", {}, Exception("current transaction is aborted")
        )

    await SocraticSolverExecutor._write_plan_merge(
        db, SESSION_ID, {"g4_belief": {"status": "ready"}}
    )
    await executor._tag_and_merge_plan(
        db, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=poisoned_tag
    )

    # savepoint 回滚恢复事务；调用方的 commit 成功持久化 belief，且没有 solve_failed。
    await db.commit()
    assert db.aborted is False
    assert db.savepoints_rolled_back == 1
    assert db.committed["g4_belief"] == {"status": "ready"}
    assert "g4_problem" not in db.committed
    assert "solve_failed" not in db.committed


# --------------------------------------------------------------------------- #
# (d) 成功合并且只重写 topics
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_tag_and_merge_plan_only_rewrites_topics():
    db = FakeBgDB(
        problem={
            "text": "求最小值",
            "revision": 3,
            "topics": [{"code": "old", "name": "旧"}],
            "topic_queries": ["旧查询"],
        }
    )

    async def fake_tag(*args, **kwargs):
        return TopicTagResult(
            topics=[TopicTag("cnm_h252", "均值", 0.9, "E(X)")],
            queries=["均值 教材"],
            status="ok",
            taxonomy_version="v1",
        )

    await SocraticSolverExecutor._tag_and_merge_plan(
        db, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=fake_tag
    )

    updates = db.updates()
    assert len(updates) == 1
    problem = updates[0]["g4_problem"]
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
    db = FakeBgDB(
        problem={"text": "求最小值", "topics": [{"code": "old"}], "topic_queries": ["旧"]}
    )

    async def empty_tag(*args, **kwargs):
        return TopicTagResult(topics=[], queries=[], status=status, taxonomy_version="v1")

    await SocraticSolverExecutor._tag_and_merge_plan(
        db, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=empty_tag
    )

    assert db.updates() == []


@pytest.mark.asyncio
async def test_non_v4_session_skips_tagging():
    calls: list[str] = []
    db = FakeBgDB(engine_name="socratic_v2", problem={"text": "求最小值"})

    async def fake_tag(*args, **kwargs):
        calls.append("tagged")
        return TopicTagResult(status="ok")

    await SocraticSolverExecutor._tag_and_merge_plan(
        db, SESSION_ID, "求最小值", chat_fn=_noop_chat, tag_fn=fake_tag
    )

    assert calls == []
    assert db.updates() == []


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
