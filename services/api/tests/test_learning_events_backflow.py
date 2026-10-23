"""学习事件回流（迭代21 · 学情数据轨）

覆盖（方案 testPlan · 回流测试 + D 数据服务）：
1. POST /student/error-records/{id}/review（remembered/forgotten/毕业档）→
   learning_events 新增 error_reviewed 行，payload 与 estimate_stability 现算一致，
   error_records 的 FSRS 缓存列随动作更新；
2. POST /student/practice/submit 逐题判分 → 每判一题 learning_events 新增
   quiz_judge 行（幂等键 submission_id:item_no），同键重放不重复落库；
   mastery_records / mastery_snapshots 行随判分同步更新。

说明：直接调用路由函数（user={"sub": ...} + 真实会话），沿用
test_butler_ledger.py 的 DB 级测试模式；不执行 BackgroundTasks（无外部 LLM 调用）。
测试数据用 TST 前缀命名空间，由 conftest._cleanup_pb_test_data 兜底清理。
"""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select

from app.gateway.student_router import (
    ErrorReviewRequest,
    PracticeSubmitRequest,
    complete_error_review,
    practice_submit,
)
from app.models.coursework import ErrorRecord, MasteryRecord
from app.models.database import async_session_factory
from app.models.knowledge_point import KnowledgePoint
from app.models.learning_event import LearningEvent
from app.models.mastery_snapshot import MasterySnapshot
from app.models.user import User
from app.services import fsrs


async def _make_user(s) -> uuid.UUID:
    u = User(phone=f"13{uuid.uuid4().int % 100000000:08d}", nickname="backflow-test")
    s.add(u)
    await s.flush()
    return u.id


def _user_dict(uid: uuid.UUID) -> dict:
    return {"sub": str(uid)}


# ==================== E-1：复习完成 → error_reviewed ====================


async def test_review_remembered_emits_error_reviewed():
    """复习成功推进 → learning_events.error_reviewed 落行，payload.stability=现算 S。"""
    async with async_session_factory() as s:
        uid = await _make_user(s)
        rec = ErrorRecord(
            user_id=uid,
            question_text="求 f(x)=x^2 的导数",
            answer_text="2x",
            source_channel="manual_photo",
            kp_code="TSTLEDRN-01",
            review_count=0,
            wrong_count=1,
            next_review_at=datetime.now(UTC) + timedelta(days=1),
        )
        s.add(rec)
        await s.commit()

        resp = await complete_error_review(
            rec.id, ErrorReviewRequest(result="remembered"), _user_dict(uid), s
        )
        assert resp["code"] == 0
        assert resp["data"]["review_count"] == 1
        assert resp["data"]["graduated"] is False

        ev = (
            await s.execute(
                select(LearningEvent).where(
                    LearningEvent.user_id == uid,
                    LearningEvent.event_type == "error_reviewed",
                )
            )
        ).scalar_one()
        assert ev.source_type == "review"
        assert ev.source_id == str(rec.id)
        assert ev.payload["record_id"] == str(rec.id)
        assert ev.payload["result"] == "remembered"
        assert ev.payload["kp_code"] == "TSTLEDRN-01"
        assert ev.payload["review_count"] == 1
        assert ev.payload["graduated"] is False
        assert ev.payload["stability"] == fsrs.estimate_stability(1, 1)

        # FSRS 状态随动作真实更新（error_records 缓存列回填）
        fresh = await s.get(ErrorRecord, rec.id)
        assert int(fresh.review_count) == 1
        assert float(fresh.fsrs_stability) == fsrs.estimate_stability(1, 1)


async def test_review_forgotten_resets_and_penalizes_stability():
    """result=forgotten → review_count 清零、wrong_count+1、S 按答错惩罚现算。"""
    async with async_session_factory() as s:
        uid = await _make_user(s)
        rec = ErrorRecord(
            user_id=uid,
            question_text="椭圆焦点距计算",
            answer_text="c=3",
            source_channel="auto_judge",
            kp_code="TSTLEELL-02",
            review_count=2,
            wrong_count=1,
        )
        s.add(rec)
        await s.commit()

        resp = await complete_error_review(
            rec.id, ErrorReviewRequest(result="forgotten"), _user_dict(uid), s
        )
        assert resp["code"] == 0

        ev = (
            await s.execute(
                select(LearningEvent).where(
                    LearningEvent.user_id == uid,
                    LearningEvent.event_type == "error_reviewed",
                )
            )
        ).scalar_one()
        assert ev.payload["result"] == "forgotten"
        assert ev.payload["review_count"] == 0
        # forgotten：wrong_count 1→2，estimate_stability(0, 2)=0.4*0.85=0.34
        assert ev.payload["stability"] == fsrs.estimate_stability(0, 2)
        fresh = await s.get(ErrorRecord, rec.id)
        assert int(fresh.wrong_count) == 2
        assert int(fresh.review_count) == 0


