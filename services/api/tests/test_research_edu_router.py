"""8000 教育科研网关路由（Task 6）。

护栏：

1. feature flag 关闭时两个端点必须 404，且不得触达学生数据或 8300；
2. **先授权后聚合**：8300 项目级授权失败（404/403）时不得调用 ``build_snapshot``；
3. 客户端提供的 ``aggregates`` 一律忽略，转发体只使用服务端快照；
4. 发布要求 pack ``status="approved"``；
5. 8300 回调发布失败时 ``db.rollback()``，不得留下半写知识库文档。

全部 8300 调用通过 ``_call_8300`` 桩替换，不发起真实网络请求。
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.domains.identity.types import CurrentIdentity
from app.gateway import research_edu_router as edu
from app.gateway.auth import get_current_user
from app.main import app
from app.models.database import get_db
from app.services.education_analytics import EducationSnapshotPayload

PROJECT_ID = "11111111-1111-1111-1111-111111111111"
PACK_ID = "22222222-2222-2222-2222-222222222222"
DOC_ID = uuid.UUID("33333333-3333-3333-3333-333333333333")
USER_ID = uuid.UUID("44444444-4444-4444-4444-444444444444")

DATASET_PATH = f"/api/research-vnext/projects/{PROJECT_ID}/edu/datasets"
PACK_PATH = f"/api/research-vnext/projects/{PROJECT_ID}/edu/knowledge-packs/{PACK_ID}"
PROJECT_AUTH_PATH = f"/api/research-vnext/projects/{PROJECT_ID}"


class Fake8300:
    """``_call_8300`` 桩：记录调用并按 handler 返回。"""

    def __init__(self, handler: Callable[[str, str, dict | None], httpx.Response]) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    async def __call__(
        self,
        method: str,
        path: str,
        *,
        identity: CurrentIdentity,
        trace_id: str,
        json_body: dict | None = None,
    ) -> httpx.Response:
        self.calls.append(
            {
                "method": method,
                "path": path,
                "json": json_body,
                "identity": identity,
                "trace_id": trace_id,
            }
        )
        return self.handler(method, path, json_body)


class FakeSession:
    """只覆盖发布路径用到的会话接口。"""

    def __init__(self) -> None:
        self.rollbacks = 0

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def flush(self) -> None:
        return None


class _SnapshotRecorder:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, db, **kwargs):  # noqa: ANN001, ANN202
        self.calls.append(kwargs)
        return _payload()


def _payload(
    *,
    insufficient: bool = False,
    aggregates: dict | None = None,
) -> EducationSnapshotPayload:
    return EducationSnapshotPayload(
        sample_size=42,
        record_count=100,
        kps_count=1,
        variables=[{"name": "kp_code", "type": "string", "description": "知识点编码"}],
        aggregates=aggregates
        or {
            "kps": [{"code": "kp-1", "name": "一元二次方程", "mastery": 0.62, "n": 42}],
            "errors": [],
            "gaps": [],
            "trend": {"labels": [], "series": []},
        },
        insufficient=insufficient,
        suppressed=[],
        source="student_learning",
    )


@pytest.fixture
def identity() -> CurrentIdentity:
    return CurrentIdentity(
        user_id=USER_ID,
        session_id=uuid.uuid4(),
        active_role="researcher",
        security_version=1,
    )


@pytest_asyncio.fixture
async def client(identity: CurrentIdentity):
    session = FakeSession()

    async def _identity() -> CurrentIdentity:
        return identity

    def _db() -> FakeSession:
        return session

    app.dependency_overrides[get_current_user] = _identity
    app.dependency_overrides[get_db] = _db
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac, session
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture(autouse=True)
def _edu_env(monkeypatch):
    """打开 flag、提供网关密钥，并隔离真实 embedder / 8300。"""
    monkeypatch.setattr(settings, "education_research_enabled", True, raising=False)
    monkeypatch.setattr(settings, "research_gateway_hmac_secret", "test-secret", raising=False)
    monkeypatch.setattr(settings, "education_research_min_sample", 30, raising=False)

    async def _resolve(_db):  # noqa: ANN202
        return None

    monkeypatch.setattr(edu, "resolve_embedding_config", _resolve, raising=False)
    monkeypatch.setattr(edu, "EmbeddingProvider", lambda _cfg=None: object(), raising=False)


def _dataset_body(**overrides: Any) -> dict[str, Any]:
    body = {
        "name": "八年级掌握度研究",
        "window_start": "2026-01-01T00:00:00+00:00",
        "window_end": "2026-02-01T00:00:00+00:00",
        "grade": "8",
    }
    body.update(overrides)
    return body


# ── 1. feature flag ──────────────────────────────────────────────────────


async def test_feature_flag_off_returns_404(client, monkeypatch) -> None:
    ac, _session = client
    monkeypatch.setattr(settings, "education_research_enabled", False, raising=False)
    rec = _SnapshotRecorder()
    monkeypatch.setattr(edu, "build_snapshot", rec, raising=False)

    ds = await ac.post(DATASET_PATH, json=_dataset_body())
    pub = await ac.post(f"{PACK_PATH}/publish", json={})

    assert ds.status_code == 404
    assert pub.status_code == 404
    assert ds.json()["error"]["code"] == "NOT_FOUND"
    assert rec.calls == []


async def test_anonymous_flag_off_returns_404(monkeypatch) -> None:
    """router 级 flag 依赖必须早于鉴权：匿名调用者也得到 404，而不是 401。"""
    monkeypatch.setattr(settings, "education_research_enabled", False, raising=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.post(DATASET_PATH, json=_dataset_body())

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


# ── 2. 客户端 aggregates 被忽略 ─────────────────────────────────────────


async def test_snapshot_ignores_client_aggregate(client, monkeypatch) -> None:
    ac, _session = client
    snapshot = _payload(
        aggregates={
            "kps": [{"code": "kp-1", "name": "一元二次方程", "mastery": 0.62, "n": 42}],
            "errors": [{"type": "concept", "count": 40}],
            "gaps": [],
            "trend": {"labels": ["2026-01-05"], "series": []},
        }
    )

    async def _snapshot(db, **kwargs):  # noqa: ANN001, ANN202
        return snapshot

    def handler(method: str, path: str, body: dict | None) -> httpx.Response:
        if method == "GET" and path == PROJECT_AUTH_PATH:
            return httpx.Response(200, json={"project": {"id": PROJECT_ID}})
        if method == "POST" and path == DATASET_PATH:
            return httpx.Response(201, json={"dataset": {"id": "ds-1"}})
        raise AssertionError(f"unexpected upstream call {method} {path}")

    fake = Fake8300(handler)
    monkeypatch.setattr(edu, "build_snapshot", _snapshot, raising=False)
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(
        DATASET_PATH,
        json=_dataset_body(
            aggregates={"kps": [{"mastery": 1.0}]},
            sample_size=9999,
            status="ready",
        ),
    )

    assert resp.status_code == 201
    assert resp.json() == {"dataset": {"id": "ds-1"}}
    post_calls = [c for c in fake.calls if c["method"] == "POST"]
    assert len(post_calls) == 1
    forwarded = post_calls[0]["json"]
    assert forwarded["aggregates"] == snapshot.aggregates
    assert forwarded["sample_size"] == snapshot.sample_size
    assert forwarded["record_count"] == snapshot.record_count
    assert forwarded["kps_count"] == snapshot.kps_count
    assert forwarded["variables"] == snapshot.variables
    assert forwarded["source"] == snapshot.source
    assert forwarded["version"] == "v1"
    assert forwarded["status"] == "ready"
    assert forwarded["name"] == "八年级掌握度研究"
    assert forwarded["window_start"] == "2026-01-01T00:00:00+00:00"
    assert forwarded["window_end"] == "2026-02-01T00:00:00+00:00"


async def test_insufficient_snapshot_forwards_insufficient_status(client, monkeypatch) -> None:
    ac, _session = client
    snapshot = _payload(
        insufficient=True,
        aggregates={"kps": [], "errors": [], "gaps": [], "trend": {"labels": [], "series": []}},
    )

    async def _snapshot(db, **kwargs):  # noqa: ANN001, ANN202
        return snapshot

    def handler(method: str, path: str, body: dict | None) -> httpx.Response:
        if method == "GET":
            return httpx.Response(200, json={"project": {"id": PROJECT_ID}})
        return httpx.Response(201, json={"dataset": {"id": "ds-empty"}})

    fake = Fake8300(handler)
    monkeypatch.setattr(edu, "build_snapshot", _snapshot, raising=False)
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(DATASET_PATH, json=_dataset_body())

    assert resp.status_code == 201
    forwarded = [c for c in fake.calls if c["method"] == "POST"][0]["json"]
    assert forwarded["status"] == "insufficient"
    assert forwarded["aggregates"] == {
        "kps": [],
        "errors": [],
        "gaps": [],
        "trend": {"labels": [], "series": []},
    }


async def test_snapshot_failure_returns_503_envelope(client, monkeypatch) -> None:
    """聚合异常必须收敛为 503 SNAPSHOT_FAILED，不得泄漏 app 级 500。"""
    ac, _session = client

    async def _boom(db, **kwargs):  # noqa: ANN001, ANN202
        raise RuntimeError("db exploded")

    fake = Fake8300(
        lambda method, path, body: httpx.Response(200, json={"project": {"id": PROJECT_ID}})
    )
    monkeypatch.setattr(edu, "build_snapshot", _boom, raising=False)
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(DATASET_PATH, json=_dataset_body())

    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "SNAPSHOT_FAILED"
    assert [c["method"] for c in fake.calls] == ["GET"]


# ── 3. 先授权，后聚合 ───────────────────────────────────────────────────


@pytest.mark.parametrize("status", [404, 403])
async def test_project_authorization_precedes_snapshot(
    client, monkeypatch, status: int
) -> None:
    ac, _session = client
    rec = _SnapshotRecorder()
    fake = Fake8300(
        lambda method, path, body: httpx.Response(
            status, json={"error": {"code": "PROJECT_NOT_FOUND", "message": "项目不存在"}}
        )
    )
    monkeypatch.setattr(edu, "build_snapshot", rec, raising=False)
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(DATASET_PATH, json=_dataset_body())

    assert resp.status_code == status
    assert rec.calls == [], "项目授权失败时绝不能先读取学生数据"
    assert [c["method"] for c in fake.calls] == ["GET"], "授权失败后不得再调 8300 写数据集"


# ── 4. 发布必须 approved ───────────────────────────────────────────────


async def test_publish_requires_approved_pack(client, monkeypatch) -> None:
    ac, _session = client
    publish_calls: list[dict[str, Any]] = []

    async def _publish(db, **kwargs):  # noqa: ANN001, ANN202
        publish_calls.append(kwargs)
        return DOC_ID

    fake = Fake8300(
        lambda method, path, body: httpx.Response(
            200, json={"pack": {"id": PACK_ID, "status": "draft"}}
        )
    )
    monkeypatch.setattr(edu, "publish_pack_to_kb", _publish, raising=False)
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(f"{PACK_PATH}/publish")

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "PACK_NOT_APPROVED"
    assert publish_calls == []
    assert [c["method"] for c in fake.calls] == ["GET"]


async def test_publish_pack_not_found_passes_through(client, monkeypatch) -> None:
    ac, _session = client
    fake = Fake8300(
        lambda method, path, body: httpx.Response(
            404, json={"error": {"code": "PACK_NOT_FOUND", "message": "知识包不存在"}}
        )
    )
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(f"{PACK_PATH}/publish")

    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "PACK_NOT_FOUND"


async def test_publish_malformed_pack_json_returns_502(client, monkeypatch) -> None:
    """8300 返回 200 但 body 不是 JSON → 502 网关信封，而不是泛化 500。"""
    ac, _session = client
    fake = Fake8300(
        lambda method, path, body: httpx.Response(
            200,
            content=b"not-json",
            headers={"content-type": "application/json"},
        )
    )
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(f"{PACK_PATH}/publish")

    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"


# ── 5. 8300 回调失败 → rollback ────────────────────────────────────────


async def test_publish_mark_failure_rolls_back(client, monkeypatch) -> None:
    ac, session = client

    async def _publish(db, **kwargs):  # noqa: ANN001, ANN202
        return DOC_ID

    def handler(method: str, path: str, body: dict | None) -> httpx.Response:
        if method == "GET":
            return httpx.Response(200, json={"pack": {"id": PACK_ID, "status": "approved"}})
        return httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "boom"}})

    fake = Fake8300(handler)
    monkeypatch.setattr(edu, "publish_pack_to_kb", _publish, raising=False)
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(f"{PACK_PATH}/publish")

    assert resp.status_code == 500
    assert session.rollbacks == 1, "知识库文档不得在上游标记失败后残留"
    assert resp.json()["error"]["code"] == "INTERNAL"


async def test_publish_success_returns_doc_and_pack(client, monkeypatch) -> None:
    ac, session = client

    async def _publish(db, **kwargs):  # noqa: ANN001, ANN202
        assert kwargs["actor_id"] == USER_ID
        return DOC_ID

    def handler(method: str, path: str, body: dict | None) -> httpx.Response:
        if method == "GET":
            return httpx.Response(200, json={"pack": {"id": PACK_ID, "status": "approved"}})
        return httpx.Response(200, json={"pack": {"id": PACK_ID, "status": "published"}})

    fake = Fake8300(handler)
    monkeypatch.setattr(edu, "publish_pack_to_kb", _publish, raising=False)
    monkeypatch.setattr(edu, "_call_8300", fake, raising=False)

    resp = await ac.post(f"{PACK_PATH}/publish")

    assert resp.status_code == 200
    assert resp.json() == {"knowledge_doc_id": str(DOC_ID), "pack_id": PACK_ID}
    post = [c for c in fake.calls if c["method"] == "POST"][0]
    assert post["json"] == {"knowledge_doc_id": str(DOC_ID)}
    assert session.rollbacks == 0


# ── 6. 传输层失败 → 网关错误信封 ───────────────────────────────────────


async def test_upstream_unavailable_returns_gateway_error(client, monkeypatch) -> None:
    ac, _session = client

    async def _boom(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(edu, "_call_8300", _boom, raising=False)

    resp = await ac.post(DATASET_PATH, json=_dataset_body())

    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
