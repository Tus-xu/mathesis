"""V4 诊断路由引擎测试（student-guided-solving-v4 DESIGN §5 / B12）

覆盖：
1. 决策表 T0-T18 逐条：bypass 出口优先于求助诊断（T0b 抢点协调）；
   T5 首错无条件命中（概念性首错必引导、永不落 T18）；T6 stall_count≥2 触发溯源
   （**partial 也计无效轮**：wrong→partial→partial 两轮即触发）；T4 首次求助先
   probe、help_count≥2 未命中 bypass 才 teach；T-DEMO 确认卡 + demo_retry 限 1 次
   （拒绝后再耗尽→T-DEMO2 强制出口，确认卡无无限循环）；T10 出口；T3b/c/d/e 收尾；
2. bkt_turn 数值断言（p_g 按形式校准 / fragile 判定 / 0.95 出口）；
3. R-judge 规则顺序（先于 R9/R10，符号判断步不被截胡）；
4. routing_state helper（stall/同形式连败/demo_deferral 计数）。
纯函数零 DB。
"""

from __future__ import annotations

import pytest

from app.skills.socratic_solver import interactions, policy, routing
from app.skills.socratic_solver.routing import (
    FORM_BASE_MS,
    FORM_BKT_GUESS,
    P_KNOWN_EXIT,
    RoutingInputs,
    bkt_turn,
    bump_demo_deferral,
    ensure_routing_state,
    init_step_node,
    record_stall,
    route_turn,
)


def _inputs(**kw) -> RoutingInputs:
    kw.setdefault("verdict", "wrong")
    kw.setdefault("form", "cloze")
    kw.setdefault("p_known", 0.3)
    kw.setdefault("stall_count", 1)
    return RoutingInputs(**kw)


# ========== 1. 决策表 T0-T18 ==========


