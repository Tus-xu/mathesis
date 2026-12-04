"""完整学习旅程 · 变式 / 服务端判答 / 学习事件 / 报告测试（Task 5）

覆盖：
- POST /api/journeys/{id}/variant：复用 smart_quiz 生成变式；响应与旅程公共快照
  永不包含 answer/answer_analysis，答案只落库；生成后 milestone=practicing；
- POST /api/journeys/{id}/attempts：client_attempt_id 幂等（重复提交只判一次、
  只落一条学习事件）、复用 _match_choice/check_equivalence 判答、真实错误才写错题、
  事件键 journey:{id}:attempt:{attempt_id}；
- GET /api/journeys/{id}/report：只聚合真实事件/状态，含课堂完成 ≠ 掌握的 caveat；
- 越权访问一律 404（不泄露他人旅程存在性）；
- SmartQuizExecutor.generate_journey_variant 把 journey context_block 注入 prompt。

运行：cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_practice.py -q
（conftest 强制隔离测试库，不触网、不调用真实 LLM）
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.gateway import journey_practice_router
from app.main import app
from app.models.classroom import ClassroomSession
from app.models.conversation import Conversation
from app.models.coursework import ErrorRecord
from app.models.database import async_session_factory, get_db
from app.models.learning_event import LearningEvent
from app.models.learning_journey import (
    MILESTONE_CLASSROOM_COMPLETED,
    MILESTONE_CLASSROOM_READY,
    MILESTONE_COMPLETED,
    MILESTONE_PRACTICING,
    STATUS_PAUSED,
    JourneyAttempt,
    LearningJourney,
)
from app.models.tutor_session import TutorSession
from app.models.user import User
from app.services import learning_journey as journey_service
from app.services.learning_journey import (
    bind_classroom,
    complete_classroom,
    create_journey,
    mark_classroom_ready,
)
from app.skills.base import SkillContext
from app.skills.registry import get_skill_registry

PROBLEM = "已知函数 f(x)=x^2-4x+3，求 f(x) 在区间 [0,3] 上的最大值与最小值。"
VARIANT = {
    "q_type": "choice",
    "question_text": "变式：求 f(x)=x^2-2x+3 在区间 [0,2] 上的最小值。",
    "options": ["A. 1", "B. 2", "C. 3", "D. 4"],
    "answer": "B",
    "answer_analysis": "[[STEP]] 配方得 f(x)=(x-1)^2+2，端点比较后最小值为 2，故选 B。",
    "difficulty": "medium",
    "self_check": {
        "answer_verified": True,
        "computation_double_checked": True,
        "no_ambiguity": True,
        "difficulty_match": True,
        "in_syllabus": True,
        "note": "端点与顶点均验算",
    },
}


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


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture
async def db():
    async with async_session_factory() as session:
        yield session


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _register_and_login(client: AsyncClient) -> tuple[str, uuid.UUID]:
    phone = f"137{uuid.uuid4().int % 100000000:08d}"
    await client.post("/api/auth/sms-code", json={"phone": phone})
    resp = await client.post("/api/auth/login", json={"phone": phone, "code": "123456"})
    data = resp.json()["data"]
    return data["token"], uuid.UUID(data["user"]["id"])


async def _make_journey(
    db: AsyncSession,
    user: User,
    *,
    completed: bool = True,
    problem_text: str = PROBLEM,
) -> LearningJourney:
    conversation = Conversation(user_id=user.id, active_role="student", title="旅程练习测试")
    db.add(conversation)
    await db.flush()
    journey = await create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=None,
        problem_text=problem_text,
    )
    # 真实课堂行（含教材 citations），供变式 context_block 读取
    classroom = ClassroomSession(
        id=uuid.uuid4(),
        user_id=user.id,
        title="旅程课堂",
        status="ready",
        source_ref={
            "textbook_evidence": {
                "status": "grounded",
                "citations": [
                    {
                        "id": str(uuid.uuid4()),
                        "title": "数学必修第一册 3.2.1 单调性与最大(小)值",
                        "book_name": "数学必修第一册",
                        "section": "3.2.1",
                    }
                ],
            }
        },
    )
    db.add(classroom)
    await db.flush()
    await bind_classroom(db, journey, session_id=classroom.id)
    await mark_classroom_ready(db, journey.id, ready=True)
    if completed:
        await db.refresh(journey)
        await complete_classroom(db, journey, at=datetime.now(UTC))
    await db.commit()
    await db.refresh(journey)
    return journey


async def _fresh_journey(journey_id: uuid.UUID) -> LearningJourney:
    async with async_session_factory() as check_db:
        journey = await check_db.get(LearningJourney, journey_id)
        assert journey is not None
        await check_db.refresh(journey)
        return journey


@pytest.fixture
def stub_variant_generator(monkeypatch):
    """把 smart_quiz 的旅程变式生成替换为固定题（不调用真实 LLM）。"""
    executor = get_skill_registry().get("smart_quiz")
    assert executor is not None, "smart_quiz executor 未注册"
    calls: list[dict] = []

    async def fake_generate(question, ctx, *, context_block=""):
        calls.append({"question": question, "context_block": context_block})
        return dict(VARIANT), ["stub-gates"]

    async def fake_model_router(user_id, db):
        return None

    monkeypatch.setattr(executor, "generate_journey_variant", fake_generate)
    monkeypatch.setattr(journey_practice_router, "get_model_router_for_user", fake_model_router)
    return calls


# ==================== 变式生成：答案只存库 ====================


async def test_variant_response_hides_answer(client, stub_variant_generator):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id

    resp = await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    item = body["data"]

    # 作答前不得下发答案/解析
    assert "answer" not in item
    assert "answer_analysis" not in item
    assert item["question_text"] == VARIANT["question_text"]
    assert item["options"] == VARIANT["options"]
    assert item["difficulty"] == "medium"
    assert item["verified"] is True

    # 答案只落库
    stored = await _fresh_journey(journey_id)
    assert stored.variant["answer"] == "B"
    assert stored.variant["answer_analysis"]
    assert stored.milestone == MILESTONE_PRACTICING

    # 生成时注入 journey 上下文（原题 / 课堂引用 / 缺口）
    assert stub_variant_generator, "生成器未被调用"
    context_block = stub_variant_generator[0]["context_block"]
    assert PROBLEM in context_block
    assert "教材证据" in context_block
    assert "3.2.1" in context_block
    assert stub_variant_generator[0]["question"] == PROBLEM


async def test_variant_requires_completed_classroom(client, stub_variant_generator):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user, completed=False)
        journey_id = journey.id

    resp = await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    assert resp.json()["code"] == 40900, resp.json()
    stored = await _fresh_journey(journey_id)
    assert stored.milestone == MILESTONE_CLASSROOM_READY
    assert stored.variant is None


async def test_variant_concurrent_generation_claim_returns_409(client, monkeypatch):
    """生成期间有 TTL claim：并发的第二个请求 409「生成中」，不重复烧模型。"""
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id

    executor = get_skill_registry().get("smart_quiz")
    assert executor is not None
    entered = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    async def blocking_generate(question, ctx, *, context_block=""):
        calls.append(context_block)
        entered.set()
        await release.wait()
        return dict(VARIANT), ["stub"]

    async def fake_model_router(user_id_, db_):
        return None

    monkeypatch.setattr(executor, "generate_journey_variant", blocking_generate)
    monkeypatch.setattr(journey_practice_router, "get_model_router_for_user", fake_model_router)

    first = asyncio.create_task(
        client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    )
    await asyncio.wait_for(entered.wait(), timeout=5)

    second = await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    assert second.json()["code"] == 40900, second.json()
    assert "生成中" in second.json()["message"]

    release.set()
    first_body = (await asyncio.wait_for(first, timeout=10)).json()
    assert first_body["code"] == 0, first_body
    assert len(calls) == 1, "并发请求重复调用了出题内核"

    stored = await _fresh_journey(journey_id)
    assert stored.milestone == MILESTONE_PRACTICING
    assert "variant_generating_at" not in (stored.evidence or {})


async def test_variant_claim_within_extended_ttl_still_blocks(client, stub_variant_generator):
    """TTL=240s：180s 的前端生成超时窗口内，claim 仍有效，不得重复生成（review-findings-2 #5）。"""
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey.evidence = {
            "variant_generating_at": (datetime.now(UTC) - timedelta(seconds=180)).isoformat()
        }
        await setup_db.commit()
        journey_id = journey.id

    resp = await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 40900, body
    assert "生成中" in body["message"]
    assert stub_variant_generator == [], "TTL 内的 claim 仍重复调用了出题内核"

    stored = await _fresh_journey(journey_id)
    assert stored.variant is None
    assert stored.milestone == MILESTONE_CLASSROOM_COMPLETED


