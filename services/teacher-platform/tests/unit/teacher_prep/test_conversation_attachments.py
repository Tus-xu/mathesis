"""Task 4（S4）对话图片附件：校验 / 持久化 / vision 分析 / 上传加固。

覆盖（先失败后实现）：
- key 归属（originals/{actor_id}/）、非图片、>4 个 → 422；
- 合法附件写入 user_text.component_props（status=pending）；
- vision 成功 → 新 session 写回 analysis_status=done + analysis；
- vision 异常 → analysis_status=failed，且后台主链路不中断（send_message 照常）；
- 用户消息 text 与 props.text 始终是教师原话（图片分析只进 LLM 输入）；
- `/upload/file` magic bytes + Pillow 校验（非法 415/422，合法保持既有响应形状）。
"""

from __future__ import annotations

import io
import uuid

import httpx
import pytest
from PIL import Image
from sqlalchemy import select

import app.api.platform as platform_api
import app.teacher_prep.conversation.attachments as attachment_lib
import app.teacher_prep.conversation.background as bg
from app.core.deps import get_current_user
from app.core.errors import ApiError, ErrorCode
from app.core.security import UserToken
from app.llm.gateway import ChatResult
from app.teacher_prep.conversation.models import ConversationMessageRow
from app.teacher_prep.conversation.orchestrator import ConversationService
from app.teacher_prep.service import TeacherPrepService
from app.teacher_prep_v2.adapters.api8000 import Api8000Adapter, FakeApiTransport
from app.teacher_prep_v2.adapters.mapping import InMemoryMappingRegistry

from .conftest import TEACHER, TOKEN

OTHER = "99999999-9999-9999-9999-999999999999"
PNG_KEY = f"originals/{TEACHER}/photo.png"


# ── 基建 ─────────────────────────────────────────────────────────────────────


def _adapter() -> Api8000Adapter:
    return Api8000Adapter(FakeApiTransport(), InMemoryMappingRegistry())


def _png_bytes(width: int = 64, height: int = 48) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


async def _new_session(factory) -> str:
    async with factory() as s:
        created = await TeacherPrepService().create_session(
            s,
            adapter=_adapter(),
            token=TOKEN,
            actor_id=TEACHER,
            class_id=None,
            idempotency_key=f"att-create-{uuid.uuid4().hex[:12]}",
            request_hash="hash-create",
            title="附件测试",
        )
    return created["session_id"]


async def _accept(factory, session_id: str, *, message: str, attachments: list[dict]) -> dict:
    async with factory() as s:
        receipt = await ConversationService().accept_message(
            s,
            adapter=_adapter(),
            token=TOKEN,
            actor_id=TEACHER,
            session_id=session_id,
            message=message,
            expected_revision=1,
            idempotency_key=f"att-accept-{uuid.uuid4().hex[:12]}",
            request_hash="hash-accept",
            attachments=attachments,
        )
    return receipt


class _FakeStorage:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.get_calls: list[tuple[str, str]] = []

    def get_bytes(self, bucket: str, key: str) -> bytes:
        self.get_calls.append((bucket, key))
        return self.data

    def put_bytes(self, bucket: str, key: str, data: bytes, content_type: str = "") -> None:
        self.put_calls = (bucket, key, data, content_type)

    def presign_get(self, bucket: str, key: str, *, expires_seconds: int = 3600) -> str:
        return f"https://minio.test/{bucket}/{key}"


class _FakeVision:
    def __init__(self, *, content: str | None = None, error: Exception | None = None) -> None:
        self.content = content
        self.error = error
        self.calls: list[dict] = []

    async def chat(self, messages, **kwargs):
        self.calls.append({"messages": messages, **kwargs})
        if self.error is not None:
            raise self.error
        return ChatResult(content=self.content or "")


class _RecordingService:
    """后台任务体用的最小 service：记录 LLM 输入与最终 send_message 输入。"""

    def __init__(self) -> None:
        self.parsed_message: str | None = None
        self.sent_message: str | None = None

    async def load_intent_inputs(self, session, *, session_id: str) -> dict:
        return {}

    async def parse_intent_with(self, inputs, *, message: str):
        self.parsed_message = message
        return None  # 非 IntentParseFailure → 继续走 send_message

    async def send_message(self, session, **kwargs):
        self.sent_message = kwargs["message"]
        return {"replayed": True}  # dict → 后台视作幂等重放，提前返回


