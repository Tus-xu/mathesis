"""teaching_agent_v1 回合契约解析测试（Task 2）。

覆盖：合法 JSON、围栏/前后杂文容忍、评估状态、交互形式目录、工具请求上限、
空回复、完成提议状态、里程碑更新结构；归一化文本匹配与证据匹配一致。
"""

import json

from app.skills.socratic_solver.interactions import ALL_FORMS
from app.skills.socratic_solver.teaching_agent.contracts import (
    Assessment,
    InteractionProposal,
    ToolRequest,
    TurnOutput,
    normalize_claim,
    parse_turn_output,
    validate_turn_output,
)

ALLOWED_FORMS = frozenset(ALL_FORMS)


def _turn(**overrides) -> dict:
    data = {
        "reply_md": "先把 sin2x 展开试试，写出你得到的第一步。",
        "assessment": {
            "status": "attempt",
            "observed": "学生提出先展开 sin2x",
            "evidence": [
                {"claim": "先展开 sin2x", "kind": "strategy", "confidence": 0.8},
                {"claim": "sin2x = 2sinxcosx", "kind": "fact", "confidence": 0.6},
            ],
        },
        "focus": "第(1)问·化简",
        "active_method": "学生先展开 sin2x",
        "milestone_updates": [{"id": "m2", "status": "open", "reason": "还需完成展开"}],
        "interaction": {
            "form": "expr_input",
            "prompt": "写出展开结果",
            "spec": {"skeleton": "sin2x = ?"},
            "allow_text_fallback": True,
        },
        "tool_requests": [
            {"name": "check_math", "args": {"expr": "2sinxcosx", "expected": "sin2x"}}
        ],
        "knowledge_request": {"query": "二倍角公式", "kp_code": None, "reason": "学生需要回顾"},
        "figure_request": {"type": "function", "params": {"expr": "sin(2*x)"}, "caption": None},
        "finish_proposal": {"status": "partial", "reason": "仍在第一步"},
    }
    data.update(overrides)
    return data


def _validate(data: dict | None = None, raw: str | None = None):
    text = raw if raw is not None else json.dumps(data, ensure_ascii=False)
    output = parse_turn_output(text)
    assert output is not None, f"parse failed for: {text!r}"
    return validate_turn_output(output, ALLOWED_FORMS)


def test_parse_minimal_turn():
    raw = json.dumps(
        {
            "reply_md": " 我们先把分母不为零写清楚。 ",
            "assessment": {"status": "attempt", "observed": "学生提到分母"},
        },
        ensure_ascii=False,
    )
    output = parse_turn_output(raw)
    assert output is not None
    assert output.reply_md == "我们先把分母不为零写清楚。"
    assert output.assessment.status == "attempt"
    assert output.assessment.evidence == []
    assert output.interaction is None
    assert output.tool_requests == []
    validated, reason = validate_turn_output(output, ALLOWED_FORMS)
    assert reason is None
    assert validated is not None
    assert validated.reply_md == "我们先把分母不为零写清楚。"


def test_parse_full_turn_builds_dataclasses():
    output = parse_turn_output(json.dumps(_turn(), ensure_ascii=False))
    assert output is not None
    assert output.focus == "第(1)问·化简"
    assert output.active_method == "学生先展开 sin2x"
    assert [claim.kind for claim in output.assessment.evidence] == ["strategy", "fact"]
    assert output.milestone_updates == [{"id": "m2", "status": "open", "reason": "还需完成展开"}]
    assert isinstance(output.interaction, InteractionProposal)
    assert output.interaction.form == "expr_input"
    assert output.interaction.spec == {"skeleton": "sin2x = ?"}
    assert isinstance(output.tool_requests[0], ToolRequest)
    assert output.tool_requests[0].name == "check_math"
    assert output.tool_requests[0].args["expected"] == "sin2x"
    assert output.knowledge_request["query"] == "二倍角公式"
    assert output.figure_request["type"] == "function"
    assert output.finish_proposal["status"] == "partial"


def test_parse_fenced_json():
    body = json.dumps(_turn(), ensure_ascii=False)
    raw = f"先做个简短分析。\n```json\n{body}\n```\n以上是结构化输出。"
    output = parse_turn_output(raw)
    assert output is not None
    assert output.reply_md.startswith("先把 sin2x")

    unfenced = f"分析如下：{body} 完毕。"
    output2 = parse_turn_output(unfenced)
    assert output2 is not None
    assert output2.finish_proposal["status"] == "partial"


def test_parse_returns_none_for_unparseable_or_non_object():
    assert parse_turn_output("") is None
    assert parse_turn_output("   ") is None
    assert parse_turn_output("这不是 JSON。") is None
    assert parse_turn_output("[1, 2, 3]") is None
    assert parse_turn_output(None) is None


