"""学生端工具协议与注册表（计划 Task 3）。

设计要点（对应设计规格 §3.6 / §3.7 与 §3.11 R1–R9）：

- :class:`StudentTool` 是薄适配器的结构协议：只声明名称、类型、是否需要确认、
  输入模型与 ``run``；不绑定具体领域实现，工具实现由后续 Task 落在
  ``learner.py`` / ``knowledge.py`` / ``tutor.py`` 等模块。
- :class:`ToolResult` 是工具统一返回的**类型化**形状，禁止只返回 Markdown 字符串。
- :class:`StudentToolRegistry` 只做四件事：注册、按名查找、导出 OpenAI function
  schema、调用前策略裁决。**不是**第二套技能注册表——它只服务 student_agent
  内部工具目录。
- 策略裁决**复用** :class:`app.butler.policy.PolicyGate`：把学生工具映射为 butler
  ``ToolDefinition``，由真实 PolicyGate 执行「已注册 / 角色 / 场景 / 参数 / 风险 /
  WRITE 幂等 / M2 排除」；确认门（需确认的写工具未被用户确认）是本层在 PolicyGate
  之后的唯一附加裁决，复用既有稳定错误码 ``confirmation_required``。

``kind="internal"`` 的工具（如 ``learning.record_evidence``）只能被编排层内部调用，
不会出现在 ``all_schemas()``，模型看不到、也不能调用。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.butler.contracts import (
    ActorContext as ButlerActorContext,
)
from app.butler.contracts import (
    ActorRole,
    ButlerRequest,
    PlannedAction,
    ToolRisk,
)
from app.butler.policy import (
    ERROR_CONFIRMATION_REQUIRED,
    ERROR_UNKNOWN_TOOL,
    PolicyDecision,
    PolicyGate,
)
from app.butler.registry import ToolDefinition, ToolRegistry

#: 工具类型：read/write/task 对模型可见；internal 仅编排层内部调用。
ToolKind = Literal["read", "write", "internal", "task"]

#: 工具回执状态。``unavailable`` 用于契约已登记但能力本期未实现（如
#: ``lesson.deck.generate`` / ``math.verify_step``）——不得伪造 completed。
ToolStatus = Literal["completed", "failed", "pending", "unknown", "cancelled", "unavailable"]

#: 学生端允许的工具风险等级。EXTERNAL / ROLE_RESTRICTED 不得进入学生工具目录。
_STUDENT_ALLOWED_RISKS = frozenset({ToolRisk.READ, ToolRisk.WRITE, ToolRisk.LEARNING_ACTION})

#: kind → butler ToolRisk。task 视为需要幂等的写（长任务同样不得重复创建）。
_KIND_TO_RISK: dict[str, ToolRisk] = {
    "read": ToolRisk.READ,
    "internal": ToolRisk.LEARNING_ACTION,
    "write": ToolRisk.WRITE,
    "task": ToolRisk.WRITE,
}

#: workspace 缺失时的稳定场景名（butler scene 不允许空串）。
_DEFAULT_SCENE = "student_chat"


@dataclass(slots=True)
class ToolResult:
    """工具统一返回（类型化，不递归触发 SSE / 路由）。"""

    status: ToolStatus
    data: dict[str, Any] = field(default_factory=dict)
    cards: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    citation: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    object_ref: dict[str, Any] | None = None


class StudentTool(Protocol):
    """学生工具结构协议（薄适配器）。

    ``run`` 由编排层调用；读工具用请求级 ``db``，写工具由调用方传入独立
    session（R9）。``kind="internal"`` 的工具不得暴露给模型。
    """

    name: str
    kind: ToolKind
    requires_confirmation: bool
    input_schema: type[BaseModel]
    description: str

    async def run(self, ctx: ActorContext, args: BaseModel, db: AsyncSession) -> ToolResult: ...


class _AnyOutput(BaseModel):
    """butler ToolDefinition 要求的输出模型占位（PolicyGate 不校验输出）。"""

    model_config = ConfigDict(extra="allow")


async def _noop_handler(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    """butler ToolDefinition 要求的 handler 占位；PolicyGate 从不调用它。"""
    return {}


class StudentToolRegistry:
    """学生工具显式 allowlist 注册表（进程内，由编排层持有）。"""

    def __init__(self) -> None:
        self._tools: dict[str, StudentTool] = {}

    # ---------------------------------------------------------------- 注册 / 查找
    def register(self, tool: StudentTool) -> None:
        """注册一个工具；名称重复、kind 非法或输入模型非法时立即失败。"""
        name = getattr(tool, "name", None)
        if not isinstance(name, str) or not name:
            raise ValueError("student tool must declare a non-empty name")
        if name in self._tools:
            raise ValueError(f"duplicate student tool: {name}")
        kind = getattr(tool, "kind", None)
        if kind not in _KIND_TO_RISK:
            raise ValueError(f"invalid student tool kind: {kind!r}")
        schema = getattr(tool, "input_schema", None)
        if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
            raise TypeError(f"tool {name} input_schema must be a pydantic BaseModel subclass")
        self._tools[name] = tool

    def get(self, name: str) -> StudentTool | None:
        """按名查找；未知工具返回 ``None``（契约：不是抛异常）。"""
        return self._tools.get(name)

    def names(self) -> frozenset[str]:
        return frozenset(self._tools)

    def public_tools(self) -> tuple[StudentTool, ...]:
        """模型可见工具（``kind != "internal"``），按名称排序。"""
        return tuple(tool for tool in self._sorted_tools() if _kind(tool) != "internal")

    def _sorted_tools(self) -> list[StudentTool]:
        return [self._tools[name] for name in sorted(self._tools)]

    # ---------------------------------------------------------------- 模型目录
    def all_schemas(self) -> list[dict[str, Any]]:
        """输出 OpenAI function schema；``kind="internal"`` 不暴露给模型。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": _description(tool),
                    "parameters": tool.input_schema.model_json_schema(),
                },
            }
            for tool in self._sorted_tools()
            if _kind(tool) != "internal"
        ]

    # ---------------------------------------------------------------- 策略裁决
    def evaluate(
        self,
        name: str,
        ctx: ActorContext,
        args: BaseModel | Mapping[str, Any] | None = None,
        *,
        confirmed: bool = False,
    ) -> PolicyDecision:
        """调用前策略裁决：先过真实 PolicyGate，再检查确认门。

        - 未注册 → ``unknown_tool``；
        - 角色 / 场景 / 参数 / 风险 / 幂等 → 由 :class:`PolicyGate` 的稳定错误码裁决；
        - ``kind="write"``（或显式 ``requires_confirmation`` 的工具）在
          ``confirmed=False`` 时 → ``confirmation_required``。
        """
        tool = self.get(name)
        if tool is None:
            return PolicyDecision(
                allowed=False,
                error_code=ERROR_UNKNOWN_TOOL,
                message="tool is not registered",
                blocked_tool=name,
            )

        decision = self._policy_gate(tool, ctx).validate_action(
            _butler_request(ctx), _planned_action(tool, args)
        )
        if not decision.allowed:
            return decision

        if _requires_confirmation(tool) and not confirmed:
            return PolicyDecision(
                allowed=False,
                error_code=ERROR_CONFIRMATION_REQUIRED,
                message="write tool requires explicit user confirmation",
                blocked_tool=tool.name,
            )
        return decision

    def _policy_gate(self, tool: StudentTool, ctx: ActorContext) -> PolicyGate:
        # 每个工具映射为真实 butler ToolDefinition，交给真实 PolicyGate；
        # 若工具未声明 allowed_scenes，则把当前 workspace 作为默认场景，
        # 即“该工具在任何学生工作区可用”。
        registry = ToolRegistry()
        registry.register(_to_butler_definition(tool, default_scene=_scene(ctx)))
        return PolicyGate(registry, allowed_risks=_STUDENT_ALLOWED_RISKS)


