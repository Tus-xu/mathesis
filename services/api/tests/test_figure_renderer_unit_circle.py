"""trig_unit_circle（三角函数单位圆）渲染测试（Task 10）。

覆盖：参数校验/默认值、非法 angle 拒绝、单位圆与点坐标、sin/cos 投影、
零点与单调区间高亮、确定性、渐进帧（0°/30°/90°/180°/270°）与 frame_limit、
渲染不变量。

测试通过 ``data-role`` 语义钩子定位图元（unit-circle / point / cos-projection /
sin-projection / radius / zero / interval），再按单位圆圆心与半径反算数学坐标，
保证“图上的点 = (cos θ, sin θ)”是可数值验证的事实，而不是看起来像。
"""

import base64
import math
import xml.etree.ElementTree as ET

import pytest

from app.services.figure_renderer import (
    FigureParamsError,
    check_svg_invariants,
    render_figure,
    render_figure_frames,
    validate_figure_params,
)

FIG = {
    "type": "trig_unit_circle",
    "params": {
        "angle_deg": 30,
        "show_sin": True,
        "show_cos": True,
        "highlight_zero": True,
        "highlight_intervals": True,
    },
}


def _root(svg: str) -> ET.Element:
    return ET.fromstring(svg)


def _roles(root: ET.Element, role: str) -> list[ET.Element]:
    return [el for el in root.iter() if el.get("data-role") == role]


def _texts(root: ET.Element) -> list[str]:
    return [(el.text or "").strip() for el in root.iter() if el.tag.endswith("text")]


def _unit_circle(root: ET.Element) -> tuple[float, float, float]:
    elements = _roles(root, "unit-circle")
    assert len(elements) == 1, f"应恰好有一个单位圆，实际 {len(elements)}"
    circle = elements[0]
    return float(circle.get("cx")), float(circle.get("cy")), float(circle.get("r"))


def _decode(data_uri: str) -> str:
    assert data_uri.startswith("data:image/svg+xml;base64,")
    return base64.b64decode(data_uri.split(",", 1)[1]).decode("utf-8")


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


def test_validate_defaults():
    f = validate_figure_params({"type": "trig_unit_circle", "params": {"angle_deg": 30}})
    assert f["type"] == "trig_unit_circle"
    p = f["params"]
    assert p["angle_deg"] == pytest.approx(30.0)
    assert p["show_sin"] is True
    assert p["show_cos"] is True
    assert p["highlight_zero"] is False
    assert p["highlight_intervals"] is False


def test_validate_respects_flags():
    f = validate_figure_params(
        {
            "type": "trig_unit_circle",
            "params": {
                "angle_deg": -45,
                "show_sin": False,
                "show_cos": True,
                "highlight_zero": True,
                "highlight_intervals": True,
            },
        }
    )
    p = f["params"]
    assert p["angle_deg"] == pytest.approx(-45.0)
    assert p["show_sin"] is False
    assert p["show_cos"] is True
    assert p["highlight_zero"] is True
    assert p["highlight_intervals"] is True


@pytest.mark.parametrize("bad", [None, "abc", float("nan"), float("inf"), float("-inf")])
def test_invalid_angle_rejected(bad):
    with pytest.raises(FigureParamsError):
        validate_figure_params({"type": "trig_unit_circle", "params": {"angle_deg": bad}})


# ---------------------------------------------------------------------------
# 数学正确性：单位圆、点、正弦/余弦投影
# ---------------------------------------------------------------------------


def test_unit_circle_point_and_projections():
    svg = render_figure(FIG)
    root = _root(svg)
    cx, cy, r = _unit_circle(root)
    assert r > 50

    points = _roles(root, "point")
    assert len(points) == 1
    point = points[0]
    px, py = float(point.get("cx")), float(point.get("cy"))
    rad = math.radians(30)
    assert px == pytest.approx(cx + r * math.cos(rad), abs=0.02)
    assert py == pytest.approx(cy - r * math.sin(rad), abs=0.02)
    # 点自带的数学值（cosθ, sinθ, θ）必须与角度一致
    assert float(point.get("data-angle")) == pytest.approx(30.0)
    assert float(point.get("data-cos")) == pytest.approx(math.cos(rad), abs=1e-3)
    assert float(point.get("data-sin")) == pytest.approx(math.sin(rad), abs=1e-3)

    # 余弦投影：O -> (cosθ, 0) 沿 x 轴
    cos_line = _roles(root, "cos-projection")[0]
    assert float(cos_line.get("x1")) == pytest.approx(cx, abs=0.02)
    assert float(cos_line.get("y1")) == pytest.approx(cy, abs=0.02)
    assert float(cos_line.get("x2")) == pytest.approx(px, abs=0.02)
    assert float(cos_line.get("y2")) == pytest.approx(cy, abs=0.02)

    # 正弦投影：(cosθ, 0) -> P 竖直边
    sin_line = _roles(root, "sin-projection")[0]
    assert float(sin_line.get("x1")) == pytest.approx(px, abs=0.02)
    assert float(sin_line.get("y1")) == pytest.approx(cy, abs=0.02)
    assert float(sin_line.get("x2")) == pytest.approx(px, abs=0.02)
    assert float(sin_line.get("y2")) == pytest.approx(py, abs=0.02)

    # 半径 OP：O -> P
    radius = _roles(root, "radius")[0]
    assert float(radius.get("x1")) == pytest.approx(cx, abs=0.02)
    assert float(radius.get("y1")) == pytest.approx(cy, abs=0.02)
    assert float(radius.get("x2")) == pytest.approx(px, abs=0.02)
    assert float(radius.get("y2")) == pytest.approx(py, abs=0.02)

    texts = _texts(root)
    assert "sin θ" in texts
    assert "cos θ" in texts
    assert "P" in texts
    assert "O" in texts
    assert any(t == "θ = 30°" for t in texts), texts


