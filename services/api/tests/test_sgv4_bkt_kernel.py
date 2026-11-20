"""V4 BKT 真内核接线测试（student-guided-solving-v4 DESIGN §5.4 / B7 / A10）

- should_use_bkt 未达标（practice_count<20）→ BKT-lite 内核（现状 KEEP）；
- 达标（≥20）→ 标准四参数 bkt_update 内核（pT 按证据权重缩放）；
- 会话内 bkt_turn（routing.py）在线更新与 record_step_outcome payload
  p_before/p_after/fragile 链（A10/A11 的数值面）。
"""

from __future__ import annotations

from app.services import bkt as bkt_svc
from app.skills.socratic_solver import policy, routing
from tests.test_socratic_solver import _db, _make_user


class TestUpdateMasteryKernel:
    async def test_below_threshold_bkt_lite(self):
        """未达标：内核 = BKT-lite（p+(1-p)*0.2w），与 V4 前行为逐位一致"""
        from app.gateway.student_router import _update_mastery
        from app.models.coursework import MasteryRecord

        async with _db() as db:
            user = await _make_user(db)
            kp_id = await self._kp_id(db, "MATH-SIM-QE-001")
            mr = MasteryRecord(user_id=user.id, kp_id=kp_id, mastery=0.5, practice_count=3)
            db.add(mr)
            await db.flush()
            ok = await _update_mastery(
                db, user.id, "MATH-SIM-QE-001", correct=True, hint_count=0, weight=1.0
            )
            assert ok is True
            await db.refresh(mr)
            expect = 0.5 + (1.0 - 0.5) * 0.2  # BKT-lite: p+(1-p)*0.2*1.0
            assert abs(float(mr.mastery) - expect) < 1e-6

    async def test_threshold_switches_to_bkt_kernel(self):
        """达标（practice_count≥20）：内核 = bkt_update（答错后验按 p_g=0.15 更新）"""
        from app.gateway.student_router import _update_mastery
        from app.models.coursework import MasteryRecord

        async with _db() as db:
            user = await _make_user(db)
            kp_id = await self._kp_id(db, "MATH-SIM-QE-001")
            mr = MasteryRecord(
                user_id=user.id, kp_id=kp_id, mastery=0.5, practice_count=bkt_svc.BKT_MIN_ANSWERS
            )
            db.add(mr)
            await db.flush()
            ok = await _update_mastery(
                db, user.id, "MATH-SIM-QE-001", correct=False, hint_count=0, weight=1.0
            )
            assert ok is True
            await db.refresh(mr)
            expect = bkt_svc.bkt_update(0.5, False)  # p_g=0.15 标准后验
            assert abs(float(mr.mastery) - expect) < 1e-6, "V4：数据达标走 bkt_update 内核"
            lite = 0.5 * 0.8
            assert abs(float(mr.mastery) - lite) > 1e-4, "与 BKT-lite 数值可区分（内核确实切换）"

    async def test_weight_scales_learning_transfer(self):
        """evidence_weight 缩放 pT（正确路径）：weight 越小增益越小（V3 §5.0 KEEP 语义）"""
        from app.gateway.student_router import _update_mastery
        from app.models.coursework import MasteryRecord

        async with _db() as db:
            user = await _make_user(db)
            kp_id = await self._kp_id(db, "MATH-SIM-QE-001")
            m1 = MasteryRecord(user_id=user.id, kp_id=kp_id, mastery=0.4, practice_count=25)
            db.add(m1)
            await db.flush()
            await _update_mastery(
                db, user.id, "MATH-SIM-QE-001", correct=True, hint_count=0, weight=0.3
            )
            await db.refresh(m1)
            expect = bkt_svc.bkt_update(0.4, True, evidence_weight=0.3)
            assert abs(float(m1.mastery) - expect) < 1e-6

    @staticmethod
    async def _kp_id(db, code: str):
        """取知识点 id；测试库缺该行时自建（CI 只有空 PG + MATH-PEP 白名单夹具）。"""
        from sqlalchemy import select

        from app.models.knowledge_point import KnowledgePoint

        row = (
            await db.execute(select(KnowledgePoint.id).where(KnowledgePoint.code == code))
        ).scalar_one_or_none()
        if row is None:
            kp = KnowledgePoint(code=code, name=code)
            db.add(kp)
            await db.flush()
            row = kp.id
        return row


class TestSessionBktAndPayloadChain:
    def test_bkt_turn_then_state_readable(self):
        """A10 会话面：bkt_turn 落 routing_state → record_step_outcome 可读 p_after/fragile"""
        plan: dict = {"steps": [{"kp_code": "MATH-SIM-QE-001", "scaffold_pos": 0}]}
        routing.init_step_node(plan, 1, 0.3)
        p_before = routing.step_node(plan, 1)["p_known"]
        p_after, fragile = routing.bkt_turn(
            plan, step_no=1, verdict="correct", form="binary", spent_ms=1000, edit_count=0
        )
        node = routing.step_node(plan, 1)
        assert node["p_known"] == p_after > p_before
        assert p_before > 0 and p_after <= 1.0

    def test_tier_refresh_consumes_fragile(self):
        """A11：learner_snapshot.fragile_hit → tier_of 封顶（_refresh_tier 消费链）"""
        assert policy.tier_of({"mastery": 0.9, "fragile_hit": True}) < policy.TIER_PROFICIENT
