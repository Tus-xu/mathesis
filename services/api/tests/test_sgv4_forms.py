"""V4 新形式判定器与物料构建测试（student-guided-solving-v4 DESIGN §4 / B13）

覆盖：
1. 5 新判定器（binary/numline/figure_probe/figure_slider/expr_input）九字段同构
   + 各 ≥3 例确定性判定 + 异常退 clarification（网关纪律）；
2. spec 程序化构建（build_binary/numline/expr_input/step_substeps/probe 包装）
   + 泄题检查过门（_leak_check）+ strip_private 防作弊；
3. normalize/sympy 等价链（expr_input needs_symbolic → mathcheck.exprs_equivalent）；
4. LEGAL_FORMS 扩列 / R17 binary 例外 / R21 认知动作决策单测。
纯函数零 DB（zero LLM——全部程序化 builder）。
"""

from __future__ import annotations

import pytest

from app.skills.socratic_solver import interactions, ix_judge, ix_materials
from app.skills.socratic_solver.ix_judge_v4 import JUDGES_V4

NINE_FIELDS = {
    "verdict",
    "misconception",
    "feedback_hint",
    "error_move",
    "evidence_quote",
    "probe_question",
    "uptake",
    "hypothesis_kp",
    "via",
}


def _assert_nine_fields(v: dict):
    assert set(v.keys()) >= NINE_FIELDS, f"九字段同构：缺 {NINE_FIELDS - set(v.keys())}"
    assert "form_detail" in v


# ========== 1. binary 判定器 ==========


class TestJudgeBinary:
    SPEC = {
        "question": "x=-1 左边 f'(x) 取正还是取负？",
        "options": [
            {"id": "pos", "label": "正（> 0）", "maps_to": {"misconception": "sign_flip"}},
            {"id": "neg", "label": "负（< 0）"},
        ],
        "_correct": "neg",
    }

    def test_correct_absorbed(self):
        v = ix_judge.judge("binary", self.SPEC, {"choice": "neg"})
        _assert_nine_fields(v)
        assert v["verdict"] == "correct" and v["uptake"] == "absorbed"

    def test_wrong_maps_to_misconception(self):
        v = ix_judge.judge("binary", self.SPEC, {"choice": "pos"})
        assert (
            v["verdict"] == "wrong" and v["misconception"] == "sign_flip"
        ), "hinge 干扰项：答错即定位该误解"

    def test_unknown_choice_wrong_concept(self):
        spec = {**self.SPEC, "options": [*self.SPEC["options"], {"id": "zero", "label": "为零"}]}
        v = ix_judge.judge("binary", spec, {"choice": "zero"})
        assert v["verdict"] == "wrong" and v["misconception"] == "concept"

    def test_missing_choice_clarification(self):
        v = ix_judge.judge("binary", self.SPEC, {})
        assert v["verdict"] == "clarification"

    def test_gateway_exception_never_crashes(self):
        v = ix_judge.judge("binary", {"options": "bad", "_correct": None}, {"choice": "x"})
        assert v["verdict"] == "clarification", "判定器异常永不白屏"


# ========== 2. numline 判定器 ==========


class TestJudgeNumline:
    SIGN_SPEC = {
        "mode": "sign",
        "axis": {"min": -4, "max": 4, "points": [-4, -1, 4]},
        "prompt": "标出每个区间 f'(x) 的符号",
        "_segments": [{"from": -4, "to": -1, "sign": "neg"}, {"from": -1, "to": 4, "sign": "pos"}],
    }

    def test_sign_all_correct(self):
        v = ix_judge.judge("numline", self.SIGN_SPEC, {"segments": self.SIGN_SPEC["_segments"]})
        _assert_nine_fields(v)
        assert v["verdict"] == "correct" and v["uptake"] == "absorbed"

    def test_sign_missing_segment_partial(self):
        v = ix_judge.judge(
            "numline", self.SIGN_SPEC, {"segments": [{"from": -4, "to": -1, "sign": "neg"}]}
        )
        assert v["verdict"] == "partial"
        assert v["form_detail"]["missing_segments"] == [["-1.0", "4.0", "pos"]], "回传定位漏段"

    def test_sign_wrong_sign_wrong_with_misconception(self):
        v = ix_judge.judge(
            "numline",
            self.SIGN_SPEC,
            {
                "segments": [
                    {"from": -4, "to": -1, "sign": "pos"},
                    {"from": -1, "to": 4, "sign": "neg"},
                ]
            },
        )
        assert v["verdict"] == "wrong" and v["misconception"] == "concept", "全错段挂概念误解"

    def test_drag_tolerance(self):
        spec = {
            "mode": "drag",
            "axis": {"min": -3, "max": 3, "points": [-3, 0, 3]},
            "targets": [{"id": "t1", "x": 1.0, "tol": 0.5}],
        }
        ok = ix_judge.judge("numline", spec, {"drops": [{"id": "t1", "x": 1.2}]})
        miss = ix_judge.judge("numline", spec, {"drops": [{"id": "t1", "x": 2.5}]})
        assert ok["verdict"] == "correct"
        assert miss["verdict"] in ("wrong", "partial")

    def test_empty_payload_clarification(self):
        v = ix_judge.judge("numline", self.SIGN_SPEC, {})
        assert v["verdict"] == "clarification"


