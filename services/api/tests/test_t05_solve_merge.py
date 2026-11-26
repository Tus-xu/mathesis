"""T05 竞态回归：后台求解写回与请求提交只做 JSONB 原子合并。

第三轮复审确认：只要任一侧“读 plan → 整列 UPDATE”，就会在交错下覆盖对方刚写的
键（请求覆盖 steps / 后台覆盖 reading），并可能形成请求持锁等后台的锁环。
现在两侧都只写自己拥有的键：

- 后台：`_write_plan_merge` 写 solve 键（steps/final_answer/solve_pending/…）；
- 请求：`_commit_plan_safely` 在 solve_pending 时写运行键
  （reading/interactions/phase/…），绝不整列写 plan。

本文件用真实 test DB 锁定：两种提交顺序最终都同时保留 steps 与运行键。
"""

import asyncio
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.learning_event import LearningEvent
from app.models.tutor_session import TutorSession
from app.skills.socratic_solver.main import SocraticSolverExecutor
from tests.test_socratic_solver import (
    _ctx,
    _make_conv,
    _make_tutor_session,
    _make_user,
    _test_session_factory,
)


async def _plan_of(session_id) -> dict:
    async with _test_session_factory() as db:
        row = await db.get(TutorSession, session_id)
        return dict(row.plan or {})


@pytest.mark.asyncio
async def test_request_commit_then_background_write_keeps_both():
    """顺序 A：请求先提交运行键，后台随后提交 solve 键。"""
    async with _test_session_factory() as db:
        user = await _make_user(db)
        conv = await _make_conv(db, user)
        ts = await _make_tutor_session(
            db,
            user,
            conv,
            plan={
                "solve_pending": True,
                "steps": [],
                "phase": "opening",
                "stage": "reading",
                "reading": {"act": 1},
                "interactions": {"ix_old": {"form": "annotate", "step": 0, "spec": {}}},
            },
        )
        await db.commit()
        ctx = _ctx(db, None, user, conv)
        ex = SocraticSolverExecutor()

        # 请求本轮运行键（内存）
        ts.plan["reading"] = {"act": 2}
        ts.plan.setdefault("interactions", {})["ix_new"] = {
            "form": "restate_check",
            "step": 0,
            "spec": {},
        }
        SocraticSolverExecutor._touch_plan(ts)

        # 请求先提交（只写运行键）
        await ex._commit_plan_safely(ts, ctx)

        # 后台随后原子合并 solve 键
        async with _test_session_factory() as bg:
            await SocraticSolverExecutor._write_plan_merge(
                bg,
                str(ts.id),
                {"steps": [{"assertion": "$x=1$"}], "final_answer": "1", "solve_pending": False},
            )
            await bg.commit()

        plan = await _plan_of(ts.id)
        assert plan["steps"][0]["assertion"] == "$x=1$"
        assert plan["final_answer"] == "1"
        assert plan["solve_pending"] is False
        assert plan["reading"] == {"act": 2}
        assert "ix_old" in plan["interactions"] and "ix_new" in plan["interactions"]


@pytest.mark.asyncio
async def test_background_write_then_request_commit_keeps_both():
    """顺序 B：后台先提交 solve 键，请求随后提交运行键。"""
    async with _test_session_factory() as db:
        user = await _make_user(db)
        conv = await _make_conv(db, user)
        ts = await _make_tutor_session(
            db,
            user,
            conv,
            plan={"solve_pending": True, "steps": [], "reading": {"act": 1}},
        )
        await db.commit()
        ctx = _ctx(db, None, user, conv)
        ex = SocraticSolverExecutor()

        async with _test_session_factory() as bg:
            await SocraticSolverExecutor._write_plan_merge(
                bg,
                str(ts.id),
                {"steps": [{"assertion": "$x=1$", "reason": "解方程"}], "solve_pending": False},
            )
            await bg.commit()

        # 请求内存仍是旧 plan（无 steps）——提交时只写运行键，不得覆盖 steps
        ts.plan["reading"] = {"act": 2}
        SocraticSolverExecutor._touch_plan(ts)
        await ex._commit_plan_safely(ts, ctx)

        plan = await _plan_of(ts.id)
        assert plan["steps"][0]["assertion"] == "$x=1$"
        assert plan["solve_pending"] is False
        assert plan["reading"] == {"act": 2}
        # 提交后 refresh 让本请求看到后台 steps
        assert ts.plan["steps"][0]["assertion"] == "$x=1$"


