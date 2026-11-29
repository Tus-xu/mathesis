"""学生端单 Agent 工具循环（计划 Task 9 / 设计 §3.7 §3.11 R1/R9）。

本文件用 **fake llm + fake tools** 断言循环的纯编排语义，不触真实模型、不触 DB：

- 先非流式规划（``llm.chat(functions=tools.all_schemas())``），有 tool_calls 时
  ``tool_call → 执行 → tool_result → 回灌`` 循环；
- 模型给出最终文本后用 ``llm.chat_stream`` 逐 token 输出；
- ``max_steps`` / ``max_tool_calls`` 预算到顶 → ``status`` 后停止，不抛异常；
- ``allow_write=False`` 时写工具被拒（``tool_result.status="failed"``）且不执行；
- 非法工具名 → ``tool_result.status="failed"``。
"""

from __future__ import annotations

import json

import pytest
from pydantic import BaseModel

from app.agent.contracts import ActorContext
from app.agent.tools.base import StudentToolRegistry, ToolResult

SCENE = "student_agent"


class _FakeDb:
    """只读工具会话占位；fake 工具不真正访问 DB。"""


class _Args(BaseModel):
    query: str = "x"


class _ReadTool:
    name = "problem.inspect"
    kind = "read"
    requires_confirmation = False
    description = "Inspect a problem (fake)."
    input_schema = _Args

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        self.calls.append({"query": getattr(args, "query", None), "db": db})
        return ToolResult(status="completed", data={"echo": getattr(args, "query", None)})


class _WriteTool:
    name = "error.save"
    kind = "write"
    requires_confirmation = True
    description = "Write an error record (fake)."
    input_schema = _Args

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        self.calls.append({"query": getattr(args, "query", None)})
        return ToolResult(status="completed", data={})


class _FakeLLM:
    """按脚本返回非流式规划结果，并记录调用；流式固定产出 token 序列。"""

    def __init__(self, chat_results: list[dict], *, tokens: list[str] | None = None) -> None:
        self._chat_results = list(chat_results)
        self._tokens = list(tokens or [])
        self.chat_calls: list[dict] = []
        self.stream_calls: list[dict] = []

    async def chat(self, messages, *, functions=None, request_id=None, scene=None, **_kw):
        if self._chat_results:
            result = self._chat_results.pop(0)
        else:
            result = {"content": "", "tool_calls": None}
        self.chat_calls.append(
            {
                "messages": list(messages),
                "functions": functions,
                "request_id": request_id,
                "scene": scene,
            }
        )
        return result

    async def chat_stream(self, messages, *, request_id=None, scene=None, **_kw):
        self.stream_calls.append(
            {"messages": list(messages), "request_id": request_id, "scene": scene}
        )
        for token in self._tokens:
            yield {"token": token}


class _AlwaysToolCallsLLM:
    """永远返回同一批 tool_calls（用于预算停止测试）。"""

    def __init__(self, name: str = "problem.inspect") -> None:
        self._name = name
        self.chat_calls = 0

    async def chat(self, messages, *, functions=None, request_id=None, scene=None, **_kw):
        self.chat_calls += 1
        return {
            "content": "",
            "tool_calls": [
                {
                    "id": f"call-{self.chat_calls}",
                    "name": self._name,
                    "arguments": {"query": "loop"},
                }
            ],
        }

    async def chat_stream(self, messages, *, request_id=None, scene=None, **_kw):
        yield {"token": "should-not-stream"}
        return


def _ctx() -> ActorContext:
    return ActorContext(
        user_id="u-loop",
        role="student",
        workspace="solve",
        conversation_id="c-loop",
        engine="student_agent",
        trace_id="t-loop",
    )


def _registry(*tools) -> StudentToolRegistry:
    registry = StudentToolRegistry()
    for tool in tools:
        registry.register(tool)
    return registry


async def _collect() -> tuple[list[dict], object]:
    events: list[dict] = []

    async def emit(event: dict) -> None:
        events.append(event)

    return events, emit


