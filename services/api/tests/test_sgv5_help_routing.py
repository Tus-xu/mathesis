"""V5 交付修复回归：求助不输入税、熟手撤架不吞求助、复述掺错可判定。

覆盖 2026-10-28 真实会话缺陷（docs/design/student-guided-solving-v5/DIAGNOSIS.md §D1/D6）：
1. 「不知道怎么写」必须识别为强求助，不得被当成错误作答；
2. R13/R21 的 free_text 只在「本步刚做对且非求助」时下发；
3. restate_check 的掺错必须是可对照原题的数学误读（漏条件/目标读错/量词读错），
   并且无错复述时「全部正确」判对、误指某句判错。
纯函数零 DB/LLM。
"""

from __future__ import annotations

from app.skills.socratic_solver import interactions, policy
from app.skills.socratic_solver.main import _is_pure_help


class TestHelpSignal:
    def test_unknown_how_to_write_is_strong_help(self):
        for msg in ("不知道怎么写", "不知道怎么做", "没头绪", "不会写", "写不出", "从哪下手"):
            assert policy.help_signal_kind(msg) == "strong", msg

    def test_help_with_attempt_content_is_not_pure_help(self):
        assert _is_pure_help("不知道怎么写") is True
        assert _is_pure_help("我没思路") is True
        assert _is_pure_help("不会做，我算到 x=1") is False

    def test_r13_does_not_withdraw_for_stuck_helper(self):
        stuck = interactions.choose_form(
            phase="guiding",
            stage="",
            move="probe_cause",
            tier=3,
            scaffold_pos=3,
            traits={"is_algebraic": True},
            last_perf={
                "verdict": "wrong",
                "help_signal": True,
                "form_used": "cloze",
                "consecutive_same_form": 1,
            },
        )
        assert stuck.form != interactions.FORM_FREE_TEXT

    def test_r13_still_withdraws_after_correct(self):
        expert = interactions.choose_form(
            phase="guiding",
            stage="",
            move="probe_cause",
            tier=3,
            scaffold_pos=3,
            traits={"is_algebraic": True},
            last_perf={
                "verdict": "correct",
                "help_signal": False,
                "form_used": "free_text",
                "consecutive_same_form": 1,
                "uptake": "absorbed",
            },
        )
        assert expert.form == interactions.FORM_FREE_TEXT

    def test_r21_default_does_not_dump_t3_helper_into_free_text(self):
        decision = interactions.choose_form(
            phase="guiding",
            stage="",
            move="probe_cause",
            tier=3,
            scaffold_pos=0,
            traits={"is_algebraic": True},
            last_perf={"verdict": "wrong", "help_signal": True, "form_used": "assemble"},
        )
        assert decision.form != interactions.FORM_FREE_TEXT
