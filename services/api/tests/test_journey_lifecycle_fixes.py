"""学习旅程生命周期修复回归（review-findings #1/#3/#4/#5/#6/#7/#8/#9/#10）。

覆盖：
- #1  Alembic 单一 head 从 ScriptDirectory 派生，不再钉死旧 revision；
- #3  新题暂停旧 active 旅程并创建新旅程；同 tutor_session 重复调用幂等；
- #4  POST /resume（仅 paused→active）与快照 can_resume；
- #5  POST /enter（classroom_ready→in_classroom，幂等）；
- #6  POST /classroom/retry（解绑失败课堂回 guided_completed）与
      can_retry_classroom；失败页重生成成功后重新评估金标门；
- #7  advance_after_guided 用 expected_version CAS，并发冲突不降级；
- #8  LEARNING_JOURNEY_ENABLED=0 时 socratic 不建 journey/卡、create_session
      不绑定、complete 不写完成；
- #9  socratic 创建 journey 时保存 problem_image_ref；
- #10 课堂金标门写入 evidence.classroom_gate（citations / verification_overall）。

第二轮（review-findings-2 后端 1–6）：
- #1  ready=True 不把 classroom_ready/in_classroom 回退为 classroom_ready；
- #2  can_retry_classroom / retry 端点拒绝 generating，只允许 failed 或 gate 未通过；
- #3  attempt 事件与课堂 gate 异常 rollback 后不再访问过期 ORM 对象（MissingGreenlet）；
- #4  pause/exit 使用 expected_version CAS + 锁内终态复核，不回退 completed/exited；
- #6  jrn_003 downgrade 检测跨用户重复 idempotency_key 后明确报错。

（#5 变式 claim TTL=240s 的回归在 tests/test_journey_practice.py。）

运行：cd services/api && .venv/Scripts/python.exe -m pytest \
      tests/test_journey_lifecycle_fixes.py -q
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from alembic.config import Config
from alembic.script import ScriptDirectory
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.domains.classroom import stage_router
from app.main import app
from app.models.classroom import ClassroomSession
from app.models.conversation import Conversation
from app.models.database import async_session_factory, get_db
from app.models.learning_journey import (
    MILESTONE_CLASSROOM_PENDING,
    MILESTONE_CLASSROOM_READY,
    MILESTONE_GUIDED_COMPLETED,
    MILESTONE_GUIDING,
    MILESTONE_IN_CLASSROOM,
    STATUS_ACTIVE,
    STATUS_COMPLETED,
    STATUS_PAUSED,
    LearningJourney,
)
from app.models.tutor_session import TutorSession
from app.models.user import User
from app.services import learning_journey as journey_service
from app.services.learning_journey import (
    JourneyConflict,
    advance_after_guided,
    bind_classroom,
    create_journey,
    enter_classroom,
    get_latest_for_conversation,
    mark_classroom_ready,
    public_snapshot,
    resume_journey,
    retry_classroom,
    set_status,
    transition,
)
from app.skills.base import SkillContext
from app.skills.socratic_solver.main import SocraticSolverExecutor

QUESTION = "解方程 2x+3=7"

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def _make_test_engine():
    return create_async_engine(settings.database_url, poolclass=NullPool)


_test_engine = _make_test_engine()
_test_session_factory = async_sessionmaker(
    _test_engine, class_=AsyncSession, expire_on_commit=False
)


async def _override_get_db():
    async with _test_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


app.dependency_overrides[get_db] = _override_get_db


# ==================== fixtures / helpers ====================


@pytest_asyncio.fixture
async def db():
    async with async_session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _register_and_login(client: AsyncClient) -> tuple[str, uuid.UUID]:
    phone = f"135{uuid.uuid4().int % 100000000:08d}"
    await client.post("/api/auth/sms-code", json={"phone": phone})
    resp = await client.post("/api/auth/login", json={"phone": phone, "code": "123456"})
    data = resp.json()["data"]
    return data["token"], uuid.UUID(data["user"]["id"])


async def _make_user(db: AsyncSession) -> User:
    user = User(phone=f"134{uuid.uuid4().int % 100000000:08d}", nickname="journey-lifecycle")
    db.add(user)
    await db.flush()
    return user


async def _make_conversation(db: AsyncSession, user: User) -> Conversation:
    conversation = Conversation(user_id=user.id, active_role="student", title="生命周期回归")
    db.add(conversation)
    await db.flush()
    return conversation


async def _make_tutor_session(
    db: AsyncSession, user: User, conversation: Conversation, *, status: str = STATUS_ACTIVE
) -> TutorSession:
    session = TutorSession(
        user_id=user.id,
        conversation_id=conversation.id,
        question_text=QUESTION,
        status=status,
    )
    db.add(session)
    await db.flush()
    return session


async def _make_journey(
    db: AsyncSession,
    user: User,
    conversation: Conversation,
    *,
    tutor_session_id: uuid.UUID | None = None,
    problem_text: str = QUESTION,
) -> LearningJourney:
    return await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=tutor_session_id,
        problem_text=problem_text,
    )


async def _fresh_journey(journey_id: uuid.UUID) -> LearningJourney:
    async with async_session_factory() as check_db:
        journey = await check_db.get(LearningJourney, journey_id)
        assert journey is not None
        await check_db.refresh(journey)
        return journey


def _ctx(db, user: User, conversation: Conversation) -> SkillContext:
    return SkillContext(
        user_id=str(user.id),
        user_role="student",
        conversation_id=str(conversation.id),
        request_id="test-journey-lifecycle",
        db=db,
        llm=None,
        rag=None,
    )


async def _collect(gen):
    return [event async for event in gen]


def _cards(events: list[dict], card_type: str | None = None) -> list[dict]:
    cards = [event["data"] for event in events if event.get("type") == "card"]
    if card_type:
        cards = [card for card in cards if card.get("card_type") == card_type]
    return cards


@pytest.fixture
def fake_new_problem(monkeypatch):
    """隔离 LLM/后台求解：只验证 journey 编排与证据落库。"""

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


# ==================== #1 迁移 head ====================


def test_alembic_single_head_is_derived_not_pinned():
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    heads = script.get_heads()
    assert len(heads) == 1, heads
    # head 自身必须可解析；jrn_002 已在链上（旧门禁钉 jrn_001 会在这里失败）。
    assert script.get_revision(heads[0]) is not None
    assert script.get_revision("jrn_002_textbook_shared_meta") is not None


# ==================== #3 第二题暂停旧 journey ====================


async def test_second_problem_pauses_previous_journey_and_creates_new(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    first_session = await _make_tutor_session(db, user, conversation)
    second_session = await _make_tutor_session(db, user, conversation)

    first = await _make_journey(
        db,
        user,
        conversation,
        tutor_session_id=first_session.id,
        problem_text="第一题：解方程 2x+3=7",
    )
    # 同 tutor_session 重复调用：幂等复用，不暂停。
    repeated = await _make_journey(
        db,
        user,
        conversation,
        tutor_session_id=first_session.id,
        problem_text="第一题：解方程 2x+3=7",
    )
    assert repeated.id == first.id
    assert repeated.status == STATUS_ACTIVE

    second = await _make_journey(
        db,
        user,
        conversation,
        tutor_session_id=second_session.id,
        problem_text="第二题：解方程 3x-1=8",
    )
    assert second.id != first.id
    await db.commit()

    fresh_first = await _fresh_journey(first.id)
    fresh_second = await _fresh_journey(second.id)
    assert fresh_first.status == STATUS_PAUSED
    assert fresh_second.status == STATUS_ACTIVE
    assert fresh_second.tutor_session_id == second_session.id

    active_count = await db.scalar(
        select(func.count())
        .select_from(LearningJourney)
        .where(
            LearningJourney.conversation_id == conversation.id,
            LearningJourney.status == STATUS_ACTIVE,
        )
    )
    assert active_count == 1
    latest = await get_latest_for_conversation(db, conversation.id, user.id)
    assert latest is not None and latest.id == second.id


async def test_resume_switches_back_and_pauses_current_active_journey(db):
    """继续旧旅程 = 切换焦点：同会话唯一 active 约束不能因 resume 被撞破。"""
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    first_session = await _make_tutor_session(db, user, conversation)
    second_session = await _make_tutor_session(db, user, conversation)
    first = await _make_journey(
        db, user, conversation, tutor_session_id=first_session.id, problem_text="第一题"
    )
    second = await _make_journey(
        db, user, conversation, tutor_session_id=second_session.id, problem_text="第二题"
    )
    await db.commit()
    first_id = first.id
    second_id = second.id

    paused_first = await _fresh_journey(first_id)
    assert paused_first.status == STATUS_PAUSED
    resumed = await resume_journey(db, paused_first)
    await db.commit()
    assert resumed.status == STATUS_ACTIVE

    fresh_second = await _fresh_journey(second_id)
    assert fresh_second.status == STATUS_PAUSED
    assert public_snapshot(fresh_second)["can_resume"] is True

    active_count = await db.scalar(
        select(func.count())
        .select_from(LearningJourney)
        .where(
            LearningJourney.conversation_id == conversation.id,
            LearningJourney.status == STATUS_ACTIVE,
        )
    )
    assert active_count == 1


# ==================== #4 resume / snapshot ====================


async def test_resume_only_from_paused_and_snapshot_can_resume(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)

    snapshot = public_snapshot(journey)
    assert snapshot["can_resume"] is False

    paused = await transition(db, journey, status="paused")
    assert public_snapshot(paused)["can_resume"] is True
    paused_version = paused.version

    resumed = await resume_journey(db, paused)
    assert resumed.status == STATUS_ACTIVE
    assert resumed.version == paused_version + 1
    assert public_snapshot(resumed)["can_resume"] is False

    # 重复恢复 active 幂等，不推进版本。
    same = await resume_journey(db, resumed)
    assert same.version == resumed.version

    exited = await transition(db, resumed, status="exited")
    with pytest.raises(JourneyConflict):
        await resume_journey(db, exited)


async def test_resume_endpoint_paused_to_active(client):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        conversation = await _make_conversation(setup_db, user)
        journey = await _make_journey(setup_db, user, conversation)
        await transition(setup_db, journey, status="paused")
        await setup_db.commit()
        journey_id = journey.id

    resp = await client.post(f"/api/journeys/{journey_id}/resume", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["status"] == STATUS_ACTIVE
    assert body["data"]["can_resume"] is False


# ==================== review-findings-2 #4：pause/exit 不回退 completed ====================


async def test_set_status_rejects_stale_pause_after_concurrent_completion():
    """锁外读到 active 后并发完成：CAS 冲突且锁内终态复核拒绝回写。"""
    async with async_session_factory() as db_a:
        user = await _make_user(db_a)
        conversation = await _make_conversation(db_a, user)
        journey = await _make_journey(db_a, user, conversation)
        await db_a.commit()
        journey_pk = journey.id
        stale_version = journey.version

        async with async_session_factory() as db_b:
            other = await db_b.get(LearningJourney, journey_pk)
            assert other is not None
            await transition(db_b, other, status=STATUS_COMPLETED)
            await db_b.commit()

        with pytest.raises(JourneyConflict):
            await set_status(
                db_a,
                journey,
                status=STATUS_PAUSED,
                expected_version=stale_version,
            )
        await db_a.rollback()

    fresh = await _fresh_journey(journey_pk)
    assert fresh.status == STATUS_COMPLETED, "已完成旅程被 pause 回写"


async def test_set_status_is_idempotent_and_locks_out_terminal(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)

    paused = await set_status(db, journey, status=STATUS_PAUSED, expected_version=journey.version)
    assert paused.status == STATUS_PAUSED
    version = paused.version

    # 重复 pause 幂等：不推进版本
    same = await set_status(db, paused, status=STATUS_PAUSED, expected_version=paused.version)
    assert same.version == version

    completed = await transition(db, same, status=STATUS_COMPLETED)
    with pytest.raises(JourneyConflict):
        await set_status(db, completed, status=STATUS_PAUSED, expected_version=completed.version)


async def test_pause_endpoint_returns_409_after_concurrent_completion(client, monkeypatch):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        conversation = await _make_conversation(setup_db, user)
        journey = await _make_journey(setup_db, user, conversation)
        await setup_db.commit()
        journey_id = journey.id

    async def conflicting_set_status(db, journey, *, status, expected_version=None):
        async with async_session_factory() as other_db:
            other = await other_db.get(LearningJourney, journey.id)
            assert other is not None
            await transition(other_db, other, status=STATUS_COMPLETED)
            await other_db.commit()
        raise JourneyConflict(
            "version conflict",
            journey_id=journey.id,
            expected_version=expected_version,
            actual_version=(expected_version or 0) + 1,
        )

    monkeypatch.setattr(journey_service, "set_status", conflicting_set_status)
    resp = await client.post(f"/api/journeys/{journey_id}/pause", headers=_headers(token))
    assert resp.status_code == 409, resp.text
    assert resp.json()["error_key"] == "JOURNEY_CONFLICT"

    fresh = await _fresh_journey(journey_id)
    assert fresh.status == STATUS_COMPLETED


async def test_pause_endpoint_idempotent_when_already_paused(client):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        conversation = await _make_conversation(setup_db, user)
        journey = await _make_journey(setup_db, user, conversation)
        await transition(setup_db, journey, status=STATUS_PAUSED)
        await setup_db.commit()
        journey_id = journey.id

    resp = await client.post(f"/api/journeys/{journey_id}/pause", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["status"] == STATUS_PAUSED


# ==================== #5 enter ====================


async def test_enter_classroom_moves_ready_to_in_classroom_and_is_idempotent(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)
    await transition(db, journey, milestone=MILESTONE_GUIDED_COMPLETED)
    bound = await bind_classroom(db, journey, session_id=uuid.uuid4())
    ready = await mark_classroom_ready(db, bound.id, ready=True)
    assert ready is not None and ready.milestone == MILESTONE_CLASSROOM_READY

    entered = await enter_classroom(db, ready)
    assert entered.milestone == MILESTONE_IN_CLASSROOM
    version = entered.version

    again = await enter_classroom(db, entered)
    assert again.milestone == MILESTONE_IN_CLASSROOM
    assert again.version == version

    paused = await transition(db, again, status="paused")
    with pytest.raises(JourneyConflict):
        await enter_classroom(db, paused)


async def test_enter_endpoint_requires_ready_milestone(client):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        conversation = await _make_conversation(setup_db, user)
        journey = await _make_journey(setup_db, user, conversation)
        await setup_db.commit()
        journey_id = journey.id

    resp = await client.post(f"/api/journeys/{journey_id}/enter", headers=_headers(token))
    assert resp.status_code == 409, resp.text

    async with async_session_factory() as setup_db:
        journey = await setup_db.get(LearningJourney, journey_id)
        assert journey is not None
        await transition(setup_db, journey, milestone=MILESTONE_GUIDED_COMPLETED)
        await bind_classroom(setup_db, journey, session_id=uuid.uuid4())
        await mark_classroom_ready(setup_db, journey.id, ready=True)
        await setup_db.commit()

    resp = await client.post(f"/api/journeys/{journey_id}/enter", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["milestone"] == MILESTONE_IN_CLASSROOM


# ==================== #6 classroom retry / slide regeneration ====================


async def _make_failed_classroom(db: AsyncSession, user: User, *, status: str = "failed"):
    classroom = ClassroomSession(
        user_id=user.id,
        title="金标门失败课堂",
        mode="topic",
        slide_count=1,
        status=status,
        source_type="journey",
    )
    db.add(classroom)
    await db.flush()
    return classroom


async def test_retry_classroom_unbinds_failed_session_and_restores_guided(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)
    await transition(db, journey, milestone=MILESTONE_GUIDED_COMPLETED)
    classroom = await _make_failed_classroom(db, user, status="failed")
    bound = await bind_classroom(db, journey, session_id=classroom.id)
    pending = await mark_classroom_ready(db, bound.id, ready=False, reason="failed_pages:1")
    assert pending is not None
    snapshot = public_snapshot(pending, classroom_status="failed")
    assert snapshot["can_retry_classroom"] is True
    assert snapshot["reason"] == "failed_pages:1"

    retried = await retry_classroom(db, pending)
    assert retried.classroom_session_id is None
    assert retried.milestone == MILESTONE_GUIDED_COMPLETED
    snapshot_after = public_snapshot(retried, classroom_status="failed")
    assert snapshot_after["can_retry_classroom"] is False
    assert snapshot_after["can_prepare"] is True
    assert snapshot_after["reason"] is None

    # 已回到 guided_completed：再次重试应冲突，不能把正常旅程反复重置。
    with pytest.raises(JourneyConflict):
        await retry_classroom(db, retried)


async def test_retry_endpoint_resets_pending_journey(client):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        conversation = await _make_conversation(setup_db, user)
        journey = await _make_journey(setup_db, user, conversation)
        await transition(setup_db, journey, milestone=MILESTONE_GUIDED_COMPLETED)
        classroom = await _make_failed_classroom(setup_db, user, status="failed")
        await bind_classroom(setup_db, journey, session_id=classroom.id)
        await mark_classroom_ready(setup_db, journey.id, ready=False, reason="failed_pages:2")
        await setup_db.commit()
        journey_id = journey.id

    resp = await client.post(f"/api/journeys/{journey_id}/classroom/retry", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["classroom_session_id"] is None
    assert body["data"]["milestone"] == MILESTONE_GUIDED_COMPLETED


# ==================== review-findings-2 #1：ready=True 不回退 in_classroom ====================


async def test_mark_ready_true_keeps_in_classroom_milestone(db):
    """课堂页“重新生成本页”成功后的 ready 回执不得把 in_classroom 写回 classroom_ready。"""
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)
    await transition(db, journey, milestone=MILESTONE_GUIDED_COMPLETED)
    classroom = await _make_failed_classroom(db, user)
    bound = await bind_classroom(db, journey, session_id=classroom.id)
    ready = await mark_classroom_ready(db, bound.id, ready=True)
    assert ready is not None and ready.milestone == MILESTONE_CLASSROOM_READY

    entered = await enter_classroom(db, ready)
    assert entered.milestone == MILESTONE_IN_CLASSROOM
    version_before = entered.version

    refreshed = await mark_classroom_ready(db, entered.id, ready=True)
    assert refreshed is not None
    assert refreshed.milestone == MILESTONE_IN_CLASSROOM, "ready 回执把 in_classroom 回退了"
    assert refreshed.version == version_before + 1, "ready 回执仍应更新 gate evidence/version"
    gate = (refreshed.evidence or {}).get("classroom_gate") or {}
    assert gate.get("ready") is True


async def test_mark_ready_true_keeps_classroom_ready_milestone(db):
    """classroom_ready 上的重复 ready 回执保持原 milestone，只更新证据。"""
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)
    await transition(db, journey, milestone=MILESTONE_GUIDED_COMPLETED)
    classroom = await _make_failed_classroom(db, user)
    bound = await bind_classroom(db, journey, session_id=classroom.id)
    ready = await mark_classroom_ready(db, bound.id, ready=True)
    assert ready is not None
    again = await mark_classroom_ready(db, ready.id, ready=True, citations=[{"title": "新证据"}])
    assert again is not None
    assert again.milestone == MILESTONE_CLASSROOM_READY
    assert (again.evidence or {}).get("classroom_gate", {}).get("citations") == [
        {"title": "新证据"}
    ]


# ==================== review-findings-2 #2：生成中不可 retry ====================


async def test_can_retry_classroom_requires_failed_or_gate_failed(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)
    await transition(db, journey, milestone=MILESTONE_GUIDED_COMPLETED)
    classroom = await _make_failed_classroom(db, user, status="generating")
    bound = await bind_classroom(db, journey, session_id=classroom.id)
    pending = await mark_classroom_ready(db, bound.id, ready=False, reason="failed_pages:1")
    assert pending is not None

    # 生成中 / 无课堂状态：绝不允许解绑重试
    assert public_snapshot(pending, classroom_status="generating")["can_retry_classroom"] is False
    assert public_snapshot(pending, classroom_status=None)["can_retry_classroom"] is False
    # 真实失败 或 ready 但 gate 未通过：允许
    assert public_snapshot(pending, classroom_status="failed")["can_retry_classroom"] is True
    assert public_snapshot(pending, classroom_status="ready")["can_retry_classroom"] is True

    # ready 但没有失败 gate 证据时不视为可重试
    pending.evidence = {}
    assert public_snapshot(pending, classroom_status="ready")["can_retry_classroom"] is False
    pending.evidence = {"classroom_gate": {"ready": True}}
    assert public_snapshot(pending, classroom_status="ready")["can_retry_classroom"] is False


async def test_retry_endpoint_rejects_generating_classroom(client):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        conversation = await _make_conversation(setup_db, user)
        journey = await _make_journey(setup_db, user, conversation)
        await transition(setup_db, journey, milestone=MILESTONE_GUIDED_COMPLETED)
        classroom = await _make_failed_classroom(setup_db, user, status="generating")
        await bind_classroom(setup_db, journey, session_id=classroom.id)
        await setup_db.commit()
        journey_id = journey.id
        classroom_id = classroom.id

    resp = await client.post(f"/api/journeys/{journey_id}/classroom/retry", headers=_headers(token))
    assert resp.status_code == 409, resp.text
    assert "generating" in resp.json()["message"]

    fresh = await _fresh_journey(journey_id)
    assert fresh.classroom_session_id == classroom_id, "生成中课堂被解绑"
    assert fresh.milestone == MILESTONE_CLASSROOM_PENDING

    # 课堂生成失败后才允许重试
    async with async_session_factory() as setup_db:
        classroom = await setup_db.get(ClassroomSession, classroom_id)
        assert classroom is not None
        classroom.status = "failed"
        await setup_db.commit()

    resp = await client.post(f"/api/journeys/{journey_id}/classroom/retry", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["classroom_session_id"] is None


async def test_regenerated_slide_reopens_journey_gate_when_page_recovers(db, monkeypatch):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)
    session = ClassroomSession(
        user_id=user.id,
        title="旅程课堂",
        mode="topic",
        slide_count=1,
        status="ready",
        source_type="journey",
        outlines=[{"order": 1}],
        slides=[None],
        source_ref={"journey_id": str(journey.id)},
        verification={
            "overall": "failed",
            "per_slide": [{"idx": 1, "status": "failed", "detail": "公式错误"}],
            "textbook_evidence": {
                "status": "grounded",
                "citations": [{"title": "人教A版", "section": "2.1"}],
            },
        },
    )
    db.add(session)
    await db.flush()
    await bind_classroom(db, journey, session_id=session.id)
    await db.commit()
    session_id = session.id
    user_id = user.id
    journey_id = journey.id

    async def fake_gen_single_slide(
        outline,
        *,
        knowledge_cards,
        evidence,
        coordinate_witness,
        user_id,
        db,
        problem_text="",
        solution_context=None,
    ):
        return {"order": 1, "title": "恢复后的第 1 页"}, "verified", ""

    monkeypatch.setattr(stage_router, "_gen_single_slide", fake_gen_single_slide)
    await stage_router._regen_single_slide_task(str(session_id), 1, str(user_id))

    updated = await _fresh_journey(journey_id)
    assert updated.milestone == MILESTONE_CLASSROOM_READY
    gate = (updated.evidence or {}).get("classroom_gate") or {}
    assert gate.get("ready") is True
    assert gate.get("verification_overall") == "verified"
    assert gate.get("citations") == [{"title": "人教A版", "section": "2.1"}]


# ==================== #7 advance_after_guided CAS ====================


async def test_advance_after_guided_cas_does_not_downgrade_concurrent_ready(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    tutor_session = await _make_tutor_session(db, user, conversation)
    journey = await _make_journey(db, user, conversation, tutor_session_id=tutor_session.id)
    await db.commit()
    journey_id = journey.id
    tutor_session_id = tutor_session.id
    user_id = user.id

    # 另一事务把旅程推进到 classroom_ready（version 2），当前会话仍缓存 v1 guiding。
    async with async_session_factory() as other_db:
        other_journey = await other_db.get(LearningJourney, journey_id)
        assert other_journey is not None
        await transition(
            other_db, other_journey, milestone=MILESTONE_CLASSROOM_READY, expected_version=1
        )
        await other_db.commit()

    tutor_session.status = "completed"
    await db.flush()
    result = await advance_after_guided(db, user_id=user_id, tutor_session_id=tutor_session_id)
    assert result is not None
    assert result.milestone == MILESTONE_CLASSROOM_READY
    assert result.version == 2

    await db.commit()
    fresh = await _fresh_journey(journey_id)
    assert fresh.milestone == MILESTONE_CLASSROOM_READY
    assert fresh.version == 2


async def test_advance_after_guided_conflict_returns_latest_instead_of_raising(db, monkeypatch):
    """CAS 冲突分支：返回最新旅程（不抛错、不写降级），由调用方按最新状态发卡。"""
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    tutor_session = await _make_tutor_session(db, user, conversation)
    journey = await _make_journey(db, user, conversation, tutor_session_id=tutor_session.id)
    await db.commit()
    journey_id = journey.id
    tutor_session_id = tutor_session.id
    user_id = user.id
    tutor_session.status = "completed"
    await db.flush()

    async def always_conflict(db_, journey_, **kwargs):
        raise JourneyConflict(
            "version conflict",
            journey_id=journey_.id,
            expected_version=1,
            actual_version=2,
        )

    monkeypatch.setattr(journey_service, "transition", always_conflict)
    result = await advance_after_guided(db, user_id=user_id, tutor_session_id=tutor_session_id)

    assert result is not None
    assert result.id == journey_id
    assert result.milestone == MILESTONE_GUIDING


# ==================== #8 kill switch ====================


async def test_journey_disabled_socratic_creates_no_journey_or_card(
    db, fake_new_problem, monkeypatch
):
    monkeypatch.setattr(settings, "learning_journey_enabled", False)
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    ctx = _ctx(db, user, conversation)

    events = await _collect(
        SocraticSolverExecutor().run({"question": QUESTION, "journey_mode": True}, ctx)
    )

    assert _cards(events, "journey_status") == []
    assert await get_latest_for_conversation(db, conversation.id, user.id) is None


async def test_journey_disabled_socratic_does_not_advance_existing_journey(db, monkeypatch):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    tutor_session = await _make_tutor_session(db, user, conversation, status="completed")
    journey = await _make_journey(db, user, conversation, tutor_session_id=tutor_session.id)
    await db.commit()
    journey_id = journey.id

    monkeypatch.setattr(settings, "learning_journey_enabled", False)
    card = await SocraticSolverExecutor()._advance_journey_after_ta(
        tutor_session, _ctx(db, user, conversation)
    )

    assert card is None
    fresh = await _fresh_journey(journey_id)
    assert fresh.milestone == MILESTONE_GUIDING


async def test_journey_disabled_create_session_does_not_bind(client, monkeypatch):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        conversation = await _make_conversation(setup_db, user)
        journey = await _make_journey(setup_db, user, conversation)
        await setup_db.commit()
        journey_id = journey.id

    monkeypatch.setattr(settings, "learning_journey_enabled", False)

    async def fake_run_generation(session_id: str) -> None:
        return None

    monkeypatch.setattr(stage_router, "_run_generation", fake_run_generation)
    resp = await client.post(
        "/api/classroom/sessions",
        json={
            "journey_id": str(journey_id),
            "topic": "普通课堂",
            "slide_count": 8,
            "source_type": "journey",
            "source_ref": {"journey_id": str(journey_id)},
        },
        headers=_headers(token),
    )
    body = resp.json()
    assert body["code"] == 0, body
    session_id = uuid.UUID(body["data"]["session_id"])

    fresh = await _fresh_journey(journey_id)
    assert fresh.classroom_session_id is None
    assert fresh.milestone == MILESTONE_GUIDING

    async with async_session_factory() as check_db:
        classroom = await check_db.get(ClassroomSession, session_id)
        assert classroom is not None
        source_ref = dict(classroom.source_ref or {})
        assert "journey_id" not in source_ref
        assert "journey_problem_text" not in source_ref


async def test_journey_disabled_complete_session_writes_nothing(client, monkeypatch):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        conversation = await _make_conversation(setup_db, user)
        journey = await _make_journey(setup_db, user, conversation)
        classroom = ClassroomSession(
            user_id=user.id,
            title="已就绪课堂",
            mode="topic",
            slide_count=1,
            status="ready",
            source_type="journey",
            source_ref={"journey_id": str(journey.id)},
        )
        setup_db.add(classroom)
        await setup_db.flush()
        await bind_classroom(setup_db, journey, session_id=classroom.id)
        await mark_classroom_ready(setup_db, journey.id, ready=True)
        await setup_db.commit()
        journey_id = journey.id
        classroom_id = classroom.id

    monkeypatch.setattr(settings, "learning_journey_enabled", False)
    resp = await client.post(
        f"/api/classroom/sessions/{classroom_id}/complete", headers=_headers(token)
    )
    body = resp.json()
    assert body["code"] != 0, body

    fresh = await _fresh_journey(journey_id)
    assert fresh.classroom_completed_at is None
    assert fresh.milestone == MILESTONE_CLASSROOM_READY


# ==================== #9 problem_image_ref ====================


async def test_socratic_journey_saves_problem_image_ref(db, fake_new_problem, monkeypatch):
    async def fake_original_image_sha(self, image_file_ids, ctx):
        return "deadbeef" * 8

    monkeypatch.setattr(SocraticSolverExecutor, "_original_image_sha", fake_original_image_sha)
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    ctx = _ctx(db, user, conversation)

    events = await _collect(
        SocraticSolverExecutor().run(
            {
                "question": QUESTION,
                "journey_mode": True,
                "image_file_ids": ["file-1"],
            },
            ctx,
        )
    )
    cards = _cards(events, "journey_status")
    assert len(cards) == 1

    journey = await get_latest_for_conversation(db, conversation.id, user.id)
    assert journey is not None
    assert journey.problem_image_ref == {
        "file_ids": ["file-1"],
        "sha256": "deadbeef" * 8,
    }


# ==================== #10 classroom gate evidence ====================


async def test_journey_gate_exception_after_rollback_does_not_raise(db, monkeypatch):
    """gate except 中 rollback 后不得再访问 ORM 实例（session.id → MissingGreenlet）。"""
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)
    classroom = ClassroomSession(
        user_id=user.id,
        title="门禁异常课堂",
        mode="topic",
        slide_count=1,
        status="ready",
        source_type="journey",
        source_ref={"journey_id": str(journey.id)},
    )
    db.add(classroom)
    await db.flush()
    await bind_classroom(db, journey, session_id=classroom.id)
    await db.commit()

    async def failing_mark(db_, journey_id_, **kwargs):
        # 先开事务再抛错：保证 except 里的 rollback 会过期所有 ORM 实例。
        await db_.execute(select(1))
        raise RuntimeError("gate boom")

    monkeypatch.setattr(journey_service, "mark_classroom_ready", failing_mark)
    await stage_router._apply_journey_classroom_gate(
        db, classroom, ready=False, reason="failed_pages:1"
    )


async def test_classroom_gate_writes_citations_and_verification_overall(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await _make_journey(db, user, conversation)
    classroom = ClassroomSession(
        user_id=user.id,
        title="门禁证据课堂",
        mode="topic",
        slide_count=1,
        status="ready",
        source_type="journey",
        source_ref={"journey_id": str(journey.id)},
        verification={
            "overall": "failed",
            "per_slide": [{"idx": 1, "status": "failed", "detail": "公式错误"}],
            "textbook_evidence": {
                "status": "grounded",
                "citations": [{"title": "人教A版", "section": "2.1"}],
            },
        },
    )
    db.add(classroom)
    await db.flush()
    await bind_classroom(db, journey, session_id=classroom.id)
    await db.commit()
    journey_id = journey.id

    stub = SimpleNamespace(
        id=classroom.id,
        user_id=user.id,
        source_ref=classroom.source_ref,
        verification=classroom.verification,
    )
    await stage_router._apply_journey_classroom_gate(db, stub, ready=False, reason="failed_pages:1")

    fresh = await _fresh_journey(journey_id)
    gate = (fresh.evidence or {}).get("classroom_gate") or {}
    assert gate.get("ready") is False
    assert gate.get("reason") == "failed_pages:1"
    assert gate.get("verification_overall") == "failed"
    assert gate.get("citations") == [{"title": "人教A版", "section": "2.1"}]
    assert fresh.milestone != MILESTONE_CLASSROOM_READY


# ==================== review-findings-2 #6：jrn_003 downgrade 重复键守卫 ====================

JRN_003_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "jrn_003_task_idempotency_per_user.py"
)


def _load_jrn_003_module():
    spec = importlib.util.spec_from_file_location("jrn_003_migration_for_test", JRN_003_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeScalars:
    def __init__(self, rows: list[str]) -> None:
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _FakeBind:
    def __init__(self, duplicates: list[str]) -> None:
        self.duplicates = duplicates
        self.statements: list[str] = []

    def execute(self, statement):
        self.statements.append(str(statement))
        return _FakeScalars(self.duplicates)


class _FakeMigrationOp:
    def __init__(self, bind: _FakeBind) -> None:
        self._bind = bind
        self.dropped: list[tuple[str, str]] = []
        self.created: list[tuple[str, str, tuple[str, ...]]] = []

    def get_bind(self):
        return self._bind

    def drop_constraint(self, name, table, type_):
        self.dropped.append((name, table))

    def create_unique_constraint(self, name, table, columns):
        self.created.append((name, table, tuple(columns)))


def test_jrn_003_downgrade_aborts_before_ddl_when_cross_user_duplicates(monkeypatch):
    module = _load_jrn_003_module()
    bind = _FakeBind(["dup-key"])
    fake_op = _FakeMigrationOp(bind)
    monkeypatch.setattr(module, "op", fake_op)
    monkeypatch.setattr(module, "_has_tasks_table", lambda: True)
    monkeypatch.setattr(module, "_unique_constraint_names", lambda: {module._PER_USER_UQ})

    with pytest.raises(RuntimeError, match="cross-user duplicates"):
        module.downgrade()

    assert fake_op.dropped == [], "检测到重复 key 时不得先执行 DDL"
    assert fake_op.created == []
    assert "GROUP BY idempotency_key" in bind.statements[0]


def test_jrn_003_downgrade_restores_global_unique_without_duplicates(monkeypatch):
    module = _load_jrn_003_module()
    bind = _FakeBind([])
    fake_op = _FakeMigrationOp(bind)
    monkeypatch.setattr(module, "op", fake_op)
    monkeypatch.setattr(module, "_has_tasks_table", lambda: True)
    monkeypatch.setattr(module, "_unique_constraint_names", lambda: {module._PER_USER_UQ})

    module.downgrade()

    assert fake_op.dropped == [(module._PER_USER_UQ, "tasks")]
    assert fake_op.created == [(module._GLOBAL_UQ, "tasks", ("idempotency_key",))]
