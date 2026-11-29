"""学生端单 Agent 回合上下文装配（计划 Task 10 / 设计 §3.6 §3.7）。

职责：把一次用户消息 + 身份/会话 + 记忆/画像 + 附件 + :class:`FocusRef` 组装为
:class:`AgentTurnContext`，交给 :func:`app.agent.loop.run_agent_loop`。

- **复用既有内核**：上下文消息统一经 :class:`app.kernel.context.ContextAssembler`
  装配（与 chat / qa_rag 同一路径），不新增第二套 prompt 组装。
- **复用既有记忆/画像**：工作记忆与用户档案取自 :class:`app.kernel.memory.MemoryManager`，
  学情画像卡取自 :class:`app.services.learning_profile.LearningProfileService`；全部
  失败降级为空，不阻塞主链路（与 chat 的降级策略一致）。
- **附件与焦点是数据不是新表**：附件保留为元数据列表；焦点是既有对象的稳定坐标
  （:class:`FocusRef`），不创建新列。

本模块只做装配，不调用模型、不写库、不发事件。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext, FocusRef

#: 焦点允许的字段（FocusRef 为 ``extra="forbid"``，外部 dict 需先过滤）。
_FOCUS_FIELDS = ("kind", "id", "revision", "source_message_id")


@dataclass(slots=True)
class AgentTurnContext:
    """一次 Agent 回合的装配结果（只承载本轮数据，不含 IO 能力）。"""

    actor: ActorContext
    question: str
    messages: list[dict[str, Any]]
    focus: FocusRef | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)
    #: 模型可见工具白名单；``None`` 表示使用默认工具目录全集。
    tool_allowlist: frozenset[str] | None = None


def coerce_focus(value: Any) -> FocusRef | None:
    """把外部焦点（FocusRef / dict）归一为 :class:`FocusRef`；非法返回 ``None``。"""
    if value is None:
        return None
    if isinstance(value, FocusRef):
        return value
    if isinstance(value, Mapping):
        payload = {key: value[key] for key in _FOCUS_FIELDS if key in value}
        try:
            return FocusRef(**payload)
        except (ValidationError, TypeError):
            return None
    return None


def _fallback_messages(question: str) -> list[dict[str, Any]]:
    """无装配器时的最小安全上下文（不泄露系统提示词，也不伪造记忆）。"""
    return [
        {
            "role": "system",
            "content": (
                "你是 MathArena 高中数学学习助手。\n"
                "引导优先：先反问思路、给提示，只有学生明确要答案时才给完整解答；\n"
                "公式使用 $...$ 或 $$...$$；分步推理并给出依据；不确定时如实说明。\n"
                "可调用工具读取学情/知识库/题目或保存错题；写操作必须经用户确认。\n"
                "证据纪律：学情/掌握度只能依据 learner.get_profile 等工具的真实返回；"
                "无数据时明确说“暂无学情数据”，禁止臆断学生已掌握某知识点；"
                "引用只在知识库工具返回真实切片时给出，禁止编造出处。"
            ),
        },
        {"role": "user", "content": question or "继续"},
    ]


def _platform_map_text() -> str:
    """平台地图为纯内存构造（失败降级为空）。"""
    try:
        from app.services.platform_context import build_platform_map_text

        return build_platform_map_text()
    except Exception:  # noqa: BLE001 - 附加上下文失败不得阻塞回合
        return ""


async def _safe_working_memory(memory: Any, conversation_id: str, upto: str | None) -> Any:
    if memory is None or not conversation_id:
        return None
    try:
        from app.models.database import async_session_factory

        async with async_session_factory() as session:
            return await memory.get_working_memory(conversation_id, session, upto_message_id=upto)
    except Exception:  # noqa: BLE001 - 记忆失败降级为无记忆
        return None


async def _safe_user_profile(memory: Any, user_id: str) -> Any:
    if memory is None or not user_id:
        return None
    try:
        from app.models.database import async_session_factory

        async with async_session_factory() as session:
            return await memory.get_user_profile(user_id, session)
    except Exception:  # noqa: BLE001 - 画像失败降级为无画像
        return None


async def _safe_learning_profile_text(user_id: str, role: str) -> str:
    if not user_id:
        return ""
    try:
        from app.models.database import async_session_factory
        from app.services.learning_profile import get_learning_profile_service

        async with async_session_factory() as session:
            return (
                await get_learning_profile_service().build_profile_card_text(
                    session, user_id, role=role or "student"
                )
            ) or ""
    except Exception:  # noqa: BLE001 - 画像卡失败降级为空
        return ""


async def build_turn_context(
    *,
    actor: ActorContext,
    question: str,
    focus: FocusRef | None = None,
    attachments: list[dict[str, Any]] | None = None,
    tool_allowlist: frozenset[str] | None = None,
    memory: Any = None,
    context_assembler: Any = None,
    db: AsyncSession | None = None,  # noqa: ARG001 - 保留请求会话以与 skill 上下文对齐
    active_role: str | None = None,
    upto_message_id: str | None = None,
    attachment_context: str = "",
) -> AgentTurnContext:
    """组装 :class:`AgentTurnContext`。

    Args:
        actor: 回合身份与隔离上下文。
        question: 本轮用户消息（已合并服务端注入的附件文本）。
        focus: 当前焦点对象（可选）。
        attachments: 附件元数据（file_id/kind/name 等），只作为数据携带。
        tool_allowlist: 模型可见工具白名单；``None`` 为默认全集。
        memory: :class:`app.kernel.memory.MemoryManager`（可选，测试可注入 fake）。
        context_assembler: :class:`app.kernel.context.ContextAssembler`（可选）。
        db: 请求级会话（本函数不直接使用，装配走独立短会话，避免并发污染）。
        active_role: persona 角色；缺省用 ``actor.role``。
        upto_message_id: regenerate 的上下文截断点（含该消息）。
        attachment_context: 附件解析文本；追加到用户消息末尾（``<attachment>`` 包裹）。
    """
    role = active_role or actor.role or "student"
    text = str(question or "").strip()
    attachment_text = str(attachment_context or "").strip()
    if attachment_text:
        block = f"<attachment>\n{attachment_text}\n</attachment>"
        text = f"{text}\n\n{block}" if text else block
    if not text:
        text = "继续"

    working_memory = None
    user_profile = None
    learning_profile_text = ""
    if memory is not None:
        working_memory, user_profile, learning_profile_text = await asyncio.gather(
            _safe_working_memory(memory, actor.conversation_id, upto_message_id),
            _safe_user_profile(memory, actor.user_id),
            _safe_learning_profile_text(actor.user_id, role),
        )

    messages: list[dict[str, Any]]
    if context_assembler is not None:
        try:
            messages = await context_assembler.assemble(
                user_message=text,
                active_role=role,
                working_memory=working_memory,
                user_profile=user_profile,
                learning_profile_text=learning_profile_text,
                platform_map_text=_platform_map_text(),
            )
        except Exception:  # noqa: BLE001 - 装配失败降级为最小上下文，不阻塞回合
            messages = _fallback_messages(text)
    else:
        messages = _fallback_messages(text)

    # Agent 纪律：无论走 ContextAssembler 还是 fallback，都必须显式告诉模型
    # “附件内容可读、页面跳转要调工具、引用要来自真实切片”，否则模型会否认能力。
    rules = _agent_tool_rules()
    if messages and messages[0].get("role") == "system":
        # 前置而非追加：persona 里残留旧 precheck 时代的“系统会自动跳转”等描述，
        # 必须让 Agent 纪律在 system 开头以最高优先级覆盖它。
        messages[0]["content"] = f"{rules}\n\n{messages[0]['content']}"
    else:
        messages.insert(0, {"role": "system", "content": rules})

    return AgentTurnContext(
        actor=actor,
        question=text,
        messages=list(messages),
        focus=coerce_focus(focus),
        attachments=[dict(item) for item in (attachments or []) if isinstance(item, Mapping)],
        tool_allowlist=tool_allowlist,
    )


def _agent_tool_rules() -> str:
    """学生 Agent 的工具与证据纪律（对所有模型/场景生效）。"""
    return (
        "## 学生 Agent 工具纪律（最高优先级，覆盖下文任何相反描述）\n"
        "1. 用户消息中的 <attachment>...</attachment> 是服务端已解析的附件正文；"
        "你必须阅读并基于它回答，禁止声称“看不到附件/没有查看附件功能”。\n"
        "2. 涉及打开/跳转平台页面（错题本、练题中心、学情报告、知识图谱、任务中心等）时，"
        "必须调用 platform.open_page 并等待真实 action 回执；禁止只口头说“已为你打开/正在跳转”。"
        "下文若写“系统会自动跳转/不要输出 JSON”，那是旧引擎规则，本引擎不适用。\n"
        "3. 知识库/教材查询必须调用 knowledge.retrieve；引用只能来自工具返回的真实切片，"
        "正文用【N】标注，N 与 citation 顺序一致；无切片时如实说没找到，禁止编造出处。\n"
        "4. 学情/掌握度只能依据 learner.get_profile 的真实返回；无数据时明确说暂无数据，"
        "禁止臆断学生已掌握。\n"
        "5. 工具失败/降级时如实告知，不得把失败包装成成功。"
    )


__all__ = ["AgentTurnContext", "build_turn_context", "coerce_focus"]
