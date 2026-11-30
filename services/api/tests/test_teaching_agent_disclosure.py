"""teaching_agent_v1 可见文本披露守卫测试（Task 4）。

覆盖：未 reveal 时拦截最终答案、reveal 后放行、当前里程碑之后的步骤 assertion
不得提前出现、当前步允许提示。
"""

from __future__ import annotations

from app.skills.socratic_solver.teaching_agent.disclosure import guard_visible_text
from app.skills.socratic_solver.teaching_agent.state import (
    mark_revealed,
    new_state,
    set_milestones,
)

PROBLEM = "已知 f(x)=((sin x−cos x)sin2x)/sin x，求定义域、最小正周期和单调递减区间。"
QUESTIONS = [
    {"id": "q1", "label": "第(1)问", "text": "求定义域、最小正周期和单调递减区间"},
    {"id": "q2", "label": "第(2)问", "text": "求参数 m 的取值范围"},
]
REPLACEMENT = "这一步先不展开完整结论，我们先看你能写到哪一步。"


def _state() -> dict:
    st = new_state(PROBLEM, sub_questions=QUESTIONS)
    set_milestones(
        st,
        [
            {
                "id": "m1",
                "sub_question_id": "q1",
                "label": "定义域",
                "required_facts": ["x != k*pi"],
                "source_step_indices": [0],
            }
        ],
    )
    st["focus"] = "定义域"
    return st


def _plan() -> dict:
    return {
        "steps": [
            {"assertion": "由 sin x ≠ 0 得 x ≠ kπ", "reason": "分母不为零"},
            {"assertion": "当 x∈(π/2,π) 时 f(x) 单调递减", "reason": "第二问单调性"},
        ],
        "final_answer": "61/25",
    }


def test_disclosure_blocks_final_answer_in_guided_mode():
    st = _state()
    text = "所以最终答案是 61/25。"
    safe, blocked = guard_visible_text(text, st=st, plan=_plan())

    assert blocked == 1
    assert safe == REPLACEMENT
    assert st["disclosure"]["blocked_leaks"] == 1


def test_disclosure_allows_final_answer_after_reveal():
    st = _state()
    mark_revealed(st, ["m1"], "msg-9")
    text = "所以最终答案是 61/25。"
    safe, blocked = guard_visible_text(text, st=st, plan=_plan())

    assert blocked == 0
    assert safe == text
    assert st["disclosure"]["blocked_leaks"] == 0


def test_disclosure_blocks_future_sub_question_assertion():
    st = _state()
    text = "顺便告诉你，当 x∈(π/2,π) 时 f(x) 单调递减。"
    safe, blocked = guard_visible_text(text, st=st, plan=_plan())

    assert blocked == 1
    assert safe == REPLACEMENT
    assert st["disclosure"]["blocked_leaks"] == 1


def test_disclosure_matches_focus_by_keyword_when_label_differs():
    st = _state()
    st["problem"]["sub_questions"] = []
    st["milestones"][0]["label"] = "求出定义域"
    st["focus"] = "第(1)问·定义域"
    text = "顺便告诉你，当 x∈(π/2,π) 时 f(x) 单调递减。"
    safe, blocked = guard_visible_text(text, st=st, plan=_plan())

    assert blocked == 1
    assert safe == REPLACEMENT


def test_disclosure_allows_current_step_assertion():
    st = _state()
    text = "由 sin x ≠ 0 得 x ≠ kπ，这一步先写到这里。"
    safe, blocked = guard_visible_text(text, st=st, plan=_plan())

    assert blocked == 0
    assert safe == text


def test_disclosure_ignores_clean_text():
    st = _state()
    text = "分母不为零，先写出 sin x 不能取什么值。"
    safe, blocked = guard_visible_text(text, st=st, plan=_plan())

    assert blocked == 0
    assert safe == text
    assert st["disclosure"]["blocked_leaks"] == 0