async def _message_row(factory, message_id: str) -> ConversationMessageRow:
    async with factory() as s:
        return (
            await s.execute(
                select(ConversationMessageRow).where(
                    ConversationMessageRow.id == uuid.UUID(message_id)
                )
            )
        ).scalar_one()


# ── 1. 校验 ──────────────────────────────────────────────────────────────────


def test_foreign_owner_key_rejected():
    with pytest.raises(ApiError) as ei:
        attachment_lib.validate_attachment_items(
            TEACHER,
            [{"key": f"originals/{OTHER}/x.png", "content_type": "image/png", "size": 10}],
        )
    assert ei.value.code == ErrorCode.VALIDATION
    assert ei.value.status_code == 422


def test_non_image_rejected():
    with pytest.raises(ApiError) as ei:
        attachment_lib.validate_attachment_items(
            TEACHER,
            [{"key": f"originals/{TEACHER}/x.pdf", "content_type": "application/pdf", "size": 10}],
        )
    assert ei.value.status_code == 422


def test_more_than_four_rejected():
    items = [
        {"key": f"originals/{TEACHER}/x{i}.png", "content_type": "image/png", "size": 10}
        for i in range(5)
    ]
    with pytest.raises(ApiError) as ei:
        attachment_lib.validate_attachment_items(TEACHER, items)
    assert ei.value.status_code == 422


def test_duplicate_keys_deduped():
    items = [
        {"key": PNG_KEY, "content_type": "image/png", "size": 10},
        {"key": PNG_KEY, "content_type": "image/png", "size": 10},
    ]
    props = attachment_lib.validate_attachment_items(TEACHER, items)
    assert len(props) == 1
    assert props[0]["analysis_status"] == "pending"


def test_oversize_rejected():
    with pytest.raises(ApiError) as ei:
        attachment_lib.validate_attachment_items(
            TEACHER,
            [{"key": PNG_KEY, "content_type": "image/png", "size": 21 * 1024 * 1024}],
        )
    assert ei.value.status_code == 422


# ── 2. 合法附件持久化 + 用户原话不变 ─────────────────────────────────────────


async def test_accept_persists_attachment_props(file_db, members):
    factory = file_db()
    sid = await _new_session(factory)
    receipt = await _accept(
        factory,
        sid,
        message="帮我看看这道题",
        attachments=[{"key": PNG_KEY, "name": "题图.png", "content_type": "image/png", "size": 1234}],
    )
    assert receipt["attachments"][0]["key"] == PNG_KEY
    assert receipt["attachments"][0]["analysis_status"] == "pending"

    row = await _message_row(factory, receipt["message_id"])
    assert row.text == "帮我看看这道题"
    props = row.component_props
    assert props["text"] == "帮我看看这道题"
    assert props["attachments"][0]["key"] == PNG_KEY
    assert props["attachments"][0]["analysis_status"] == "pending"


# ── 3. Vision 成功：写回 analysis，LLM 输入含图片分析，用户消息文本不变 ────────


async def test_background_vision_success_writes_analysis(file_db, members, monkeypatch):
    factory = file_db()
    sid = await _new_session(factory)
    receipt = await _accept(
        factory,
        sid,
        message="帮我看看这道题",
        attachments=[{"key": PNG_KEY, "content_type": "image/png", "size": 10}],
    )

    storage = _FakeStorage(_png_bytes())
    vision = _FakeVision(content="识别到椭圆题：焦点在 x 轴，题干要求求离心率。")
    monkeypatch.setattr(attachment_lib, "_storage", lambda: storage)
    monkeypatch.setattr(attachment_lib, "_build_gateway", lambda factory: vision)

    service = _RecordingService()
    await bg.process_accepted_message(
        service=service,
        factory=factory,
        session_id=sid,
        message="帮我看看这道题",
        idempotency_key="att-bg-success-0001",
        request_hash="hash-bg",
        accepted_msg_id=receipt["message_id"],
        member_role="teacher",
        actor_id=TEACHER,
        token=TOKEN,
        adapter=_adapter(),
        attachments=receipt["attachments"],
    )

    # 仅 LLM 的输入拿到图片分析；持久化的用户消息仍是原话
    assert service.parsed_message is not None
    assert service.parsed_message.startswith("帮我看看这道题")
    assert "【图片资料分析】" in service.parsed_message
    assert "椭圆" in service.parsed_message
    assert service.sent_message == "帮我看看这道题"

    row = await _message_row(factory, receipt["message_id"])
    assert row.text == "帮我看看这道题"
    assert row.component_props["text"] == "帮我看看这道题"
    prop = row.component_props["attachments"][0]
    assert prop["analysis_status"] == "done"
    assert "椭圆" in prop["analysis"]
    assert prop["width"] == 64 and prop["height"] == 48
    # vision 走 use_case=vision + 台账 feature
    assert vision.calls[0]["use_case"] == "vision"
    assert vision.calls[0]["metadata"].feature == "teacher_prep_attachment"
    assert storage.get_calls == [("teacher-photos", PNG_KEY)]