async def test_variant_stale_claim_is_reclaimed(client, stub_variant_generator):
    """超过 240s TTL 的 claim 视为过期：允许重新生成并清掉旧 claim。"""
    ttl = journey_practice_router._VARIANT_CLAIM_TTL_SECONDS
    assert ttl == 240
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey.evidence = {
            "variant_generating_at": (datetime.now(UTC) - timedelta(seconds=ttl + 1)).isoformat()
        }
        await setup_db.commit()
        journey_id = journey.id

    resp = await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["question_text"] == VARIANT["question_text"]

    stored = await _fresh_journey(journey_id)
    assert stored.milestone == MILESTONE_PRACTICING
    assert "variant_generating_at" not in (stored.evidence or {})
    assert stored.variant["answer"] == "B"


async def test_variant_cas_conflict_returns_persisted_winner(client, monkeypatch):
    """生成完成后 CAS 冲突（并发请求先落库）→ 返回已落库变式，不再覆盖。"""
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id

    winner = {
        "q_type": "choice",
        "question_text": "并发已落库变式：求 f(x)=x^2 在 [0,2] 上的最大值。",
        "options": ["A. 1", "B. 2", "C. 3", "D. 4"],
        "answer": "D",
        "answer_analysis": "最大值为 4，选 D。",
        "difficulty": "easy",
    }

    async def racing_generate(question, ctx, *, context_block=""):
        # 模拟另一个请求在本请求生成期间先完成 CAS 落库（version+1）。
        async with async_session_factory() as other_db:
            other = await other_db.get(LearningJourney, journey_id)
            assert other is not None
            evidence = dict(other.evidence or {})
            evidence.pop("variant_generating_at", None)
            other.variant = dict(winner)
            other.milestone = MILESTONE_PRACTICING
            other.evidence = evidence
            other.version += 1
            await other_db.commit()
        return dict(VARIANT), ["stub"]

    async def fake_model_router(user_id_, db_):
        return None

    executor = get_skill_registry().get("smart_quiz")
    assert executor is not None
    monkeypatch.setattr(executor, "generate_journey_variant", racing_generate)
    monkeypatch.setattr(journey_practice_router, "get_model_router_for_user", fake_model_router)

    resp = await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["question_text"] == winner["question_text"]
    assert "answer" not in body["data"]

    stored = await _fresh_journey(journey_id)
    assert stored.variant["question_text"] == winner["question_text"]
    assert stored.variant["answer"] == "D"


