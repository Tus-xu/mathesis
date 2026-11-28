"""T05 教学正确性回归：标准答案只能来自「唯一目标式」，多公式断言必须降级。

覆盖：
- extract_unique_math_expr 单/多公式；
- build_expr_input_spec / build_assemble_spec / build_cloze_spec 不取最后片段；
- judge_fastpath 不对多公式断言做片段等价（防止 (1,+∞) 被判 correct）；
- _traits_of.has_figure 只看本步 figure。
"""

from types import SimpleNamespace

import pytest

from app.skills.socratic_solver import ix_materials
from app.skills.socratic_solver.ix_judge_v4 import judge_expr_input
from app.skills.socratic_solver.main import SocraticSolverExecutor
from app.skills.socratic_solver.mathcheck import judge_fastpath, tokenize_expr
from app.skills.socratic_solver.parsing import extract_unique_math_expr, normalize_for_compare

STEP1 = {"assertion": "$f'(x)=3x^2-3=3(x-1)(x+1)$", "reason": "逐项求导并因式分解"}
STEP2 = {
    "assertion": (
        "$f'(x)=0$ 的驻点为 $x=-1$ 与 $x=1$；且当 $x<-1$ 时 $f'(x)>0$，"
        "当 $-1<x<1$ 时 $f'(x)<0$，当 $x>1$ 时 $f'(x)>0$"
    ),
    "reason": "导数符号为正则函数递增，为负则函数递减",
}
# 短目标式（11 token）——ExprAssembler MAX_TOKENS=12 内，可完整拼装
SHORT_STEP = {"assertion": "$f'(x)=x^2-1$", "reason": "逐项求导"}


class TestUniqueExpr:
    def test_single_formula(self):
        assert extract_unique_math_expr(STEP1["assertion"]) == "f'(x)=3x^2-3=3(x-1)(x+1)"

    def test_multi_formula_returns_none(self):
        assert extract_unique_math_expr(STEP2["assertion"]) is None

    def test_single_inline_multi_conclusion_returns_none(self):
        # 单段内两个结论；CAS 会截掉逗号后的值，不能当唯一式
        assert extract_unique_math_expr("$x=-1, x=1$") is None
        assert extract_unique_math_expr("$x=-1 或 x=1$") is None
        # P2-12：和/与同样是顶层结论分隔符（整串含中文，UI 无法拼装）
        assert extract_unique_math_expr("$x=-1 和 x=1$") is None
        assert extract_unique_math_expr("$x=-1 与 x=1$") is None

    def test_interval_comma_is_not_a_conclusion_split(self):
        assert extract_unique_math_expr("$(-\\infty,-1)$") == "(-\\infty,-1)"

    def test_no_formula_returns_none(self):
        assert extract_unique_math_expr("这一步没有公式") is None

    def test_condition_formula_with_textual_conclusion_returns_none(self):
        # 唯一公式只是条件，真正结论（驻点 ±1）在公式外
        assert extract_unique_math_expr("$f'(x)=0$ 的驻点为 -1 和 1") is None

    def test_condition_formula_with_conclusion_word_returns_none(self):
        assert extract_unique_math_expr("$f'(x)=0$ 的驻点") is None

    def test_single_formula_with_plain_prose_stays_unique(self):
        # 公式本身就是结论，公式外只是普通说明
        assert extract_unique_math_expr("$x=1$ 是极小值点") == "x=1"

    def test_inequality_premise_is_not_a_target(self):
        # 二轮复审：不等式/前提式本身不是结论，公式外的「由/在…时 + 递增」才是
        assert extract_unique_math_expr("由 $f'(x)>0$ 可知函数单调递增") is None
        assert extract_unique_math_expr("在 $x>1$ 时函数递增") is None

    def test_causal_and_imperative_connectors_also_degrade(self):
        # 三轮复审：故/所以/使 等常见因果、使令连词同样是“条件在前、结论在后”
        assert extract_unique_math_expr("$f'(x)<0$ 故函数递减") is None
        assert extract_unique_math_expr("$f'(x)>0$ 使函数递增") is None
        assert extract_unique_math_expr("$f'(x)>0$ 所以函数单调递增") is None

    def test_single_inequality_without_conclusion_stays_unique(self):
        assert extract_unique_math_expr("$x>1$") == "x>1"


