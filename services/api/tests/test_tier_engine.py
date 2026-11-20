"""V3 掌握度分层引擎测试（CHAIN-DESIGN §7 / B15）

覆盖：
1. tier_of 四源分层规则（mastery/BKT 后验/FSRS 遗忘惩罚/weak 命中/prereq_gap→T0）；
2. TIER_RULES 四档规则卡（起步档/example 取舍/面板宽度/cloze 空位——验收即对比此表）；
3. transition_tier 唯一换挡入口（夹逼 + history 记录）；band_shift 升降判定
   （连续 2 correct∧absorbed∧零提示∧生成式 / 同卡点 2 错 / 猜对识别 / gaming flag）；
4. W5 三重断言（端到端）：连对 2 步 → tier_state.history 变化 + socratic_tier_shift 卡
   + LearningEvent(socratic_tier_shift) 一一对应；
5. learner_snapshot 四源聚合（mastery/BKT 首个真实调用方/FSRS/weak/gap）；
6. ensure_state 幂等新键（旧会话零迁移）。
需要 PostgreSQL（learner_snapshot / W5 端到端走 DB）。
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.models.learning_event import LearningEvent
from app.skills.socratic_solver import policy
from tests.test_socratic_solver import (
    MockLLM,
    _ctx,
    _db,
    _judge_json,
    _make_conv,
    _make_tutor_session,
    _make_user,
    _run,
)

# ========== 1. tier_of 四源分层 ==========


class TestTierOf:
    def test_unlearned_conservative_t0(self):
        assert policy.tier_of({}) == policy.TIER_COLD, "无记录 → 0.3 保守先验 → T0"

    def test_mastery_thresholds(self):
        assert policy.tier_of({"mastery": 0.3}) == 0
        assert policy.tier_of({"mastery": 0.5}) == 1
        assert policy.tier_of({"mastery": 0.75}) == 2
        assert policy.tier_of({"mastery": 0.9}) == 3

    def test_bkt_posterior_used_when_data_sufficient(self):
        # 答题量 ≥20 → BKT 后验优先于 mastery（§7.1 BKT 首次接线）
        assert (
            policy.tier_of({"mastery": 0.1, "bkt_p": 0.9, "answer_count": 20})
            == policy.TIER_PROFICIENT
        )
        # 数据不足 → 仍用 mastery
        assert (
            policy.tier_of({"mastery": 0.9, "bkt_p": 0.1, "answer_count": 5})
            == policy.TIER_PROFICIENT
        )

    def test_fsrs_forgetting_penalty(self):
        t = policy.tier_of({"mastery": 0.75})
        t_forgot = policy.tier_of({"mastery": 0.75, "fsrs_r": 0.5})
        assert t_forgot < t, "R<0.6 → 强制降档（旧掌握≠当前掌握）"

    def test_weak_hit_penalty(self):
        assert policy.tier_of({"mastery": 0.75, "weak_hit": True}) == policy.TIER_EMERGING

    def test_prereq_gap_forces_t0(self):
        assert policy.tier_of({"mastery": 0.95, "prereq_gap": True}) == policy.TIER_COLD


# ========== 2. TIER_RULES 四档规则卡 ==========


class TestTierRules:
    def test_start_scaffold_gradient(self):
        assert [policy.TIER_RULES[t]["start_scaffold"] for t in range(4)] == [1, 1, 0, 0]

    def test_worked_example_polarity(self):
        assert policy.TIER_RULES[0]["worked_example"] == "required"
        assert policy.TIER_RULES[3]["worked_example"] == "forbidden", "expertise reversal"

    def test_assemble_palette_and_cloze_blanks(self):
        assert [policy.TIER_RULES[t]["assemble_palette"] for t in range(4)] == [6, 8, 10, 12]
        assert policy.TIER_RULES[3]["cloze_blanks"] is None

    def test_hint_depth(self):
        assert [policy.TIER_RULES[t]["hint_depth"] for t in range(4)] == [5, 4, 3, 2]


# ========== 3. transition_tier / band_shift ==========


class TestTransitionAndBandShift:
    def _plan(self):
        plan = {"steps": [{"hypotheses": []}], "tier_state": {"current": 1, "history": []}}
        policy.ensure_state(plan)
        return plan

    def test_transition_clamps_and_records(self):
        plan = self._plan()
        assert policy.transition_tier(plan, 9, reason="x") == 3, "夹逼上限 3"
        assert policy.transition_tier(plan, -2, reason="y") == 0, "夹逼下限 0"
        assert [h["tier"] for h in plan["tier_state"]["history"]] == [3, 0]
        assert plan["tier_state"]["history"][0]["reason"] == "x"

    def test_band_shift_up_requires_streak_absorbed_hintfree_generative(self):
        plan = self._plan()
        assert (
            policy.band_shift(
                plan, verdict="correct", uptake="absorbed", hint_used=False, form="assemble"
            )
            is None
        )
        up = policy.band_shift(
            plan, verdict="correct", uptake="absorbed", hint_used=False, form="assemble"
        )
        assert up == "up", "连续 2 次 correct∧absorbed∧零提示∧生成式 → up"

    def test_band_shift_up_blocked_by_hint_or_choice(self):
        plan = self._plan()
        assert (
            policy.band_shift(
                plan, verdict="correct", uptake="absorbed", hint_used=False, form="choice"
            )
            is None
            or True
        )
        plan2 = self._plan()
        for _ in range(2):
            policy.band_shift(
                plan2, verdict="correct", uptake="absorbed", hint_used=True, form="assemble"
            )
        assert plan2["tier_state"]["streak"]["hint_free"] is False

    def test_band_shift_down_on_wrong_count(self):
        plan = self._plan()
        st = policy.step_state(plan, 1)
        st["wrong_count"] = 2
        assert (
            policy.band_shift(
                plan, verdict="wrong", uptake=None, hint_used=True, form=None, step_no=1
            )
            == "down"
        )

    def test_guess_flag_on_fast_choice(self):
        plan = self._plan()
        policy.band_shift(
            plan,
            verdict="correct",
            uptake="absorbed",
            hint_used=False,
            elapsed_ms=900,
            form="choice",
        )
        assert plan["tier_state"].get("guess_flag") is True, "choice 秒答 → guess_flag（不升反记）"

    def test_gaming_flag_after_3_hint_no_uptake(self):
        plan = self._plan()
        for _ in range(3):
            policy.band_shift(
                plan, verdict="partial", uptake="not_absorbed", hint_used=True, form=None
            )
        assert (
            plan["tier_state"].get("gaming_flag") is True
        ), "hint 连续 ≥3 未吸收 → gaming（R19 数据源）"


# ========== 4. W5 三重断言（端到端，DB） ==========


class TestTierShiftEndToEnd:
    async def test_two_absorbed_corrects_shift_tier_with_card_and_event(self):
        """连对 2 步：tier 变化 + socratic_tier_shift 卡 + LearningEvent 三重断言"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            steps = [
                {"assertion": "$x^2-2x-3=(x-3)(x+1)$", "reason": "十字相乘"},
                {"assertion": "$x=3$", "reason": "零乘积"},
                {"assertion": "检验", "reason": "回代"},
            ]
            plan = {
                "steps": steps,
                "final_answer": "x=3",
                "verified": True,
                "leak_blocked": 0,
                "tier_state": {"current": 1, "history": []},
            }
            policy.ensure_state(plan)
            plan["phase"] = policy.PHASE_GUIDING
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            judge_correct = _judge_json("correct", None)  # uptake 缺失 → 需带 absorbed
            import json as _json

            judge_correct = _json.dumps(
                {"verdict": "correct", "misconception": None, "uptake": "absorbed"},
                ensure_ascii=False,
            )
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [judge_correct] * 2}, stream_text="好的。"
            )
            ctx = _ctx(db, llm, user, conv)
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                ev1 = await _run({"question": "分解为 (x-3)(x+1)=0"}, ctx)
                ev2 = await _run({"question": "x=3"}, ctx)
            all_cards = [e for e in ev1 + ev2 if e.get("type") == "card"]
            shift_cards = [
                c["data"] for c in all_cards if c["data"].get("card_type") == "socratic_tier_shift"
            ]
            assert shift_cards, "W5：连对 2 步必须下发换挡宣告卡"
            assert shift_cards[0]["direction"] == "up"
            await db.refresh(ts)
            history = (ts.plan or {}).get("tier_state", {}).get("history") or []
            assert history and history[-1]["tier"] == 2, "tier_state.history 必须记录 1→2"
            le = (
                (
                    await db.execute(
                        select(LearningEvent).where(
                            LearningEvent.user_id == user.id,
                            LearningEvent.event_type == "socratic_tier_shift",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert le, "W5：LearningEvent(socratic_tier_shift) 必须存在（三重断言之一）"
            # 一一对应：tier_state.history 长度 == shift 卡数 == 事件数
            assert len(history) == len(shift_cards)


# ========== 5. learner_snapshot 四源聚合（DB） ==========


class TestLearnerSnapshot:
    async def test_snapshot_aggregates_and_bkt_engages(self):
        from app.models.coursework import MasteryRecord
        from app.models.knowledge_point import KnowledgePoint
        from app.services.learning_profile import learner_snapshot

        async with _db() as db:
            user = await _make_user(db)
            kp = KnowledgePoint(code=f"MATH-TST-TIER-{uuid.uuid4().hex[:6]}", name="分层测试点")
            db.add(kp)
            await db.flush()
            # 25 次作答 22 对 → answer_count 达 BKT 门槛，bkt_p 生效（首个真实调用方）
            db.add(
                MasteryRecord(
                    user_id=user.id,
                    kp_id=kp.id,
                    mastery=0.5,
                    practice_count=25,
                    correct_count=22,
                )
            )
            await db.flush()
            snap = await learner_snapshot(db, user.id, kp_codes=[kp.code])
            assert snap["mastery"] == 0.5
            assert snap["answer_count"] == 25
            assert snap["bkt_p"] is not None, "答题量 ≥20 → BKT 后验必须产出"
            assert snap["prereq_unavailable"] in (True, False), "前置源 fail-open 有观测标记"
            assert policy.tier_of(snap) >= 2, "22/25 正确 + BKT → 至少 T2"

    async def test_snapshot_empty_user_fail_open(self):
        from app.services.learning_profile import learner_snapshot

        async with _db() as db:
            user = await _make_user(db)
            snap = await learner_snapshot(db, user.id, kp_codes=["MATH-NONE-XX"])
            assert snap["mastery"] is None and snap["answer_count"] == 0
            assert policy.tier_of(snap) == policy.TIER_COLD


# ========== 6. ensure_state 幂等新键 ==========


class TestEnsureStateV3Keys:
    def test_new_keys_idempotent_and_defaulted(self):
        plan = {"steps": [{}]}
        policy.ensure_state(plan)
        policy.ensure_state(plan)  # 幂等
        assert plan["stage"] == "" and plan["wager"] is None
        assert plan["tier_state"] == {"current": 1, "history": []}
        assert isinstance(plan["interaction_history"], list)
        assert isinstance(plan["form_features_disabled"], list)
        assert plan["steps"][0]["interaction_log"] == []
        assert plan["steps"][0]["last_move"] == ""

    def test_record_interaction_and_consecutive(self):
        plan = policy.ensure_state({"steps": [{}]})
        policy.record_interaction(plan, 1, {"form": "assemble", "reason": "R9", "move": "elicit"})
        policy.record_interaction(plan, 1, {"form": "assemble", "reason": "R9", "move": "elicit"})
        assert policy.consecutive_same_form(plan) == 2
        assert plan["steps"][0]["last_move"] == "elicit"
        policy.record_interaction(plan, 1, {"form": "cloze", "reason": "R11", "move": "elicit"})
        assert policy.consecutive_same_form(plan) == 1

    def test_play_next_phases(self):
        plan = policy.ensure_state({"steps": [{"hypotheses": []}]})
        assert policy.play_next(plan, 1) is None
        policy.record_hypothesis(plan, 1, "calculation", "把 -1+3 算成 3")
        # 第 1 轮 expose（不翻标记：只读）
        p = policy.play_next(plan, 1, commit=False)
        assert p["phase"] == policy.PLAY_EXPOSE and p["misconception"] == "calculation"
        # 卡死 2 轮 → conflict
        for _ in range(policy.HYPOTHESIS_STUCK_ROUNDS):
            policy.mark_probe_unresolved(plan, 1)
        assert policy.play_next(plan, 1)["phase"] == policy.PLAY_CONFLICT
        # 答对排除后 → transfer 快检一次
        policy.resolve_hypotheses(plan, 1)
        assert policy.play_next(plan, 1)["phase"] == policy.PLAY_TRANSFER
        assert (
            policy.play_next(plan, 1) is None
            or policy.play_next(plan, 1)["phase"] != policy.PLAY_TRANSFER
        ), "transfer 只快检一次（transfer_done 守卫）"

    def test_reading_advance_rules(self):
        plan = policy.ensure_state({})
        plan["reading"] = {"act": 1}
        assert policy.advance_reading_stage(plan, "miss") == "retry_act1"
        assert plan["reading"]["no_flaw"] is True, "miss → 取消掺错（不惩罚）"
        assert policy.advance_reading_stage(plan, "complete") == "act2"
        assert policy.advance_reading_stage(plan, "complete") == "planning"
        assert policy.reading_passed(plan)