# ==================== 服务端判答：幂等 + 错题 + 学习事件 ====================


async def test_attempt_idempotent_and_grades(client, stub_variant_generator):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id

    variant_resp = await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    assert variant_resp.json()["code"] == 0

    payload = {"answer": "B", "client_attempt_id": "c1"}
    r1 = await client.post(
        f"/api/journeys/{journey_id}/attempts", json=payload, headers=_headers(token)
    )
    r2 = await client.post(
        f"/api/journeys/{journey_id}/attempts", json=payload, headers=_headers(token)
    )
    d1, d2 = r1.json()["data"], r2.json()["data"]
    assert r1.json()["code"] == 0 and r2.json()["code"] == 0
    assert d1["verdict"] == "correct"
    assert d1["score"] == 10.0
    assert d1["method"] == "choice_match"
    assert d1["error_recorded"] is False
    assert d1["explanation"], "提交后应返回解析"
    assert d2["verdict"] == d1["verdict"]
    assert d2["score"] == d1["score"]

    async with async_session_factory() as check_db:
        attempts = (
            (
                await check_db.execute(
                    select(JourneyAttempt).where(JourneyAttempt.journey_id == journey_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(attempts) == 1
        events = (
            (
                await check_db.execute(
                    select(LearningEvent).where(
                        LearningEvent.idempotency_key.like(f"journey:{journey_id}:attempt:%")
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        assert events[0].payload["correct"] is True

    stored = await _fresh_journey(journey_id)
    assert stored.milestone == MILESTONE_COMPLETED
    assert stored.status == "completed"
    assert stored.attempt["verdict"] == "correct"
    assert stored.attempt["answer"] == "B"


async def test_attempt_wrong_records_error_and_event(client, stub_variant_generator):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id

    await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    resp = await client.post(
        f"/api/journeys/{journey_id}/attempts",
        json={"answer": "A", "client_attempt_id": "wrong-once"},
        headers=_headers(token),
    )
    body = resp.json()
    assert body["code"] == 0, body
    data = body["data"]
    assert data["verdict"] == "wrong"
    assert data["score"] == 0.0
    assert data["error_recorded"] is True
    assert data["explanation"], "答错提交后也应返回解析"

    async with async_session_factory() as check_db:
        errors = (
            (
                await check_db.execute(
                    select(ErrorRecord).where(
                        ErrorRecord.user_id == user_id,
                        ErrorRecord.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(errors) == 1
        assert errors[0].question_text == VARIANT["question_text"]
        assert errors[0].origin == "variant"
        assert errors[0].answer_text == "B"

        events = (
            (
                await check_db.execute(
                    select(LearningEvent).where(
                        LearningEvent.idempotency_key.like(f"journey:{journey_id}:attempt:%")
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        assert events[0].payload["correct"] is False
        assert events[0].payload["verdict"] == "wrong"


async def test_attempt_blank_uses_check_equivalence(client):
    """非选择题走 check_equivalence（精确匹配命中时无需沙箱）。"""
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id
        journey.variant = {
            "q_type": "blank",
            "question_text": "变式：求 f(x)=x^2 在 x=2 处的函数值。",
            "answer": "4",
            "answer_analysis": "代入 x=2 得 f(2)=4。",
        }
        await journey_service.transition(setup_db, journey, milestone=MILESTONE_PRACTICING)
        await setup_db.commit()

    resp = await client.post(
        f"/api/journeys/{journey_id}/attempts",
        json={"answer": "4", "client_attempt_id": "blank-c1"},
        headers=_headers(token),
    )
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["verdict"] == "correct"
    assert body["data"]["method"] == "exact_match"


async def test_attempt_requires_active_and_practicing(client, stub_variant_generator):
    """退出/暂停或尚未进入 practicing 的旅程一律不能作答（review-findings #11）。"""
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        # 有变式但仍在 classroom_completed：不是 practicing，不能作答。
        journey.variant = dict(VARIANT)
        await setup_db.commit()
        journey_id = journey.id

    resp = await client.post(
        f"/api/journeys/{journey_id}/attempts",
        json={"answer": "B", "client_attempt_id": "not-practicing"},
        headers=_headers(token),
    )
    assert resp.json()["code"] == 40900, resp.json()

    # 进入 practicing 后暂停（退出后仍可作答的回归）。
    async with async_session_factory() as setup_db:
        journey = await setup_db.get(LearningJourney, journey_id)
        assert journey is not None
        practicing = await journey_service.transition(
            setup_db, journey, milestone=MILESTONE_PRACTICING
        )
        await journey_service.transition(setup_db, practicing, status=STATUS_PAUSED)
        await setup_db.commit()

    resp = await client.post(
        f"/api/journeys/{journey_id}/attempts",
        json={"answer": "B", "client_attempt_id": "after-pause"},
        headers=_headers(token),
    )
    assert resp.json()["code"] == 40900, resp.json()

    stored = await _fresh_journey(journey_id)
    assert stored.status == STATUS_PAUSED
    assert stored.milestone == MILESTONE_PRACTICING
    assert stored.attempt is None
    async with async_session_factory() as check_db:
        attempts = (
            (
                await check_db.execute(
                    select(JourneyAttempt).where(JourneyAttempt.journey_id == journey_id)
                )
            )
            .scalars()
            .all()
        )
        assert attempts == []


async def test_concurrent_attempts_with_different_ids_only_one_succeeds(
    client, stub_variant_generator, monkeypatch
):
    """并发不同 client_attempt_id：行锁串行，只有一次成功，第二次 409。"""
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id

    variant_resp = await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    assert variant_resp.json()["code"] == 0, variant_resp.json()

    entered = asyncio.Event()
    release = asyncio.Event()
    graded: list[str] = []

    async def slow_grade(variant, answer_text):
        graded.append(answer_text)
        entered.set()
        await release.wait()
        return "correct", 10.0, "choice_match", "B"

    monkeypatch.setattr(journey_practice_router, "_grade_variant_answer", slow_grade)

    async def submit(client_attempt_id: str):
        return await client.post(
            f"/api/journeys/{journey_id}/attempts",
            json={"answer": "B", "client_attempt_id": client_attempt_id},
            headers=_headers(token),
        )

    first = asyncio.create_task(submit("concurrent-1"))
    await asyncio.wait_for(entered.wait(), timeout=5)
    second = asyncio.create_task(submit("concurrent-2"))
    await asyncio.sleep(0.2)  # 第二个请求阻塞在旅程行锁上
    release.set()
    r1 = await asyncio.wait_for(first, timeout=10)
    r2 = await asyncio.wait_for(second, timeout=10)

    codes = sorted([r1.json()["code"], r2.json()["code"]])
    assert codes == [0, 40900], (r1.json(), r2.json())
    assert len(graded) == 1, "并发请求都执行了判答"

    stored = await _fresh_journey(journey_id)
    assert stored.status == "completed"
    assert stored.milestone == MILESTONE_COMPLETED
    async with async_session_factory() as check_db:
        attempts = (
            (
                await check_db.execute(
                    select(JourneyAttempt).where(JourneyAttempt.journey_id == journey_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(attempts) == 1


async def test_attempt_commit_survives_event_bus_failure(
    client, stub_variant_generator, monkeypatch
):
    """事件总线故障只记 warning：作答/错题/旅程状态已先 commit，不得回滚。"""
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id

    await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))

    observed: dict = {}

    class BrokenBus:
        async def emit(self, db, *args, **kwargs):
            # 先开启一次真实 DB 事务：emit 失败后的 rollback 会过期所有 ORM 对象，
            # 复现 review-findings-2 #3 的 MissingGreenlet 场景（不得再返回 500）。
            await db.execute(select(LearningEvent.id).limit(1))
            # 独立会话能看到 attempt + completed，证明 emit 前已经真实 commit。
            async with async_session_factory() as observer_db:
                attempt_rows = (
                    (
                        await observer_db.execute(
                            select(JourneyAttempt).where(JourneyAttempt.journey_id == journey_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                observed["attempts"] = len(attempt_rows)
                observer_journey = await observer_db.get(LearningJourney, journey_id)
                observed["status"] = observer_journey.status
                observed["milestone"] = observer_journey.milestone
            raise RuntimeError("event bus down")

    monkeypatch.setattr("app.butler.event_bus.get_event_bus", lambda: BrokenBus())

    resp = await client.post(
        f"/api/journeys/{journey_id}/attempts",
        json={"answer": "B", "client_attempt_id": "event-failure"},
        headers=_headers(token),
    )
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["verdict"] == "correct"

    assert observed == {
        "attempts": 1,
        "status": "completed",
        "milestone": MILESTONE_COMPLETED,
    }, "emit 之前作答/状态尚未 commit"

    stored = await _fresh_journey(journey_id)
    assert stored.status == "completed"
    assert stored.milestone == MILESTONE_COMPLETED
    assert stored.attempt["verdict"] == "correct"
    async with async_session_factory() as check_db:
        attempts = (
            (
                await check_db.execute(
                    select(JourneyAttempt).where(JourneyAttempt.journey_id == journey_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(attempts) == 1, "作答被事件故障回滚"
        events = (
            (
                await check_db.execute(
                    select(LearningEvent).where(
                        LearningEvent.idempotency_key.like(f"journey:{journey_id}:attempt:%")
                    )
                )
            )
            .scalars()
            .all()
        )
        assert events == []


# ==================== 越权 ====================


async def test_owner_isolation_and_transaction_integrity(client, stub_variant_generator):
    token_a, _ = await _register_and_login(client)
    token_b, user_b_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user_b = await setup_db.get(User, user_b_id)
        assert user_b is not None
        journey = await _make_journey(setup_db, user_b)
        journey_id = journey.id

    # A 不能读/生成/作答 B 的旅程（一律 404，不泄露存在性）
    for method, path, payload in [
        ("post", f"/api/journeys/{journey_id}/variant", None),
        ("post", f"/api/journeys/{journey_id}/attempts", {"answer": "A", "client_attempt_id": "x"}),
        ("get", f"/api/journeys/{journey_id}/report", None),
    ]:
        if method == "post":
            resp = await client.post(path, json=payload, headers=_headers(token_a))
        else:
            resp = await client.get(path, headers=_headers(token_a))
        assert resp.json()["code"] == 40400, (path, resp.json())

    assert (await _fresh_journey(journey_id)).variant is None


# ==================== 报告 ====================


async def test_report_aggregates_real_events(client, stub_variant_generator):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        journey_id = journey.id

    await client.post(f"/api/journeys/{journey_id}/variant", headers=_headers(token))
    await client.post(
        f"/api/journeys/{journey_id}/attempts",
        json={"answer": "B", "client_attempt_id": "report-c1"},
        headers=_headers(token),
    )

    resp = await client.get(f"/api/journeys/{journey_id}/report", headers=_headers(token))
    body = resp.json()
    assert body["code"] == 0, body
    report = body["data"]
    assert report["journey_id"] == str(journey_id)
    assert report["title"]
    assert report["classroom"]["completed_at"]
    assert report["attempt"]["verdict"] == "correct"
    assert report["evidence"] is not None
    assert len(report["events"]) == 1
    assert report["events"][0]["event_type"] == "quiz_judge"
    assert any("课堂完成" in caveat for caveat in report["caveats"])
    stage_keys = {stage["stage"] for stage in report["stages"]}
    assert {"guided", "classroom", "variant", "attempt"} <= stage_keys
    attempted = next(stage for stage in report["stages"] if stage["stage"] == "attempt")
    assert attempted["done"] is True


async def test_report_guided_stage_uses_tutor_session_completion(client):
    """guided done 只认真实 TutorSession.status=completed；时间取 completed_at。"""
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey = await _make_journey(setup_db, user)
        tutor = TutorSession(
            user_id=user.id,
            conversation_id=journey.conversation_id,
            question_text=PROBLEM,
            status="active",
        )
        setup_db.add(tutor)
        await setup_db.flush()
        journey.tutor_session_id = tutor.id
        await setup_db.commit()
        journey_id = journey.id
        tutor_id = tutor.id

    resp = await client.get(f"/api/journeys/{journey_id}/report", headers=_headers(token))
    guided = next(stage for stage in resp.json()["data"]["stages"] if stage["stage"] == "guided")
    assert guided["done"] is False, "有 tutor_session_id 不等于引导已完成"
    assert guided["at"] is None

    completed_at = datetime(2026, 12, 3, 10, 30, tzinfo=UTC)
    async with async_session_factory() as setup_db:
        tutor = await setup_db.get(TutorSession, tutor_id)
        assert tutor is not None
        tutor.status = "completed"
        tutor.completed_at = completed_at
        await setup_db.commit()

    resp = await client.get(f"/api/journeys/{journey_id}/report", headers=_headers(token))
    guided = next(stage for stage in resp.json()["data"]["stages"] if stage["stage"] == "guided")
    assert guided["done"] is True
    assert guided["at"] == completed_at.isoformat()


# ==================== SmartQuizExecutor.generate_journey_variant ====================


async def test_generate_journey_variant_injects_context_block():
    from app.skills.smart_quiz.main import SmartQuizExecutor

    captured: dict[str, str] = {}

    class FakeLLM:
        async def chat(self, messages, **kwargs):
            captured["prompt"] = messages[0]["content"]
            return {"content": json.dumps(VARIANT, ensure_ascii=False)}

    executor = SmartQuizExecutor()

    async def fake_gates(data, ctx):
        return True, [], []

    executor._three_gates = fake_gates  # type: ignore[method-assign]
    ctx = SkillContext(
        user_id=str(uuid.uuid4()),
        user_role="student",
        conversation_id=str(uuid.uuid4()),
        request_id="journey-variant-unit",
        db=None,  # type: ignore[arg-type]
        llm=FakeLLM(),
    )

    data, notes = await executor.generate_journey_variant(
        "原题：求 f(x)=x^2 在 [0,1] 上的最大值。",
        ctx,
        context_block="【旅程上下文】课堂引用：《数学必修第一册》3.2.1 单调性",
    )
    assert data is not None
    assert data["answer"] == "B"
    assert data["q_type"] == "choice"
    assert notes == []
    assert "【旅程上下文】" in captured["prompt"]
    assert "课堂引用" in captured["prompt"]


# ==================== 题库优先变式（真实高考真题） ====================


@pytest.mark.asyncio
async def test_journey_variant_prefers_real_exam_question_from_bank(db):
    from app.models.question_bank import QuestionBank, stem_hash

    stem = (
        "已知双曲线 x^2/a^2 - y^2/b^2 = 1 (a>0,b>0) 的左焦点为 F，A 是右顶点，"
        "P 是双曲线上一点，满足 |FA|=|FP|，∠FAP=30°，则双曲线离心率为 ()"
    )
    row = QuestionBank(
        stem=stem,
        q_type="choice",
        options={"A": "4", "B": "3", "C": "2", "D": r"$\sqrt{2}$"},
        answer="C",
        analysis="由双曲线定义与余弦定理可求得离心率。",
        difficulty="medium",
        source="2024全国甲卷（理科）",
        year=2024,
        is_real_exam=True,
        scope="student",
        hash=stem_hash(stem),
        image=[],
    )
    db.add(row)
    await db.commit()

    found = await journey_practice_router._find_real_exam_variant(
        db, "已知双曲线 x^2/a^2-y^2/b^2=1，离心率为？"
    )
    assert found is not None
    assert found["source"] == "question_bank"
    assert found["answer"] == "C"
    public = journey_practice_router._public_variant(found)
    assert "answer" not in public
    assert "answer_analysis" not in public
    assert public["source_label"].startswith("高考真题")


def test_public_variant_keeps_image_but_never_answer():
    public = journey_practice_router._public_variant(
        {
            "question_text": "如图，求函数图象。",
            "options": ["A", "B", "C", "D"],
            "answer": "A",
            "answer_analysis": "由图可知选 A。",
            "image": ["data:image/png;base64,AAAA"],
            "source": "question_bank",
            "source_label": "高考真题 · 2017新课标Ⅰ",
            "verified": True,
        }
    )
    assert public["image"] == ["data:image/png;base64,AAAA"]
    assert public["source_label"] == "高考真题 · 2017新课标Ⅰ"
    assert "answer" not in public
