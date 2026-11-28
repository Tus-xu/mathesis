"""学生端工具协议与注册表（计划 Task 3）。

覆盖：

- 未知工具 ``get`` 返回 ``None``（不是异常）；
- 注册 / 重复注册；
- ``all_schemas`` 输出 OpenAI function schema，且 ``kind="internal"`` 不暴露；
- 复用 :class:`app.butler.policy.PolicyGate` 做角色 / 场景 / 风险检查；
- ``kind="write"`` 且需要确认、未确认时被拒绝（稳定错误码 + 原因）。
"""

from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel

from app.agent.contracts import ActorContext
from app.agent.tools.base import StudentToolRegistry, ToolResult
from app.agent.tools.catalog import build_default_registry
from app.butler.policy import (
    ERROR_CONFIRMATION_REQUIRED,
    ERROR_ROLE_DENIED,
    ERROR_UNKNOWN_TOOL,
)


class EchoArgs(BaseModel):
    query: str = "x"


def _ctx(role: str = "student", workspace: str = "solve") -> ActorContext:
    return ActorContext(
        user_id="u-1",
        role=role,
        workspace=workspace,
        conversation_id="c-1",
        engine="student_agent",
        trace_id="t-1",
    )


class ReadTool:
    name = "problem.inspect"
    kind = "read"
    requires_confirmation = False
    description = "Inspect the current problem."
    input_schema = EchoArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        return ToolResult(status="completed", data={"query": getattr(args, "query", "")})


class WriteTool:
    name = "error.save"
    kind = "write"
    requires_confirmation = True
    description = "Save an error record (needs confirmation)."
    input_schema = EchoArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        return ToolResult(status="pending", data={})


class InternalTool:
    name = "learning.record_evidence"
    kind = "internal"
    requires_confirmation = False
    description = "Emit one learning evidence event."
    input_schema = EchoArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        return ToolResult(status="completed", data={})


class TeacherOnlyTool:
    name = "teacher.only"
    kind = "read"
    requires_confirmation = False
    description = "Only teachers may use this."
    input_schema = EchoArgs
    allowed_roles = frozenset({"teacher"})

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        return ToolResult(status="completed", data={})


def test_tool_result_shape():
    result = ToolResult(status="completed", data={"a": 1}, citation=[{"id": "c"}])
    assert result.status == "completed"
    assert result.data == {"a": 1}
    assert result.cards == []
    assert result.citation == [{"id": "c"}]
    assert result.error is None
    assert result.object_ref is None


def test_registry_get_unknown_returns_none():
    registry = StudentToolRegistry()
    assert registry.get("nope") is None


def test_registry_register_get_and_duplicate():
    registry = StudentToolRegistry()
    tool = ReadTool()
    registry.register(tool)
    assert registry.get("problem.inspect") is tool
    assert registry.names() == frozenset({"problem.inspect"})
    with pytest.raises(ValueError):
        registry.register(ReadTool())


def test_all_schemas_is_openai_function_schema_and_hides_internal():
    registry = StudentToolRegistry()
    registry.register(ReadTool())
    registry.register(WriteTool())
    registry.register(InternalTool())

    schemas = registry.all_schemas()
    by_name = {item["function"]["name"]: item for item in schemas}

    assert set(by_name) == {"problem.inspect", "error.save"}
    assert "learning.record_evidence" not in by_name
    for item in schemas:
        assert item["type"] == "function"
        assert item["function"]["description"]
        params = item["function"]["parameters"]
        assert params["type"] == "object"
        assert "query" in params["properties"]


def test_all_schemas_is_sorted_by_name():
    registry = StudentToolRegistry()
    registry.register(WriteTool())
    registry.register(ReadTool())
    assert [s["function"]["name"] for s in registry.all_schemas()] == [
        "error.save",
        "problem.inspect",
    ]


def test_policy_denies_unconfirmed_write_with_reason():
    registry = StudentToolRegistry()
    registry.register(WriteTool())

    decision = registry.evaluate("error.save", _ctx(), args=None, confirmed=False)

    assert decision.allowed is False
    assert decision.error_code == ERROR_CONFIRMATION_REQUIRED
    assert decision.blocked_tool == "error.save"
    assert decision.message


def test_policy_allows_confirmed_write():
    registry = StudentToolRegistry()
    registry.register(WriteTool())

    decision = registry.evaluate("error.save", _ctx(), args=None, confirmed=True)

    assert decision.allowed is True
    assert decision.error_code is None


def test_policy_allows_read_without_confirmation():
    registry = StudentToolRegistry()
    registry.register(ReadTool())

    decision = registry.evaluate("problem.inspect", _ctx(), args=None)

    assert decision.allowed is True


def test_write_kind_always_requires_confirmation_even_if_misdeclared():
    class ForgotConfirmationTool(WriteTool):
        name = "error.save.forgot"
        requires_confirmation = False

    registry = StudentToolRegistry()
    registry.register(ForgotConfirmationTool())

    decision = registry.evaluate("error.save.forgot", _ctx(), args=None, confirmed=False)

    assert decision.allowed is False
    assert decision.error_code == ERROR_CONFIRMATION_REQUIRED


def test_policy_denies_disallowed_risk():
    class ExternalTool(ReadTool):
        name = "remote.search"
        risk = "external"

    registry = StudentToolRegistry()
    registry.register(ExternalTool())

    decision = registry.evaluate("remote.search", _ctx(), args=None)

    assert decision.allowed is False
    assert decision.error_code == "risk_denied"


def test_policy_denies_role_not_allowed():
    registry = StudentToolRegistry()
    registry.register(TeacherOnlyTool())

    decision = registry.evaluate("teacher.only", _ctx(role="student"))

    assert decision.allowed is False
    assert decision.error_code == ERROR_ROLE_DENIED


def test_policy_unknown_tool_is_denied():
    registry = StudentToolRegistry()
    decision = registry.evaluate("nope", _ctx())
    assert decision.allowed is False
    assert decision.error_code == ERROR_UNKNOWN_TOOL


def test_policy_invalid_arguments_are_denied():
    class StrictArgs(BaseModel):
        query: str

    class StrictTool(ReadTool):
        name = "strict.tool"
        input_schema = StrictArgs

    registry = StudentToolRegistry()
    registry.register(StrictTool())

    decision = registry.evaluate("strict.tool", _ctx(), args={})

    assert decision.allowed is False
    assert decision.error_code == "invalid_arguments"


def test_default_registry_builder_accepts_tools_and_hides_internal():
    registry = build_default_registry(tools=[ReadTool(), InternalTool()])
    assert isinstance(registry, StudentToolRegistry)
    assert registry.get("problem.inspect") is not None
    assert [s["function"]["name"] for s in registry.all_schemas()] == ["problem.inspect"]


def test_default_registry_builder_without_tools_returns_empty_registry():
    registry = build_default_registry()
    assert isinstance(registry, StudentToolRegistry)
    assert registry.names() == frozenset()


def test_tool_run_is_async_callable():
    registry = StudentToolRegistry()
    tool = ReadTool()
    registry.register(tool)
    result = asyncio.run(tool.run(_ctx(), EchoArgs(), object()))  # type: ignore[arg-type]
    assert result.status == "completed"