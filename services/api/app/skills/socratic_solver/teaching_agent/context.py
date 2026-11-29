"""teaching_agent_v1 上下文构建（Task 4）。

给主模型的消息由三部分组成：
1. 系统提示词（Task 5 落地后来自 ``prompts.SYSTEM_PROMPT``；当前阶段有内联兜底）；
2. 动态 JSON 上下文：模式、题目、子问题、focus、active_method、已确认证据、
   已讲授事实、open_questions、最近对话、可用工具、私有参考事实；
3. 学生消息（可附带服务端判答结果）。

私有参考裁剪纪律（设计 §5.7）：
- ``plan["steps"]`` 的 assertion 只作为模型私有参考，不进入学生可见文本；
- 多小问且未 reveal 时省略 ``final_answer``；单问或已 reveal 才注入；
- ``append_turn_summary`` 只保留最近 N 条 ``{role,text}``，不写私有事实。
"""

from __future__ import annotations

import json
from typing import Any

_FALLBACK_SYSTEM_PROMPT = (
    "你是 Mathesis 学生端的数学导师，正在用 Teaching Agent v1 引导学生解题。\n"
    "原则：\n"
    "1. 学生提出任何数学上成立的方法，都不得判错；先认可路线，再推动具体演算。\n"
    "2. 只给当前一步的提示；不提前说出后续小问的答案或最终答案；不伪造教材引用。\n"
    "3. 学生只给方向时，要求写出实际条件与结论；没有学生证据或讲授记录不得宣称完成。\n"
    "4. 输出单个 JSON 对象（reply_md / assessment / interaction / ...）；reply_md 给学生，"
    "问题放最后。\n"
)

_RECENT_TURN_LIMIT = 6
_TURN_TEXT_LIMIT = 600


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _system_prompt() -> str:
    """优先使用 ``prompts.SYSTEM_PROMPT``（Task 5）；未落地时回退到内联原则。"""
    try:
        from .prompts import SYSTEM_PROMPT  # noqa: PLC0415 - 延迟导入避免任务顺序耦合

        if isinstance(SYSTEM_PROMPT, str) and SYSTEM_PROMPT.strip():
            return SYSTEM_PROMPT
    except ImportError:
        pass
    return _FALLBACK_SYSTEM_PROMPT


def is_revealed(st: dict) -> bool:
    """会话是否处于“已揭示解答”状态（revealed 里程碑 / reveal/direct 模式）。"""
    if not isinstance(st, dict):
        return False
    disclosure = st.get("disclosure")
    disclosure = disclosure if isinstance(disclosure, dict) else {}
    revealed = disclosure.get("revealed_milestones")
    if isinstance(revealed, list) and any(_text(item) for item in revealed):
        return True
    if _text(st.get("mode")) in {"reveal", "direct"}:
        return True
    return _text(st.get("status")) == "revealed"


def _questions(st: dict) -> list[dict]:
    problem = st.get("problem")
    problem = problem if isinstance(problem, dict) else {}
    raw = problem.get("sub_questions")
    if not isinstance(raw, list):
        return []
    questions: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        questions.append(
            {
                "id": _text(item.get("id")),
                "label": _text(item.get("label")),
                "text": _text(item.get("text")),
            }
        )
    return questions


def private_facts(st: dict, plan: dict) -> dict:
    """模型私有参考事实（不直接下发学生）。

    - 全部参考步骤 assertion 均作为私有参考；
    - 多小问且未 reveal 时省略 ``final_answer``，防止模型提前说出后续答案。
    """
    st = st if isinstance(st, dict) else {}
    plan = plan if isinstance(plan, dict) else {}
    steps: list[dict] = []
    raw_steps = plan.get("steps")
    if isinstance(raw_steps, list):
        for index, step in enumerate(raw_steps):
            if not isinstance(step, dict):
                continue
            assertion = _text(step.get("assertion"))
            if not assertion:
                continue
            steps.append(
                {
                    "index": index + 1,
                    "assertion": assertion,
                    "reason": _text(step.get("reason")),
                }
            )
    facts: dict = {"steps": steps}
    final_answer = _text(plan.get("final_answer"))
    if final_answer and (len(_questions(st)) <= 1 or is_revealed(st)):
        facts["final_answer"] = final_answer
    return facts


