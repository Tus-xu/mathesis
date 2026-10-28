"""V5 策略层自检：简单题快速通道、超分解标记、表征偏好排序。

对应 P4 interaction_spec §8.4–8.6；只测纯函数与 choose_form 等价候选排序。
"""

from __future__ import annotations

from app.skills.socratic_solver import interactions


class TestFastPathAndPref:
    def test_should_fast_path_easy_t2(self):
        from app.skills.socratic_solver import policy

        plan = {"difficulty": "easy", "steps": [{}, {}], "solve_pending": False}
        assert policy.should_fast_path(plan, 2) is True
        assert policy.should_fast_path(plan, 1) is False
        assert policy.should_fast_path({**plan, "difficulty": "medium"}, 3) is False
        assert policy.should_fast_path({**plan, "solve_pending": True}, 3) is False

    def test_oversplit_flag(self):
        from app.skills.socratic_solver import policy

        assert policy.is_oversplit({"difficulty": "hard", "steps": [{}] * 10}) is True
        assert policy.is_oversplit({"difficulty": "hard", "steps": [{}] * 9}) is False

    def test_fast_path_skips_r18_selfex(self):
        d = interactions.choose_form(
            phase="guiding",
            stage="",
            move="confirm",
            tier=2,
            traits={},
            last_perf={
                "verdict": "correct",
                "form_used": "cloze",
                "consecutive_same_form": 0,
                "fast_path": True,
            },
        )
        assert d.form != interactions.FORM_SELFEX

    def test_visual_pref_prefers_annotation_in_equivalent_candidates(self):
        d = interactions.choose_form(
            phase="guiding",
            stage="",
            move="probe_cause",
            tier=1,
            traits={"pref_family": "visual"},
        )
        assert d.form in (interactions.FORM_ANNOTATE, interactions.FORM_NUMLINE)

    def test_verbal_pref_prefers_selfex_but_not_free_text(self):
        d = interactions.choose_form(
            phase="guiding",
            stage="",
            move="probe_cause",
            tier=1,
            traits={"pref_family": "verbal"},
        )
        assert d.form == interactions.FORM_SELFEX

    def test_pick_form_pref_requires_samples_and_rate(self):
        from app.services.learning_profile import pick_form_pref

        assert pick_form_pref([("cloze", "correct")] * 2) is None
        assert pick_form_pref([("cloze", "correct")] * 5) == "symbolic"
        mixed = [("cloze", "correct")] * 3 + [("cloze", "wrong")] * 3
        assert pick_form_pref(mixed) is None
        assert pick_form_pref([("numline", "correct")] * 5 + [("cloze", "wrong")] * 5) == "visual"


class TestDerivativeSignTableRouting:
    def test_derivative_step_routes_to_numline_sign(self):
        from types import SimpleNamespace

        from app.skills.socratic_solver.main import SocraticSolverExecutor

        step = {"assertion": "$f'(x)=(x-1)^2(x+2)$", "reason": "由导数符号判断单调区间"}
        session = SimpleNamespace(plan={"steps": [step]}, question_text="求函数单调区间")
        ex = SocraticSolverExecutor()
        traits = ex._traits_of(session, step)
        assert traits["is_sign_judgment"] is True
        assert traits["has_interval_semantics"] is True
        d = interactions.choose_form(
            phase="guiding", stage="", move="elicit", tier=1, traits=traits
        )
        assert d.form == interactions.FORM_NUMLINE and "[R-judge]" in d.reason
