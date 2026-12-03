"""旅程课堂题目一致性：防止页间把主例换成另一个函数。"""

from __future__ import annotations

import json

import pytest

from app.domains.classroom.stage_router import (
    _extract_fx_bodies,
    _normalize_math_expr,
    evaluate_journey_classroom_gate,
    journey_problem_drift,
)

PROBLEM = "已知函数 f(x)=x^3-3x^2+2，求 f(x) 的单调区间和极值。"


def _slide(title: str, text: str) -> dict:
    return {"title": title, "blocks": [{"kind": "text", "text": text}], "narration": text}


def test_normalize_extracts_canonical_function():
    assert _normalize_math_expr("x^3 - 3x² + 2") == "x3-3x2+2"
    bodies = _extract_fx_bodies("解：f(x)=x^3-3x^2+2，求导。")
    assert bodies and "x^3-3x^2+2" in bodies[0]


def test_same_problem_passes():
    slide = _slide("分析导数符号", "由 f(x)=x^3-3x^2+2 得 f'(x)=3x^2-6x。")
    assert journey_problem_drift(slide, PROBLEM) is None


def test_foreign_function_is_drift():
    slide = _slide(
        "分析导数符号",
        "例题：求 f(x)=1/3x^3-1/2x^2-2x+1 的单调区间。",
    )
    drift = journey_problem_drift(slide, PROBLEM)
    assert drift and "1/3x" in drift


def test_exempt_error_analysis_may_use_counterexample():
    slide = _slide("易错辨析", "反例：f(x)=x^3 在 x=0 处导数为零但不是极值点。")
    assert journey_problem_drift(slide, PROBLEM) is None


def test_no_problem_text_never_blocks():
    slide = _slide("分析导数符号", "例题：f(x)=x^2+1。")
    assert journey_problem_drift(slide, "") is None


def test_gate_rejects_problem_drift():
    session = type(
        "S",
        (),
        {
            "status": "ready",
            "slides": [
                {"order": 1, "title": "课堂导入", "blocks": []},
                {
                    "order": 2,
                    "title": "例题精讲",
                    "blocks": [],
                    "problem_drift": "f(x)=1/3x^3",
                },
            ],
            "outlines": [{"order": 1}, {"order": 2}],
            "slide_count": 2,
            "verification": {"per_slide": [], "overall": "needs_review"},
        },
    )()
    ready, reason = evaluate_journey_classroom_gate(session)
    assert ready is False
    assert reason == "problem_drift:1"


@pytest.mark.asyncio
async def test_content_prompt_carries_unique_problem(monkeypatch):
    from app.domains.classroom import stage_router

    captured: dict[str, str] = {}

    class FakeLLM:
        async def chat(self, **kwargs):
            captured["prompt"] = kwargs["messages"][0]["content"]
            return {
                "content": json.dumps(
                    {
                        "blocks": [{"kind": "text", "text": "本页围绕唯一题目讲解"}],
                        "narration": "我们继续看这道题。",
                    }
                )
            }

    monkeypatch.setattr(
        "app.providers.router.get_model_router", lambda: FakeLLM()
    )
    outline = {
        "order": 2,
        "title": "求导",
        "key_points": ["求导"],
        "required_blocks": [],
        "figure_kind": "none",
    }
    await stage_router._gen_slide_content(outline, "", problem_text=PROBLEM)
    assert "本课唯一题目" in captured["prompt"]
    assert "x^3-3x^2+2" in captured["prompt"]
