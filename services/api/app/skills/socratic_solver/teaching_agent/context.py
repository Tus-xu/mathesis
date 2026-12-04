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
import re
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

# 学生情绪/对话状态提示：只用于让导师调整语气和步子，不改变教学结论。
_FRUSTRATION_RE = re.compile(
    r"学不会|不会做|听不懂|不明白|好难|太难|烦|崩|不想做|想放弃|没信心|挫败|焦虑|讨厌|服了|救命"
)
_CONFUSION_RE = re.compile(r"有点乱|搞混|不确定|是不是|怎么写|怎么想|不知道从哪|没思路|卡住")
_OFF_TOPIC_RE = re.compile(
    r"昨天|作业|考试|老师|同学|游戏|吃饭|睡觉|放假|周末|今天|心情|累|困|无聊"
)


def student_signal(message: str) -> dict:
    """从学生原话提取非教学性的对话信号（语气/情绪/话题）。"""
    text = _text(message)
    if not text:
        return {}
    signal: dict[str, str] = {}
    if _FRUSTRATION_RE.search(text):
        signal["情绪"] = "挫败/烦躁"
        signal["建议"] = (
            "先用一句话接住情绪，不评判、不讲大道理；把当前动作缩小到一步，再问一个具体问题。"
        )
    elif _CONFUSION_RE.search(text):
        signal["情绪"] = "困惑/不确定"
        signal["建议"] = "先确认他卡在哪个词或哪一步，再给一个最小例子；不要一次解释整章。"
    if _OFF_TOPIC_RE.search(text):
        signal["话题"] = "可能偏离当前题目"
        signal["建议"] = (
            "先简短回应他的话题或情绪，再用一句话自然拉回当前步骤；不要生硬说'回到题目'。"
        )
    return signal


def _history_from_recent_turns(st: dict) -> list[dict]:
    """DB 历史不可用时的降级：把 recent_turns 还原为原生 user/assistant 消息。"""
    turns = st.get("recent_turns") if isinstance(st, dict) else None
    if not isinstance(turns, list):
        return []
    messages: list[dict] = []
    for item in turns[-_RECENT_TURN_LIMIT:]:
        if not isinstance(item, dict):
            continue
        role = "user" if _text(item.get("role")) == "student" else "assistant"
        text = _text(item.get("text"))
        if text:
            messages.append({"role": role, "content": text})
    return messages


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