@pytest.mark.asyncio
async def test_planning_attempt_enters_guiding_without_grading_step():
    """规划卡/规划文本以 attempt 到达：不得按第 1 步判分、不得写 socratic_step。"""
    async with _test_session_factory() as db:
        user = await _make_user(db)
        conv = await _make_conv(db, user)
        ts = await _make_tutor_session(
            db,
            user,
            conv,
            plan={
                "solve_pending": False,
                "steps": [{"assertion": "$x=1$", "reason": "解方程"}],
                "phase": "opening",
                "stage": "planning",
                "reading": {"act": 3},
            },
        )
        await db.commit()
        ctx = _ctx(db, None, user, conv)
        ex = SocraticSolverExecutor()

        async def fake_enter_guiding(self, session, ctx):
            yield {"type": "token", "data": {"text": "ENTER_GUIDING"}}

        async def must_not_grade(*args, **kwargs):
            raise AssertionError("planning attempt 不得进入步骤判答")
            yield {}  # pragma: no cover

        with (
            patch.object(
                SocraticSolverExecutor, "_enter_guiding_first_step", new=fake_enter_guiding
            ),
            patch.object(SocraticSolverExecutor, "_on_attempt", new=must_not_grade),
        ):
            events = [
                ev
                async for ev in ex._followup(
                    ts, "先求导再解方程", "attempt", ctx, {}, client_msg_id="cmid-plan"
                )
            ]

        assert any((ev.get("data") or {}).get("text") == "ENTER_GUIDING" for ev in events), events
        assert ts.current_step == 1
        rows = (
            (
                await db.execute(
                    select(LearningEvent).where(
                        LearningEvent.source_id == str(ts.id),
                        LearningEvent.event_type == "socratic_step",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert rows == [], "规划文本不得写 socratic_step"


@pytest.mark.asyncio
async def test_enter_planning_commits_runtime_before_waiting_for_solve():
    """planning 门槛必须先提交本轮运行键、释放行锁，再等待后台写回。"""
    async with _test_session_factory() as db:
        user = await _make_user(db)
        conv = await _make_conv(db, user)
        ts = await _make_tutor_session(
            db,
            user,
            conv,
            plan={
                "solve_pending": True,
                "steps": [],
                "phase": "opening",
                "stage": "reading",
                "reading": {"act": 1},
            },
        )
        await db.commit()
        ctx = _ctx(db, None, user, conv)
        ex = SocraticSolverExecutor()

        # 模拟 reading act2 完成、尚未提交的运行键
        ts.plan["reading"] = {"act": 3}
        ts.plan["stage"] = "reading"
        SocraticSolverExecutor._touch_plan(ts)

        async def fake_await(self, session, ctx, *, timeout_s=150.0):
            # 等待发生前，运行键必须已经提交（否则请求持行锁等后台 → 锁环）
            async with _test_session_factory() as other:
                row = await other.get(TutorSession, session.id)
                assert (row.plan or {}).get("reading") == {"act": 3}, (
                    "等待前必须先提交运行键（释放行锁）"
                )
                await SocraticSolverExecutor._write_plan_merge(
                    other,
                    str(session.id),
                    {"steps": [{"assertion": "$x=1$", "reason": "解方程"}], "solve_pending": False},
                )
                await other.commit()
            await ctx.db.refresh(session)
            return True

        with patch.object(SocraticSolverExecutor, "_await_solve_ready", new=fake_await):
            async for _ev in ex._enter_planning(ts, ctx, {}):
                pass

        assert ts.plan["solve_pending"] is False
        assert ts.plan["steps"][0]["assertion"] == "$x=1$"
        assert ts.plan["reading"] == {"act": 3}
        assert ts.status != "degraded"


@pytest.mark.asyncio
async def test_skip_during_solve_keeps_background_steps():
    """读题卡 skip 收尾不得整列 flush 旧 plan 覆盖后台 steps。"""
    async with _test_session_factory() as db:
        user = await _make_user(db)
        conv = await _make_conv(db, user)
        ts = await _make_tutor_session(
            db,
            user,
            conv,
            plan={
                "solve_pending": True,
                "steps": [],
                "phase": "opening",
                "stage": "reading",
                "reading": {"act": 1},
            },
        )
        await db.commit()
        ctx = _ctx(db, None, user, conv)
        ex = SocraticSolverExecutor()

        async def fake_act2(self, session, ctx):
            if False:  # pragma: no cover
                yield {}

        # 后台在 skip 收尾前完成写回
        async with _test_session_factory() as bg:
            await SocraticSolverExecutor._write_plan_merge(
                bg,
                str(ts.id),
                {"steps": [{"assertion": "$x=1$"}], "solve_pending": False},
            )
            await bg.commit()

        with patch.object(SocraticSolverExecutor, "_emit_reading_act2", new=fake_act2):
            async for _ev in ex._on_skip_action(ts, "skip", ctx, {}):
                pass

        plan = await _plan_of(ts.id)
        assert plan["steps"][0]["assertion"] == "$x=1$"
        assert plan["solve_pending"] is False
        assert plan["reading"]["act"] == 2


@pytest.mark.asyncio
async def test_regenerate_restore_keeps_background_steps():
    """regenerate 收尾只恢复运行键，不得把 steps 覆盖回快照的空列表。"""
    async with _test_session_factory() as db:
        user = await _make_user(db)
        conv = await _make_conv(db, user)
        ts = await _make_tutor_session(
            db,
            user,
            conv,
            plan={
                "solve_pending": True,
                "steps": [],
                "phase": "opening",
                "stage": "reading",
                "reading": {"act": 1},
                "interactions": {"ix_old": {"form": "annotate", "step": 0, "spec": {}}},
            },
        )
        await db.commit()
        ctx = _ctx(db, None, user, conv)
        ex = SocraticSolverExecutor()
        snapshot_plan = dict(ts.plan)

        async with _test_session_factory() as bg:
            await SocraticSolverExecutor._write_plan_merge(
                bg,
                str(ts.id),
                {
                    "steps": [{"assertion": "$x=1$"}],
                    "final_answer": "1",
                    "solve_pending": False,
                },
            )
            await bg.commit()

        await ex._restore_plan_runtime(ts, ctx, snapshot_plan)

        plan = await _plan_of(ts.id)
        assert plan["steps"][0]["assertion"] == "$x=1$"
        assert plan["final_answer"] == "1"
        assert plan["solve_pending"] is False
        assert plan["reading"] == {"act": 1}
        assert "ix_old" in plan["interactions"]