@pytest.mark.parametrize("angle", [0, 90, 180, 270, 390, -30])
def test_point_always_on_unit_circle(angle):
    fig = {
        "type": "trig_unit_circle",
        "params": {"angle_deg": angle, "show_sin": True, "show_cos": True},
    }
    root = _root(render_figure(fig))
    cx, cy, r = _unit_circle(root)
    px, py = (float(_roles(root, "point")[0].get(k)) for k in ("cx", "cy"))
    assert math.hypot(px - cx, py - cy) == pytest.approx(r, abs=0.02)


def test_zero_highlights_at_pm_one():
    root = _root(render_figure(FIG))
    cx, cy, r = _unit_circle(root)
    zeros = _roles(root, "zero")
    assert len(zeros) == 2
    coords = sorted((float(el.get("cx")), float(el.get("cy"))) for el in zeros)
    assert coords[0][0] == pytest.approx(cx - r, abs=0.02)
    assert coords[1][0] == pytest.approx(cx + r, abs=0.02)
    assert all(y == pytest.approx(cy, abs=0.02) for _x, y in coords)


def test_zero_highlights_off_by_default():
    fig = {"type": "trig_unit_circle", "params": {"angle_deg": 30}}
    assert _roles(_root(render_figure(fig)), "zero") == []


def test_interval_highlights_sin_monotonic_halves():
    root = _root(render_figure(FIG))
    intervals = _roles(root, "interval")
    assert {el.get("data-interval") for el in intervals} == {"increasing", "decreasing"}
    texts = _texts(root)
    assert "sin 递增" in texts
    assert "sin 递减" in texts


def test_interval_highlights_off_by_default():
    fig = {"type": "trig_unit_circle", "params": {"angle_deg": 30}}
    assert _roles(_root(render_figure(fig)), "interval") == []


# ---------------------------------------------------------------------------
# 确定性与帧序列
# ---------------------------------------------------------------------------


def test_determinism_same_params_same_svg():
    assert render_figure(FIG) == render_figure(FIG)
    assert render_figure_frames(FIG) == render_figure_frames(FIG)


def test_frames_cover_key_angles_with_labels():
    payload = render_figure_frames(FIG)
    assert len(payload["frames"]) == 5
    expected = [0, 30, 90, 180, 270]
    assert [fr["label"] for fr in payload["frames"]] == [f"θ = {a}°" for a in expected]

    for frame, angle in zip(payload["frames"], expected, strict=True):
        root = _root(_decode(frame["data_uri"]))
        cx, cy, r = _unit_circle(root)
        px, py = (float(_roles(root, "point")[0].get(k)) for k in ("cx", "cy"))
        rad = math.radians(angle)
        assert px == pytest.approx(cx + r * math.cos(rad), abs=0.02), frame["label"]
        assert py == pytest.approx(cy - r * math.sin(rad), abs=0.02), frame["label"]


def test_frame_limit_truncates():
    payload = render_figure_frames(FIG, frame_limit=2)
    assert len(payload["frames"]) == 2
    assert payload["frames"][0]["label"] == "θ = 0°"


def test_render_invariants_no_fatal():
    svg = render_figure(FIG)
    problems = check_svg_invariants(FIG, svg)
    assert not [p for p in problems if p["severity"] == "fatal"], problems


def test_hidden_sin_cos_projections_absent():
    fig = {
        "type": "trig_unit_circle",
        "params": {"angle_deg": 30, "show_sin": False, "show_cos": False},
    }
    root = _root(render_figure(fig))
    assert _roles(root, "sin-projection") == []
    assert _roles(root, "cos-projection") == []
