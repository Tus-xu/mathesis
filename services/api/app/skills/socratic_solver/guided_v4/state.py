"""guided_v4 状态模型（纯函数）。

纪律：v4 状态里没有 ``plan.steps`` 教学序列。``committed_moves`` 只记录已经
发生的学生可见动作；教学下一步由引擎当轮在线决定。

状态写入 ``TutorSession.plan["v4"]``；``plan.engine`` 由入口层标记。
"""

from __future__ import annotations

import copy
from typing import Any

ENGINE = "guided_v4"

DIFFICULTIES = ("easy", "medium", "hard")

# v4 §5.1：难度硬上限与常规动作目标
MOVES_LIMIT: dict[str, int] = {"easy": 6, "medium": 10, "hard": 15}
MOVES_TARGET: dict[str, tuple[int, int]] = {
    "easy": (2, 4),
    "medium": (5, 8),
    "hard": (10, 15),
}
# 同一目标最多 4 个计费动作；禁止拆子目标重置计数
GOAL_MAX_MOVES = 4
# 分段规则：每段 ≤10，上段预留 ≥3 个后段动作（含收束）
SEGMENT_MAX_MOVES = 10
SEGMENT_RESERVE = 3

SNAPSHOT_FIELDS: tuple[str, ...] = (
    "session_id",
    "problem_revision",
    "turn_revision",
    "job_generation",
    "job_status_seq",
    "belief_version",
    "stage",
    "status_text",
    "readiness",
    "current_segment",
    "active_goal_public",
    "active_card_ref",
    "can_actions",
    "safe_error_code",
)

# 兼容编排层为 JSONB 浅合并采用的顶层 g4_* 持久化布局
G4_STATE_KEYS: dict[str, str] = {
    "problem": "g4_problem",
    "solution_belief": "g4_belief",
    "agenda": "g4_agenda",
    "dialogue": "g4_dialogue",
    "budget": "g4_budget",
    "job": "g4_job",
    "evidence": "g4_evidence",
    "committed_moves": "g4_moves",
}

_STATUS_TEXT = {
    "reading": "正在读题",
    "guiding": "引导中",
    "waiting_for_belief": "AI 正在后台解题",
    "paused_for_question": "正在回答你的问题",
    "resume_offer": "可以回到这道题",
    "terminal": "已完成",
}


def as_v4_state(value: dict) -> dict:
    """接受 ``plan`` 包装或 ``plan["v4"]`` 本身，返回 v4 内层状态。"""
    if not isinstance(value, dict):
        raise TypeError("state must be a dict")
    inner = value.get("v4")
    return inner if isinstance(inner, dict) else value


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_difficulty(difficulty: Any) -> str:
    if isinstance(difficulty, str):
        value = difficulty.strip().lower()
        if value in MOVES_LIMIT:
            return value
    return "medium"


def _normalize_sub_questions(sub_questions: Any) -> list[dict]:
    questions: list[dict] = []
    used_ids: set[str] = set()
    raw_items = sub_questions if isinstance(sub_questions, list) else []
    for index, raw in enumerate(raw_items):
        item = raw if isinstance(raw, dict) else {"text": str(raw)}
        candidate = _optional_str(item.get("id")) or f"q{index + 1}"
        question_id = candidate
        suffix = 2
        while question_id in used_ids:
            question_id = f"{candidate}-{suffix}"
            suffix += 1
        used_ids.add(question_id)
        question: dict[str, Any] = {
            "id": question_id,
            "label": _optional_str(item.get("label")) or f"第({index + 1})问",
            "text": _optional_str(item.get("text")) or "",
            "anchor": _optional_str(item.get("anchor")),
        }
        depends_on = item.get("depends_on")
        if depends_on is None:
            depends_on = item.get("dependency")
        if depends_on is None:
            depends_on = item.get("depends")
        if depends_on is not None:
            if isinstance(depends_on, str):
                depends_on = [depends_on]
            if isinstance(depends_on, (list, tuple)):
                question["depends_on"] = [str(dep).strip() for dep in depends_on if str(dep).strip()]
        if item.get("order") is not None:
            order = _as_int(item.get("order"), -1)
            if order >= 0:
                question["order"] = order
        questions.append(question)
    return questions


