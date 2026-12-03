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

import json
import uuid
from datetime import UTC, datetime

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
    MILESTONE_CLASSROOM_READY,
    MILESTONE_COMPLETED,
    MILESTONE_PRACTICING,
    JourneyAttempt,
    LearningJourney,
)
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
