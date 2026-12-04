"""知识点精学（Learning Journey）领域服务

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

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.classroom import ClassroomSession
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
    STATUS_EXITED,
    STATUS_PAUSED,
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
_PUBLIC_VARIANT_FIELDS = (
    "question_text",
    "options",
    "difficulty",
    "verified",
    "source",
    "source_label",
    "image",
)

# 终态：completed/exited 不允许被 pause/exit 回写（review-findings-2 #4）
_TERMINAL_STATUSES = frozenset({STATUS_COMPLETED, STATUS_EXITED})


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


_TITLE_TOPICS = (
    "双曲线",
    "椭圆",
    "抛物线",
    "导数",
    "数列",
    "概率",
    "三角函数",
    "立体几何",
    "向量",
    "不等式",
    "函数",
    "复数",
    "集合",
)


def _default_title(problem_text: str) -> str:
    """题目摘要（列表/卡片标题）：优先学科主题，避免 raw LaTeX 截断。"""
    text = " ".join((problem_text or "").split())
    if not text:
        return "知识点精学"
    for topic in _TITLE_TOPICS:
        if topic in text:
            if topic in {"双曲线", "椭圆", "抛物线"} and "离心率" in text:
                return f"{topic}离心率"
            return topic
    # 没有可识别主题时，剥掉 LaTeX/数学符号，再截断。
    clean = re.sub(r"\$[^$]*\$", " ", text)
    clean = re.sub(r"\\[a-zA-Z]+", " ", clean)
    clean = re.sub(r"[{}^_]+", " ", clean)
    clean = " ".join(clean.split())
    return clean[:30] or "知识点精学"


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
    evidence = journey.evidence if isinstance(journey.evidence, dict) else {}

    can_prepare = status_active and milestone == MILESTONE_GUIDED_COMPLETED and not classroom_bound
    # 课堂可查看：active（正在学）或 completed（回看已完成课堂）；
    # paused/exited 时不再暴露推进入口，恢复后才重新出现。
    classroom_view_milestones = {
        MILESTONE_CLASSROOM_READY,
        MILESTONE_IN_CLASSROOM,
        MILESTONE_CLASSROOM_COMPLETED,
        MILESTONE_PRACTICING,
        MILESTONE_COMPLETED,
    }
    can_enter = (
        classroom_bound
        and journey.status in {STATUS_ACTIVE, STATUS_COMPLETED}
        and milestone in classroom_view_milestones
    )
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
    # 暂停可恢复：仅 paused 状态允许 resume（前端显示“继续旅程”）。
    can_resume = journey.status == STATUS_PAUSED
    # 课堂金标门失败后允许解绑重试：必须仍 active、停留在 classroom_pending 且未完成，
    # 且课堂本身处于真实失败（failed）或 ready 但金标门未通过。
    # generating / None 绝不允许：生成中解绑会重复生成并丢失本轮结果（review-findings-2 #2）。
    gate = (journey.evidence or {}).get("classroom_gate")
    gate_failed = isinstance(gate, dict) and gate.get("ready") is False
    classroom_retryable = classroom_status == "failed" or (
        classroom_status == "ready" and gate_failed
    )
    can_retry_classroom = (
        status_active
        and milestone == MILESTONE_CLASSROOM_PENDING
        and not classroom_done
        and classroom_retryable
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
        "can_resume": can_resume,
        "can_retry_classroom": can_retry_classroom,
        "reason": _snapshot_reason(journey),
        "learning_profile": evidence.get("learning_profile"),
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


async def _pause_previous_if_new_problem(
    db: AsyncSession,
    existing_id: uuid.UUID,
    *,
    new_tutor_session_id: uuid.UUID | None,
) -> LearningJourney | None:
    """旧题让位新题：行锁下复核后把旧 active 旅程置 paused。

    - 旧旅程已绑定 tutor_session，且本次是**另一个** tutor_session → 暂停旧旅程，
      返回 None（调用方继续创建新旅程）；
    - 同一 tutor_session 重复调用 / 旧旅程未绑定 tutor_session / 已被并发变更
      → 返回可复用的最新旅程（或 None 表示无需复用，道理同上）。
    """
    locked = await _lock_journey(db, existing_id)
    if locked is None or locked.status != STATUS_ACTIVE:
        # 已被并发请求结束/删除：不再占用“每会话一条 active”的唯一位。
        return None
    if (
        new_tutor_session_id is None
        or locked.tutor_session_id is None
        or locked.tutor_session_id == new_tutor_session_id
    ):
        return locked
    locked.status = STATUS_PAUSED
    locked.version += 1
    await db.flush()
    await db.refresh(locked)
    return None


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

    每会话仅一条 active：
    - 同题（同 tutor_session / 未绑定 tutor_session）重复调用幂等复用；
    - 新题（不同 tutor_session 且旧 journey 已绑定 tutor_session）先把旧 active
      置 paused，再创建新旅程（review-findings #3）；
    - 同用户同 idempotency_key 直接返回已有旅程（跨题也不重复创建）。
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
        reusable = await _pause_previous_if_new_problem(
            db, existing.id, new_tutor_session_id=tutor_session_id
        )
        if reusable is not None:
            return reusable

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
    db: AsyncSession,
    journey_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    fresh: bool = False,
) -> LearningJourney | None:
    """按 owner 读取；不存在/非本人一律 None（路由层统一 404）。

    ``fresh=True`` 强制覆盖 identity map 中的旧快照（CAS 冲突后复核最新状态）。
    """
    stmt = select(LearningJourney).where(
        LearningJourney.id == journey_id,
        LearningJourney.user_id == user_id,
        LearningJourney.deleted_at.is_(None),
    )
    if fresh:
        stmt = stmt.execution_options(populate_existing=True)
    result = await db.execute(stmt)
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


async def set_status(
    db: AsyncSession,
    journey: LearningJourney,
    *,
    status: str,
    expected_version: int | None = None,
) -> LearningJourney:
    """显式状态切换（pause/exit）：行锁内复核终态 + expected_version CAS。

    review-findings-2 #4：旧实现先在锁外判断 completed/exited，再调用无版本校验的
    ``transition``；并发完成时会把刚 completed 的旅程回写成 paused/exited。现在：
    - 锁内复核当前状态，completed/exited 一律冲突，绝不回写终态；
    - 目标状态与当前一致：幂等返回（不推进 version）；
    - expected_version 与锁内 version 不一致：``JourneyConflict``。
    """
    if status not in STATUSES:
        raise ValueError(f"unknown journey status: {status}")
    locked = await _lock_journey(db, journey.id)
    if locked is None:
        raise JourneyConflict("journey not found", journey_id=journey.id)
    if locked.status == status:
        return locked
    if locked.status in _TERMINAL_STATUSES:
        raise JourneyConflict(
            f"journey is {locked.status}, cannot change status",
            journey_id=locked.id,
            expected_version=expected_version,
            actual_version=locked.version,
        )
    if expected_version is not None and locked.version != expected_version:
        raise JourneyConflict(
            f"journey version conflict: expected {expected_version}, actual {locked.version}",
            journey_id=locked.id,
            expected_version=expected_version,
            actual_version=locked.version,
        )
    locked.status = status
    locked.version += 1
    await db.flush()
    await db.refresh(locked)
    return locked


async def advance_after_guided(
    db: AsyncSession, *, user_id: uuid.UUID, tutor_session_id: uuid.UUID
) -> LearningJourney | None:
    """引导会话真实结束后推进到 guided_completed。

    仅当 TutorSession 存在且已真实收口（status=completed / revealed）才推进；
    revealed 表示学生看过答案，仍属于引导阶段结束，后续由课堂补强，不冒充掌握。
    未结束（active）返回 None（不改事实）；已越过 guiding 的旅程原样返回（幂等）。

    CAS：以读取到的 ``version`` 作为 ``expected_version``；并发推进（例如课堂金标门
    已把旅程推到 classroom_ready）时不覆盖、不降级，返回最新真实旅程（review-findings #7）。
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
    if session is None or session.status not in ("completed", "revealed"):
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
    try:
        return await transition(
            db,
            journey,
            milestone=MILESTONE_GUIDED_COMPLETED,
            expected_version=journey.version,
        )
    except JourneyConflict:
        # 并发推进已改变旅程（如课堂已 ready）：返回最新事实，绝不降级覆盖。
        latest = await _lock_journey(db, journey.id)
        return latest


