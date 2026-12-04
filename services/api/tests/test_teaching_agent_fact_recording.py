"""学生消息中的 required facts → 真实证据（完成闸门不再死循环）。"""

from __future__ import annotations

from app.skills.socratic_solver.teaching_agent.state import (
    evaluate_finish,
    new_state,
    record_message_fact_evidence,
)

MESSAGE = (
    "完整结论：F(-c,0)，A(a,0)，|FA|=a+c，c^2=a^2+b^2；"
    "|FA|=|FP|，|AP|=√3(a+c)；P(-(a+3c)/2, √3(a+c)/2)；"
    "代入得 3e^3+2e^2-5e-4=0，即 (3e-4)(e+1)^2=0；由 e>1 得 e=4/3。"
)


def _state_with_milestones() -> dict:
    st = new_state("双曲线离心率")
    st["milestones"] = [
        {
            "id": "m1",
            "label": "确定焦点、顶点与|FA|",
            "status": "open",
            "assistance": "independent",
            "required_facts": ["F(-c,0)", "A(a,0)", "|FA|=a+c", "c^2=a^2+b^2"],
        },
        {
            "id": "m2",
            "label": "利用等腰三角形求角与AP",
            "status": "open",
            "assistance": "independent",
            "required_facts": ["|FA|=|FP|", "|AP|=√3(a+c)"],
        },
        {
            "id": "m3",
            "label": "写出 P 坐标",
            "status": "open",
            "assistance": "independent",
            "required_facts": [r"$P\left(-\dfrac{a+3c}{2},\dfrac{\sqrt3(a+c)}2\right)$"],
        },
        {
            "id": "m4",
            "label": "代入求离心率",
            "status": "open",
            "assistance": "independent",
            "required_facts": ["3e^3+2e^2-5e-4=0", "(3e-4)(e+1)^2=0"],
        },
    ]
    return st


def test_all_written_facts_become_evidence_and_finish_is_allowed():
    st = _state_with_milestones()
    added = record_message_fact_evidence(st, MESSAGE, "msg-1")
    assert added == ["m1", "m2", "m3", "m4"]
    finish = evaluate_finish(st)
    assert finish["allowed"] is True
    assert finish["missing"] == []


def test_partial_message_does_not_close_milestone():
    st = _state_with_milestones()
    added = record_message_fact_evidence(st, "F(-c,0)，A(a,0)，|FA|=a+c", "msg-2")
    assert added == []
    finish = evaluate_finish(st)
    assert finish["allowed"] is False
    assert any(item.startswith("m1:c^2") for item in finish["missing"])
