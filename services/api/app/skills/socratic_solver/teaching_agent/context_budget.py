"""Teaching Agent v1 对话历史装载与上下文预算。

设计目标（2026-11-30 上下文整改）：

- **真实角色历史**：不再只把 ``recent_turns`` 摘要塞进一个 user JSON，而是从
  ``messages`` 表按当前活动分支装载真实 user/assistant 消息，交给模型原生
  多轮消息协议。这样同一窗口里学生说过的内容不会因为摘要条数上限而消失。
- **硬预算**：按字符预算裁剪历史；最近 N 条学生消息永远优先保留，较早内容
  按时间从旧到新丢弃。任何裁剪都只影响提示词，不影响数据库中的完整消息。
- **可观测**：返回 ``meta``（装载条数、保留条数、丢弃条数、估算字符数），
  写入 SSE meta，便于真实浏览器验收与线上排查。
- **失败安全**：DB 不可用/当前消息 id 非法/字段缺失时返回空历史，教学回合
  仍可继续；绝不因为历史装载失败阻断回答。
"""

from __future__ import annotations

import math
import uuid
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

DEFAULT_MAX_CHARS = 18_000
DEFAULT_MAX_MESSAGES = 32
DEFAULT_MIN_USER_MESSAGES = 8
DEFAULT_MESSAGE_CHARS = 1_600
DEFAULT_LOAD_LIMIT = 40


def estimate_tokens(text: str) -> int:
    """保守 token 估算：中文按约 1.2 字符/token，英文按约 4 字符/token。"""
    value = str(text or "")
    if not value:
        return 0
    cjk = sum(1 for char in value if "一" <= char <= "鿿")
    other = max(0, len(value) - cjk)
    return max(1, math.ceil(cjk / 1.2 + other / 4))


def _clip(text: Any, limit: int = DEFAULT_MESSAGE_CHARS) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _role(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value in {"student", "user"}:
        return "user"
    if value in {"tutor", "assistant", "ai"}:
        return "assistant"
    return ""


def normalize_history(history: list[dict] | None) -> list[dict]:
    """只保留合法 user/assistant 消息，并裁剪单条长度。"""
    items: list[dict] = []
    for message in history or []:
        if not isinstance(message, dict):
            continue
        role = _role(message.get("role"))
        content = _clip(message.get("content") or message.get("text"))
        if not role or not content:
            continue
        items.append({"role": role, "content": content})
    return items


def fit_history(
    history: list[dict] | None,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_messages: int = DEFAULT_MAX_MESSAGES,
    min_user_messages: int = DEFAULT_MIN_USER_MESSAGES,
    per_message_chars: int = DEFAULT_MESSAGE_CHARS,
) -> tuple[list[dict], dict]:
    """按预算裁剪历史，返回 ``(messages, meta)``。

    规则：
    1. 从最新消息往前保留，最近 ``min_user_messages`` 条学生消息强制保留；
    2. 其余消息只要不超字符预算就继续保留；
    3. 单条消息超过 ``per_message_chars`` 时截断（不删整条）；
    4. 输出保持原始时间顺序。
    """
    items = normalize_history(history)
    if not items:
        return [], {
            "loaded": 0,
            "kept": 0,
            "dropped": 0,
            "chars": 0,
            "estimated_tokens": 0,
            "min_user_messages": min_user_messages,
        }

    max_chars = max(2_000, int(max_chars or DEFAULT_MAX_CHARS))
    max_messages = max(4, int(max_messages or DEFAULT_MAX_MESSAGES))
    min_user_messages = max(1, int(min_user_messages or DEFAULT_MIN_USER_MESSAGES))
    per_message_chars = max(200, int(per_message_chars or DEFAULT_MESSAGE_CHARS))

    kept_rev: list[dict] = []
    used_chars = 0
    user_kept = 0
    for raw in reversed(items):
        message = {
            "role": raw["role"],
            "content": _clip(raw["content"], per_message_chars),
        }
        cost = len(message["content"]) + 16
        must_keep = message["role"] == "user" and user_kept < min_user_messages
        if not must_keep and (used_chars + cost > max_chars or len(kept_rev) >= max_messages):
            # 一旦进入预算耗尽区，更早的消息只会更旧；直接停止，保持连续窗口。
            break
        kept_rev.append(message)
        used_chars += cost
        if message["role"] == "user":
            user_kept += 1

    kept = list(reversed(kept_rev))
    return kept, {
        "loaded": len(items),
        "kept": len(kept),
        "dropped": max(0, len(items) - len(kept)),
        "chars": used_chars,
        "estimated_tokens": estimate_tokens("\n".join(item["content"] for item in kept)),
        "min_user_messages": min_user_messages,
        "max_chars": max_chars,
    }


async def load_conversation_history(
    ctx: Any,
    *,
    load_limit: int = DEFAULT_LOAD_LIMIT,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_messages: int = DEFAULT_MAX_MESSAGES,
    min_user_messages: int = DEFAULT_MIN_USER_MESSAGES,
) -> tuple[list[dict], dict]:
    """从当前 conversation 的活动消息分支装载最近历史。

    当前轮学生消息由调用方作为最后一条 user message 注入，因此这里按
    ``ctx.message_id`` 排除它，避免模型看到重复的学生发言。
    """
    conversation_id = str(getattr(ctx, "conversation_id", "") or "").strip()
    current_id = str(getattr(ctx, "message_id", "") or "").strip()
    if not conversation_id:
        return [], {"loaded": 0, "kept": 0, "dropped": 0, "reason": "no_conversation_id"}

    try:
        from sqlalchemy import select

        from app.models.message import Message
    except Exception as exc:  # noqa: BLE001 - 测试/极简环境无 ORM 时安全跳过
        logger.info("teaching_agent.history_import_failed", error=str(exc)[:160])
        return [], {"loaded": 0, "kept": 0, "dropped": 0, "reason": "orm_unavailable"}

    try:
        stmt = select(Message).where(
            Message.conversation_id == uuid.UUID(conversation_id),
            Message.role.in_(("user", "assistant")),
            Message.superseded_at.is_(None),
        )
        if current_id:
            try:
                stmt = stmt.where(Message.id != uuid.UUID(current_id))
            except (ValueError, TypeError):
                pass
        stmt = stmt.order_by(Message.created_at.desc()).limit(max(1, int(load_limit)))
        result = await ctx.db.execute(stmt)
        rows = list(result.scalars().all()) if result is not None else []
    except Exception as exc:  # noqa: BLE001 - 历史失败不阻断教学
        logger.info("teaching_agent.history_load_failed", error=str(exc)[:200])
        return [], {"loaded": 0, "kept": 0, "dropped": 0, "reason": "query_failed"}

    raw: list[dict] = []
    for row in reversed(rows):
        content = _clip(getattr(row, "content", ""), DEFAULT_MESSAGE_CHARS * 2)
        if not content:
            continue
        raw.append({"role": getattr(row, "role", ""), "content": content})

    kept, meta = fit_history(
        raw,
        max_chars=max_chars,
        max_messages=max_messages,
        min_user_messages=min_user_messages,
    )
    meta["reason"] = "ok"
    return kept, meta


__all__ = [
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MAX_MESSAGES",
    "DEFAULT_MIN_USER_MESSAGES",
    "estimate_tokens",
    "fit_history",
    "load_conversation_history",
    "normalize_history",
]
