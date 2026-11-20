"""V3 交互形式选择器与九形式判定器测试（CHAIN-DESIGN §4 决策表 / §5 形式库 / B15）

覆盖：
1. choose_form 决策表 R1-R21 逐条（规则号进 reason 断言——可回放验收面）；
2. 九形式确定性判定器各 ≥3 例（annotate F1 / triage 逐卡 / restate 预埋 /
   sequence 偏序前缀 / route 记录 / assemble 分叉 / cloze 逐空 / errorhunt 双判定 /
   selfex 查表）；
3. 选择题恰当边界（开场无 choice / wrong 后禁 choice / choice 永不连续 / 默认 free_text）；
4. strip_private 防作弊（`_` 答案键永不下发）。
纯函数零 DB。
"""

from __future__ import annotations

from app.skills.socratic_solver import ix_judge
from app.skills.socratic_solver.interactions import (
    FORM_ANNOTATE,
    FORM_ASSEMBLE,
    FORM_BINARY,
    FORM_CHOICE,
    FORM_CLOZE,
    FORM_ERRORHUNT,
    FORM_FREE_TEXT,
    FORM_RESTATE,
    FORM_ROUTE,
    FORM_SELFEX,
    FORM_SEQUENCE,
    FORM_TRIAGE,
    LEGAL_FORMS_BY_STAGE,
    choose_form,
)


def _cf(**kw):
    """choose_form 快捷构造（补默认值）"""
    kw.setdefault("phase", "guiding")
    kw.setdefault("stage", "")
    kw.setdefault("move", "elicit")
    kw.setdefault("tier", 1)
    return choose_form(**kw)


# ========== 1. 决策表 R1-R21 逐条 ==========


