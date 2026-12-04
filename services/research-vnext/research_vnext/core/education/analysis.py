"""RV19 · 教育科研确定性分析引擎（纯函数）。

本模块把 8000 快照 payload 中的聚合（``kps`` / ``errors`` / ``gaps`` / ``trend``）
转换成稳定、可解释的分析结果。铁律：

- **纯函数**：不访问数据库、不调用 LLM、不写路由、不修改入参。
- **小样本不结论**：``n < 30`` 或 ``count < 30`` 的条目一律排除；
  过滤后为空则返回 ``status="insufficient"`` 且 ``series=[]``。
- **结果结构固定**：``{kind, status, summary, series, findings, limitations}``，
  Task 4 直接将结果存入 ``EducationAnalysisRow.result``。
- **未知 kind 立即失败**：抛 ``UnknownAnalysisKind``，绝不静默降级。

所有数值判断都走 :func:`_as_number`，坏数据按 0 处理并被小样本规则排除，
不会把字符串拼进排序键或百分比分母。
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "ANALYSIS_KINDS",
    "MIN_SAMPLE",
    "STATUS_INSUFFICIENT",
    "STATUS_OK",
    "UnknownAnalysisKind",
    "run_analysis",
]

#: 封闭分析类型词表（与 Task 4 路由、Task 10 图表一一对应）。
ANALYSIS_KINDS = ("gaps", "mastery", "errors", "trend")

#: 最小样本量。低于该值的条目不得进入结论。
MIN_SAMPLE = 30

STATUS_OK = "ok"
STATUS_INSUFFICIENT = "insufficient"

_INSUFFICIENT_SUMMARY = "输入数据为空或样本量不足，未形成可信分析结论。"
_CORRELATION_LIMITATION = "本分析基于聚合数据的相关性观察，不构成因果结论。"


class UnknownAnalysisKind(Exception):
    """请求了未在 :data:`ANALYSIS_KINDS` 中声明的分析类型。"""

    def __init__(self, kind: Any) -> None:
        self.kind = kind
        super().__init__(
            f"unknown analysis kind: {kind!r}; expected one of {ANALYSIS_KINDS}"
        )


def _as_number(value: Any) -> float:
    """把聚合值安全转成 float；缺失/非法值按 0 处理。"""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def _list_items(value: Any) -> list[Any]:
    """聚合条目的容器必须是 list/tuple；其它形状按空列表处理。"""
    return list(value) if isinstance(value, (list, tuple)) else []


def _dict_items(value: Any) -> list[dict[str, Any]]:
    """只保留对象条目。

    坏数据（字符串 / null / 嵌套数组等）既不能进入结论，也不能让
    `dict(item)` / `item.get(...)` 抛异常变成 HTTP 500；它们计入 "dropped"。
    """
    return [item for item in _list_items(value) if isinstance(item, dict)]


def _insufficient(kind: str, *, dropped: int = 0) -> dict[str, Any]:
    limitations = ["输入数据为空或条目样本量不足（n<30 / count<30），不输出结论。"]
    if dropped:
        limitations.append(f"已排除 {dropped} 条样本不足的记录。")
    return {
        "kind": kind,
        "status": STATUS_INSUFFICIENT,
        "summary": _INSUFFICIENT_SUMMARY,
        "series": [],
        "findings": [],
        "limitations": limitations,
    }


def _ok(
    kind: str,
    *,
    summary: str,
    series: list[dict[str, Any]],
    findings: list[str],
    limitations: list[str],
) -> dict[str, Any]:
    return {
        "kind": kind,
        "status": STATUS_OK,
        "summary": summary,
        "series": series,
        "findings": findings,
        "limitations": limitations,
    }


def _dropped_limitation(dropped: int) -> list[str]:
    if not dropped:
        return []
    return [f"已排除 {dropped} 条样本量不足（n<30 / count<30）的记录。"]


# --------------------------------------------------------------------------
# gaps
# --------------------------------------------------------------------------


def _analyse_gaps(aggregates: dict[str, Any]) -> dict[str, Any]:
    raw_all = _list_items(aggregates.get("gaps"))
    raw = _dict_items(raw_all)
    eligible = [
        dict(item)
        for item in raw
        if _as_number(item.get("count")) >= MIN_SAMPLE
    ]
    dropped = len(raw_all) - len(eligible)
    if not eligible:
        return _insufficient("gaps", dropped=dropped)

    eligible.sort(
        key=lambda item: (
            -_as_number(item.get("gap")),
            -_as_number(item.get("count")),
            str(item.get("from", "")),
            str(item.get("to", "")),
        )
    )

    top = eligible[0]
    summary = (
        f"识别到 {len(eligible)} 个样本充足的先修缺口，"
        f"最大缺口为 {top.get('from')} → {top.get('to')}"
        f"（gap={_as_number(top.get('gap')):.2f}，样本 {int(_as_number(top.get('count')))}）。"
    )
    findings = [
        f"{item.get('from')} → {item.get('to')}：先修缺口 "
        f"{_as_number(item.get('gap')):.2f}，样本 {int(_as_number(item.get('count')))}。"
        for item in eligible[:3]
    ]
    limitations = _dropped_limitation(dropped) + [_CORRELATION_LIMITATION]
    return _ok(
        "gaps",
        summary=summary,
        series=eligible,
        findings=findings,
        limitations=limitations,
    )


# --------------------------------------------------------------------------
# mastery
# --------------------------------------------------------------------------


def _analyse_mastery(aggregates: dict[str, Any]) -> dict[str, Any]:
    raw_all = _list_items(aggregates.get("kps"))
    raw = _dict_items(raw_all)
    eligible = [
        dict(item)
        for item in raw
        if _as_number(item.get("n")) >= MIN_SAMPLE
    ]
    dropped = len(raw_all) - len(eligible)
    if not eligible:
        return _insufficient("mastery", dropped=dropped)

    # 掌握度升序：最薄弱的知识点排在最前。
    eligible.sort(
        key=lambda item: (
            _as_number(item.get("mastery")),
            str(item.get("code", "")),
            str(item.get("name", "")),
        )
    )

    weakest = eligible[0]
    summary = (
        f"{len(eligible)} 个知识点样本充足，最薄弱的是 "
        f"{weakest.get('name') or weakest.get('code')}"
        f"（掌握度 {_as_number(weakest.get('mastery')):.2f}，样本 "
        f"{int(_as_number(weakest.get('n')))}）。"
    )
    findings = [
        f"{item.get('name') or item.get('code')}"
        f"（{item.get('code')}）：掌握度 {_as_number(item.get('mastery')):.2f}，"
        f"样本 {int(_as_number(item.get('n')))}。"
        for item in eligible[:3]
    ]
    limitations = _dropped_limitation(dropped) + [_CORRELATION_LIMITATION]
    return _ok(
        "mastery",
        summary=summary,
        series=eligible,
        findings=findings,
        limitations=limitations,
    )


# --------------------------------------------------------------------------
# errors
# --------------------------------------------------------------------------


def _analyse_errors(aggregates: dict[str, Any]) -> dict[str, Any]:
    raw_all = _list_items(aggregates.get("errors"))
    raw = _dict_items(raw_all)
    eligible = [
        dict(item)
        for item in raw
        if _as_number(item.get("count")) >= MIN_SAMPLE
    ]
    dropped = len(raw_all) - len(eligible)
    if not eligible:
        return _insufficient("errors", dropped=dropped)

    total = sum(_as_number(item.get("count")) for item in eligible)
    for item in eligible:
        count = _as_number(item.get("count"))
        item["count"] = int(count) if count.is_integer() else count
        item["percentage"] = round(count / total * 100, 1) if total else 0.0

    eligible.sort(
        key=lambda item: (
            -_as_number(item.get("count")),
            str(item.get("type", "")),
        )
    )

    top = eligible[0]
    summary = (
        f"{len(eligible)} 类错误样本充足，最高频的是 {top.get('type')}"
        f"（{int(_as_number(top.get('count')))} 次，占 {top['percentage']}%）。"
    )
    findings = [
        f"{item.get('type')}：{int(_as_number(item.get('count')))} 次，"
        f"占 {item['percentage']}%。"
        for item in eligible[:3]
    ]
    limitations = _dropped_limitation(dropped) + [_CORRELATION_LIMITATION]
    return _ok(
        "errors",
        summary=summary,
        series=eligible,
        findings=findings,
        limitations=limitations,
    )


# --------------------------------------------------------------------------
# trend
# --------------------------------------------------------------------------


def _analyse_trend(aggregates: dict[str, Any]) -> dict[str, Any]:
    trend = aggregates.get("trend")
    if not isinstance(trend, dict):
        trend = {}
    labels_raw = trend.get("labels")
    labels = list(labels_raw) if isinstance(labels_raw, (list, tuple)) else []
    raw_series = _list_items(trend.get("series"))

    # trend 的 series 条目若显式携带 n，则同样遵守最小样本规则。
    # 非对象条目（字符串 / null / 数组）只计入 dropped，绝不触发属性访问异常。
    eligible: list[dict[str, Any]] = []
    for item in raw_series:
        if not isinstance(item, dict):
            continue
        if "n" in item and _as_number(item.get("n")) < MIN_SAMPLE:
            continue
        values_raw = item.get("values")
        eligible.append(
            {
                "name": item.get("name"),
                "values": list(values_raw) if isinstance(values_raw, (list, tuple)) else [],
                # 统一返回结构没有顶层 labels，因此在每条曲线上保留，
                # Task 10 的 TrendChart 可直接读取。
                "labels": list(labels),
            }
        )
    dropped = len(raw_series) - len(eligible)

    if not labels or not eligible:
        return _insufficient("trend", dropped=dropped)

    summary = (
        f"趋势数据覆盖 {len(labels)} 个时间点、{len(eligible)} 条曲线。"
    )
    findings = [
        f"{item['name']}：{len(item['values'])} 个观测值。"
        for item in eligible[:3]
    ]
    limitations = _dropped_limitation(dropped) + [_CORRELATION_LIMITATION]
    return _ok(
        "trend",
        summary=summary,
        series=eligible,
        findings=findings,
        limitations=limitations,
    )


_ANALYSERS = {
    "gaps": _analyse_gaps,
    "mastery": _analyse_mastery,
    "errors": _analyse_errors,
    "trend": _analyse_trend,
}


def run_analysis(
    kind: str,
    aggregates: dict[str, Any],
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对聚合快照执行一次确定性分析。

    Parameters
    ----------
    kind:
        :data:`ANALYSIS_KINDS` 之一；其它值抛 :class:`UnknownAnalysisKind`。
    aggregates:
        8000 快照 payload 的聚合字段（``kps`` / ``errors`` / ``gaps`` / ``trend``）。
        本函数不修改该对象。
    params:
        预留参数；v1 不参与计算，仅为 Task 4 的持久化契约保留。

    Returns
    -------
    dict
        固定结构 ``{kind, status, summary, series, findings, limitations}``。
    """
    if kind not in ANALYSIS_KINDS:
        raise UnknownAnalysisKind(kind)

    analyser = _ANALYSERS[kind]
    # 只读取，不写回；拷贝一层以隔离调用方。顶层不是对象时按空聚合处理，
    # 由各 analyser 返回 insufficient，而不是 `dict(...)` 抛 500。
    safe_aggregates = dict(aggregates) if isinstance(aggregates, dict) else {}
    return analyser(safe_aggregates)