def _context_payload(
    st: dict,
    plan: dict,
    *,
    student_message: str = "",
    judge_result: dict | None = None,
    history_meta: dict | None = None,
    include_recent_turns: bool = True,
    profile_text: str = "",
) -> dict:
    problem = st.get("problem")
    problem = problem if isinstance(problem, dict) else {}
    milestones = [
        {
            "id": _text(item.get("id")),
            "sub_question_id": _text(item.get("sub_question_id")) or None,
            "label": _text(item.get("label")),
            "status": _text(item.get("status")),
            "assistance": _text(item.get("assistance")),
            "required_facts": (
                [_text(fact) for fact in (item.get("required_facts") or []) if _text(fact)]
                if isinstance(item.get("required_facts"), list)
                else []
            ),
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
    signal = student_signal(student_message)
    attempts = st.get("step_attempts") if isinstance(st.get("step_attempts"), dict) else {}
    try:
        failures = max(0, int(attempts.get("failures") or 0))
    except (TypeError, ValueError):
        failures = 0
    solve_pending = bool(plan.get("solve_pending"))
    if failures >= 3:
        retry_hint = "必须完整示范当前步骤或明确收口；禁止再拆更小步骤或发同类卡。"
    elif failures >= 2:
        retry_hint = "必须升级提示，给出关键中间结论/方法；不得重复同一问题或再拆更小步骤。"
    elif solve_pending:
        retry_hint = "参考解未就绪：只做题意/方向或一个最小提示，不要连续发深层微步骤卡。"
    else:
        retry_hint = ""
    knowledge_pack = (
        plan.get("knowledge_pack") if isinstance(plan.get("knowledge_pack"), dict) else {}
    )
    pack_chunks = [
        {
            "doc_title": _text(item.get("doc_title")) or "教材",
            "kp_code": _text(item.get("kp_code")) or None,
            "quote": _text(item.get("quote"))[:180],
        }
        for item in (knowledge_pack.get("chunks") or [])[:3]
        if isinstance(item, dict) and _text(item.get("quote"))
    ]
    pack_kg = [
        {
            "kp_code": _text(item.get("kp_code")),
            "kp_name": _text(item.get("kp_name")),
            "depth": item.get("depth"),
        }
        for item in (knowledge_pack.get("kg_path") or [])[:6]
        if isinstance(item, dict) and _text(item.get("kp_code"))
    ]
    payload: dict = {
        "模式": _text(st.get("mode")) or "guided",
        "会话状态": _text(st.get("status")) or "active",
        "题目": _text(problem.get("text")),
        "子问题": _questions(st),
        "当前焦点": _text(st.get("focus")),
        "当前方法": _text(st.get("active_method")),
        "里程碑": milestones,
        "已确认证据": evidence,
        "已讲授事实": taught,
        "待解决问题": (
            [_text(item) for item in (st.get("open_questions") or []) if _text(item)]
            if isinstance(st.get("open_questions"), list)
            else []
        ),
        "可用工具": _tool_catalog(),
        "求解状态": (
            "failed" if plan.get("solve_failed") else ("pending" if solve_pending else "ready")
        ),
        "本步连续失败": failures,
        "本步升级要求": retry_hint,
        "私有参考（不得原样复述或提前告知学生）": private_facts(st, plan),
    }
    if pack_chunks or pack_kg:
        payload["题目知识候选（内部，可选，不得改变当前焦点/解法路线）"] = {
            "使用纪律": "只在学生出现真实概念缺口或主动问概念时参考；不得每轮引用，不得把候选当成答案或改写当前解法。",
            "教材切片": pack_chunks,
            "知识图谱前置": pack_kg,
        }
    if profile_text:
        payload["学情画像（服务端真实数据）"] = profile_text
        payload["学情使用纪律"] = (
            "据此调整步子、提示深度和例子；不要机械念画像，不要虚构掌握度/错题；"
            "学生本轮的实际作答优先于画像。"
        )
    if include_recent_turns:
        payload["最近对话"] = [
            {"role": _text(item.get("role")), "text": _text(item.get("text"))}
            for item in (st.get("recent_turns") or [])
            if isinstance(item, dict)
        ][-_RECENT_TURN_LIMIT:]
    if history_meta:
        payload["本轮对话窗口"] = history_meta
    if signal:
        payload["学生本轮状态提示"] = signal
    if isinstance(judge_result, dict) and judge_result:
        payload["本轮服务端判答"] = judge_result
    return payload


def build_messages(
    st: dict,
    plan: dict,
    *,
    student_message: str,
    judge_result: dict | None = None,
    history: list[dict] | None = None,
    history_meta: dict | None = None,
    profile_text: str = "",
) -> list[dict]:
    """构建单回合模型消息。

    结构：system（教学原则 + 动态状态 JSON）→ 真实多轮 user/assistant 历史
    → 当前学生消息。历史缺失时用 ``recent_turns`` 降级还原，保证模型仍能看到
    最近对话；当前消息永远只出现一次。
    """
    state = st if isinstance(st, dict) else {}
    plan_dict = plan if isinstance(plan, dict) else {}
    messages: list[dict] = []
    history_messages = [
        {"role": item.get("role"), "content": _text(item.get("content"))}
        for item in (history or [])
        if isinstance(item, dict) and _text(item.get("content"))
    ]
    if not history_messages:
        history_messages = _history_from_recent_turns(state)
    payload = _context_payload(
        state,
        plan_dict,
        student_message=student_message,
        judge_result=judge_result,
        history_meta=history_meta,
        include_recent_turns=not history_messages,
        profile_text=profile_text,
    )
    system_content = (
        _system_prompt()
        + "\n\n【本轮动态上下文（服务端注入；私有参考不得原样复述）】\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    messages.append({"role": "system", "content": system_content})
    messages.extend(history_messages)
    current = _text(student_message) or "（空消息）"
    if isinstance(judge_result, dict) and judge_result:
        # 保留在最后一条 user 里兼容既有回合契约；同时 system JSON 也有一份，
        # 明确它不是学生原话，避免模型把它当成学生的新表述。
        current += "\n\n[服务端判答结果，仅供你组织反馈，不是学生原话]\n" + json.dumps(
            judge_result, ensure_ascii=False
        )
    messages.append({"role": "user", "content": current})
    return messages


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