class TestDecisionTable:
    def test_r1_reading_with_figure_annotate(self):
        d = _cf(
            phase="opening",
            stage="reading",
            move="mark",
            traits={"has_figure": True},
        )
        assert d.form == FORM_ANNOTATE and d.params.get("mode") == "figure" and "[R1]" in d.reason

    def test_r2_reading_wordy_triage(self):
        d = _cf(
            phase="opening",
            stage="reading",
            move="mark",
            traits={"has_figure": False, "is_wordy": True},
        )
        assert d.form == FORM_TRIAGE and "[R2]" in d.reason
        assert d.params["distractors"] == 1  # T1 干扰 1 张

    def test_r2_triage_t0_pre_sorted_demo(self):
        d = _cf(
            phase="opening",
            stage="reading",
            move="mark",
            tier=0,
            traits={"is_wordy": True},
        )
        assert (
            d.form == FORM_TRIAGE and d.params.get("pre_sorted") == 1
        ), "T0 预放示范卡（fading 首段）"

    def test_r3_reading_short_tokens(self):
        d = _cf(
            phase="opening",
            stage="reading",
            move="mark",
            traits={"has_figure": False, "is_wordy": False},
        )
        assert d.form == FORM_ANNOTATE and d.params.get("mode") == "tokens" and "[R3]" in d.reason

    def test_r4_reading_second_act_restate(self):
        d = _cf(phase="opening", stage="reading", move="clarify")
        assert d.form == FORM_RESTATE and "[R4]" in d.reason

    def test_r5_reading_discriminate_selfex(self):
        d = _cf(phase="opening", stage="reading", move="discriminate")
        assert d.form == FORM_SELFEX and "[R5]" in d.reason and d.params["require_evidence"]

    def test_r6_planning_t0_demonstrate_cloze(self):
        d = _cf(
            phase="opening",
            stage="planning",
            move="demonstrate",
            tier=0,
        )
        assert (
            d.form == FORM_CLOZE and "[R6]" in d.reason and d.params.get("mode") == "worked_example"
        )

    def test_r7_planning_sequence_distractor_by_tier(self):
        d1 = _cf(phase="opening", stage="planning", move="sequence", tier=1)
        d2 = _cf(phase="opening", stage="planning", move="sequence", tier=2)
        assert d1.form == FORM_SEQUENCE and d1.params["distractors"] == 1
        assert d2.params["distractors"] == 2, "T2 干扰卡 +1"

    def test_r8_planning_commit_route(self):
        d = _cf(
            phase="opening",
            stage="planning",
            move="commit",
            tier=1,
            traits={"multi_solution": True},
        )
        assert d.form == FORM_ROUTE and "[R8]" in d.reason and d.params["require_reason"]
        # tier=T0 不押注（首见题型先看懂）
        d0 = _cf(
            phase="opening",
            stage="planning",
            move="commit",
            tier=0,
            traits={"multi_solution": True},
        )
        assert d0.form != FORM_ROUTE

    def test_r9_guiding_algebra_assemble_palette(self):
        for tier, expect in ((0, 6), (1, 8), (2, 10)):
            d = _cf(move="elicit", tier=tier, traits={"is_algebraic": True})
            assert (
                d.form == FORM_ASSEMBLE and d.params["palette_size"] == expect
            ), f"R9 T{tier} 面板={expect}"
        d3 = _cf(move="elicit", tier=3, traits={"is_algebraic": True})
        assert "[R9]" not in d3.reason, "R9：T3 不命中"
        assert d3.form != FORM_FREE_TEXT, "T3 卡壳不得撤架成自由文本（2026-10-28 修复）"

    def test_r10_guiding_figure_annotate(self):
        d = _cf(move="elicit", traits={"has_figure": True, "is_algebraic": False})
        assert d.form == FORM_ANNOTATE and "[R10]" in d.reason

    def test_r11_scaffold2_cloze_blanks_by_tier(self):
        d = _cf(scaffold_pos=2, tier=1, traits={})
        assert d.form == FORM_CLOZE and "[R11]" in d.reason and d.params["blanks"] == 3
        d3 = _cf(scaffold_pos=2, tier=3, traits={})
        assert d3.form != FORM_CLOZE, "T3 不用 cloze"
        # 2026-10-28：T3 但未答对 → 不撤架，仍给结构化形式（防卡壳学生输入税回流）
        assert d3.form != FORM_FREE_TEXT and "[R11]" not in d3.reason

    def test_r12_scaffold3_low_tier_imitate(self):
        d = _cf(scaffold_pos=3, tier=1, traits={})
        assert d.form == FORM_CLOZE and d.params.get("mode") == "imitate" and "[R12]" in d.reason

    def test_r13_scaffold3_t3_free_text(self):
        # 熟手撤架需本步刚做对且非求助（2026-10-28 修复）
        d = _cf(
            scaffold_pos=3,
            tier=3,
            traits={},
            last_perf={"verdict": "correct", "help_signal": False},
        )
        assert d.form == FORM_FREE_TEXT and "[R13]" in d.reason
        stuck = _cf(
            scaffold_pos=3,
            tier=3,
            traits={},
            last_perf={"verdict": "partial", "help_signal": True},
        )
        assert stuck.form != FORM_FREE_TEXT

    def test_r15_wrong_stuck_errorhunt_theater(self):
        d = _cf(
            move="elicit",
            traits={},
            last_perf={
                "verdict": "wrong",
                "hypothesis_stuck": True,
                "misconception": "calculation",
            },
        )
        assert (
            d.form == FORM_ERRORHUNT and d.params["mode"] == "teacher_stuck" and "[R15]" in d.reason
        )
        dc = _cf(
            move="elicit",
            traits={},
            last_perf={"verdict": "wrong", "hypothesis_stuck": True, "misconception": "concept"},
        )
        assert dc.params["mode"] == "conflict", "非计算类 stuck → 反例 conflict 幕"

    def test_r16_wrong_formula_low_tier_cloze(self):
        d = _cf(
            move="probe_cause",
            tier=1,
            traits={},
            last_perf={"verdict": "wrong", "misconception": "formula"},
        )
        assert d.form == FORM_CLOZE and "[R16]" in d.reason

    def test_r17_wrong_disallows_choice(self):
        for move in ("elicit", "probe_cause", "confirm"):
            d = _cf(move=move, traits={}, last_perf={"verdict": "wrong"})
            assert d.form != FORM_CHOICE, "R17：wrong 后任何形式不得为 choice"

    def test_r18_correct_generative_then_selfex(self):
        d = _cf(
            move="confirm",
            traits={},
            last_perf={"verdict": "correct", "form_used": "assemble"},
        )
        assert d.form == FORM_SELFEX and "[R18]" in d.reason, "答对必追问理由（防猜对即通过）"

    def test_r19_hint_twice_downgrade_form(self):
        d = _cf(
            move="hint_ladder",
            traits={"is_algebraic": True},
            last_perf={"hint_count": 2},
        )
        assert d.form == FORM_ASSEMBLE and "[R19]" in d.reason, "改形式不供提示（gaming 防御）"

    def test_r20_antifatigue_rotation(self):
        d = _cf(
            move="elicit",
            traits={},
            last_perf={"verdict": "partial", "form_used": "assemble", "consecutive_same_form": 2},
        )
        assert d.form != "assemble" and "[R20]" in d.reason

    def test_r20_choice_never_consecutive_and_never_in_opening(self):
        d = _cf(
            move="elicit",
            traits={"is_algebraic": False},
            last_perf={"verdict": "partial", "form_used": "choice", "consecutive_same_form": 1},
        )
        assert d.form != FORM_CHOICE, "choice 永不连续"
        assert FORM_CHOICE not in LEGAL_FORMS_BY_STAGE["reading"], "opening 无 choice（集合层）"

    def test_r21_default_never_choice_and_never_free_text(self):
        # V4（DESIGN §4.2 / B2）：R21 重写为 COGNITIVE_ACTION_MAP 认知动作映射决策——
        # free_text 不再是 T1/T2 的默认形式（仅 §3.3 四语境：R13/R14/R21 熟手撤架），
        # 无命中默认走构造链 cloze；永不默认 choice（R17/R21 双保证）。
        d = _cf(move="elicit", traits={})
        assert d.form == FORM_CLOZE and "[R21]" in d.reason, "V4 R21：构造链默认 cloze"
        assert d.form != FORM_CHOICE, "永不默认 choice"
        # T3 熟手撤架语义 KEEP，但需本步答对证据（2026-10-28 修复）
        dt3 = _cf(
            move="elicit", tier=3, traits={}, last_perf={"verdict": "correct", "help_signal": False}
        )
        assert dt3.form == FORM_FREE_TEXT and "[R21]" in dt3.reason
        dt3_stuck = _cf(
            move="probe_cause",
            tier=3,
            traits={"is_algebraic": True},
            last_perf={"verdict": "wrong", "help_signal": True},
        )
        assert dt3_stuck.form != FORM_FREE_TEXT
        # 判断时刻（is_sign_judgment）→ binary（R-二元必二元；R-judge 先于 R21 命中）
        dj = _cf(move="elicit", traits={"is_sign_judgment": True})
        assert dj.form == FORM_BINARY and "[R-judge]" in dj.reason

    def test_detour_forms_follow_tier(self):
        d0 = _cf(
            phase="detour", stage="detour", move="check", tier=0, traits={"is_algebraic": True}
        )
        assert d0.form in (FORM_CLOZE, FORM_ASSEMBLE)
        d2 = _cf(phase="detour", stage="detour", move="check", tier=2, traits={})
        assert d2.form == FORM_FREE_TEXT or d2.form in (FORM_CLOZE, FORM_ASSEMBLE)


