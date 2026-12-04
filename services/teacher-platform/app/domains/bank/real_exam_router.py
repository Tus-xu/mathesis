"""教师端高考真题只读代理（单一真源：8000 question_bank）。

不复制 980 道题到 teacher-platform；教师 JWT 透传到 8000，学生可见范围/许可仍由
8000 的 scope='student' 与 `pending_qa` 过滤唯一决定。
"""

from __future__ import annotations

import uuid
from typing import Any

import time

import httpx
import jwt
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_current_user, get_session
from app.core.errors import ApiError, ErrorCode
from app.core.response import ok
from app.core.security import UserToken
from app.domains.catalog.models import QuizQuestion

router = APIRouter()


def _token(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    return auth[7:] if auth.startswith("Bearer ") else ""


def _upstream_token(actor_id: str) -> str:
    """8000 仍使用统一平台 claims（active_role/roles）；本服务用共享 legacy secret
    只为本次已鉴权的教师请求签一枚短时服务 token，避免把教师端 jwt_secret 暴露给 8000。"""
    secret = get_settings().legacy_jwt_secret
    if not secret:
        return ""
    now = int(time.time())
    return jwt.encode(
        {
            "sub": str(actor_id),
            "active_role": "teacher",
            "roles": [{"role": "teacher", "status": "approved"}],
            "iat": now,
            "exp": now + 120,
        },
        secret,
        algorithm="HS256",
    )


def _map_type(q_type: str) -> str:
    return {"choice": "choice", "blank": "fill", "solution": "solve"}.get(q_type, q_type)


def _map_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"qb:{item.get('id')}",
        "stem": item.get("stem") or "",
        "q_type": _map_type(str(item.get("q_type") or "")),
        "difficulty": item.get("difficulty"),
        "source": item.get("source"),
        "year": item.get("year"),
        "is_real_exam": bool(item.get("is_real_exam")),
        "kp_codes": list(item.get("kp_codes") or []),
        "kp_names": list(item.get("kp_names") or []),
        "has_image": bool(item.get("image")),
    }


async def _get(path: str, params: dict[str, Any], token: str) -> dict[str, Any]:
    settings = get_settings()
    url = f"{settings.api8000_base_url.rstrip('/')}{path}"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise ApiError(ErrorCode.DEPENDENCY_UNAVAILABLE, "高考真题库暂时不可用") from exc
    if resp.status_code == 401:
        raise ApiError(ErrorCode.UNAUTHORIZED, "登录状态已过期")
    if resp.status_code >= 400:
        raise ApiError(ErrorCode.DEPENDENCY_UNAVAILABLE, "高考真题库暂时不可用")
    body = resp.json()
    if body.get("code") not in (0, None):
        raise ApiError(ErrorCode.DEPENDENCY_UNAVAILABLE, body.get("message") or "高考真题库暂时不可用")
    return body.get("data") or {}


@router.get("/bank/real-exams")
async def list_real_exams(
    request: Request,
    q: str = Query(default="", max_length=100),
    q_type: str = Query(default=""),
    difficulty: str = Query(default=""),
    kp_code: str = Query(default=""),
    year: int | None = Query(default=None, ge=2000, le=2100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: UserToken = Depends(get_current_user),
) -> dict:
    params: dict[str, Any] = {
        "q": q,
        "q_type": q_type,
        "difficulty": difficulty,
        "kp_code": kp_code,
        "limit": page_size,
        "offset": (page - 1) * page_size,
    }
    data = await _get("/api/v1/questions", params, _upstream_token(user.id))
    items = [_map_item(x) for x in (data.get("items") or [])]
    if year is not None:
        items = [x for x in items if x.get("year") == year]
    return ok(
        {
            "total": int(data.get("total") or 0),
            "items": items,
            "page": page,
            "page_size": page_size,
        },
        request_id=request.state.request_id,
    )


@router.post("/bank/real-exams/{question_id}/import")
async def import_real_exam(
    question_id: str,
    request: Request,
    user: UserToken = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """按需快照到教师题库（不是全量复制；source 保留 gaokao-bench provenance）。"""
    raw_id = question_id[3:] if question_id.startswith("qb:") else question_id
    data = await _get(f"/api/v1/questions/{raw_id}", {}, _upstream_token(user.id))
    stem = str(data.get("stem") or "").strip()
    if not stem:
        raise ApiError(ErrorCode.VALIDATION, "题目内容为空")
    existing = (
        await session.execute(select(QuizQuestion).where(QuizQuestion.stem_latex == stem))
    ).scalars().first()
    if existing is not None:
        return ok(
            {"question_id": str(existing.id), "imported": False, "reason": "already_exists"},
            request_id=request.state.request_id,
        )
    codes = list(data.get("kp_codes") or [])
    options = data.get("options") or None
    if isinstance(options, dict):
        options = list(options.values())
    row = QuizQuestion(
        kp_code=str(codes[0]) if codes else "",
        kp_path=list(data.get("kp_names") or []),
        q_type=_map_type(str(data.get("q_type") or "solve")),
        difficulty=str(data.get("difficulty") or "medium"),
        stem_latex=stem,
        options=options,
        answer=str(data.get("answer") or ""),
        analysis=str(data.get("analysis") or "") or None,
        source="高考真题",
        year=str(data.get("year") or "") or None,
        teacher_confirmed=True,
        created_by=uuid.UUID(str(user.id)),
    )
    session.add(row)
    await session.commit()
    return ok(
        {"question_id": str(row.id), "imported": True, "source_ref": f"gaokao-bench:{raw_id}"},
        request_id=request.state.request_id,
    )


@router.get("/bank/real-exams/{question_id}")
async def get_real_exam(
    question_id: str,
    request: Request,
    user: UserToken = Depends(get_current_user),
) -> dict:
    raw_id = question_id[3:] if question_id.startswith("qb:") else question_id
    data = await _get(f"/api/v1/questions/{raw_id}", {}, _upstream_token(user.id))
    return ok(
        {
            **_map_item(data),
            "options": data.get("options") or {},
            "answer": data.get("answer") or "",
            "analysis": data.get("analysis") or "",
            "image": data.get("image") or [],
        },
        request_id=request.state.request_id,
    )