async def resume_journey(db: AsyncSession, journey: LearningJourney) -> LearningJourney:
    """学生显式恢复：仅 paused → active（review-findings #4）。

    - 已 active：幂等返回（重复点击“继续旅程”不报错）；
    - completed / exited / needs_review：冲突，绝不把终态写回 active；
    - 每会话仅一条 active：恢复旧旅程时先把同会话其它 active 旅程置 paused
      （继续旅程 = 切换当前学习焦点，避免撞上唯一索引）。
    """
    locked = await _lock_journey(db, journey.id)
    if locked is None:
        raise JourneyConflict("journey not found", journey_id=journey.id)
    if locked.status == STATUS_ACTIVE:
        return locked
    if locked.status != STATUS_PAUSED:
        raise JourneyConflict(
            f"journey is {locked.status}, cannot resume",
            journey_id=locked.id,
        )
    other_active = await _active_for_conversation(db, locked.conversation_id)
    if other_active is not None and other_active.id != locked.id:
        other_locked = await _lock_journey(db, other_active.id)
        if other_locked is not None and other_locked.status == STATUS_ACTIVE:
            other_locked.status = STATUS_PAUSED
            other_locked.version += 1
            await db.flush()
    locked.status = STATUS_ACTIVE
    locked.version += 1
    try:
        await db.flush()
    except IntegrityError as exc:
        # 并发恢复到两个旅程时，唯一 active 索引兜底：本次 409，交由前端刷新重试。
        raise JourneyConflict(
            "another journey is active in this conversation",
            journey_id=locked.id,
        ) from exc
    await db.refresh(locked)
    return locked


