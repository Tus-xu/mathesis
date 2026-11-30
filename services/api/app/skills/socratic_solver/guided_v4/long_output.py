"""guided_v4 长输出 / 截断治理（纯函数）。

v4 §6：``finish_reason in {length, max_tokens}`` 且结构化输出不完整 → 按拒绝
处理，不得机械补 JSON 当成功；完整 JSON 即使 length 也保留。
原始 ``reasoning_content`` 永不进入 content / SSE / 历史 / 快照。
"""

from __future__ import annotations

import json

TRUNCATION_REASONS = frozenset({"length", "max_tokens", "max_output_tokens", "token_limit"})
SENTENCE_ENDS = "。！？!?"


class TruncatedOutput(Exception):
    """结构化输出被长度截断且无法完整解析。"""

    def __init__(self, finish_reason: str | None = None, message: str | None = None) -> None:
        self.finish_reason = finish_reason
        super().__init__(message or f"truncated structured output (finish_reason={finish_reason})")


def parse_json_object(raw: str) -> dict:
    """只接受单个 JSON 对象；失败 raise ``ValueError``。"""
    if not isinstance(raw, str):
        raise ValueError("raw output must be a string")
    text = raw.strip()
    if not text:
        raise ValueError("empty output")
    try:
        # strict=False：允许字符串内未转义的换行/制表符（模型多行 reply_md 常见）。
        data = json.loads(text, strict=False)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ValueError("expected a single JSON object")
    return data


def ensure_complete(finish_reason: str | None, raw: str) -> None:
    """长度截断 + 不完整 JSON → raise；完整 JSON 保留。"""
    reason = (finish_reason or "").strip().lower()
    if reason not in TRUNCATION_REASONS:
        return
    try:
        parse_json_object(raw)
    except ValueError as exc:
        raise TruncatedOutput(reason, "output truncated before a complete JSON object") from exc


def trim_to_sentences(text: str, max_sentences: int) -> tuple[str, bool]:
    """按中文句末标点截到句子边界，返回 ``(文本, 是否截断)``。"""
    source = text if isinstance(text, str) else ""
    if not source:
        return "", False
    try:
        limit = int(max_sentences)
    except (TypeError, ValueError):
        limit = 0
    if limit <= 0:
        return "", bool(source.strip())

    ends = [index + 1 for index, char in enumerate(source) if char in SENTENCE_ENDS]
    has_tail = bool(source[ends[-1] :].strip()) if ends else bool(source.strip())
    total = len(ends) + (1 if has_tail else 0)
    if total <= limit:
        return source, False

    cut = ends[limit - 1] if limit <= len(ends) else len(source)
    return source[:cut], bool(source[cut:].strip())


def strip_reasoning(content: str | None, reasoning: str | None) -> tuple[str, str]:
    """归一化正文并丢弃推理内容；第二项恒为 ``""``，防止推理外泄。"""
    text = content if isinstance(content, str) else ""
    hidden = reasoning.strip() if isinstance(reasoning, str) else ""
    if hidden:
        text = text.replace(hidden, "")
    return text.strip(), ""


__all__ = [
    "SENTENCE_ENDS",
    "TRUNCATION_REASONS",
    "TruncatedOutput",
    "ensure_complete",
    "parse_json_object",
    "strip_reasoning",
    "trim_to_sentences",
]
