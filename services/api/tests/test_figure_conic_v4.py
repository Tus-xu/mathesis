"""引导式解题 v4 · conic 动态图扩展（切线/垂线/距离）数学与参数测试。

覆盖（spec §9.2 + Task 10）：
1. t=30/45/60° 切线方程与椭圆单交点（判别式=0）；
2. P 到 l1 距离公式（独立公式交叉验证）；
3. 极值 a-b 与取等参数角（a=5,b=3 → t≈37.7612°, d=2）；
4. 垂足在 l1 上、距离线与 l1 垂直；
5. conic params 可选字段透传与非法丢弃（a>b>0 前提）。
"""

import math

import pytest

from app.services.figure_renderer import (
    FigureParamsError,
    conic_ellipse_geometry,
    derive_figure_frames,
    render_figure,
    validate_figure_params,
)

A, B = 5.0, 3.0


def _distance_formula(a: float, b: float, t_deg: float) -> float:
    """独立真值：d = sin t cos t (a²-b²) / sqrt(b²cos²t + a²sin²t)。"""
    t = math.radians(t_deg)
    ct, st = math.cos(t), math.sin(t)
    return st * ct * (a * a - b * b) / math.sqrt(b * b * ct * ct + a * a * st * st)


def _tangent_intersections(geom: dict, a: float, b: float) -> list[float]:
    """求切线 A·x+B·y+C=0 与椭圆交点（返回 x 根；判别式应为 0）。"""
    A_, B_, C_ = geom["tangent_line"]
    cx, cy = 0.0, 0.0
    m = -A_ / B_
    k = -C_ / B_
    K = m * cx + k - cy
    qa = 1.0 / (a * a) + m * m / (b * b)
    qb = 2.0 * m * K / (b * b)
    qc = K * K / (b * b) - 1.0
    disc = qb * qb - 4.0 * qa * qc
    assert abs(disc) < 1e-9, f"切线与椭圆判别式应为 0，实际 {disc}"
    root = -qb / (2.0 * qa)
    return [cx + root]


class TestConicTangentV4:
    @pytest.mark.parametrize("t_deg", [30.0, 45.0, 60.0])
    def test_tangent_single_intersection(self, t_deg):
        geom = conic_ellipse_geometry(A, B, t_deg)
        px, py = geom["point"]
        A_, B_, C_ = geom["tangent_line"]
        # 切点 P 在切线上
        assert abs(A_ * px + B_ * py + C_) < 1e-12
        roots = _tangent_intersections(geom, A, B)
        assert roots == pytest.approx([px], abs=1e-9)
        # 判别式为 0 即单交点（二次项非零）
        assert len(roots) == 1

    @pytest.mark.parametrize("t_deg", [30.0, 45.0, 60.0])
    def test_distance_matches_independent_formula(self, t_deg):
        geom = conic_ellipse_geometry(A, B, t_deg)
        assert geom["distance"] == pytest.approx(_distance_formula(A, B, t_deg), abs=1e-12)

    @pytest.mark.parametrize("a,b", [(5.0, 3.0), (5.0, 4.9), (5.0, 1.0), (2.0, 1.5)])
    def test_max_distance_is_a_minus_b(self, a, b):
        geom = conic_ellipse_geometry(a, b, 37.7612)
        assert geom["max_distance"] == pytest.approx(a - b)
        # 取等参数角处 d = a-b
        at_max = conic_ellipse_geometry(a, b, geom["max_t_deg"])
        assert at_max["distance"] == pytest.approx(a - b, abs=1e-9)
        # 数值抽样不超过 a-b，且邻近点更小
        samples = [conic_ellipse_geometry(a, b, t)["distance"] for t in range(1, 90)]
        assert max(samples) <= a - b + 1e-9
        assert at_max["distance"] >= max(samples) - 1e-6

    def test_a5_b3_max_sample(self):
        geom = conic_ellipse_geometry(5.0, 3.0, 37.7612)
        assert geom["max_t_deg"] == pytest.approx(37.7612, abs=1e-4)
        assert geom["distance"] == pytest.approx(2.0, abs=1e-9)

    @pytest.mark.parametrize("t_deg", [30.0, 45.0, 60.0])
    def test_foot_on_l1_and_distance_perpendicular(self, t_deg):
        geom = conic_ellipse_geometry(A, B, t_deg)
        (px, py), (nx, ny) = geom["point"], geom["normal"]
        qx, qy = geom["foot"]
        A_, B_, C_ = geom["normal_line"]
        # 垂足在 l1 上
        assert abs(A_ * qx + B_ * qy + C_) < 1e-12
        # PQ 与 l1 垂直 ⇔ PQ·n = 0，且 |PQ| 就是距离读数
        assert abs((px - qx) * nx + (py - qy) * ny) < 1e-12
        assert math.hypot(px - qx, py - qy) == pytest.approx(geom["distance"], abs=1e-12)

    def test_axis_y_geometry(self):
        geom = conic_ellipse_geometry(A, B, 52.2388, axis="y")
        assert geom["distance"] == pytest.approx(2.0, abs=1e-4)
        px, py = geom["point"]
        assert abs((px / B) ** 2 + (py / A) ** 2 - 1.0) < 1e-12