async def enter_classroom(db: AsyncSession, journey: LearningJourney) -> LearningJourney:
    """记录学生已进入课堂：active + classroom_ready → in_classroom（review-findings #5）。

    - 已 in_classroom：幂等返回（刷新/重复进入不重复推进）；
    - 未 ready 或已越过课堂阶段：冲突，绝不把已完成旅程降级回 in_classroom。
    """
    locked = await _lock_journey(db, journey.id)
    if locked is None:
        raise JourneyConflict("journey not found", journey_id=journey.id)
    if locked.status != STATUS_ACTIVE:
        raise JourneyConflict(
            f"journey is {locked.status}, cannot enter classroom",
            journey_id=locked.id,
        )
    if locked.classroom_session_id is None:
        raise JourneyConflict("journey has no classroom session", journey_id=locked.id)
    if locked.milestone == MILESTONE_IN_CLASSROOM:
        return locked
    if locked.milestone != MILESTONE_CLASSROOM_READY:
        raise JourneyConflict(
            f"classroom not ready (milestone={locked.milestone})",
            journey_id=locked.id,
        )
    locked.milestone = MILESTONE_IN_CLASSROOM
    locked.version += 1
    await db.flush()
    await db.refresh(locked)
    return locked


async def retry_classroom(db: AsyncSession, journey: LearningJourney) -> LearningJourney:
    """课堂金标门失败后可重试：解绑旧课堂并回到 guided_completed（review-findings #6）。

    仅 active + classroom_pending + 未完成时允许；旧课堂记录保留（软事实），
    旅程解绑后可重新 POST /api/classroom/sessions 生成新课堂。
    """
    locked = await _lock_journey(db, journey.id)
    if locked is None:
        raise JourneyConflict("journey not found", journey_id=journey.id)
    if locked.status != STATUS_ACTIVE:
        raise JourneyConflict(
            f"journey is {locked.status}, cannot retry classroom",
            journey_id=locked.id,
        )
    if locked.classroom_completed_at is not None:
        raise JourneyConflict(
            "journey classroom already completed",
            journey_id=locked.id,
        )
    if locked.milestone != MILESTONE_CLASSROOM_PENDING:
        raise JourneyConflict(
            f"classroom is not pending (milestone={locked.milestone})",
            journey_id=locked.id,
        )
    # 生成中的课堂不允许解绑：否则会重复生成并丢失本轮结果
    # （review-findings-2 #2；can_retry_classroom 亦同步收紧）。
    if locked.classroom_session_id is not None:
        classroom_status = await db.scalar(
            select(ClassroomSession.status).where(
                ClassroomSession.id == locked.classroom_session_id,
                ClassroomSession.deleted_at.is_(None),
            )
        )
        if classroom_status == "generating":
            raise JourneyConflict(
                "classroom is still generating, cannot retry",
                journey_id=locked.id,
            )
    # 清掉旧课堂的失败回执：避免重试后卡片仍显示上一轮 reason；
    # 旧 gate 保留在 history 中作为审计事实，不影响快照 reason。
    evidence = dict(locked.evidence or {})
    evidence.pop("reason", None)
    previous_gate = evidence.pop("classroom_gate", None)
    if isinstance(previous_gate, dict):
        history = list(evidence.get("classroom_gate_history") or [])
        history.append(previous_gate)
        evidence["classroom_gate_history"] = history[-5:]
    locked.evidence = evidence
    locked.classroom_session_id = None
    locked.milestone = MILESTONE_GUIDED_COMPLETED
    locked.version += 1
    await db.flush()
    await db.refresh(locked)
    return locked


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
    citations: list[dict] | None = None,
    verification_overall: str | None = None,
) -> LearningJourney | None:
    """金标就绪门回执：ready=False 停留 classroom_pending 并记录真实原因。

    `evidence.classroom_gate` 同时落真实检索 citations 与课堂 verification.overall，
    报告 caveats 才能说明是“就绪门降级”而非掌握（review-findings #10）。
    """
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
        "citations": list(citations or []),
        "verification_overall": verification_overall,
        "at": datetime.now(UTC).isoformat(),
    }
    if ready:
        evidence.pop("reason", None)
        # ready=True 只允许把尚未进课堂的旅程升级到 classroom_ready；
        # 已经 ready / 已在课堂时必须保持原 milestone（课堂页“重新生成本页”
        # 成功会再次触发本回执，绝不能把 in_classroom 回退，review-findings-2 #1）。
        if locked.milestone not in {MILESTONE_CLASSROOM_READY, MILESTONE_IN_CLASSROOM}:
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