# ========== 2. 九形式判定器（各 ≥3 例） ==========


class TestJudgesAnnotate:
    def _spec(self, targets):
        return {"mode": "tokens", "_targets": targets}

    def test_all_hit_correct(self):
        v = ix_judge.judge(
            "annotate", self._spec([[0, 2], [4, 6]]), {"selected_tokens": [[0, 2], [4, 6]]}
        )
        assert v["verdict"] == "correct" and v["uptake"] == "absorbed"

    def test_half_hit_partial(self):
        v = ix_judge.judge(
            "annotate", self._spec([[0, 2], [4, 6], [8, 9]]), {"selected_tokens": [[0, 2]]}
        )
        assert v["verdict"] == "partial" and v["form_detail"]["f1"] < 0.9

    def test_miss_wrong_reading(self):
        v = ix_judge.judge(
            "annotate", self._spec([[0, 2], [4, 6]]), {"selected_tokens": [[10, 12]]}
        )
        assert v["verdict"] == "wrong" and v["misconception"] == "reading"

    def test_figure_mode_region_recall(self):
        spec = {"mode": "figure", "_targets": [{"id": "r1"}, {"id": "r2"}]}
        ok = ix_judge.judge("annotate", spec, {"picked_regions": ["r1", "r2"]})
        half = ix_judge.judge("annotate", spec, {"picked_regions": ["r1"]})
        miss = ix_judge.judge("annotate", spec, {"picked_regions": ["r9"]})
        assert ok["verdict"] == "correct"
        assert half["verdict"] == "partial" and half["form_detail"]["missing_regions"] == ["r2"]
        assert miss["verdict"] == "wrong"