def _call(call_id: str, name: str, arguments: dict) -> dict:
    return {"id": call_id, "name": name, "arguments": arguments}


def _types(events: list[dict]) -> list[str]:
    return [event["type"] for event in events]


def _tool_results(events: list[dict]) -> list[dict]:
    return [event["data"] for event in events if event["type"] == "tool_result"]


@pytest.mark.asyncio
async def test_loop_plans_tools_then_streams_final_answer():
    from app.agent.loop import run_agent_loop

    read = _ReadTool()
    registry = _registry(read)
    llm = _FakeLLM(
        [
            {
                "content": "先查题",
                "tool_calls": [
                    _call("c1", "problem.inspect", {"query": "first"}),
                    _call("c2", "problem.inspect", {"query": "second"}),
                ],
            },
            {"content": "最终回答", "tool_calls": None},
        ],
        tokens=["你", "好"],
    )
    events, emit = await _collect()

    await run_agent_loop(
        ctx=_ctx(),
        llm=llm,
        tools=registry,
        messages=[{"role": "user", "content": "讲讲这道题"}],
        emit=emit,
        db=_FakeDb(),
    )

    assert _types(events) == [
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "token",
        "token",
    ]
    calls = [event["data"] for event in events if event["type"] == "tool_call"]
    assert [c["name"] for c in calls] == ["problem.inspect", "problem.inspect"]
    assert [c["tool_call_id"] for c in calls] == ["c1", "c2"]

    results = _tool_results(events)
    assert [r["status"] for r in results] == ["completed", "completed"]
    assert [r["data"]["echo"] for r in results] == ["first", "second"]

    tokens = [event["data"]["text"] for event in events if event["type"] == "token"]
    assert tokens == ["你", "好"]

    # 规划阶段必须带完整工具目录；最终流式不带 functions。
    assert len(llm.chat_calls) == 2
    _inner = [s.get("function", s) for s in registry.all_schemas()]
    assert llm.chat_calls[0]["functions"] == _inner
    assert llm.chat_calls[1]["functions"] == _inner
    assert len(llm.stream_calls) == 1

    # 回灌：第二次规划必须看到 assistant.tool_calls 与两条 role=tool 消息。
    second_messages = llm.chat_calls[1]["messages"]
    assert second_messages[0] == {"role": "user", "content": "讲讲这道题"}
    assistant = [m for m in second_messages if m.get("role") == "assistant"][0]
    assert [c["id"] for c in assistant["tool_calls"]] == ["c1", "c2"]
    tool_messages = [m for m in second_messages if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_messages] == ["c1", "c2"]
    assert json.loads(tool_messages[0]["content"])["status"] == "completed"

    # 每个读工具都使用编排层传入的请求级会话。
    assert len(read.calls) == 2
    assert all(isinstance(call["db"], _FakeDb) for call in read.calls)


@pytest.mark.asyncio
async def test_max_steps_stops_with_status_without_raising():
    from app.agent.loop import run_agent_loop

    registry = _registry(_ReadTool())
    llm = _AlwaysToolCallsLLM()
    events, emit = await _collect()

    await run_agent_loop(
        ctx=_ctx(),
        llm=llm,
        tools=registry,
        messages=[{"role": "user", "content": "loop"}],
        emit=emit,
        max_steps=2,
        max_tool_calls=10,
        db=_FakeDb(),
    )

    assert len([e for e in events if e["type"] == "tool_call"]) == 2
    statuses = [e["data"]["status"] for e in events if e["type"] == "status"]
    assert statuses[-1] == "max_steps"
    assert "token" not in _types(events)
    assert llm.chat_calls == 2


