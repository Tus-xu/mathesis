"""v4 引导式解题编排层。

纪律（v4 §1/§15）：
- 不读取 `plan.steps` 作为教学序列；只把求解结果转成 solution_belief 的 claim 证据。
- 学生可见动作全部由当轮输入、当前目标与可用证据在线决定。
- 状态按顶层 `g4_*` 键持久化，后台只写 belief/job，前台只写 dialogue/budget/agenda/
  evidence/moves，利用 JSONB 浅合并避免互相覆盖。
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

import structlog

from . import budget as g4budget
from . import dialogue as g4dialogue
from . import long_output as g4long
from . import prompts as g4prompts
from . import state as g4state
from .belief import build_belief
from .knowledge import MissingCitations, build_backtrack, require_citations, retrieve

logger = structlog.get_logger(__name__)

_STATE_KEYS = {
    "problem": "g4_problem",
    "solution_belief": "g4_belief",
    "agenda": "g4_agenda",
    "dialogue": "g4_dialogue",
    "budget": "g4_budget",
    "job": "g4_job",
    "evidence": "g4_evidence",
    "committed_moves": "g4_moves",
}

_QUESTION_HINT_RE = re.compile(r"为什么|怎么|如何|不懂|不会|没学过|什么是|请问|是不是|能不能|\?|？")
_SUBQ_RE = re.compile(r"[（(]\s*([1-9])\s*[）)]")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])")


# --------------------------------------------------------------------------- #
# 状态存取
# --------------------------------------------------------------------------- #


def is_v4_session(session: Any) -> bool:
    return str((getattr(session, "plan", None) or {}).get("engine") or "") == "guided_v4"


def split_state(st: dict, keys: tuple[str, ...] | None = None) -> dict:
    use = keys or tuple(_STATE_KEYS)
    return {_STATE_KEYS[k]: st[k] for k in use if k in _STATE_KEYS and k in st}


def load_state(plan: dict | None) -> dict:
    plan = plan or {}
    st = {name: plan.get(key) for name, key in _STATE_KEYS.items()}
    if not st.get("problem"):
        st["problem"] = {"revision": 1, "text": "", "source": "text", "sub_questions": []}
    if not st.get("solution_belief"):
        st["solution_belief"] = {"status": "pending", "version": 0, "claims": [], "goals": []}
    if not st.get("agenda"):
        st["agenda"] = {
            "segments": [],
            "goals": [],
            "current_segment_id": None,
            "current_goal_id": None,
        }
    if not st.get("dialogue"):
        st["dialogue"] = {
            "state": "reading",
            "checkpoint": None,
            "resume_ticket": None,
            "pending_input": None,
            "questions": [],
            "bridge_ticket": None,
        }
    if not st.get("budget"):
        st["budget"] = {
            "difficulty": "medium",
            "moves_used": 0,
            "moves_limit": 10,
            "goal_moves": {},
            "segment_moves": {},
            "last_move_id": None,
        }
    if not st.get("job"):
        st["job"] = {
            "id": None,
            "generation": 1,
            "status_seq": 0,
            "status": "pending",
            "stage_text": None,
            "started_at": None,
            "deadline_at": None,
            "error_code": None,
            "truncated": False,
        }
    if not st.get("evidence"):
        st["evidence"] = {"retrieval_trace": [], "citations": [], "figure_refs": []}
    if not isinstance(st.get("committed_moves"), list):
        st["committed_moves"] = []
    return st


def _plan_topics(st: dict, enabled: bool) -> list[dict] | None:
    """从 plan 缓存解析课标 topics（纯函数，便于单测）。

    flag 关 → 恒 None（旧检索/回溯行为逐字节不变，即使旧 plan 残留 topics）；
    flag 开 → 只保留 dict 且带非空 `code` 的条目；无有效条目 → None。
    F4（控制器裁决）：检索入口传**全部**缓存 topics——低置信 topic 仍可扩展
    name/alias query；只有 ≥0.6 的 topic 会在 ``knowledge.retrieve`` 内以
    ``topic_codes`` 收窄召回。回溯强候选改用 ``_plan_confident_topics``。
    引擎绝不在此调用 tagger：只复用后台标注写回的缓存，避免请求共享 session 上
    的 2s 取消风险。
    """
    if not enabled:
        return None
    problem = (st or {}).get("problem") or {}
    raw = problem.get("topics") if isinstance(problem, dict) else None
    if not isinstance(raw, list):
        return None
    topics = [
        dict(topic)
        for topic in raw
        if isinstance(topic, dict) and str(topic.get("code") or "").strip()
    ]
    return topics or None


def _plan_confident_topics(st: dict, enabled: bool) -> list[dict] | None:
    """只保留高置信（≥0.6）plan topics：仅用于 backtrack 强候选（F4）。

    低置信 tag 仍留在 plan 缓存（检索扩展可用），但绝不进入回溯的
    ``topic_codes``。没有高置信 topic → None（而不是 ``[]``）。"""
    from .knowledge import TOPIC_CONFIDENCE_THRESHOLD

    topics = _plan_topics(st, enabled)
    if not topics:
        return None
    strong = [topic for topic in topics if _topic_confidence(topic) >= TOPIC_CONFIDENCE_THRESHOLD]
    return strong or None


def _topic_confidence(topic: dict) -> float:
    try:
        value = float(topic.get("confidence") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if value != value or value < 0:  # NaN / 负值
        return 0.0
    return value


def _plan_topic_queries(st: dict, enabled: bool, limit: int = 2) -> list[str] | None:
    """后台标注持久化的教材式查询（``g4_problem.topic_queries``），最多 2 条。

    flag 关 → 恒 None；只接受非空字符串；无有效条目 → None。
    """
    if not enabled:
        return None
    problem = (st or {}).get("problem") or {}
    raw = problem.get("topic_queries") if isinstance(problem, dict) else None
    if not isinstance(raw, list):
        return None
    queries = [
        str(query).strip() for query in raw if isinstance(query, str) and str(query).strip()
    ][:limit]
    return queries or None


async def _persist(
    executor: Any,
    session: Any,
    ctx: Any,
    st: dict,
    keys: tuple[str, ...] | None = None,
) -> None:
    payload = split_state(st, keys)
    # v4 接管后离开 reading stage，避免后续回合再次落回旧读题链路
    payload["stage"] = ""
    payload["phase"] = "guiding"
    # F5：标注保留由 `_write_plan_merge` → SQL 在执行时完成（payload 带
    # g4_problem 时走单条 jsonb_set 合并），这里不再做 Python 预读。
    # no_autoflush：读当前行前绝不能让本事务先把内存 plan flush 出去。
    with ctx.db.no_autoflush:
        await executor._write_plan_merge(ctx.db, session.id, payload)
    # 合并后把 plan 标记为已提交：内存里仍是 payload 版本（不含 SQL 侧保留的
    # 后台标注），若保持 dirty，下一次 flush/commit 会整列回写把它擦掉。
    executor._set_plan_committed(session, {**(session.plan or {}), **payload})
    await ctx.db.commit()


def initial_plan_payload(question: str, image_sha: str | None = None) -> dict:
    """新题初始化：只建题面/空 agenda/预算，不生成任何教学步骤。"""
    subqs = extract_sub_questions(question)
    # 多小问 = 大题：按 hard 预算（10-15）并允许目标拆分，不依赖 solver 自报难度
    difficulty = "hard" if len(subqs) >= 2 else "medium"
    st = g4state.new_state(
        {
            "revision": 1,
            "text": question,
            "source": "image" if image_sha else "text",
            "sub_questions": subqs,
            "image_sha256": image_sha,
        },
        difficulty,
        subqs,
    )
    payload = split_state(st)
    payload["engine"] = "guided_v4"
    return payload


def extract_sub_questions(text: str) -> list[dict]:
    text = text or ""
    matches = list(_SUBQ_RE.finditer(text))
    out: list[dict] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if len(body) < 3:
            continue
        out.append({"id": f"q{i + 1}", "label": f"第({m.group(1)})问", "text": body[:400]})
    if not out and text.strip():
        out = [{"id": "q1", "label": "本题", "text": text.strip()[:400]}]
    return out


# --------------------------------------------------------------------------- #
# agenda / belief
# --------------------------------------------------------------------------- #


def _goals(st: dict) -> list[dict]:
    return st["agenda"].get("goals") or st["solution_belief"].get("goals") or []


def _current_goal(st: dict) -> dict | None:
    gid = st["agenda"].get("current_goal_id")
    for goal in _goals(st):
        if goal.get("id") == gid:
            return goal
    for goal in _goals(st):
        if goal.get("status") in (None, "pending", "active"):
            return goal
    return None


def _hydrate_goal_text(st: dict, goals: list[dict]) -> None:
    subs = {s.get("id"): s for s in (st["problem"].get("sub_questions") or [])}
    for goal in goals:
        sub = subs.get(goal.get("sub_question_id"))
        if sub and sub.get("text"):
            current = str(goal.get("text") or "")
            # hard 拆分目标的文本带着「理解/推导」语义，不能被小问原文覆盖成两份相同文本
            if not current.startswith(("理解与建模：", "推导与结论：")):
                goal["text"] = str(sub["text"])[:240]
                goal["label"] = sub.get("label") or goal.get("label")


def _repair_goal_segments(st: dict, goals: list[dict]) -> None:
    """belief 落库可能丢 segment_id；按 sub_question_id 从 segments 反查补齐。"""
    segments = st["agenda"].get("segments") or []
    for goal in goals:
        if goal.get("segment_id"):
            continue
        sub_id = goal.get("sub_question_id")
        for seg in segments:
            if sub_id and sub_id in (seg.get("sub_question_ids") or []):
                goal["segment_id"] = seg["id"]
                break
        if not goal.get("segment_id") and segments:
            goal["segment_id"] = segments[0]["id"]


def _ensure_goals(st: dict) -> None:
    if _goals(st):
        _hydrate_goal_text(st, _goals(st))
        _repair_goal_segments(st, _goals(st))
        return
    subs = st["problem"].get("sub_questions") or extract_sub_questions(
        st["problem"].get("text", "")
    )
    if not subs:
        return
    segments = g4budget.plan_segments(subs, st["budget"].get("difficulty", "medium"))
    if not segments:
        segments = [
            {
                "id": "seg1",
                "label": "本题",
                "goal_ids": [],
                "status": "active",
                "reserved_for_next": 0,
                "move_cap": 10,
            }
        ]
    goals: list[dict] = []
    for idx, sub in enumerate(subs):
        if len(segments) >= 2:
            seg = segments[0] if idx < max(1, len(subs) // 2) else segments[-1]
        else:
            seg = segments[0]
        goal_id = f"g{idx + 1}"
        goals.append(
            {
                "id": goal_id,
                "segment_id": seg["id"],
                "kind": "derive",
                "text": (sub.get("text") or sub.get("label") or "完成本题")[:240],
                "label": sub.get("label") or f"第{idx + 1}部分",
                "required_claim_ids": [],
                "status": "pending",
                "moves_used": 0,
                "max_moves": g4budget.GOAL_MAX_MOVES,
                "evidence": [],
            }
        )
        seg.setdefault("goal_ids", []).append(goal_id)
    st["agenda"]["segments"] = segments
    st["agenda"]["goals"] = goals
    st["solution_belief"]["goals"] = goals
    st["agenda"]["current_segment_id"] = segments[0]["id"]
    st["agenda"]["current_goal_id"] = goals[0]["id"]


def _maybe_split_hard_goals(st: dict) -> None:
    """难题两问时把每个小问拆成「理解/建模」与「推导/结论」两个目标。

    这不是预写教学步骤：只拆目标，下一步内容仍由引擎在线决定。
    """
    if st["budget"].get("difficulty") != "hard":
        return
    # 只允许在读题动作之后、首个教学动作之前拆分；wait 路径的“继续引导”
    # 可能先于任何教学动作发生，此时也必须拆分。
    teaching_moves = [
        m for m in (st.get("committed_moves") or []) if m.get("kind") not in ("reading",)
    ]
    if teaching_moves:
        return
    subs = st["problem"].get("sub_questions") or []
    goals = _goals(st)
    if len(subs) < 2 or len(goals) != len(subs):
        return
    split: list[dict] = []
    for idx, goal in enumerate(goals):
        text = str(subs[idx].get("text") or goal.get("text") or "")[:200]
        base = {
            k: v for k, v in goal.items() if k not in ("id", "text", "status", "moves_used", "kind")
        }
        base_label = str(goal.get("label") or f"第{idx + 1}问")
        split.append(
            {
                **base,
                "id": f"g{len(split) + 1}",
                "kind": "establish",
                "label": f"{base_label}·理解与建模",
                "text": f"理解与建模：{text}",
                "status": "pending",
                "moves_used": 0,
            }
        )
        split.append(
            {
                **base,
                "id": f"g{len(split) + 1}",
                "kind": "derive",
                "label": f"{base_label}·推导与结论",
                "text": f"推导与结论：{text}",
                "status": "pending",
                "moves_used": 0,
            }
        )
    for seg in st["agenda"].get("segments") or []:
        seg["goal_ids"] = [g["id"] for g in split if g.get("segment_id") == seg.get("id")]
    st["agenda"]["goals"] = split
    st["solution_belief"]["goals"] = split
    st["budget"]["goal_moves"] = {}
    st["agenda"]["current_goal_id"] = split[0]["id"]
    split[0]["status"] = "active"


def _belief_ready(st: dict, goal: dict | None = None) -> bool:
    belief = st.get("solution_belief") or {}
    status = str(belief.get("status") or "pending")
    if status in ("ready", "partial"):
        return True
    job = st.get("job") or {}
    return str(job.get("status") or "") == "ready"


def _ensure_belief(st: dict, session: Any) -> bool:
    if (st.get("solution_belief") or {}).get("claims"):
        return True
    plan = getattr(session, "plan", None) or {}
    if plan.get("solve_pending"):
        st["job"]["status"] = st["job"].get("status") or "solving"
        return False
    steps = plan.get("steps") or []
    if not steps:
        if plan.get("solve_failed"):
            st["solution_belief"] = {**st.get("solution_belief", {}), "status": "failed"}
            st["job"]["status"] = "failed"
        return False
    belief = build_belief(plan, st["problem"].get("sub_questions") or [])
    belief["status"] = (
        "ready" if all(c.get("verified") for c in belief.get("claims", [])) else "partial"
    )
    # 保留 local agenda 的 goals（含 segment_id/教学目标文本），只吸收 claim 归属
    original_goals = _goals(st)
    if original_goals:
        by_id = {g.get("id"): g for g in belief.get("goals") or []}
        for goal in original_goals:
            src = by_id.get(goal.get("id")) or {}
            if not goal.get("required_claim_ids"):
                goal["required_claim_ids"] = src.get("required_claim_ids") or []
        belief["goals"] = original_goals
    st["solution_belief"] = belief
    difficulty = str(plan.get("difficulty") or "").strip().lower()
    if len(st["problem"].get("sub_questions") or []) >= 2:
        difficulty = "hard"
    if difficulty in ("easy", "medium", "hard"):
        st["budget"]["difficulty"] = difficulty
        st["budget"]["moves_limit"] = g4budget.MOVES_LIMIT[difficulty]
    st["job"]["status"] = "ready"
    st["job"]["stage_text"] = "题目已经解完，正在组织下一步引导"
    return True


def snapshot_payload(session: Any) -> dict:
    """快照白名单：不含 claim 原文/推理/置信度/模型路由。"""
    st = load_state(getattr(session, "plan", None))
    job = st.get("job") or {}
    belief = st.get("solution_belief") or {}
    goal = _current_goal(st)
    ready = _belief_ready(st, goal)
    failed = job.get("status") == "failed" or belief.get("status") == "failed"
    readiness = "failed" if failed else ("ready" if ready else "waiting")
    terminal = str((st.get("dialogue") or {}).get("state") or "") == "terminal"
    moves = st.get("committed_moves") or []
    can_actions = (
        ["abandon_problem"]
        if terminal
        else (
            ["wait_continue", "share_thought", "ask_question"]
            if ready
            else ["wait_continue", "share_thought", "ask_question", "retry_belief"]
        )
    )
    return {
        "session_id": str(getattr(session, "id", "")),
        "problem_revision": int((st.get("problem") or {}).get("revision") or 1),
        "turn_revision": int((st.get("budget") or {}).get("moves_used") or 0),
        "job_generation": int(job.get("generation") or 1),
        "job_status_seq": int(job.get("status_seq") or 0),
        "belief_version": int(belief.get("version") or 0),
        "stage": str((st.get("dialogue") or {}).get("state") or "reading"),
        "status_text": str(job.get("stage_text") or ""),
        "readiness": readiness,
        "current_segment": st.get("agenda", {}).get("current_segment_id"),
        "active_goal_public": (
            {"id": goal.get("id"), "label": goal.get("label")} if goal else None
        ),
        "active_card_ref": (moves[-1].get("id") if moves else None),
        "can_actions": can_actions,
        "safe_error_code": job.get("error_code"),
    }


def _spend_reading_once(st: dict) -> None:
    """读题动作只记一次账；wait 路径与直接引导路径都从这里进入。"""
    if any(m.get("kind") == "reading" for m in (st.get("committed_moves") or [])):
        return
    g4budget.spend(
        st,
        {
            "id": "m_reading",
            "kind": "reading",
            "goal_id": "__reading__",
            "segment_id": "__reading__",
            "budget_cost": 1,
        },
    )


def _mark_goal_done(st: dict, goal: dict) -> None:
    gid = goal.get("id")
    # agenda.goals 与 solution_belief.goals 是两份数组；两处都要标 done。
    for holder in (st.get("agenda") or {}, st.get("solution_belief") or {}):
        for item in holder.get("goals") or []:
            if item.get("id") == gid:
                item["status"] = "done"
                item["moves_used"] = max(
                    int(item.get("moves_used") or 0), int(goal.get("moves_used") or 0)
                )
    goal["status"] = "done"
    goal["moves_used"] = goal.get("moves_used", 0)
    st["agenda"]["current_goal_id"] = None


def _next_goal_or_segment(st: dict) -> tuple[dict | None, bool]:
    """返回 (下一目标, 是否需要桥接)。"""
    goals = _goals(st)
    current_seg = st["agenda"].get("current_segment_id")
    for goal in goals:
        if goal.get("segment_id") == current_seg and goal.get("status") not in ("done", "blocked"):
            st["agenda"]["current_goal_id"] = goal["id"]
            return goal, False
    segment_ids = [s["id"] for s in st["agenda"].get("segments") or []]
    if current_seg in segment_ids:
        pos = segment_ids.index(current_seg)
        if pos + 1 < len(segment_ids):
            return None, True
    return None, False


# --------------------------------------------------------------------------- #
# 卡片与事件
# --------------------------------------------------------------------------- #


def _token(text: str) -> dict:
    return {"type": "token", "data": {"text": text}}


def _card(card: dict) -> dict:
    return {"type": "card", "data": card}


def _elapsed_ms(job: dict) -> int:
    started = job.get("started_at")
    if not started:
        return 0
    try:
        dt = datetime.fromisoformat(str(started))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0, int((datetime.now(UTC) - dt).total_seconds() * 1000))
    except (TypeError, ValueError):
        return 0


async def _emit_wait(
    executor: Any, session: Any, ctx: Any, meta: dict, st: dict
) -> AsyncGenerator[dict, None]:
    st["dialogue"]["state"] = "waiting_for_belief"
    await _persist(executor, session, ctx, st, ("dialogue", "job", "solution_belief"))
    job = st.get("job") or {}
    stage = job.get("stage_text") or "正在后台检索教材并核对这道题"
    yield _token(g4prompts.WAIT_TEXT)
    yield _card(
        {
            "card_type": "socratic_wait",
            "session_id": str(session.id),
            "stage_text": stage,
            "elapsed_ms": _elapsed_ms(job),
            "can_continue": False,
            "session_state": "waiting_for_belief",
        }
    )
    meta.update({"engine": "guided_v4", "session_id": str(session.id), "waiting": True})


async def _emit_choices(
    executor: Any, session: Any, ctx: Any, meta: dict, st: dict, move: dict
) -> AsyncGenerator[dict, None]:
    if move.get("figure"):
        st.setdefault("evidence", {}).setdefault("figure_refs", []).append(move.get("id"))
        await _persist(executor, session, ctx, st, ("evidence",))
        fig = dict(move["figure"])
        fig.setdefault("size", [460, 330])
        try:
            from app.services.figure_renderer import render_figure_frames

            caption = (
                "动态示意图（题面未给具体 a、b，图中按示例 a=5、b=3 演示关系）：拖动 P 观察切线、垂线与距离"
                if fig.get("sample")
                else "动态示意图：拖动 P 观察切线、垂线与距离"
            )
            figure_data = render_figure_frames(fig, caption=caption)
            yield {"type": "figure", "data": figure_data}
        except Exception as exc:  # noqa: BLE001
            logger.warning("guided_v4.figure_render_failed", error=str(exc)[:160])
            yield _token("图形暂时没有渲染出来，我们先按文字继续。")
    yield _token(move.get("content") or "我们从这一步开始。")
    yield _card(
        {
            "card_type": "socratic_step_choice",
            "session_id": str(session.id),
            "step_no": int((st.get("budget") or {}).get("moves_used") or 1),
            # 题干已由上方 token 正文展示；卡片只给交互提示，避免同一句话渲染两遍
            # （历史实现把完整题干塞进 lead，还以纯文本插值暴露裸 LaTeX）。
            "lead": "选一个方向，或直接打字说你的想法 👇",
            "options": move.get("options") or [],
            "interaction_id": move.get("id"),
            "kind": move.get("kind"),
            "engine": "guided_v4",
        }
    )
    meta.update(
        {
            "engine": "guided_v4",
            "session_id": str(session.id),
            "current_step": int((st.get("budget") or {}).get("moves_used") or 1),
            "move_kind": move.get("kind"),
        }
    )


async def _build_backtrack_card(executor: Any, ctx: Any, st: dict, query: str) -> dict | None:
    goal = _current_goal(st) or {}
    chat_fn = getattr(executor, "_material_chat", None)
    try:
        from app.config import settings as _settings

        topics = _plan_confident_topics(st, _settings.curriculum_topic_linking) or []
        topic_codes = [
            str(topic["code"]) for topic in topics if isinstance(topic, dict) and topic.get("code")
        ] or None
        chat_fn = chat_fn(ctx) if callable(chat_fn) else None
        return await build_backtrack(
            ctx.db,
            st["problem"].get("text") or "",
            goal.get("text") or "",
            query,
            kp_code=goal.get("kp_code"),
            rag=getattr(ctx, "rag", None),
            chat_fn=chat_fn,
            topic_codes=topic_codes,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("guided_v4.backtrack_failed", error=str(exc)[:160])
        return None


async def _emit_backtrack(
    executor: Any,
    session: Any,
    ctx: Any,
    meta: dict,
    st: dict,
    query: str,
    reason: str,
    *,
    card: dict | None = None,
) -> AsyncGenerator[dict, None]:
    goal = _current_goal(st) or {}
    if card is None:
        card = await _build_backtrack_card(executor, ctx, st, query)
    st["dialogue"]["state"] = "paused_for_question"
    st["dialogue"]["checkpoint"] = {
        "state": "guiding",
        "goal_id": goal.get("id"),
        "pending_input": None,
    }
    ticket = g4dialogue.answer_completed(st)["resume_ticket"]["id"]
    if card:
        yield _card(
            {
                "card_type": "socratic_backtrack",
                "session_id": str(session.id),
                "plan": card,
                "resume_ticket": ticket,
            }
        )
    else:
        yield _token("这一步背后的知识点，教材里暂时没有可核对的完整链路。")
        yield _card(
            {
                "card_type": "socratic_backtrack",
                "session_id": str(session.id),
                "plan": {
                    "degraded": True,
                    "degraded_reason": "kg_path_insufficient",
                    "layers": [],
                    "title": query or "相关知识",
                },
                "resume_ticket": ticket,
            }
        )
    goal_label = goal.get("label") or "这道题"
    yield _token(g4prompts.RESUME_TEXT.format(goal=goal_label))
    yield _card(
        {
            "card_type": "socratic_resume",
            "session_id": str(session.id),
            "goal_label": goal_label,
            "goal_hint": (goal.get("text") or "")[:120],
            "resume_ticket": ticket,
        }
    )
    await _persist(executor, session, ctx, st, ("dialogue",))
    meta.update(
        {"engine": "guided_v4", "session_id": str(session.id), "paused": True, "reason": reason}
    )


async def _emit_bridge(
    executor: Any, session: Any, ctx: Any, meta: dict, st: dict
) -> AsyncGenerator[dict, None]:
    goal = _current_goal(st) or {}
    current = st["agenda"].get("current_segment_id")
    segments = st["agenda"].get("segments") or []
    seg_ids = [s["id"] for s in segments]
    pos = seg_ids.index(current) if current in seg_ids else 0
    nxt = segments[pos + 1] if pos + 1 < len(segments) else None
    if not nxt:
        return
    ok, reason = g4budget.can_spend(st, "bridge", current)
    if not ok:
        async for ev in _emit_complete(executor, session, ctx, meta, st, reason or "budget"):
            yield ev
        return
    claims = [
        {
            "id": c.get("id"),
            "statement": str(c.get("statement") or "")[:240],
            "verified": bool(c.get("verified")),
            "verification": str(c.get("verification") or "unresolved"),
        }
        for c in (st["solution_belief"].get("claims") or [])
        if c.get("verified")
    ][:5]
    # 单路求解只有自洽检查时，桥接卡必须如实标注“自洽”而不是“已核实”。
    strict_kinds = {"sympy", "substitution", "sample"}
    verification_level = (
        "verified"
        if claims and all(c.get("verification") in strict_kinds for c in claims)
        else "self_consistency"
    )
    ticket = uuid.uuid4().hex
    move = {
        "id": f"m_{uuid.uuid4().hex[:8]}",
        "kind": "bridge",
        "goal_id": goal.get("id"),
        "budget_cost": 1,
        "segment_id": current,
    }
    g4budget.spend(st, move)
    segments[pos]["status"] = "done"
    nxt["status"] = "active"
    st["agenda"]["current_segment_id"] = nxt["id"]
    st["agenda"]["current_goal_id"] = (nxt.get("goal_ids") or [None])[0]
    st["dialogue"]["state"] = "bridge_pending"
    st["dialogue"]["bridge_ticket"] = ticket
    await _persist(
        executor,
        session,
        ctx,
        st,
        ("agenda", "budget", "dialogue", "committed_moves", "solution_belief"),
    )
    yield _token(g4prompts.BRIDGE_TEXT.format(to=nxt.get("label") or "下一段"))
    yield _card(
        {
            "card_type": "socratic_bridge",
            "session_id": str(session.id),
            "from_label": segments[pos].get("label") or "上段",
            "to_label": nxt.get("label") or "下段",
            "claims": claims,
            "verification_level": verification_level,
            "remaining_goals": [
                {"id": g.get("id"), "label": g.get("label"), "text": g.get("text")}
                for g in _goals(st)
                if g.get("segment_id") == nxt["id"]
            ],
            "bridge_ticket": ticket,
        }
    )
    meta.update({"engine": "guided_v4", "session_id": str(session.id), "bridge": True})


async def _emit_complete(
    executor: Any, session: Any, ctx: Any, meta: dict, st: dict, reason: str
) -> AsyncGenerator[dict, None]:
    goals = _goals(st)
    pending = [g for g in goals if g.get("status") != "done"]
    all_done = bool(goals) and not pending
    st["dialogue"]["state"] = "terminal"
    st["dialogue"]["outcome"] = "complete" if all_done else "partial"
    if all_done:
        for seg in st["agenda"].get("segments") or []:
            seg["status"] = "done"
    await _persist(executor, session, ctx, st, ("dialogue", "budget", "agenda", "solution_belief"))
    # 只有所有目标真的完成才把会话标记 completed；预算/目标上限收束时
    # 保持 active，完成卡如实列出未完成目标。
    if all_done:
        async with _session_status(session, ctx) as _:
            pass
    yield _token(g4prompts.COMPLETE_TEXT if all_done else g4prompts.PARTIAL_COMPLETE_TEXT)
    plan = getattr(session, "plan", None) or {}
    yield _card(
        {
            "card_type": "socratic_complete",
            "session_id": str(session.id),
            "engine": "guided_v4",
            "completed": all_done,
            "reason": reason,
            "moves_used": st["budget"].get("moves_used", 0),
            "moves_limit": st["budget"].get("moves_limit", 10),
            "final_answer": plan.get("final_answer") or "",
            "goals": [
                {
                    "id": g.get("id"),
                    "label": g.get("label"),
                    "status": g.get("status"),
                    "text": str(g.get("text") or "")[:160],
                }
                for g in goals
            ],
            "pending_goals": [
                {"id": g.get("id"), "label": g.get("label"), "text": str(g.get("text") or "")[:160]}
                for g in pending
            ],
            "conclusions": [
                {
                    "statement": str(c.get("statement") or "")[:220],
                    "verification": str(c.get("verification") or "unresolved"),
                }
                for c in (st["solution_belief"].get("claims") or [])
                if c.get("verified")
            ][:5],
            "unverified": [
                c.get("statement")
                for c in (st["solution_belief"].get("claims") or [])
                if not c.get("verified")
            ][:5],
        }
    )
    meta.update(
        {
            "engine": "guided_v4",
            "session_id": str(session.id),
            "completed": all_done,
            "reason": reason,
        }
    )


class _session_status:
    """小上下文：完成时把 TutorSession.status 置 completed（不引入全局常量）。"""

    def __init__(self, session: Any, ctx: Any):
        self.session = session
        self.ctx = ctx

    async def __aenter__(self):
        self.session.status = "completed"
        self.session.completed_at = datetime.now(UTC)
        await self.ctx.db.flush()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


# --------------------------------------------------------------------------- #
# 决策
# --------------------------------------------------------------------------- #


async def _chat_json(
    executor: Any, ctx: Any, prompt: str, scene: str, max_tokens: int = 700
) -> dict | None:
    raw = await executor._chat(
        ctx,
        [{"role": "user", "content": prompt}],
        temperature=0.3,
        max_tokens=max_tokens,
        thinking=False,
        scene=scene,
    )
    if not raw:
        return None
    # 即使 provider 把 reasoning 混进正文，也不让它进入结构化解析/后续卡片。
    raw, _ = g4long.strip_reasoning(raw, None)
    try:
        return g4long.parse_json_object(raw)
    except (ValueError, g4long.TruncatedOutput):
        return None


async def _decide_move(
    executor: Any, session: Any, ctx: Any, st: dict, student_text: str = ""
) -> dict:
    goal = _current_goal(st)
    if goal is None:
        return {"move": "close", "reason_code": "no_goal"}
    ok, reason = g4budget.can_spend(st, "elicit", goal.get("segment_id"))
    if not ok:
        return {"move": "close", "reason_code": reason or "budget"}
    citations: list[dict] = []
    try:
        from app.config import settings as _settings

        kctx = await retrieve(
            ctx.db,
            ctx.rag,
            st["problem"].get("text") or session.question_text,
            goal.get("text") or "",
            student_text,
            kp_codes=[goal.get("kp_code")] if goal.get("kp_code") else None,
            # F4：检索用**全部**缓存 topics（低置信仍扩展 name/alias query）；
            # 只有 ≥0.6 的 topics 会在 knowledge 内以 topic_codes 收窄召回。
            topics=_plan_topics(st, _settings.curriculum_topic_linking),
            topic_queries=_plan_topic_queries(st, _settings.curriculum_topic_linking),
        )
        st["evidence"]["retrieval_trace"].append(
            {
                "trace_id": kctx.trace_id,
                "query": kctx.query,
                "coverage": kctx.coverage,
                "degraded": kctx.degraded,
                "chunk_ids": [c.get("chunk_id") for c in kctx.chunks],
            }
        )
        st["evidence"]["retrieval_trace"] = st["evidence"]["retrieval_trace"][-20:]
        citations = kctx.chunks or []
    except Exception as exc:  # noqa: BLE001
        logger.warning("guided_v4.retrieve_failed", error=str(exc)[:160])
        kctx = None
    citations_text = (
        "\n".join(
            f"- [{c.get('chunk_id')}] {str(c.get('quote') or '')[:120]}" for c in citations[:4]
        )
        or "（无可用教材片段）"
    )
    recent_moves = (
        "\n".join(
            f"- {m.get('kind')}: {str(m.get('content') or '')[:90]}"
            for m in (st.get("committed_moves") or [])[-3:]
            if m.get("kind") != "reading"
        )
        or "（暂无）"
    )
    move_data = (
        await _chat_json(
            executor,
            ctx,
            g4prompts.MOVE_PROMPT.format(
                problem=(st["problem"].get("text") or session.question_text)[:900],
                goal=goal.get("text") or "",
                claims="\n".join(
                    f"- {c.get('statement')}"
                    for c in (st["solution_belief"].get("claims") or [])
                    if c.get("verified")
                )[:800]
                or "（暂无可引用证据）",
                recent_moves=recent_moves,
                student_last=(student_text or "（无）")[:200],
                student_text=(student_text or "")[:300],
                moves_used=st["budget"].get("moves_used", 0),
                moves_limit=st["budget"].get("moves_limit", 10),
                goal_moves=goal.get("moves_used", 0),
                citations=citations_text,
            ),
            "guided_v4_move",
            max_tokens=420,
        )
        or {}
    )
    kind = str(move_data.get("move") or "elicit")
    if kind not in ("elicit", "hint", "explain", "figure", "close"):
        kind = "elicit"
    content = str(move_data.get("content") or "").strip()
    if not content:
        content = f"我们先抓住这一步：{goal.get('text', '')[:60]}。你打算从哪儿入手？"
    content, _trimmed = g4long.trim_to_sentences(content, 2)
    if kind == "explain":
        try:
            (
                require_citations(kctx)
                if kctx is not None
                else (_ for _ in ()).throw(MissingCitations())
            )
        except MissingCitations:
            kind = "hint"
            content = "我先不展开讲——先看这一步你会从哪个条件入手？"
    options = await executor._step_choices(
        session.question_text,
        {"assertion": content, "reason": f"{goal.get('text', '')}；{recent_moves[-180:]}"},
        ctx,
    )
    move = {
        "id": f"m_{uuid.uuid4().hex[:8]}",
        "goal_id": goal.get("id"),
        "segment_id": goal.get("segment_id"),
        "kind": kind,
        "content": content,
        "options": options,
        "correct_index": 0,
        "expect": "choice",
        "citations": [c.get("chunk_id") for c in citations if c.get("chunk_id")][:3],
        "figure": None,
        "completes_goal": bool(move_data.get("completes_goal", True)),
        "reason_code": str(move_data.get("reason_code") or "llm_move"),
        "budget_cost": 1,
    }
    if kind == "figure" or move_data.get("need_figure"):
        move["figure"] = _maybe_figure(st)
        move["kind"] = "figure"
    # 几何题第一次进入后段时补一张动态图（通用几何可视化，不依赖题号）
    if (
        not move.get("figure")
        and "椭圆" in (st["problem"].get("text") or "")
        and not (st.get("evidence") or {}).get("figure_refs")
        and str(goal.get("segment_id"))
        == str(((st["agenda"].get("segments") or [{}])[-1] or {}).get("id"))
    ):
        move["figure"] = _maybe_figure(st)
        if move["figure"]:
            move["kind"] = "figure"
    g4budget.spend(st, move)
    st["committed_moves"] = (st.get("committed_moves") or [])[-40:]
    st["dialogue"]["state"] = "guiding"
    return move


def _maybe_figure(st: dict) -> dict | None:
    text = st["problem"].get("text") or ""
    if "椭圆" not in text and "conic" not in text.lower():
        return None
    # 只有题目真的涉及切线/垂线/距离关系时才画动态几何图，避免所有椭圆题都弹图
    if not any(k in text for k in ("切线", "相切", "公共点", "垂线", "垂直", "距离")):
        return None
    a, b = 5.0, 3.0
    ma = re.search(r"a\s*=\s*(\d+(?:\.\d+)?)", text)
    mb = re.search(r"b\s*=\s*(\d+(?:\.\d+)?)", text)
    if ma:
        a = float(ma.group(1))
    if mb:
        b = float(mb.group(1))
    if a <= b:
        a, b = 5.0, 3.0
    explicit_params = bool(ma and mb)
    t_deg = 37.7612
    return {
        "type": "conic",
        # 题面没给具体 a/b 时，图只是比例示意（示例 a=5,b=3），必须在 caption
        # 里说明，避免学生把示例读数当成题目真值。
        "sample": not explicit_params,
        "params": {
            "curve": "ellipse",
            "axis": "x",
            "a": a,
            "b": b,
            "cx": 0,
            "cy": 0,
            "focal": max(0.0, a * a - b * b) ** 0.5,
            "points": [{"x": a * 0.7906, "y": b * 0.6124, "label": "P", "_t": t_deg}],
            "show_aux": False,
            "show_focal_radii": False,
            "tangent": {"enabled": True, "label": "l"},
            "normal_through_origin": {"enabled": True, "label": "l1"},
            "distance": {"enabled": True, "label": "d", "show_readout": True, "show_max": True},
            "max_distance": a - b,
        },
    }


async def _interpret(executor: Any, session: Any, ctx: Any, st: dict, message: str) -> Any:
    goal = _current_goal(st) or {}
    data = await _chat_json(
        executor,
        ctx,
        g4prompts.INTERPRET_PROMPT.format(
            problem=(st["problem"].get("text") or session.question_text)[:700],
            goal=(goal.get("text") or "")[:200],
            last_tutor="",
            message=message[:400],
        ),
        "guided_v4_intent",
        max_tokens=220,
    )
    if data:
        try:
            return g4dialogue.parse_intent(json.dumps(data, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            pass
    kind = "question" if _QUESTION_HINT_RE.search(message or "") else "answer"
    return g4dialogue.TurnIntent(
        kind=kind,
        has_attempt=kind == "answer",
        question_focus=None,
        kp_hint=None,
        confidence=0.6,
        ambiguity=None,
        reason="fallback",
    )


async def _judge_answer(
    executor: Any, session: Any, ctx: Any, st: dict, message: str
) -> tuple[str, str]:
    move = (st.get("committed_moves") or [{}])[-1]
    options = move.get("options") or []
    if options:
        target = _norm(options[int(move.get("correct_index") or 0)])
        got = _norm(message)
        if got == target:
            return "correct", "对，这一步成立。"
        if any(got == _norm(o) for o in options):
            return "wrong", "这个方向还差一点。"
    goal = _current_goal(st) or {}
    data = (
        await _chat_json(
            executor,
            ctx,
            g4prompts.JUDGE_PROMPT.format(
                problem=(st["problem"].get("text") or session.question_text)[:700],
                goal=goal.get("text") or "",
                expected=goal.get("text") or "",
                answer=message[:400],
            ),
            "guided_v4_judge",
            max_tokens=260,
        )
        or {}
    )
    verdict = str(data.get("verdict") or "partial")
    if verdict not in ("correct", "partial", "wrong"):
        verdict = "partial"
    return verdict, str(data.get("feedback") or "")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).strip().lower()


def _matches_current_option(st: dict, message: str) -> bool:
    move = (st.get("committed_moves") or [{}])[-1]
    got = _norm(message)
    return bool(got) and any(got == _norm(option) for option in (move.get("options") or []))


def _ticket_from(tutor_interaction: dict | None, message: str) -> str:
    ti = tutor_interaction or {}
    return str(
        ti.get("ticket")
        or ti.get("interaction_id")
        or (ti.get("payload") or {}).get("ticket")
        or message
        or ""
    )


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #


async def enter_guiding(
    executor: Any, session: Any, ctx: Any, meta: dict
) -> AsyncGenerator[dict, None]:
    st = load_state(session.plan)
    _ensure_goals(st)
    if not _ensure_belief(st, session):
        async for ev in _emit_wait(executor, session, ctx, meta, st):
            yield ev
        return
    _maybe_split_hard_goals(st)
    _spend_reading_once(st)
    goal = _current_goal(st)
    if goal is None:
        async for ev in _emit_complete(executor, session, ctx, meta, st, "no_goal"):
            yield ev
        return
    if not _belief_ready(st, goal):
        async for ev in _emit_wait(executor, session, ctx, meta, st):
            yield ev
        return
    move = await _decide_move(executor, session, ctx, st)
    if move.get("move") == "close":
        async for ev in _advance_or_complete(
            executor, session, ctx, meta, st, move.get("reason_code", "close")
        ):
            yield ev
        return
    await _persist(
        executor,
        session,
        ctx,
        st,
        ("agenda", "budget", "dialogue", "evidence", "committed_moves", "solution_belief", "job"),
    )
    async for ev in _emit_choices(executor, session, ctx, meta, st, move):
        yield ev


async def handle_followup(
    executor: Any,
    session: Any,
    message: str,
    tutor_action: str | None,
    ctx: Any,
    meta: dict,
    *,
    tutor_interaction: dict | None = None,
    client_msg_id: str | None = None,
    attachment_text: str = "",
    image_file_ids: list[str] | None = None,
) -> AsyncGenerator[dict, None]:
    st = load_state(session.plan)
    _ensure_goals(st)
    _ensure_belief(st, session)

    # N10：活跃引导中又上传了图片/文件。图片若无题，必须专门澄清并保留原题，
    # 不能静默忽略，也不能覆盖原题。原图附件若含题则照常让后续逻辑处理。
    if image_file_ids:
        from app.skills.socratic_solver.problem_resolver import _looks_like_problem

        new_text = str(attachment_text or "").strip()
        if not _looks_like_problem(new_text):
            yield _token(
                "我看到了你新上传的图片/文件，但里面没有可识别的完整数学题。"
                "我先不换题，继续原来的题；如果要换题，请发一张清晰的题目图或把题干贴出来。"
            )
            g4dialogue.answer_completed(st)
            goal = _current_goal(st) or {}
            yield _card(
                {
                    "card_type": "socratic_resume",
                    "session_id": str(session.id),
                    "goal_label": goal.get("label") or "当前题",
                    "goal_hint": (goal.get("text") or "")[:120],
                    "resume_ticket": st["dialogue"]["resume_ticket"]["id"],
                }
            )
            await _persist(executor, session, ctx, st, ("dialogue",))
            meta.update(
                {"engine": "guided_v4", "session_id": str(session.id), "image_clarified": True}
            )
            return

    action = str(tutor_action or "")

    if action == "resume_goal":
        ticket = _ticket_from(tutor_interaction, message)
        if not g4dialogue.consume_resume_ticket(st, ticket):
            yield _token("这个恢复入口已经失效了，我们重新回到当前目标。")
        g4dialogue.restore_checkpoint(st)
        st["dialogue"]["state"] = "guiding"
        move = (st.get("committed_moves") or [{}])[-1]
        if move.get("options"):
            await _persist(executor, session, ctx, st, ("dialogue",))
            async for ev in _emit_choices(executor, session, ctx, meta, st, move):
                yield ev
            return
        move = await _decide_move(executor, session, ctx, st)
        await _persist(executor, session, ctx, st)
        async for ev in _emit_choices(executor, session, ctx, meta, st, move):
            yield ev
        return

    if action == "enter_next_segment":
        ticket = _ticket_from(tutor_interaction, message)
        if ticket and ticket != str(st["dialogue"].get("bridge_ticket") or ""):
            yield _token("这个桥接入口已经用过了，我们从当前段继续。")
        st["dialogue"]["bridge_ticket"] = None
        st["dialogue"]["state"] = "guiding"
        move = await _decide_move(executor, session, ctx, st)
        await _persist(executor, session, ctx, st)
        async for ev in _emit_choices(executor, session, ctx, meta, st, move):
            yield ev
        return

    if action in ("wait_continue", "retry_belief"):
        # 失败/挂起的后台求解可由学生点“重试求解”真正重启，而不是原地再等。
        if action == "retry_belief" and not (st.get("solution_belief") or {}).get("claims"):
            job = st.get("job") or {}
            launcher = getattr(executor, "_launch_background_solve", None)
            if callable(launcher) and str(job.get("status") or "") in (
                "failed",
                "queued",
                "solving",
            ):
                st["job"].update(
                    {
                        "status": "solving",
                        "generation": int(job.get("generation") or 1) + 1,
                        "status_seq": int(job.get("status_seq") or 0) + 1,
                        "stage_text": "重新开始后台求解",
                        "error_code": None,
                    }
                )
                session.plan = {
                    **(session.plan or {}),
                    "solve_pending": True,
                    "solve_failed": False,
                }
                await _persist(executor, session, ctx, st, ("job",))
                await executor._write_plan_merge(
                    ctx.db, session.id, {"solve_pending": True, "solve_failed": False}
                )
                await ctx.db.commit()
                image_ids = list((session.plan or {}).get("image_file_ids") or [])
                launcher(
                    session,
                    session.question_text,
                    None,
                    ctx,
                    thinking=False,
                    image_file_ids=image_ids,
                )
                async for ev in _emit_wait(executor, session, ctx, meta, st):
                    yield ev
                return
        if not _ensure_belief(st, session) or not _belief_ready(st):
            async for ev in _emit_wait(executor, session, ctx, meta, st):
                yield ev
            return
        # wait 路径先于任何教学动作：难题目标拆分与读题记账必须在这里补上，
        # 否则两问 hard 会退化成 2 goals / 6 moves。
        _maybe_split_hard_goals(st)
        _spend_reading_once(st)
        move = await _decide_move(executor, session, ctx, st)
        await _persist(executor, session, ctx, st)
        async for ev in _emit_choices(executor, session, ctx, meta, st, move):
            yield ev
        return

    if action == "backtrack":
        goal = _current_goal(st) or {}
        async for ev in _emit_backtrack(
            executor,
            session,
            ctx,
            meta,
            st,
            goal.get("text") or message or "当前知识点",
            "student_requested",
        ):
            yield ev
        return

    # 结构化选项点选是协议动作，必须先判答，不能被文本意图分类当成提问
    if action == "attempt" and _matches_current_option(st, message):
        intent = g4dialogue.TurnIntent(
            kind="answer",
            has_attempt=True,
            question_focus=None,
            kp_hint=None,
            confidence=1.0,
            ambiguity=None,
            reason="structured_option",
        )
        async for ev in _handle_answer(executor, session, ctx, meta, st, message, intent):
            yield ev
        return

    intent = await _interpret(executor, session, ctx, st, message)
    if intent.kind in ("question", "knowledge_gap", "help", "off_topic"):
        async for ev in _handle_question(executor, session, ctx, meta, st, message, intent):
            yield ev
        return
    if intent.kind == "new_problem":
        yield _token(
            "我们先做完这道题，再换新题。如果你想换题，点下面的“回到这道题”或直接说“换一道”。"
        )
        yield _card(
            {
                "card_type": "socratic_resume",
                "session_id": str(session.id),
                "goal_label": (_current_goal(st) or {}).get("label") or "当前题",
                "goal_hint": (_current_goal(st) or {}).get("text") or "",
                "resume_ticket": g4dialogue.answer_completed(st)["resume_ticket"]["id"],
            }
        )
        await _persist(executor, session, ctx, st, ("dialogue",))
        return

    async for ev in _handle_answer(executor, session, ctx, meta, st, message, intent):
        yield ev


async def _handle_question(
    executor: Any, session: Any, ctx: Any, meta: dict, st: dict, message: str, intent: Any
) -> AsyncGenerator[dict, None]:
    goal = _current_goal(st) or {}
    checkpoint = {
        "state": st["dialogue"].get("state") or "guiding",
        "goal_id": goal.get("id"),
        "pending_input": None,
    }
    g4dialogue.pause_for_question(st, intent, checkpoint)
    kctx = None
    try:
        from app.config import settings as _settings

        kctx = await retrieve(
            ctx.db,
            ctx.rag,
            st["problem"].get("text") or session.question_text,
            goal.get("text") or "",
            message,
            # F4：同 _decide_move——检索拿全部缓存 topics，低置信只扩展 query。
            topics=_plan_topics(st, _settings.curriculum_topic_linking),
            topic_queries=_plan_topic_queries(st, _settings.curriculum_topic_linking),
        )
        st["evidence"]["retrieval_trace"].append(
            {
                "trace_id": kctx.trace_id,
                "query": kctx.query,
                "coverage": kctx.coverage,
                "degraded": kctx.degraded,
                "chunk_ids": [c.get("chunk_id") for c in kctx.chunks],
            }
        )
        st["evidence"]["retrieval_trace"] = st["evidence"]["retrieval_trace"][-20:]
    except Exception as exc:  # noqa: BLE001
        logger.warning("guided_v4.qa_retrieve_failed", error=str(exc)[:160])

    if intent.kind == "knowledge_gap" or (intent.kp_hint and "怎么" in (message or "")):
        query = intent.kp_hint or intent.question_focus or message or goal.get("text", "")
        card = await _build_backtrack_card(executor, ctx, st, query)
        if card and card.get("layers"):
            async for ev in _emit_backtrack(
                executor, session, ctx, meta, st, query, "knowledge_gap", card=card
            ):
                yield ev
            return
        # 回溯材料不足时，先用教材片段回答学生的问题，再给恢复按钮

    citations = (kctx.chunks if kctx else []) or []
    citations_text = (
        "\n".join(
            f"- [{c.get('chunk_id')}] {str(c.get('quote') or '')[:140]}" for c in citations[:4]
        )
        or "（无可用教材片段）"
    )
    data = (
        await _chat_json(
            executor,
            ctx,
            g4prompts.QA_PROMPT.format(
                problem=(st["problem"].get("text") or session.question_text)[:800],
                goal=(goal.get("text") or "")[:200],
                question=message[:400],
                citations=citations_text,
            ),
            "guided_v4_qa",
            max_tokens=520,
        )
        or {}
    )
    answer = g4long.trim_to_sentences(
        str(
            data.get("answer") or "我先不直接给这一步的结论。你问的这个点，我们先从定义和条件看起。"
        ),
        4,
    )[0]
    ticket = g4dialogue.answer_completed(st)["resume_ticket"]["id"]
    yield _card(
        {
            "card_type": "socratic_qa",
            "session_id": str(session.id),
            "question": message,
            "answer": answer,
            "citations": [
                {
                    "chunk_id": c.get("chunk_id"),
                    "doc_title": c.get("doc_title"),
                    "quote": str(c.get("quote") or "")[:200],
                }
                for c in citations[:3]
            ],
            "resume_ticket": ticket,
        }
    )
    goal_label = goal.get("label") or "这道题"
    yield _token(g4prompts.RESUME_TEXT.format(goal=goal_label))
    yield _card(
        {
            "card_type": "socratic_resume",
            "session_id": str(session.id),
            "goal_label": goal_label,
            "goal_hint": (goal.get("text") or "")[:120],
            "resume_ticket": ticket,
        }
    )
    await _persist(executor, session, ctx, st, ("dialogue", "evidence"))
    meta.update(
        {
            "engine": "guided_v4",
            "session_id": str(session.id),
            "paused": True,
            "intent": intent.kind,
        }
    )


async def _advance_or_complete(
    executor: Any,
    session: Any,
    ctx: Any,
    meta: dict,
    st: dict,
    reason: str,
    *,
    student_text: str = "",
) -> AsyncGenerator[dict, None]:
    """单个目标触及 4 动作上限时先换目标/进下段，实在走不动才诚实收束。

    旧实现把 ``goal_cap`` 直接当整题完成，三问 hard 会在只走完 g1 时
    显示“本次引导完成”。这里把该目标标 blocked（不假装完成），
    继续同一段的下一个目标或桥接到下段。
    """
    if reason in ("goal_cap", "segment_cap", "reserved_for_next"):
        current_seg = st["agenda"].get("current_segment_id")
        if reason == "goal_cap":
            goal = _current_goal(st) or {}
            if goal and goal.get("status") != "done":
                goal["status"] = "blocked"
        else:
            # 段上限/下段预留触发：本段剩余目标无法再花动作，标 blocked 后
            # 必须走上段→下段桥接，而不是把整题误判为完成。
            for other in _goals(st):
                if other.get("segment_id") == current_seg and other.get("status") != "done":
                    other["status"] = "blocked"
        nxt, need_bridge = _next_goal_or_segment(st)
        if need_bridge:
            await _persist(
                executor,
                session,
                ctx,
                st,
                ("agenda", "dialogue", "committed_moves", "budget", "solution_belief"),
            )
            async for ev in _emit_bridge(executor, session, ctx, meta, st):
                yield ev
            return
        if nxt is not None:
            move = await _decide_move(executor, session, ctx, st, student_text=student_text)
            if move.get("move") != "close":
                await _persist(executor, session, ctx, st)
                async for ev in _emit_choices(executor, session, ctx, meta, st, move):
                    yield ev
                return
    async for ev in _emit_complete(executor, session, ctx, meta, st, reason):
        yield ev


async def _handle_answer(
    executor: Any, session: Any, ctx: Any, meta: dict, st: dict, message: str, intent: Any
) -> AsyncGenerator[dict, None]:
    if intent.needs_clarification:
        yield _token("我先确认一下：你是在回答这一步，还是想问一个问题？")
        yield _card(
            {
                "card_type": "socratic_resume",
                "session_id": str(session.id),
                "goal_label": (_current_goal(st) or {}).get("label") or "当前题",
                "goal_hint": "点“回到这道题”继续作答；或者直接打字说明你想问什么。",
                "resume_ticket": g4dialogue.answer_completed(st)["resume_ticket"]["id"],
            }
        )
        await _persist(executor, session, ctx, st, ("dialogue",))
        return

    verdict, feedback = await _judge_answer(executor, session, ctx, st, message)
    goal = _current_goal(st) or {}
    meta.update({"engine": "guided_v4", "session_id": str(session.id), "verdict": verdict})

    if verdict == "correct":
        min_moves = 1 if st["budget"].get("difficulty") == "easy" else 2
        used = int(goal.get("moves_used", 0))
        # 每个目标固定给 2 个主线动作（easy 1 个）。不再因为 LLM 的
        # completes_goal=false 追加第 3 个动作——多小问 hard 下这会吃满
        # 单段 10 动作上限，导致上段没走完就被迫收束。
        needs_more = used < min_moves
        if needs_more:
            yield _token(feedback or "对，这一步成立。我们继续把目标走完。")
            next_move = await _decide_move(executor, session, ctx, st, student_text=message)
            if next_move.get("move") == "close":
                async for ev in _advance_or_complete(
                    executor,
                    session,
                    ctx,
                    meta,
                    st,
                    next_move.get("reason_code", "close"),
                    student_text=message,
                ):
                    yield ev
                return
            await _persist(executor, session, ctx, st)
            async for ev in _emit_choices(executor, session, ctx, meta, st, next_move):
                yield ev
            return
        _mark_goal_done(st, goal)
        goal["evidence"].append(message[:120])
        yield _token(feedback or "对，这一步成立。")
        nxt, need_bridge = _next_goal_or_segment(st)
        if need_bridge:
            await _persist(
                executor,
                session,
                ctx,
                st,
                ("agenda", "dialogue", "committed_moves", "budget", "solution_belief"),
            )
            async for ev in _emit_bridge(executor, session, ctx, meta, st):
                yield ev
            return
        if nxt is None:
            async for ev in _emit_complete(executor, session, ctx, meta, st, "all_goals_done"):
                yield ev
            return
        move = await _decide_move(executor, session, ctx, st, student_text=message)
        if move.get("move") == "close":
            async for ev in _advance_or_complete(
                executor,
                session,
                ctx,
                meta,
                st,
                move.get("reason_code", "close"),
                student_text=message,
            ):
                yield ev
            return
        await _persist(executor, session, ctx, st)
        async for ev in _emit_choices(executor, session, ctx, meta, st, move):
            yield ev
        return

    if verdict == "partial":
        yield _token(feedback or "方向对了一半。先补上缺失的那一步。")
        move = (st.get("committed_moves") or [{}])[-1]
        if move.get("options"):
            async for ev in _emit_choices(executor, session, ctx, meta, st, move):
                yield ev
        else:
            move = await _decide_move(executor, session, ctx, st, student_text=message)
            await _persist(executor, session, ctx, st)
            async for ev in _emit_choices(executor, session, ctx, meta, st, move):
                yield ev
        return

    # wrong：先反馈，再确定性回溯（不依赖模型是否选择调用工具）
    yield _token(feedback or "这个方向还差一点。先看一个相关知识点。")
    query = goal.get("kp_code") or goal.get("kp_name") or goal.get("text") or message
    async for ev in _emit_backtrack(
        executor, session, ctx, meta, st, str(query)[:120], "wrong_choice"
    ):
        yield ev
