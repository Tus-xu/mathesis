"""annotate 画布分词：数学符号不得被静默丢弃。

历史缺陷：`_TOKEN_RE.findall` 只匹配字面量里的字符类，`√` 不在其中，
于是“√7 倍”在画布上变成“7 倍”、“2√2”变成“22”，题干语义被改写。
分词必须满足“所有非空白字符都出现在 token 里”的保真不变量。
"""

from __future__ import annotations

from app.skills.socratic_solver.backtrack import _parse_first_json
import asyncio
import json

from app.skills.socratic_solver.ix_materials import (
    _conic_term_conflict,
    _quote_to_token_span,
    _selfex_valid,
    build_annotate_tokens_spec,
    tokenize_question,
)


def _compact(text: str) -> str:
    return "".join((text or "").split())


def test_radical_is_kept_and_attached_to_its_number() -> None:
    q = "若双曲线 C 的虚轴长为实轴长的 √7 倍，则 C 的离心率为（ ） A. √2  B. 2  C. √7  D. 2√2"
    tokens = tokenize_question(q)
    assert "√7" in tokens
    assert "√2" in tokens
    assert _compact("".join(tokens)) == _compact(q)


def test_any_visible_math_character_survives_tokenization() -> None:
    q = "已知 α∈(0,π)，且 sin α=±1/2，求 ∠A 的度数（90°）与 ∫₀¹ x² dx。"
    tokens = tokenize_question(q)
    assert _compact("".join(tokens)) == _compact(q)
    for ch in "απ±∠°∫₀¹²":
        assert ch in "".join(tokens)


def test_parse_first_json_ignores_trailing_model_text() -> None:
    # 模型真实输出：一个完整对象后面又跟了一段 JSON/说明；贪婪正则会报 Extra data
    assert _parse_first_json('{"title":"t"}\n{"extra":1}') == {"title": "t"}
    assert _parse_first_json('说明 [1, 2] 结束') == [1, 2]
    assert _parse_first_json("没有 JSON") is None


def test_quote_to_token_span_maps_grounded_quote() -> None:
    tokens = ["若双曲线", "C", "的虚轴长", "为实轴长的", "√7", "倍", "，", "求离心率"]
    assert _quote_to_token_span(tokens, "虚轴长为实轴长的√7倍") == [2, 6]
    assert _quote_to_token_span(tokens, "离心率") == [7, 8]
    assert _quote_to_token_span(tokens, "题干里没有") is None


def test_annotate_uses_llm_tokens_and_grounded_targets() -> None:
    question = "若双曲线 C 的虚轴长为实轴长的 √7 倍，求离心率"
    tokens = ["若双曲线", "C", "的虚轴长", "为实轴长的", "√7", "倍", "，", "求离心率"]
    payload = {
        "tokens": tokens,
        "targets": [
            {"quote": "虚轴长为实轴长的√7倍", "kind": "given", "label": "轴长倍数"},
            {"quote": "离心率", "kind": "goal", "label": "要求的量"},
        ],
    }

    async def chat(*args, **kwargs):
        return json.dumps(payload, ensure_ascii=False)

    async def main():
        spec = await build_annotate_tokens_spec(
            chat,
            question,
            plan={},
            current_step=1,
            reading_plan={
                "reading_lead": "先看轴长关系。",
                "reading_task": "圈出轴长倍数与离心率",
                "reading_focus": ["轴长倍数", "离心率"],
            },
        )
        assert spec is not None
        assert spec["canvas"]["tokens"] == tokens
        assert spec["targets_hint"] == ["轴长倍数", "要求的量"]
        assert spec["_targets"] == [[2, 6], [7, 8]]
        assert spec["n_expected"] == 2

    asyncio.run(main())


def test_selfex_rejects_wrong_conic_and_axis_terms() -> None:
    stem = "若双曲线 C 的虚轴长为实轴长的 √7 倍，求离心率"
    assert _conic_term_conflict(stem, "椭圆离心率定义为焦距与长轴长之比")
    assert not _conic_term_conflict(stem, "双曲线离心率定义为焦距与实轴长之比")
    valid = {
        "stem": "为什么 e=c/a？",
        "options": [
            {"text": "双曲线离心率定义为焦距与实轴长之比", "correct": True},
            {"text": "把 c/a 当成短轴与长轴之比", "correct": False},
        ],
    }
    assert _selfex_valid(valid, stem)
    invalid = {
        "stem": "为什么 e=c/a？",
        "options": [
            {"text": "椭圆离心率定义为焦距与长轴长之比", "correct": True},
            {"text": "把 c/a 当成短轴与长轴之比", "correct": False},
        ],
    }
    assert not _selfex_valid(invalid, stem)