class TestDecisionTable:
    def test_t0b_bypass_exit_precedes_help_diagnosis(self):
        """T0b：bypass 命中（求助 ≥2 无 correct）→ 出口优先于 T4 求助诊断（G6 抢点协调）"""
        d = route_turn(
            _inputs(
                verdict="wrong",
                help_signal=True,
                help_count=2,
                bypass_detected=True,
                stall_count=3,
            )
        )
        assert d.action == "exit_offer" and d.reason_code == "rt_bypass_exit"

    def test_t0b_bypass_precedes_gap_detour(self):
        d = route_turn(
            _inputs(verdict="partial", bypass_detected=True, stall_count=5, detour_available=True)
        )
        assert d.reason_code == "rt_bypass_exit", "bypass 出口先于 T6 溯源"

    def test_t4_first_help_probe_not_teach(self):
        """T4：首次求助（help_count==1）→ 先探测不放水（probe）"""
        d = route_turn(_inputs(verdict="wrong", help_signal=True, help_count=1, stall_count=1))
        assert d.action == "probe" and d.reason_code == "rt_help_detour"

    def test_t4_second_help_no_bypass_teach(self):
        """T4：help_count≥2 且未命中 bypass（有真实进展）→ 直接 teach"""
        d = route_turn(
            _inputs(
                verdict="wrong",
                help_signal=True,
                help_count=2,
                bypass_detected=False,
                stall_count=1,
            )
        )
        assert d.action == "teach" and d.reason_code == "rt_help_detour"

    def test_t5_first_fail_unconditional_guide_never_t18(self):
        """T5：首错（stall==1）无条件命中必引导——概念性首错换认知动作形式，永不落 T18"""
        d = route_turn(
            _inputs(verdict="wrong", misconception="concept", stall_count=1, form="cloze")
        )
        assert d.reason_code == "rt_first_fail_guide" and d.hint_level == 1
        assert d.form and d.form != "free_text", "概念性首错换认知动作形式（非文本框）"
        # slip（calculation/None）→ 同形式重试 + L1
        d2 = route_turn(
            _inputs(verdict="wrong", misconception="calculation", stall_count=1, form="cloze")
        )
        assert d2.form == "cloze" and d2.hint_level == 1
        d3 = route_turn(_inputs(verdict="wrong", misconception=None, stall_count=1, form="cloze"))
        assert d3.form == "cloze" and d3.hint_level == 1

    def test_t5_partial_counts_as_stall(self):
        """T5 口径：partial 也计无效轮（wrong→partial→partial 第 3 轮 stall=3）"""
        plan: dict = {"steps": [{"assertion": "x", "reason": "y"}]}
        init_step_node(plan, 1, 0.3)
        assert record_stall(plan, 1, "wrong", form="cloze") == 1
        assert record_stall(plan, 1, "partial", form="cloze") == 2
        assert record_stall(plan, 1, "partial", form="cloze") == 3
        d = route_turn(_inputs(verdict="partial", stall_count=2, detour_available=True))
        assert d.reason_code == "rt_gap_detour", "wrong→partial→partial 两轮即触发溯源"

    def test_t6_gap_detour_at_stall_two(self):
        d = route_turn(
            _inputs(verdict="wrong", stall_count=2, detour_available=True, detour_done=False)
        )
        assert d.action == "probe" and d.reason_code == "rt_gap_detour"
        assert d.form in ("binary", "numline"), "T6 探测形式为判断类"

    def test_t6_not_when_detour_done(self):
        d = route_turn(
            _inputs(verdict="wrong", stall_count=3, detour_available=True, detour_done=True)
        )
        assert d.reason_code != "rt_gap_detour", "本步已做过 detour 不再触发溯源"

    def test_t7_recard_when_detour_unavailable(self):
        d = route_turn(
            _inputs(
                verdict="wrong",
                stall_count=3,
                detour_available=False,
                form="binary",
                same_form_fail_streak=1,
                ladder=1,
            )
        )
        assert d.reason_code == "rt_recard" and d.form == "sequence", "换表征轮换 binary→sequence"

    def test_t8_ladder_up_on_same_form_streak(self):
        d = route_turn(
            _inputs(
                verdict="wrong",
                stall_count=3,
                detour_done=True,
                detour_available=True,
                same_form_fail_streak=2,
                ladder=1,
                form="cloze",
            )
        )
        assert d.reason_code == "rt_ladder_up" and d.ladder == 2

    def test_t9_twin_at_ladder_max(self):
        d = route_turn(
            _inputs(
                verdict="wrong",
                stall_count=3,
                detour_done=True,
                detour_available=True,
                same_form_fail_streak=2,
                ladder=3,
                form="cloze",
            )
        )
        assert d.reason_code == "rt_twin", "ladder≥3 ∧ 同形式连败≥2 → L4 换数孪生"

    def test_t6_precedes_budget_line(self):
        """RC2 回归锚：回合预算耗尽不短路 stall 补救线——预算耗尽 ∧ stall≥2 ∧
        detour 尚可用（G9 名额独立于回合预算）→ 先溯源补课（DESIGN §5.3 表序
        T6 先于 T-DEMO；rt_demo_confirm 短路 T6 即本回归的故障形态）"""
        d = route_turn(
            _inputs(
                verdict="wrong",
                stall_count=12,
                budget_used=True,
                detour_available=True,
                detour_done=False,
            )
        )
        assert d.reason_code == "rt_gap_detour", "预算线不得短路 T6 溯源补救"

    def test_t_demo_confirm_first_exhaustion(self):
        d = route_turn(
            _inputs(
                verdict="wrong",
                stall_count=3,
                budget_used=True,
                demo_issued=False,
                demo_deferrals=0,
                detour_done=True,
                same_form_fail_streak=0,
            )
        )
        assert d.action == "demo_confirm" and d.reason_code == "rt_demo_confirm"

    def test_t_demo_retry_limited_then_forced_exit(self):
        """T-DEMO 有限拒绝：拒绝后再耗尽 → T-DEMO2 强制出口（确认卡无无限循环）"""
        d = route_turn(
            _inputs(
                verdict="wrong",
                stall_count=3,
                budget_used=True,
                demo_issued=False,
                demo_deferrals=1,
                detour_done=True,
                same_form_fail_streak=0,
            )
        )
        assert d.action == "exit_offer" and d.reason_code == "rt_demo_declined_exit"

    def test_t10_exit_after_demo_issued(self):
        d = route_turn(
            _inputs(
                verdict="wrong",
                stall_count=3,
                budget_used=True,
                demo_issued=True,
                detour_done=True,
                same_form_fail_streak=0,
            )
        )
        assert d.action == "exit_offer" and d.reason_code == "rt_exit_offer"

    def test_budget_safety_net_for_unknown_verdict(self):
        """RC2 安全网：未知/空 verdict + 预算耗尽 → 也必须有 demo/exit 确认归宿"""
        d = route_turn(_inputs(verdict="", budget_used=True))
        assert d.action == "demo_confirm" and d.reason_code == "rt_demo_confirm"

    def test_t1_mastered_exit_threshold(self):
        d = route_turn(_inputs(verdict="correct", p_known=P_KNOWN_EXIT, fragile=False))
        assert d.reason_code == "rt_mastered_exit"
        d2 = route_turn(_inputs(verdict="correct", p_known=0.94, fragile=False))
        assert d2.reason_code == "rt_confirm"

    def test_t2_fragile_pass(self):
        d = route_turn(_inputs(verdict="correct", p_known=0.8, fragile=True))
        assert d.reason_code == "rt_fragile_pass", "慢而对：推进但 fragile 标记回流"

    def test_t3b_misconception_recheck(self):
        d = route_turn(_inputs(verdict="misconception_recheck"))
        assert d.reason_code == "rt_misconception_recheck" and d.form in (
            "binary",
            "triage",
            "selfex",
            "errorhunt",
            "choice",
        )

    def test_t3c_t3d_t3e_nudge_rounds(self):
        assert route_turn(_inputs(verdict="clarify")).reason_code == "rt_clarify_nudge"
        assert route_turn(_inputs(verdict="off_topic")).reason_code == "rt_offtopic_nudge"
        assert (
            route_turn(_inputs(verdict="detour_clarify")).reason_code == "rt_detour_clarify_nudge"
        )

    def test_t11_t17_detour_segments(self):
        assert route_turn(_inputs(verdict="probe_pass")).reason_code == "rt_probe_pass"
        assert route_turn(_inputs(verdict="probe_fail")).reason_code == "rt_teach"
        assert route_turn(_inputs(verdict="teach_done")).reason_code == "rt_check"
        assert route_turn(_inputs(verdict="check_pass")).reason_code == "rt_transfer"
        assert (
            route_turn(_inputs(verdict="check_fail_first", form="cloze")).reason_code
            == "rt_check_retry"
        )
        assert (
            route_turn(_inputs(verdict="check_fail_first", form="cloze")).form == "binary"
        ), "FEEDBACK_CYCLE cloze→binary"
        d16 = route_turn(_inputs(verdict="check_fail_repeat", attempt_no=1))
        assert d16.reason_code == "rt_check_fail" and d16.action == "ladder_up"
        dfail = route_turn(_inputs(verdict="check_fail_repeat", attempt_no=2))
        assert dfail.action == "bridge", "attempt_no≥2 → failed→bridge（KEEP）"
        assert route_turn(_inputs(verdict="transfer_pass")).reason_code == "rt_bridge"
        assert (
            route_turn(_inputs(verdict="transfer_fail")).reason_code == "rt_bridge"
        ), "迁移失败直接 bridge（防双门卡死，如实声明）"