# ========== 3. figure_probe / figure_slider 判定器 ==========


class TestFigureForms:
    PROBE_SPEC = {
        "figure": {"type": "function", "params": {"expr": "x^2-2"}},
        "mode": "point",
        "prompt": "点出极小值点",
        "targets": [{"id": "p1", "x": 0, "y": -2, "tol": 0.5}],
    }

    def test_probe_hit(self):
        v = ix_judge.judge("figure_probe", self.PROBE_SPEC, {"picked": [{"x": 0.1, "y": -2.1}]})
        _assert_nine_fields(v)
        assert v["verdict"] == "correct"

    def test_probe_partial_and_wrong(self):
        near = ix_judge.judge("figure_probe", self.PROBE_SPEC, {"picked": [{"x": 0.4, "y": -1.9}]})
        far = ix_judge.judge("figure_probe", self.PROBE_SPEC, {"picked": [{"x": 3.0, "y": 3.0}]})
        assert near["verdict"] in ("correct", "partial")
        assert far["verdict"] == "wrong"

    def test_probe_empty_clarification(self):
        v = ix_judge.judge("figure_probe", self.PROBE_SPEC, {"picked": []})
        assert v["verdict"] == "clarification"

    SLIDER_SPEC = {
        "figure": {"type": "function", "params": {"a": 1.0}},
        "sliders": [{"id": "a", "min": -2, "max": 2, "step": 0.5, "value": 1.0}],
        "prompt": "拖动 a 让开口方向与题意一致",
        "_answer": {"a": {"value": 1.0, "tol": 0.5}},
    }

    def test_slider_hit_with_trials(self):
        v = ix_judge.judge("figure_slider", self.SLIDER_SPEC, {"values": {"a": 1.2}, "trials": 4})
        _assert_nine_fields(v)
        assert (
            v["verdict"] == "correct" and v["form_detail"]["trials"] == 4
        ), "试探次数入数据飞轮（R5）"

    def test_slider_miss(self):
        v = ix_judge.judge("figure_slider", self.SLIDER_SPEC, {"values": {"a": 2.0}, "trials": 1})
        assert v["verdict"] == "wrong"


# ========== 4. expr_input 判定器（含等价链语义） ==========


class TestJudgeExprInput:
    SPEC = {
        "prompt": "写出这一步的式子",
        "keypad": ["x", "^2", "("],
        "_answers": {"expr": "(x-4)(x+4)"},
    }

    def test_normalized_equal_correct(self):
        v = ix_judge.judge("expr_input", self.SPEC, {"latex": "$(x-4)(x+4)$"})
        _assert_nine_fields(v)
        assert v["verdict"] == "correct", "normalize_for_compare 归一化后相等即对"

    def test_not_equal_needs_symbolic(self):
        v = ix_judge.judge("expr_input", self.SPEC, {"latex": "(x-2)(x+8)"})
        assert (
            v["verdict"] == "wrong" and v["form_detail"]["needs_symbolic"] is True
        ), "归一化不等 → needs_symbolic（main 层 sympy 等价升级）"

    def test_empty_clarification(self):
        v = ix_judge.judge("expr_input", self.SPEC, {"latex": ""})
        assert v["verdict"] == "clarification"


# ========== 5. 合并注册表 ==========


class TestMergedRegistry:
    def test_merged_registry_contains_v4_forms(self):
        from app.skills.socratic_solver.interactions import _merged_judges

        merged = _merged_judges()
        for form in ("binary", "numline", "figure_probe", "figure_slider", "expr_input"):
            assert form in merged and callable(merged[form])
        for form, fn in JUDGES_V4.items():
            assert merged[form] is fn, "合并注册表与 JUDGES_V4 同源"

    def test_v3_forms_still_judged(self):
        v = ix_judge.judge(
            "cloze", {"blanks": [{"id": "b1"}], "_answers": {"b1": ">"}}, {"blanks": {"b1": ">"}}
        )
        assert v["verdict"] == "correct", "v3 判定器零回退"