# ── 4. Vision 异常：status=failed 且不阻断主链路 ─────────────────────────────


async def test_background_vision_failure_marks_failed_and_continues(file_db, members, monkeypatch):
    factory = file_db()
    sid = await _new_session(factory)
    receipt = await _accept(
        factory,
        sid,
        message="这张图能用来讲什么",
        attachments=[{"key": PNG_KEY, "content_type": "image/png", "size": 10}],
    )

    storage = _FakeStorage(_png_bytes())
    vision = _FakeVision(error=RuntimeError("provider down"))
    monkeypatch.setattr(attachment_lib, "_storage", lambda: storage)
    monkeypatch.setattr(attachment_lib, "_build_gateway", lambda factory: vision)

    service = _RecordingService()
    await bg.process_accepted_message(
        service=service,
        factory=factory,
        session_id=sid,
        message="这张图能用来讲什么",
        idempotency_key="att-bg-failure-0001",
        request_hash="hash-bg-fail",
        accepted_msg_id=receipt["message_id"],
        member_role="teacher",
        actor_id=TEACHER,
        token=TOKEN,
        adapter=_adapter(),
        attachments=receipt["attachments"],
    )

    assert service.parsed_message == "这张图能用来讲什么"  # 失败不注入上下文
    assert service.sent_message == "这张图能用来讲什么"  # 主链路不被阻断
    row = await _message_row(factory, receipt["message_id"])
    assert row.text == "这张图能用来讲什么"
    prop = row.component_props["attachments"][0]
    assert prop["analysis_status"] == "failed"
    assert not prop.get("analysis")


# ── 5. /upload/file magic bytes / Pillow 加固 ────────────────────────────────


def _upload_app():
    from main import create_app

    app = create_app()

    def _override_user():
        return UserToken(user_id=TEACHER, name="张老师", role="teacher", school_id=None)

    app.dependency_overrides[get_current_user] = _override_user
    return app


async def test_upload_rejects_non_image_magic(monkeypatch):
    fake = _FakeStorage(b"")
    monkeypatch.setattr(platform_api, "get_storage", lambda: fake)
    app = _upload_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post(
            "/api/teacher-v3/upload/file",
            files={"file": ("fake.png", b"not-an-image", "image/png")},
            headers={"Authorization": "Bearer jwt-teacher-token"},
        )
    assert r.status_code == 415, r.text


async def test_upload_rejects_corrupt_image(monkeypatch):
    fake = _FakeStorage(b"")
    monkeypatch.setattr(platform_api, "get_storage", lambda: fake)
    app = _upload_app()
    corrupted = b"\x89PNG\r\n\x1a\n" + b"broken"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post(
            "/api/teacher-v3/upload/file",
            files={"file": ("corrupt.png", corrupted, "image/png")},
            headers={"Authorization": "Bearer jwt-teacher-token"},
        )
    assert r.status_code == 422, r.text