# ========== 2. bkt_turn 数值断言 ==========


class TestBktTurn:
    def test_correct_update_with_form_calibrated_guess(self):
        from app.services.bkt import bkt_update

        plan: dict = {}
        p_after, fragile = bkt_turn(
            plan, step_no=1, verdict="correct", form="binary", spent_ms=1000, edit_count=0
        )
        expect = bkt_update(
            0.3,
            True,
            params=__import__("app.services.bkt", fromlist=["BKTParams"]).BKTParams(
                p_g=FORM_BKT_GUESS["binary"]
            ),
        )
        assert abs(p_after - expect) < 1e-9, "p_g 按形式校准（binary 0.35）"
        assert fragile is False

    def test_wrong_update_never_fragile(self):
        plan: dict = {}
        p_after, fragile = bkt_turn(
            plan, step_no=1, verdict="wrong", form="cloze", spent_ms=99_999, edit_count=9
        )
        assert p_after < 0.3, "答错后验下降"
        assert fragile is False

    def test_slow_but_correct_marks_fragile(self):
        plan: dict = {}
        base = FORM_BASE_MS["binary"]
        _, fragile = bkt_turn(
            plan,
            step_no=1,
            verdict="correct",
            form="binary",
            spent_ms=int(base * 2.1),
            edit_count=0,
        )
        assert fragile is True, "spent_ms > 2×基准 → 脆弱"
        plan2: dict = {}
        _, fragile2 = bkt_turn(
            plan2, step_no=1, verdict="correct", form="binary", spent_ms=1000, edit_count=2
        )
        assert fragile2 is True, "edit_count≥2 → 脆弱"
        node = ensure_routing_state(plan2)["s1"]
        assert node["fragile"] is True, "脆弱标记落 routing_state"

    def test_skip_counts_as_not_correct(self):
        plan: dict = {}
        p_ok, _ = bkt_turn(plan, step_no=1, verdict="correct", form="binary", spent_ms=100)
        plan2: dict = {}
        p_skip, _ = bkt_turn(plan2, step_no=1, verdict="skipped", form="binary", spent_ms=100)
        assert p_skip < p_ok, "跳过按未掌握口径更新"


