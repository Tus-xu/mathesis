"""知识点精学读取/控制 API（Task 1）

端点：
- GET  /api/journeys/{journey_id}                    旅程快照（owner 校验）
- GET  /api/journeys/by-conversation/{conversation_id} 会话下最新旅程（前端恢复）
- POST /api/journeys/{journey_id}/pause              学生显式暂停
- POST /api/journeys/{journey_id}/resume             暂停恢复（仅 paused→active）
- POST /api/journeys/{journey_id}/exit               学生显式退出
- POST /api/journeys/{journey_id}/enter              进入课堂（classroom_ready→in_classroom）
- POST /api/journeys/{journey_id}/classroom/retry    金标门失败后解绑旧课堂并回到 guided_completed

约定：信封 {code:0, message:"ok", data:...}；鉴权 get_current_user；
不存在/非本人一律 HTTP 404（不暴露他人旅程存在性）。
功能开关 `LEARNING_JOURNEY_ENABLED` 关闭时所有端点 503（可回滚到现状）。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.identity.types import CurrentIdentity
from app.gateway.auth import get_current_user
from app.models.classroom import ClassroomSession
from app.models.database import get_db
from app.models.learning_journey import STATUS_COMPLETED, STATUS_EXITED, LearningJourney
from app.services import learning_journey as journey_service
from app.services.learning_journey import JourneyConflict


def _ensure_enabled() -> None:
    if not settings.learning_journey_enabled:
        raise HTTPException(
            status_code=503,
            detail={
                "code": 50300,
                "error_key": "LEARNING_JOURNEY_DISABLED",
                "message": "知识点精学功能未启用",
            },
        )


router = APIRouter(
    prefix="/api/journeys",
    tags=["知识点精学"],
    dependencies=[Depends(_ensure_enabled)],
)


def _ok(data) -> dict:
    return {"code": 0, "message": "ok", "data": data}


def _http_error(status_code: int, code: int, error_key: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "error_key": error_key, "message": message},
    )


def _not_found() -> HTTPException:
    return _http_error(404, 40400, "JOURNEY_NOT_FOUND", "旅程不存在")


def _conflict(message: str = "旅程状态已变化，请刷新后重试") -> HTTPException:
    return _http_error(409, 40900, "JOURNEY_CONFLICT", message)


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except (TypeError, ValueError) as exc:
        raise _not_found() from exc


async def _owned_journey(db: AsyncSession, journey_id: str, user_id: uuid.UUID) -> LearningJourney:
    journey = await journey_service.get_owned(db, _parse_uuid(journey_id), user_id)
    if journey is None:
        raise _not_found()
    return journey


async def _snapshot(db: AsyncSession, journey: LearningJourney) -> dict:
    classroom_status: str | None = None
    if journey.classroom_session_id is not None:
        classroom_status = await db.scalar(
            select(ClassroomSession.status).where(
                ClassroomSession.id == journey.classroom_session_id,
                ClassroomSession.deleted_at.is_(None),
            )
        )
    snapshot = journey_service.public_snapshot(journey, classroom_status=classroom_status)
    if not snapshot.get("learning_profile"):
        try:
            from app.services.learning_profile import get_learning_profile_service  # noqa: PLC0415

            card = await get_learning_profile_service().build_profile_card(
                db, journey.user_id, role="student"
            )
            snapshot["learning_profile"] = (
                get_learning_profile_service().public_summary(card)
            )
        except Exception:
            # 学情是增强信息：失败不影响旅程快照/操作。
            snapshot["learning_profile"] = {"available": False, "reason": "profile_unavailable"}
    return snapshot


@router.get("/by-conversation/{conversation_id}")
async def latest_by_conversation(
    conversation_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """前端刷新/换页后按会话恢复旅程；无旅程返回 404。"""
    journey = await journey_service.get_latest_for_conversation(
        db, _parse_uuid(conversation_id), user.user_id
    )
    if journey is None:
        raise _not_found()
    return _ok(await _snapshot(db, journey))


@router.get("/{journey_id}")
async def journey_detail(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """旅程快照（owner 校验；永不包含答案/解析）。"""
    journey = await _owned_journey(db, journey_id, user.user_id)
    return _ok(await _snapshot(db, journey))


async def _set_status(
    db: AsyncSession,
    journey_id: str,
    user_id: uuid.UUID,
    target_status: str,
) -> dict:
    """显式 pause/exit：expected_version CAS + 锁内终态复核（review-findings-2 #4）。"""
    journey = await _owned_journey(db, journey_id, user_id)
    if journey.status == target_status:
        return await _snapshot(db, journey)
    if journey.status in {STATUS_COMPLETED, STATUS_EXITED}:
        raise _conflict(f"旅程已 {journey.status}，不能变更状态")
    try:
        updated = await journey_service.set_status(
            db,
            journey,
            status=target_status,
            expected_version=journey.version,
        )
    except JourneyConflict as exc:
        # 并发完成/退出后重读真实状态：已到达目标状态则返回最新快照，
        # 终态一律 409，绝不把 completed/exited 回写成 paused/exited。
        latest = await journey_service.get_owned(db, journey.id, user_id, fresh=True)
        if latest is None:
            raise _not_found() from exc
        if latest.status == target_status:
            return await _snapshot(db, latest)
        if latest.status in {STATUS_COMPLETED, STATUS_EXITED}:
            raise _conflict(f"旅程已 {latest.status}，不能变更状态") from exc
        raise _conflict(str(exc)) from exc
    return await _snapshot(db, updated)


@router.post("/{journey_id}/pause")
async def pause_journey(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """学生显式暂停（可恢复；绝不写 completed/mastered）。"""
    return _ok(await _set_status(db, journey_id, user.user_id, "paused"))


@router.post("/{journey_id}/resume")
async def resume_journey(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """暂停恢复：仅 paused → active（review-findings #4）。"""
    journey = await _owned_journey(db, journey_id, user.user_id)
    try:
        updated = await journey_service.resume_journey(db, journey)
    except JourneyConflict as exc:
        raise _conflict(str(exc)) from exc
    return _ok(await _snapshot(db, updated))


@router.post("/{journey_id}/exit")
async def exit_journey(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """学生显式退出（终态可恢复；绝不写 completed/mastered）。"""
    return _ok(await _set_status(db, journey_id, user.user_id, "exited"))


@router.post("/{journey_id}/enter")
async def enter_journey_classroom(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """记录学生进入课堂：active + classroom_ready → in_classroom（review-findings #5）。"""
    journey = await _owned_journey(db, journey_id, user.user_id)
    try:
        updated = await journey_service.enter_classroom(db, journey)
    except JourneyConflict as exc:
        raise _conflict(str(exc)) from exc
    return _ok(await _snapshot(db, updated))


@router.post("/{journey_id}/classroom/retry")
async def retry_journey_classroom(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """课堂金标门失败后重试：解绑失败课堂并回到 guided_completed（review-findings #6）。"""
    journey = await _owned_journey(db, journey_id, user.user_id)
    try:
        updated = await journey_service.retry_classroom(db, journey)
    except JourneyConflict as exc:
        raise _conflict(str(exc)) from exc
    return _ok(await _snapshot(db, updated))
