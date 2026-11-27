"""guided_v4 预算账本（纯函数）。

计费单位：已提交且学生可操作的新主线教学动作。学生提问 / 恢复 / 同卡更新
不计费（``FREE_KINDS``）。最后一个预算位保留给收束。
"""

from __future__ import annotations

from typing import Any

from .state import (
    GOAL_MAX_MOVES,
    MOVES_LIMIT,
    MOVES_TARGET,
    SEGMENT_MAX_MOVES,
    as_v4_state,
    normalize_difficulty,
    plan_segments,
)

# 收束类动作：允许占用最后一个预算位，且不受单目标 4 动作限制
CLOSING_KINDS = frozenset({"close", "complete", "conclude", "closure", "wrap_up"})
# 段落切换动作：计入预算，但不受上一目标 4 动作上限约束
TRANSITION_KINDS = frozenset({"bridge"})
# 学生侧对话动作不消耗主线预算
FREE_KINDS = frozenset({"question", "knowledge_gap", "help", "off_topic"})


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _find_segment(state: dict, segment_id: str | None) -> dict | None:
    segments = (state.get("agenda") or {}).get("segments") or []
    for segment in segments:
        if segment.get("id") == segment_id:
            return segment
    return None


def can_spend(
    state: dict,
    kind: str,
    segment_id: str | None = None,
    goal_id: str | None = None,
) -> tuple[bool, str | None]:
    """判断还能否提交一个计费动作。

    返回 ``(True, None)`` 或 ``(False, reason)``，reason 取值：
    ``terminal`` / ``budget_exhausted`` / ``reserved_for_close`` /
    ``goal_cap`` / ``segment_cap`` / ``reserved_for_next``。
    """
    state = as_v4_state(state)
    kind_value = str(kind or "").strip().lower()

    dialogue_state = (state.get("dialogue") or {}).get("state")
    if dialogue_state == "terminal":
        return False, "terminal"

    if kind_value in FREE_KINDS:
        return True, None

    budget = state.get("budget") or {}
    difficulty = normalize_difficulty(budget.get("difficulty"))
    moves_used = _as_int(budget.get("moves_used"), 0)
    moves_limit = _as_int(budget.get("moves_limit"), MOVES_LIMIT[difficulty])
    if moves_used >= moves_limit:
        return False, "budget_exhausted"

    if kind_value in CLOSING_KINDS:
        return True, None

    # 最后一个预算位只能用于收束，不能继续发教学动作
    if moves_used + 1 >= moves_limit:
        return False, "reserved_for_close"

    agenda = state.get("agenda") or {}
    target_goal = goal_id or agenda.get("current_goal_id")
    goal_moves = budget.get("goal_moves") or {}
    if (
        kind_value not in TRANSITION_KINDS
        and target_goal
        and _as_int(goal_moves.get(target_goal), 0) + 1 > GOAL_MAX_MOVES
    ):
        return False, "goal_cap"

    segments = agenda.get("segments") or []
    # 单段题按全题硬上限（难题 10-15）治理；分段上限只约束多小问两段。
    # 桥接是离开已满段的唯一通道，不受段上限约束（仍受全题预算约束）。
    if len(segments) > 1 and kind_value not in TRANSITION_KINDS:
        target_segment = segment_id or agenda.get("current_segment_id")
        segment = _find_segment(state, target_segment)
        if segment is not None:
            segment_moves = budget.get("segment_moves") or {}
            used = _as_int(segment_moves.get(target_segment), 0)
            cap = _as_int(segment.get("move_cap"), SEGMENT_MAX_MOVES)
            if used + 1 > cap:
                return False, "segment_cap"
            reserve = _as_int(segment.get("reserved_for_next"), 0)
            if reserve > 0 and moves_used + 1 > moves_limit - reserve:
                return False, "reserved_for_next"

    return True, None


def spend(state: dict, move: dict) -> None:
    """把已经发生的动作写入账本与 ``committed_moves``。

    只做记账；不生成教学步骤列表、不推进目标状态。调用方应先通过
    ``can_spend`` 校验；账本按调用次数累加。
    """
    state = as_v4_state(state)
    if not isinstance(move, dict):
        raise TypeError("move must be a dict")

    budget = state.setdefault("budget", {})
    agenda = state.get("agenda") or {}
    difficulty = normalize_difficulty(budget.get("difficulty"))
    if not budget.get("moves_limit"):
        budget["moves_limit"] = MOVES_LIMIT[difficulty]

    cost = _as_int(move.get("budget_cost", 1), 1)
    if cost < 0:
        cost = 0
    goal_id = move.get("goal_id") or agenda.get("current_goal_id")
    segment_id = move.get("segment_id") or agenda.get("current_segment_id")

    committed = state.get("committed_moves")
    if not isinstance(committed, list):
        committed = []
        state["committed_moves"] = committed

    entry = dict(move)
    if not entry.get("id"):
        entry["id"] = f"m{_as_int(budget.get('moves_used'), 0) + len(committed) + 1}"
    entry["budget_cost"] = cost
    entry["goal_id"] = goal_id
    entry["segment_id"] = segment_id

    previous_turn = _as_int(state.get("turn_revision"), 0)
    entry["turn_revision"] = _as_int(entry.get("turn_revision"), previous_turn + 1)
    state["turn_revision"] = max(previous_turn, entry["turn_revision"])

    budget["moves_used"] = _as_int(budget.get("moves_used"), 0) + cost
    if goal_id:
        goal_moves = budget.get("goal_moves")
        if not isinstance(goal_moves, dict):
            goal_moves = {}
            budget["goal_moves"] = goal_moves
        goal_moves[goal_id] = _as_int(goal_moves.get(goal_id), 0) + cost
        # 账本必须同时反映到 agenda.goals 与 solution_belief.goals：JSONB 落库后
        # 两者是两个独立数组，_goals() 优先读 agenda；只更新 belief 会让引擎读到
        # 旧的 goal.moves_used，导致 goal_cap 提前触发或完成判定失真。
        new_goal_moves = goal_moves[goal_id]
        for holder in (
            state.get("solution_belief") or {},
            state.get("agenda") or {},
        ):
            for goal in holder.get("goals") or []:
                if goal.get("id") == goal_id:
                    goal["moves_used"] = new_goal_moves
    if segment_id:
        segment_moves = budget.get("segment_moves")
        if not isinstance(segment_moves, dict):
            segment_moves = {}
            budget["segment_moves"] = segment_moves
        segment_moves[segment_id] = _as_int(segment_moves.get(segment_id), 0) + cost

    budget["last_move_id"] = entry["id"]
    committed.append(entry)


def segment_bridge_ready(state: dict) -> bool:
    """上段目标完成且下段依赖可查时，允许生成桥接卡。"""
    from .state import _segment_bridge_ready

    return _segment_bridge_ready(as_v4_state(state))


__all__ = [
    "CLOSING_KINDS",
    "FREE_KINDS",
    "GOAL_MAX_MOVES",
    "MOVES_LIMIT",
    "MOVES_TARGET",
    "SEGMENT_MAX_MOVES",
    "TRANSITION_KINDS",
    "can_spend",
    "plan_segments",
    "segment_bridge_ready",
    "spend",
]
