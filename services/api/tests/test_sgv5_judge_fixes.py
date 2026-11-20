"""V5 P0 判定/分发自检：numline 数值规范化、route_commit 不判分、figure_probe 可达。

对应 P3 Critic §1 的硬代码事实（docs/design/student-guided-solving-v5/interaction_spec.md P0）：
- `-2 vs -2.0` 不得判错；反向端点不得判错；全错段应判 wrong 而非 partial；
- route_commit 是押注，不得返回 correct 污染 last_verdict；
- figure_probe 必须能从真实 step.figure 的嵌套 params 取到点目标，并被 choose_form 选中。
纯函数零 DB/LLM。
"""

from __future__ import annotations

from app.skills.socratic_solver import interactions, ix_judge, ix_judge_v4, ix_materials


def _seg(frm, to, sign="pos"):
    return {"from": frm, "to": to, "sign": sign}


class TestNumlineNormalization:
    def test_float_and_int_bounds_are_equal(self):
        truth = [_seg(-2.0, 1.0, "pos")]
        got = [_seg(-2, 1, "pos")]
        assert ix_judge_v4._segments_key(truth) == ix_judge_v4._segments_key(got)

    def test_reversed_endpoints_are_equal(self):
        assert ix_judge_v4._segments_key([_seg(1, -2)]) == ix_judge_v4._segments_key([_seg(-2, 1)])

    def test_judge_accepts_int_payload_against_float_spec(self):
        spec = {"mode": "sign", "_segments": [_seg(-2.0, 1.0, "pos"), _seg(1.0, 4.0, "neg")]}
        payload = {"segments": [_seg(-2, 1, "pos"), _seg(1, 4, "neg")]}
        v = ix_judge_v4.judge_numline(spec, payload)
        assert v["verdict"] == "correct", v

    def test_all_wrong_segments_returns_wrong(self):
        spec = {"mode": "sign", "_segments": [_seg(-2.0, 1.0, "pos")]}
        payload = {"segments": [_seg(-2, 1, "neg")]}
        v = ix_judge_v4.judge_numline(spec, payload)
        assert v["verdict"] == "wrong"
        assert v["misconception"] == "concept"


class TestRouteNoScore:
    SPEC = {
        "routes": [{"id": "A"}, {"id": "B"}],
        "_reason_truth": [{"text": "r1", "correct": True}],
    }

    def test_route_commit_is_no_score(self):
        v = ix_judge.judge("route_commit", self.SPEC, {"wager": "A", "reason": 0})
        assert v["verdict"] == "no_score"
        assert v["uptake"] is None

    def test_missing_wager_still_clarification(self):
        v = ix_judge.judge("route_commit", self.SPEC, {"wager": None})
        assert v["verdict"] == "clarification"


class TestFigureProbeWiring:
    NESTED = {
        "params": {
            "type": "function",
            "params": {
                "curves": [{"expr": "x^2-3x+2"}],
                "x_range": [-2, 5],
                "y_range": [-2, 8],
                "points": [{"x": 1, "y": 0}, {"x": 2, "y": 0}],
            },
        },
        "caption": "f(x)=x^2-3x+2",
    }

    def test_points_are_found_in_nested_params(self):
        pts = ix_materials.figure_probe_points(self.NESTED)
        assert [p["x"] for p in pts] == [1, 2]
        assert ix_materials.figure_kind_of(self.NESTED) == "function"

    def test_builder_returns_targets(self):
        spec = ix_materials.build_figure_probe_spec(
            {"assertion": "标出函数与 x 轴的交点"}, self.NESTED, plan=None
        )
        assert spec is not None
        assert len(spec["_targets"]) == 2
        # 泄题防线：目标在 _targets（下发剥离），渲染图去掉 points
        assert "targets" not in spec
        assert not ix_materials.figure_probe_points(spec["figure"])
        assert "_targets" not in ix_judge.strip_private(spec)

    def test_solid_figure_is_not_probe_ready(self):
        solid = {"params": {"type": "solid", "params": {"points": [{"x": 0, "y": 0}]}}}
        assert ix_materials.figure_kind_of(solid) == "solid"
        assert ix_materials.figure_probe_points(solid)  # 点存在，但类型不支持
        assert (
            ix_materials.build_figure_probe_spec({"assertion": "点顶点"}, solid, plan=None) is None
        )

    def test_choose_form_prefers_figure_probe_for_function_figure(self):
        d = interactions.choose_form(
            phase="guiding",
            stage="",
            move="elicit",
            tier=1,
            traits={"has_figure": True, "figure_probe_ready": True, "is_algebraic": True},
        )
        assert d.form == interactions.FORM_FIGURE_PROBE and "[R-figure]" in d.reason

    def test_sign_judgment_still_wins_over_figure_probe(self):
        d = interactions.choose_form(
            phase="guiding",
            stage="",
            move="elicit",
            tier=1,
            traits={"has_figure": True, "figure_probe_ready": True, "is_sign_judgment": True},
        )
        assert d.form == interactions.FORM_BINARY


