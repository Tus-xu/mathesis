"""完整学习旅程 · 变式 / 服务端判答 / 学习报告 API（Task 5）

端点：
- POST /api/journeys/{journey_id}/variant    基于原题生成 1 道针对性变式
- POST /api/journeys/{journey_id}/attempts   提交作答，服务端判答（幂等）
- GET  /api/journeys/{journey_id}/report     真实学习报告

纪律：
- 答案保护：变式 answer/answer_analysis 只落 `learning_journeys.variant`（服务端），
  任何响应/快照都不下发；提交作答后才随判答结果返回解析；
- 复用内核：出题走 `SmartQuizExecutor.generate_journey_variant`（同一三闸 + 答案复核），
  判答复用 `student_router._match_choice` / `providers.sandbox.check_equivalence`，
  错题复用 `student_router._upsert_error_record`，学习事件复用 `LearningEventBus`；
- 幂等：作答以 `journey_attempts(journey_id, client_attempt_id)` 唯一约束保证，
  学习事件键 `journey:{id}:attempt:{attempt_id}`；
- 隔离：不存在/非本人一律 404（不泄露他人旅程存在性）；功能开关关闭时 503。
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.identity.types import CurrentIdentity
from app.gateway.auth import get_current_user
from app.kernel.rag import get_rag_pipeline
from app.models.classroom import ClassroomSession
from app.models.database import get_db
from app.models.learning_event import LearningEvent
from app.models.learning_journey import (
    MILESTONE_CLASSROOM_COMPLETED,
    MILESTONE_COMPLETED,
    MILESTONE_PRACTICING,
    STATUS_ACTIVE,
    STATUS_COMPLETED,
    JourneyAttempt,
    LearningJourney,
)
from app.providers.router import get_model_router_for_user
from app.providers.sandbox import check_equivalence
from app.services import learning_journey as journey_service
from app.services.learning_journey import JourneyConflict
from app.skills.base import SkillContext
from app.skills.registry import get_skill_registry

logger = structlog.get_logger(__name__)

# 公共变式字段白名单（answer / answer_analysis 永不下发）
_PUBLIC_VARIANT_FIELDS = ("question_text", "options", "difficulty", "verified", "source")

# 作答满分（与 student_router._ITEM_SCORE 的 10 分制一致）
_ITEM_SCORE = 10.0


def _ensure_enabled() -> None:
    if not settings.learning_journey_enabled:
        raise HTTPException(
            status_code=503,
            detail={
                "code": 50300,
                "error_key": "LEARNING_JOURNEY_DISABLED",
                "message": "学习旅程功能未启用",
            },
        )


router = APIRouter(
    prefix="/api/journeys",
    tags=["学习旅程"],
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


def _conflict(message: str) -> HTTPException:
    return _http_error(409, 40900, "JOURNEY_CONFLICT", message)


def _upstream(message: str) -> HTTPException:
    return _http_error(502, 50200, "JOURNEY_VARIANT_FAILED", message)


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


def _public_variant(variant: dict | None) -> dict[str, Any]:
    if not isinstance(variant, dict):
        return {}
    return {key: variant[key] for key in _PUBLIC_VARIANT_FIELDS if key in variant}


def _build_context_block(journey: LearningJourney, classroom: ClassroomSession | None) -> str:
    """拼接 journey 上下文：完整原题 + 课堂真实教材 citations + 学生缺口摘要。"""
    parts = [f"【旅程原题（完整，未截断）】\n{journey.problem_text}"]
    citations: list[dict] = []
    if classroom is not None:
        grounding = (classroom.source_ref or {}).get("textbook_evidence") or {}
        raw = grounding.get("citations")
        if isinstance(raw, list):
            citations = [item for item in raw if isinstance(item, dict)]
    if citations:
        lines: list[str] = []
        for idx, citation in enumerate(citations[:5], start=1):
            title = str(citation.get("title") or "教材切片")
            loc = "·".join(
                str(citation[key]) for key in ("book_name", "section") if citation.get(key)
            )
            lines.append(f"[{idx}] {title}{f'（{loc}）' if loc else ''}")
        parts.append("【个性化课堂的教材证据（真实检索 citations）】\n" + "\n".join(lines))

    evidence = journey.evidence or {}
    gaps = evidence.get("gaps") or evidence.get("weak_points") or []
    if isinstance(gaps, list) and gaps:
        parts.append("【学生缺口摘要】\n" + "\n".join(f"- {str(g)[:200]}" for g in gaps[:5]))
    return "\n\n".join(parts) + "\n"


def _smart_quiz_executor():
    return get_skill_registry().get("smart_quiz")


# ==================== 变式 ====================


@router.post("/{journey_id}/variant")
async def create_journey_variant(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """生成（或幂等返回）针对性变式；响应永不含答案/解析。"""
    journey = await _owned_journey(db, journey_id, user.user_id)

    # 已生成：直接返回公共投影（刷新/重试不重复烧模型，也不泄露答案）
    if isinstance(journey.variant, dict) and journey.variant.get("question_text"):
        return _ok(_public_variant(journey.variant))

    if journey.status != STATUS_ACTIVE:
        raise _conflict(f"旅程已 {journey.status}，不能生成变式")
    if journey.milestone != MILESTONE_CLASSROOM_COMPLETED:
        raise _conflict("课堂尚未完成，暂不能生成针对性变式")

    classroom = None
    if journey.classroom_session_id is not None:
        classroom = await db.get(ClassroomSession, journey.classroom_session_id)

    executor = _smart_quiz_executor()
    if executor is None:
        raise _upstream("出题能力暂不可用，请稍后重试")

    ctx = SkillContext(
        user_id=str(user.user_id),
        user_role=user.active_role,
        conversation_id=str(journey.conversation_id),
        request_id=f"journey-variant-{journey.id}",
        db=db,
        llm=await get_model_router_for_user(str(user.user_id), db),
        rag=get_rag_pipeline(),
    )
    try:
        quiz_data, gate_notes = await executor.generate_journey_variant(
            journey.problem_text,
            ctx,
            context_block=_build_context_block(journey, classroom),
        )
    except Exception as exc:  # noqa: BLE001 - 上游生成失败转 502，不泄露内部栈
        logger.warning(
            "journey.variant_generate_failed",
            journey_id=str(journey.id),
            error=str(exc)[:200],
        )
        raise _upstream("变式生成失败，请稍后重试") from exc
    if not isinstance(quiz_data, dict) or not quiz_data.get("question_text"):
        raise _upstream("变式未通过质量检查，请稍后重试")

    variant = dict(quiz_data)
    variant["verified"] = True
    variant["source"] = "journey_ai"
    variant["gate_notes"] = list(gate_notes or [])

    # 生成期间可能已有并发请求写入：刷新后以先落库的变式为准
    try:
        await db.refresh(journey)
    except Exception as exc:  # noqa: BLE001 - 并发删除/不可读一律按不存在处理
        raise _not_found() from exc
    if isinstance(journey.variant, dict) and journey.variant.get("question_text"):
        return _ok(_public_variant(journey.variant))
    if journey.status != STATUS_ACTIVE or journey.milestone != MILESTONE_CLASSROOM_COMPLETED:
        raise _conflict("旅程状态已变化，请刷新后重试")

    try:
        updated = await journey_service.transition(
            db,
            journey,
            milestone=MILESTONE_PRACTICING,
            variant=variant,
        )
    except JourneyConflict as exc:
        raise _conflict(str(exc)) from exc
    await db.commit()
    return _ok(_public_variant(updated.variant))


# ==================== 判答 ====================


class JourneyAttemptRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)
    client_attempt_id: str = Field(min_length=1, max_length=80)


async def _grade_variant_answer(
    variant: dict, answer_text: str
) -> tuple[str, float | None, str, str]:
    """判答：choice 复用 `_match_choice`，其余表达式复用 `check_equivalence`。

    返回 (verdict, score, method, expected)。
    """
    from app.gateway.student_router import _match_choice

    expected = str(variant.get("answer") or "").strip()
    q_type = str(variant.get("q_type") or "choice")
    if not expected:
        return "pending_review", None, "no_answer_key", expected
    if q_type == "choice" and re.search(r"[A-Fa-f]", expected):
        if _match_choice(answer_text, expected):
            return "correct", _ITEM_SCORE, "choice_match", expected
        return "wrong", 0.0, "choice_match", expected

    result = await check_equivalence(answer_text.strip(), expected)
    verdict = str(result.get("verdict") or "pending_review")
    method = str(result.get("method") or "equivalence")
    if verdict == "correct":
        return verdict, _ITEM_SCORE, method, expected
    if verdict == "wrong":
        return verdict, 0.0, method, expected
    return "pending_review", None, method, expected


def _attempt_response(journey: LearningJourney, attempt: JourneyAttempt) -> dict[str, Any]:
    stored = journey.attempt if isinstance(journey.attempt, dict) else {}
    return {
        "verdict": attempt.verdict,
        "score": attempt.score,
        "method": attempt.method,
        "explanation": str(stored.get("explanation") or ""),
        "error_recorded": bool(stored.get("error_recorded", False)),
    }


@router.post("/{journey_id}/attempts")
async def submit_journey_attempt(
    journey_id: str,
    req: JourneyAttemptRequest,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交作答：client_attempt_id 幂等；真实错误才入错题；事件键带 journey/attempt。"""
    journey = await _owned_journey(db, journey_id, user.user_id)

    existing = (
        await db.execute(
            select(JourneyAttempt).where(
                JourneyAttempt.journey_id == journey.id,
                JourneyAttempt.client_attempt_id == req.client_attempt_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return _ok(_attempt_response(journey, existing))

    variant = journey.variant if isinstance(journey.variant, dict) else None
    if not variant or not variant.get("question_text"):
        raise _conflict("尚未生成变式，无法作答")
    if journey.status == STATUS_COMPLETED:
        raise _conflict("旅程已完成，本次作答不是首次提交")

    verdict, score, method, expected = await _grade_variant_answer(variant, req.answer)

    attempt = JourneyAttempt(
        journey_id=journey.id,
        user_id=user.user_id,
        client_attempt_id=req.client_attempt_id,
        answer_text=req.answer,
        verdict=verdict,
        score=score,
        method=method,
    )
    try:
        async with db.begin_nested():
            db.add(attempt)
            await db.flush()
    except IntegrityError:
        # 并发重复提交：以先落库的作答为准
        existing = (
            await db.execute(
                select(JourneyAttempt).where(
                    JourneyAttempt.journey_id == journey.id,
                    JourneyAttempt.client_attempt_id == req.client_attempt_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return _ok(_attempt_response(journey, existing))
        raise

    # 真实错误才入错题（复用既有去重 upsert；origin=variant 归因）
    error_recorded = False
    if verdict == "wrong":
        from app.gateway.student_router import _upsert_error_record

        kp_codes = variant.get("kp_codes") or []
        kp_code = str(kp_codes[0]) if kp_codes else None
        if kp_code == "custom":
            kp_code = None
        await _upsert_error_record(
            db,
            user.user_id,
            question_text=str(variant.get("question_text") or journey.problem_text),
            answer_text=expected,
            source_channel="auto_judge",
            kp_code=kp_code,
            conversation_id=journey.conversation_id,
            origin="variant",
        )
        error_recorded = True

    attempt_payload = {
        "answer": req.answer,
        "verdict": verdict,
        "score": score,
        "method": method,
        "explanation": str(variant.get("answer_analysis") or ""),
        "expected_answer": expected,
        "client_attempt_id": req.client_attempt_id,
        "attempt_id": str(attempt.id),
        "error_recorded": error_recorded,
        "attempted_at": datetime.now(UTC).isoformat(),
    }
    try:
        await journey_service.transition(
            db,
            journey,
            milestone=MILESTONE_COMPLETED,
            status=STATUS_COMPLETED,
            attempt=attempt_payload,
        )
    except JourneyConflict as exc:
        raise _conflict(str(exc)) from exc

    # 学习事件（幂等键 journey:{id}:attempt:{attempt_id}）；best-effort 不阻断判答
    try:
        from app.butler.event_bus import get_event_bus

        await get_event_bus().emit(
            db,
            user_id=user.user_id,
            event_type="quiz_judge",
            source_type="practice",
            source_id=str(attempt.id),
            payload={
                "journey_id": str(journey.id),
                "attempt_id": str(attempt.id),
                "correct": verdict == "correct",
                "verdict": verdict,
                "score": score,
                "method": method,
                "kp_code": (variant.get("kp_codes") or [None])[0],
            },
            idempotency_key=f"journey:{journey.id}:attempt:{attempt.id}",
        )
    except Exception as exc:  # noqa: BLE001 - 事件总线故障不得回滚真实判答
        logger.warning(
            "journey.attempt_event_failed",
            journey_id=str(journey.id),
            error=str(exc)[:200],
        )

    await db.commit()
    return _ok(
        {
            "verdict": verdict,
            "score": score,
            "method": method,
            "explanation": attempt_payload["explanation"],
            "error_recorded": error_recorded,
        }
    )


# ==================== 报告 ====================


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@router.get("/{journey_id}/report")
async def journey_report(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """真实学习报告：只聚合已发生的状态/证据/事件，不把课堂浏览写成掌握。"""
    journey = await _owned_journey(db, journey_id, user.user_id)
    snapshot = journey_service.public_snapshot(journey)
    if not snapshot.get("can_report"):
        raise _conflict("旅程尚未产生可报告的真实学习事件")

    classroom = None
    if journey.classroom_session_id is not None:
        classroom = await db.get(ClassroomSession, journey.classroom_session_id)

    events = (
        (
            await db.execute(
                select(LearningEvent)
                .where(LearningEvent.idempotency_key.like(f"journey:{journey.id}:%"))
                .order_by(LearningEvent.created_at.asc())
            )
        )
        .scalars()
        .all()
    )

    attempt = journey.attempt if isinstance(journey.attempt, dict) else None
    stages = [
        {
            "stage": "guided",
            "label": "引导解题",
            "done": journey.tutor_session_id is not None,
            "at": _iso(journey.created_at),
        },
        {
            "stage": "classroom",
            "label": "个性化课堂",
            "done": journey.classroom_completed_at is not None,
            "at": _iso(journey.classroom_completed_at),
        },
        {
            "stage": "variant",
            "label": "针对性变式",
            "done": bool(journey.variant),
            "at": None,
        },
        {
            "stage": "attempt",
            "label": "真实作答",
            "done": attempt is not None,
            "at": (attempt or {}).get("attempted_at"),
        },
    ]

    evidence = journey.evidence if isinstance(journey.evidence, dict) else {}
    caveats = [
        "课堂完成 ≠ 掌握：报告只反映真实发生的学习事件与状态。",
        "掌握度评估采用 BKT-lite，不是精确的能力测量。",
    ]
    if evidence.get("degraded_reason"):
        caveats.append(
            f"检索降级：{evidence['degraded_reason']}（向量路不可用，结果依赖全文/知识点召回）。"
        )
    gate = evidence.get("classroom_gate")
    if isinstance(gate, dict) and gate.get("ready") is False and gate.get("reason"):
        caveats.append(f"课堂金标门未通过：{gate['reason']}")

    report = {
        "journey_id": str(journey.id),
        "title": journey.title,
        "status": journey.status,
        "milestone": journey.milestone,
        "stages": stages,
        "evidence": evidence,
        "classroom": {
            "session_id": (
                str(journey.classroom_session_id)
                if journey.classroom_session_id is not None
                else None
            ),
            "status": classroom.status if classroom is not None else None,
            "completed_at": _iso(journey.classroom_completed_at),
        },
        "attempt": attempt,
        "events": [
            {
                "event_type": event.event_type,
                "source_type": event.source_type,
                "source_id": event.source_id,
                "payload": event.payload,
                "idempotency_key": event.idempotency_key,
                "created_at": _iso(event.created_at),
            }
            for event in events
        ],
        "caveats": caveats,
    }
    return _ok(report)