async def test_review_graduated_marks_payload():
    """走完 1/3/7/15 全部档位（review_count 3→4）→ graduated=True 入事件。"""
    async with async_session_factory() as s:
        uid = await _make_user(s)
        rec = ErrorRecord(
            user_id=uid,
            question_text="数列极限",
            answer_text="0",
            source_channel="auto_judge",
            kp_code="TSTLELIM-03",
            review_count=3,
            wrong_count=1,
        )
        s.add(rec)
        await s.commit()

        resp = await complete_error_review(
            rec.id, ErrorReviewRequest(result="remembered"), _user_dict(uid), s
        )
        assert resp["code"] == 0
        assert resp["data"]["graduated"] is True
        assert resp["data"]["next_review_at"] is None

        ev = (
            await s.execute(
                select(LearningEvent).where(
                    LearningEvent.user_id == uid,
                    LearningEvent.event_type == "error_reviewed",
                )
            )
        ).scalar_one()
        assert ev.payload["graduated"] is True
        assert ev.payload["review_count"] == 4


# ==================== E-2：刷题判分 → 逐题 quiz_judge ====================


async def test_practice_submit_emits_quiz_judge_per_item_with_idempotency():
    """3 题判分 → 3 行 quiz_judge（幂等键 submission_id:item_no）；同键重放不重复落库；
    mastery_records / mastery_snapshots 同步更新。"""
    async with async_session_factory() as s:
        uid = await _make_user(s)
        kp = KnowledgePoint(code=f"TSTLEBKT-{uuid.uuid4().hex[:6]}", name="回流测试知识点")
        s.add(kp)
        await s.flush()

        def _item(no: int, answer: str) -> dict:
            return {
                "item_no": no,
                "q_type": "choice",
                "answer_text": answer,
                "expected_answer": "A",
                "question_text": f"第{no}题：1+1=?",
                "kp_code": kp.code,
            }

        req = PracticeSubmitRequest(
            items=[_item(1, "A"), _item(2, "B"), _item(3, "A")],
            client_submit_id=f"c-{uuid.uuid4().hex[:12]}",
        )
        resp = await practice_submit(req, BackgroundTasks(), _user_dict(uid), s)
        assert resp["code"] == 0
        sid = resp["data"]["submission_id"]

        rows = (
            (
                await s.execute(
                    select(LearningEvent).where(
                        LearningEvent.user_id == uid,
                        LearningEvent.event_type == "quiz_judge",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 3
        assert {r.idempotency_key for r in rows} == {f"{sid}:{n}:quiz_judge" for n in (1, 2, 3)}
        assert all(r.source_type == "practice" and r.source_id == sid for r in rows)
        by_no = {r.payload["item_no"]: r for r in rows}
        assert by_no[1].payload["correct"] is True
        assert by_no[2].payload["correct"] is False
        assert by_no[3].payload["correct"] is True
        assert by_no[1].payload["score"] == resp["data"]["results"][0]["score"]
        assert by_no[2].payload["kp_code"] == kp.code

        # 同 submission 重放（同幂等键再 emit）→ 不重复落库（learning_events 幂等列天然防重放）
        from app.butler.event_bus import get_event_bus

        bus = get_event_bus()
        for n in (1, 2, 3):
            await bus.emit(
                s,
                user_id=uid,
                event_type="quiz_judge",
                source_type="practice",
                source_id=sid,
                payload=by_no[n].payload,
                idempotency_key=f"{sid}:{n}:quiz_judge",
            )
        await s.commit()
        rows_after = (
            (
                await s.execute(
                    select(LearningEvent).where(
                        LearningEvent.user_id == uid,
                        LearningEvent.event_type == "quiz_judge",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows_after) == 3

        # mastery_records / mastery_snapshots 随判分真实更新（2 对 1 错）
        mr = (
            await s.execute(select(MasteryRecord).where(MasteryRecord.user_id == uid))
        ).scalar_one()
        assert int(mr.practice_count) == 3
        assert int(mr.correct_count) == 2
        snap = (
            await s.execute(
                select(MasterySnapshot).where(
                    MasterySnapshot.user_id == uid,
                    MasterySnapshot.kp_code == kp.code,
                    MasterySnapshot.date == date.today(),
                )
            )
        ).scalar_one()
        assert abs(float(snap.mastery) - float(mr.mastery)) < 1e-6


# ==================== D：FSRS 保持率曲线构建器 ====================


async def _mk_error(s, uid, *, review_count, wrong_count, age_days, kp_code):
    rec = ErrorRecord(
        user_id=uid,
        question_text=f"测试错题-{kp_code}-{'x' * (review_count * 7 + 5)}",
        answer_text="ans",
        source_channel="auto_judge",
        kp_code=kp_code,
        review_count=review_count,
        wrong_count=wrong_count,
        updated_at=datetime.now(UTC) - timedelta(days=age_days),
    )
    s.add(rec)
    return rec
