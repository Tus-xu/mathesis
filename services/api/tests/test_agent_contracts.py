"""学生端单 Agent 工具循环 —— 回合契约数据类（计划 Task 1）。

覆盖：ToolReceipt.status 为限定 Literal（合法值通过、非法值 ValidationError）；
FocusRef 字段与 model_dump；ActorContext / ToolInvocation / TurnPlan 基本形状。
"""

import pytest
from pydantic import ValidationError

from app.agent.contracts import (
    ActorContext,
    FocusRef,
    ToolInvocation,
    ToolReceipt,
    TurnPlan,
)


def _actor() -> ActorContext:
    return ActorContext(
        user_id="u-1",
        role="student",
        workspace="solve",
        conversation_id="c-1",
        engine="student_agent",
        trace_id="t-1",
    )


def test_tool_receipt_defaults_and_completed_status():
    receipt = ToolReceipt(status="completed")
    assert receipt.status == "completed"
    assert receipt.result_ref is None
    assert receipt.error is None
    assert receipt.evidence_refs == []
    assert receipt.side_effect_ref is None


def test_tool_receipt_rejects_unknown_status():
    with pytest.raises(ValidationError):
        ToolReceipt(status="bogus")


def test_tool_receipt_accepts_each_allowed_status():
    for status in ("completed", "failed", "pending", "unknown", "cancelled"):
        assert ToolReceipt(status=status).status == status


def test_focus_ref_dump_keeps_kind():
    ref = FocusRef(kind="problem", id="p1", revision="1")
    dumped = ref.model_dump()
    assert dumped["kind"] == "problem"
    assert dumped["id"] == "p1"
    assert dumped["revision"] == "1"
    assert dumped["source_message_id"] is None


def test_actor_context_fields():
    actor = _actor()
    assert actor.user_id == "u-1"
    assert actor.role == "student"
    assert actor.workspace == "solve"
    assert actor.conversation_id == "c-1"
    assert actor.engine == "student_agent"
    assert actor.trace_id == "t-1"


def test_tool_invocation_target_optional():
    invocation = ToolInvocation(
        run_id="r-1",
        tool_call_id="call_1",
        tool="learner.get_profile",
        version=1,
        args={"include_mastery": True},
        idempotency_key="idem-1",
    )
    assert invocation.target is None
    assert invocation.args == {"include_mastery": True}


def test_tool_invocation_with_target():
    target = FocusRef(kind="problem", id="p1", revision="1", source_message_id="m1")
    invocation = ToolInvocation(
        run_id="r-1",
        tool_call_id="call_2",
        tool="problem.inspect",
        version=1,
        args={},
        idempotency_key="idem-2",
        target=target,
    )
    assert invocation.target == target


def test_turn_plan_shape():
    plan = TurnPlan(
        object=FocusRef(kind="problem", id="p1"),
        steps=[{"tool": "problem.inspect", "args": {}}],
    )
    assert plan.object.kind == "problem"
    assert plan.steps[0]["tool"] == "problem.inspect"
