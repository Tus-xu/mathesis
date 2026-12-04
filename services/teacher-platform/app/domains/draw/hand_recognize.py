"""手写公式识别：教师笔迹 → 视觉模型（deepseek-flash）→ 可审查 LaTeX。

不是独立 OCR sidecar：复用 `LlmGateway.vision`，在 `active_profile=deepseek` 下由
`resolve_route("vision")` 解析到 `model_deepseek`（默认 deepseek-flash，原生图片输入）。

红线：
- 识别结果只进入 MathField 供教师审查，**不直接定稿/入课件**；
- 模型看不清时返回空 latex，禁止编造；服务不可用返回显式错误，不返回假结果；
- 笔迹坐标只在本进程栅格化为白底黑线 PNG，不接受任意 URL（防 SSRF）。
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
from typing import Any

from PIL import Image, ImageDraw

MAX_STROKES = 80
MAX_POINTS = 6000
MAX_POINT_COORD = 20_000.0
MAX_LATEX_CHARS = 500
MAX_IMAGE_BYTES = 4 * 1024 * 1024
RENDER_WIDTH = 960
RENDER_HEIGHT = 480

_JSON_RE = re.compile(r"\{.*\}", re.S)
_FENCE_RE = re.compile(r"^```(?:json|latex|tex)?\s*|\s*```$", re.I)
_EMPTY_LATEX = frozenset(
    {"", "$", "$$", r"\[", r"\]", r"\(", r"\)", "n/a", "na", "none", "null", "无法识别", "看不清", "未识别"}
)


class StrokeError(ValueError):
    """笔迹坐标不合法（客户端可修正）。"""


def normalize_strokes(raw: Any) -> list[list[tuple[float, float]]]:
    """校验并归一化 `[[[x,y], ...], ...]`；保留单点点按（小数点/点乘），但整体至少 2 点。"""
    if not isinstance(raw, list) or not raw:
        raise StrokeError("没有可识别的笔迹，请先手写公式")
    if len(raw) > MAX_STROKES:
        raise StrokeError("笔迹过多，请清空后分次识别")
    out: list[list[tuple[float, float]]] = []
    total = 0
    for stroke in raw:
        if not isinstance(stroke, (list, tuple)):
            raise StrokeError("笔迹坐标格式不正确")
        points: list[tuple[float, float]] = []
        for point in stroke:
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                raise StrokeError("笔迹坐标格式不正确")
            try:
                x, y = float(point[0]), float(point[1])
            except (TypeError, ValueError, OverflowError) as exc:
                raise StrokeError("笔迹坐标必须是数字") from exc
            if not (math.isfinite(x) and math.isfinite(y)):
                raise StrokeError("笔迹坐标包含非法数值")
            if abs(x) > MAX_POINT_COORD or abs(y) > MAX_POINT_COORD:
                raise StrokeError("笔迹坐标超出画布范围")
            total += 1
            if total > MAX_POINTS:
                raise StrokeError("笔迹点过多，请清空后分次识别")
            points.append((x, y))
        if points:
            out.append(points)
    if not out or sum(len(stroke) for stroke in out) < 2:
        raise StrokeError("没有可识别的笔迹，请先手写公式")
    return out


def render_strokes_png(
    strokes: list[list[tuple[float, float]]],
    *,
    width: int = RENDER_WIDTH,
    height: int = RENDER_HEIGHT,
) -> bytes:
    """白底黑线渲染笔迹为 PNG（保留原始宽高比，留 40px 边距）。"""
    xs = [p[0] for stroke in strokes for p in stroke]
    ys = [p[1] for stroke in strokes for p in stroke]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max_x - min_x
    span_y = max_y - min_y
    if span_x < 2 and span_y < 2:
        raise StrokeError("笔迹范围过小，请写大一点")
    span_x = max(span_x, 1.0)
    span_y = max(span_y, 1.0)
    pad = 40
    scale = min((width - 2 * pad) / span_x, (height - 2 * pad) / span_y)
    if not math.isfinite(scale) or scale <= 0:
        raise StrokeError("笔迹范围异常，无法生成识别图片")
    drawn_w = span_x * scale
    drawn_h = span_y * scale
    offset_x = (width - drawn_w) / 2
    offset_y = (height - drawn_h) / 2

    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    line_width = min(12, max(3, int(round(5 * max(1.0, scale / 2)))))
    for stroke in strokes:
        pts = [(offset_x + (x - min_x) * scale, offset_y + (y - min_y) * scale) for x, y in stroke]
        if len(pts) == 1:
            x, y = pts[0]
            r = line_width
            draw.ellipse((x - r, y - r, x + r, y + r), fill="black")
        else:
            draw.line(pts, fill="black", width=line_width, joint="curve")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def strokes_to_data_url(strokes: Any) -> tuple[str, int]:
    """笔迹 → PNG data URL；返回 (data_url, 有效笔数)。"""
    normalized = normalize_strokes(strokes)
    png = render_strokes_png(normalized)
    if len(png) > MAX_IMAGE_BYTES:
        raise StrokeError("识别图片过大，请清空后分次识别")
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii"), len(normalized)


def parse_latex_payload(text: str) -> tuple[str, float]:
    """从模型输出解析 `(latex, confidence)`；只接受 JSON 或纯 LaTeX，禁止编造。"""
    raw = _FENCE_RE.sub("", (text or "").strip()).strip()
    if not raw:
        raise ValueError("视觉模型返回空内容")
    latex = ""
    confidence = 0.0
    payload_found = False
    match = _JSON_RE.search(raw)
    if match:
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            payload_found = True
            raw_latex = payload.get("latex")
            latex = raw_latex.strip() if isinstance(raw_latex, str) else ""
            try:
                confidence = float(payload.get("confidence") or 0.0)
            except (TypeError, ValueError, OverflowError):
                confidence = 0.0
    if not latex and not payload_found:
        # 容错：模型完全没按 JSON 输出时，允许整段就是 LaTeX；JSON 解析过但
        # latex 为空，说明模型明确拒识，绝不能把整段 JSON/note 当公式返回。
        candidate = raw.splitlines()[0].strip()
        if (
            candidate
            and not candidate.startswith("{")
            and ("\\" in candidate or "^" in candidate or "_" in candidate or "=" in candidate)
        ):
            latex = candidate
            confidence = 0.5
    latex = _strip_math_delimiters(latex)
    compact = latex.strip()
    normalized = re.sub(r"[\s。.!！,，]+$", "", compact).lower()
    if (
        normalized in _EMPTY_LATEX
        or compact.startswith(("无法识别", "看不清", "未识别", "图中没有公式", "没有公式"))
    ):
        raise ValueError("没有识别出可用公式，请写大一点或改用公式键盘")
    if len(latex) > MAX_LATEX_CHARS:
        raise ValueError("识别结果过长，请分次识别")
    if not math.isfinite(confidence):
        confidence = 0.0
    return latex, max(0.0, min(1.0, confidence))


def _strip_math_delimiters(latex: str) -> str:
    s = latex.strip()
    for left, right in (("$$", "$$"), ("$", "$"), (r"\[", r"\]"), (r"\(", r"\)")):
        if s.startswith(left) and s.endswith(right) and len(s) > len(left) + len(right):
            return s[len(left) : -len(right)].strip()
    return s


def build_prompt(hint: str | None = None) -> str:
    hint_text = (hint or "").strip()[:80]
    return (
        "你是高中数学教师的手写公式识别器。图片是白底黑字的手写数学公式/符号。\n"
        "只输出一个严格 JSON 对象，不要 Markdown 代码围栏、不要解释：\n"
        '{"latex":"...", "confidence":0.0}\n'
        "要求：\n"
        "1. latex 使用标准 LaTeX，不要加 $ 或 \\( \\) 定界符；保留分式、根号、上下标、希腊字母。\n"
        "2. 只识别图片中真实存在的公式，不补全、不猜测、不改成更漂亮的公式。\n"
        "3. 看不清、图片为空或不是公式时，latex 返回空字符串、confidence 不高于 0.3。\n"
        f"教师提示：{hint_text or '（无）'}"
    )


def provider_error_message(exc: BaseException) -> str:
    """把供应商异常映射为教师可读、无堆栈的产品文案。"""
    try:
        from app.llm.gateway import GatewayNotConfigured

        if isinstance(exc, GatewayNotConfigured):
            return "视觉模型未配置，暂时无法识别；请改用公式键盘/插入笔迹图片"
    except Exception:  # noqa: BLE001 - 仅用于错误分类
        pass
    if isinstance(exc, TimeoutError):
        return "识别超时，请稍后重试或简化笔迹"
    text = str(exc).lower()
    if (
        "insufficient balance" in text
        or "insufficient_balance" in text
        or "402" in text
        or "quota" in text
        or "额度" in text
    ):
        return "视觉模型额度不足，暂时无法识别；请充值后重试，或改用公式键盘/插入笔迹图片"
    if "timeout" in text or "timed out" in text:
        return "识别超时，请稍后重试或简化笔迹"
    if "not configured" in text or "gatewaynotconfigured" in text or "未配置 llm" in text:
        return "视觉模型未配置，暂时无法识别；请改用公式键盘/插入笔迹图片"
    if "does not support" in text or "not found" in text or "404" in text:
        return "视觉模型当前不可用，暂时无法识别；请改用公式键盘/插入笔迹图片"
    return "识别服务暂时不可用，请稍后重试或改用公式键盘"
