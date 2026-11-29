"""teaching_agent_v1 入口集成与读题旁路测试（Task 7）。

不连真实数据库/模型：用 fake DB / fake executor 验证：
- 新 TA 会话写入 ``plan.engine=teaching_agent_v1`` + ``plan.ta``，跳过旧读题第一幕，
  先启动后台求解，再进入 ``enter_guided``；
- 旧 V4 新会话仍初始化 ``guided_v4`` 并走旧读题；
- TA 会话的后续消息在 V4 / policy 分支之前路由到 ``handle_message``；
- 会话状态快照对 TA 返回 ``public_snapshot``，不泄露私有交互规格；
- 开关关闭时保持旧链路。
"""

from __future__ import annotations

import contextlib
import uuid

import pytest

from app.config import settings
from app.gateway.agent_router import get_tutor_session_state
from app.skills.base import SkillContext
from app.skills.socratic_solver import policy
from app.skills.socratic_solver.main import SocraticSolverExecutor
from app.skills.socratic_solver.teaching_agent import engine as ta_engine

QUESTION = (
    "已知函数 f(x)=((sin x−cos x)sin2x)/sin x。"
    "（1）求定义域、最小正周期和单调递减区间；（2）求参数 m 的取值范围。"
)


class _NoopSavepoint:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeDB:
    def __init__(self, session=None):
        self.session = session
        self.added: list = []
        self.commit_count = 0

    def add(self, obj):
        self.added.append(obj)

    def begin_nested(self):
        return _NoopSavepoint()

    @property
    def no_autoflush(self):
        return contextlib.nullcontext()

    async def flush(self):
        return None

    async def commit(self):
        self.commit_count += 1

    async def rollback(self):
        return None

    async def execute(self, *args, **kwargs):
        class _Result:
            def __init__(self, session):
                self._session = session

            def scalar_one_or_none(self):
                return self._session

        return _Result(self.session)


class FakeCtx:
    def __init__(self):
        self.user_id = str(uuid.uuid4())
        self.user_role = "student"
        self.conversation_id = str(uuid.uuid4())
        self.request_id = "test"
        self.db = FakeDB()
        self.rag = None
        self.llm = None
        self.message_id = "msg-entry"


class FakeSession:
    def __init__(self, plan):
        self.id = "00000000-0000-0000-0000-000000000007"
        self.plan = plan
        self.question_text = "题"
        self.status = "active"
        self.completed_at = None
        self.user_id = "user-1"


async def _collect(gen):
    return [event async for event in gen]


def _make_ctx() -> SkillContext:
    ctx = SkillContext(
        user_id=str(uuid.uuid4()),
        user_role="student",
        conversation_id=str(uuid.uuid4()),
        request_id="test",
        db=FakeDB(),
    )
    return ctx


@pytest.fixture(autouse=True)
def _default_flags(monkeypatch):
    monkeypatch.setattr(settings, "teaching_agent_enabled", False)
    monkeypatch.setattr(settings, "guided_engine_v4", False)


async def test_new_ta_session_sets_engine_and_skips_reading_act1(monkeypatch):
    monkeypatch.setattr(settings, "teaching_agent_enabled", True)
    monkeypatch.setattr(settings, "guided_engine_v4", True)  # TA 优先于 V4

    reading_calls: list = []
    solve_calls: list = []
    ta_calls: list = []

    async def fake_reading(self, session, ctx, *, image_file_ids=None):
        reading_calls.append(session)
        if False:  # pragma: no cover - async generator 形状
            yield {}

    def fake_launch(self, session, question, draft, ctx, *, thinking, image_file_ids):
        solve_calls.append(question)

    async def fake_enter_guided(executor, session, ctx, meta):
        ta_calls.append(session)
        yield {"type": "token", "data": {"text": "我们从第一个问题开始。"}}

    monkeypatch.setattr(SocraticSolverExecutor, "_emit_reading_act1", fake_reading)
    monkeypatch.setattr(SocraticSolverExecutor, "_launch_background_solve", fake_launch)
    monkeypatch.setattr(ta_engine, "enter_guided", fake_enter_guided)

    executor = SocraticSolverExecutor()
    ctx = _make_ctx()
    meta: dict = {}
    events = await _collect(executor._new_problem(QUESTION, ctx, meta))

    session = ctx.db.added[0]
    assert session.plan["engine"] == ta_engine.ENGINE
    assert session.plan["ta"]["engine"] == ta_engine.ENGINE
    assert session.plan["ta"]["problem"]["text"] == QUESTION
    # 旧读题第一幕被跳过；后台求解先启动，然后进入 TA 首回合。
    assert reading_calls == []
    assert solve_calls == [QUESTION]
    assert ta_calls == [session]
    assert any(e["type"] == "token" and "第一个问题" in e["data"]["text"] for e in events)
    start_cards = [
        e["data"]
        for e in events
        if e["type"] == "card" and e["data"].get("card_type") == "socratic_start"
    ]
    assert start_cards and start_cards[0].get("engine") == ta_engine.ENGINE
    assert start_cards[0].get("stage") != policy.STAGE_READING
    # 旧读题状态不写入 TA 会话
    assert session.plan.get("reading", {}).get("act") != 1
    assert session.plan.get("stage") != policy.STAGE_READING


