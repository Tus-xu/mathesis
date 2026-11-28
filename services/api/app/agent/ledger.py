"""学生端单 Agent —— 工具调用 DB 幂等账本（计划 Task 4 / 设计 §3.4 R4）。

幂等键 **不含 args**：

    key = sha256(f"{conversation_id}|{user_client_msg_id}|{tool}|{target_key}")

因此同一用户消息的 regenerate（args 被模型改写）仍复用既有回执；edit 产生新的用户
消息则得到新键。target_key 由 :class:`~app.agent.contracts.FocusRef`（或 dict/None）
归一而成。

DB 级唯一性由 Alembic 迁移在 ``tool_invocations.idempotency_key`` 上加**全局唯一**
约束保证（表无 user_id 列，见设计 R4）。本仓库现有 ``ToolInvocation.run_id`` 为
NOT NULL 外键（指向 ``agent_runs``），故 ``claim`` 在新建一行时自备一条最小
``AgentRun`` 作为账本父行（同一幂等键使用稳定的 ``client_request_id``，重复/并发
claim 不会产生多条孤儿 run）。

用法（WRITE 工具，独立 session）：::

    row, is_new = await ToolInvocationRepo.claim(
        db, user_id=uid, conversation_id=conv, user_client_msg_id=msg,
        tool="error.save", target_ref=focus, args=args,
    )
    if is_new:
        ... 执行真实写入 ...
        await ToolInvocationRepo.complete(db, row, status="completed", result_ref={"..."})
    await db.commit()
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.agent_run import AgentRun, ToolInvocation


def _as_uuid(value: Any) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def _target_key(target_ref: Any) -> str:
    """把 FocusRef / dict / None 归一为稳定字符串（幂等键的 target 段）。"""
    if target_ref is None:
        return ""
    if isinstance(target_ref, dict):
        try:
            return json.dumps(
                target_ref, sort_keys=True, separators=(",", ":"), default=str
            )
        except (TypeError, ValueError):
            return str(target_ref)
    kind = getattr(target_ref, "kind", None)
    ident = getattr(target_ref, "id", None)
    if kind is not None or ident is not None:
        revision = getattr(target_ref, "revision", None)
        return f"{kind or ''}:{ident or ''}:{revision or ''}"
    return str(target_ref)


def build_idempotency_key(
    *,
    conversation_id: Any,
    user_client_msg_id: Any,
    tool: str,
    target_ref: Any = None,
) -> str:
    """计算幂等键：sha256(conversation_id|user_client_msg_id|tool|target_key)。"""
    raw = f"{conversation_id}|{user_client_msg_id}|{tool}|{_target_key(target_ref)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _digest(value: Any) -> str | None:
    if value is None:
        return None
    try:
        payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        payload = str(value)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ToolInvocationRepo:
    """工具调用幂等账本。

    ``claim`` 用调用方传入的独立 ``db`` 会话（WRITE 工具应为 ``async_session_factory``
    的独立会话，避免污染请求级会话）；``complete`` 更新同一行后由调用方提交。
    """

    @staticmethod
    async def claim(
        db,
        *,
        user_id: Any,
        conversation_id: Any,
        user_client_msg_id: Any,
        tool: str,
        target_ref: Any = None,
        args: Any = None,
    ) -> tuple[ToolInvocation, bool]:
        """占位一次工具调用，返回 ``(row, is_new)``。

        - 命中既有幂等键 → ``(existing_row, False)``（不重复写）；
        - 否则新建账本行 → ``(new_row, True)``；
        - 并发下唯一约束冲突 → 回滚后回查，返回胜者行 ``(row, False)``。
        """
        key = build_idempotency_key(
            conversation_id=conversation_id,
            user_client_msg_id=user_client_msg_id,
            tool=tool,
            target_ref=target_ref,
        )

        existing = await db.scalar(
            select(ToolInvocation).where(ToolInvocation.idempotency_key == key)
        )
        if existing is not None:
            return existing, False

        try:
            run = AgentRun(
                id=uuid.uuid4(),
                user_id=_as_uuid(user_id),
                role="student",
                scene="student_agent",
                client_request_id=f"toolinv-{key}",
                intent="",
                status="running",
            )
            db.add(run)
            await db.flush()

            row = ToolInvocation(
                run_id=run.id,
                tool_name=tool,
                tool_version="1",
                status="running",
                idempotency_key=key,
                arguments_digest=_digest(args),
            )
            db.add(row)
            await db.flush()
            return row, True
        except IntegrityError:
            # 并发重复：另一方已插入同一幂等键 → 回滚本次（含临时 AgentRun）后回查。
            await db.rollback()
            existing = await db.scalar(
                select(ToolInvocation).where(ToolInvocation.idempotency_key == key)
            )
            if existing is None:
                raise
            return existing, False

    @staticmethod
    async def complete(
        db,
        row: ToolInvocation,
        status: str,
        result_ref: Any = None,
        error: str | None = None,
    ) -> ToolInvocation:
        """把账本行标记为终态（调用方负责 commit）。"""
        row.status = status
        if result_ref is not None:
            row.result_digest = _digest(result_ref)
        if error is not None:
            row.error_code = str(error)[:64]
        await db.flush()
        return row


__all__ = ["ToolInvocationRepo", "build_idempotency_key"]