class TestExprInputSpec:
    def test_single_formula_builds_spec(self):
        spec = ix_materials.build_expr_input_spec(STEP1)
        assert spec is not None
        assert spec["_answers"]["expr"] == "f'(x)=3x^2-3=3(x-1)(x+1)"

    def test_multi_formula_does_not_build(self):
        # 关键：不得把 (1,+∞) / f(1)=... 当成本步答案
        assert ix_materials.build_expr_input_spec(STEP2) is None

    def test_single_inline_multi_conclusion_does_not_build(self):
        assert ix_materials.build_expr_input_spec({"assertion": "$x=-1, x=1$"}) is None
        # P2-12：和/与 连接的两个结论不得生成任何结构化卡（含中文的整串
        # 既不是可判定目标，前端也拼不出）
        step = {"assertion": "$x=-1 和 x=1$", "reason": "令导数为零"}
        assert ix_materials.build_expr_input_spec(step) is None
        assert ix_materials.build_assemble_spec(step, None) is None
        assert ix_materials.build_cloze_spec(step, blanks=2) is None

    def test_explicit_answer_cannot_bypass_unique_guard(self):
        # 当前没有生产 step.answer 的代码；显式片段不得绕过唯一性守卫
        spec = ix_materials.build_expr_input_spec({**STEP2, "answer": "(1,+\\infty)"})
        assert spec is None

    def test_condition_fragment_does_not_build(self):
        # review M1：只写 f'(x)=0 这个条件不等于写出驻点结论
        assert (
            ix_materials.build_expr_input_spec({"assertion": "$f'(x)=0$ 的驻点为 -1 和 1"}) is None
        )
        assert (
            ix_materials.build_cloze_spec(
                {"assertion": "$f'(x)=0$ 的驻点为 -1 和 1", "reason": "令导数为零"},
                blanks=2,
            )
            is None
        )


class TestAssembleClozeDoNotSlice:
    def test_assemble_multi_formula_returns_none(self):
        assert ix_materials.build_assemble_spec(STEP2, STEP1) is None

    def test_assemble_rejects_palette_that_cannot_rebuild_answer(self):
        # 二轮复审：tokenizer 丢逗号/方括号，面板只能拼出 (1-4)，永远做不对
        assert ix_materials.build_assemble_spec({"assertion": "顶点为 $(1,-4)$"}, None) is None
        assert (
            ix_materials.build_assemble_spec(
                {"assertion": "$x\\in(-\\infty,-1)\\cup(1,+\\infty)$"}, None
            )
            is None
        )

    def test_assemble_too_long_for_frontend_returns_none(self):
        # STEP1 目标式 tokenize_expr 为 24 token，而真实前端
        # frontend/src/components/chat/interaction/ExprAssembler.vue 的
        # MAX_TOKENS=12：拼到 12 个原子即锁死面板（无自由输入），submit 只提交
        # 拼装栈（不含 seed）——24 token 的卡片在 UI 里永远拼不完，后端必须
        # 返回 None 让调用方降级 free_text（T05 review P1-2）。
        assert len(tokenize_expr("f'(x)=3x^2-3=3(x-1)(x+1)")) == 24
        assert ix_materials.build_assemble_spec(STEP1, None) is None
        assert ix_materials.build_assemble_spec(STEP1, None, palette_size=6) is None

    def test_cloze_multi_formula_returns_none(self):
        # reason-only cloze 会让学生只点依据名就推进整步，且 □_2/b1 不一致；
        # 多公式断言应直接降级 free_text。
        assert ix_materials.build_cloze_spec(STEP2, blanks=2) is None

    def test_cloze_reason_strips_solver_metadata(self):
        step = {
            "assertion": "$f'(x)=3x^2-3=3(x-1)(x+1)$",
            "reason": "逐项求导并因式分解 最终答案： 难度：easy",
        }
        spec = ix_materials.build_cloze_spec(step, blanks=2)
        assert spec is not None
        assert spec["_answers"]["b2"] == "逐项求导并因式分解"
        assert "最终答案" not in str(spec)
        assert "难度" not in str(spec)

    def test_assemble_palette_covers_full_answer(self):
        # 11 token（≤12）的短目标式：可完整拼装的形态
        spec = ix_materials.build_assemble_spec(SHORT_STEP, None)
        assert spec is not None
        answer_tokens = tokenize_expr(spec["_answers"]["s1"])
        assert len(answer_tokens) == 11
        palette = [item["v"] for item in spec["palette"]]
        # 答案的每一个 token（含撇号、幂、负号、数字）都必须在面板里——
        # ExprAssembler 只能点选，缺一个学生就拼不出正确式
        for token in answer_tokens:
            assert token in palette, token
        for token in ("'", "^", "-", "1"):
            assert token in palette, token
        # ^ 是答案 token，不得再被当作干扰符（否则正确拼装也判 wrong）
        assert "^" not in spec["_distractor_tokens"]
        # structure_hint 不得把 reason 里的公式答案展示给学生
        assert "$" not in spec["structure_hint"]


