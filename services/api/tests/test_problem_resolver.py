"""LLM-first 题目解析器：指令/附件 OCR/出题意图必须由受限 LLM 输出决定。"""

from __future__ import annotations

import asyncio
import json

from app.skills.socratic_solver.problem_resolver import (
    _grounded,
    _looks_like_problem,
    resolve_problem,
)

OCR = (
    "3.若双曲线C的虚轴长为实轴长的√7倍，则C的离心率为\n"
    "A.√2\nB.2\nC.√7\nD.2√2"
)


def _payload(**over):
    base = {
        "intent": "solve",
        "problem_text": "若双曲线 C 的虚轴长为实轴长的 √7 倍，则 C 的离心率为（ ）A. √2 B. 2 C. √7 D. 2√2",
        "topic": "双曲线",
        "reading_lead": "先看双曲线的实轴、虚轴与离心率分别由哪些量决定。",
        "reading_task": "圈出实轴、虚轴与离心率的关系",
        "reading_focus": ["虚轴长与实轴长的倍数关系", "要求的离心率"],
        "n_expected": 2,
        "confidence": 0.95,
    }
    base.update(over)
    return base


def _chat_returning(*payloads):
    calls = {"n": 0}

    async def chat(messages, **kwargs):
        i = min(calls["n"], len(payloads) - 1)
        calls["n"] += 1
        return json.dumps(payloads[i], ensure_ascii=False)

    chat.calls = calls
    return chat


def test_grounding_accepts_ocr_typos_but_rejects_instruction() -> None:
    garbled = (
        "9.在正三棱柱ABC-ABC中，D为BC中点，则\n"
        "A.AD⊥4C\nB.BC1平面AAD\nC.AD//AB\nD.CC//平面AAD"
    )
    cleaned = (
        "在正三棱柱 ABC-A1B1C1 中，D 为 BC 中点，则（ ）"
        "A. AD⊥A1C B. BC⊥平面 AA1D C. AD∥A1B1 D. CC1∥平面 AA1D"
    )
    assert _grounded(cleaned, [garbled])
    assert not _looks_like_problem("帮我求解这个题目")
    assert not _grounded("帮我求解这个题目", [garbled])


def test_grounding_normalizes_latex_units() -> None:
    source = (
        "一个乒乓球从 $1\\mathrm{m}$ 高的高度自由落下，"
        "每次落下后反弹的高度都是原来高度的 0.61 倍。"
    )
    cleaned = (
        "一个乒乓球从 1m 高的高度自由落下，"
        "每次落下后反弹的高度都是原来高度的 0.61 倍。"
    )
    assert _grounded(cleaned, [source])


def test_guess_without_problem_is_not_a_problem() -> None:
    # N7：没有题目时，“我猜是 3，为什么不对？”不能被当成题干。
    assert not _looks_like_problem("我猜是 3，为什么不对？")
    assert not _looks_like_problem("答案是 B，为什么错")
    # 真实题干仍然必须通过
    assert _looks_like_problem("已知 f(x)=x^2-4x+3，求 f(x) 的最小值。")
    assert _looks_like_problem("计算 3+5 的值。")
    # LaTeX/数学定界符不能因为“没有中文数学名词”被误杀
    assert _looks_like_problem("求 $\\sin 30^\\circ$ 的值")
    assert _looks_like_problem("一个乒乓球从 $1\\mathrm{m}$ 高落下，每次反弹高度是原来的 0.61。")


def test_bare_request_without_problem_is_provide_problem() -> None:
    async def main():
        chat = _chat_returning(
            _payload(
                intent="provide_problem",
                problem_text="",
                reading_lead="",
                reading_focus=[],
            )
        )
        out = await resolve_problem(
            chat, student_message="帮我求解这个题目", attachment_text=""
        )
        assert out is not None
        assert out["intent"] == "provide_problem"
        assert out["problem_text"] == ""

    asyncio.run(main())


def test_attachment_ocr_becomes_clean_problem_text() -> None:
    async def main():
        chat = _chat_returning(_payload())
        out = await resolve_problem(
            chat,
            student_message="帮我求解这个题目",
            attachment_text=f"<attachment>\n{OCR}\n</attachment>",
        )
        assert out is not None
        assert out["intent"] == "solve"
        assert "双曲线" in out["problem_text"]
        assert "<attachment>" not in out["problem_text"]
        assert out["reading_lead"]
        assert out["reading_focus"]

    asyncio.run(main())


def test_instruction_cannot_be_used_as_problem_text() -> None:
    async def main():
        chat = _chat_returning(
            _payload(problem_text="帮我求解这个题目"),
            _payload(
                intent="provide_problem",
                problem_text="",
                reading_lead="",
                reading_task="",
                reading_focus=[],
            ),
        )
        out = await resolve_problem(chat, student_message="帮我求解这个题目")
        assert out is not None
        assert out["intent"] == "provide_problem"
        assert chat.calls["n"] == 2

    asyncio.run(main())


def test_retry_when_first_output_breaks_contract() -> None:
    async def main():
        chat = _chat_returning(
            _payload(problem_text="帮我求解这个题目", reading_lead=""),
            _payload(),
        )
        out = await resolve_problem(
            chat, student_message="帮我求解这个题目", attachment_text=OCR
        )
        assert out is not None
        assert out["intent"] == "solve"
        assert "双曲线" in out["problem_text"]
        assert chat.calls["n"] == 2

    asyncio.run(main())