def _dependency_depths(questions: list[dict]) -> dict[str, int]:
    by_id = {question["id"]: question for question in questions}
    depths: dict[str, int] = {}

    def depth(question_id: str, seen: frozenset[str]) -> int:
        if question_id in depths:
            return depths[question_id]
        if question_id in seen:
            return 0
        question = by_id[question_id]
        deps = [dep for dep in question.get("depends_on") or [] if dep in by_id]
        if not deps:
            value = 0
        else:
            value = 1 + max(depth(dep, seen | {question_id}) for dep in deps)
        depths[question_id] = value
        return value

    for question in questions:
        depth(question["id"], frozenset())
    return depths


def _group_questions(questions: list[dict]) -> list[list[dict]]:
    if len(questions) < 2:
        return [questions]

    depths = _dependency_depths(questions)
    if any(value > 0 for value in depths.values()):
        roots = [question for question in questions if depths.get(question["id"], 0) == 0]
        dependents = [question for question in questions if depths.get(question["id"], 0) > 0]
        if roots and dependents:
            return [roots, dependents]

    if all(isinstance(question.get("order"), int) for question in questions):
        ordered = sorted(questions, key=lambda question: question["order"])
    else:
        ordered = list(questions)
    midpoint = (len(ordered) + 1) // 2
    return [ordered[:midpoint], ordered[midpoint:]]


def plan_segments(sub_questions: list[dict], difficulty: str) -> list[dict]:
    """把小题分成 1 段或 2 段。

    - 0/1 个小问 → 单段 ``seg1``；
    - 恰好 2 个 → ``seg1`` / ``seg2``；
    - 3+ → 优先按 ``depends_on`` 分组，否则按前后半分组，两段覆盖全部小问。
    每段 ``move_cap <= 10``；非末段 ``reserved_for_next >= 3``。
    """
    questions = _normalize_sub_questions(sub_questions)
    normalized_difficulty = normalize_difficulty(difficulty)
    move_cap = min(SEGMENT_MAX_MOVES, MOVES_LIMIT[normalized_difficulty])
    groups = _group_questions(questions)

    segments: list[dict] = []
    for index, group in enumerate(groups):
        is_last = index == len(groups) - 1
        if len(groups) == 1:
            label = group[0]["label"] if len(group) == 1 else "全题"
        elif index == 0:
            label = "上段"
        else:
            label = "下段"
        segments.append(
            {
                "id": f"seg{index + 1}",
                "index": index,
                "label": label,
                "sub_question_ids": [question["id"] for question in group],
                "goal_ids": [],
                "status": "active" if index == 0 else "pending",
                "move_cap": move_cap,
                "reserved_for_next": 0 if is_last else SEGMENT_RESERVE,
            }
        )
    return segments


def _build_goals(questions: list[dict], segments: list[dict]) -> list[dict]:
    by_id = {question["id"]: question for question in questions}
    goals: list[dict] = []
    for segment in segments:
        for question_id in segment["sub_question_ids"]:
            question = by_id[question_id]
            goal_id = f"g{len(goals) + 1}"
            goals.append(
                {
                    "id": goal_id,
                    "segment_id": segment["id"],
                    "sub_question_id": question_id,
                    "kind": "establish" if not goals else "derive",
                    "text": question["label"] or question["text"] or f"第{len(goals) + 1}步",
                    "required_claim_ids": [],
                    "status": "pending",
                    "moves_used": 0,
                    "max_moves": GOAL_MAX_MOVES,
                    "evidence": [],
                }
            )
            segment["goal_ids"].append(goal_id)

    if not goals:
        goals.append(
            {
                "id": "g1",
                "segment_id": segments[0]["id"],
                "sub_question_id": None,
                "kind": "establish",
                "text": "建立解题思路",
                "required_claim_ids": [],
                "status": "pending",
                "moves_used": 0,
                "max_moves": GOAL_MAX_MOVES,
                "evidence": [],
            }
        )
        segments[0]["goal_ids"].append("g1")

    goals[0]["status"] = "active"
    return goals