class TestJudgesTriage:
    SPEC = {
        "cards": [
            {"id": "c1", "text": "a=2"},
            {"id": "c2", "text": "b=√2"},
            {"id": "c3", "text": "求角 B"},
            {"id": "d1", "text": "图中阴影"},
        ],
        "_truth": {"c1": "已知", "c2": "已知", "c3": "要求", "d1": "无关"},
        "_distractors": ["d1"],
    }

    def test_all_correct(self):
        v = ix_judge.judge(
            "triage",
            self.SPEC,
            {"assignment": {"c1": "已知", "c2": "已知", "c3": "要求", "d1": "无关"}},
        )
        assert v["verdict"] == "correct" and v["uptake"] == "absorbed"

    def test_goal_wrong_is_wrong(self):
        v = ix_judge.judge(
            "triage",
            self.SPEC,
            {"assignment": {"c1": "已知", "c2": "已知", "c3": "已知", "d1": "无关"}},
        )
        assert v["verdict"] == "wrong" and v["misconception"] == "reading"
        assert "goal_wrong" in v["form_detail"] and v["form_detail"]["goal_wrong"] == ["c3"]

    def test_distractor_into_known_partial(self):
        v = ix_judge.judge(
            "triage",
            self.SPEC,
            {"assignment": {"c1": "已知", "c2": "已知", "c3": "要求", "d1": "已知"}},
        )
        assert v["verdict"] == "partial" and v["form_detail"]["distractor_as_known"] == ["d1"]


class TestJudgesRestate:
    SPEC = {"portrait": ["已知：A", "要求：B", "你想先动：C"], "_flaw_index": 1}

    def test_picked_flaw_correct(self):
        v = ix_judge.judge("restate_check", self.SPEC, {"bad_sentence": 1})
        assert v["verdict"] == "correct" and v["uptake"] == "absorbed"

    def test_picked_wrong_line_wrong(self):
        v = ix_judge.judge("restate_check", self.SPEC, {"bad_sentence": 0})
        assert v["verdict"] == "wrong" and v["misconception"] == "reading"

    def test_all_correct_but_flawed_wrong(self):
        v = ix_judge.judge("restate_check", self.SPEC, {"all_correct": True})
        assert v["verdict"] == "wrong" and v["misconception"] == "reading", "没听出错误=同款偏差"


class TestJudgesSequence:
    SPEC = {
        "cards": [{"id": "k1"}, {"id": "k2"}, {"id": "k3"}, {"id": "d1"}],
        "_truth_order": ["k1", "k2", "k3"],
        "_distractors": ["d1"],
    }

    def test_correct_order_with_exclusion(self):
        v = ix_judge.judge("sequence", self.SPEC, {"order": ["k1", "k2", "k3"], "excluded": ["d1"]})
        assert v["verdict"] == "correct"

    def test_distractor_in_chain_partial(self):
        v = ix_judge.judge("sequence", self.SPEC, {"order": ["k1", "d1", "k2"], "excluded": []})
        assert v["verdict"] == "partial" and v["form_detail"]["picked_distractors"] == ["d1"]

    def test_first_step_wrong(self):
        v = ix_judge.judge("sequence", self.SPEC, {"order": ["k2", "k1", "k3"], "excluded": ["d1"]})
        assert v["verdict"] in ("wrong", "partial") and v["form_detail"]["prefix_ok"] == 0

    def test_prefix_break_partial(self):
        v = ix_judge.judge("sequence", self.SPEC, {"order": ["k1", "k3", "k2"], "excluded": ["d1"]})
        assert v["verdict"] == "partial" and v["form_detail"]["prefix_ok"] == 1


class TestJudgesRouteCommit:
    SPEC = {
        "routes": [{"id": "A"}, {"id": "B"}],
        "_reason_truth": [{"text": "r1", "correct": True}, {"text": "r2", "correct": False}],
    }

    def test_wager_recorded(self):
        v = ix_judge.judge("route_commit", self.SPEC, {"wager": "A", "reason": 0})
        # 押注不判分（2026-10-28）：no_score 不更新掌握度、不清 stall、不推进步骤
        assert v["verdict"] == "no_score" and v["form_detail"]["wager"] == "A"

    def test_wrong_reason_maps_mindmodel(self):
        v = ix_judge.judge("route_commit", self.SPEC, {"wager": "B", "reason": 1})
        assert v["form_detail"]["reason_ok"] is False

    def test_missing_wager_clarification(self):
        v = ix_judge.judge("route_commit", self.SPEC, {"wager": None})
        assert v["verdict"] == "clarification"


