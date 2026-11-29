"""teaching_agent_v1 可见文本披露守卫（Task 4）。

每一段准备发给学生的 ``reply_md`` 都先过这里：
- 未 reveal 时不得出现 ``plan["final_answer"]``（含 LaTeX 归一化与短答案语境）；
- 当前 focus 对应里程碑有 ``source_step_indices`` 时，用 ``max(index)+1`` 作为
  1 基 ``current_step`` 调用 ``parsing.find_leak``，拦截后续步骤 assertion；
- 命中则整段替换为固定安全提示，并累加 ``st["disclosure"]["blocked_leaks"]``。

这是确定性兜底，不替代模型侧的上下文裁剪；盲测仍需人工语义复核。
"""

from __future__ import annotations

import re
from typing import Any

from ..parsing import find_leak, normalize_for_compare

SAFE_REPLACEMENT = "这一步先不展开完整结论，我们先看你能写到哪一步。"
_FOCUS_SPLIT_RE = re.compile(r"[\s·•|/\\,，。;；:：()（）\[\]【】\-—_]+")


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _is_revealed(st: dict) -> bool:
    from .context import is_revealed  # noqa: PLC0415 - 复用单一口径，避免双实现漂移

    return is_revealed(st)


def _focus_milestone(st: dict) -> dict | None:
    """按 focus 找当前里程碑（label / 子问题 label / 子问题文本前缀）。"""
    milestones = [
        item for item in (st.get("milestones") or []) if isinstance(item, dict)
    ]
    if not milestones:
        return None
    focus = _text(st.get("focus"))
    if not focus:
        return milestones[0] if len(milestones) == 1 else None

    for milestone in milestones:
        label = _text(milestone.get("label"))
        if label and (label in focus or focus in label):
            return milestone

    # 宽松关键词回退：focus 的任一段（≥2 字）出现在 milestone label 中即视为当前目标。
    focus_parts = [
        part.strip() for part in _FOCUS_SPLIT_RE.split(focus) if len(part.strip()) >= 2
    ]
    for milestone in milestones:
        label = _text(milestone.get("label"))
        if label and any(part in label for part in focus_parts):
            return milestone

    problem = st.get("problem")
    problem = problem if isinstance(problem, dict) else {}
    questions = {
        _text(item.get("id")): item
        for item in (problem.get("sub_questions") or [])
        if isinstance(item, dict) and _text(item.get("id"))
    }
    for milestone in milestones:
        question = questions.get(_text(milestone.get("sub_question_id")))
        if not isinstance(question, dict):
            continue
        label = _text(question.get("label"))
        if label and label in focus:
            return milestone
        text = _text(question.get("text"))
        if text and text[:8] in focus:
            return milestone
    return None


def _source_step_indices(milestone: dict | None) -> list[int]:
    if not isinstance(milestone, dict):
        return []
    raw = milestone.get("source_step_indices")
    if not isinstance(raw, list):
        return []
    indices: list[int] = []
    for value in raw:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number >= 0:
            indices.append(number)
    return indices


def _bump_blocked(st: dict) -> None:
    disclosure = st.get("disclosure")
    if not isinstance(disclosure, dict):
        disclosure = {"revealed_milestones": [], "blocked_leaks": 0}
        st["disclosure"] = disclosure
    try:
        disclosure["blocked_leaks"] = int(disclosure.get("blocked_leaks") or 0) + 1
    except (TypeError, ValueError):
        disclosure["blocked_leaks"] = 1


_MULTIPART_ANSWER_RE = re.compile(r"（[0-9一二三四五六七八九十]+）|\([0-9]+\)|；|;|\n")


def _is_multipart_answer(final_answer: str) -> bool:
    """终答是否由多个小问/多段值组成（如「（1）…；（2）…」）。"""
    return bool(_MULTIPART_ANSWER_RE.search(final_answer or ""))


def _final_answer_leak(text: str, norm_text: str, final_answer: str) -> bool:
    """最终答案泄露（直接包含 / 归一化包含 / 单值答案的关键量变体）。"""
    if not final_answer:
        return False
    if len(final_answer) >= 2 and final_answer in text:
        return True
    norm_final = normalize_for_compare(final_answer)
    if len(norm_final) >= 3 and norm_final in norm_text:
        return True
    # 多段终答的逐段泄露由 source_step_indices 的 future_step 检查负责。
    # 共享 find_leak 的“等式右值关键量”会把「k∈Z」这类通用记号拆成答案片段，
    # 使正常讲解被整段替换（G08：知识卡后回到定义域）。
    if _is_multipart_answer(final_answer):
        return False
    # 复用 find_leak 的短答案语境与单值答案关键量补偿逻辑。
    return find_leak(text, {"final_answer": final_answer}, 0) == "final_answer"


def guard_visible_text(text: str, *, st: dict, plan: dict) -> tuple[str, int]:
    """检查可见文本；命中泄露返回 ``(安全提示, 1)``，否则原样返回 ``(text, 0)``。"""
    if not isinstance(text, str) or not text.strip():
        return text, 0
    state = st if isinstance(st, dict) else {}
    plan_dict = plan if isinstance(plan, dict) else {}
    if _is_revealed(state):
        return text, 0

    norm_text = normalize_for_compare(text)
    if _final_answer_leak(text, norm_text, _text(plan_dict.get("final_answer"))):
        _bump_blocked(state)
        return SAFE_REPLACEMENT, 1

    indices = _source_step_indices(_focus_milestone(state))
    if indices:
        current_step = max(indices) + 1  # find_leak 的 current_step 是 1 基
        # 终答已在上面按 TA 口径检查；这里只查后续步骤 assertion。
        # 不把 final_answer 再交给 find_leak，避免多段终答片段（k∈Z 等）误报。
        step_plan = {key: value for key, value in plan_dict.items() if key != "final_answer"}
        if find_leak(text, step_plan, current_step):
            _bump_blocked(state)
            return SAFE_REPLACEMENT, 1
    return text, 0


__all__ = ["SAFE_REPLACEMENT", "guard_visible_text"]