# ========== 6. spec 程序化构建 + 泄题检查 ==========


class TestSpecBuilders:
    STEP_SIGN = {
        "assertion": "当 x<-1 时 f'(x) 恒为负，函数单调递减",
        "reason": "由导数符号判断单调性",
    }

    def test_build_binary_from_sign_step(self):
        spec = ix_materials.build_binary_spec(self.STEP_SIGN, plan=None)
        assert spec is not None
        assert spec["_correct"] in {"pos", "neg"}
        assert any("maps_to" in o for o in spec["options"]), "hinge 干扰项带误解映射"

    def test_build_binary_rejects_non_sign_step(self):
        assert ix_materials.build_binary_spec({"assertion": "解得 x=3"}, plan=None) is None

    def test_build_binary_leak_blocked(self):
        plan = {"final_answer": "当 x<-1 时 f'(x) 恒为负", "steps": []}
        assert (
            ix_materials.build_binary_spec(self.STEP_SIGN, plan=plan, current_step=1) is None
        ), "泄题红线：断言出现在 plan.final_answer → 弃料"

    def test_build_numline_sign(self):
        spec = ix_materials.build_numline_spec(self.STEP_SIGN, mode="sign", plan=None)
        assert spec is not None and spec["mode"] == "sign"
        assert spec["_segments"], "符号段标准提取"

    def test_build_numline_drag(self):
        spec = ix_materials.build_numline_spec(self.STEP_SIGN, mode="drag", plan=None)
        assert spec is not None and spec["mode"] == "drag" and spec["targets"]

    def test_build_expr_input_keypad_trimmed(self):
        spec = ix_materials.build_expr_input_spec({"assertion": "于是得到 $(x-4)(x+4)$"}, plan=None)
        assert spec is not None
        assert spec["_answers"]["expr"]
        assert spec["keypad"] and len(spec["keypad"]) <= 14, "keypad 按题裁剪（R1 强制）"

    def test_build_expr_input_no_expr_none(self):
        assert (
            ix_materials.build_expr_input_spec({"assertion": "纯文字没有式子"}, plan=None) is None
        )

    def test_build_figure_probe_needs_figure(self):
        assert (
            ix_materials.build_figure_probe_spec(self.STEP_SIGN, None, plan=None) is None
        ), "无图题自动不命中（DESIGN §12.4）"
        fig = {
            "type": "function",
            "params": {"x_range": [-2, 2], "y_range": [-2, 2]},
            "points": [{"id": "p1", "x": 0, "y": -2}],
        }
        spec = ix_materials.build_figure_probe_spec(self.STEP_SIGN, fig, plan=None)
        assert spec is not None and spec["_targets"][0]["id"] == "p1"

    def test_build_step_substeps_min_two(self):
        subs = ix_materials.build_step_substeps(self.STEP_SIGN, None, plan=None)
        assert subs is not None and len(subs) >= 2, "L3 拆 2-3 个结构化子交互"
        forms = {s["form"] for s in subs}
        assert forms <= {"binary", "cloze", "assemble", "numline"}

    def test_strip_private_on_v4_specs(self):
        spec = ix_materials.build_binary_spec(self.STEP_SIGN, plan=None)
        public = ix_judge.strip_private(spec)
        assert "_correct" not in public, "答案键永不下发（防作弊纪律）"
        num = ix_materials.build_numline_spec(self.STEP_SIGN, mode="sign", plan=None)
        assert "_segments" not in ix_judge.strip_private(num)

    def test_probe_spec_wrapper_llm(self):
        """probe 物料：LLM 输出 → binary spec 包装（maps_to 误解映射；§7.1）"""
        import asyncio

        async def chat_fn(messages, **kw):
            return (
                '{"question": "完全平方公式是哪一个？", "options": ['
                '{"text": "(a+b)^2=a^2+2ab+b^2", "correct": true},'
                '{"text": "(a+b)^2=a^2+b^2", "correct": false, "misconception": "formula"}]}'
            )

        spec = asyncio.run(
            ix_materials.build_probe_spec(
                chat_fn,
                gap_kp_name="完全平方公式",
                misconception="formula",
                mastery_desc="30%",
                plan={"steps": [], "final_answer": "x=3"},
                current_step=1,
            )
        )
        assert spec is not None and spec["_correct"]
        assert any("maps_to" in o for o in spec["options"])

    def test_probe_spec_fail_open(self):
        import asyncio

        async def chat_fn(messages, **kw):
            return "不是 JSON"

        spec = asyncio.run(
            ix_materials.build_probe_spec(
                chat_fn,
                gap_kp_name="k",
                misconception=None,
                mastery_desc="低",
                plan={"steps": []},
                current_step=1,
            )
        )
        assert spec is None, "生成失败 fail-open（跳过 probe 直接 teach）"

    def test_replay_includes_fragile_points(self):
        plan = {
            "steps": [{"assertion": "a", "kp_name": "导数符号"}],
            "step_stats": {"1": {"attempts": 2, "hints": 1}},
            "routing_state": {"s1": {"fragile": True, "p_known": 0.8}},
            "detours": [],
        }
        data = ix_materials.build_replay_data(plan, None)
        assert data is not None
        assert data["fragile_points"] == [
            {"step_no": 1, "kp_name": "导数符号"}
        ], "回放卡「脆弱点」行（§5.6 可见性）"


