"""手写公式识别：笔迹栅格化 / LaTeX 解析 / 产品化错误。"""

from __future__ import annotations

import pytest

from app.domains.draw.hand_recognize import (
    StrokeError,
    build_prompt,
    normalize_strokes,
    parse_latex_payload,
    provider_error_message,
    render_strokes_png,
    strokes_to_data_url,
)


def test_normalize_and_render_strokes_png():
    strokes = normalize_strokes([[[0, 0], [40, 80], [90, 10]]])
    png = render_strokes_png(strokes)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png) > 200
    data_url, count = strokes_to_data_url([[[0, 0], [40, 80], [90, 10]]])
    assert data_url.startswith("data:image/png;base64,")
    assert count == 1


def test_normalize_rejects_empty_or_count_only():
    with pytest.raises(StrokeError):
        normalize_strokes(3)
    with pytest.raises(StrokeError):
        normalize_strokes([])
    with pytest.raises(StrokeError):
        normalize_strokes([[[1, 1]]])  # 单点笔触本身不构成公式
    # 小数点/点乘是单点笔触：与真实笔画组合时必须保留。
    assert len(normalize_strokes([[[5, 5]], [[0, 0], [10, 10]]])) == 2


def test_parse_json_latex_and_confidence():
    latex, confidence = parse_latex_payload('{"latex":"\\\\frac{x^2}{a^2}+\\\\frac{y^2}{b^2}=1","confidence":0.93}')
    assert latex.startswith("\\frac")
    assert confidence == 0.93


def test_parse_fenced_and_delimited_latex():
    latex, confidence = parse_latex_payload('```json\n{"latex":"$x^2+1$","confidence":2}\n```')
    assert latex == "x^2+1"
    assert confidence == 1.0


def test_parse_raw_latex_fallback():
    latex, confidence = parse_latex_payload(r"x^{2}+y^{2}=1")
    assert latex == "x^{2}+y^{2}=1"
    assert confidence == 0.5


def test_parse_rejects_empty_model_result():
    with pytest.raises(ValueError):
        parse_latex_payload('{"latex":"","confidence":0.2}')
    with pytest.raises(ValueError):
        parse_latex_payload("看不清")
    # 模型明确拒识、但 note 里含 ^/\ 时，绝不能把整段 JSON 当 latex。
    with pytest.raises(ValueError):
        parse_latex_payload('{"latex":"","confidence":0.2,"note":"可能是 x^2"}')


def test_parse_keeps_inequalities_and_clamps_nonfinite_confidence():
    latex, confidence = parse_latex_payload('{"latex":"x<3","confidence":0.95}')
    assert latex == "x<3"
    assert confidence == 0.95
    _, nan_conf = parse_latex_payload('{"latex":"x^2","confidence":NaN}')
    assert nan_conf == 0.0
    _, huge_conf = parse_latex_payload('{"latex":"x^2","confidence":1e400}')
    assert 0.0 <= huge_conf <= 1.0


def test_tiny_stroke_span_is_rejected_instead_of_blob():
    with pytest.raises(StrokeError):
        render_strokes_png(normalize_strokes([[[1.0, 1.0], [1.001, 1.001]]]))


def test_provider_error_messages_are_productized():
    assert "额度不足" in provider_error_message(RuntimeError("Error code: 402 - Insufficient Balance"))
    assert "超时" in provider_error_message(TimeoutError("request timed out"))
    assert "不可用" in provider_error_message(RuntimeError("model does not support this feature"))


def test_prompt_carries_hint_without_provider_leak():
    prompt = build_prompt("椭圆标准方程")
    assert "椭圆标准方程" in prompt
    assert "只输出一个严格 JSON" in prompt