def test_parse_rejects_structurally_invalid_fields():
    assert parse_turn_output(json.dumps({"reply_md": "hi", "milestone_updates": "m1"})) is None
    assert parse_turn_output(json.dumps({"reply_md": "hi", "tool_requests": "check_math"})) is None
    assert parse_turn_output(json.dumps({"reply_md": "hi", "interaction": "expr_input"})) is None
    assert (
        parse_turn_output(
            json.dumps({"reply_md": "hi", "interaction": {"form": "choice", "spec": "bad"}})
        )
        is None
    )
    assert parse_turn_output(json.dumps({"reply_md": "hi", "finish_proposal": []})) is None


def test_reject_invalid_assessment_status():
    output, reason = _validate(_turn(assessment={"status": "amazing", "observed": "?"}))
    assert output is None
    assert reason == "invalid_assessment_status"


def test_reject_interaction_form_not_in_catalog():
    output, reason = _validate(_turn(interaction={"form": "telepathy", "prompt": "?", "spec": {}}))
    assert output is None
    assert reason == "invalid_interaction_form"

    # 允许集合就是服务端当前会话可用的形式目录：同一 form 在目录内则通过
    output2, reason2 = validate_turn_output(
        TurnOutput(
            reply_md="选一个",
            assessment=Assessment(status="attempt"),
            interaction=InteractionProposal(form="choice", prompt="哪一个成立？", spec={}),
        ),
        frozenset({"choice"}),
    )
    assert output2 is not None
    assert reason2 is None


def test_reject_more_than_two_tool_requests():
    requests = [
        {"name": "check_math", "args": {"expr": "1", "expected": "1"}},
        {"name": "retrieve_textbook", "args": {"query": "二倍角"}},
        {"name": "get_prerequisites", "args": {"kp_code": "MATH-PEP-1"}},
    ]
    output, reason = _validate(_turn(tool_requests=requests))
    assert output is None
    assert reason == "too_many_tool_requests"

    output2, reason2 = _validate(
        _turn(
            tool_requests=[{"name": "check_math", "args": {}}, {"name": "make_figure", "args": {}}]
        )
    )
    assert output2 is not None
    assert reason2 is None


def test_reject_invalid_tool_request_shape():
    output, reason = _validate(_turn(tool_requests=[{"name": "", "args": {}}]))
    assert output is None
    assert reason == "invalid_tool_request"

    manual = TurnOutput(
        reply_md="好",
        assessment=Assessment(status="attempt"),
        tool_requests=[ToolRequest(name="check_math", args="not-a-dict")],
    )
    output2, reason2 = validate_turn_output(manual, ALLOWED_FORMS)
    assert output2 is None
    assert reason2 == "invalid_tool_request"


def test_reject_empty_reply():
    output, reason = _validate(_turn(reply_md="   "))
    assert output is None
    assert reason == "empty_reply"

    output2, reason2 = _validate(_turn(reply_md=""))
    assert output2 is None
    assert reason2 == "empty_reply"


def test_reject_invalid_finish_status():
    output, reason = _validate(_turn(finish_proposal={"status": "done", "reason": "完成"}))
    assert output is None
    assert reason == "invalid_finish_status"

    output2, reason2 = _validate(
        _turn(finish_proposal={"status": "revealed", "reason": "学生查看了答案"})
    )
    assert output2 is not None
    assert reason2 is None


def test_reject_milestone_updates_not_a_list():
    manual = TurnOutput(
        reply_md="好",
        assessment=Assessment(status="attempt"),
        milestone_updates="m1",
    )
    output, reason = validate_turn_output(manual, ALLOWED_FORMS)
    assert output is None
    assert reason == "invalid_milestone_updates"

    output2, reason2 = _validate(
        _turn(milestone_updates=[{"id": "m1", "status": "mastered", "reason": "?"}])
    )
    assert output2 is None
    assert reason2 == "invalid_milestone_update"


def test_normalize_claim_accepts_equivalent_notation():
    assert normalize_claim("x ≠ kπ") == normalize_claim(" x  !=  k*pi ")
    assert normalize_claim("x \\neq k\\pi") == normalize_claim("x != k*pi")
    assert normalize_claim("T = π") == normalize_claim("t = pi")
    assert normalize_claim("") == ""
    assert normalize_claim(None) == ""


def test_parse_turn_output_repairs_unescaped_latex_backslashes():
    # 模型常见错误：JSON 字符串里直接写 \sin / \pi（单反斜杠），严格 JSON 非法。
    raw = (
        r'{"reply_md":"由 $\sin x=0$ 得 $x=k\pi$。","assessment":'
        r'{"status":"attempt","observed":"学生写出零点","evidence":[]}}'
    )
    output = parse_turn_output(raw)
    assert output is not None
    assert "\\sin" in output.reply_md
    assert output.assessment.status == "attempt"