# ========== 7. LEGAL_FORMS / R17 例外 / R21 决策 ==========


class TestLegalFormsAndRules:
    def test_guiding_legal_forms_extended(self):
        legal = interactions.LEGAL_FORMS_BY_STAGE[""]
        for form in ("binary", "numline", "figure_probe", "figure_slider", "expr_input"):
            assert form in legal, f"guiding 主循环扩列 {form}"

    def test_detour_legal_forms_extended(self):
        legal = interactions.LEGAL_FORMS_BY_STAGE["detour"]
        assert {"binary", "numline", "expr_input"} <= legal

    def test_transfer_legal_forms_extended(self):
        legal = interactions.LEGAL_FORMS_BY_STAGE[interactions.STAGE_TRANSFER]
        assert {"binary", "cloze", "numline"} <= legal

    def test_r17_wrong_allows_binary(self):
        """A12：wrong 后允许 binary（R17 例外）——choice 仍禁"""
        d = interactions.choose_form(
            phase="guiding",
            move="probe_cause",
            tier=1,
            traits={"is_sign_judgment": True},
            last_perf={"verdict": "wrong"},
        )
        assert d.form == interactions.FORM_BINARY, "wrong 后「再判一次」正是低成本 slip 检查"

    def test_r17_wrong_still_bans_choice(self):
        d = interactions.choose_form(
            phase="guiding",
            move="probe_cause",
            tier=1,
            traits={},
            last_perf={"verdict": "wrong"},
        )
        assert d.form != interactions.FORM_CHOICE

    def test_r21_never_defaults_choice_or_free_text_t1(self):
        d = interactions.choose_form(phase="guiding", move="elicit", tier=1, traits={})
        assert d.form not in (
            interactions.FORM_CHOICE,
            interactions.FORM_FREE_TEXT,
        ), "V4 R21：free_text 不再是默认形式"

    def test_free_text_only_expert_withdraw_contexts(self):
        """§3.3：free_text 仅熟手撤架语境（R13/R14/R21-T3）可下发；
        2026-10-28 修复：熟手撤架必须有「本步刚做对且非求助」证据。"""
        expert_perf = {"verdict": "correct", "help_signal": False}
        d13 = interactions.choose_form(
            phase="guiding",
            move="elicit",
            tier=3,
            traits={},
            scaffold_pos=3,
            last_perf=expert_perf,
        )
        assert d13.form == interactions.FORM_FREE_TEXT and "[R13]" in d13.reason
        d21 = interactions.choose_form(
            phase="guiding", move="elicit", tier=3, traits={}, last_perf=expert_perf
        )
        assert d21.form == interactions.FORM_FREE_TEXT, "T3 撤架（expertise reversal KEEP）"
        stuck = interactions.choose_form(
            phase="guiding",
            move="probe_cause",
            tier=3,
            traits={"is_algebraic": True},
            scaffold_pos=3,
            last_perf={"verdict": "wrong", "help_signal": True},
        )
        assert stuck.form != interactions.FORM_FREE_TEXT, "卡壳学生不得被撤架成自由文本"


@pytest.mark.parametrize(
    "form", ["binary", "numline", "figure_probe", "figure_slider", "expr_input"]
)
def test_v4_judge_registered(form):
    assert form in JUDGES_V4