@pytest.mark.asyncio
async def test_max_tool_calls_budget_stops_mid_step():
    from app.agent.loop import run_agent_loop

    registry = _registry(_ReadTool())
    llm = _FakeLLM(
        [
            {
                "content": "",
                "tool_calls": [
                    _call("c1", "problem.inspect", {"query": "a"}),
                    _call("c2", "problem.inspect", {"query": "b"}),
                ],
            }
        ]
    )
    events, emit = await _collect()

    await run_agent_loop(
        ctx=_ctx(),
        llm=llm,
        tools=registry,
        messages=[],
        emit=emit,
        max_steps=5,
        max_tool_calls=1,
        db=_FakeDb(),
    )

    assert len([e for e in events if e["type"] == "tool_call"]) == 1
    results = _tool_results(events)
    assert len(results) == 1
    statuses = [e["data"]["status"] for e in events if e["type"] == "status"]
    assert statuses[-1] == "max_tool_calls"
    assert "token" not in _types(events)


@pytest.mark.asyncio
async def test_allow_write_false_rejects_write_tool_and_keeps_looping():
    from app.agent.loop import run_agent_loop

    write = _WriteTool()
    registry = _registry(_ReadTool(), write)
    llm = _FakeLLM(
        [
            {
                "content": "",
                "tool_calls": [_call("w1", "error.save", {"query": "should-not-write"})],
            },
            {"content": "好的", "tool_calls": None},
        ],
        tokens=["好的"],
    )
    events, emit = await _collect()

    await run_agent_loop(
        ctx=_ctx(),
        llm=llm,
        tools=registry,
        messages=[{"role": "user", "content": "保存"}],
        emit=emit,
        allow_write=False,
        db=_FakeDb(),
    )

    results = _tool_results(events)
    assert len(results) == 1
    assert results[0]["status"] == "failed"
    assert "write" in str(results[0]["error"]).lower()
    assert write.calls == [], "allow_write=False 时写工具绝不能被执行"
    assert _types(events)[-1] == "token"


@pytest.mark.asyncio
async def test_unknown_tool_name_becomes_failed_tool_result():
    from app.agent.loop import run_agent_loop

    registry = _registry(_ReadTool())
    llm = _FakeLLM(
        [
            {
                "content": "",
                "tool_calls": [_call("u1", "does.not.exist", {})],
            },
            {"content": "兜底回答", "tool_calls": None},
        ],
        tokens=["兜底回答"],
    )
    events, emit = await _collect()

    await run_agent_loop(
        ctx=_ctx(),
        llm=llm,
        tools=registry,
        messages=[],
        emit=emit,
        db=_FakeDb(),
    )

    results = _tool_results(events)
    assert len(results) == 1
    assert results[0]["status"] == "failed"
    assert "unknown" in str(results[0]["error"]).lower()
    # 失败结果同样回灌给模型，循环继续给出最终文本。
    assert len(llm.chat_calls) == 2
    assert _types(events)[-1] == "token"


@pytest.mark.asyncio
async def test_internal_tool_cannot_be_called_by_model():
    from app.agent.loop import run_agent_loop

    class _InternalTool(_ReadTool):
        name = "learning.record_evidence"
        kind = "internal"
        description = "internal only"

    registry = _registry(_InternalTool())
    llm = _FakeLLM(
        [
            {
                "content": "",
                "tool_calls": [_call("i1", "learning.record_evidence", {"query": "x"})],
            },
            {"content": "结束", "tool_calls": None},
        ],
        tokens=["结束"],
    )
    events, emit = await _collect()

    await run_agent_loop(
        ctx=_ctx(),
        llm=llm,
        tools=registry,
        messages=[],
        emit=emit,
        db=_FakeDb(),
    )

    results = _tool_results(events)
    assert len(results) == 1
    assert results[0]["status"] == "failed"
    assert "internal" in str(results[0]["error"]).lower()


def test_result_event_is_json_safe_with_focusref():
    """工具结果含 FocusRef 等非 JSON 对象时，事件仍可序列化（真实事故回归）。"""
    import json as _json

    from app.agent.contracts import FocusRef
    from app.agent.loop import _result_event
    from app.agent.tools.base import ToolResult

    ev = _result_event(
        {"id": "c1", "name": "tutor.start"},
        ToolResult(status="completed", data={"focus": FocusRef(kind="tutor_session", id="s1")}),
    )
    _json.dumps(ev)  # 不抛 TypeError 即通过
    assert ev["data"]["focus"]["id"] == "s1"
