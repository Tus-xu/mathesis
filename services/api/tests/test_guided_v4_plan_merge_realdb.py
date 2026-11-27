"""F5：plan 标注保留必须在单条 SQL 内完成（真实 PostgreSQL 证据）。

re-review 已用 SQLAlchemy 2.1.6 证明旧实现失败的原因：
``Session.begin_nested()`` 进入嵌套事务时会先 ``flush()`` 本轮未提交的
``plan``（见 ``SessionTransaction._take_snapshot``），于是“Python 读 →
合并”路径读到的正是自己 tag-less 的写；``_commit_plan_safely`` 随后的整列
提交把同 revision 的后台标注擦掉。

本文件用真实 test DB（``tests/conftest.py`` 约定的 test_math_arena）锁定：
即使 ORM 里的 ``plan`` 已被 ``flag_modified`` 标脏（等价 ``_touch_plan``），
提交后 DB 仍保留同一 revision 的 ``topics`` / ``topic_queries``；换 revision、
本轮自带非空 topics 时按产品规则不保留旧标注。
"""

from __future__ import annotations

import uuid

import pytest

from app.models.tutor_session import TutorSession
from app.skills.base import SkillContext
from app.skills.socratic_solver.guided_v4 import engine
from app.skills.socratic_solver.main import SocraticSolverExecutor
from tests.test_socratic_solver import (
    _make_conv,
    _make_tutor_session,
    _make_user,
    _test_session_factory,
)

TAGS = [
    {
        "code": "cnm_h252",
        "name": "离散型随机变量的均值",
        "confidence": 0.9,
        "evidence": "E(X)",
    }
]
QUERIES = ["离散型随机变量 数学期望 教材"]
TEXT = "5个球 有放回，求 E(X)"


def _plan(*, revision: int = 1, with_tags: bool = True) -> dict:
    problem: dict = {
        "revision": revision,
        "text": TEXT,
        "source": "text",
        "sub_questions": [],
        "focus": "先算分布",
    }
    if with_tags:
        problem["topics"] = [dict(tag) for tag in TAGS]
        problem["topic_queries"] = list(QUERIES)
    return {
        "engine": "guided_v4",
        "g4_problem": problem,
        "g4_dialogue": {"state": "guiding"},
    }


def _ctx(db) -> SkillContext:
    return SkillContext(
        user_id=str(uuid.uuid4()),
        user_role="student",
        conversation_id=str(uuid.uuid4()),
        request_id="f5-realdb",
        db=db,
    )


async def _seed(*, revision: int = 1, with_tags: bool = True):
    async with _test_session_factory() as db:
        user = await _make_user(db)
        conv = await _make_conv(db, user)
        ts = await _make_tutor_session(
            db, user, conv, plan=_plan(revision=revision, with_tags=with_tags)
        )
        await db.commit()
        return ts.id


async def _db_plan(session_id) -> dict:
    async with _test_session_factory() as db:
        row = await db.get(TutorSession, session_id)
        return dict(row.plan or {})


def _stale_problem(stored: dict, *, revision: int, with_topics: bool) -> dict:
    """请求会话开始时加载的 g4_problem（后台标注可能尚未写回）。"""
    problem = dict(stored["g4_problem"])
    if not with_topics:
        problem.pop("topics", None)
        problem.pop("topic_queries", None)
    problem["revision"] = revision
    return problem


async def _commit_with_in_memory_plan(session_id, problem: dict) -> None:
    """模拟请求提交：内存 plan 缺后台标注 → _touch_plan → _commit_plan_safely。"""
    async with _test_session_factory() as db:
        row = await db.get(TutorSession, session_id)
        plan = dict(row.plan)
        plan["g4_problem"] = problem
        row.plan = plan
        SocraticSolverExecutor._touch_plan(row)
        await SocraticSolverExecutor()._commit_plan_safely(row, _ctx(db))


@pytest.mark.asyncio
async def test_commit_plan_safely_preserves_same_revision_tags_on_real_db():
    """RED 于旧实现：begin_nested 先 flush tag-less plan，读不到 tags 后擦除。"""
    session_id = await _seed()
    stored = await _db_plan(session_id)

    await _commit_with_in_memory_plan(
        session_id, _stale_problem(stored, revision=1, with_topics=False)
    )

    problem = (await _db_plan(session_id))["g4_problem"]
    assert problem["text"] == TEXT
    assert problem["focus"] == "先算分布"
    assert problem["topics"] == TAGS
    assert problem["topic_queries"] == QUERIES


@pytest.mark.asyncio
async def test_commit_plan_safely_does_not_preserve_across_revision_on_real_db():
    """换题（revision 变化）绝不复用旧标注。"""
    session_id = await _seed()
    stored = await _db_plan(session_id)

    await _commit_with_in_memory_plan(
        session_id, _stale_problem(stored, revision=2, with_topics=False)
    )

    problem = (await _db_plan(session_id))["g4_problem"]
    assert problem["revision"] == 2
    # 旧题标注不得复用（标注槽清空为 {} / [] 与 engine._plan_topics 语义一致）
    assert not problem.get("topics")
    assert not problem.get("topic_queries")


@pytest.mark.asyncio
async def test_commit_plan_safely_keeps_request_authored_topics_on_real_db():
    """本轮 payload 自带非空 topics 时，以本轮为准（不被 DB 旧标注覆盖）。"""
    session_id = await _seed()
    stored = await _db_plan(session_id)
    authored = [{"code": "cnm_new", "name": "方差", "confidence": 0.8}]

    problem = _stale_problem(stored, revision=1, with_topics=False)
    problem["topics"] = authored
    await _commit_with_in_memory_plan(session_id, problem)

    saved = (await _db_plan(session_id))["g4_problem"]
    assert saved["topics"] == authored


@pytest.mark.asyncio
async def test_persist_preserves_same_revision_tags_on_real_db():
    """engine._persist 同样走单条 SQL：dirty ORM plan 不得擦掉后台标注。"""
    session_id = await _seed()
    stored = await _db_plan(session_id)
    problem = _stale_problem(stored, revision=1, with_topics=False)
    st = engine.load_state({**stored, "g4_problem": problem})

    async with _test_session_factory() as db:
        row = await db.get(TutorSession, session_id)
        plan = dict(row.plan)
        plan["g4_problem"] = problem
        row.plan = plan
        SocraticSolverExecutor._touch_plan(row)
        await engine._persist(SocraticSolverExecutor(), row, _ctx(db), st)

    saved = (await _db_plan(session_id))["g4_problem"]
    assert saved["text"] == TEXT
    assert saved["topics"] == TAGS
    assert saved["topic_queries"] == QUERIES