async def test_upload_accepts_valid_png_and_keeps_response_shape(monkeypatch):
    storage = _FakeStorage(b"")
    monkeypatch.setattr(platform_api, "get_storage", lambda: storage)
    app = _upload_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post(
            "/api/teacher-v3/upload/file",
            files={"file": ("photo.PNG", _png_bytes(), "image/png")},
            headers={"Authorization": "Bearer jwt-teacher-token"},
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["code"] == 0
    data = body["data"]
    assert set(data) == {"key", "bucket", "url"}
    assert data["key"].startswith(f"originals/{TEACHER}/")
    assert data["bucket"] == "teacher-photos"
    assert storage.put_calls[0] == "teacher-photos"
    assert storage.put_calls[3] == "image/png"


async def test_upload_keeps_non_image_documents_as_teacher_assets(monkeypatch):
    """非图片资料（PDF/PPTX 等）保留原中转语义：teacher-assets + 原扩展名。"""
    storage = _FakeStorage(b"")
    monkeypatch.setattr(platform_api, "get_storage", lambda: storage)
    app = _upload_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post(
            "/api/teacher-v3/upload/file",
            files={"file": ("lesson.pdf", b"%PDF-1.7\n%fake", "application/pdf")},
            headers={"Authorization": "Bearer jwt-teacher-token"},
        )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["bucket"] == "teacher-assets"
    assert data["key"].startswith(f"uploads/{TEACHER}/")
    assert data["key"].endswith(".pdf")
    assert storage.put_calls[0] == "teacher-assets"


async def test_upload_allows_safe_svg_but_rejects_script(monkeypatch):
    """题库示例图仍接受 SVG；含脚本/事件/外链执行特征的 SVG 415。"""
    storage = _FakeStorage(b"")
    monkeypatch.setattr(platform_api, "get_storage", lambda: storage)
    app = _upload_app()
    safe = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post(
            "/api/teacher-v3/upload/file",
            files={"file": ("figure.svg", safe, "image/svg+xml")},
            headers={"Authorization": "Bearer jwt-teacher-token"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["data"]["bucket"] == "teacher-photos"
        assert r.json()["data"]["key"].endswith(".svg")

        bad = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        r2 = await c.post(
            "/api/teacher-v3/upload/file",
            files={"file": ("bad.svg", bad, "image/svg+xml")},
            headers={"Authorization": "Bearer jwt-teacher-token"},
        )
    assert r2.status_code == 415, r2.text


def test_message_view_signs_attachment_url_without_persisting(monkeypatch):
    """读取时补短期 URL；DB props 不变（key 仍是唯一事实）。"""
    import app.storage.minio as minio_module
    from app.teacher_prep.conversation.views import message_view
    from app.teacher_prep.conversation.models import ConversationMessageRow

    fake = _FakeStorage(b"")
    monkeypatch.setattr(minio_module, "get_storage", lambda: fake)
    props = {
        "text": "看图",
        "attachments": [
            {
                "key": f"originals/{TEACHER}/x.png",
                "name": "x.png",
                "content_type": "image/png",
                "size": 10,
                "analysis_status": "done",
                "analysis": "题干",
            }
        ],
    }
    row = ConversationMessageRow(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        seq=1,
        role="user",
        kind="text",
        component_type="user_text",
        component_props=props,
        text="看图",
        status="applied",
        editable=False,
    )
    view = message_view(row)
    att = view.component["props"]["attachments"][0]
    assert att["url"].startswith(f"https://minio.test/teacher-photos/originals/{TEACHER}/")
    # 持久化 props 不被修改（URL 不落库）
    assert "url" not in props["attachments"][0]


async def test_create_conversation_accepted_persists_first_message_attachments(file_db, members) -> None:  # noqa: ANN001
    """首页首条消息附件：创建会话 + accept 同事务落库，后续快照/AI 上下文可见。"""
    factory = file_db()
    async with factory() as s:
        receipt = await ConversationService().create_conversation_accepted(
            s,
            adapter=_adapter(),
            token=TOKEN,
            actor_id=TEACHER,
            actor_role_hint="teacher",
            class_id=None,
            message="我有一张题目图片，请帮我准备一节课",
            idempotency_key=f"att-create-msg-{uuid.uuid4().hex[:12]}",
            request_hash="hash-create-msg",
            attachments=[
                {
                    "key": PNG_KEY,
                    "name": "photo.png",
                    "content_type": "image/png",
                    "size": 1234,
                }
            ],
        )
        msg = (
            await s.execute(
                select(ConversationMessageRow).where(
                    ConversationMessageRow.id == uuid.UUID(str(receipt["message_id"]))
                )
            )
        ).scalar_one()
    attachments = (msg.component_props or {}).get("attachments") or []
    assert len(attachments) == 1
    assert attachments[0]["key"] == PNG_KEY
    assert msg.text == "我有一张题目图片，请帮我准备一节课"