def _tool_catalog() -> dict:
    from .tools import TOOL_DESCRIPTIONS, TOOL_NAMES  # noqa: PLC0415 - 避免循环依赖

    return {name: TOOL_DESCRIPTIONS.get(name, "") for name in sorted(TOOL_NAMES)}


def _context_payload(st: dict, plan: dict) -> dict:
    problem = st.get("problem")
    problem = problem if isinstance(problem, dict) else {}
    milestones = [
        {
            "id": _text(item.get("id")),
            "sub_question_id": _text(item.get("sub_question_id")) or None,
            "label": _text(item.get("label")),
            "status": _text(item.get("status")),
            "assistance": _text(item.get("assistance")),
            "required_facts": [
                _text(fact)
                for fact in (item.get("required_facts") or [])
                if _text(fact)
            ]
            if isinstance(item.get("required_facts"), list)
            else [],
        }
        for item in (st.get("milestones") or [])
        if isinstance(item, dict)
    ]
    evidence = [
        {
            "milestone_id": _text(item.get("milestone_id")) or None,
            "claim": _text(item.get("claim")),
            "kind": _text(item.get("kind")),
            "status": _text(item.get("status")),
            "assistance": _text(item.get("assistance")),
        }
        for item in (st.get("student_evidence") or [])
        if isinstance(item, dict)
    ]
    taught = [
        {
            "milestone_id": _text(item.get("milestone_id")) or None,
            "claim": _text(item.get("claim")),
        }
        for item in (st.get("taught_claims") or [])
        if isinstance(item, dict)
    ]
    return {
        "模式": _text(st.get("mode")) or "guided",
        "会话状态": _text(st.get("status")) or "active",
        "题目": _text(problem.get("text")),
        "子问题": _questions(st),
        "当前焦点": _text(st.get("focus")),
        "当前方法": _text(st.get("active_method")),
        "里程碑": milestones,
        "已确认证据": evidence,
        "已讲授事实": taught,
        "待解决问题": [
            _text(item) for item in (st.get("open_questions") or []) if _text(item)
        ]
        if isinstance(st.get("open_questions"), list)
        else [],
        "最近对话": [
            {"role": _text(item.get("role")), "text": _text(item.get("text"))}
            for item in (st.get("recent_turns") or [])
            if isinstance(item, dict)
        ][-_RECENT_TURN_LIMIT:],
        "可用工具": _tool_catalog(),
        "私有参考（不得原样复述或提前告知学生）": private_facts(st, plan),
    }


def build_messages(
    st: dict,
    plan: dict,
    *,
    student_message: str,
    judge_result: dict | None = None,
) -> list[dict]:
    """构建单回合模型消息：system + 动态上下文 + 学生消息（附可选判答结果）。"""
    state = st if isinstance(st, dict) else {}
    plan_dict = plan if isinstance(plan, dict) else {}
    payload = _context_payload(state, plan_dict)
    parts = [
        "当前教学上下文（服务端注入，仅供你决策；私有参考不得原样复述）：",
        json.dumps(payload, ensure_ascii=False, indent=2),
    ]
    if isinstance(judge_result, dict) and judge_result:
        parts.append("服务端判答结果（供你组织反馈，不改变题目状态）：")
        parts.append(json.dumps(judge_result, ensure_ascii=False, indent=2))
    parts.append("学生消息：\n" + _text(student_message))
    return [
        {"role": "system", "content": _system_prompt()},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def _clip(text: str) -> str:
    value = _text(text)
    if len(value) <= _TURN_TEXT_LIMIT:
        return value
    return value[: _TURN_TEXT_LIMIT - 1] + "…"


def append_turn_summary(st: dict, *, student: str, tutor: str, max_turns: int = 6) -> None:
    """向 ``st["recent_turns"]`` 追加一条学生/导师摘要，只保留最近 ``max_turns`` 条。"""
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    try:
        limit = max(1, int(max_turns))
    except (TypeError, ValueError):
        limit = _RECENT_TURN_LIMIT
    turns = st.get("recent_turns")
    if not isinstance(turns, list):
        turns = []
        st["recent_turns"] = turns
    for role, text in (("student", student), ("tutor", tutor)):
        clipped = _clip(text)
        if clipped:
            turns.append({"role": role, "text": clipped})
    if len(turns) > limit:
        del turns[: len(turns) - limit]


__all__ = ["append_turn_summary", "build_messages", "is_revealed", "private_facts"]
