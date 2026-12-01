"""teaching_agent_v1 上下文构建测试（Task 4）。

覆盖：题目/证据/工具目录进入上下文、多小问未 reveal 时不注入 final_answer、
单问或已 reveal 时注入、最近对话有界。
"""

from __future__ import annotations

from app.skills.socratic_solver.teaching_agent.context import (
    append_turn_summary,
    build_messages,
    private_facts,
)
from app.skills.socratic_solver.teaching_agent.state import (
    add_evidence,
    mark_revealed,
    new_state,
    set_milestones,
)

PROBLEM = (
    "已知 f(x)=((sin x−cos x)sin2x)/sin x，求定义域、最小正周期和单调递减区间；并求 m 的取值范围。"
)
QUESTIONS = [
    {"id": "q1", "label": "第(1)问", "text": "求定义域、最小正周期和单调递减区间"},
    {"id": "q2", "label": "第(2)问", "text": "求参数 m 的取值范围"},
]
FINAL = "PRIVATE_FINAL_ANSWER_61_25"
TOOLS = ("check_math", "solve_subproblem", "retrieve_textbook", "get_prerequisites", "make_figure")


def _state(*, revealed: bool = False, questions: list[dict] | None = None) -> dict:
    st = new_state(PROBLEM, sub_questions=questions if questions is not None else QUESTIONS)
    set_milestones(
        st,
        [
            {
                "id": "m1",
                "sub_question_id": "q1",
                "label": "定义域",
                "required_facts": ["x != k*pi"],
                "source_step_indices": [0],
            },
            {
                "id": "m2",
                "sub_question_id": "q2",
                "label": "参数范围",
                "required_facts": ["m in (0,1)"],
                "source_step_indices": [2],
            },
        ],
    )
    st["focus"] = "第(1)问·定义域"
    st["active_method"] = "先展开 sin2x"
    add_evidence(
        st,
        message_id="msg-1",
        milestone_id="m1",
        claim="x ≠ kπ",
        kind="fact",
        status="valid",
        verification="sympy_checked",
        assistance="independent",
    )
    if revealed:
        mark_revealed(st, ["m1"], "msg-9")
    return st


def _plan() -> dict:
    return {
        "steps": [
            {"assertion": "由 sin x ≠ 0 得 x ≠ kπ", "reason": "分母不为零"},
            {"assertion": "sin2x = 2sinxcosx", "reason": "二倍角公式"},
            {"assertion": "当 x∈(π/2,π) 时 f(x) 单调递减", "reason": "第二问单调性"},
        ],
        "final_answer": FINAL,
    }


def _blob(messages: list[dict]) -> str:
    return "\n".join(str(message.get("content") or "") for message in messages)


def test_context_contains_problem_evidence_and_tools_but_not_final_answer_for_multi_part():
    st = _state()
    messages = build_messages(st, _plan(), student_message="我先看分母")

    assert messages[0]["role"] == "system"
    assert messages[0]["content"].strip()
    assert messages[-1]["role"] == "user"

    blob = _blob(messages)
    assert PROBLEM in blob
    assert "x ≠ kπ" in blob
    assert "第(1)问·定义域" in blob
    assert "先展开 sin2x" in blob
    for tool in TOOLS:
        assert tool in blob
    assert "我先看分母" in blob
    # 多小问且未 reveal：最终答案只作为私有参考被裁剪掉
    assert FINAL not in blob

    facts = private_facts(st, _plan())
    assert facts["steps"][0]["assertion"] == "由 sin x ≠ 0 得 x ≠ kπ"
    assert "final_answer" not in facts


def test_context_includes_final_answer_after_reveal():
    st = _state(revealed=True)
    facts = private_facts(st, _plan())
    assert facts["final_answer"] == FINAL

    blob = _blob(build_messages(st, _plan(), student_message="直接看答案吧"))
    assert FINAL in blob


def test_private_facts_include_final_answer_for_single_question():
    st = _state(questions=[QUESTIONS[0]])
    facts = private_facts(st, _plan())
    assert facts["final_answer"] == FINAL


def test_context_keeps_recent_turns_bounded():
    st = _state()
    for index in range(10):
        append_turn_summary(st, student=f"学生{index}", tutor=f"老师{index}")

    assert len(st["recent_turns"]) == 6
    assert st["recent_turns"][0] == {"role": "student", "text": "学生7"}
    assert st["recent_turns"][-1] == {"role": "tutor", "text": "老师9"}

    blob = _blob(build_messages(st, _plan(), student_message="继续"))
    assert "学生0" not in blob
    assert "学生9" in blob
    assert "老师9" in blob


def test_context_includes_judge_result_when_provided():
    st = _state()
    messages = build_messages(
        st,
        _plan(),
        student_message="x=kπ",
        judge_result={"verdict": "partial", "feedback": "只差 k∈Z 的说明"},
    )
    blob = _blob(messages)
    assert "只差 k∈Z 的说明" in blob
    assert "x=kπ" in blob


def test_context_injects_retry_escalation_and_optional_knowledge_pack():
    st = _state()
    st["step_attempts"] = {"key": "第(1)问·定义域", "failures": 2, "last_verdict": "invalid"}
    plan = {**_plan(), "solve_pending": True}
    plan["knowledge_pack"] = {
        "chunks": [
            {"doc_title": "人教A版", "kp_code": "cnm_ellipse", "quote": "椭圆定义与焦点关系"}
        ],
        "kg_path": [{"kp_code": "cnm_ellipse", "kp_name": "椭圆", "depth": 0}],
    }
    system = build_messages(st, plan, student_message="我又算错了")[0]["content"]
    assert "本步连续失败" in system
    assert "升级提示" in system
    assert "题目知识候选" in system
    assert "不得改变当前焦点" in system