def new_state(problem: dict, difficulty: str, sub_questions: list[dict]) -> dict:
    """创建 v4 内层状态（不含 ``plan.steps``）。"""
    normalized_difficulty = normalize_difficulty(difficulty)
    problem_in = dict(problem) if isinstance(problem, dict) else {}
    if sub_questions is None:
        raw_questions = problem_in.get("sub_questions")
        sub_questions = raw_questions if isinstance(raw_questions, list) else []
    questions = _normalize_sub_questions(sub_questions)
    segments = plan_segments(questions, normalized_difficulty)
    goals = _build_goals(questions, segments)

    problem_state = {
        "revision": _as_int(problem_in.get("revision"), 1),
        "text": _optional_str(problem_in.get("text")) or "",
        "source": _optional_str(problem_in.get("source")) or "text",
        "sub_questions": copy.deepcopy(questions),
        "image": copy.deepcopy(problem_in["image"])
        if isinstance(problem_in.get("image"), dict)
        else None,
        "locked": bool(problem_in.get("locked", True)),
    }

    return {
        "problem": problem_state,
        "solution_belief": {
            "status": "pending",
            "version": 0,
            "claims": [],
            "goals": goals,
        },
        "agenda": {
            "segments": segments,
            "current_segment_id": segments[0]["id"],
            "current_goal_id": goals[0]["id"],
        },
        "dialogue": {
            "state": "reading",
            "checkpoint": None,
            "resume_ticket": None,
            "pending_input": None,
            "questions": [],
            "generation": 0,
            "active_card_ref": None,
        },
        "budget": {
            "difficulty": normalized_difficulty,
            "moves_used": 0,
            "moves_limit": MOVES_LIMIT[normalized_difficulty],
            "goal_moves": {},
            "segment_moves": {segment["id"]: 0 for segment in segments},
            "last_move_id": None,
        },
        "job": {
            "id": None,
            "generation": 1,
            "status_seq": 0,
            "status": "queued",
            "stage_text": None,
            "started_at": None,
            "deadline_at": None,
            "error_code": None,
            "truncated": False,
        },
        "evidence": {
            "retrieval_trace": [],
            "citations": [],
            "figure_refs": [],
        },
        "committed_moves": [],
        "turn_revision": 0,
    }


def _backfill_state(state: dict) -> None:
    problem = state.get("problem") if isinstance(state.get("problem"), dict) else {}
    budget = state.get("budget") if isinstance(state.get("budget"), dict) else {}
    difficulty = budget.get("difficulty") or problem.get("difficulty") or "medium"
    raw_questions = problem.get("sub_questions")
    if not isinstance(raw_questions, list):
        raw_questions = []
    template = new_state(problem, difficulty, raw_questions)

    for key, value in template.items():
        if key not in state:
            state[key] = value

    for key in ("solution_belief", "agenda", "dialogue", "budget", "job", "evidence"):
        target = state.get(key)
        if not isinstance(target, dict):
            state[key] = template[key]
            continue
        for sub_key, sub_value in template[key].items():
            target.setdefault(sub_key, sub_value)

    budget_state = state["budget"]
    budget_state["difficulty"] = normalize_difficulty(
        budget_state.get("difficulty") or difficulty
    )
    if not budget_state.get("moves_limit"):
        budget_state["moves_limit"] = MOVES_LIMIT[budget_state["difficulty"]]
    if not isinstance(budget_state.get("goal_moves"), dict):
        budget_state["goal_moves"] = {}
    if not isinstance(budget_state.get("segment_moves"), dict):
        budget_state["segment_moves"] = {}
    if not isinstance(budget_state.get("moves_used"), int):
        budget_state["moves_used"] = _as_int(budget_state.get("moves_used"), 0)

    dialogue_state = state["dialogue"]
    if not isinstance(dialogue_state.get("questions"), list):
        dialogue_state["questions"] = []
    if not isinstance(dialogue_state.get("generation"), int):
        dialogue_state["generation"] = _as_int(dialogue_state.get("generation"), 0)

    if not isinstance(state.get("committed_moves"), list):
        state["committed_moves"] = []
    if not isinstance(state.get("turn_revision"), int):
        state["turn_revision"] = _as_int(state.get("turn_revision"), 0)