# ========== 3. R-judge 规则顺序（先于 R15/R16/R9/R10） ==========


class TestRJudgeOrder:
    def test_sign_judgment_beats_algebra_assemble(self):
        """「取正取负」步 is_algebraic 也会命中 R9——R-judge 必须先命中 → binary"""
        d = interactions.choose_form(
            phase="guiding",
            move="elicit",
            tier=1,
            traits={"is_sign_judgment": True, "is_algebraic": True, "has_figure": False},
        )
        assert d.form == interactions.FORM_BINARY and "[R-judge]" in d.reason

    def test_sign_judgment_beats_figure_annotate(self):
        d = interactions.choose_form(
            phase="guiding",
            move="elicit",
            tier=1,
            traits={"is_sign_judgment": True, "has_figure": True},
        )
        assert d.form == interactions.FORM_BINARY, "R-judge 先于 R10"

    def test_interval_semantics_numline(self):
        d = interactions.choose_form(
            phase="guiding",
            move="elicit",
            tier=1,
            traits={"is_sign_judgment": True, "has_interval_semantics": True},
        )
        assert d.form == interactions.FORM_NUMLINE, "断言含区间语义 → numline(mode=sign)"

    def test_probe_cause_move_also_judged(self):
        d = interactions.choose_form(
            phase="guiding", move="probe_cause", tier=1, traits={"is_sign_judgment": True}
        )
        assert d.form == interactions.FORM_BINARY

    def test_sign_judgment_beats_r15_errorhunt_script(self):
        """RC3 回归锚：wrong+假设卡死的符号判断步曾被 R15 误概念剧本抢走
        （guiding×counter_example→errorhunt[R15]）——R-judge 置于 R15 之前，
        判断时刻必 binary/numline，误概念剧本让位"""
        d = interactions.choose_form(
            phase="guiding",
            move="probe_cause",
            tier=1,
            traits={"is_sign_judgment": True, "is_algebraic": True},
            last_perf={"verdict": "wrong", "hypothesis_stuck": True, "misconception": "concept"},
        )
        assert d.form in interactions.JUDGE_FORMS, "R15 不得抢走符号判断步（RC3）"
        assert "[R-judge]" in d.reason

    def test_r15_still_reaches_for_non_sign_steps(self):
        """R15 让位而非废除：非符号判断步的误概念剧本仍命中 errorhunt"""
        d = interactions.choose_form(
            phase="guiding",
            move="counter_example",
            tier=1,
            traits={"is_sign_judgment": False, "is_algebraic": True},
            last_perf={"verdict": "wrong", "hypothesis_stuck": True, "misconception": "concept"},
        )
        assert d.form == interactions.FORM_ERRORHUNT and "[R15]" in d.reason


