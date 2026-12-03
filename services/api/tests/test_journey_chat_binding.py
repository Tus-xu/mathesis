"""Task 2：聊天入口绑定 journey 与旅程状态卡测试。

覆盖：
- `journey_mode=True` 的新题入口：TutorSession 落库后创建 journey、写 ``plan["journey"]``，
  并在 ``socratic_start`` 之后下发 ``journey_status`` 卡；
- 未开启 journey（默认）：不创建 journey、不额外发卡（现有行为零变化）；
- TA 会话完成（``session.status=completed``）且 journey 仍在 ``guiding``：
  调用 ``advance_after_guided`` 推进到 ``guided_completed`` 并下发更新卡；
- 旅程推进失败只记日志，不阻断 TA 原回答；
- agent_router 的 ChatContext / 参数透传（journey_mode / journey_id）。

运行：cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_chat_binding.py -q
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.gateway.agent_router import ChatContext, _apply_journey_params
from app.models.conversation import Conversation
from app.models.database import async_session_factory
from app.models.tutor_session import TutorSession
from app.models.user import User
from app.services.learning_journey import (
    create_journey,
    get_latest_for_conversation,
    transition,
)
from app.skills.base import SkillContext
from app.skills.socratic_solver.main import SocraticSolverExecutor
from app.skills.socratic_solver.teaching_agent import engine as ta_engine

QUESTION = "解方程 2x+3=7"


@pytest_asyncio.fixture
async def db():
    async with async_session_factory() as session:
        yield session


async def _make_user(db) -> User:
    user = User(phone=f"138{uuid.uuid4().int % 10**8:08d}", nickname="journey-chat-test")
    db.add(user)
    await db.flush()
    return user


async def _make_conversation(db, user: User) -> Conversation:
    conversation = Conversation(user_id=user.id, active_role="student", title="旅程绑定测试")
    db.add(conversation)
    await db.flush()
    return conversation


def _ctx(db, user: User, conversation: Conversation) -> SkillContext:
    return SkillContext(
        user_id=str(user.id),
        user_role="student",
        conversation_id=str(conversation.id),
        request_id="test-journey-chat",
        db=db,
        llm=None,
        rag=None,
    )


async def _collect(gen):
    return [event async for event in gen]


def _cards(events: list[dict], card_type: str | None = None) -> list[dict]:
    cards = [e["data"] for e in events if e.get("type") == "card"]
    if card_type:
        cards = [c for c in cards if c.get("card_type") == card_type]
    return cards


@pytest.fixture
def fake_new_problem(monkeypatch):
    """隔离 LLM/后台求解：只验证 journey 绑定与卡片的编排位置。"""

    async def fake_resolve(chat_fn, *, student_message, attachment_text="", question_text=""):
        return {
            "intent": "solve",
            "problem_text": question_text or student_message,
            "reading_lead": "",
            "reading_task": "",
            "reading_focus": [],
            "n_expected": 2,
            "topic": "",
        }

    async def fake_reading(self, session, ctx, *, image_file_ids=None):
        if False:  # pragma: no cover - async generator 形状
            yield {}

    def fake_launch(self, session, question, draft, ctx, *, thinking, image_file_ids):
        return None

    monkeypatch.setattr("app.skills.socratic_solver.main.resolve_problem", fake_resolve)
    monkeypatch.setattr(SocraticSolverExecutor, "_emit_reading_act1", fake_reading)
    monkeypatch.setattr(SocraticSolverExecutor, "_launch_background_solve", fake_launch)


async def test_journey_mode_creates_journey_and_card(db, fake_new_problem):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    ctx = _ctx(db, user, conversation)

    executor = SocraticSolverExecutor()
    events = await _collect(executor.run({"question": QUESTION, "journey_mode": True}, ctx))

    cards = _cards(events, "journey_status")
    assert len(cards) == 1
    card = cards[0]
    assert card["type"] == "journey_status"
    assert card["milestone"] == "guiding"
    assert card["status"] == "active"
    assert card["journey_id"]

    # 卡片必须在 socratic_start 之后（先有引导会话，再有旅程状态）
    types = [(e.get("type"), (e.get("data") or {}).get("card_type")) for e in events]
    start_idx = types.index(("card", "socratic_start"))
    journey_idx = types.index(("card", "journey_status"))
    assert journey_idx > start_idx

    journey = await get_latest_for_conversation(db, conversation.id, user.id)
    assert journey is not None
    assert journey.problem_text == QUESTION
    assert journey.tutor_session_id is not None
    assert journey.milestone == "guiding"

    tutor_session = (
        await db.execute(select(TutorSession).where(TutorSession.id == journey.tutor_session_id))
    ).scalar_one()
    await db.refresh(tutor_session)
    assert (tutor_session.plan or {}).get("journey", {}).get("id") == str(journey.id)


async def test_journey_mode_off_creates_no_journey_or_card(db, fake_new_problem):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    ctx = _ctx(db, user, conversation)

    executor = SocraticSolverExecutor()
    events = await _collect(executor.run({"question": QUESTION}, ctx))

    assert _cards(events, "journey_status") == []
    assert await get_latest_for_conversation(db, conversation.id, user.id) is None


async def _make_ta_session(db, user: User, conversation: Conversation) -> TutorSession:
    session = TutorSession(
        user_id=user.id,
        conversation_id=conversation.id,
        question_text=QUESTION,
        status="active",
        plan={"engine": ta_engine.ENGINE},
        current_step=1,
        hint_level=0,
        attempts_on_step=0,
        hint_counts={"point": 0, "teach": 0, "bottom_out": 0},
        answer_requests=0,
        awaiting_attempt=False,
    )
    db.add(session)
    await db.flush()
    await db.commit()
    return session


@pytest.fixture
def fake_ta_completion(monkeypatch):
    async def fake_handle_message(
        executor,
        session,
        message,
        tutor_action,
        ctx,
        meta,
        *,
        tutor_interaction=None,
        client_msg_id=None,
        attachment_text="",
        image_file_ids=None,
    ):
        session.status = "completed"
        yield {"type": "token", "data": {"text": "本题的关键结论都已由你独立写出。"}}

    monkeypatch.setattr(ta_engine, "handle_message", fake_handle_message)


async def test_followup_advances_journey_after_ta_completion(db, fake_ta_completion):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    session = await _make_ta_session(db, user, conversation)
    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=session.id,
        problem_text=QUESTION,
    )
    await db.commit()
    ctx = _ctx(db, user, conversation)

    executor = SocraticSolverExecutor()
    events = await _collect(
        executor.run(
            {
                "question": "x=2",
                "tutor_action": "attempt",
                "tutor_session_id": str(session.id),
            },
            ctx,
        )
    )

    assert any(e.get("type") == "token" for e in events), "TA 原回答不得被 journey 逻辑吞掉"
    cards = _cards(events, "journey_status")
    assert len(cards) == 1
    assert cards[0]["milestone"] == "guided_completed"

    updated = await get_latest_for_conversation(db, conversation.id, user.id)
    assert updated is not None
    assert updated.id == journey.id
    assert updated.milestone == "guided_completed"


async def test_followup_without_journey_emits_no_card(db, fake_ta_completion):
    """历史 TA 会话（无 journey）：完成时不得凭空创建旅程或多发卡片。"""
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    session = await _make_ta_session(db, user, conversation)
    ctx = _ctx(db, user, conversation)

    executor = SocraticSolverExecutor()
    events = await _collect(
        executor.run(
            {
                "question": "x=2",
                "tutor_action": "attempt",
                "tutor_session_id": str(session.id),
            },
            ctx,
        )
    )

    assert any(e.get("type") == "token" for e in events)
    assert _cards(events, "journey_status") == []
    assert await get_latest_for_conversation(db, conversation.id, user.id) is None


async def test_followup_after_completed_journey_does_not_duplicate_card(db, fake_ta_completion):
    """旅程已推进到 guided_completed：后续 completed 回合不再重复发卡。"""
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    session = await _make_ta_session(db, user, conversation)
    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=session.id,
        problem_text=QUESTION,
    )
    await transition(db, journey, milestone="guided_completed")
    await db.commit()
    ctx = _ctx(db, user, conversation)

    executor = SocraticSolverExecutor()
    events = await _collect(
        executor.run(
            {
                "question": "x=2",
                "tutor_action": "attempt",
                "tutor_session_id": str(session.id),
            },
            ctx,
        )
    )

    assert any(e.get("type") == "token" for e in events)
    assert _cards(events, "journey_status") == []


async def test_followup_advance_failure_does_not_block_answer(db, fake_ta_completion, monkeypatch):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    session = await _make_ta_session(db, user, conversation)
    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=session.id,
        problem_text=QUESTION,
    )
    await db.commit()
    # rollback（失败路径）会 expire ORM 对象；先固化断言所需 ID，避免同步懒加载。
    user_id = user.id
    conversation_id = conversation.id
    journey_id = journey.id

    async def boom(*args, **kwargs):
        raise RuntimeError("journey service down")

    monkeypatch.setattr("app.services.learning_journey.advance_after_guided", boom)

    ctx = _ctx(db, user, conversation)
    executor = SocraticSolverExecutor()
    events = await _collect(
        executor.run(
            {
                "question": "x=2",
                "tutor_action": "attempt",
                "tutor_session_id": str(session.id),
            },
            ctx,
        )
    )

    assert any(e.get("type") == "token" for e in events)
    assert _cards(events, "journey_status") == []
    still = await get_latest_for_conversation(db, conversation_id, user_id)
    assert still is not None and still.id == journey_id
    assert still.milestone == "guiding"


def test_chat_context_journey_fields_default_off():
    context = ChatContext(client_msg_id="cmid-1")
    assert context.journey_mode is False
    assert context.journey_id is None

    params: dict = {}
    _apply_journey_params(context, params)
    assert params["journey_mode"] is False
    assert "journey_id" not in params


def test_chat_context_journey_fields_passed_to_socratic_params():
    context = ChatContext(client_msg_id="cmid-2", journey_mode=True, journey_id="journey-abc")
    params: dict = {}
    _apply_journey_params(context, params)
    assert params == {"journey_mode": True, "journey_id": "journey-abc"}
