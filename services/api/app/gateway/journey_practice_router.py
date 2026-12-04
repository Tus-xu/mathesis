"""知识点精学 · 变式 / 服务端判答 / 学习报告 API（Task 5）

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
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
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
from app.models.question_bank import QuestionBank
from app.models.tutor_session import STATUS_COMPLETED as TUTOR_STATUS_COMPLETED
from app.models.tutor_session import TutorSession
from app.providers.router import get_model_router_for_user
from app.providers.sandbox import check_equivalence
from app.services import learning_journey as journey_service
from app.services.learning_journey import JourneyConflict
from app.skills.base import SkillContext
from app.skills.registry import get_skill_registry
from app.skills.socratic_solver.teaching_agent.state import display_milestone_label

logger = structlog.get_logger(__name__)

# 公共变式字段白名单（answer / answer_analysis 永不下发）
_PUBLIC_VARIANT_FIELDS = (
    "question_text",
    "options",
    "difficulty",
    "verified",
    "source",
    "source_label",
    "image",
)

# 作答满分（与 student_router._ITEM_SCORE 的 10 分制一致）
_ITEM_SCORE = 10.0

# 变式生成 claim：写 evidence.variant_generating_at，240s 内视为仍在生成。
# 前端生成超时为 180s；TTL 必须大于它，否则前端仍在等结果时另一请求会重复生成
# （review-findings-2 #5）。生成完成/失败仍立即释放 claim。
_VARIANT_CLAIM_KEY = "variant_generating_at"
_VARIANT_CLAIM_TTL_SECONDS = 240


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


async def _locked_owned_journey(
    db: AsyncSession, journey_id: str, user_id: uuid.UUID
) -> LearningJourney:
    """owner 校验 + `SELECT ... FOR UPDATE` 行锁（复核必须在锁内做）。

    `populate_existing` 强制覆盖 identity map 中的旧快照：等锁期间别的事务
    可能已提交状态变更，锁后必须读到最新 status/milestone/version。
    """
    result = await db.execute(
        select(LearningJourney)
        .where(
            LearningJourney.id == _parse_uuid(journey_id),
            LearningJourney.user_id == user_id,
            LearningJourney.deleted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    journey = result.scalar_one_or_none()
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


_BANK_KEYWORD_FALLBACK = (
    "双曲线",
    "椭圆",
    "抛物线",
    "离心率",
    "焦点",
    "数列",
    "概率",
    "导数",
    "函数",
    "向量",
    "立体几何",
    "三角函数",
)


async def _journey_bank_keywords(db: AsyncSession, problem_text: str) -> list[str]:
    """从原题中提取可用于题库检索的考点词（优先知识点名，其次常见数学词）。"""
    source = str(problem_text or "")[:1000]
    keywords: list[str] = []
    if source:
        try:
            rows = (
                await db.execute(
                    text(
                        "SELECT name FROM knowledge_points "
                        "WHERE length(name) >= 2 AND :t ILIKE '%' || name || '%' "
                        "ORDER BY length(name) DESC LIMIT 6"
                    ),
                    {"t": source},
                )
            ).all()
            keywords.extend(str(row[0]) for row in rows if row and row[0])
        except Exception:  # noqa: BLE001 - 题库检索是增强，不阻断变式
            pass
    for term in _BANK_KEYWORD_FALLBACK:
        if term in source and term not in keywords:
            keywords.append(term)
    return list(dict.fromkeys(keywords))[:8]


async def _find_real_exam_variant(db: AsyncSession, problem_text: str) -> dict[str, Any] | None:
    """题库优先：按原题考点检索一道真实高考选择题（官方答案解析）。

    返回的 dict 含服务端 answer/answer_analysis；调用方必须只下发公共字段。
    题库未命中/坏行（答案不在选项）返回 None，回落到 AI 变式生成。
    """
    keywords = await _journey_bank_keywords(db, problem_text)
    if not keywords:
        return None
    conditions = [QuestionBank.stem.ilike(f"%{kw}%") for kw in keywords]
    stmt = (
        select(QuestionBank)
        .where(
            QuestionBank.scope == "student",
            QuestionBank.deleted_at.is_(None),
            QuestionBank.q_type == "choice",
            QuestionBank.answer != "",
            QuestionBank.options.isnot(None),
            or_(*conditions),
        )
        .order_by(
            func.jsonb_array_length(QuestionBank.image).desc().nullslast(),
            QuestionBank.year.desc().nullslast(),
            func.random(),
        )
        .limit(12)
    )
    rows = (await db.execute(stmt)).scalars().all()
    for row in rows:
        options = row.options if isinstance(row.options, dict) else None
        if not options:
            continue
        answer = str(row.answer or "").strip().upper()
        if answer not in options:
            continue
        ordered = [
            str(options[key]).strip() for key in sorted(options) if str(options[key]).strip()
        ]
        if len(ordered) < 2:
            continue
        images = row.image if isinstance(row.image, list) else []
        return {
            "question_text": row.stem,
            "options": ordered,
            "answer": answer,
            "answer_analysis": row.analysis or "",
            "q_type": "choice",
            "difficulty": row.difficulty or "medium",
            "source": "question_bank",
            "source_label": f"高考真题 · {row.source or row.year or '题库'}",
            "image": images,
            "year": row.year,
            "verified": True,
            "gate_notes": ["official_answer"],
        }
    return None


def _smart_quiz_executor():
    return get_skill_registry().get("smart_quiz")


def _variant_claim_is_active(evidence: dict, now: datetime) -> bool:
    """claim 未过期（240s TTL）即视为另一个请求正在生成。"""
    raw = (evidence or {}).get(_VARIANT_CLAIM_KEY)
    if not raw:
        return False
    try:
        claimed_at = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return False
    if claimed_at.tzinfo is None:
        claimed_at = claimed_at.replace(tzinfo=UTC)
    return now - claimed_at < timedelta(seconds=_VARIANT_CLAIM_TTL_SECONDS)


def _without_variant_claim(evidence: dict | None) -> dict:
    cleaned = dict(evidence or {})
    cleaned.pop(_VARIANT_CLAIM_KEY, None)
    return cleaned


async def _latest_journey(db: AsyncSession, journey_id: uuid.UUID) -> LearningJourney | None:
    """无锁读取最新旅程（CAS 冲突后确认并发结果）。"""
    result = await db.execute(
        select(LearningJourney)
        .where(
            LearningJourney.id == journey_id,
            LearningJourney.deleted_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _release_variant_claim(db: AsyncSession, journey_id: uuid.UUID, claim_token: str) -> None:
    """best-effort 释放自己的 claim（生成失败/质量闸拒绝/无赢家冲突）。

    只清 token 完全一致的 claim，绝不覆盖其它请求新写的 claim；失败只记
    warning（调用方已另有真实错误要返回）。
    """
    try:
        result = await db.execute(
            select(LearningJourney)
            .where(
                LearningJourney.id == journey_id,
                LearningJourney.deleted_at.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        locked = result.scalar_one_or_none()
        evidence = dict(locked.evidence or {}) if locked is not None else {}
        if locked is None or evidence.get(_VARIANT_CLAIM_KEY) != claim_token:
            await db.rollback()
            return
        evidence.pop(_VARIANT_CLAIM_KEY, None)
        locked.evidence = evidence
        locked.version += 1
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - claim 释放失败不改变主错误
        await db.rollback()
        logger.warning(
            "journey.variant_claim_release_failed",
            journey_id=str(journey_id),
            error=str(exc)[:200],
        )


# ==================== 变式 ====================


@router.post("/{journey_id}/variant")
async def create_journey_variant(
    journey_id: str,
    user: CurrentIdentity = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """生成（或幂等返回）针对性变式；响应永不含答案/解析。

    并发纪律（review-findings #13 / review-findings-2 #5）：
    1. 行锁内复核状态并写 `evidence.variant_generating_at` claim（240s TTL，
       大于前端 180s 生成超时）；
       持锁期间其它请求排队，拿到锁后看到新鲜 claim → 409「生成中」；
    2. claim 先提交释放行锁，再调用出题内核（长任务不占锁）；
    3. 生成完成后用 claim 时的 version 做 CAS；冲突说明并发请求已先落库，
       返回已落库变式；失败/质量闸拒绝释放自己的 claim。
    """
    # 行锁 + 强制刷新：等锁期间别的请求可能已完成生成，必须基于最新事实复核。
    journey = await _locked_owned_journey(db, journey_id, user.user_id)

    # 已生成：直接返回公共投影（刷新/重试不重复烧模型，也不泄露答案）
    if isinstance(journey.variant, dict) and journey.variant.get("question_text"):
        return _ok(_public_variant(journey.variant))

    if journey.status != STATUS_ACTIVE:
        raise _conflict(f"旅程已 {journey.status}，不能生成变式")
    if journey.milestone != MILESTONE_CLASSROOM_COMPLETED:
        raise _conflict("课堂尚未完成，暂不能生成针对性变式")

    now = datetime.now(UTC)
    evidence = dict(journey.evidence or {})
    if _variant_claim_is_active(evidence, now):
        raise _conflict("变式正在生成中，请稍后刷新重试")

    claim_token = now.isoformat()
    evidence[_VARIANT_CLAIM_KEY] = claim_token
    try:
        claimed = await journey_service.transition(
            db,
            journey,
            evidence=evidence,
            expected_version=journey.version,
        )
    except JourneyConflict as exc:
        raise _conflict(str(exc)) from exc
    claim_version = claimed.version
    journey_pk = claimed.id
    problem_text = claimed.problem_text
    conversation_id = claimed.conversation_id
    classroom_session_id = claimed.classroom_session_id
    # 先提交 claim（释放行锁）：后续并发请求看到 TTL 内 claim 直接 409。
    await db.commit()

    try:
        classroom = None
        if classroom_session_id is not None:
            classroom = await db.get(ClassroomSession, classroom_session_id)

        # 题库优先：命中真实高考真题时直接作为针对性变式，使用官方答案解析；
        # 未命中才回落 AI 生成（真题/真题改编优先于凭空出题）。
        bank_variant = await _find_real_exam_variant(db, problem_text)
        if bank_variant is not None:
            quiz_data, gate_notes = bank_variant, ["official_answer"]
            variant_source = "question_bank"
        else:
            executor = _smart_quiz_executor()
            if executor is None:
                raise _upstream("出题能力暂不可用，请稍后重试")

            ctx = SkillContext(
                user_id=str(user.user_id),
                user_role=user.active_role,
                conversation_id=str(conversation_id),
                request_id=f"journey-variant-{journey_pk}",
                db=db,
                llm=await get_model_router_for_user(str(user.user_id), db),
                rag=get_rag_pipeline(),
            )
            quiz_data, gate_notes = await executor.generate_journey_variant(
                problem_text,
                ctx,
                context_block=_build_context_block(claimed, classroom),
            )
            variant_source = "journey_ai"
    except Exception as exc:  # noqa: BLE001 - 生成期任何失败都释放自己的 claim
        await db.rollback()
        await _release_variant_claim(db, journey_pk, claim_token)
        if isinstance(exc, HTTPException):
            raise
        logger.warning(
            "journey.variant_generate_failed",
            journey_id=str(journey_pk),
            error=str(exc)[:200],
        )
        raise _upstream("变式生成失败，请稍后重试") from exc
    if not isinstance(quiz_data, dict) or not quiz_data.get("question_text"):
        await _release_variant_claim(db, journey_pk, claim_token)
        raise _upstream("变式未通过质量检查，请稍后重试")

    variant = dict(quiz_data)
    variant["verified"] = True
    variant["source"] = variant_source
    variant["gate_notes"] = list(gate_notes or [])

    # CAS 落库：期望 version 仍是 claim 时的 version。并发赢家先落库时，
    # 本次 CAS 冲突，返回其已落库变式（同一道题的幂等结果）。
    try:
        updated = await journey_service.transition(
            db,
            claimed,
            milestone=MILESTONE_PRACTICING,
            variant=variant,
            evidence=_without_variant_claim(claimed.evidence),
            expected_version=claim_version,
        )
    except JourneyConflict:
        await db.rollback()
        latest = await _latest_journey(db, journey_pk)
        if (
            latest is not None
            and isinstance(latest.variant, dict)
            and latest.variant.get("question_text")
        ):
            return _ok(_public_variant(latest.variant))
        await _release_variant_claim(db, journey_pk, claim_token)
        raise _conflict("旅程状态已变化，请刷新后重试") from None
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
    """提交作答：client_attempt_id 幂等；真实错误才入错题；事件键带 journey/attempt。

    并发纪律（review-findings #11/#12）：
    - 行锁 + 锁内复核 `status=active` 且 `milestone=practicing`：退出/暂停/已完成
      的旅程一律 409；并发不同 client_attempt_id 因行锁串行，只有第一次成功，
      第二次拿到锁时旅程已完成 → 409；
    - 先 commit 作答/错题/旅程状态，再 best-effort emit 学习事件；emit 失败只记
      warning，绝不回滚已经完成且已提交的真实作答。
    """
    # 行锁 + 强制刷新：并发重复提交/退出后的迟到请求都必须在锁内复核最新事实。
    journey = await _locked_owned_journey(db, journey_id, user.user_id)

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

    # 只有真实进行中的练习才可作答：退出/暂停/课堂阶段/已完成一律拒绝。
    if journey.status != STATUS_ACTIVE:
        raise _conflict(f"旅程已 {journey.status}，不能作答")
    if journey.milestone != MILESTONE_PRACTICING:
        raise _conflict("旅程当前阶段不可作答（需先完成课堂并生成变式）")

    variant = journey.variant if isinstance(journey.variant, dict) else None
    if not variant or not variant.get("question_text"):
        raise _conflict("尚未生成变式，无法作答")

    # 判答在锁内（复核之后）：保证“谁拿到锁谁判答”，并发不同 attempt 只有一次成功。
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
        # 并发重复提交（同 client_attempt_id）：以先落库的作答为准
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

    # 事件 emit 前缓存标量：rollback 会过期 ORM 对象，之后再访问 journey.id /
    # attempt.id 会触发异步懒加载并抛 MissingGreenlet（review-findings-2 #3）。
    journey_pk = journey.id
    attempt_pk = attempt.id
    user_pk = user.user_id
    event_kp_code = (variant.get("kp_codes") or [None])[0]

    # 先落库真实作答/错题/状态；事件是派生事实，失败不反噬主结果。
    await db.commit()

    # 学习事件（幂等键 journey:{id}:attempt:{attempt_id}）；best-effort。
    try:
        from app.butler.event_bus import get_event_bus

        await get_event_bus().emit(
            db,
            user_id=user_pk,
            event_type="quiz_judge",
            source_type="practice",
            source_id=str(attempt_pk),
            payload={
                "journey_id": str(journey_pk),
                "attempt_id": str(attempt_pk),
                "correct": verdict == "correct",
                "verdict": verdict,
                "score": score,
                "method": method,
                "kp_code": event_kp_code,
            },
            idempotency_key=f"journey:{journey_pk}:attempt:{attempt_pk}",
        )
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - 事件总线故障不得回滚真实判答
        # 只回滚本次事件写入的事务；作答已在上面 commit，不会被撤销。
        await db.rollback()
        logger.warning(
            "journey.attempt_event_failed",
            journey_id=str(journey_pk),
            error=str(exc)[:200],
        )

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

    # 引导阶段完成事实只认 TutorSession.status=completed（查库），
    # 不能把“有 tutor_session_id”当成已完成（review-findings #14）。
    tutor_session = None
    if journey.tutor_session_id is not None:
        tutor_session = (
            await db.execute(
                select(TutorSession).where(
                    TutorSession.id == journey.tutor_session_id,
                    TutorSession.user_id == journey.user_id,
                    TutorSession.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
    guided_done = tutor_session is not None and tutor_session.status == TUTOR_STATUS_COMPLETED
    tutor_plan = (
        tutor_session.plan
        if tutor_session is not None and isinstance(tutor_session.plan, dict)
        else {}
    )
    ta_state = tutor_plan.get("ta") if isinstance(tutor_plan.get("ta"), dict) else {}
    milestone_labels = [
        {
            "label": display_milestone_label(item.get("label"), f"第{index + 1}步"),
            "status": str(item.get("status") or "open"),
        }
        for index, item in enumerate(ta_state.get("milestones") or [])
        if isinstance(item, dict)
    ]
    knowledge_points = [
        str(item.get("kp_name") or item.get("kp_code") or "")
        for item in ((tutor_plan.get("knowledge_pack") or {}).get("kg_path") or [])[:6]
        if isinstance(item, dict) and (item.get("kp_name") or item.get("kp_code"))
    ]
    question_summary = {
        "problem_text": str(journey.problem_text or "")[:1200],
        "method": str(ta_state.get("active_method") or ""),
        "milestones": milestone_labels,
        # 只有真正 completed 才回放最终答案；revealed 只说明看过答案，不能冒充满分。
        "final_answer": str(tutor_plan.get("final_answer") or "") if guided_done else "",
        "knowledge_points": list(dict.fromkeys(knowledge_points)),
    }

    attempt = journey.attempt if isinstance(journey.attempt, dict) else None
    stages = [
        {
            "stage": "guided",
            "label": "引导解题",
            "done": guided_done,
            "at": _iso(tutor_session.completed_at) if guided_done else None,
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
        "question_summary": question_summary,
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
