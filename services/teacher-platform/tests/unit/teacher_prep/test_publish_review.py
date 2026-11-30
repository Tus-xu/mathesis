"""S6 发布审阅 + 版本/hash 复核（8100 侧最小审批）。

覆盖：
- `GET /prep/sessions/{id}/publish-review` 返回真实 deck revision/sha/页数、
  最新 plan revision/sha/标题、课堂摘要（script_ready/generated_at 可确定统计）；
- 无 deck → 200 + deck:null（不是 409），前端展示空态；
- 跨教师 session → 403；
- 发布携带 expected deck revision/sha、plan revision/sha：不一致 → 409
  （`data.error_key=publish_version_conflict` + current 快照），且**不**调用 8000；
- 一致 → 正常进入 8000 调用；
- 旧请求不带 expected 字段 → 保持向后兼容。

全程 SQLite + FakeApiTransport：不真实调 8000 / MinIO。
"""

from __future__ import annotations

import hashlib
import json
import uuid

import httpx
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.db.models  # noqa: F401 —— 注册全部 ORM 模型到 Base.metadata
import app.teacher_prep.router as prep_router
from app.core.deps import get_current_user, get_session
from app.core.security import UserToken
from app.db.base import Base
from app.ppt_v2.domain.spec import (
    DeckMetadata,
    SlideSpec,
    TeachingDeckSpec,
    TextbookSourceRef,
)
from app.ppt_v2.persistence.models import PptV2DeckSpecRecord
from app.teacher_prep.models import TeachingBlueprintRow, TeachingSessionRow
from app.teacher_prep.specs.models import LessonPlanSpecRow, SpecProjectionRow
from app.teacher_prep_v2.adapters.api8000 import Api8000Adapter, FakeApiTransport
from app.teacher_prep_v2.adapters.mapping import InMemoryMappingRegistry

TEACHER = "11111111-1111-1111-1111-111111111111"
OTHER_TEACHER = "44444444-4444-4444-4444-444444444444"
CLASS_A = "22222222-2222-2222-2222-222222222222"
CLASS_B = "33333333-3333-3333-3333-333333333333"
TOKEN = "jwt-teacher-token"
BASE = "/api/teacher-v3/prep"


# ── 离线 DB / 8000 fake（与 test_classroom_publish.py 同款）──────────────────


@pytest_asyncio.fixture
async def db() -> AsyncSession:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


class Fake8000:
    """8000 事实模拟：班成员表 + 课堂课件创建端点（记录真实下发载荷）。"""

    def __init__(self) -> None:
        self.members: dict[str, dict] = {}
        self.courseware_calls: list[dict] = []
        self.courseware_response: tuple[int, dict | None] = (
            200,
            {"code": 0, "data": {"courseware_id": "cw-8000-1", "status": "preparing"}},
        )
        self.transport = FakeApiTransport()
        self.transport.handler = self.handle

    def set_member(self, class_id: str) -> None:
        self.members[class_id] = {
            "class_id": class_id,
            "user_id": TEACHER,
            "member_role": "teacher",
            "confirmed": True,
        }

    def handle(self, method: str, path: str, token: str, json_body: dict | None):
        if path == "/api/teacher/classroom-coursewares":
            self.courseware_calls.append(json_body or {})
            return self.courseware_response
        if path.startswith("/api/classes/"):
            cid = path.split("/")[3] if len(path.split("/")) > 3 else ""
            member = self.members.get(cid)
            if member is None:
                return 404, {"detail": "member not found"}
            return 200, member
        return 404, {"detail": "unknown path"}


@pytest_asyncio.fixture
async def api8000() -> Fake8000:
    return Fake8000()


@pytest_asyncio.fixture
async def adapter(api8000: Fake8000) -> Api8000Adapter:
    return Api8000Adapter(api8000.transport, InMemoryMappingRegistry())


@pytest_asyncio.fixture
async def api_app(db: AsyncSession, adapter: Api8000Adapter):
    from main import create_app

    application = create_app()
    original = prep_router._adapter
    prep_router._adapter = lambda: adapter  # type: ignore[assignment]

    async def _override_db():
        yield db

    def _override_user() -> UserToken:
        return UserToken(user_id=TEACHER, name="张老师", role="teacher", school_id=None)

    application.dependency_overrides[get_session] = _override_db
    application.dependency_overrides[get_current_user] = _override_user
    yield application
    prep_router._adapter = original


def _client(application) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    )


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