async def test_old_v4_session_still_uses_reading_and_is_untouched(monkeypatch):
    monkeypatch.setattr(settings, "teaching_agent_enabled", False)
    monkeypatch.setattr(settings, "guided_engine_v4", True)

    reading_calls: list = []
    solve_calls: list = []

    async def fake_reading(self, session, ctx, *, image_file_ids=None):
        reading_calls.append(session)
        yield {"type": "token", "data": {"text": "读题第一幕"}}

    def fake_launch(self, session, question, draft, ctx, *, thinking, image_file_ids):
        solve_calls.append(question)

    monkeypatch.setattr(SocraticSolverExecutor, "_emit_reading_act1", fake_reading)
    monkeypatch.setattr(SocraticSolverExecutor, "_launch_background_solve", fake_launch)

    executor = SocraticSolverExecutor()
    ctx = _make_ctx()
    events = await _collect(executor._new_problem(QUESTION, ctx, {}))

    session = ctx.db.added[0]
    assert session.plan["engine"] == "guided_v4"
    assert "ta" not in session.plan
    assert reading_calls == [session]
    assert solve_calls == [QUESTION]
    assert session.plan["reading"]["act"] == 1
    assert any(e["type"] == "token" and e["data"]["text"] == "读题第一幕" for e in events)


async def test_followup_routes_to_ta_before_v4_and_policy(monkeypatch):
    ta_calls: list = []
    v4_calls: list = []

    async def fake_ta_handle(executor, session, message, tutor_action, ctx, meta, **kwargs):
        ta_calls.append({"message": message, "tutor_action": tutor_action, "kwargs": kwargs})
        yield {"type": "token", "data": {"text": "TA 路由命中"}}

    async def fake_v4_handle(*args, **kwargs):
        v4_calls.append(1)
        yield {"type": "token", "data": {"text": "V4 不应命中"}}

    monkeypatch.setattr(ta_engine, "handle_message", fake_ta_handle)
    import app.skills.socratic_solver.guided_v4.engine as v4_engine

    monkeypatch.setattr(v4_engine, "handle_followup", fake_v4_handle)

    plan = ta_engine.initial_plan_payload(QUESTION)
    # 故意把 stage 设成 guiding：若先走 V4 分支会被 is_v4_session 截走。
    plan["stage"] = "guiding"
    session = FakeSession(plan)
    ctx = _make_ctx()
    executor = SocraticSolverExecutor()
    events = await _collect(
        executor._followup(
            session,
            "定义域是 x≠kπ",
            "attempt",
            ctx,
            {},
            client_msg_id="msg-ta-1",
            tutor_interaction=None,
            attachment_text="",
            image_file_ids=[],
        )
    )

    assert [e["data"]["text"] for e in events if e["type"] == "token"] == ["TA 路由命中"]
    assert ta_calls and ta_calls[0]["message"] == "定义域是 x≠kπ"
    assert ta_calls[0]["tutor_action"] == "attempt"
    assert ta_calls[0]["kwargs"]["client_msg_id"] == "msg-ta-1"
    assert v4_calls == []
    # policy.ensure_state 仍是幂等初始化，不改变 TA 引擎标记
    assert session.plan["engine"] == ta_engine.ENGINE


async def test_snapshot_returns_ta_state_for_ta_session():
    plan = ta_engine.initial_plan_payload(QUESTION)
    st = plan["ta"]
    st["focus"] = "第(1)问·定义域"
    st["pending_interaction"] = {
        "form": "choice",
        "prompt": "选一个方向",
        "spec": {
            "options": [{"id": "a", "text": "先展开 sin2x"}, {"id": "b", "text": "先看分母"}],
            "correct_ids": ["b"],
            "_correct": "b",
        },
        "allow_text_fallback": True,
        "private": {"correct_ids": ["b"], "rubric": "内部"},
    }
    session = FakeSession(plan)
    db = FakeDB(session=session)

    response = await get_tutor_session_state(
        str(uuid.UUID(session.id)),
        current_user={"sub": "user-1"},
        db=db,
    )

    data = response.data
    assert data["engine"] == ta_engine.ENGINE
    assert data["session_id"] == session.id
    assert data["focus"] == "第(1)问·定义域"
    pending = data["pending_interaction"]
    assert pending["form"] == "choice"
    blob = str(pending)
    assert "correct_ids" not in blob
    assert "private" not in pending


async def test_ta_flag_off_keeps_legacy_path(monkeypatch):
    monkeypatch.setattr(settings, "teaching_agent_enabled", False)
    monkeypatch.setattr(settings, "guided_engine_v4", False)

    reading_calls: list = []
    solve_calls: list = []

    async def fake_reading(self, session, ctx, *, image_file_ids=None):
        reading_calls.append(session)
        yield {"type": "token", "data": {"text": "旧读题"}}

    def fake_launch(self, session, question, draft, ctx, *, thinking, image_file_ids):
        solve_calls.append(question)

    monkeypatch.setattr(SocraticSolverExecutor, "_emit_reading_act1", fake_reading)
    monkeypatch.setattr(SocraticSolverExecutor, "_launch_background_solve", fake_launch)

    executor = SocraticSolverExecutor()
    ctx = _make_ctx()
    events = await _collect(executor._new_problem(QUESTION, ctx, {}))

    session = ctx.db.added[0]
    assert "engine" not in session.plan
    assert "ta" not in session.plan
    assert reading_calls == [session]
    assert solve_calls == [QUESTION]
    assert any(e["type"] == "token" and e["data"]["text"] == "旧读题" for e in events)
