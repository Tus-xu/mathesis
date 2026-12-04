"""RV19 · 教育科研确定性分析引擎单元测试（先红后绿）。

覆盖 Task 3 契约：

- 四种 kind：gaps / mastery / errors / trend
- 空输入 → ``status="insufficient"`` 且 ``series == []``
- 小样本过滤：``n < 30`` / ``count < 30`` 一律排除
- 未知 kind → ``UnknownAnalysisKind``
- 返回结构固定为 ``{kind, status, summary, series, findings, limitations}``
- 纯函数：不修改调用方传入的 aggregates
"""

from __future__ import annotations

import copy

import pytest

from research_vnext.core.education.analysis import (
    ANALYSIS_KINDS,
    UnknownAnalysisKind,
    run_analysis,
)


EXPECTED_KEYS = {"kind", "status", "summary", "series", "findings", "limitations"}


def test_analysis_kinds_are_closed() -> None:
    assert ANALYSIS_KINDS == ("gaps", "mastery", "errors", "trend")


def test_gaps_sorts_and_drops_small_samples() -> None:
    result = run_analysis(
        "gaps",
        {
            "gaps": [
                {"from": "A", "to": "B", "gap": 0.2, "count": 12},
                {"from": "C", "to": "D", "gap": 0.4, "count": 80},
            ]
        },
    )
    assert result["status"] == "ok"
    assert [x["from"] for x in result["series"]] == ["C"]
    assert result["series"][0]["count"] == 80


def test_empty_aggregates_is_insufficient() -> None:
    result = run_analysis("mastery", {"kps": []})
    assert result["status"] == "insufficient"
    assert result["series"] == []


def test_mastery_sorts_ascending_and_drops_small_samples() -> None:
    result = run_analysis(
        "mastery",
        {
            "kps": [
                {"code": "K1", "name": "一次函数", "mastery": 0.55, "n": 40},
                {"code": "K2", "name": "二次函数", "mastery": 0.21, "n": 120},
                {"code": "K3", "name": "反比例函数", "mastery": 0.05, "n": 9},
            ]
        },
    )
    assert result["status"] == "ok"
    assert [x["code"] for x in result["series"]] == ["K2", "K1"]
    assert all(x["code"] != "K3" for x in result["series"])


def test_errors_sorts_by_count_and_reports_percentage() -> None:
    result = run_analysis(
        "errors",
        {
            "errors": [
                {"type": "calculation", "count": 10},
                {"type": "sign", "count": 60},
                {"type": "concept", "count": 40},
            ]
        },
    )
    assert result["status"] == "ok"
    assert [x["type"] for x in result["series"]] == ["sign", "concept"]
    assert result["series"][0]["percentage"] == 60.0
    assert result["series"][1]["percentage"] == 40.0


def test_trend_preserves_labels_and_series() -> None:
    payload = {
        "trend": {
            "labels": ["W1", "W2", "W3"],
            "series": [{"name": "平均掌握度", "values": [0.42, 0.51, 0.63]}],
        }
    }
    result = run_analysis("trend", payload)
    assert result["status"] == "ok"
    assert result["series"][0]["name"] == "平均掌握度"
    assert result["series"][0]["values"] == [0.42, 0.51, 0.63]
    assert result["series"][0]["labels"] == ["W1", "W2", "W3"]


def test_trend_empty_is_insufficient() -> None:
    result = run_analysis("trend", {"trend": {"labels": [], "series": []}})
    assert result["status"] == "insufficient"
    assert result["series"] == []


def test_unknown_kind_raises() -> None:
    with pytest.raises(UnknownAnalysisKind):
        run_analysis("correlation", {"kps": []})


def test_result_shape_is_stable_for_every_kind() -> None:
    samples = {
        "gaps": {"gaps": [{"from": "A", "to": "B", "gap": 0.4, "count": 50}]},
        "mastery": {"kps": [{"code": "K1", "name": "X", "mastery": 0.3, "n": 50}]},
        "errors": {"errors": [{"type": "sign", "count": 50}]},
        "trend": {
            "trend": {"labels": ["W1"], "series": [{"name": "s", "values": [1]}]}
        },
    }
    for kind in ANALYSIS_KINDS:
        result = run_analysis(kind, samples[kind])
        assert set(result.keys()) == EXPECTED_KEYS
        assert result["kind"] == kind
        assert result["status"] in {"ok", "insufficient"}
        assert isinstance(result["summary"], str) and result["summary"]
        assert isinstance(result["series"], list)
        assert isinstance(result["findings"], list)
        assert isinstance(result["limitations"], list)


def test_does_not_mutate_input_aggregates() -> None:
    aggregates = {
        "gaps": [
            {"from": "A", "to": "B", "gap": 0.2, "count": 12},
            {"from": "C", "to": "D", "gap": 0.4, "count": 80},
        ]
    }
    snapshot = copy.deepcopy(aggregates)
    run_analysis("gaps", aggregates)
    assert aggregates == snapshot


# --------------------------------------------------------------------------
# 坏输入防护（final review M1）：结构错误的 aggregates 只能 insufficient，
# 不能因 `dict(item)` / `item.get(...)` 抛异常变成 HTTP 500。
# --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["gaps", "mastery", "errors"])
def test_malformed_items_are_insufficient_not_crash(kind: str) -> None:
    result = run_analysis(
        kind,
        {
            "gaps": ["not-a-dict", None, 42, {"count": 80, "from": "A", "to": "B", "gap": 0.3}],
            "kps": ["not-a-dict", None, {"n": 50, "code": "K1", "mastery": 0.4}],
            "errors": ["not-a-dict", {"count": 80, "type": "sign"}],
        },
    )
    # 每条 kind 都能读到对应的合法条目，且坏条目被安全丢弃。
    assert result["status"] == "ok"
    assert len(result["series"]) == 1
    assert result["limitations"]


@pytest.mark.parametrize("kind", ["gaps", "mastery", "errors"])
def test_all_malformed_items_are_insufficient(kind: str) -> None:
    result = run_analysis(kind, {kind: ["x", None, 3.14, []]})
    assert result["status"] == "insufficient"
    assert result["series"] == []


def test_non_list_aggregate_container_is_insufficient() -> None:
    result = run_analysis("mastery", {"kps": {"code": "K1", "n": 100}})
    assert result["status"] == "insufficient"
    assert result["series"] == []


def test_non_dict_aggregates_is_insufficient() -> None:
    result = run_analysis("gaps", ["not", "a", "mapping"])  # type: ignore[arg-type]
    assert result["status"] == "insufficient"
    assert result["series"] == []


def test_trend_malformed_series_is_insufficient_not_crash() -> None:
    result = run_analysis("trend", {"trend": {"labels": ["W1"], "series": ["x", None, 1]}})
    assert result["status"] == "insufficient"
    assert result["series"] == []


def test_trend_non_dict_trend_is_insufficient() -> None:
    result = run_analysis("trend", {"trend": ["x"]})
    assert result["status"] == "insufficient"
    assert result["series"] == []