class FakeStorage:
    """MinIO 假读：无资产 deck 不应触达真实存储。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def get_bytes(self, bucket: str, object_name: str) -> bytes:  # pragma: no cover
        self.calls.append((bucket, object_name))
        raise KeyError(object_name)


# ── 种子 ────────────────────────────────────────────────────────────────────


def _canonical_sha(payload: dict) -> str:
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _slide(
    slide_id: str,
    *,
    title: str,
    type_: str = "concept",
    note: str | None = None,
) -> SlideSpec:
    return SlideSpec(
        id=slide_id,
        type=type_,
        teaching_goal="掌握本页教学要点",
        title=title,
        content="",
        speaker_note=note,
        layout_hint=type_,
    )


def _deck(*, slides: list[SlideSpec], title: str = "1.1 合成集合", revision: int = 7) -> TeachingDeckSpec:
    return TeachingDeckSpec(
        id=str(uuid.uuid4()),
        revision=revision,
        metadata=DeckMetadata(title=title, grade="高一"),
        textbook_sources=[
            TextbookSourceRef(textbook_id=str(uuid.uuid4()), section_id=str(uuid.uuid4()))
        ],
        slides=slides,
        assets=[],
        speaker_notes={},
    )


async def _seed_session(
    session: AsyncSession,
    *,
    teacher: str = TEACHER,
    class_id: str = CLASS_A,
    title: str = "合成集合备课",
) -> TeachingSessionRow:
    row = TeachingSessionRow(
        id=uuid.uuid4(),
        teacher_id=uuid.UUID(teacher),
        class_id=uuid.UUID(class_id),
        status="active",
        revision=1,
        title=title,
    )
    session.add(row)
    await session.flush()
    return row


async def _attach_deck(
    session: AsyncSession,
    session_row: TeachingSessionRow,
    spec: TeachingDeckSpec,
) -> PptV2DeckSpecRecord:
    deck_row = PptV2DeckSpecRecord(
        id=uuid.uuid4(),
        school_id=session_row.class_id,
        schema_version="2.0.0",
        revision=spec.revision,
        spec=spec.model_dump(mode="json"),
    )
    session.add(deck_row)
    blueprint = TeachingBlueprintRow(
        id=uuid.uuid4(),
        session_id=session_row.id,
        status="confirmed",
        revision=1,
        title="合成蓝图",
        body={"title": spec.metadata.title},
    )
    session.add(blueprint)
    await session.flush()
    session.add(
        SpecProjectionRow(
            session_id=session_row.id,
            blueprint_id=blueprint.id,
            kind="deck",
            spec_target_id=deck_row.id,
            projection_hash="h" * 64,
            approved_blueprint_revision=1,
            context_snapshot_hash="c" * 64,
            lineage={},
            idempotency_key=f"seed-{uuid.uuid4().hex[:16]}",
            request_hash="r" * 64,
        )
    )
    await session.flush()
    return deck_row


async def _seed_plan(
    session: AsyncSession,
    session_row: TeachingSessionRow,
    *,
    revision: int = 2,
    title: str = "合成教案",
) -> LessonPlanSpecRow:
    blueprint = TeachingBlueprintRow(
        id=uuid.uuid4(),
        session_id=session_row.id,
        status="confirmed",
        revision=1,
        title="合成蓝图",
        body={"title": title},
    )
    session.add(blueprint)
    await session.flush()
    row = LessonPlanSpecRow(
        session_id=session_row.id,
        blueprint_id=blueprint.id,
        schema_version="1.0.0",
        purpose="lesson_plan",
        revision=revision,
        body={"metadata": {"title": title}, "revision": revision},
        approved_blueprint_revision=1,
        context_snapshot_hash="c" * 64,
    )
    session.add(row)
    await session.flush()
    return row


async def _latest_plan(session: AsyncSession, session_row: TeachingSessionRow) -> LessonPlanSpecRow:
    return (
        await session.execute(
            select(LessonPlanSpecRow)
            .where(LessonPlanSpecRow.session_id == session_row.id)
            .order_by(LessonPlanSpecRow.revision.desc())
            .limit(1)
        )
    ).scalar_one()


def _three_slides() -> list[SlideSpec]:
    return [
        _slide("slide-1", type_="title", title="1.1 合成集合", note="同学们好，今天我们学习集合。"),
        _slide("slide-2", title="元素与集合", note=None),
        _slide("slide-3", type_="summary", title="课堂小结", note="回顾三条性质。"),
    ]


def _review_url(session_id: str) -> str:
    return f"{BASE}/sessions/{session_id}/publish-review"


def _publish_url(session_id: str) -> str:
    return f"{BASE}/sessions/{session_id}/publish-classroom"


async def _seed_publishable(
    db: AsyncSession,
    *,
    deck_revision: int = 7,
    plan_revision: int = 2,
    with_plan: bool = True,
    with_deck: bool = True,
):
    session_row = await _seed_session(db)
    deck_row = None
    plan_row = None
    if with_deck:
        deck_row = await _attach_deck(db, session_row, _deck(slides=_three_slides(), revision=deck_revision))
    if with_plan:
        plan_row = await _seed_plan(db, session_row, revision=plan_revision)
    await db.commit()
    return session_row, deck_row, plan_row


# ── 审阅端点 ────────────────────────────────────────────────────────────────


async def test_publish_review_returns_real_revision_sha_and_pages(
    api_app, api8000: Fake8000, db: AsyncSession
) -> None:
    session_row, deck_row, plan_row = await _seed_publishable(db)
    api8000.set_member(CLASS_A)

    async with _client(api_app) as client:
        resp = await client.get(_review_url(str(session_row.id)), headers=_headers())

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    deck = data["deck"]
    assert deck["deck_id"] == str(deck_row.id)
    assert deck["revision"] == 7
    assert deck["sha256"] == _canonical_sha(deck_row.spec)
    assert deck["pages"] == 3
    assert deck["title"] == "1.1 合成集合"

    plan = data["plan"]
    assert plan["spec_id"] == str(plan_row.id)
    assert plan["revision"] == 2
    assert plan["sha256"] == _canonical_sha(plan_row.body)
    assert plan["title"] == "合成教案"

    classroom = data["classroom"]
    assert classroom["script_ready"] is True  # slide-1 / slide-3 有 speaker_note
    assert classroom["practice_count"] == 0
    assert classroom["interaction_count"] == 0
    assert classroom["generated_at"] is not None

    # 练习/互动数量 8100 无法真实取得 → 0 + warning，不编造
    assert any("8000" in w and "练习" in w for w in data["warnings"])
    # 审阅是只读的：不触发发布
    assert api8000.courseware_calls == []


async def test_publish_review_without_deck_returns_null_deck(
    api_app, api8000: Fake8000, db: AsyncSession
) -> None:
    session_row, _, _ = await _seed_publishable(db, with_deck=False, with_plan=False)
    api8000.set_member(CLASS_A)

    async with _client(api_app) as client:
        resp = await client.get(_review_url(str(session_row.id)), headers=_headers())

    assert resp.status_code == 200, resp.text  # 不 409：前端展示空态
    data = resp.json()["data"]
    assert data["deck"] is None
    assert data["plan"] is None
    assert data["classroom"]["script_ready"] is False
    assert data["classroom"]["generated_at"] is None
    assert any("还没有生成的课件" in w for w in data["warnings"])


async def test_publish_review_foreign_session_403(
    api_app, api8000: Fake8000, db: AsyncSession
) -> None:
    other_session = await _seed_session(db, teacher=OTHER_TEACHER, class_id=CLASS_B)
    await db.commit()
    api8000.set_member(CLASS_B)

    async with _client(api_app) as client:
        resp = await client.get(_review_url(str(other_session.id)), headers=_headers())

    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == 40301


# ── 发布前版本复核 ──────────────────────────────────────────────────────────


async def test_publish_deck_revision_changed_409(
    api_app, api8000: Fake8000, db: AsyncSession, monkeypatch
) -> None:
    monkeypatch.setattr("app.storage.minio.get_storage", lambda: FakeStorage())
    session_row, deck_row, plan_row = await _seed_publishable(db, deck_revision=7)
    api8000.set_member(CLASS_A)

    async with _client(api_app) as client:
        resp = await client.post(
            _publish_url(str(session_row.id)),
            json={"class_id": CLASS_A, "expected_deck_revision": 6},
            headers=_headers(),
        )

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == 40900
    current = body["data"]["current"]
    assert body["data"]["error_key"] == "publish_version_conflict"
    assert current["deck_revision"] == 7
    assert current["deck_sha"] == _canonical_sha(deck_row.spec)
    assert current["plan_revision"] == 2
    assert current["plan_sha"] == _canonical_sha(plan_row.body)
    assert api8000.courseware_calls == []  # 先复核后发布，绝不先发后验


async def test_publish_deck_sha_changed_409(
    api_app, api8000: Fake8000, db: AsyncSession, monkeypatch
) -> None:
    monkeypatch.setattr("app.storage.minio.get_storage", lambda: FakeStorage())
    session_row, _, _ = await _seed_publishable(db, deck_revision=7)
    api8000.set_member(CLASS_A)

    async with _client(api_app) as client:
        resp = await client.post(
            _publish_url(str(session_row.id)),
            json={
                "class_id": CLASS_A,
                "expected_deck_revision": 7,
                "expected_deck_sha": "0" * 64,
            },
            headers=_headers(),
        )

    assert resp.status_code == 409, resp.text
    assert resp.json()["data"]["error_key"] == "publish_version_conflict"
    assert api8000.courseware_calls == []


async def test_publish_plan_revision_changed_409(
    api_app, api8000: Fake8000, db: AsyncSession, monkeypatch
) -> None:
    monkeypatch.setattr("app.storage.minio.get_storage", lambda: FakeStorage())
    session_row, deck_row, _ = await _seed_publishable(db, deck_revision=7, plan_revision=2)
    api8000.set_member(CLASS_A)

    async with _client(api_app) as client:
        resp = await client.post(
            _publish_url(str(session_row.id)),
            json={
                "class_id": CLASS_A,
                "expected_deck_revision": 7,
                "expected_deck_sha": _canonical_sha(deck_row.spec),
                "expected_plan_revision": 1,
            },
            headers=_headers(),
        )

    assert resp.status_code == 409, resp.text
    assert resp.json()["data"]["current"]["plan_revision"] == 2
    assert api8000.courseware_calls == []


async def test_publish_plan_sha_changed_409(
    api_app, api8000: Fake8000, db: AsyncSession, monkeypatch
) -> None:
    monkeypatch.setattr("app.storage.minio.get_storage", lambda: FakeStorage())
    session_row, deck_row, _ = await _seed_publishable(db, deck_revision=7, plan_revision=2)
    api8000.set_member(CLASS_A)

    async with _client(api_app) as client:
        resp = await client.post(
            _publish_url(str(session_row.id)),
            json={
                "class_id": CLASS_A,
                "expected_deck_revision": 7,
                "expected_deck_sha": _canonical_sha(deck_row.spec),
                "expected_plan_revision": 2,
                "expected_plan_sha": "f" * 64,
            },
            headers=_headers(),
        )

    assert resp.status_code == 409, resp.text
    assert resp.json()["data"]["error_key"] == "publish_version_conflict"
    assert api8000.courseware_calls == []


async def test_publish_expected_versions_match_calls_8000(
    api_app, api8000: Fake8000, db: AsyncSession, monkeypatch
) -> None:
    monkeypatch.setattr("app.storage.minio.get_storage", lambda: FakeStorage())
    session_row, deck_row, plan_row = await _seed_publishable(db, deck_revision=7, plan_revision=2)
    api8000.set_member(CLASS_A)

    async with _client(api_app) as client:
        resp = await client.post(
            _publish_url(str(session_row.id)),
            json={
                "class_id": CLASS_A,
                "expected_deck_revision": 7,
                "expected_deck_sha": _canonical_sha(deck_row.spec),
                "expected_plan_revision": 2,
                "expected_plan_sha": _canonical_sha(plan_row.body),
            },
            headers=_headers(),
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["courseware_id"] == "cw-8000-1"
    assert data["deck_revision"] == 7
    assert data["deck_sha"] == _canonical_sha(deck_row.spec)
    assert len(api8000.courseware_calls) == 1
    assert api8000.courseware_calls[0]["deck_revision"] == 7


async def test_publish_without_expected_fields_remains_compatible(
    api_app, api8000: Fake8000, db: AsyncSession, monkeypatch
) -> None:
    monkeypatch.setattr("app.storage.minio.get_storage", lambda: FakeStorage())
    session_row, deck_row, _ = await _seed_publishable(db, deck_revision=7)
    api8000.set_member(CLASS_A)

    async with _client(api_app) as client:
        resp = await client.post(
            _publish_url(str(session_row.id)),
            json={"class_id": CLASS_A},
            headers=_headers(),
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["courseware_id"] == "cw-8000-1"
    assert data["deck_revision"] == 7
    assert data["deck_sha"] == _canonical_sha(deck_row.spec)
    assert len(api8000.courseware_calls) == 1