class TestSignTableFromDerivative:
    def test_multi_segment_truth_matches_ticks(self):
        spec = ix_materials.build_numline_spec(
            {"assertion": "$f'(x)=(x-1)^2(x+2)$", "reason": "求导"}, plan=None
        )
        assert spec is not None
        assert spec["mode"] == "sign"
        ticks = spec["axis"]["points"]
        assert ticks == sorted(ticks)
        segs = spec["_segments"]
        assert len(segs) == len(ticks) - 1
        # f'=(x-1)^2(x+2): (-inf,-2) 负, (-2,1) 正, (1,+inf) 正
        assert [s["sign"] for s in segs] == ["neg", "pos", "pos"]
        # 前端按同一 tick 分区提交也应判 correct
        v = ix_judge_v4.judge_numline(spec, {"segments": segs})
        assert v["verdict"] == "correct", v

    def test_unparseable_returns_none_instead_of_full_axis_guess(self):
        assert (
            ix_materials.build_numline_spec(
                {"assertion": "判断导数的符号", "reason": ""}, plan=None
            )
            is None
        )


class TestSignStatementParser:
    def test_sign_statement_builds_three_segments(self):
        step = {
            "assertion": "当 $x<-1$ 或 $x>1$ 时 $f'(x)>0$；当 $-1<x<1$ 时 $f'(x)<0$",
            "reason": "二次函数开口向上",
        }
        spec = ix_materials.build_numline_spec(step, plan=None)
        assert spec is not None
        assert spec["axis"]["points"] == [-3.0, -1.0, 1.0, 3.0]
        assert [s["sign"] for s in spec["_segments"]] == ["pos", "neg", "pos"]
        assert (
            ix_judge_v4.judge_numline(spec, {"segments": spec["_segments"]})["verdict"] == "correct"
        )

    def test_conflicting_sign_statement_returns_none(self):
        step = {"assertion": "当 $x<1$ 时 $f'(x)>0$；当 $x>0$ 时 $f'(x)<0$", "reason": ""}
        assert ix_materials._sign_table_from_sign_statement(step) is None


class TestFigureProbeExtraPicks:
    SPEC = {"targets": [{"id": "p1", "x": 1, "y": 0, "tol": 0.3}]}

    def test_exact_target_is_correct(self):
        v = ix_judge_v4.judge_figure_probe(self.SPEC, {"picked": [{"x": 1, "y": 0}]})
        assert v["verdict"] == "correct"

    def test_extra_wrong_pick_is_partial(self):
        v = ix_judge_v4.judge_figure_probe(
            self.SPEC, {"picked": [{"x": 1, "y": 0}, {"x": 4, "y": 3}]}
        )
        assert v["verdict"] == "partial"
        assert v["form_detail"]["extra_picks"] == 1


class TestNumlineDragMovedGate:
    SPEC = {
        "mode": "drag",
        "axis": {"min": -2, "max": 2, "points": [-2, 0, 2]},
        "targets": [{"id": "t1", "label": "点1"}],
        "_targets": [{"id": "t1", "x": 1, "tol": 0.4}],
        "require_moved": True,
    }

    def test_not_moved_is_clarification(self):
        v = ix_judge_v4.judge_numline(self.SPEC, {"drops": [{"id": "t1", "x": 1}]})
        assert v["verdict"] == "clarification"

    def test_moved_and_on_target_is_correct(self):
        v = ix_judge_v4.judge_numline(self.SPEC, {"drops": [{"id": "t1", "x": 1}], "moved": True})
        assert v["verdict"] == "correct"
