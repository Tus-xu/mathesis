"""guided_v4 回合解释与提问暂停/恢复状态机（纯函数）。

学生提问优先：暂停主线、回答、给一次性恢复票，不自动拉回。
问题/知识缺口/求助/离题不消耗预算、不写错因、不推进目标。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from .state import as_v4_state

INTENT_KINDS = frozenset(
    {"answer", "question", "knowledge_gap", "help", "off_topic", "new_problem"}
)
CLARIFY_CONFIDENCE = 0.8


@dataclass
class TurnIntent:
    """受限分类器的结构化输出。"""

    kind: str
    has_attempt: bool = False
    question_focus: str | None = None
    kp_hint: str | None = None
    confidence: float = 0.0
    ambiguity: str | None = None
    reason: str | None = None

    @property
    def needs_clarification(self) -> bool:
        """低置信或存在歧义时先澄清，不直接判分。"""
        if self.ambiguity not in (None, ""):
            return True
        return self.confidence < CLARIFY_CONFIDENCE


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "是"}
    return False


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return min(1.0, max(0.0, number))


def _strip_code_fence(raw: str) -> str:
    text = raw.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].strip().startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _unknown_intent(reason: str = "") -> TurnIntent:
    return TurnIntent(
        kind="question",
        has_attempt=False,
        question_focus=None,
        kp_hint=None,
        confidence=0.0,
        ambiguity="unknown",
        reason=reason,
    )


def parse_intent(raw: str) -> TurnIntent:
    """解析分类器 JSON；未知 kind / 坏 JSON → 安全澄清，不当作答。"""
    if isinstance(raw, dict):
        data: Any = raw
    elif isinstance(raw, str):
        try:
            data = json.loads(_strip_code_fence(raw))
        except (json.JSONDecodeError, ValueError):
            return _unknown_intent("invalid_json")
    else:
        return _unknown_intent("invalid_type")

    if not isinstance(data, dict):
        return _unknown_intent("invalid_payload")

    kind = _optional_str(data.get("kind"))
    kind_value = kind.lower() if kind else ""
    if kind_value not in INTENT_KINDS:
        return _unknown_intent(_optional_str(data.get("reason")) or "unknown_kind")

    return TurnIntent(
        kind=kind_value,
        has_attempt=_as_bool(data.get("has_attempt")),
        question_focus=_optional_str(data.get("question_focus")),
        kp_hint=_optional_str(data.get("kp_hint")),
        confidence=_confidence(data.get("confidence", 0.0)),
        ambiguity=_optional_str(data.get("ambiguity")),
        reason=_optional_str(data.get("reason")) or "",
    )


def _dialogue(state: dict) -> dict:
    dialogue = state.get("dialogue")
    if not isinstance(dialogue, dict):
        dialogue = {}
        state["dialogue"] = dialogue
    dialogue.setdefault("state", "guiding")
    dialogue.setdefault("checkpoint", None)
    dialogue.setdefault("resume_ticket", None)
    dialogue.setdefault("pending_input", None)
    if not isinstance(dialogue.get("questions"), list):
        dialogue["questions"] = []
    if not isinstance(dialogue.get("generation"), int):
        dialogue["generation"] = 0
    dialogue.setdefault("active_card_ref", None)
    return dialogue


def _normalize_checkpoint(state: dict, checkpoint: dict | None) -> dict:
    dialogue = _dialogue(state)
    agenda = state.get("agenda") or {}
    normalized = dict(checkpoint) if isinstance(checkpoint, dict) else {}
    current_state = dialogue.get("state")
    if current_state == "paused_for_question":
        current_state = "guiding"
    if not normalized.get("state"):
        normalized["state"] = current_state or "guiding"
    if not normalized.get("goal_id"):
        normalized["goal_id"] = agenda.get("current_goal_id")
    normalized.setdefault("interaction_id", None)
    if normalized.get("card_ref") is None:
        normalized["card_ref"] = dialogue.get("active_card_ref")
    if normalized.get("pending_input") is None:
        normalized["pending_input"] = dialogue.get("pending_input")
    if not isinstance(normalized.get("generation"), int):
        normalized["generation"] = dialogue.get("generation", 0)
    return normalized


def _goal_by_id(state: dict, goal_id: str | None) -> dict | None:
    if not goal_id:
        return None
    for goal in (state.get("solution_belief") or {}).get("goals") or []:
        if goal.get("id") == goal_id:
            return goal
    return None


def pause_for_question(state: dict, intent: TurnIntent, checkpoint: dict) -> None:
    """把主线置为 ``paused_for_question``，保留原卡与 checkpoint。"""
    state = as_v4_state(state)
    dialogue = _dialogue(state)

    if not isinstance(dialogue.get("checkpoint"), dict):
        dialogue["checkpoint"] = _normalize_checkpoint(state, checkpoint)
    if isinstance(checkpoint, dict) and checkpoint.get("pending_input") is not None:
        dialogue["pending_input"] = checkpoint["pending_input"]

    sequence = len(dialogue["questions"]) + 1
    dialogue["questions"].append(
        {
            "id": f"q{sequence}",
            "seq": sequence,
            "kind": intent.kind,
            "has_attempt": bool(intent.has_attempt),
            "question_focus": intent.question_focus,
            "kp_hint": intent.kp_hint,
            "confidence": intent.confidence,
            "ambiguity": intent.ambiguity,
            "reason": intent.reason,
            "generation": dialogue.get("generation", 0),
            "answered": False,
            "resume_ticket_id": None,
        }
    )
    dialogue["state"] = "paused_for_question"
    # 新提问使上一张未消费的恢复票失效
    dialogue["resume_ticket"] = None


def answer_completed(state: dict) -> dict:
    """回答完成：递增代际，签发一次性 ``resume_ticket``，进入 resume_offer。"""
    state = as_v4_state(state)
    dialogue = _dialogue(state)
    checkpoint = dialogue.get("checkpoint")
    if not isinstance(checkpoint, dict):
        checkpoint = _normalize_checkpoint(state, {})
        dialogue["checkpoint"] = checkpoint

    generation = int(dialogue.get("generation", 0)) + 1
    ticket_id = f"rt-{generation}"
    active = dialogue.get("resume_ticket")
    while isinstance(active, dict) and active.get("id") == ticket_id:
        generation += 1
        ticket_id = f"rt-{generation}"
    dialogue["generation"] = generation

    ticket = {
        "id": ticket_id,
        "generation": generation,
        "goal_id": checkpoint.get("goal_id"),
        "consumed": False,
    }
    dialogue["resume_ticket"] = ticket
    dialogue["state"] = "resume_offer"

    for question in dialogue["questions"]:
        if not question.get("answered"):
            question["answered"] = True
            question["resume_ticket_id"] = ticket_id

    goal = _goal_by_id(state, ticket["goal_id"])
    goal_text = (goal or {}).get("text")
    return {
        "resume_ticket": dict(ticket),
        "goal_id": ticket["goal_id"],
        "goal_label": goal_text,
        "goal_hint": goal_text,
    }


def _apply_checkpoint(state: dict) -> dict:
    dialogue = _dialogue(state)
    checkpoint = dialogue.get("checkpoint")
    if not isinstance(checkpoint, dict):
        return {}
    dialogue["state"] = checkpoint.get("state") or "guiding"
    if checkpoint.get("pending_input") is not None:
        dialogue["pending_input"] = checkpoint["pending_input"]
    if checkpoint.get("card_ref") is not None:
        dialogue["active_card_ref"] = checkpoint["card_ref"]
    dialogue["checkpoint"] = None
    dialogue["resume_ticket"] = None
    return dict(checkpoint)


def restore_checkpoint(state: dict) -> dict:
    """取回并应用最近一次暂停的 checkpoint；无 checkpoint 时返回空 dict。"""
    state = as_v4_state(state)
    return _apply_checkpoint(state)


def consume_resume_ticket(state: dict, ticket: str) -> bool:
    """消费一次性恢复票；过期/旧代际/已消费返回 False 且不改状态。"""
    state = as_v4_state(state)
    dialogue = _dialogue(state)
    ticket_id = ticket.get("id") if isinstance(ticket, dict) else ticket
    if not isinstance(ticket_id, str) or not ticket_id:
        return False

    active = dialogue.get("resume_ticket")
    if not isinstance(active, dict) or active.get("consumed"):
        return False
    if active.get("id") != ticket_id:
        return False
    try:
        active_generation = int(active.get("generation", -1))
        current_generation = int(dialogue.get("generation", 0))
    except (TypeError, ValueError):
        return False
    if active_generation != current_generation:
        return False
    if dialogue.get("state") != "resume_offer":
        return False

    active["consumed"] = True
    restored = _apply_checkpoint(state)
    if not restored:
        dialogue["state"] = "guiding"
    return True


__all__ = [
    "CLARIFY_CONFIDENCE",
    "INTENT_KINDS",
    "TurnIntent",
    "answer_completed",
    "consume_resume_ticket",
    "parse_intent",
    "pause_for_question",
    "restore_checkpoint",
]
