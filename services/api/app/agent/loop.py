"""学生端单 Agent 工具循环（计划 Task 9 / 设计 §3.7 §3.11 R1/R9）。

职责边界：**只做编排**，不实现任何领域能力。

一个回合的固定节奏：

1. 非流式规划：``llm.chat(messages, functions=tools.all_schemas(), scene="student_agent")``。
   当前 provider 的流式接口不支持 ``functions``（设计 R1），所以“规划”必须非流式。
2. 若模型返回 ``tool_calls``：逐个
   ``emit(tool_call)`` → 过 PolicyGate → 执行 → ``emit(tool_result)`` →
   回灌 assistant/tool 消息 → 进入下一轮规划。
3. 若模型给出最终文本：改用 ``llm.chat_stream``（不传 tools）基于已累积的工具结果
   逐 token ``emit(token)``，避免长时间无输出。

预算（严格，不抛异常）：

- ``max_steps``：规划轮数上限；到顶发 ``status=max_steps`` 后结束。
- ``max_tool_calls``：工具执行次数上限；到顶发 ``status=max_tool_calls`` 后结束。

写工具（R9）：

- ``allow_write=False``（regenerate / edit 回合）时直接拒绝 ``write`` / ``task``，
  发出 ``tool_result.status="failed"``，**绝不执行**；
- 允许写时，写工具使用独立 ``async_session_factory()`` 会话并逐工具提交，
  不触碰编排层传入的请求会话；
- 具体写工具仍需在自身实现里做用户确认（如 ``error.save`` 未确认返回
  ``pending`` + 确认卡），循环不伪造完成。

读工具使用调用方注入的请求级 ``db``（``ctx.db``）；未注入时回退到独立会话。
``emit`` 由 orchestrator 注入（通常是 ``asyncio.Queue`` 的投递函数），本模块不自行
发 meta / done，也不落 envelope。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import StudentTool, StudentToolRegistry, ToolResult

#: 规划 / 生成统一场景名（与设计 §3.7 一致）。
STUDENT_AGENT_SCENE = "student_agent"

#: 模型不可见的工具类型。
_INTERNAL_KINDS = frozenset({"internal"})
#: 需要写权限的工具类型（长任务同样按写处理，避免重复创建）。
_WRITE_KINDS = frozenset({"write", "task"})

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]


async def run_agent_loop(
    *,
    ctx: ActorContext,
    llm: Any,
    tools: StudentToolRegistry,
    messages: list[dict[str, Any]],
    emit: EventEmitter,
    max_steps: int = 6,
    max_tool_calls: int = 8,
    allow_write: bool = True,
    db: AsyncSession | None = None,
    citation_collector: list[dict[str, Any]] | None = None,
) -> None:
    """执行一个学生 Agent 回合，事件经 ``emit`` 逐个输出。

    Args:
        ctx: 回合身份与隔离上下文（用户 / 角色 / 工作区 / 会话 / trace）。
        llm: 具 ``chat`` / ``chat_stream`` 的模型路由（测试用 fake）。
        tools: 学生工具 allowlist 注册表。
        messages: 已组装好的上下文消息（会在副本上追加，不修改调用方列表）。
        emit: 异步事件投递函数；事件形如 ``{"type": ..., "data": {...}}``。
        max_steps: 规划轮数上限。
        max_tool_calls: 工具执行次数上限。
        allow_write: 是否允许 WRITE / TASK 工具；regenerate/edit 传 ``False``。
        db: 请求级 DB 会话（读工具使用）；缺省时读工具使用独立会话。
        citation_collector: 收集工具返回的 citation，供编排层回填 SkillContext。
    """
    history: list[dict[str, Any]] = list(messages)
    steps = 0
    tool_calls_used = 0

    for step in range(max(0, int(max_steps))):
        steps = step + 1
        # 1) 非流式规划（工具目录完整暴露给模型）。
        # provider 层会把传入的 functions 再包一层 {"type":"function","function": f}，
        # 因此这里必须传内层 {name,description,parameters}，不能传完整 tools 包装
        # （双重包装会被 OpenAI 兼容服务判 400）。
        result = await llm.chat(
            history,
            functions=[s.get("function", s) for s in tools.all_schemas()],
            request_id=ctx.trace_id,
            scene=STUDENT_AGENT_SCENE,
        )
        raw_calls = _raw_tool_calls(result)
        calls = _normalize_calls(raw_calls, step=step)

        if not calls:
            # 2) 无工具调用 → 用流式生成最终文本（不传 functions）。
            await _stream_final(llm=llm, messages=history, ctx=ctx, emit=emit)
            return

        # 回灌 assistant 的 tool_calls，供下一轮规划理解已发生的事。
        history.append(
            {
                "role": "assistant",
                "content": result.get("content") or "",
                "tool_calls": [_assistant_tool_call(call) for call in calls],
            }
        )

        for call in calls:
            if tool_calls_used >= max(0, int(max_tool_calls)):
                await _emit_status(emit, "max_tool_calls", steps=steps, tool_calls=tool_calls_used)
                return

            await emit(
                {
                    "type": "tool_call",
                    "data": {
                        "tool_call_id": call["id"],
                        "name": call["name"],
                        "arguments": call["arguments"],
                    },
                }
            )

            tool_result = await _execute_call(
                ctx=ctx,
                tools=tools,
                call=call,
                allow_write=allow_write,
                db=db,
            )
            tool_calls_used += 1

            await emit({"type": "tool_result", "data": _result_event(call, tool_result)})
            if citation_collector is not None and tool_result.citation:
                citation_collector.extend(tool_result.citation)
            # 工具产物必须真正投影为既有 SSE 事件：cards/figures/actions 若只留在
            # tool_result.data 里，前端不会渲染题卡/确认卡/跳转按钮（真实事故）。
            await _emit_tool_artifacts(emit, tool_result)
            history.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(
                        _result_event(call, tool_result), ensure_ascii=False, default=str
                    ),
                }
            )

    # 预算到顶：如实发状态并结束（不抛异常，不伪造回答）。
    await _emit_status(emit, "max_steps", steps=steps, tool_calls=tool_calls_used)


# ---------------------------------------------------------------------- 规划 / 流式
def _raw_tool_calls(result: Any) -> list[Any]:
    if not isinstance(result, dict):
        return []
    calls = result.get("tool_calls")
    return list(calls) if calls else []


def _normalize_calls(raw_calls: list[Any], *, step: int) -> list[dict[str, Any]]:
    """把 provider 的 ``{id,name,arguments}``（或 OpenAI 形态）归一化。"""
    calls: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_calls):
        if not isinstance(raw, dict):
            continue
        function = raw.get("function") if isinstance(raw.get("function"), dict) else {}
        name = raw.get("name") or function.get("name") or ""
        call_id = raw.get("id") or f"call_{step}_{index}"
        arguments = raw.get("arguments")
        if arguments is None:
            arguments = function.get("arguments")
        calls.append(
            {
                "id": str(call_id),
                "name": str(name),
                "arguments": _arguments_for_event(arguments),
                "_raw_arguments": arguments,
            }
        )
    return calls


def _arguments_for_event(arguments: Any) -> Any:
    """事件里的 arguments 保持可 JSON 序列化（解析失败时保留原始字符串供排查）。"""
    if arguments is None:
        return {}
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str):
        try:
            parsed = json.loads(arguments) if arguments.strip() else {}
        except (json.JSONDecodeError, ValueError):
            return arguments
        return parsed if isinstance(parsed, dict) else arguments
    return str(arguments)


def _assistant_tool_call(call: dict[str, Any]) -> dict[str, Any]:
    """assistant 消息里的 tool_calls（内部 ``{id,name,arguments}`` 形态）。"""
    return {
        "id": call["id"],
        "name": call["name"],
        "arguments": call["arguments"],
    }


async def _stream_final(
    *, llm: Any, messages: list[dict[str, Any]], ctx: ActorContext, emit: EventEmitter
) -> None:
    """最终文本流式输出；只转发 ``token``，不转发 thinking / usage 等旁路事件。"""
    stream = llm.chat_stream(
        messages,
        request_id=ctx.trace_id,
        scene=STUDENT_AGENT_SCENE,
    )
    async for event in stream:
        if isinstance(event, dict) and "token" in event:
            await emit({"type": "token", "data": {"text": event["token"]}})


# ---------------------------------------------------------------------- 工具执行
async def _execute_call(
    *,
    ctx: ActorContext,
    tools: StudentToolRegistry,
    call: dict[str, Any],
    allow_write: bool,
    db: AsyncSession | None,
) -> ToolResult:
    """执行一次工具调用；任何失败都归一为 ``ToolResult(status="failed")``。"""
    name = call["name"]
    tool = tools.get(name)
    if tool is None:
        return ToolResult(status="failed", error="unknown_tool")

    kind = str(getattr(tool, "kind", "read"))
    if kind in _INTERNAL_KINDS:
        # internal 工具永不暴露给模型；模型若伪造调用名，必须拒绝。
        return ToolResult(status="failed", error="internal_tool_not_exposed")
    if not allow_write and kind in _WRITE_KINDS:
        return ToolResult(status="failed", error="write_disabled")

    args, error = _validate_args(tool, call.get("_raw_arguments"))
    if error is not None:
        return ToolResult(status="failed", error=error)

    # PolicyGate：注册 / 角色 / 场景 / 参数 / 风险 / 幂等。
    # 确认门由具体写工具自身执行（未确认返回 pending 卡），循环的 allow_write
    # 是引擎级总开关，因此这里以 confirmed=True 通过注册表层确认检查。
    decision = tools.evaluate(name, ctx, args, confirmed=True)
    if not decision.allowed:
        return ToolResult(status="failed", error=decision.error_code or "policy_denied")

    try:
        if kind in _WRITE_KINDS:
            from app.models.database import async_session_factory

            async with async_session_factory() as write_db:
                result = await tool.run(ctx, args, write_db)
                if result.status == "completed":
                    await write_db.commit()
                else:
                    await write_db.rollback()
            return result

        if db is not None:
            return await tool.run(ctx, args, db)

        from app.models.database import async_session_factory

        async with async_session_factory() as read_db:
            return await tool.run(ctx, args, read_db)
    except Exception as exc:  # noqa: BLE001 - 工具失败必须如实回执，绝不假成功
        return ToolResult(status="failed", error=f"{type(exc).__name__}: {exc}"[:200])


def _validate_args(tool: StudentTool, raw_arguments: Any) -> tuple[Any, str | None]:
    """把模型参数解析并校验为工具输入模型；非法参数 → 稳定失败原因。"""
    payload: Any = raw_arguments
    if payload is None:
        payload = {}
    elif isinstance(payload, str):
        text = payload.strip()
        if not text:
            payload = {}
        else:
            try:
                payload = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                return None, "invalid_arguments_json"
    if not isinstance(payload, dict):
        return None, "invalid_arguments_type"

    try:
        return tool.input_schema(**payload), None
    except ValidationError as exc:
        # 只回传类型化错误摘要，不泄露内部堆栈。
        first = exc.errors()[0] if exc.errors() else {}
        location = ".".join(str(part) for part in first.get("loc", ())) or "arguments"
        return None, f"invalid_arguments: {location}: {first.get('msg', 'invalid')}"[:200]


async def _emit_tool_artifacts(emit: EventEmitter, result: ToolResult) -> None:
    """把工具返回的 cards/figures/actions 真正投影为既有 SSE 事件。"""
    for item in result.cards or []:
        if isinstance(item, dict) and item.get("type") in ("card", "figure", "action"):
            await emit(item)
        elif isinstance(item, dict):
            await emit({"type": "card", "data": item})
    for action in result.actions or []:
        await emit({"type": "action", "data": action})


def _json_safe(value: Any) -> Any:
    """把任意工具结果归一为可 JSON 序列化（dataclass/Pydantic 等降级为 str）。

    工具可能返回 FocusRef 等非 JSON 对象；事件要经 SSE `json.dumps` 与 envelope
    JSONB 落库，任何不可序列化对象都不能让整条流崩溃。
    """

    def _default(obj: Any) -> Any:
        dump = getattr(obj, "model_dump", None)
        if callable(dump):
            return dump()
        return str(obj)

    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=_default))
    except (TypeError, ValueError):
        return str(value)


def _result_event(call: dict[str, Any], result: ToolResult) -> dict[str, Any]:
    """工具结果的稳定事件形状（同时用于回灌模型与前端折叠面板）。"""
    return {
        "tool_call_id": call["id"],
        "name": call["name"],
        "status": result.status,
        "data": _json_safe(result.data),
        "cards": _json_safe(result.cards),
        "actions": _json_safe(result.actions),
        "citation": _json_safe(result.citation),
        "error": result.error,
        "object_ref": _json_safe(result.object_ref),
    }


async def _emit_status(emit: EventEmitter, status: str, **extra: Any) -> None:
    await emit({"type": "status", "data": {"status": status, **extra}})


__all__ = ["STUDENT_AGENT_SCENE", "run_agent_loop"]
