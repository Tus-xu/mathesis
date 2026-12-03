"""完整学习旅程 · 课堂集成测试（Task 4）

覆盖：
- POST /api/classroom/sessions 携带 journey_id：校验归属、用 journey.problem_text
  作为生成主题、description 写入 source_ref 并在生成时使用、commit 后绑定旅程；
- 金标就绪门：status=ready、页数齐、无 failed 页、overall!=failed 才 classroom_ready，
  否则保持 classroom_pending 并写入真实原因；
- POST /api/classroom/sessions/{id}/complete：owner/status 校验、服务端 UTC 完成时间、
  LearningEvent 幂等键 journey:{id}:classroom_completed、重复调用只生效一次；
- retrieve_classroom_evidence 透传 viewer_id（检索主体 ACL）；
- classroom.session 任务处理器校验 course/session 归属。

运行：cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_classroom.py -q
（conftest 强制隔离测试库，不触网、不启动真实课堂生成）
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.domains.classroom import stage_router
from app.domains.classroom.rag_orchestrator import (
    build_classroom_retrieval_plan,
    retrieve_classroom_evidence,
)
from app.main import app
from app.models.classroom import ClassroomSession
from app.models.conversation import Conversation
from app.models.course import Course
from app.models.database import async_session_factory, get_db
from app.models.learning_event import LearningEvent
from app.models.user import User
from app.services import learning_journey as journey_service
from app.services.task_handlers_classroom import classroom_session as classroom_task_handler
from app.services.task_runner import TaskPermanentError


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


async def _make_user(db: AsyncSession) -> User:
    user = User(phone=f"136{uuid.uuid4().int % 100000000:08d}", nickname="journey-classroom")
    db.add(user)
    await db.flush()
    return user


async def _make_journey(
    db: AsyncSession, user: User, problem_text: str
) -> tuple[journey_service.LearningJourney, Conversation]:
    conversation = Conversation(user_id=user.id, active_role="student", title="旅程课堂测试")
    db.add(conversation)
    await db.flush()
    journey = await journey_service.create_journey(
        db,
        user_id=user.id,
        conversation_id=conversation.id,
        tutor_session_id=None,
        problem_text=problem_text,
    )
    await db.commit()
    return journey, conversation


async def _fresh_journey(journey_id: uuid.UUID) -> journey_service.LearningJourney:
    async with async_session_factory() as check_db:
        journey = await check_db.get(journey_service.LearningJourney, journey_id)
        assert journey is not None
        await check_db.refresh(journey)
        return journey


async def _count_events(idempotency_key: str) -> int:
    async with async_session_factory() as check_db:
        return int(
            await check_db.scalar(
                select(func.count())
                .select_from(LearningEvent)
                .where(LearningEvent.idempotency_key == idempotency_key)
            )
            or 0
        )


def _ready_slides(count: int = 8) -> list[dict]:
    return [{"order": i, "title": f"第{i}页"} for i in range(1, count + 1)]


# ==================== 创建课堂：journey 绑定 / 主题 / description ====================


async def test_create_session_with_journey_binds_and_uses_problem(client, monkeypatch):
    token, user_id = await _register_and_login(client)
    problem = "已知函数 f(x)=x^2-4x+3，求 f(x) 在区间 [0,3] 上的最大值与最小值。"
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey, _ = await _make_journey(setup_db, user, problem)
        journey_id = journey.id

    generation_calls: list[str] = []

    async def fake_run_generation(session_id: str) -> None:
        generation_calls.append(session_id)

    monkeypatch.setattr(stage_router, "_run_generation", fake_run_generation)

    resp = await client.post(
        "/api/classroom/sessions",
        json={
            "journey_id": str(journey_id),
            "topic": None,
            "description": "重点讲配方法与端点比较",
            "slide_count": 8,
            "mode": "topic",
            "source_type": "journey",
        },
        headers=_headers(token),
    )
    body = resp.json()
    assert body["code"] == 0, body

    session_id = uuid.UUID(body["data"]["session_id"])
    updated = await _fresh_journey(journey_id)
    assert updated.classroom_session_id == session_id
    assert updated.milestone == "classroom_pending"

    async with async_session_factory() as check_db:
        session = await check_db.get(ClassroomSession, session_id)
        assert session is not None
        assert session.user_id == user_id
        assert session.source_type == "journey"
        assert session.title == problem[:180]
        source_ref = dict(session.source_ref or {})
        assert source_ref["journey_id"] == str(journey_id)
        assert source_ref["journey_problem_text"] == problem
        assert source_ref["description"] == "重点讲配方法与端点比较"


async def test_create_session_rejects_foreign_journey(client):
    token_a, _ = await _register_and_login(client)
    _, user_b_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        # 用 B 的真实用户行建旅程，A 尝试绑定必须 404
        user_b = await setup_db.get(User, user_b_id)
        assert user_b is not None
        journey, _ = await _make_journey(setup_db, user_b, "解方程 2x+3=7")
        journey_id = journey.id

    resp = await client.post(
        "/api/classroom/sessions",
        json={"journey_id": str(journey_id), "slide_count": 8, "source_type": "journey"},
        headers=_headers(token_a),
    )
    assert resp.json()["code"] == 40400
    assert (await _fresh_journey(journey_id)).classroom_session_id is None


# ==================== 金标就绪门 ====================


def test_journey_gate_rejects_failed_pages_and_short_slides():
    failed = SimpleNamespace(
        status="ready",
        slides=_ready_slides(8),
        outlines=_ready_slides(8),
        slide_count=8,
        verification={
            "overall": "failed",
            "per_slide": [{"idx": 1, "status": "failed", "detail": "公式错误"}],
        },
    )
    ready, reason = stage_router.evaluate_journey_classroom_gate(failed)
    assert ready is False
    assert "failed_pages" in (reason or "")

    short = SimpleNamespace(
        status="ready",
        slides=_ready_slides(7),
        outlines=_ready_slides(8),
        slide_count=8,
        verification={"overall": "verified", "per_slide": []},
    )
    ready, reason = stage_router.evaluate_journey_classroom_gate(short)
    assert ready is False
    assert "slide_count_mismatch" in (reason or "")


async def test_journey_gate_failure_keeps_pending_with_reason(db):
    user = await _make_user(db)
    journey, _ = await _make_journey(db, user, "求证：三角形内角和为 180 度")
    await journey_service.bind_classroom(db, journey, session_id=uuid.uuid4())
    await db.commit()

    stub = SimpleNamespace(
        status="ready",
        slides=_ready_slides(8),
        outlines=_ready_slides(8),
        slide_count=8,
        verification={
            "overall": "failed",
            "per_slide": [{"idx": 2, "status": "failed", "detail": "立体几何坐标错误"}],
        },
    )
    ready, reason = stage_router.evaluate_journey_classroom_gate(stub)
    await journey_service.mark_classroom_ready(db, journey.id, ready=ready, reason=reason)
    await db.commit()

    updated = await _fresh_journey(journey.id)
    assert updated.milestone == "classroom_pending"
    gate = (updated.evidence or {}).get("classroom_gate") or {}
    assert gate.get("ready") is False
    assert "failed_pages" in (gate.get("reason") or "")


async def test_gate_ignores_forged_journey_source_ref(db):
    """source_ref 可由客户端提交：未真实绑定的 journey_id 不得被回执更新。"""
    user_a = await _make_user(db)
    user_b = await _make_user(db)
    journey, _ = await _make_journey(db, user_a, "求证：√2 是无理数")

    forged = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user_b.id,
        source_ref={"journey_id": str(journey.id)},
    )
    await stage_router._apply_journey_classroom_gate(
        db, forged, ready=True, reason=None
    )

    updated = await _fresh_journey(journey.id)
    assert updated.milestone == "guiding"
    assert updated.classroom_session_id is None


async def test_generation_failure_marks_journey_pending_with_reason(db):
    """生成失败（课程不存在）也必须回执金标门：pending + 真实原因。"""
    user = await _make_user(db)
    journey, _ = await _make_journey(db, user, "求数列 1,1/2,1/4,... 的前 n 项和")
    session = ClassroomSession(
        course_id=uuid.uuid4(),
        user_id=user.id,
        title="旅程课堂",
        mode="topic",
        slide_count=8,
        status="generating",
        source_type="journey",
        source_ref={
            "journey_id": str(journey.id),
            "journey_problem_text": "求数列 1,1/2,1/4,... 的前 n 项和",
        },
    )
    db.add(session)
    await db.flush()
    await journey_service.bind_classroom(db, journey, session_id=session.id)
    await db.commit()
    session_id = session.id

    await stage_router._run_generation_inner(str(session_id))

    updated = await _fresh_journey(journey.id)
    assert updated.milestone == "classroom_pending"
    gate = (updated.evidence or {}).get("classroom_gate") or {}
    assert gate.get("ready") is False
    assert "course_not_found" in (gate.get("reason") or "")


async def test_journey_gate_accepts_complete_verified_classroom(db):
    user = await _make_user(db)
    journey, _ = await _make_journey(db, user, "求圆 x^2+y^2=4 的切线方程")
    await journey_service.bind_classroom(db, journey, session_id=uuid.uuid4())
    await db.commit()

    stub = SimpleNamespace(
        status="ready",
        slides=_ready_slides(8),
        outlines=_ready_slides(8),
        slide_count=8,
        verification={
            "overall": "verified",
            "per_slide": [{"idx": i, "status": "verified"} for i in range(1, 9)],
        },
    )
    ready, reason = stage_router.evaluate_journey_classroom_gate(stub)
    assert ready is True and reason is None

    await journey_service.mark_classroom_ready(db, journey.id, ready=ready, reason=reason)
    await db.commit()
    updated = await _fresh_journey(journey.id)
    assert updated.milestone == "classroom_ready"


# ==================== 完成回执 ====================


async def _bind_ready_classroom(db: AsyncSession, journey, user: User, status: str = "ready"):
    session = ClassroomSession(
        user_id=user.id,
        title="旅程课堂",
        mode="topic",
        slide_count=8,
        status=status,
        source_type="journey",
        source_ref={"journey_id": str(journey.id)},
    )
    db.add(session)
    await db.flush()
    await journey_service.bind_classroom(db, journey, session_id=session.id)
    if status == "ready":
        await journey_service.mark_classroom_ready(db, journey.id, ready=True)
    await db.commit()
    return session


async def test_complete_requires_owner_and_ready_and_is_idempotent(client, db):
    token_a, user_a_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user_a = await setup_db.get(User, user_a_id)
        assert user_a is not None
        journey, _ = await _make_journey(setup_db, user_a, "解不等式 |x-1| < 2")
        session = await _bind_ready_classroom(setup_db, journey, user_a)
        journey_id, session_id = journey.id, session.id

    event_key = f"journey:{journey_id}:classroom_completed"
    first = await client.post(
        f"/api/classroom/sessions/{session_id}/complete", headers=_headers(token_a)
    )
    body = first.json()
    assert body["code"] == 0, body
    completed_at = body["data"].get("classroom_completed_at") or body["data"].get("completed_at")
    assert completed_at, body
    assert "+00:00" in completed_at or completed_at.endswith("Z")

    updated = await _fresh_journey(journey_id)
    assert updated.milestone == "classroom_completed"
    assert updated.classroom_completed_at is not None
    assert await _count_events(event_key) == 1

    second = await client.post(
        f"/api/classroom/sessions/{session_id}/complete", headers=_headers(token_a)
    )
    body2 = second.json()
    assert body2["code"] == 0, body2
    assert (
        body2["data"].get("classroom_completed_at") or body2["data"].get("completed_at")
    ) == completed_at
    assert await _count_events(event_key) == 1

    token_b, _ = await _register_and_login(client)
    forbidden = await client.post(
        f"/api/classroom/sessions/{session_id}/complete", headers=_headers(token_b)
    )
    assert forbidden.json()["code"] == 40400
    assert (await _fresh_journey(journey_id)).milestone == "classroom_completed"


async def test_complete_rejects_not_ready_classroom(client, db):
    token, user_id = await _register_and_login(client)
    async with async_session_factory() as setup_db:
        user = await setup_db.get(User, user_id)
        assert user is not None
        journey, _ = await _make_journey(setup_db, user, "求函数 y=sin x 的周期")
        session = await _bind_ready_classroom(setup_db, journey, user, status="generating")
        journey_id, session_id = journey.id, session.id

    resp = await client.post(
        f"/api/classroom/sessions/{session_id}/complete", headers=_headers(token)
    )
    body = resp.json()
    assert body["code"] == 40901, body
    updated = await _fresh_journey(journey_id)
    assert updated.milestone == "classroom_pending"
    assert updated.classroom_completed_at is None


# ==================== 检索主体透传 ====================


async def test_retrieve_classroom_evidence_passes_viewer_id():
    class RAG:
        kwargs: dict | None = None

        async def retrieve(self, query, **kwargs):
            self.kwargs = {"query": query, **kwargs}
            return SimpleNamespace(answerable=False, chunks=[])

    viewer_id = uuid.uuid4()
    rag = RAG()
    evidence = await retrieve_classroom_evidence(
        build_classroom_retrieval_plan("函数的单调性", parse_quality=None),
        db=object(),
        rag=rag,
        viewer_id=viewer_id,
    )
    assert rag.kwargs is not None
    assert rag.kwargs["viewer_id"] == viewer_id
    assert evidence["status"] in {"unavailable", "empty", "grounded"}


# ==================== 任务处理器归属校验 ====================


async def _noop_progress(_stage: str, _pct: int) -> None:  # pragma: no cover - 不应被调用
    raise AssertionError("归属校验失败前不应写进度")


async def test_classroom_handler_rejects_foreign_course(db):
    owner = await _make_user(db)
    stranger = await _make_user(db)
    course = Course(user_id=owner.id, title="别人的课", transcript="字幕", status="ready")
    db.add(course)
    await db.commit()

    from app.models.task import Task

    task = Task(
        user_id=stranger.id,
        kind="classroom.session",
        payload={"course_id": str(course.id)},
        idempotency_key=f"journey-classroom-{uuid.uuid4()}",
    )
    with pytest.raises(TaskPermanentError) as exc:
        await classroom_task_handler(task, db, _noop_progress)
    assert "无权" in str(exc.value)


async def test_classroom_handler_rejects_foreign_reused_session(db):
    owner = await _make_user(db)
    stranger = await _make_user(db)
    course = Course(user_id=stranger.id, title="自己的课", transcript="字幕", status="ready")
    db.add(course)
    await db.flush()
    foreign_session = ClassroomSession(
        course_id=course.id,
        user_id=owner.id,
        title="别人上次的课堂",
        mode="sync",
        slide_count=8,
        status="ready",
        source_type="topic",
    )
    db.add(foreign_session)
    await db.commit()

    from app.models.task import Task

    task = Task(
        user_id=stranger.id,
        kind="classroom.session",
        payload={"course_id": str(course.id), "_session_id": str(foreign_session.id)},
        idempotency_key=f"journey-classroom-{uuid.uuid4()}",
    )
    with pytest.raises(TaskPermanentError) as exc:
        await classroom_task_handler(task, db, _noop_progress)
    assert "无权" in str(exc.value)
