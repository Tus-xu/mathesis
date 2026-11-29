"""学生端单 Agent 执行器（计划 Task 10 / 设计 §3.6 §3.7 §3.11 R5）。

:class:`StudentAgentExecutor` 实现既有 :class:`app.skills.base.SkillExecutor` 协议，
从而复用**同一套**注册表 / SSE / envelope / commit 主链路（不建第二套运行时）：

- **manifest 标记 ``routing="engine_only"``**：``skills`` 表仍可显示为 active，
  但 legacy 的 ``get_manifests_for_routing()`` 与 ``kernel/router.py`` 的 L2 候选
  必须过滤它（R5）。只有网关按 ``conversations.agent_engine`` 显式分流时才执行。
- **单回合**：``run`` 组装 :class:`AgentTurnContext`（复用 ContextAssembler + 记忆 +
  画像 + 附件 + FocusRef），把 :func:`app.agent.loop.run_agent_loop` 的 ``emit``
  经 ``asyncio.Queue`` 转成 ``yield``，事件形状仍是既有的 ``{type, data}``。
- **不发 meta / done**：这两个事件由网关主链路统一发（R2 / §7.7）；本执行器只输出
  ``token`` / ``tool_call`` / ``tool_result`` / ``status`` / ``card`` / ``figure`` /
  ``action`` / ``error`` 等增量事件。
- **失败如实上报**：回合内异常归一为 ``error`` 事件（稳定错误码），不伪造回答；
  消费者中途 ``aclose`` 时取消后台回合任务，不留下悬挂生产者。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Mapping
from typing import Any

import structlog

from app.agent.context import AgentTurnContext, build_turn_context, coerce_focus
from app.agent.contracts import ActorContext, FocusRef
from app.agent.loop import run_agent_loop
from app.agent.tools.base import StudentToolRegistry
from app.agent.tools.catalog import DEFAULT_TOOLS, build_default_registry
from app.skills.base import SkillContext, SkillExecutor

logger = structlog.get_logger()

#: 回合内未预期异常对外的稳定错误码（与其他技能保持 5xxxx 形态）。
_AGENT_RUNTIME_ERROR_CODE = 50001

#: 消费端等待事件期间不应触发事件循环的忙等；使用哨兵对象表示生产结束。
_STREAM_END = object()

_QUEUE_ITEM = dict[str, Any] | object


class StudentAgentExecutor(SkillExecutor):
    """学生端单 Agent 工具循环执行器（由网关按引擎分流调用）。"""

    manifest = {
        "id": "student_agent",
        "name": "学生 Agent",
        "version": "0.1.0",
        "description": "学生端单 Agent：模型自主决定教学与工具调用（读学情/知识库/题目，经确认写错题）。",
        # R5：engine_only 表示"只在网关按会话引擎显式分流时执行"，
        # 永不进入 legacy L2 Function Calling 候选。
        "routing": "engine_only",
        "trigger": [],
        "entry": "app.agent.orchestrator:StudentAgentExecutor",
        "permissions": [],
        "roles": ["student"],
        "presentation": "inline",
        "params_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "用户问题原文"},
                "client_msg_id": {"type": "string", "description": "当前用户回合 id"},
            },
            "required": ["question"],
        },
        "context_contract": {
            "need_rag": False,
            "need_profile": True,
            "max_history_turns": 10,
        },
    }

    async def run(self, params: dict, ctx: SkillContext) -> AsyncIterator[dict]:
        """执行一个学生 Agent 回合，逐个产出既有 ``{type, data}`` 事件。"""
        payload: Mapping[str, Any] = params if isinstance(params, Mapping) else {}
        question = str(payload.get("question") or payload.get("student_intent") or "")
        if not question:
            question = str(getattr(ctx, "message_id", "") or "")

        actor = _build_actor(payload, ctx)
        focus = _focus_from_payload(payload)
        attachments = _attachments_from_payload(payload)
        allowlist = _allowlist(payload)
        tools = _build_tools(allowlist)

        llm = getattr(ctx, "llm", None)
        if llm is None:
            from app.providers.router import get_model_router

            llm = get_model_router()

        agent_ctx: AgentTurnContext = await build_turn_context(
            actor=actor,
            question=question,
            focus=focus,
            attachments=attachments,
            tool_allowlist=allowlist,
            memory=getattr(ctx, "memory", None),
            context_assembler=getattr(ctx, "context_assembler", None),
            db=getattr(ctx, "db", None),
            active_role=getattr(ctx, "user_role", None) or actor.role,
            upto_message_id=getattr(ctx, "memory_upto", None),
            attachment_context=str(payload.get("attachment_context") or ""),
        )

        tutor_note = _tutor_context_note(payload)
        if tutor_note:
            # 旧 UI 的 tutor_action/tutor_session_id 是结构化动作；新引擎必须把它
            # 交给模型，否则「看答案/跳过/继续」等按钮语义会丢（capability gap）。
            agent_ctx.messages.append({"role": "system", "content": tutor_note})

        allow_write = _bool(payload.get("allow_write"), default=True)
        max_steps = _int(payload.get("max_steps"), default=6)
        max_tool_calls = _int(payload.get("max_tool_calls"), default=8)
        request_db = getattr(ctx, "db", None)

        queue: asyncio.Queue[_QUEUE_ITEM] = asyncio.Queue()
        citations: list[dict[str, Any]] = []

        async def emit(event: dict[str, Any]) -> None:
            await queue.put(event)

        async def produce() -> None:
            try:
                await run_agent_loop(
                    ctx=actor,
                    llm=llm,
                    tools=tools,
                    messages=agent_ctx.messages,
                    emit=emit,
                    max_steps=max_steps,
                    max_tool_calls=max_tool_calls,
                    allow_write=allow_write,
                    db=request_db,
                    citation_collector=citations,
                )
                mapped = _map_citations(citations)
                if mapped:
                    # citation 事件由主链路统一在技能结束后读取 SkillContext 发出。
                    ctx.set_citations(mapped)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 回合失败必须如实回执，不假成功
                logger.exception(
                    "student_agent.turn_failed",
                    conversation_id=actor.conversation_id,
                    user_id=actor.user_id,
                    trace_id=actor.trace_id,
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )
                await queue.put(
                    {
                        "type": "error",
                        "data": {
                            "code": _AGENT_RUNTIME_ERROR_CODE,
                            "message": "学生 Agent 运行失败，请稍后重试",
                            "recoverable": True,
                        },
                    }
                )
            finally:
                await queue.put(_STREAM_END)

        task = asyncio.create_task(produce())
        try:
            while True:
                item = await queue.get()
                if item is _STREAM_END:
                    break
                assert isinstance(item, dict)  # 仅 emit 会写入非哨兵项
                yield item
        finally:
            if not task.done():
                task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


# --------------------------------------------------------------------------- 参数归一
def _build_actor(payload: Mapping[str, Any], ctx: SkillContext) -> ActorContext:
    workspace = (
        payload.get("workspace")
        or payload.get("surface")
        or getattr(ctx, "workspace", None)
        or "student_chat"
    )
    return ActorContext(
        user_id=str(getattr(ctx, "user_id", "") or ""),
        role=str(getattr(ctx, "user_role", "") or "student"),
        workspace=str(workspace),
        conversation_id=str(getattr(ctx, "conversation_id", "") or ""),
        engine="student_agent",
        trace_id=str(getattr(ctx, "request_id", "") or ""),
    )


def _focus_from_payload(payload: Mapping[str, Any]) -> FocusRef | None:
    """从服务端参数推导当前焦点（``focus`` 优先，其次显式 id 字段）。"""
    explicit = coerce_focus(payload.get("focus") or payload.get("focus_ref"))
    if explicit is not None:
        return explicit
    for kind, key in (
        ("problem", "problem_id"),
        ("tutor_session", "tutor_session_id"),
        ("error", "error_id"),
        ("quiz_item", "quiz_item_id"),
    ):
        value = payload.get(key)
        if value:
            return FocusRef(kind=kind, id=str(value))
    return None


def _attachments_from_payload(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = payload.get("attachments")
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, Mapping)]
    image_ids = payload.get("image_file_ids")
    if isinstance(image_ids, list):
        return [{"kind": "image", "file_id": str(fid)} for fid in image_ids if fid]
    return []


def _allowlist(payload: Mapping[str, Any]) -> frozenset[str] | None:
    raw = payload.get("tool_allowlist")
    if raw is None:
        return None
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, (list, tuple, set, frozenset)):
        values = [str(item) for item in raw]
    else:
        return None
    return frozenset(value for value in values if value)


def _build_tools(allowlist: frozenset[str] | None) -> StudentToolRegistry:
    if allowlist is None:
        return build_default_registry()
    return build_default_registry(tools=[tool for tool in DEFAULT_TOOLS if tool.name in allowlist])


def _map_citations(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把工具 citation 映射为既有 citation 事件契约（n/source/kind/loc）。"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw or []:
        chunk_id = str(item.get("chunk_id") or "")
        if not chunk_id or chunk_id in seen:
            continue
        seen.add(chunk_id)
        out.append(
            {
                "n": len(out) + 1,
                "chunk_id": chunk_id,
                "source": str(item.get("title") or item.get("doc_title") or "教材"),
                "kind": "教材",
                "loc": "",
            }
        )
    return out


def _tutor_context_note(payload: Mapping[str, Any]) -> str | None:
    """把旧 UI 的结构化 tutor 动作翻译成模型可见的系统提示（不伪造用户原话）。"""
    action = str(payload.get("tutor_action") or "").strip()
    session_id = str(payload.get("tutor_session_id") or "").strip()
    step_no = payload.get("tutor_step_no")
    if not action and not session_id:
        return None
    parts = ["【学生本轮通过界面动作发起】"]
    if action:
        parts.append(f"tutor_action={action}")
    if session_id:
        parts.append(f"tutor_session_id={session_id}")
    if step_no not in (None, "", 0):
        parts.append(f"tutor_step_no={step_no}")
    parts.append(
        "如需继续引导，必须调用 tutor.continue 并原样传入 tutor_session_id 与该动作；"
        "不得把它当成新的自由文本题目。"
    )
    return " ".join(parts)


def _bool(value: Any, *, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off", ""}
    if value is None:
        return default
    return bool(value)


def _int(value: Any, *, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


__all__ = ["StudentAgentExecutor"]