class TestUnicodeMathInput:
    def test_unicode_interval_normalizes_to_latex(self):
        assert normalize_for_compare("x∈(-∞,-1)∪(1,+∞)") == normalize_for_compare(
            "x\\in(-\\infty,-1)\\cup(1,+\\infty)"
        )

    def test_expr_input_accepts_natural_unicode_interval(self):
        spec = {"_answers": {"expr": "x\\in(-\\infty,-1)\\cup(1,+\\infty)"}}
        out = judge_expr_input(spec, {"latex": "x∈(-∞,-1)∪(1,+∞)"})
        assert out["verdict"] == "correct"

    def test_unicode_geq_with_digit_normalizes(self):
        # \geq 后紧跟数字时 \b 不成立，别名会失效（三轮复审）
        assert normalize_for_compare("x≥1") == normalize_for_compare("x\\geq1")
        spec = {"_answers": {"expr": "x\\geq1"}}
        assert judge_expr_input(spec, {"latex": "x≥1"})["verdict"] == "correct"


class TestSequenceCardText:
    def test_formula_heavy_steps_use_readable_method_text(self):
        # 三轮复审：整步断言都是公式时，卡面不能只剩 “□”/截断残句
        assert (
            ix_materials._slice_card_text("$f'(x)=3x^2-3=3(x-1)(x+1)$", "多项式求导法则，逐项求导")
            == "多项式求导法则"
        )
        text = ix_materials._slice_card_text(
            "$f'(x)=0$ 的驻点为 $x=-1$ 与 $x=1$", "零乘积性质，$x-1=0$ 或 $x+1=0$"
        )
        assert text == "零乘积性质"
        assert "□" not in text
        # reason 首句带公式时也掩码成“式”，不把本步结果/系数展示给学生
        masked = ix_materials._slice_card_text(
            "$f'(x)=3x^2-3$", "对 $f(x)=x^3-3x$ 逐项求导，$x^3$ 的导数为 $3x^2$"
        )
        assert masked == "对式逐项求导"
        assert "$" not in masked and "3x^2" not in masked


class TestFastpathDoesNotUseFragment:
    @pytest.mark.asyncio
    async def test_multi_formula_assertion_skips_fastpath(self):
        # 学生提交最后一个片段也不能被判 correct；交 LLM 按完整断言判答
        assert await judge_fastpath("(1,+\\infty)", STEP2["assertion"]) is None
        assert await judge_fastpath("f(1)=1-3=-2", STEP2["assertion"]) is None
        # 单段内两个结论也不能片段判对
        assert await judge_fastpath("x=-1", "$x=-1, x=1$") is None

    @pytest.mark.asyncio
    async def test_single_formula_still_fastpath(self):
        async def _fake_eq(a, b, timeout_ms):
            return {"verdict": "correct"}

        eq = await judge_fastpath(
            "f'(x)=3x^2-3=3(x-1)(x+1)",
            STEP1["assertion"],
            equivalence_fn=_fake_eq,
        )
        assert eq is True


class TestFigureStrip:
    def test_strips_nested_answer_points_without_mutating_source(self):
        payload = {
            "frames": [{"label": "构图"}],
            "figure_params": {
                "type": "function",
                "params": {"ticks": [1], "points": [{"x": -1, "y": 2}]},
            },
        }
        safe = SocraticSolverExecutor._strip_figure_answer_metadata(payload)
        assert "points" not in safe["figure_params"]["params"]
        assert safe["figure_params"]["params"]["ticks"] == [1]
        # 原对象保持完整（供已判定步/调试使用）
        assert payload["figure_params"]["params"]["points"]


class TestTraitsHasFigure:
    def test_plan_figure_does_not_pollute_step(self):
        session = SimpleNamespace(
            plan={"figures_planned": 2, "problem_source_sha256": "abc"},
            question_text="已知函数 f(x)=x^3-3x，求极值。",
        )
        traits = SocraticSolverExecutor._traits_of(None, session, {"assertion": "x=1"})
        assert traits["has_figure"] is False

    def test_step_figure_is_used(self):
        session = SimpleNamespace(plan={}, question_text="题")
        traits = SocraticSolverExecutor._traits_of(
            None, session, {"figure": {"params": {"type": "function"}}}
        )
        assert traits["has_figure"] is True
