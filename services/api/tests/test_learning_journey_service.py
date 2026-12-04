"""完整学习旅程（Learning Journey）领域服务测试（Task 1）

覆盖：
- 创建旅程与只读快照（variant 的 answer/analysis 永不外泄）
- transition CAS（expected_version 冲突抛 JourneyConflict）
- 按用户读取（get_owned / get_latest_for_conversation 的 owner 隔离）
- 每会话仅一条 active 旅程
- 引导完成推进、课堂绑定/金标就绪/完成回执的幂等语义

运行：cd services/api && .venv/Scripts/python.exe -m pytest tests/test_learning_journey_service.py -q
"""

import uuid
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.models.conversation import Conversation
from app.models.database import async_session_factory
from app.models.learning_journey import LearningJourney
from app.models.tutor_session import TutorSession
from app.models.user import User
from app.services.learning_journey import (
    JourneyConflict,
    advance_after_guided,
    bind_classroom,
    complete_classroom,
    create_journey,
    get_latest_for_conversation,
    get_owned,
    mark_classroom_ready,
    public_snapshot,
    transition,
)


@pytest_asyncio.fixture
async def db():
    async with async_session_factory() as session:
        yield session


async def _make_user(db) -> User:
    user = User(phone=f"139{uuid.uuid4().int % 10**8:08d}", nickname="journey-test")
    db.add(user)
    await db.flush()
    return user


async def _make_conversation(db, user: User) -> Conversation:
    conversation = Conversation(user_id=user.id, active_role="student", title="旅程测试")
    db.add(conversation)
    await db.flush()
    return conversation


async def test_create_and_snapshot_hides_answer(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)

    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=None,
        problem_text="解方程 2x+3=7",
    )

    assert journey.status == "active"
    assert journey.milestone == "guiding"
    assert journey.version == 1
    assert journey.problem_text == "解方程 2x+3=7"

    journey.variant = {
        "question_text": "变式：解方程 3x-1=8",
        "options": ["A. 2", "B. 3"],
        "answer": "B",
        "answer_analysis": "移项后 3x=9，所以 x=3",
        "analysis": "移项、合并同类项",
    }
    snapshot = public_snapshot(journey)

    assert snapshot["journey_id"] == str(journey.id)
    assert snapshot["status"] == "active"
    assert snapshot["milestone"] == "guiding"
    assert snapshot["can_prepare"] is False
    assert "answer" not in snapshot.get("variant", {})
    assert "answer_analysis" not in snapshot.get("variant", {})
    assert "analysis" not in snapshot.get("variant", {})
    assert "problem_text" not in snapshot

    journey.evidence = {
        "learning_profile": {
            "mastery_avg": 0.42,
            "weak_top3": [{"name": "双曲线定义", "mastery": 0.3, "error_count": 2}],
            "error_total": 3,
            "error_recent": 3,
        }
    }
    profile_snapshot = public_snapshot(journey)
    assert profile_snapshot["learning_profile"]["mastery_avg"] == 0.42
    assert profile_snapshot["learning_profile"]["weak_top3"][0]["name"] == "双曲线定义"


async def test_transition_cas_conflict(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=None,
        problem_text="求函数 y=x^2 的最小值",
    )
    await db.commit()

    with pytest.raises(JourneyConflict):
        await transition(db, journey, milestone="guided_completed", expected_version=999)

    updated = await transition(db, journey, milestone="guided_completed", expected_version=1)
    assert updated.milestone == "guided_completed"
    assert updated.version == 2


async def test_get_owned_and_latest_are_user_scoped(db):
    owner = await _make_user(db)
    stranger = await _make_user(db)
    conversation = await _make_conversation(db, owner)
    journey = await create_journey(
        db,
        user_id=owner.id,
        conversation_id=conversation.id,
        tutor_session_id=None,
        problem_text="证明三角形内角和为 180 度",
    )

    assert (await get_owned(db, journey.id, owner.id)) is not None
    assert (await get_owned(db, journey.id, stranger.id)) is None
    assert (await get_latest_for_conversation(db, conversation.id, owner.id)) is not None
    assert (await get_latest_for_conversation(db, conversation.id, stranger.id)) is None


async def test_one_active_journey_per_conversation(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)

    first = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=None,
        problem_text="第一道题",
    )
    second = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=None,
        problem_text="第二道题（不应产生第二条 active）",
    )

    assert second.id == first.id
    active_count = await db.scalar(
        select(func.count())
        .select_from(LearningJourney)
        .where(
            LearningJourney.conversation_id == conversation.id,
            LearningJourney.status == "active",
        )
    )
    assert active_count == 1


async def test_advance_after_guided_requires_completed_session(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    tutor_session = TutorSession(
        user_id=user.id,
        conversation_id=conversation.id,
        question_text="解不等式 x+1>2",
        status="active",
    )
    db.add(tutor_session)
    await db.flush()
    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=tutor_session.id,
        problem_text="解不等式 x+1>2",
    )

    assert (
        await advance_after_guided(db, user_id=user.id, tutor_session_id=tutor_session.id) is None
    )
    assert journey.milestone == "guiding"

    tutor_session.status = "completed"
    await db.flush()
    advanced = await advance_after_guided(db, user_id=user.id, tutor_session_id=tutor_session.id)
    assert advanced is not None
    assert advanced.milestone == "guided_completed"
    assert advanced.version == 2


async def test_advance_after_guided_accepts_revealed_session(db):
    """学生看过答案（revealed）也是真实收口：旅程应进入课堂补强，而不是卡在 guiding。"""
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    tutor_session = TutorSession(
        user_id=user.id,
        conversation_id=conversation.id,
        question_text="求离心率 e",
        status="revealed",
    )
    db.add(tutor_session)
    await db.flush()
    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=tutor_session.id,
        problem_text="求离心率 e",
    )

    advanced = await advance_after_guided(db, user_id=user.id, tutor_session_id=tutor_session.id)
    assert advanced is not None
    assert advanced.id == journey.id
    assert advanced.milestone == "guided_completed"


async def test_classroom_binding_ready_and_complete(db):
    user = await _make_user(db)
    conversation = await _make_conversation(db, user)
    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=None,
        problem_text="求圆的面积",
    )
    await transition(db, journey, milestone="guided_completed")
    session_id = uuid.uuid4()

    bound = await bind_classroom(db, journey, session_id=session_id)
    assert bound.classroom_session_id == session_id
    assert bound.milestone == "classroom_pending"

    pending = await mark_classroom_ready(db, journey.id, ready=False, reason="第 3 页公式校验失败")
    snapshot_pending = public_snapshot(pending)
    assert pending.milestone == "classroom_pending"
    assert snapshot_pending["reason"] == "第 3 页公式校验失败"
    assert snapshot_pending["can_enter"] is False

    ready = await mark_classroom_ready(db, journey.id, ready=True)
    snapshot_ready = public_snapshot(ready, classroom_status="ready")
    assert ready.milestone == "classroom_ready"
    assert snapshot_ready["classroom_status"] == "ready"
    assert snapshot_ready["can_enter"] is True
    assert snapshot_ready["can_complete"] is True

    completed_at = datetime.now(UTC)
    completed = await complete_classroom(db, ready, at=completed_at)
    assert completed.milestone == "classroom_completed"
    assert completed.classroom_completed_at == completed_at
    assert public_snapshot(completed)["can_variant"] is True

    # 重复完成回执：不覆盖服务端首次完成时间
    repeated = await complete_classroom(db, completed, at=datetime.now(UTC))
    assert repeated.classroom_completed_at == completed_at
    assert repeated.version == completed.version