def ensure_state(plan: dict) -> dict:
    """返回 ``plan["v4"]``；缺失时按旧 plan 信息创建并挂回。"""
    if not isinstance(plan, dict):
        raise TypeError("plan must be a dict")
    existing = plan.get("v4")
    if isinstance(existing, dict):
        _backfill_state(existing)
        return existing

    assembled = {
        name: plan[key]
        for name, key in G4_STATE_KEYS.items()
        if isinstance(plan.get(key), (dict, list))
    }
    if assembled:
        problem = assembled.get("problem")
        problem = problem if isinstance(problem, dict) else {}
        budget = assembled.get("budget")
        budget = budget if isinstance(budget, dict) else {}
        difficulty = budget.get("difficulty") or plan.get("difficulty") or "medium"
        questions = problem.get("sub_questions")
        state = new_state(
            problem,
            difficulty,
            questions if isinstance(questions, list) else [],
        )
        state.update(assembled)
        _backfill_state(state)
        return state

    problem = plan.get("problem")
    problem = dict(problem) if isinstance(problem, dict) else {}
    if not problem.get("text"):
        problem["text"] = (
            problem.get("question_text")
            or plan.get("question_text")
            or plan.get("problem_text")
            or ""
        )
    raw_questions = problem.get("sub_questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        plan_questions = plan.get("sub_questions")
        raw_questions = plan_questions if isinstance(plan_questions, list) else []
    difficulty = plan.get("difficulty") or problem.get("difficulty") or "medium"
    state = new_state(problem, difficulty, raw_questions)
    plan["v4"] = state
    return state


def _goals(state: dict) -> list[dict]:
    goals = (state.get("solution_belief") or {}).get("goals")
    return goals if isinstance(goals, list) else []


def _active_goal(state: dict) -> dict | None:
    goal_id = (state.get("agenda") or {}).get("current_goal_id")
    goals = _goals(state)
    for goal in goals:
        if goal.get("id") == goal_id:
            return goal
    for goal in goals:
        if goal.get("status") == "active":
            return goal
    return goals[0] if goals else None


def _segment_bridge_ready(state: dict) -> bool:
    agenda = state.get("agenda") or {}
    segments = agenda.get("segments") or []
    if len(segments) < 2:
        return False
    budget = state.get("budget") or {}
    moves_used = _as_int(budget.get("moves_used"), 0)
    moves_limit = _as_int(budget.get("moves_limit"), MOVES_LIMIT["hard"])
    if moves_used >= moves_limit:
        return False

    current_id = agenda.get("current_segment_id")
    index = next(
        (position for position, segment in enumerate(segments) if segment.get("id") == current_id),
        None,
    )
    if index is None or index >= len(segments) - 1:
        return False

    current_segment = segments[index]
    next_segment = segments[index + 1]
    if next_segment.get("status") in ("done", "complete"):
        return False

    goals_by_id = {goal.get("id"): goal for goal in _goals(state)}
    goal_ids = current_segment.get("goal_ids") or []
    if goal_ids:
        if any(goals_by_id.get(goal_id, {}).get("status") != "done" for goal_id in goal_ids):
            return False
    elif current_segment.get("status") not in ("done", "complete"):
        return False

    claims = {
        claim.get("id"): claim
        for claim in (state.get("solution_belief") or {}).get("claims") or []
    }
    for goal_id in next_segment.get("goal_ids") or []:
        goal = goals_by_id.get(goal_id) or {}
        for claim_id in goal.get("required_claim_ids") or []:
            claim = claims.get(claim_id)
            if not claim or not claim.get("verified"):
                return False
    return True


def readiness(state: dict) -> str:
    """公开就绪度：只返回 pending/partial/ready/failed 之一。"""
    goal = _active_goal(state)
    if goal and goal.get("status") == "done":
        return "ready"
    status = (state.get("solution_belief") or {}).get("status")
    return status if status in ("pending", "partial", "ready", "failed") else "pending"


def _can_actions(state: dict) -> list[str]:
    dialogue = state.get("dialogue") or {}
    budget = state.get("budget") or {}
    job = state.get("job") or {}
    dialogue_state = dialogue.get("state")
    if dialogue_state == "terminal":
        return []
    moves_used = _as_int(budget.get("moves_used"), 0)
    moves_limit = _as_int(budget.get("moves_limit"), 0)
    if moves_used >= moves_limit:
        return ["close"]
    if dialogue_state == "paused_for_question":
        return ["ask_question"]
    if dialogue_state == "resume_offer":
        return ["resume_goal"]
    if dialogue_state == "waiting_for_belief":
        if job.get("status") == "failed":
            return ["retry_belief", "abandon_problem"]
        if (state.get("solution_belief") or {}).get("status") == "ready":
            return ["wait_continue"]
        return ["wait_continue", "share_thought", "ask_question"]
    if _segment_bridge_ready(state):
        return ["enter_next_segment"]
    return []


def _active_card_ref(state: dict) -> str | None:
    dialogue = state.get("dialogue") or {}
    card_ref = dialogue.get("active_card_ref")
    if card_ref:
        return card_ref
    checkpoint = dialogue.get("checkpoint")
    if isinstance(checkpoint, dict):
        return checkpoint.get("card_ref")
    return None


def public_snapshot(plan: dict) -> dict:
    """§8.3 白名单快照；不含 claim 原文、推理、置信度、模型路由。"""
    state = ensure_state(plan)
    problem = state.get("problem") or {}
    dialogue = state.get("dialogue") or {}
    budget = state.get("budget") or {}
    job = state.get("job") or {}
    belief = state.get("solution_belief") or {}
    agenda = state.get("agenda") or {}
    active_goal = _active_goal(state)
    goal_public = None
    if active_goal:
        goal_public = {
            "id": active_goal.get("id"),
            "kind": active_goal.get("kind"),
            "text": active_goal.get("text"),
            "status": active_goal.get("status"),
            "moves_used": active_goal.get("moves_used", 0),
            "max_moves": active_goal.get("max_moves", GOAL_MAX_MOVES),
        }

    dialogue_state = dialogue.get("state")
    stage = job.get("status") or "queued"
    status_text = job.get("stage_text") or _STATUS_TEXT.get(dialogue_state, "引导中")
    snapshot = {
        "session_id": plan.get("session_id"),
        "problem_revision": problem.get("revision", 1),
        "turn_revision": state.get("turn_revision", 0),
        "job_generation": job.get("generation", 1),
        "job_status_seq": job.get("status_seq", 0),
        "belief_version": belief.get("version", 0),
        "stage": stage,
        "status_text": status_text,
        "readiness": readiness(state),
        "current_segment": agenda.get("current_segment_id"),
        "active_goal_public": goal_public,
        "active_card_ref": _active_card_ref(state),
        "can_actions": _can_actions(state),
        "safe_error_code": job.get("error_code"),
    }
    return {field: snapshot[field] for field in SNAPSHOT_FIELDS}


_BUDGET_EXPORTS = frozenset(
    {
        "CLOSING_KINDS",
        "FREE_KINDS",
        "TRANSITION_KINDS",
        "can_spend",
        "spend",
        "segment_bridge_ready",
    }
)

__all__ = [
    "DIFFICULTIES",
    "ENGINE",
    "G4_STATE_KEYS",
    "GOAL_MAX_MOVES",
    "MOVES_LIMIT",
    "MOVES_TARGET",
    "SEGMENT_MAX_MOVES",
    "SEGMENT_RESERVE",
    "SNAPSHOT_FIELDS",
    "as_v4_state",
    "ensure_state",
    "new_state",
    "normalize_difficulty",
    "plan_segments",
    "public_snapshot",
    "readiness",
]


def __getattr__(name: str) -> Any:
    # 兼容 ``from .state import can_spend``；真实实现位于 budget.py。
    if name in _BUDGET_EXPORTS:
        from . import budget as _budget

        return getattr(_budget, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