class TestJudgesAssemble:
    SPEC = {
        "slots": [{"id": "s1", "kind": "expr"}],
        "_answers": {"s1": "2x = 10"},
        "_distractor_tokens": ["\\frac"],
    }

    def test_exact_correct(self):
        v = ix_judge.judge(
            "assemble", self.SPEC, {"s1": {"latex": "2x = 10", "tokens": ["2", "x"]}}
        )
        assert v["verdict"] == "correct" and v["uptake"] == "absorbed"

    def test_value_divergence_partial(self):
        v = ix_judge.judge("assemble", self.SPEC, {"s1": {"latex": "2x = 9", "tokens": []}})
        assert v["verdict"] in ("partial", "wrong")
        div = v["form_detail"]["slots"][0]["divergence"]
        assert div and div["kind"] in ("value", "sign", "structure"), "分叉定位必须产出"

    def test_distractor_token_used_wrong(self):
        v = ix_judge.judge(
            "assemble", self.SPEC, {"s1": {"latex": "2x = 10", "tokens": ["\\frac"]}}
        )
        assert v["verdict"] == "wrong" and v["misconception"] == "concept"


class TestJudgesCloze:
    SPEC = {
        "blanks": [{"id": "b1"}, {"id": "b2"}],
        "_answers": {"b1": ">", "b2": "上"},
    }

    def test_all_blanks_correct(self):
        v = ix_judge.judge("cloze", self.SPEC, {"blanks": {"b1": ">", "b2": "上"}})
        assert v["verdict"] == "correct"

    def test_one_blank_wrong_partial(self):
        v = ix_judge.judge("cloze", self.SPEC, {"blanks": {"b1": ">", "b2": "下"}})
        assert v["verdict"] == "partial" and v["form_detail"]["wrong_count"] == 1

    def test_all_wrong(self):
        v = ix_judge.judge("cloze", self.SPEC, {"blanks": {"b1": "<", "b2": "下"}})
        assert v["verdict"] == "wrong" and v["misconception"] == "formula"


class TestJudgesErrorhunt:
    SPEC = {
        "lines": [{"id": "L1"}, {"id": "L2"}, {"id": "L3"}],
        "_bad_line": "L2",
        "_cause_correct_index": 0,
        "cause_options": [{"text": "漏讨论"}, {"text": "算错"}],
    }

    def test_line_and_cause_correct(self):
        v = ix_judge.judge("errorhunt", self.SPEC, {"bad_line": "L2", "cause_choice": 0})
        assert v["verdict"] == "correct" and v["form_detail"]["cause_ok"]

    def test_line_right_cause_wrong_partial(self):
        v = ix_judge.judge("errorhunt", self.SPEC, {"bad_line": "L2", "cause_choice": 1})
        assert v["verdict"] == "partial" and not v["form_detail"]["cause_ok"]

    def test_line_wrong(self):
        v = ix_judge.judge("errorhunt", self.SPEC, {"bad_line": "L1", "cause_choice": 0})
        assert v["verdict"] == "wrong" and v["misconception"] == "logic"


class TestJudgesSelfex:
    SPEC = {
        "stem": "为什么先讨论对称轴？",
        "options": [
            {"text": "最值位置取决于对称轴"},
            {"text": "顶点公式简单", "maps_to": {"misconception": "concept"}},
        ],
        "_correct_index": 0,
    }

    def test_correct_absorbed(self):
        v = ix_judge.judge("selfex", self.SPEC, {"chosen": 0})
        assert v["verdict"] == "correct" and v["uptake"] == "absorbed"

    def test_wrong_maps_to_no_penalty(self):
        v = ix_judge.judge("selfex", self.SPEC, {"chosen": 1})
        assert v["verdict"] == "wrong" and v["form_detail"]["maps_to"] == "concept"
        assert v["form_detail"]["no_penalty"] is True, "自我解释轮不计 wrong 惩罚"

    def test_unparseable_clarification(self):
        v = ix_judge.judge("selfex", self.SPEC, {"chosen": "x"})
        assert v["verdict"] == "clarification"


# ========== 3. 防作弊与异常兜底 ==========


class TestJudgeGateway:
    def test_strip_private_removes_answer_keys(self):
        spec = {"portrait": ["a"], "_flaw_index": 1, "_targets": [[0, 1]], "note": "x"}
        public = ix_judge.strip_private(spec)
        assert "_flaw_index" not in public and "_targets" not in public
        assert public == {"portrait": ["a"], "note": "x"}

    def test_unknown_form_clarification(self):
        v = ix_judge.judge("nope", {}, {})
        assert v["verdict"] == "clarification" and v["via"] == "ix_unknown"

    def test_judge_exception_never_crashes(self):
        v = ix_judge.judge("triage", {"cards": "not-a-list", "_truth": {}}, {"assignment": {}})
        assert v["verdict"] in ("clarification", "partial"), "判定器异常永不白屏"
