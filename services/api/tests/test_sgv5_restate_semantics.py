"""V5 复述卡语义回归：掺错必须是可对照原题的数学误读，第一步猜测不得混入可挑错句。

覆盖 2026-10-28 真实会话缺陷（docs/design/student-guided-solving-v5/DIAGNOSIS.md §D6.3/4）。
纯函数零 DB/LLM。
"""

from __future__ import annotations

import pytest

from app.skills.socratic_solver import ix_judge, ix_materials


class TestRestateFlaw:
    def test_condition_drop_is_a_real_misreading(self):
        portrait = ["已知：A 为二次不等式解集，A∩B 恰有 2 个整数元素", "要求：求 a 的范围"]
        out, idx, desc = ix_materials._inject_restate_flaw(portrait, rng_seed=0)
        assert idx == 0
        assert "恰有 2 个整数元素" not in out[0]
        assert "漏掉" in desc

    def test_goal_swap_when_known_has_no_droppable_clause(self):
        portrait = ["已知：集合 A 由不等式给出", "要求：求实数 a 的取值范围"]
        out, idx, desc = ix_materials._inject_restate_flaw(portrait, rng_seed=1)
        assert idx == 1
        assert "范围" not in out[1]
        assert "求值" in desc

    def test_quantifier_swap_when_available(self):
        portrait = ["已知：对任意 x 都有 f(x)>0", "要求：求 a 的值"]
        out, idx, desc = ix_materials._inject_restate_flaw(portrait, rng_seed=2)
        assert idx == 0
        assert "任意" not in out[0] and "存在" in out[0]
        assert "任意" in desc

    def test_no_safe_flaw_returns_honest_no_flaw(self):
        portrait = ["已知：x=1", "要求：求 x 的值"]
        out, idx, desc = ix_materials._inject_restate_flaw(portrait, rng_seed=0)
        assert idx is None
        assert out == portrait
        assert desc == ""

    def test_judge_all_correct_when_no_flaw(self):
        verdict = ix_judge.judge_restate_check({"_flaw_index": None}, {"all_correct": True})
        assert verdict["verdict"] == "correct"

    def test_judge_false_alarm_when_no_flaw(self):
        verdict = ix_judge.judge_restate_check({"_flaw_index": None}, {"bad_sentence": 0})
        assert verdict["verdict"] == "wrong"
        assert verdict["misconception"] is None

    def test_judge_still_detects_flaw_after_semantic_rewrite(self):
        verdict = ix_judge.judge_restate_check({"_flaw_index": 0}, {"bad_sentence": 0})
        assert verdict["verdict"] == "correct"


@pytest.mark.asyncio
async def test_known_prefix_is_not_duplicated():
    async def chat(messages, **kwargs):
        return (
            '{"known":"已知函数 f(x)=x^3-3x","goal":"要求它的单调区间","first_move_guess":"先求导"}'
        )

    spec = await ix_materials.build_restate_spec(
        chat, "求 f(x)=x^3-3x 的单调区间", None, plan={}, current_step=1, inject_flaw=False
    )
    assert spec is not None
    assert spec["portrait"][0] == "已知：函数 f(x)=x^3-3x"
    assert spec["portrait"][1] == "要求：它的单调区间"
    assert spec["first_move"] == "先求导"
    assert spec["flawed"] is False