# -------------------------------------------------------------------- 内部工具函数
def _kind(tool: StudentTool) -> str:
    return str(getattr(tool, "kind", "read"))


def _description(tool: StudentTool) -> str:
    description = getattr(tool, "description", None)
    return description if isinstance(description, str) and description else f"{tool.name} tool"


def _risk(tool: StudentTool, kind: str) -> ToolRisk:
    declared = getattr(tool, "risk", None)
    return ToolRisk(declared) if declared is not None else _KIND_TO_RISK[kind]


def _requires_confirmation(tool: StudentTool) -> bool:
    # 写工具强制需要确认（即使实现误写成 False）；task 工具按声明。
    if _kind(tool) == "write":
        return True
    return bool(getattr(tool, "requires_confirmation", False))


def _scene(ctx: ActorContext) -> str:
    return ctx.workspace or _DEFAULT_SCENE


def _as_frozenset(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, str):
        return frozenset({value})
    return frozenset(value)


def _to_butler_definition(tool: StudentTool, *, default_scene: str) -> ToolDefinition:
    kind = _kind(tool)
    roles = _as_frozenset(getattr(tool, "allowed_roles", None)) or frozenset({"student"})
    scenes = _as_frozenset(getattr(tool, "allowed_scenes", None)) or frozenset({default_scene})
    return ToolDefinition(
        name=tool.name,
        version=str(getattr(tool, "version", "1.0.0")),
        description=_description(tool),
        input_model=tool.input_schema,
        output_model=_AnyOutput,
        risk=_risk(tool, kind),
        allowed_roles=roles,
        allowed_scenes=scenes,
        idempotency_required=kind in ("write", "task"),
        handler=_noop_handler,
    )


def _args_payload(args: BaseModel | Mapping[str, Any] | None) -> dict[str, Any]:
    if args is None:
        return {}
    if isinstance(args, BaseModel):
        return args.model_dump()
    return dict(args)


def _planned_action(tool: StudentTool, args: BaseModel | Mapping[str, Any] | None) -> PlannedAction:
    return PlannedAction(
        tool_name=tool.name,
        arguments=_args_payload(args),
        reason="student_agent",
    )


def _uuid_for(raw: str) -> uuid.UUID:
    """把服务端 user_id 映射为 butler 所需的 UUID（不改变其身份语义）。"""
    try:
        return uuid.UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        return uuid.uuid5(uuid.NAMESPACE_URL, str(raw))


def _butler_request(ctx: ActorContext) -> ButlerRequest:
    return ButlerRequest(
        actor=ButlerActorContext(user_id=_uuid_for(ctx.user_id), role=ActorRole(ctx.role)),
        message="",
        scene=_scene(ctx),
        client_request_id=ctx.trace_id or "student_agent",
    )


__all__ = [
    "StudentTool",
    "StudentToolRegistry",
    "ToolKind",
    "ToolResult",
    "ToolStatus",
]
