"""学生端单 Agent 工具循环 —— 回合契约数据类。

本模块只定义跨层交换的稳定数据形状，不包含 IO / DB / provider 依赖：

- :class:`ActorContext`：一次回合的身份与隔离上下文（谁、在哪个工作区、哪个会话、
  哪个引擎、trace）。
- :class:`FocusRef`：当前聚焦的领域对象引用（题目 / 错题 / 引导会话等），
  ``revision`` 是由对象 ``updated_at`` 等派生出的值，不是新列。
- :class:`ToolInvocation`：模型提出的一次工具调用（含幂等键与可选目标对象）。
- :class:`ToolReceipt`：工具执行回执；``status`` 为限定字面量，保证下游可穷举。
- :class:`TurnPlan`：模型给出的单回合计划（以某对象为锚点的若干步骤）。

所有模型均为 Pydantic v2 ``BaseModel`` 且 ``extra="forbid"``，防止模型输出或调用方
携带未声明字段。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# 工具回执状态：pending 表示等待用户确认或长任务未完成；unknown 表示断连/超时后
# 无法确认真实落库结果（不得伪装成 completed）。
ReceiptStatus = Literal["completed", "failed", "pending", "unknown", "cancelled"]


class ActorContext(BaseModel):
    """一次 Agent 回合的身份与隔离上下文。"""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    role: str
    workspace: str
    conversation_id: str
    engine: str
    trace_id: str


class FocusRef(BaseModel):
    """当前聚焦的领域对象引用（不是新表，只是既有对象的稳定坐标）。"""

    model_config = ConfigDict(extra="forbid")

    kind: str
    id: str
    revision: str | None = None
    source_message_id: str | None = None


class ToolInvocation(BaseModel):
    """模型提出的一次工具调用。

    ``idempotency_key`` 由 ``(conversation_id, user_client_msg_id, tool, target)``
    派生（不基于 args），从而 regenerate 复用同一回执、edit 得到新键。
    """

    model_config = ConfigDict(extra="forbid")

    run_id: str
    tool_call_id: str
    tool: str
    version: int = 1
    args: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str
    target: FocusRef | None = None


class ToolReceipt(BaseModel):
    """工具执行回执（写操作与长任务的唯一事实源）。"""

    model_config = ConfigDict(extra="forbid")

    status: ReceiptStatus
    result_ref: dict[str, Any] | None = None
    error: str | None = None
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)
    side_effect_ref: str | None = None


class TurnPlan(BaseModel):
    """模型给出的单回合计划：以某对象为锚点的若干步骤。"""

    model_config = ConfigDict(extra="forbid")

    object: FocusRef
    steps: list[dict[str, Any]] = Field(default_factory=list)


__all__ = [
    "ActorContext",
    "FocusRef",
    "ReceiptStatus",
    "ToolInvocation",
    "ToolReceipt",
    "TurnPlan",
]