# ========== 4. routing_state helper ==========


class TestRoutingStateHelpers:
    def test_record_stall_resets_on_correct(self):
        plan: dict = {"steps": [{}]}
        init_step_node(plan, 1, None)
        record_stall(plan, 1, "wrong", form="binary")
        record_stall(plan, 1, "partial", form="binary")
        node = routing.step_node(plan, 1)
        assert node["stall_count"] == 2 and node["form_fail_streak"] == 2
        assert record_stall(plan, 1, "correct", form="binary") == 0
        node = routing.step_node(plan, 1)
        assert node["stall_count"] == 0 and node["form_fail_streak"] == 0

    def test_same_form_streak_resets_on_form_switch(self):
        plan: dict = {"steps": [{}]}
        init_step_node(plan, 1, None)
        record_stall(plan, 1, "wrong", form="cloze")
        record_stall(plan, 1, "wrong", form="cloze")
        assert routing.step_node(plan, 1)["form_fail_streak"] == 2
        record_stall(plan, 1, "wrong", form="binary")
        assert routing.step_node(plan, 1)["form_fail_streak"] == 1, "换形式连败重置"

    def test_demo_deferral_bump(self):
        plan: dict = {"steps": [{}]}
        assert bump_demo_deferral(plan, 1) == 1
        assert bump_demo_deferral(plan, 1) == 2
        assert plan["steps"][0]["demo_deferrals"] == 2

    def test_init_step_node_uses_snapshot_prior(self):
        plan: dict = {"tier_snapshot": {"mastery": 0.62}, "steps": [{}]}
        node = init_step_node(plan, 1, 0.62)
        assert node["p_known"] == 0.62
        plan2: dict = {"steps": [{}]}
        node2 = init_step_node(plan2, 1, None)
        assert node2["p_known"] == routing.DEFAULT_PRIOR

    def test_tier_of_fragile_hit_caps_at_developing(self):
        snap = {"mastery": 0.92, "fragile_hit": True}
        assert policy.tier_of(snap) == policy.TIER_DEVELOPING, "fragile 封顶不升 proficient"
        assert policy.tier_of({"mastery": 0.92}) == policy.TIER_PROFICIENT

    def test_gap_wrong_count_is_two(self):
        assert (
            policy.GAP_WRONG_COUNT == 2
        ), "V4：受挫门控 wrong 累计 3→2（路由阈值另用 stall_count）"


# ========== 5. ensure_state V4 新键幂等 ==========


class TestEnsureStateV4:
    def test_ensure_state_new_keys(self):
        plan: dict = {
            "steps": [{"assertion": "x"}],
            "detours": [{"detour_id": "d1", "status": "active"}],
        }
        policy.ensure_state(plan)
        assert plan["routing_state"] == {}
        assert plan["steps"][0]["stall_count"] == 0
        assert plan["steps"][0]["demo_deferrals"] == 0
        assert plan["detours"][0]["stage"] == "checking", "旧 detour 缺省 = 检验段"
        assert plan["detours"][0]["check_rounds"] == 0

    def test_ensure_state_idempotent(self):
        plan: dict = {"steps": [{"stall_count": 3}]}
        policy.ensure_state(plan)
        policy.ensure_state(plan)
        assert plan["steps"][0]["stall_count"] == 3, "幂等不覆盖既有值"


@pytest.mark.parametrize("form,base", [("binary", 8000), ("cloze", 20000), ("expr_input", 40000)])
def test_form_base_ms_table(form, base):
    assert FORM_BASE_MS[form] == base