class TestConicParamsV4:
    def _fig(self, **params):
        base = {
            "curve": "ellipse",
            "axis": "x",
            "a": 5,
            "b": 3,
            "points": [{"t": 37.7612, "label": "P"}],
        }
        base.update(params)
        return {"version": 1, "type": "conic", "params": base}

    def test_extensions_pass_through_and_max_distance_computed(self):
        f = validate_figure_params(
            self._fig(
                tangent={"enabled": True, "label": "l"},
                normal_through_origin={"enabled": True, "label": "l1"},
                distance={"enabled": True, "label": "d", "show_readout": True, "show_max": True},
                max_distance="a-b",
            )
        )
        p = f["params"]
        assert p["tangent"] == {"enabled": True, "label": "l"}
        assert p["normal_through_origin"] == {"enabled": True, "label": "l1"}
        assert p["distance"]["show_readout"] is True
        assert p["distance"]["show_max"] is True
        assert p["max_distance"] == pytest.approx(2.0)

    def test_invalid_max_distance_drops_extensions_but_keeps_base(self):
        f = validate_figure_params(
            self._fig(
                tangent={"enabled": True, "label": "l"},
                max_distance="a+b",
            )
        )
        p = f["params"]
        assert "tangent" not in p and "max_distance" not in p
        assert p["points"] and p["a"] == 5 and p["b"] == 3

    def test_invalid_style_drops_all_extensions(self):
        f = validate_figure_params(
            self._fig(
                tangent={"enabled": "yes"},  # 非布尔
                normal_through_origin={"enabled": True, "label": "l1"},
            )
        )
        p = f["params"]
        assert "tangent" not in p and "normal_through_origin" not in p

    def test_hyperbola_drops_extensions(self):
        f = validate_figure_params(
            {
                "version": 1,
                "type": "conic",
                "params": {
                    "curve": "hyperbola",
                    "a": 3,
                    "b": 4,
                    "tangent": {"enabled": True},
                    "max_distance": "a-b",
                },
            }
        )
        assert "tangent" not in f["params"] and "max_distance" not in f["params"]

    def test_ellipse_requires_a_gt_b(self):
        with pytest.raises(FigureParamsError, match="a > b"):
            validate_figure_params(
                {"version": 1, "type": "conic", "params": {"curve": "ellipse", "a": 3, "b": 5}}
            )

    def test_render_contains_extended_labels_and_readout(self):
        svg = render_figure(
            self._fig(
                tangent={"enabled": True, "label": "l"},
                normal_through_origin={"enabled": True, "label": "l1"},
                distance={"enabled": True, "label": "d", "show_max": True},
                max_distance="a-b",
            )
        )
        for token in (">l<", ">l1<", ">d<", ">H<", "最大 a−b = 2.00"):
            assert token in svg

    def test_preview_frame_strips_extensions(self):
        frames = derive_figure_frames(
            self._fig(
                tangent={"enabled": True, "label": "l"},
                normal_through_origin={"enabled": True, "label": "l1"},
                distance={"enabled": True, "show_max": True},
                max_distance="a-b",
            )
        )
        assert len(frames) == 2
        first = frames[0]["figure"]["params"]
        assert not any(k in first for k in ("tangent", "normal_through_origin", "distance"))
        last = frames[1]["figure"]["params"]
        assert last["tangent"]["enabled"] is True
        assert last["max_distance"] == pytest.approx(2.0)
