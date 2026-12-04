"""A' 收敛预算与回合契约测试（2026-12-04）。"""

from __future__ import annotations

import json

from app.skills.socratic_solver.problem_lookup import normalize_problem
from app.skills.socratic_solver.teaching_agent.contracts import parse_turn_output
from app.skills.socratic_solver.teaching_agent.state import (
    new_state,
    record_message_fact_evidence,
    set_milestones,
)


def _raw(**extra):
    data = {
        "reply_md": "这一步先自己算一下。",
        "assessment": {"status": "attempt", "observed": "ok"},
    }
    data.update(extra)
    return data


def test_default_turn_is_ask_and_keeps_interaction():
    raw = _raw(
        interaction={
            "form": "expr_input",
            "prompt": "写出 |FA|",
            "spec": {"expected": "a+c"},
        }
    )
    out = parse_turn_output(json.dumps(raw))
    assert out is not None
    assert out.teaching_action == "ask"
    assert out.expects_student_action is True
    assert out.interaction is not None


def test_demonstrate_turn_drops_interaction():
    raw = _raw(
        teaching_action="demonstrate",
        expects_student_action=False,
        interaction={
            "form": "expr_input",
            "prompt": "写出 |FA|",
            "spec": {"expected": "a+c"},
        },
    )
    out = parse_turn_output(json.dumps(raw))
    assert out is not None
    assert out.teaching_action == "demonstrate"
    # 示范回合不再出计算卡，但理解检查卡需要学生点击，所以 expects=True。
    assert out.expects_student_action is True
    assert out.card_intent == "understanding_check"
    assert out.interaction is None


def test_milestones_are_capped_at_four():
    st = new_state("已知双曲线…")
    set_milestones(
        st,
        [
            {
                "id": f"m{i}",
                "label": f"第{i}步",
                "required_facts": [f"fact-{i}"],
                "status": "open",
                "assistance": "independent",
            }
            for i in range(1, 7)
        ],
    )
    assert [m["id"] for m in st["milestones"]] == ["m1", "m2", "m3", "m4"]


def test_meta_request_is_not_recorded_as_math_evidence():
    st = new_state("已知双曲线…")
    set_milestones(
        st,
        [
            {
                "id": "m1",
                "label": "求 |FA|",
                "required_facts": ["|FA|=a+c"],
                "status": "open",
                "assistance": "independent",
            }
        ],
    )
    assert record_message_fact_evidence(st, "直接帮我算出来", "msg-1") == []
    assert st["student_evidence"] == []


def test_problem_normalization_strips_dollar_and_spaces():
    assert normalize_problem("已知双曲线 $x^2/a^2$ 求离心率") == "已知双曲线x^2/a^2求离心率"


def test_demonstrate_defaults_to_understanding_check():
    raw = _raw(teaching_action="demonstrate", expects_student_action=False)
    out = parse_turn_output(json.dumps(raw))
    assert out is not None
    assert out.card_intent == "understanding_check"
    assert out.expects_student_action is True


def test_understanding_card_has_meta_options():
    from app.skills.socratic_solver.teaching_agent import engine as ta_engine

    card = ta_engine._understanding_interaction()
    assert card.form == "choice"
    texts = [opt["text"] for opt in card.spec["options"]]
    assert "懂了，继续" in texts
    assert "再讲一遍" in texts
    assert "我想自己试" in texts
