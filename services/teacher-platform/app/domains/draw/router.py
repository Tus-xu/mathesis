# coding: utf-8
"""draw 域路由（画板图形库 + 手写公式识别 SSE）。

手写识别复用统一视觉网关（deepseek profile → deepseek-flash）；识别结果只进
MathField 审查，不直接落库/入课件。服务失败时返回产品化 error 事件，绝不返回假 LaTeX。
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from ...core.deps import get_current_user, get_session
from ...core.errors import ApiError, ErrorCode
from ...core.response import ok
from ...core.security import UserToken
from ...core.sse import sse_response
from ..figures.models import DrawLibraryItem
from .hand_recognize import (
    StrokeError,
    build_prompt,
    parse_latex_payload,
    provider_error_message,
    strokes_to_data_url,
)

logger = logging.getLogger("teacher.draw")

router = APIRouter()


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError):
        raise ApiError(ErrorCode.VALIDATION, f"非法 UUID: {value}")


def _build_gateway() -> Any:
    """惰性装配视觉网关 + PG 台账（测试可 monkeypatch 本函数注入 FakeBackend）。"""
    from app.db.session import session_factory
    from app.llm.ai_runs import PostgresAiRunsSink
    from app.llm.gateway import LlmGateway

    return LlmGateway(PostgresAiRunsSink(session_factory()))


def _vision_model_name() -> str:
    from app.llm.config import get_llm_settings

    try:
        return get_llm_settings().resolve_route("vision").primary
    except Exception:  # noqa: BLE001 - 台账/提示用途，模型名缺失不阻断
        return ""


@router.get("/draw/library")
async def draw_library(request: Request, user: UserToken = Depends(get_current_user), session: AsyncSession = Depends(get_session)) -> dict:
    # 归属过滤（审计 #9/L7 判据②）：shared 公开，私有仅属主可见
    from sqlalchemy import or_
    rows = (await session.execute(
        select(DrawLibraryItem).where(or_(DrawLibraryItem.shared.is_(True), DrawLibraryItem.owner_id == _uuid(user.id)))
        .order_by(DrawLibraryItem.created_at.desc()).limit(100)
    )).scalars().all()
    return ok({"items": [
        {
            "id": str(r.id), "name": r.name, "kind": r.kind, "thumb": r.thumb,
            "records": r.records, "expr": r.expr, "shared": bool(r.shared),
        }
        for r in rows
    ]}, request_id=request.state.request_id)


@router.post("/draw/library")
async def draw_library_save(request: Request, body: dict, user: UserToken = Depends(get_current_user), session: AsyncSession = Depends(get_session)) -> dict:
    name = (body.get("name") or "").strip()
    kind = body.get("kind")
    if not name or kind not in ("free", "fx"):
        raise ApiError(ErrorCode.VALIDATION, "name 必填且 kind ∈ free/fx")
    row = DrawLibraryItem(
        name=name, kind=kind, thumb=str(body.get("thumb") or ""),
        records=body.get("records"), expr=body.get("expr"),
        shared=bool(body.get("shared", False)), owner_id=_uuid(user.id),
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return ok({
        "id": str(row.id), "name": row.name, "kind": row.kind, "thumb": row.thumb,
        "records": row.records, "expr": row.expr, "shared": row.shared,
    }, request_id=request.state.request_id)


_MAX_HAND_BODY_BYTES = 1_000_000


@router.post("/draw/hand-recognize")
async def hand_recognize(
    request: Request,
    body: dict,
    user: UserToken = Depends(get_current_user),
) -> EventSourceResponse:
    """手写公式识别 SSE：meta → recognizing → result → done。

    `strokes` 接受教师手写板原始坐标 `[[[x,y],...],...]`；服务端栅格化为 PNG 后调用
    统一视觉网关。识别结果必须由教师载入 MathField 审查后才可插入课件。
    """
    try:
        content_length = int(request.headers.get("content-length") or 0)
    except (TypeError, ValueError):
        content_length = 0
    if content_length > _MAX_HAND_BODY_BYTES:
        raise ApiError(ErrorCode.VALIDATION, "笔迹数据过大，请清空后分次识别")
    strokes = body.get("strokes")
    hint = str(body.get("hint") or "").strip()[:80]
    try:
        stroke_count = len(strokes) if isinstance(strokes, list) else max(0, int(strokes or 0))
    except (TypeError, ValueError, OverflowError):
        stroke_count = 0
    model_name = _vision_model_name()

    async def gen():
        yield {
            "event": "meta",
            "data": json.dumps(
                {"model": model_name, "strokes": stroke_count, "note": "视觉模型识别，结果需人工核验"},
                ensure_ascii=False,
            ),
        }
        yield {
            "event": "recognizing",
            "data": json.dumps({"stage": "视觉模型识别", "progress": 30}, ensure_ascii=False),
        }
        try:
            image, valid_strokes = strokes_to_data_url(strokes)
            gateway = _build_gateway()
            # vision 用例路由超时为 60s；网关.vision 不读取该字段，这里显式兜底。
            text = await asyncio.wait_for(
                gateway.vision(image, build_prompt(hint), use_case="vision"),
                timeout=60.0,
            )
            latex, confidence = parse_latex_payload(text)
        except StrokeError as exc:
            yield {
                "event": "error",
                "data": json.dumps({"code": 42200, "message": str(exc)}, ensure_ascii=False),
            }
            yield {"event": "done", "data": json.dumps({"finish_reason": "invalid"}, ensure_ascii=False)}
            return
        except ValueError as exc:
            # 模型返回空/不可用公式：不返回猜测结果，按可修正的识别失败处理。
            yield {
                "event": "error",
                "data": json.dumps({"code": 42200, "message": str(exc)}, ensure_ascii=False),
            }
            yield {"event": "done", "data": json.dumps({"finish_reason": "no_formula"}, ensure_ascii=False)}
            return
        except TimeoutError:
            yield {
                "event": "error",
                "data": json.dumps(
                    {"code": 50300, "message": "识别超时，请稍后重试或简化笔迹"},
                    ensure_ascii=False,
                ),
            }
            yield {"event": "done", "data": json.dumps({"finish_reason": "timeout"}, ensure_ascii=False)}
            return
        except Exception as exc:  # noqa: BLE001 - 供应商/额度/端点故障统一产品化
            logger.exception("手写公式识别失败")
            yield {
                "event": "error",
                "data": json.dumps(
                    {"code": 50300, "message": provider_error_message(exc)}, ensure_ascii=False
                ),
            }
            yield {"event": "done", "data": json.dumps({"finish_reason": "error"}, ensure_ascii=False)}
            return
        yield {
            "event": "result",
            "data": json.dumps(
                {
                    "latex": latex,
                    "confidence": confidence,
                    "model": model_name,
                    "strokes": valid_strokes,
                },
                ensure_ascii=False,
            ),
        }
        yield {
            "event": "done",
            "data": json.dumps({"finish_reason": "stop", "editable": True}, ensure_ascii=False),
        }

    return sse_response(gen())
