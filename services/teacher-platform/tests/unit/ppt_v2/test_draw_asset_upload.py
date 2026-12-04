"""教师绘图资产上传：PNG 校验 / 4MB 上限 / teacher-assets / AssetRef ACTIVE。"""
from __future__ import annotations

import hashlib
import io
import uuid
from types import SimpleNamespace

import pytest
from PIL import Image
from starlette.datastructures import UploadFile

import app.ppt_v2.api.router as router
from app.core.errors import ApiError


class _FakeStore:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_bytes(self, bucket: str, key: str, data: bytes, content_type: str = "") -> None:
        self.objects[(bucket, key)] = data


class _FakeResult:
    def __init__(self, value: object | None = None) -> None:
        self._value = value

    def scalar_one_or_none(self) -> object | None:
        return self._value


class _FakeSession:
    def __init__(self, existing: object | None = None) -> None:
        self.added: list[object] = []
        self.committed = False
        self.existing = existing

    def add(self, row: object) -> None:
        self.added.append(row)

    async def execute(self, _stmt: object) -> _FakeResult:
        return _FakeResult(self.existing)

    async def commit(self) -> None:
        self.committed = True


class _Req:
    class state:
        request_id = "req-test"


def _png(width: int = 320, height: int = 180) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (79, 70, 229)).save(buf, format="PNG")
    return buf.getvalue()


def _file(data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename="drawing.png")


async def test_upload_drawing_asset_returns_active_assetref(monkeypatch) -> None:
    store = _FakeStore()
    row = SimpleNamespace(id=uuid.uuid4())
    async def _load(_session, _deck_id):  # noqa: ANN001
        return row
    monkeypatch.setattr(router.spec_edit, "load_deck_row", _load)
    monkeypatch.setattr(router, "get_storage", lambda: store)
    session = _FakeSession()
    data = _png()

    out = await router.upload_deck_drawing_asset(
        deck_id=str(uuid.uuid4()),
        request=_Req(),  # type: ignore[arg-type]
        file=_file(data),
        target_slide_id="slide-1",
        source_ref="drawlib:test",
        user=SimpleNamespace(id="teacher-1", role="teacher"),  # type: ignore[arg-type]
        session=session,  # type: ignore[arg-type]
    )
    asset = out["data"]
    assert asset["kind"] == "TEACHER_UPLOAD"
    assert asset["rights_status"] == "ACTIVE"
    assert asset["size_bytes"] == len(data)
    assert asset["width"] == 320 and asset["height"] == 180
    assert asset["source_ref"] == "drawlib:test"
    assert store.objects[("teacher-assets", asset["object_key"])] == data
    assert session.committed is True
    assert len(session.added) == 1


async def test_upload_same_png_is_idempotent(monkeypatch) -> None:
    """同一张图再次上传：返回既有资产，不重复 INSERT（唯一约束 500 回归）。"""
    store = _FakeStore()
    row = SimpleNamespace(id=uuid.uuid4())
    data = _png()
    sha = hashlib.sha256(data).hexdigest()
    existing = SimpleNamespace(
        id=uuid.uuid4(),
        kind="TEACHER_UPLOAD",
        object_key=f"teacher-drawings/{row.id}/{sha}.png",
        sha256=sha,
        mime_type="image/png",
        size_bytes=len(data),
        width=320,
        height=180,
        rights_status="ACTIVE",
        preserve_original=True,
        source_ref="drawboard:free",
    )

    async def _load(_session, _deck_id):  # noqa: ANN001
        return row

    monkeypatch.setattr(router.spec_edit, "load_deck_row", _load)
    monkeypatch.setattr(router, "get_storage", lambda: store)
    session = _FakeSession(existing=existing)

    out = await router.upload_deck_drawing_asset(
        deck_id=str(row.id),
        request=_Req(),  # type: ignore[arg-type]
        file=_file(data),
        target_slide_id="slide-1",
        source_ref="drawboard:free",
        user=SimpleNamespace(id="teacher-1", role="teacher"),  # type: ignore[arg-type]
        session=session,  # type: ignore[arg-type]
    )
    asset = out["data"]
    assert asset["asset_id"] == str(existing.id)
    assert asset["object_key"] == existing.object_key
    assert session.added == []
    assert session.committed is False


async def test_upload_rejects_non_png(monkeypatch) -> None:
    monkeypatch.setattr(router.spec_edit, "load_deck_row", lambda *a, **k: None)
    with pytest.raises(ApiError) as exc:
        await router.upload_deck_drawing_asset(
            deck_id=str(uuid.uuid4()), request=_Req(), file=_file(b"not-a-png"),  # type: ignore[arg-type]
            target_slide_id=None, source_ref=None,
            user=SimpleNamespace(id="teacher-1", role="teacher"),  # type: ignore[arg-type]
            session=_FakeSession(),  # type: ignore[arg-type]
        )
    assert exc.value.code.value == 42200


async def test_upload_rejects_too_large(monkeypatch) -> None:
    monkeypatch.setattr(router.spec_edit, "load_deck_row", lambda *a, **k: None)
    big = b"\x89PNG\r\n\x1a\n" + b"x" * (4 * 1024 * 1024)
    with pytest.raises(ApiError) as exc:
        await router.upload_deck_drawing_asset(
            deck_id=str(uuid.uuid4()), request=_Req(), file=_file(big),  # type: ignore[arg-type]
            target_slide_id=None, source_ref=None,
            user=SimpleNamespace(id="teacher-1", role="teacher"),  # type: ignore[arg-type]
            session=_FakeSession(),  # type: ignore[arg-type]
        )
    assert "4MB" in exc.value.message
