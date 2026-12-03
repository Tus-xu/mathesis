"""完整学习旅程（Learning Journey）领域服务

职责边界：
- 只负责 journey 生命周期、状态机与领域交接（课堂/变式/作答/报告由后续任务接入）；
- **不包含**模型循环、RAG、SSE 或教学策略；不复制 teaching_agent / smart_quiz 内核。

并发与一致性：
- 状态推进统一走 `transition`：`SELECT ... FOR UPDATE` 行锁 + `expected_version`
  乐观版本校验，冲突抛 `JourneyConflict`；
- `create_journey` 用 savepoint 兜底唯一索引竞争：每会话仅一条 active，
  同 `idempotency_key` 只创建一次；
- 公共快照 `public_snapshot` 永远不包含 `variant.answer` / `variant.analysis`。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.learning_journey import (
    MILESTONE_CLASSROOM_COMPLETED,
    MILESTONE_CLASSROOM_PENDING,
    MILESTONE_CLASSROOM_READY,
    MILESTONE_COMPLETED,
    MILESTONE_GUIDED_COMPLETED,
    MILESTONE_GUIDING,
    MILESTONE_IN_CLASSROOM,
    MILESTONE_PRACTICING,
    MILESTONES,
    STATUS_ACTIVE,
    STATUS_COMPLETED,
    STATUSES,
    LearningJourney,
)
from app.models.tutor_session import TutorSession

# transition 允许通过 kwargs 写入的字段（防止任意 setattr）
_TRANSITION_FIELDS = frozenset(
    {
        "title",
        "problem_image_ref",
        "evidence",
        "classroom_session_id",
        "classroom_completed_at",
        "variant",
        "attempt",
        "report",
        "idempotency_key",
        "tutor_session_id",
    }
)

# public_snapshot 允许下发的变式字段（answer/analysis 永不下发）
_PUBLIC_VARIANT_FIELDS = ("question_text", "options", "difficulty", "verified", "source")


class JourneyConflict(Exception):
    """旅程版本/绑定冲突（CAS 失败、重复绑定、非法完成等）。"""

    def __init__(
        self,
        message: str,
        *,
        journey_id: uuid.UUID | None = None,
        expected_version: int | None = None,
        actual_version: int | None = None,
    ) -> None:
        super().__init__(message)
        self.journey_id = journey_id
        self.expected_version = expected_version
        self.actual_version = actual_version


def _default_title(problem_text: str) -> str:
    """题目摘要（列表/卡片标题）：折叠空白后截 40 字。"""
    summary = " ".join((problem_text or "").split())
    return summary[:40] or "学习旅程"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _public_variant(variant: dict | None) -> dict | None:
    """白名单投影：只暴露题干/选项/难度/校验/来源。"""
    if not isinstance(variant, dict):
        return None
    return {key: variant[key] for key in _PUBLIC_VARIANT_FIELDS if key in variant}


def _snapshot_reason(journey: LearningJourney) -> str | None:
    evidence = journey.evidence or {}
    reason = evidence.get("reason")
    if reason:
        return str(reason)
    gate = evidence.get("classroom_gate")
    if isinstance(gate, dict) and gate.get("reason"):
        return str(gate["reason"])
    return None


def public_snapshot(
    journey: LearningJourney, *, classroom_status: str | None = None
) -> dict[str, Any]:
    """前端安全快照：不含答案/解析，不含完整题目原文。"""
    status_active = journey.status == STATUS_ACTIVE
    milestone = journey.milestone
    classroom_bound = journey.classroom_session_id is not None
    classroom_done = journey.classroom_completed_at is not None

    can_prepare = status_active and milestone == MILESTONE_GUIDED_COMPLETED and not classroom_bound
    can_enter = classroom_bound and milestone in {
        MILESTONE_CLASSROOM_READY,
        MILESTONE_IN_CLASSROOM,
        MILESTONE_CLASSROOM_COMPLETED,
        MILESTONE_PRACTICING,
        MILESTONE_COMPLETED,
    }
    can_complete = (
        status_active
        and classroom_bound
        and milestone in {MILESTONE_CLASSROOM_READY, MILESTONE_IN_CLASSROOM}
        and not classroom_done
    )
    can_variant = status_active and milestone == MILESTONE_CLASSROOM_COMPLETED
    can_report = bool(
        journey.attempt
        or classroom_done
        or journey.milestone in {MILESTONE_PRACTICING, MILESTONE_COMPLETED}
        or journey.status == STATUS_COMPLETED
    )

    snapshot: dict[str, Any] = {
        "journey_id": str(journey.id),
        "status": journey.status,
        "milestone": milestone,
        "title": journey.title,
        "classroom_session_id": (
            str(journey.classroom_session_id) if journey.classroom_session_id else None
        ),
        "classroom_status": classroom_status,
        "can_prepare": can_prepare,
        "can_enter": can_enter,
        "can_complete": can_complete,
        "can_variant": can_variant,
        "can_report": can_report,
        "reason": _snapshot_reason(journey),
        "version": journey.version,
        "created_at": _iso(journey.created_at),
        "updated_at": _iso(journey.updated_at),
    }
    variant = _public_variant(journey.variant)
    if variant is not None:
        snapshot["variant"] = variant
    return snapshot


async def _lock_journey(db: AsyncSession, journey_id: uuid.UUID) -> LearningJourney | None:
    """行锁 + 强制刷新（CAS 必须读到最新 version）。"""
    result = await db.execute(
        select(LearningJourney)
        .where(
            LearningJourney.id == journey_id,
            LearningJourney.deleted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _active_for_conversation(
    db: AsyncSession, conversation_id: uuid.UUID
) -> LearningJourney | None:
    result = await db.execute(
        select(LearningJourney)
        .where(
            LearningJourney.conversation_id == conversation_id,
            LearningJourney.status == STATUS_ACTIVE,
            LearningJourney.deleted_at.is_(None),
        )
        .order_by(LearningJourney.created_at.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def create_journey(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    tutor_session_id: uuid.UUID | None,
    problem_text: str,
    problem_image_ref: dict | None = None,
    title: str | None = None,
    evidence: dict | None = None,
    idempotency_key: str | None = None,
) -> LearningJourney:
    """创建（或幂等复用）单题旅程。

    每会话仅一条 active：已存在同会话 active 旅程时直接返回（不同 owner 则冲突）。
    同用户同 idempotency_key 直接返回已有旅程。
    """
    if idempotency_key:
        existing = (
            await db.execute(
                select(LearningJourney).where(
                    LearningJourney.user_id == user_id,
                    LearningJourney.idempotency_key == idempotency_key,
                    LearningJourney.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

    existing = await _active_for_conversation(db, conversation_id)
    if existing is not None:
        if existing.user_id != user_id:
            raise JourneyConflict(
                "conversation already has an active journey owned by another user",
                journey_id=existing.id,
            )
        return existing

    journey = LearningJourney(
        user_id=user_id,
        conversation_id=conversation_id,
        tutor_session_id=tutor_session_id,
        title=title or _default_title(problem_text),
        problem_text=problem_text,
        problem_image_ref=problem_image_ref,
        status=STATUS_ACTIVE,
        milestone=MILESTONE_GUIDING,
        evidence=evidence or {},
        version=1,
        idempotency_key=idempotency_key,
    )
    try:
        async with db.begin_nested():
            db.add(journey)
            await db.flush()
    except IntegrityError:
        # 并发创建：唯一索引兜底后重新读取既有旅程
        if idempotency_key:
            existing = (
                await db.execute(
                    select(LearningJourney).where(
                        LearningJourney.user_id == user_id,
                        LearningJourney.idempotency_key == idempotency_key,
                        LearningJourney.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
        else:
            existing = await _active_for_conversation(db, conversation_id)
        if existing is not None and existing.user_id == user_id:
            return existing
        raise

    await db.refresh(journey)
    return journey


async def get_owned(
    db: AsyncSession, journey_id: uuid.UUID, user_id: uuid.UUID
) -> LearningJourney | None:
    """按 owner 读取；不存在/非本人一律 None（路由层统一 404）。"""
    result = await db.execute(
        select(LearningJourney).where(
            LearningJourney.id == journey_id,
            LearningJourney.user_id == user_id,
            LearningJourney.deleted_at.is_(None),
        )
    )
    return result.scalar_one_or_none()


async def get_latest_for_conversation(
    db: AsyncSession, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> LearningJourney | None:
    """会话下最新旅程（前端刷新/换页恢复）。"""
    result = await db.execute(
        select(LearningJourney)
        .where(
            LearningJourney.conversation_id == conversation_id,
            LearningJourney.user_id == user_id,
            LearningJourney.deleted_at.is_(None),
        )
        .order_by(LearningJourney.updated_at.desc(), LearningJourney.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def transition(
    db: AsyncSession,
    journey: LearningJourney,
    *,
    milestone: str | None = None,
    status: str | None = None,
    expected_version: int | None = None,
    **fields: Any,
) -> LearningJourney:
    """状态推进：行锁 + 版本校验（CAS）。

    - `expected_version` 与库中 version 不一致 → `JourneyConflict`；
    - 每次成功推进 version += 1；
    - 只允许写 `_TRANSITION_FIELDS` 白名单字段。
    """
    if milestone is not None and milestone not in MILESTONES:
        raise ValueError(f"unknown journey milestone: {milestone}")
    if status is not None and status not in STATUSES:
        raise ValueError(f"unknown journey status: {status}")
    unknown = set(fields) - _TRANSITION_FIELDS
    if unknown:
        raise ValueError(f"unsupported journey fields: {sorted(unknown)}")

    locked = await _lock_journey(db, journey.id)
    if locked is None:
        raise JourneyConflict("journey not found", journey_id=journey.id)
    if expected_version is not None and locked.version != expected_version:
        raise JourneyConflict(
            f"journey version conflict: expected {expected_version}, actual {locked.version}",
            journey_id=locked.id,
            expected_version=expected_version,
            actual_version=locked.version,
        )

    if milestone is not None:
        locked.milestone = milestone
    if status is not None:
        locked.status = status
    for key, value in fields.items():
        setattr(locked, key, value)
    locked.version += 1

    await db.flush()
    await db.refresh(locked)
    return locked


async def advance_after_guided(
    db: AsyncSession, *, user_id: uuid.UUID, tutor_session_id: uuid.UUID
) -> LearningJourney | None:
    """引导会话真实结束后推进到 guided_completed。

    仅当 TutorSession 存在且 status=completed 才推进；否则返回 None（不改事实）。
    已越过 guiding 的旅程原样返回（幂等）。
    """
    session = (
        await db.execute(
            select(TutorSession).where(
                TutorSession.id == tutor_session_id,
                TutorSession.user_id == user_id,
                TutorSession.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if session is None or session.status != "completed":
        return None

    journey = (
        await db.execute(
            select(LearningJourney)
            .where(
                LearningJourney.tutor_session_id == tutor_session_id,
                LearningJourney.user_id == user_id,
                LearningJourney.deleted_at.is_(None),
            )
            .order_by(LearningJourney.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if journey is None:
        return None
    if journey.status != STATUS_ACTIVE or journey.milestone != MILESTONE_GUIDING:
        return journey
    return await transition(db, journey, milestone=MILESTONE_GUIDED_COMPLETED)


async def bind_classroom(
    db: AsyncSession, journey: LearningJourney, *, session_id: uuid.UUID
) -> LearningJourney:
    """绑定课堂会话；重复绑定同一 session 幂等。"""
    locked = await _lock_journey(db, journey.id)
    if locked is None:
        raise JourneyConflict("journey not found", journey_id=journey.id)
    if locked.status != STATUS_ACTIVE:
        raise JourneyConflict(
            f"journey is {locked.status}, cannot bind classroom",
            journey_id=locked.id,
        )
    if locked.classroom_session_id == session_id:
        return locked
    if locked.classroom_completed_at is not None and locked.classroom_session_id is not None:
        raise JourneyConflict(
            "journey classroom already completed",
            journey_id=locked.id,
        )

    locked.classroom_session_id = session_id
    locked.milestone = MILESTONE_CLASSROOM_PENDING
    locked.version += 1
    await db.flush()
    await db.refresh(locked)
    return locked


async def mark_classroom_ready(
    db: AsyncSession,
    journey_id: uuid.UUID,
    *,
    ready: bool,
    reason: str | None = None,
) -> LearningJourney | None:
    """金标就绪门回执：ready=False 停留 classroom_pending 并记录真实原因。"""
    locked = await _lock_journey(db, journey_id)
    if locked is None:
        return None
    if locked.status != STATUS_ACTIVE:
        return locked
    # 已完成/已进入练习后不再被迟到的生成回执降级
    if locked.milestone in {
        MILESTONE_CLASSROOM_COMPLETED,
        MILESTONE_PRACTICING,
        MILESTONE_COMPLETED,
    }:
        return locked

    if ready and locked.classroom_session_id is None:
        ready = False
        reason = reason or "classroom_not_bound"
    if not ready and locked.milestone not in {
        MILESTONE_GUIDED_COMPLETED,
        MILESTONE_CLASSROOM_PENDING,
    }:
        # 例如已 classroom_ready 后收到非 ready 回执：不降级，保留首次事实
        return locked

    evidence = dict(locked.evidence or {})
    evidence["classroom_gate"] = {
        "ready": bool(ready),
        "reason": reason,
        "at": datetime.now(UTC).isoformat(),
    }
    if ready:
        evidence.pop("reason", None)
        locked.milestone = MILESTONE_CLASSROOM_READY
    else:
        evidence["reason"] = reason
        locked.milestone = MILESTONE_CLASSROOM_PENDING
    locked.evidence = evidence
    locked.version += 1
    await db.flush()
    await db.refresh(locked)
    return locked


async def complete_classroom(
    db: AsyncSession, journey: LearningJourney, *, at: datetime
) -> LearningJourney:
    """服务端课堂完成回执；重复调用只保留首次完成时间（幂等）。"""
    locked = await _lock_journey(db, journey.id)
    if locked is None:
        raise JourneyConflict("journey not found", journey_id=journey.id)
    if locked.classroom_completed_at is not None:
        return locked
    if locked.status != STATUS_ACTIVE:
        raise JourneyConflict(
            f"journey is {locked.status}, cannot complete classroom",
            journey_id=locked.id,
        )
    if locked.milestone not in {MILESTONE_CLASSROOM_READY, MILESTONE_IN_CLASSROOM}:
        raise JourneyConflict(
            f"classroom not ready (milestone={locked.milestone})",
            journey_id=locked.id,
        )

    locked.classroom_completed_at = at
    locked.milestone = MILESTONE_CLASSROOM_COMPLETED
    locked.version += 1
    await db.flush()
    await db.refresh(locked)
    return locked
