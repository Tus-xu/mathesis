"""teaching_agent_v1 回合引擎与 SSE（Task 6）。

单回合链路::

    build_messages → executor._chat(scene="socratic_ta_turn")
    → parse/validate（失败降温重试一次；仍失败只发 FALLBACK_TEXT）
    → 工具循环（≤2 个工具，追加真实结果后再调用一次模型）
    → 披露守卫 → token / figure / socratic_interaction / socratic_step_choice /
      socratic_knowledge / socratic_complete

教学纪律（对应设计 §5.2/§5.4/§5.5/§5.6）：
- 不默认发选择题：只有模型明确请求 ``choice`` 才生成 ``socratic_step_choice``；
  正确 ids 只进 ``st["pending_interaction"]["private"]``，卡片永不下发。
- 任何 wrong 都不自动知识回溯，也不发“回到这道题”恢复卡；错因反馈由模型给出。
- 学生插问不改变 ``pending_interaction``；只有真实作答/新卡才替换它。
- 完成只认 ``state.evaluate_finish``：模型 ``finish_proposal`` 只是提议，无学生
  证据/讲授记录时忽略并追加“还差……”提示，绝不伪造 complete。
- 状态经 ``executor._write_plan_merge`` 原子写入 ``plan["ta"]``，随后
  ``_set_plan_committed`` + ``ctx.db.commit()``。
"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import structlog

from .. import interactions
from ..guided_v4 import long_output as g4long
from ..ix_judge import strip_private
from . import contracts, prompts
from .context import append_turn_summary, build_messages, private_facts
from .context_budget import load_conversation_history
from .disclosure import _focus_milestone, guard_visible_text
from .judge import apply_assessment, judge_free_text, judge_interaction, milestone_ready
from .knowledge_card import build_card as build_knowledge_card
from .state import (
    ENGINE,
    TURNS_LIMIT,
    add_evidence,
    evaluate_finish,
    load_state,
    mark_revealed,
    new_state,
    normalize_claim,
    persist_payload,
    record_message_fact_evidence,
    record_step_outcome,
    record_taught,
    seed_milestones,
)
from .tools import execute_tool

logger = structlog.get_logger(__name__)

# 同一微步骤的失败升级门槛：2 次升级提示，3 次示范/收口。
RETRY_UPGRADE_AT = 2
RETRY_DEMO_AT = 3


def _retry_failures(st: dict) -> int:
    attempts = st.get("step_attempts") if isinstance(st, dict) else None
    attempts = attempts if isinstance(attempts, dict) else {}
    try:
        return max(0, int(attempts.get("failures") or 0))
    except (TypeError, ValueError):
        return 0


def _step_attempt_key(st: dict) -> str:
    """失败计数按“当前里程碑”聚合，而不是按卡片措辞/focus 聚合。

    否则模型每次把步骤拆得更细（或换个 focus 措辞），计数器就被重置，仍会
    无限微步骤化。同一里程碑内最多 2 次学生尝试，第 3 次必须示范。
    """
    if isinstance(st, dict):
        try:
            milestone = _focus_milestone(st)
        except Exception:  # noqa: BLE001 - 状态异常时回退 focus 计数
            milestone = None
        if isinstance(milestone, dict) and _text(milestone.get("id")):
            return f"m:{_text(milestone.get('id'))}"
    focus = _text(st.get("focus")) if isinstance(st, dict) else ""
    if focus:
        return normalize_claim(focus)[:300]
    pending = st.get("pending_interaction") if isinstance(st, dict) else None
    pending = pending if isinstance(pending, dict) else {}
    last = st.get("last_interaction") if isinstance(st, dict) else None
    last = last if isinstance(last, dict) else {}
    prompt = _text(pending.get("prompt")) or _text(last.get("prompt"))
    return normalize_claim(prompt)[:300] or "current-step"


def _retry_directive(failures: int, *, solve_pending: bool = False) -> str:
    if solve_pending and failures <= 0:
        return "参考解尚未就绪：只做题意/方向或一个最小提示，不要连续发深层微步骤卡。"
    if failures >= RETRY_DEMO_AT:
        return (
            "本微步骤已连续失败 3 次：必须完整示范当前步骤，或明确收口/结束本轮；"
            "禁止再拆更小步骤、禁止再发同类微步骤卡，禁止改变当前题目与焦点。"
        )
    if failures >= RETRY_UPGRADE_AT:
        return (
            "本微步骤已连续失败 2 次：必须升级提示（给出关键中间结论或方法），"
            "不得重复同一问题、不得继续拆更小步骤。"
        )
    return ""


ALLOWED_FORMS = frozenset(interactions.ALL_FORMS)
_TURN_SCENE = "socratic_ta_turn"
_TURN_TEMPERATURE = 0.35
_TURN_MAX_TOKENS = 1_800
_TURN_THINKING_MAX_TOKENS = 3_200
_RETRY_TEMPERATURE = 0.1

# 公开 spec 中必须剔除的私有判答键（选择题 correct ids / 填空答案 / 评分 rubric 等）。
_PRIVATE_SPEC_KEYS = frozenset(
    {
        "private",
        "correct",
        "correct_ids",
        "correct_id",
        "correct_index",
        "_correct",
        "expected",
        "answer",
        "answers",
        "solution",
        "final_answer",
        "rubric",
    }
)

_PARTIAL_HINT = "还差一些关键结论还没有由你独立写出，我们把它们逐个补上。"


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _has_fact_claim(output: contracts.TurnOutput) -> bool:
    """模型评估是否提出了可被事实判答的事实结论（策略不算）。"""
    return any(
        _text(item.claim) and _text(item.kind) == "fact"
        for item in (output.assessment.evidence or [])
    )


def _has_evidence_claim(output: contracts.TurnOutput) -> bool:
    return any(_text(item.claim) for item in (output.assessment.evidence or []))


_CARD_INTENT_RE = re.compile(
    r"知识卡|卡片|知识回顾|补一补|放一张|来一张|给你一张|展示一下|讲一讲|解释一下"
)
_QUESTION_RE = re.compile(r"[?？]|写出来|是多少|是什么|求什么|告诉我|试着|定一下|算一下")
# 导师常用“请判断/化简/证明/填入/画出…”等祈使句，而不是问号。
# 设计器失败时若不识别这些动作，就会出现“有任务但没有作答卡”的断点。
_REPLY_ACTION_RE = re.compile(
    r"写出|写下|求出|求值|计算|算一算|判断|选择|填入|填空|补全|化简|证明|比较|"
    r"画出|列出|说出|指出|找出|完成|推导|验证|说明|表示|表达|代入|展开|分解|"
    r"作图|试|定一下|是多少|是什么|求什么|求"
)
_CLOSE_OR_DEMO_RE = re.compile(
    r"完整示范|以上是完整|先看一张知识卡|本题到这里|已经收口|本次引导完成"
)


_DESIGN_FORMS = frozenset({"choice", "binary", "expr_input", "cloze"})


def _interaction_usable(interaction: contracts.InteractionProposal | None) -> bool:
    if interaction is None:
        return False
    form = _text(interaction.form)
    if form == "free_text" or form not in ALLOWED_FORMS:
        return False
    spec = interaction.spec if isinstance(interaction.spec, dict) else {}
    if form in ("choice", "binary"):
        return bool(spec.get("options")) and bool(spec.get("correct_ids") or spec.get("_correct"))
    if form == "expr_input":
        answers = spec.get("_answers") if isinstance(spec.get("_answers"), dict) else {}
        return bool(spec.get("expected") or spec.get("answer") or answers)
    if form in ("cloze", "assemble"):
        return bool(spec.get("blanks") or spec.get("slots"))
    return True


_PART1_RE = re.compile(r"第\s*[（(]?\s*1\s*[）)]?\s*问")
_PART2_RE = re.compile(r"第\s*[（(]?\s*2\s*[）)]?\s*问")


def _stale_part1_card(prompt: str, reply: str, st: dict) -> bool:
    """导师已宣布进入第(2)问，却仍发第(1)问收尾卡——这是真实的步骤错位。"""
    if not _PART2_RE.search(_text(reply)) or not _PART1_RE.search(_text(prompt)):
        return False
    previous = st.get("last_interaction") if isinstance(st.get("last_interaction"), dict) else {}
    prev_prompt = _text(previous.get("prompt"))
    return not prev_prompt or bool(_PART1_RE.search(prev_prompt))


def _should_replace_pending(
    st: dict,
    judge_result: dict | None,
    output: contracts.TurnOutput,
    *,
    record_student: bool,
) -> bool:
    """判断本轮交互设计器是否可以用新卡替换上一张待作答卡。

    - 学生提交了上一张卡（source=interaction）：必须替换成下一步卡；
    - 学生用自由文本推进/追问，且模型判断本轮是 ``attempt``：旧卡已陈旧，
      允许设计器按“导师刚才的回复”生成新卡；
    - ``question`` 类插问继续保留旧卡（G10 契约），不打断学生正在作答的卡。
    """
    if isinstance(judge_result, dict) and _text(judge_result.get("source")) == "interaction":
        return True
    if not record_student:
        return False
    if not isinstance(st.get("pending_interaction"), dict):
        return False
    return _text(output.assessment.status) == "attempt"


def _parse_design_json(raw: str | None) -> dict | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text, _ = g4long.strip_reasoning(raw, None)
    candidates = [text.strip()]
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if match:
        candidates.insert(0, match.group(1).strip())
    for candidate in candidates:
        if not candidate:
            continue
        # 交互设计器 prompt 里常直接写 LaTeX（\sin、\frac、\sqrt）；
        # 未转义反斜杠会让 json.loads 失败或把 \frac 变成换页符 + rac。
        # 与主回合 contracts._extract_object 使用同一修复，不能另起解析器。
        variants = (candidate, contracts._repair_latex_json(candidate))
        for value_text in variants:
            try:
                value = g4long.parse_json_object(value_text)
                if isinstance(value, dict):
                    return value
            except ValueError:
                start, end = value_text.find("{"), value_text.rfind("}")
                if 0 <= start < end:
                    try:
                        value = g4long.parse_json_object(value_text[start : end + 1])
                        if isinstance(value, dict):
                            return value
                    except ValueError:
                        pass
    return None


async def _design_interaction(
    executor: Any,
    ctx: Any,
    output: contracts.TurnOutput,
    st: dict,
    plan: dict,
    student_message: str,
    *,
    allow_replace: bool = False,
) -> contracts.TurnOutput:
    """模型按题目生成每一步的交互卡；服务端不按题型硬编码选项/答案。

    优先级：
    - 当前有待作答卡且本轮不是该卡提交：不替换（学生正在写）；
    - 主模型已给出可用的非 free_text 卡：保留；
    - 否则调用独立交互设计器（AI）生成本步卡片；
    - 设计器失败：保留自然对话，不发假卡。
    """
    intent = _text(getattr(output, "card_intent", "next_step")) or "next_step"
    if intent == "none":
        output.interaction = None
        return output
    if intent == "understanding_check":
        # 示范/总结后只允许 binary/choice 的理解检查卡；模型给了计算卡就替换。
        st["pending_interaction"] = None
        if _interaction_usable(output.interaction) and _text(output.interaction.form) in {
            "binary",
            "choice",
        }:
            return output
        output.interaction = _understanding_interaction(st)
        return output
    # next_step 只属于 ask/hint；demonstrate/summarize/finish 不允许计算卡。
    if _text(getattr(output, "teaching_action", "ask")) not in {"ask", "hint"} or not getattr(
        output, "expects_student_action", True
    ):
        return output
    if isinstance(st.get("pending_interaction"), dict) and not allow_replace:
        return output
    if allow_replace:
        # 学生刚刚提交了上一张卡：先解除旧卡，再为下一步生成新卡。
        st["pending_interaction"] = None
    if _interaction_usable(output.interaction):
        return output

    private = {
        "focus": _text(st.get("focus")),
        "active_method": _text(st.get("active_method")),
        "reference": private_facts(st, plan),
        "milestones": [
            {
                "label": _text(item.get("label")),
                "required_facts": [
                    _text(fact) for fact in (item.get("required_facts") or []) if _text(fact)
                ],
            }
            for item in (st.get("milestones") or [])
            if isinstance(item, dict)
        ],
    }
    problem = st.get("problem") if isinstance(st.get("problem"), dict) else {}
    previous = st.get("last_interaction") if isinstance(st.get("last_interaction"), dict) else {}
    prompt = prompts.INTERACTION_DESIGNER_PROMPT.format(
        problem=_text(problem.get("text"))[:1200],
        focus=_text(st.get("focus"))[:200],
        student=_text(student_message)[:700],
        reply=_text(output.reply_md)[:900],
        previous_card=json.dumps(previous, ensure_ascii=False)[:600] if previous else "（无）",
        retry=(
            f"failures={_retry_failures(st)}; "
            + _retry_directive(
                _retry_failures(st), solve_pending=bool((plan or {}).get("solve_pending"))
            )
        ),
        private_facts=json.dumps(private, ensure_ascii=False)[:2400],
    )
    try:
        raw = await executor._chat(
            ctx,
            [{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=900,
            thinking=False,
            scene="socratic_ta_interaction",
        )
    except Exception as exc:  # noqa: BLE001 - 设计失败不阻断教学
        logger.warning("teaching_agent.interaction_design_failed", error=str(exc)[:200])
        return output

    data = _parse_design_json(raw)
    if not isinstance(data, dict):
        logger.info(
            "teaching_agent.interaction_design_unusable",
            reason="parse",
            raw_preview=(raw or "")[:500],
        )
        return output
    form = _text(data.get("form"))
    spec = data.get("spec")
    if form not in _DESIGN_FORMS or form == "free_text" or not isinstance(spec, dict):
        logger.info(
            "teaching_agent.interaction_design_unusable",
            reason="form_or_spec",
            form=form,
            raw_preview=(raw or "")[:500],
        )
        return output
    card_prompt = " ".join(
        _text(value)
        for value in (data.get("prompt"), spec.get("question"), spec.get("prompt"))
        if _text(value)
    )
    if _stale_part1_card(card_prompt, _text(output.reply_md), st):
        logger.warning(
            "teaching_agent.interaction_design_stale_step",
            prompt=card_prompt[:120],
            reply=_text(output.reply_md)[:120],
        )
        return output
    spec = dict(spec)
    if form in ("choice", "binary"):
        options = spec.get("options")
        if not isinstance(options, list) or not options:
            return output
        correct = spec.get("correct_ids") or spec.get("correct_id") or spec.get("_correct")
        if isinstance(correct, str):
            correct = [correct]
        if not isinstance(correct, list) or not correct:
            return output
        spec["correct_ids"] = [str(item) for item in correct if str(item)]
        if form == "binary":
            spec["_correct"] = spec["correct_ids"][0]
    elif form == "expr_input":
        expected = _text(spec.get("expected") or spec.get("answer") or spec.get("assertion"))
        if not expected:
            return output
        spec["expected"] = expected
    elif form in ("cloze", "assemble"):
        answers = spec.get("answers") or spec.get("_answers")
        if not isinstance(answers, dict) or not answers:
            return output
        spec["_answers"] = {str(key): str(value) for key, value in answers.items()}
    output.interaction = contracts.InteractionProposal(
        form=form,
        prompt=_text(data.get("prompt")) or "动笔试一试这一步",
        spec=spec,
        allow_text_fallback=False,
    )
    logger.info(
        "teaching_agent.interaction_design_ok",
        form=form,
        prompt=_text(data.get("prompt"))[:120],
    )
    return output


def _figure_kind(figure: Any) -> str:
    if not isinstance(figure, dict):
        return ""
    params = figure.get("figure_params")
    if isinstance(params, dict):
        kind = _text(params.get("type"))
        if kind:
            return kind
    return _text(figure.get("type"))


def _looks_like_math_answer(text: str) -> bool:
    if any(
        cue in text
        for cue in ("≠", "=", "∈", "≤", "≥", "定义域是", "区间是", "最小正周期", "kπ", "\\")
    ):
        return True
    return bool(re.search(r"\d\s*[+\-*/^]\s*\d", text))


def _fact_candidates(fact: str) -> list[str]:
    """把长里程碑断言拆成可核对的短候选（等式右端、区间、结论）。

    例如 ``f(x)=...=2cosx(sinx−cosx)=√2sin(...)−1`` 会拆出
    ``2cosx(sinx−cosx)`` 与 ``√2sin(...)−1``，避免学生写出正确结论却因
    没复述整句“在定义域上”而无法记账。
    """
    raw = _text(fact).replace("$$", "").replace("\\(", "").replace("\\)", "")
    candidates: list[str] = []
    # 先保留完整的区间/集合表达式（括号内可能含逗号，不能被后续 split 拆散）。
    for pattern in (r"\\left\[[\s\S]*?\\right\]", r"\\left\\\{[\s\S]*?\\right\\\}"):
        for match in re.finditer(pattern, raw):
            value = match.group(0).strip()
            if value not in candidates:
                candidates.append(value)
    for part in re.split(r"[=，,。;；:：]|为", raw):
        value = part.strip().strip("$").strip()
        if len(value) < 4:
            continue
        if not any(
            token in value for token in ("x", "π", "\\", "sin", "cos", "tan", "区间", "周期")
        ):
            continue
        if value.startswith("\\ ") or value.startswith("\\quad"):
            continue
        if value not in candidates:
            candidates.append(value)
    if raw and raw not in candidates:
        candidates.append(raw)
    return candidates[:10]


def _normalized_contains(haystack: str, needle: str) -> bool:
    left = normalize_claim(haystack)
    right = normalize_claim(needle)
    return bool(left and right and len(right) >= 6 and right in left)


async def _verify_student_evidence(
    executor: Any,
    ctx: Any,
    st: dict,
    plan: dict,
    student_message: str,
) -> dict | None:
    """用里程碑 required_facts 反向核验学生原话；命中即写 fact 证据。

    只查最多 3 个未完成里程碑，优先当前焦点；这是“学生写了正确结论但决策模型
    只给了策略摘要”时的服务端兜底，防止正确回答无法完成。
    """
    text = _text(student_message)
    if len(text) < 6:
        return None
    if not any(token in text for token in ("x", "sin", "cos", "π", "k", "=", "区间", "定义域")):
        return None
    milestones = [
        item
        for item in (st.get("milestones") or [])
        if isinstance(item, dict) and _text(item.get("status")) != "done"
    ]
    focus = _focus_milestone(st)
    if isinstance(focus, dict):
        focus_id = _text(focus.get("id"))
        milestones.sort(key=lambda item: 0 if _text(item.get("id")) == focus_id else 1)
    checked = 0
    matches: list[dict] = []
    for milestone in milestones:
        facts = [_text(fact) for fact in (milestone.get("required_facts") or []) if _text(fact)]
        if not facts:
            continue
        checked += 1
        if checked > 3:
            break
        matched_fact = ""
        for fact in facts:
            candidates = _fact_candidates(fact)
            for candidate in candidates:
                # 1) 先用短候选做数学/语义判定，避免整段断言把正确结论压成 partial。
                try:
                    judged = await judge_free_text(
                        text,
                        focus=_text(milestone.get("label")),
                        plan=plan,
                        chat_fn=_material_chat(executor, ctx),
                        expected_assertion=candidate,
                    )
                except Exception:  # noqa: BLE001 - 核验失败不得判错
                    judged = None
                if _text((judged or {}).get("verdict")) == "valid":
                    matched_fact = fact
                    break
                # 2) 确定性兜底：学生原话里确实含有该短结论（如
                #    2cosx(sinx−cosx) / √2sin(2x−π/4)−1）时也记账。
                if _normalized_contains(text, candidate):
                    matched_fact = fact
                    break
            if matched_fact:
                break
        if matched_fact:
            matches.append(
                {
                    "claim": matched_fact,
                    "kind": "fact",
                    "confidence": 0.95,
                    "verification": "milestone_check",
                    "milestone_id": _text(milestone.get("id")) or None,
                }
            )
            if len(matches) >= 2:
                break
    if not matches:
        return None
    return {
        "verdict": "valid",
        "feedback": "",
        "evidence": matches,
        "misconception": None,
        "via": "milestone_verifier",
        "source": "milestone_verifier",
        "verification": "milestone_check",
    }


def _should_emit_knowledge(
    output: contracts.TurnOutput,
    student_message: str,
    record_student: bool,
    st: dict,
    *,
    allow_auto: bool = False,
) -> bool:
    """知识卡是否下发由模型决定（knowledge_request），这里只做会话级预算闸门。

    不在服务端用关键词猜测“学生是不是想要知识卡”：主模型或结构化决策器已经
    看过完整上下文并给出 knowledge_request；关键词匹配只应作为模型失败后的
    最后兜底，不能覆盖模型明确选择的“不需要卡”。``allow_auto`` 仅用于首回合
    由服务端发起的一次真实教材回溯（仍由 build_card 决定有无内容）。
    """
    if not record_student and not allow_auto:
        return False
    budget = st.get("budget") if isinstance(st.get("budget"), dict) else {}
    return int(budget.get("knowledge_cards") or 0) < 2


_AUTO_TOPIC_TERMS = (
    "双曲线",
    "椭圆",
    "抛物线",
    "离心率",
    "导数",
    "单调",
    "极值",
    "数列",
    "概率",
    "三角函数",
    "向量",
    "立体几何",
    "解析几何",
    "函数",
)


def _auto_knowledge_request(st: dict, record_student: bool) -> dict | None:
    """首回合尝试一次真实知识卡；只给 query，内容仍由教材/RAG 决定。

    不是每轮都发，也不关键词猜测：仅 journey 开场一次；没有教材命中时
    build_card 返回 None，引擎不发空壳。标记 ``knowledge_auto_tried`` 防止
    同一会话反复消耗模型/检索。query 优先知识点词，避免把整道题丢给检索后
    命中相邻主题（实测双曲线题曾召回“抛物线的定义”）。
    """
    if record_student or st.get("knowledge_auto_tried"):
        return None
    problem = st.get("problem") if isinstance(st.get("problem"), dict) else {}
    problem_text = _text(problem.get("text"))
    focus = _text(st.get("focus"))
    terms = [term for term in _AUTO_TOPIC_TERMS if term in problem_text]
    if terms:
        query = " ".join(terms[:3]) + " 定义"
    elif len(focus) >= 4:
        query = focus
    else:
        query = problem_text
    if len(query) < 4:
        return None
    st["knowledge_auto_tried"] = True
    return {"query": query[:300], "reason": "journey_open_knowledge"}


def _knowledge_relevant_to_problem(card: dict, problem_text: str) -> bool:
    """自动知识卡相关性闸门：题目有明确主题词时，卡片正文必须至少命中一个。

    只约束服务端自动发起的卡；学生主动问别的概念（例如三角题里问椭圆）不受限。
    """
    terms = [term for term in _AUTO_TOPIC_TERMS if term in (problem_text or "")]
    if not terms:
        return True
    blob = json.dumps(card or {}, ensure_ascii=False)
    return any(term in blob for term in terms)


def _infer_knowledge_request(output: contracts.TurnOutput, student_message: str, st: dict) -> None:
    """模型漏掉 knowledge_request 时，从“放一张卡”类自然语言恢复。

    不发明卡片内容；只补一个 query，真正内容仍由 knowledge_card.build_card 的
    教材链路 / AI 概念解释生成。找不到可用 query 就不补。
    """
    if isinstance(output.knowledge_request, dict) and output.knowledge_request:
        return
    blob = f"{student_message or ''} {_text(output.reply_md)}"
    if not _CARD_INTENT_RE.search(blob):
        return
    query = _text(student_message)
    if len(query) < 4:
        query = _text(st.get("focus"))
    if len(query) < 4:
        problem = st.get("problem") if isinstance(st.get("problem"), dict) else {}
        query = _text(problem.get("text"))[:120]
    if len(query) < 4:
        return
    output.knowledge_request = {"query": query[:300], "reason": "inferred_card_intent"}
    logger.info("teaching_agent.knowledge_request_inferred", query=query[:80])


_CONCEPT_QUESTION_RE = re.compile(
    r"什么是|为什么|怎么理解|啥意思|不懂|忘了|解释一下|定义|区别|原理|含义|怎么来的"
)


def _concept_knowledge_request(output: contracts.TurnOutput, student_message: str) -> dict | None:
    """学生明确问概念时，补一个真实知识卡请求（内容仍由教材链路决定）。

    模型经常把概念问题当普通文本回答而不写 knowledge_request；这里只在
    assessment.status=question/help 且消息含概念疑问词时补 query，不猜测卡片内容。
    """
    if _text(output.assessment.status) not in {"question", "help", "unclear"}:
        return None
    message = _text(student_message)
    if len(message) < 4 or not _CONCEPT_QUESTION_RE.search(message):
        return None
    return {"query": message[:300], "reason": "student_concept_question"}


def _fallback_interaction(
    output: contracts.TurnOutput, st: dict | None = None
) -> contracts.InteractionProposal | None:
    """交互设计器失败时保证仍有一个可作答组件（通用式子输入卡）。

    这是失败兜底，不是教学内容生成：优先取导师回复中最后一个问句作为 prompt；
    没有明显问句则不硬塞卡。提交后由既有 expr_input 判答链处理（unknown 也诚实返回）。
    """
    if _text(getattr(output, "card_intent", "next_step")) == "understanding_check":
        return _understanding_interaction(st)
    text = _text(output.reply_md)
    if not text or not (_QUESTION_RE.search(text) or _REPLY_ACTION_RE.search(text)):
        return None
    if _CLOSE_OR_DEMO_RE.search(text) and not _QUESTION_RE.search(text):
        return None
    sentences = [item.strip() for item in re.split(r"(?<=[。！？!?])", text) if item.strip()]
    # 只把真正要求学生动手的句子做成卡面；"这说明…/所以…/因此…"是导师的
    # 结论陈述，不是任务，不能拿来当卡头（否则会出现复述两遍的“乱码”卡）。
    actionable = [
        item
        for item in sentences
        if (_QUESTION_RE.search(item) or _REPLY_ACTION_RE.search(item))
        and not re.match(r"^(这说明|所以|因此|也就是|即|故|于是|由此)", item)
    ]
    if not actionable:
        return None
    prompt = actionable[-1]
    if len(prompt) < 6:
        return None
    # 任务只放在卡头 prompt；不要再复制进 spec.prompt——ExprInput 会同时渲染
    # 两者，实测出现同一句话重复两遍的“乱码”卡。
    spec: dict = {}
    if isinstance(st, dict):
        milestone = _focus_milestone(st) or {}
        facts = [_text(fact) for fact in (milestone.get("required_facts") or []) if _text(fact)]
        if facts:
            # 私有期望值只进 private spec，卡片公开快照会剥离；用于交互判答，
            # 不把答案提前发给学生。
            spec["expected"] = facts[0][:300]
    return contracts.InteractionProposal(
        form="expr_input",
        prompt=prompt[:300],
        spec=spec,
        allow_text_fallback=True,
    )


def _demonstration_text(st: dict, plan: dict) -> str:
    """取当前里程碑对应的参考步骤，作为“学生明确要求直接算”的确定性兜底。

    模型可能因为教学纪律拒绝展开计算（实测回复“先不展开完整结论”），
    但学生已经明确要求直接算；服务端用参考步骤补上当前步的完整结果。
    """
    try:
        milestone = _focus_milestone(st) or {}
    except Exception:  # noqa: BLE001
        milestone = {}
    if not isinstance(milestone, dict):
        return ""
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(steps, list) or not steps:
        return ""
    indices = milestone.get("source_step_indices") or []
    index = indices[0] if indices and isinstance(indices[0], int) else None
    if index is None or not (0 <= index < len(steps)):
        return ""
    step = steps[index] if isinstance(steps[index], dict) else {}
    assertion = _text(step.get("assertion"))
    reason = _text(step.get("reason"))
    if not assertion:
        return ""
    return assertion + (f"\n依据：{reason}" if reason else "")


def _record_demonstration_taught(st: dict, message_id: str, reply: str) -> None:
    """导师回复里真实写出了某条 required_fact 时，才记为 taught。

    只影响完成闸门的“讲授记录”，不会把“我懂了”这类空回复伪装成讲授；
    学生仍看到 assistance=taught，报告里如实区分。
    """
    reply_norm = normalize_claim(_text(reply))
    if not reply_norm:
        return
    try:
        milestone = _focus_milestone(st) or {}
    except Exception:  # noqa: BLE001
        milestone = {}
    if not isinstance(milestone, dict):
        return
    milestone_id = _text(milestone.get("id")) or None
    for fact in milestone.get("required_facts") or []:
        claim = _text(fact)
        fact_norm = normalize_claim(claim)
        if not claim or not fact_norm or fact_norm not in reply_norm:
            continue
        try:
            record_taught(st, message_id=message_id, milestone_id=milestone_id, claim=claim)
        except (TypeError, ValueError):
            continue


UNDERSTANDING_CHECK_OPTIONS = [
    {"id": "understood", "text": "懂了，继续"},
    {"id": "reexplain", "text": "再讲一遍"},
    {"id": "try_self", "text": "我想自己试"},
    {"id": "practice", "text": "直接练一道"},
]


def _current_milestone(st: dict) -> dict | None:
    """当前理解检查对应的里程碑：focus 命中优先，否则取第一个未完成里程碑。"""
    try:
        milestone = _focus_milestone(st)
    except Exception:  # noqa: BLE001
        milestone = None
    if isinstance(milestone, dict) and _text(milestone.get("id")):
        return milestone
    for item in st.get("milestones") or []:
        if (
            isinstance(item, dict)
            and _text(item.get("status")) != "done"
            and _text(item.get("assistance")) != "revealed"
        ):
            return item
    return None


def _understanding_interaction(st: dict | None = None) -> contracts.InteractionProposal:
    """示范/总结后的默认理解检查卡（binary/choice 语义，不参与数学判答）。"""
    milestone = _current_milestone(st) if isinstance(st, dict) else None
    spec = {
        "question": "这一步听懂了吗？",
        "options": UNDERSTANDING_CHECK_OPTIONS,
        "intent": "understanding_check",
    }
    if milestone:
        spec["milestone_id"] = _text(milestone.get("id"))
    return contracts.InteractionProposal(
        form="choice",
        prompt="这一步听懂了吗？",
        spec=spec,
        allow_text_fallback=True,
    )


def _looks_like_demonstration(text: str) -> bool:
    """回复里是否真的有数学内容；纯拒绝/纯过渡不配“懂了吗”卡。"""
    t = _text(text)
    if len(t) < 40:
        return False
    return bool(re.search(r"[=＝]|\\[a-zA-Z]+|∠|√|\^|×|÷", t))


def _acknowledge_milestone(st: dict, pending: Any, message_id: str) -> None:
    """学生点“懂了”后，把理解检查对应的里程碑记为 taught/done，防止原地循环。"""
    spec = pending.get("spec") if isinstance(pending, dict) else {}
    spec = spec if isinstance(spec, dict) else {}
    milestone_id = _text(spec.get("milestone_id"))
    milestone = None
    for item in st.get("milestones") or []:
        if isinstance(item, dict) and _text(item.get("id")) == milestone_id:
            milestone = item
            break
    if milestone is None:
        milestone = _current_milestone(st)
    if not isinstance(milestone, dict):
        return
    milestone_id = _text(milestone.get("id")) or None
    for fact in milestone.get("required_facts") or []:
        claim = _text(fact)
        if not claim:
            continue
        try:
            record_taught(st, message_id=message_id, milestone_id=milestone_id, claim=claim)
        except (TypeError, ValueError):
            continue
    milestone["status"] = "done"
    if _text(milestone.get("assistance")) != "revealed":
        milestone["assistance"] = "taught"


def _natural_fallback(raw: str) -> contracts.TurnOutput | None:
    """模型未按 JSON 输出时的自然语言兜底：保留真实回复，不发假卡片。

    只接受明显不是 JSON 残片的自然语言（长度 ≥12），并去掉 XINGCHEN/平台的
    尾部声明；短文本仍走 FALLBACK_TEXT，避免把错误片段当教学回复。
    """
    text, _ = g4long.strip_reasoning(raw if isinstance(raw, str) else "", None)
    if not text:
        return None
    lines = [
        line
        for line in text.splitlines()
        if not line.strip().startswith("|") and "内容由" not in line and "仅供参考" not in line
    ]
    text = "\n".join(lines).strip()
    if len(text) < 12 or text.lstrip().startswith("{") or '"reply_md"' in text:
        return None
    return contracts.TurnOutput(
        reply_md=text[:1600],
        assessment=contracts.Assessment(status="attempt", observed="natural_language_fallback"),
    )


def is_ta_session(session: Any) -> bool:
    """会话是否由 teaching_agent_v1 接管（只认 ``plan["engine"]``）。"""
    return _text((getattr(session, "plan", None) or {}).get("engine")) == ENGINE


def initial_plan_payload(question: str, image_sha: str | None = None) -> dict:
    """新会话 plan 初始化载荷：引擎标记 + 完整 ``ta`` 状态（不生成教学步骤）。"""
    from ..guided_v4.engine import extract_sub_questions  # noqa: PLC0415 - 复用现有拆题

    sub_questions = extract_sub_questions(question or "")
    st = new_state(question or "", image_sha=image_sha, sub_questions=sub_questions)
    payload = persist_payload(st)
    # 验收/离线环境可选：用已验证的 golden 参考解替代不稳定的后台求解。
    # 这是测试夹具入口，不改变生产默认（未设置环境变量时仍走后台求解）。
    golden_path = os.environ.get("TA_GOLDEN_SOLUTION_FILE", "").strip()
    if golden_path:
        from app.config import settings  # noqa: PLC0415

        if settings.app_env not in ("development", "test", "testing", "local"):
            logger.warning(
                "teaching_agent.golden_solution_ignored",
                app_env=settings.app_env,
                reason="golden fixture only allowed outside production",
            )
            golden_path = ""
    if golden_path:
        try:
            with open(golden_path, encoding="utf-8") as handle:
                golden = json.load(handle)
            steps = golden.get("steps") if isinstance(golden, dict) else None
            if isinstance(steps, list) and steps:
                payload.update(
                    {
                        "steps": steps,
                        "final_answer": str(golden.get("final_answer") or ""),
                        "verified": True,
                        "solve_pending": False,
                        "consistency": True,
                        "draft_source": "golden",
                        "reference_source": "golden",
                    }
                )
        except Exception:
            logger.warning("teaching_agent.golden_solution_load_failed", path=golden_path)
    return payload


def _token(text: str) -> dict:
    return {"type": "token", "data": {"text": text}}


def _card(card: dict) -> dict:
    return {"type": "card", "data": card}


def _material_chat(executor: Any, ctx: Any):
    """把 executor._chat 绑定 ctx，适配 ``chat_fn(messages, *, ...)`` 契约。"""

    async def _fn(
        messages: list[dict],
        *,
        temperature: float,
        max_tokens: int,
        thinking: bool,
        scene: str,
    ) -> str | None:
        return await executor._chat(
            ctx,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            scene=scene,
        )

    return _fn


def _output_payload(output: contracts.TurnOutput) -> dict:
    """TurnOutput → JSON 可序列化 dict（仅用于工具回填的 assistant 消息）。"""
    assessment = output.assessment
    interaction = output.interaction
    return {
        "reply_md": output.reply_md,
        "assessment": {
            "status": assessment.status,
            "observed": assessment.observed,
            "evidence": [
                {"claim": item.claim, "kind": item.kind, "confidence": item.confidence}
                for item in assessment.evidence
            ],
        },
        "focus": output.focus,
        "active_method": output.active_method,
        "milestone_updates": list(output.milestone_updates),
        "interaction": (
            {
                "form": interaction.form,
                "prompt": interaction.prompt,
                "spec": interaction.spec,
                "allow_text_fallback": interaction.allow_text_fallback,
            }
            if interaction is not None
            else None
        ),
        "tool_requests": [
            {"name": request.name, "args": request.args} for request in output.tool_requests
        ],
        "knowledge_request": output.knowledge_request,
        "figure_request": output.figure_request,
        "finish_proposal": output.finish_proposal,
    }


async def _attempt_turn(
    executor: Any,
    ctx: Any,
    messages: list[dict],
    *,
    temperature: float,
    thinking: bool = False,
) -> tuple[contracts.TurnOutput | None, str]:
    max_tokens = _TURN_THINKING_MAX_TOKENS if thinking else _TURN_MAX_TOKENS
    try:
        raw = await executor._chat(
            ctx,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=bool(thinking),
            scene=_TURN_SCENE,
        )
    except Exception as exc:  # noqa: BLE001 - LLM 故障走重试/安全兜底
        logger.warning("teaching_agent.turn_chat_failed", error=str(exc)[:200])
        return None, ""
    if not isinstance(raw, str) or not raw.strip():
        # 思考模式偶尔会把输出预算全部用在 reasoning_content，正文为空。
        # 此时用同一上下文关闭思考重试一次，保证学生不会看到空回复。
        if thinking:
            logger.info("teaching_agent.thinking_empty_retry")
            try:
                raw = await executor._chat(
                    ctx,
                    messages,
                    temperature=temperature,
                    max_tokens=_TURN_MAX_TOKENS,
                    thinking=False,
                    scene=_TURN_SCENE,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("teaching_agent.turn_retry_failed", error=str(exc)[:200])
                return None, ""
        if not isinstance(raw, str) or not raw.strip():
            return None, ""
    output = contracts.parse_turn_output(raw)
    if output is None:
        logger.info("teaching_agent.turn_parse_failed", raw_preview=raw[:420])
        return None, raw
    output, reason = contracts.validate_turn_output(output, ALLOWED_FORMS)
    if output is None:
        logger.info("teaching_agent.turn_contract_rejected", reason=reason, raw_preview=raw[:420])
        return None, raw
    return output, raw


def _two_call_enabled() -> bool:
    try:
        from app.config import settings  # noqa: PLC0415

        return bool(getattr(settings, "teaching_agent_two_call", False))
    except Exception:  # noqa: BLE001
        return False


def _decision_context(st: dict, plan: dict) -> dict:
    problem = st.get("problem") if isinstance(st.get("problem"), dict) else {}
    steps = []
    for step in (plan.get("steps") or [])[:8]:
        if isinstance(step, dict) and _text(step.get("assertion")):
            steps.append(_text(step.get("assertion"))[:180])
    return {
        "题目": _text(problem.get("text"))[:800],
        "子问题": [
            {"id": _text(q.get("id")), "label": _text(q.get("label"))}
            for q in (problem.get("sub_questions") or [])
            if isinstance(q, dict)
        ],
        "当前焦点": _text(st.get("focus")),
        "当前方法": _text(st.get("active_method")),
        "里程碑": [
            {
                "id": _text(m.get("id")),
                "label": _text(m.get("label")),
                "status": _text(m.get("status")),
                "required_facts": [_text(f) for f in (m.get("required_facts") or []) if _text(f)],
            }
            for m in (st.get("milestones") or [])
            if isinstance(m, dict)
        ],
        "学生证据": [
            {
                "claim": _text(e.get("claim"))[:160],
                "kind": _text(e.get("kind")),
                "status": _text(e.get("status")),
                "assistance": _text(e.get("assistance")),
            }
            for e in (st.get("student_evidence") or [])
            if isinstance(e, dict)
        ],
        "已讲授": [
            _text(t.get("claim"))[:160]
            for t in (st.get("taught_claims") or [])
            if isinstance(t, dict)
        ],
        "参考事实（内部，不得原样复述给后续小问）": steps,
    }


async def _generate_two_call(
    executor: Any,
    ctx: Any,
    messages: list[dict],
    *,
    st: dict,
    plan: dict,
    student_message: str,
) -> contracts.TurnOutput | None:
    """小模型两段式：自然语言教学回复 + 独立 JSON 决策（失败保留真实回复）。"""
    reply_messages = [dict(item) for item in messages]
    if reply_messages:
        context_block = ""
        if _text(reply_messages[0].get("role")) == "system":
            system_text = _text(reply_messages[0].get("content"))
            marker = "【本轮动态上下文"
            index = system_text.find(marker)
            if index >= 0:
                context_block = system_text[index:]
        reply_messages[0] = {
            "role": "system",
            "content": prompts.REPLY_SYSTEM_PROMPT
            + (f"\n\n{context_block}" if context_block else ""),
        }
        reply_messages.append(
            {
                "role": "user",
                "content": (
                    "现在只输出一句对学生说的话：提出一个具体的下一步问题，或给不超过2句的极短提示；"
                    "不要写出任何结论/答案；不超过2句话。"
                ),
            }
        )
    try:
        reply = await executor._chat(
            ctx,
            reply_messages,
            temperature=0.2,
            max_tokens=600,
            thinking=False,
            scene=_TURN_SCENE,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("teaching_agent.two_call_reply_failed", error=str(exc)[:200])
        return None
    reply_text = _text(reply)
    if not reply_text:
        return None

    decision_prompt = prompts.DECISION_PROMPT.format(
        context=json.dumps(_decision_context(st, plan), ensure_ascii=False),
        student=student_message[:900],
        reply=reply_text[:1500],
        forms=", ".join(sorted(ALLOWED_FORMS)),
        retry_failures=_retry_failures(st),
        retry_hint=_retry_directive(
            _retry_failures(st), solve_pending=bool(plan.get("solve_pending"))
        ),
    )
    try:
        raw = await executor._chat(
            ctx,
            [{"role": "user", "content": decision_prompt}],
            temperature=_RETRY_TEMPERATURE,
            max_tokens=700,
            thinking=False,
            scene="socratic_ta_decision",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("teaching_agent.two_call_decision_failed", error=str(exc)[:200])
        raw = None

    data: dict | None = None
    if isinstance(raw, str) and raw.strip():
        raw_text = raw.strip()
        for variant in (raw_text, contracts._repair_latex_json(raw_text)):
            try:
                data = g4long.parse_json_object(variant)
                break
            except ValueError:
                start, end = variant.find("{"), variant.rfind("}")
                if 0 <= start < end:
                    try:
                        data = g4long.parse_json_object(variant[start : end + 1])
                        break
                    except ValueError:
                        data = None
    if isinstance(data, dict):
        data["reply_md"] = reply_text
        candidate = contracts.parse_turn_output(json.dumps(data, ensure_ascii=False))
        if candidate is not None:
            candidate, reason = contracts.validate_turn_output(candidate, ALLOWED_FORMS)
            if candidate is not None:
                return candidate
            logger.info("teaching_agent.two_call_decision_rejected", reason=reason)
            for key in ("interaction", "knowledge_request", "figure_request", "finish_proposal"):
                data.pop(key, None)
            candidate = contracts.parse_turn_output(json.dumps(data, ensure_ascii=False))
            if candidate is not None:
                candidate, _ = contracts.validate_turn_output(candidate, ALLOWED_FORMS)
                if candidate is not None:
                    return candidate
    return contracts.TurnOutput(
        reply_md=reply_text[:1600],
        assessment=contracts.Assessment(status="attempt", observed="decision_fallback"),
    )


async def _recover_structured_output(
    executor: Any,
    ctx: Any,
    *,
    st: dict,
    plan: dict,
    natural_reply: str,
    student_message: str,
) -> contracts.TurnOutput | None:
    """主模型只给自然语言时，用独立决策模型恢复结构化字段。

    这是模型判断，不是关键词匹配：决策器看题目/焦点/里程碑/学生发言/导师刚回复，
    自主决定 assessment / interaction / knowledge_request / figure_request。
    自然语言正文保持主模型原文，决策器只补结构化动作。
    """
    prompt = prompts.DECISION_PROMPT.format(
        context=json.dumps(_decision_context(st, plan), ensure_ascii=False),
        student=student_message[:1200],
        reply=natural_reply[:1800],
        forms=", ".join(sorted(ALLOWED_FORMS)),
        retry_failures=_retry_failures(st),
        retry_hint=_retry_directive(
            _retry_failures(st), solve_pending=bool(plan.get("solve_pending"))
        ),
    )
    try:
        raw = await executor._chat(
            ctx,
            [{"role": "user", "content": prompt}],
            temperature=_RETRY_TEMPERATURE,
            max_tokens=900,
            thinking=False,
            scene="socratic_ta_decision",
        )
    except Exception as exc:  # noqa: BLE001 - 决策恢复失败保留自然语言
        logger.warning("teaching_agent.decision_recovery_failed", error=str(exc)[:200])
        return None
    data = _parse_design_json(raw)
    if not isinstance(data, dict):
        logger.info("teaching_agent.decision_recovery_unparsed")
        return None
    data["reply_md"] = natural_reply
    output = contracts.parse_turn_output(json.dumps(data, ensure_ascii=False))
    if output is None:
        logger.info("teaching_agent.decision_recovery_invalid")
        return None
    output, reason = contracts.validate_turn_output(output, ALLOWED_FORMS)
    if output is None:
        logger.info("teaching_agent.decision_recovery_rejected", reason=reason)
        return None
    logger.info(
        "teaching_agent.decision_recovered",
        status=_text(output.assessment.status),
        has_interaction=output.interaction is not None,
        has_knowledge=bool(output.knowledge_request),
    )
    return output


async def _generate_turn(
    executor: Any,
    ctx: Any,
    messages: list[dict],
    *,
    st: dict | None = None,
    plan: dict | None = None,
    student_message: str = "",
    thinking: bool = False,
) -> contracts.TurnOutput | None:
    """解析失败重试一次（降温 0.1）；仍失败保留自然语言兜底，不伪造卡片。"""
    if _two_call_enabled() and isinstance(st, dict) and isinstance(plan, dict):
        return await _generate_two_call(
            executor,
            ctx,
            messages,
            st=st,
            plan=plan,
            student_message=student_message,
        )
    output, raw = await _attempt_turn(
        executor, ctx, messages, temperature=_TURN_TEMPERATURE, thinking=thinking
    )
    if output is not None:
        return output
    retry_messages = [
        *messages,
        {
            "role": "user",
            "content": (
                "上一轮输出未通过回合协议校验。请严格输出单个 JSON 对象："
                "reply_md 必填且非空，assessment.status 合法，interaction.form 在目录内，"
                "tool_requests 不超过 2 条。不要输出代码围栏或额外解释。"
            ),
        },
    ]
    retry_output, retry_raw = await _attempt_turn(
        executor, ctx, retry_messages, temperature=_RETRY_TEMPERATURE, thinking=thinking
    )
    if retry_output is not None:
        return retry_output
    # 第一次响应可能是完全可用的自然语言（模型没按 JSON 输出），第二次可能
    # 是坏 JSON。优先保留第一次的真实自然回复，绝不让坏重试覆盖好回答。
    natural = _natural_fallback(raw) or _natural_fallback(retry_raw)
    if natural is None:
        return None
    if isinstance(st, dict) and isinstance(plan, dict):
        recovered = await _recover_structured_output(
            executor,
            ctx,
            st=st,
            plan=plan,
            natural_reply=natural.reply_md,
            student_message=student_message,
        )
        if recovered is not None:
            return recovered
    return natural


async def _run_tools(
    executor: Any,
    session: Any,
    ctx: Any,
    st: dict,
    plan: dict,
    output: contracts.TurnOutput,
) -> tuple[list[dict], list[dict]]:
    """执行最多 2 个工具请求；返回 ``(results, figure_payloads)``。"""
    results: list[dict] = []
    figures: list[dict] = []
    chat_fn = _material_chat(executor, ctx)
    for request in output.tool_requests[:2]:
        try:
            result = await execute_tool(
                request.name,
                request.args,
                ctx=ctx,
                session=session,
                st=st,
                plan=plan,
                chat_fn=chat_fn,
            )
        except Exception as exc:  # noqa: BLE001 - 工具失败必须诚实降级，不中断回合
            logger.warning("teaching_agent.tool_failed", tool=request.name, error=str(exc)[:200])
            result = {
                "ok": False,
                "tool": request.name,
                "result": None,
                "reason": "tool_failed",
            }
        results.append(result)
        st["budget"]["tool_calls"] = int(st["budget"].get("tool_calls") or 0) + 1
        if (
            result.get("ok")
            and result.get("tool") == "make_figure"
            and isinstance(result.get("result"), dict)
        ):
            figures.append(result["result"])
    return results, figures


def _tool_messages(
    messages: list[dict], output: contracts.TurnOutput, results: list[dict]
) -> list[dict]:
    return [
        *messages,
        {
            "role": "assistant",
            "content": json.dumps(_output_payload(output), ensure_ascii=False, default=str),
        },
        {
            "role": "user",
            "content": (
                "工具执行结果（服务端注入，必须诚实使用；失败/unknown 时在 reply_md 中说明降级，"
                "不得伪造成功或引用）：\n" + json.dumps(results, ensure_ascii=False, default=str)
            ),
        },
    ]


def _public_spec(value: Any) -> Any:
    """递归剔除私有判答键与 ``_`` 前缀键，只保留可下发前端的 spec。"""
    if isinstance(value, dict):
        return {
            key: _public_spec(item)
            for key, item in value.items()
            if not str(key).startswith("_") and str(key) not in _PRIVATE_SPEC_KEYS
        }
    if isinstance(value, list):
        return [_public_spec(item) for item in value]
    return value


def _choice_texts(spec: dict) -> list[str]:
    options = spec.get("options")
    if not isinstance(options, list):
        return []
    texts: list[str] = []
    for option in options:
        if isinstance(option, dict):
            text = _text(option.get("text")) or _text(option.get("label"))
            if text:
                texts.append(text)
        elif isinstance(option, str) and option.strip():
            texts.append(option.strip())
    return texts


def _choice_matches_text(spec: dict, message: str) -> bool:
    """学生文本是否精确点中已有选项（用于“已提交但判答 unknown”的场景）。"""
    target = normalize_claim(_text(message))
    if not target:
        return False
    options = spec.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict):
                values = (option.get("id"), option.get("text"), option.get("label"))
            else:
                values = (option,)
            for value in values:
                if _text(value) and normalize_claim(_text(value)) == target:
                    return True
    return False


def _pending_from(interaction: contracts.InteractionProposal, intent: str = "next_step") -> dict:
    form = _text(interaction.form)
    spec = dict(interaction.spec or {})
    public = strip_private(_public_spec(spec))
    private = dict(spec)
    private["interaction_id"] = f"ta_{uuid.uuid4().hex[:12]}"
    return {
        "form": form,
        "prompt": _text(interaction.prompt),
        "spec": public if isinstance(public, dict) else {},
        "allow_text_fallback": bool(interaction.allow_text_fallback),
        "intent": _text(intent) or "next_step",
        "private": private,
    }


def _interaction_card(session: Any, st: dict, pending: dict) -> dict:
    form = _text(pending.get("form"))
    private = pending.get("private") if isinstance(pending.get("private"), dict) else {}
    if form == "choice":
        spec = pending.get("spec") if isinstance(pending.get("spec"), dict) else {}
        return {
            "card_type": "socratic_step_choice",
            "session_id": str(session.id),
            "engine": ENGINE,
            "lead": _text(pending.get("prompt")) or "选一个方向，或直接打字说你的想法",
            "options": _choice_texts(spec),
        }
    return {
        "card_type": "socratic_interaction",
        "session_id": str(session.id),
        "engine": ENGINE,
        "step_no": int((st.get("budget") or {}).get("turns") or 0),
        "interaction_id": _text(private.get("interaction_id")),
        "form": form,
        "prompt_lead": _text(pending.get("prompt")) or "写下你的这一步",
        "spec": pending.get("spec") if isinstance(pending.get("spec"), dict) else {},
        "allow_text_fallback": bool(pending.get("allow_text_fallback", True)),
    }


def _complete_card(session: Any, st: dict, plan: dict, gate: dict, *, reason: str) -> dict:
    disclosed = _text(gate.get("status")) == "revealed"
    allowed = bool(gate.get("allowed"))
    milestones = [
        {
            "id": item.get("id"),
            "label": item.get("label"),
            "status": item.get("status"),
            "assistance": item.get("assistance"),
        }
        for item in (st.get("milestones") or [])
        if isinstance(item, dict)
    ]
    all_independent = bool(milestones) and all(
        _text(item.get("assistance")) in ("independent", "hinted") for item in milestones
    )
    return {
        "card_type": "socratic_complete",
        "session_id": str(session.id),
        "engine": ENGINE,
        "completed": allowed,
        "status": _text(gate.get("status")) or "partial",
        "reason": reason,
        # 完成时展示经过证据核验的最终答案；revealed 也允许展示（但不标掌握）。
        "final_answer": _text(plan.get("final_answer")) if (allowed or disclosed) else "",
        "verified": allowed,
        "outcome": "independent" if all_independent else "guided",
        "difficulty": _text(plan.get("difficulty")),
        "goals": [
            {
                "id": item.get("id"),
                "label": item.get("label"),
                "status": _text(item.get("status")) or "pending",
            }
            for item in milestones
        ],
        "milestones": milestones,
        # 只给公开状态，不带 required_facts 原文（可能是后续答案）。
        "pending_goals": [
            {"id": item["id"], "label": item["label"]}
            for item in milestones
            if item.get("status") != "done" and item.get("assistance") != "revealed"
        ],
    }


async def _submitted_interaction(
    executor: Any,
    ctx: Any,
    plan: dict,
    st: dict,
    message: str,
    tutor_action: str | None,
    tutor_interaction: dict | None,
) -> tuple[dict | None, bool]:
    """解析本轮是否为结构化交互提交；返回 ``(judge_result, submitted)``。"""
    pending = st.get("pending_interaction")
    pending = pending if isinstance(pending, dict) else None
    # 理解检查卡：点选项/打字“懂了/没懂/自己试”是控制信号，不进入数学判答。
    if (
        pending
        and _text(pending.get("intent")) == "understanding_check"
        and _text(pending.get("form")) in {"choice", "binary"}
        and message
    ):
        spec = pending.get("spec") if isinstance(pending.get("spec"), dict) else {}
        options = _choice_texts(spec)
        chosen = message.strip()
        message_norm = normalize_claim(chosen)
        for option in options:
            if normalize_claim(option) == message_norm:
                chosen = option
                break
        return (
            {
                "verdict": "meta",
                "meta": "understanding_check",
                "choice_text": chosen,
                "feedback": "",
                "evidence": [],
                "misconception": None,
                "source": "understanding_check",
            },
            True,
        )
    if _text(tutor_action) == "interact":
        ix = tutor_interaction if isinstance(tutor_interaction, dict) else {}
        form = _text(pending.get("form")) if pending else ""
        form = form or _text(ix.get("form"))
        private = (
            pending.get("private") if pending and isinstance(pending.get("private"), dict) else {}
        )
        pending_ix_id = _text(private.get("interaction_id"))
        submitted_ix_id = _text(ix.get("interaction_id"))
        if pending_ix_id and submitted_ix_id and pending_ix_id != submitted_ix_id:
            # 防伪失败（过期/伪造卡片）→ 按普通文本处理，不误判、不撤销当前卡。
            return None, False
        payload = ix.get("payload") if isinstance(ix.get("payload"), dict) else {}
        if form == "expr_input":
            latex = _text(payload.get("latex"))
            answers = private.get("_answers") if isinstance(private.get("_answers"), dict) else {}
            expected = _text(
                private.get("expected")
                or private.get("answer")
                or private.get("assertion")
                or next((value for value in answers.values() if _text(value)), "")
            )
            if latex and expected:
                judged = None
                # 卡片 expected 可能是整段里程碑断言；同时用短候选（等式右端/根式/
                # 区间）做等价判定，避免学生写出正确答案却被整句前缀判 partial。
                for candidate in [expected, *_fact_candidates(expected)]:
                    try:
                        candidate_judged = await judge_free_text(
                            latex,
                            focus=_text(st.get("focus")),
                            plan=plan,
                            chat_fn=_material_chat(executor, ctx),
                            expected_assertion=candidate,
                        )
                    except Exception:  # noqa: BLE001
                        candidate_judged = None
                    if _text((candidate_judged or {}).get("verdict")) == "valid":
                        judged = candidate_judged
                        break
                    if judged is None:
                        judged = candidate_judged
                judged = judged or {
                    "verdict": "unknown",
                    "feedback": "",
                    "evidence": [],
                    "misconception": None,
                    "via": "expr_input",
                }
                judged["source"] = "interaction"
                return judged, True
            return {
                "verdict": "unknown",
                "feedback": "",
                "evidence": [],
                "misconception": None,
                "via": "expr_input",
                "source": "interaction",
            }, True
        judge_result = judge_interaction(form, private, payload)
        judge_result["source"] = "interaction"
        return judge_result, True
    if pending and _text(pending.get("form")) == "choice" and message:
        private = pending.get("private") if isinstance(pending.get("private"), dict) else {}
        candidate = judge_interaction("choice", private, {"text": message})
        if candidate.get("verdict") != "unknown" or _choice_matches_text(private, message):
            # 精确点中选项时，即使判答器返回 unknown，也已发生“提交”这一事实；
            # 必须允许替换旧卡，否则下一步会变成无卡文本回合。
            candidate["source"] = "interaction"
            return candidate, True
    return None, False


def _apply_finish(
    st: dict,
    message_id: str,
    finish: dict | None,
    final_answer: str = "",
    student_message: str = "",
) -> tuple[dict | None, str]:
    """处理模型 finish 提议；返回 ``(complete_card_gate, 追加文本)``。

    只有 ``state.evaluate_finish`` 允许 complete 才算完成；revealed 只结束会话，
    不等于掌握。
    """
    if not isinstance(finish, dict):
        return None, ""
    status = _text(finish.get("status"))
    if status == "revealed":
        milestone_ids = [
            _text(item.get("id"))
            for item in (st.get("milestones") or [])
            if isinstance(item, dict) and _text(item.get("id"))
        ]
        mark_revealed(st, milestone_ids, message_id)
        st["status"] = "revealed"
        return evaluate_finish(st, final_answer=final_answer, student_message=student_message), ""
    if status == "complete":
        gate = evaluate_finish(st, final_answer=final_answer, student_message=student_message)
        if gate.get("allowed"):
            for milestone in st.get("milestones") or []:
                if isinstance(milestone, dict) and milestone.get("assistance") != "revealed":
                    milestone["status"] = "done"
            st["status"] = "complete"
            return gate, ""
        if _text(gate.get("status")) == "revealed":
            return gate, ""
        return None, _PARTIAL_HINT
    return None, ""


async def _persist_ta(executor: Any, session: Any, ctx: Any, st: dict, plan: dict) -> None:
    payload = persist_payload(st)
    with ctx.db.no_autoflush:
        await executor._write_plan_merge(ctx.db, session.id, payload)
    executor._set_plan_committed(session, {**(session.plan or plan or {}), **payload})
    await ctx.db.commit()


async def _seed_milestones_before_turn(executor: Any, ctx: Any, st: dict, plan: dict) -> None:
    """参考解就绪后、回合前播种一次里程碑。

    首回合不等待后台求解（steps 未就绪直接跳过）；播种失败保持未播种，
    完成闸门会拒绝 ``complete``，绝不伪造可完成状态。
    """
    if int((st.get("budget") or {}).get("turns") or 0) < 1:
        return
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        return
    try:
        seeded = await seed_milestones(st, plan, chat_fn=_material_chat(executor, ctx))
    except Exception as exc:  # noqa: BLE001 - 播种失败不阻塞教学回合
        logger.warning("teaching_agent.seed_milestones_failed", error=str(exc)[:200])
        return
    if seeded:
        logger.info(
            "teaching_agent.milestones_seeded",
            count=len([m for m in (st.get("milestones") or []) if isinstance(m, dict)]),
        )


async def _ensure_profile_text(ctx: Any, st: dict) -> str:
    """懒加载真实学情画像（每会话一次，失败静默为空）。

    复用 ``learning_profile`` 聚合服务（mastery/error_records/streak），不新建
    画像内核；没有数据时返回空串，模型按普通题目教学，不伪造学情。
    """
    cached = _text(st.get("learning_profile_text"))
    if cached:
        return cached
    if st.get("learning_profile_loaded"):
        return ""
    try:
        from app.services.learning_profile import get_learning_profile_service  # noqa: PLC0415

        text = await get_learning_profile_service().build_profile_card_text(
            getattr(ctx, "db", None),
            getattr(ctx, "user_id", ""),
            role=_text(getattr(ctx, "user_role", "")) or "student",
        )
    except Exception as exc:  # noqa: BLE001 - 画像失败不阻断教学
        logger.info("teaching_agent.learning_profile_failed", error=str(exc)[:160])
        text = ""
    text = _text(text)
    st["learning_profile_loaded"] = True
    if text:
        st["learning_profile_text"] = text[:2000]
    return text


async def _turn_events(
    executor: Any,
    session: Any,
    ctx: Any,
    st: dict,
    plan: dict,
    *,
    student_message: str,
    message_id: str,
    judge_result: dict | None,
    record_student: bool,
    thinking: bool = False,
) -> AsyncGenerator[dict, None]:
    context_plan = {**(plan or {}), "ta": st}
    # A' 收敛预算：达到全局学生动作上限后，本轮强制收口（不发卡、不再拆新步）。
    budget = st.get("budget") if isinstance(st.get("budget"), dict) else {}
    turns = int(budget.get("turns") or 0)
    turns_limit = int(budget.get("turns_limit") or TURNS_LIMIT)
    if turns >= turns_limit:
        st["force_finish"] = True
    mode_override = _text(st.get("mode_override"))
    side_turn = False
    if mode_override in {"demonstrate", "skip", "reveal"}:
        # 学生明确要求直接算/看答案时，不能被“参考解未就绪只做方向提示”的
        # 教学纪律拖住；本轮允许模型用自己的数学能力完整展开。
        context_plan["solve_pending"] = False
    # 交互提交的判答在生成回复前就有；先记账，保证本轮 prompt/设计器/硬抑制
    # 看到的是包含本轮结果的计数，而不是上一轮计数。
    attempts_recorded = False
    if record_student and isinstance(judge_result, dict):
        verdict = _text(judge_result.get("verdict")).lower()
        if verdict:
            record_step_outcome(st, key=_step_attempt_key(st), verdict=verdict)
            attempts_recorded = True
    if record_student and message_id:
        try:
            recorded = record_message_fact_evidence(st, student_message, message_id)
            if recorded:
                logger.info("teaching_agent.student_facts_recorded", milestones=recorded)
        except Exception as exc:  # noqa: BLE001 - 事实记账失败不阻断教学
            logger.warning("teaching_agent.student_facts_failed", error=str(exc)[:160])
    await _seed_milestones_before_turn(executor, ctx, st, context_plan)
    history: list[dict] = []
    history_meta: dict = {}
    if record_student:
        try:
            from app.config import settings as _history_settings  # noqa: PLC0415

            history, history_meta = await load_conversation_history(
                ctx,
                max_chars=int(
                    getattr(_history_settings, "teaching_agent_context_max_chars", 18_000)
                ),
                max_messages=int(
                    getattr(_history_settings, "teaching_agent_context_max_messages", 32)
                ),
                min_user_messages=int(
                    getattr(_history_settings, "teaching_agent_context_min_user_messages", 8)
                ),
            )
        except Exception as exc:  # noqa: BLE001 - 历史装载失败不能阻断教学
            logger.warning("teaching_agent.history_load_failed", error=str(exc)[:200])
            history, history_meta = [], {"loaded": 0, "reason": "exception"}
        logger.info("teaching_agent.context_history", **history_meta)
    profile_text = await _ensure_profile_text(ctx, st)
    messages = build_messages(
        st,
        context_plan,
        student_message=student_message,
        judge_result=judge_result,
        history=history,
        history_meta=history_meta,
        profile_text=profile_text,
    )
    # 本轮强制指令：预算到顶 / 学生明确要求直接讲解或跳过。
    if st.get("force_finish"):
        messages.append(
            {
                "role": "system",
                "content": (
                    "【预算已到】本轮必须 teaching_action=summarize 或 finish："
                    "用完整解答要点收口，expects_student_action=false，interaction=null，"
                    "不要再拆新的微步骤、不要再提问。"
                ),
            }
        )
    if mode_override == "advance":
        messages.append(
            {
                "role": "system",
                "content": (
                    "【学生已确认理解】直接进入下一个未完成里程碑，或做总结收口；"
                    "禁止重复当前这一步的解释、禁止再发同一张“懂了吗”检查卡。"
                ),
            }
        )
    elif mode_override == "reveal":
        messages.append(
            {
                "role": "system",
                "content": (
                    "【学生明确要求看答案/看解答】本轮必须完整给出解答与最终答案，"
                    "teaching_action=demonstrate 或 finish，expects_student_action=false，interaction=null；"
                    "不要再发卡追问，也不要只给一句提示。即使后台参考解尚未就绪，"
                    "也直接用你自己的数学能力完整推导，不得以“先不展开”拒绝。"
                ),
            }
        )
    elif mode_override in {"demonstrate", "skip"}:
        messages.append(
            {
                "role": "system",
                "content": (
                    "【学生已明确要求直接讲解/跳过当前计算】本轮必须 teaching_action=demonstrate："
                    "完整示范当前步骤（含关键中间结果），expects_student_action=false，interaction=null；"
                    "不要重复问同一步，不要把计算再变成卡片。即使后台参考解尚未就绪，"
                    "也直接用你自己的数学能力把当前步算出来，不得以“先看你能写到哪一步”拖延。"
                ),
            }
        )
    elif mode_override in {"hint", "help"}:
        messages.append(
            {
                "role": "system",
                "content": (
                    "【学生求助】本轮先给关键提示或局部示例，再问一个更小的问题；"
                    "teaching_action=hint。不要连续追问，不要一次抛两个任务。"
                ),
            }
        )
    if mode_override in {"demonstrate", "skip"}:
        # 系统指令之外再补一条学生口吻的明确要求：实测小模型会无视 system
        # 里的“必须示范”，仍然回复“先看你能写到哪一步”。
        messages.append(
            {
                "role": "user",
                "content": (
                    "请直接给出这一步的完整计算过程和结果，不要再让我写，"
                    "也不要说“先看你能写到哪一步”。"
                ),
            }
        )
    elif mode_override == "reveal":
        messages.append(
            {
                "role": "user",
                "content": "请直接给出完整解答和最终答案，不要再提问或发卡。",
            }
        )
    output = await _generate_turn(
        executor,
        ctx,
        messages,
        st=st,
        plan=context_plan,
        student_message=student_message,
        thinking=thinking,
    )

    figures: list[dict] = []
    if output is not None and output.tool_requests:
        results, figures = await _run_tools(executor, session, ctx, st, context_plan, output)
        output = await _generate_turn(
            executor,
            ctx,
            _tool_messages(messages, output, results),
            st=st,
            plan=context_plan,
            student_message=student_message,
            thinking=thinking,
        )

    # 服务端硬门控：教学动作决定卡片用途；示范/总结后只允许理解检查卡，
    # 不再允许“刚讲完又出计算卡”，但也不再粗暴清空所有卡。
    if output is not None:
        if st.get("force_finish"):
            output.teaching_action = (
                "finish" if _text(output.teaching_action) == "finish" else "summarize"
            )
            output.card_intent = "none"
            output.expects_student_action = False
            output.interaction = None
            st["pending_interaction"] = None
        else:
            side_turn = _text(output.assessment.status) in {
                "question",
                "off_topic",
            } and not _interaction_usable(output.interaction)
            if side_turn:
                # 概念提问/闲聊：可以用知识卡回答，但不强行塞计算卡/理解检查卡；
                # 原来待作答的卡保留（学生答完问题还能回到原卡继续）。
                output.card_intent = "none"
                output.expects_student_action = False
                output.interaction = None
            if mode_override == "advance":
                open_milestones = [
                    item
                    for item in (st.get("milestones") or [])
                    if isinstance(item, dict)
                    and _text(item.get("status")) != "done"
                    and _text(item.get("assistance")) != "revealed"
                ]
                if open_milestones:
                    output.teaching_action = "ask"
                    output.card_intent = "next_step"
                    output.expects_student_action = True
                    st["pending_interaction"] = None
                else:
                    output.teaching_action = "summarize"
                    output.card_intent = "none"
                    output.expects_student_action = False
                    output.interaction = None
                    st["pending_interaction"] = None
            elif mode_override in {"demonstrate", "skip", "reveal"} or (
                _retry_failures(st) >= RETRY_DEMO_AT
            ):
                output.teaching_action = "demonstrate"
            action = _text(output.teaching_action)
            if (
                action in {"demonstrate", "summarize"}
                and mode_override != "advance"
                and not side_turn
            ):
                if not _looks_like_demonstration(output.reply_md):
                    # 纯拒绝/纯过渡（“先不展开完整结论…”）不配检查卡，避免空转。
                    output.card_intent = "none"
                    output.expects_student_action = False
                    output.interaction = None
                    st["pending_interaction"] = None
                else:
                    output.card_intent = "understanding_check"
                    output.expects_student_action = True
                    st["pending_interaction"] = None
                    if not (
                        _interaction_usable(output.interaction)
                        and _text(output.interaction.form) in {"binary", "choice"}
                    ):
                        output.interaction = _understanding_interaction(st)
            elif action == "finish" and not side_turn:
                if _text(output.card_intent) != "understanding_check":
                    output.card_intent = "none"
                    output.expects_student_action = False
                    output.interaction = None
                    st["pending_interaction"] = None
                else:
                    output.expects_student_action = True
                    st["pending_interaction"] = None
                    if not (
                        _interaction_usable(output.interaction)
                        and _text(output.interaction.form) in {"binary", "choice"}
                    ):
                        output.interaction = _understanding_interaction(st)
            if action == "demonstrate":
                # 示范即“导师讲授”，但只记回复里真实写出的 fact；不冒充学生独立证据。
                _record_demonstration_taught(st, message_id, output.reply_md)

    if output is None:
        reply = prompts.FALLBACK_TEXT
        st["budget"]["turns"] = int(st["budget"].get("turns") or 0) + 1
        # 预算到顶/学生要求跳过时不再兜底塞卡，避免“讲解回合又变成追问”。
        allow_card = not st.get("force_finish") and mode_override not in {
            "demonstrate",
            "skip",
            "reveal",
        }
        fallback_output = contracts.TurnOutput(
            reply_md=reply,
            assessment=contracts.Assessment(status="attempt", observed="fallback"),
            teaching_action="ask" if allow_card else "summarize",
            expects_student_action=allow_card,
        )
        if allow_card:
            fallback_output = await _design_interaction(
                executor,
                ctx,
                fallback_output,
                st,
                context_plan,
                student_message if record_student else "",
                allow_replace=_should_replace_pending(
                    st, judge_result, fallback_output, record_student=record_student
                ),
            )
        # 模型整体不可用（如 provider 402）时设计器也会失败；此时仍要保留一个
        # 可作答入口，否则学生只能看到“再写具体一点吗？”而没有输入组件。
        if (
            allow_card
            and fallback_output.interaction is None
            and record_student
            and _retry_failures(st) < RETRY_DEMO_AT
        ):
            fallback_interaction = _fallback_interaction(fallback_output, st)
            if fallback_interaction is not None:
                fallback_output.interaction = fallback_interaction
                logger.warning(
                    "teaching_agent.interaction_fallback",
                    form="expr_input",
                    prompt=_text(fallback_interaction.prompt)[:120],
                    source="turn_unavailable",
                )
        fallback_card: dict | None = None
        if fallback_output.interaction is not None:
            pending = _pending_from(fallback_output.interaction, fallback_output.card_intent)
            st["pending_interaction"] = pending
            st["last_interaction"] = {
                "form": _text(pending.get("form")),
                "prompt": _text(pending.get("prompt"))[:300],
                "step_no": int((st.get("budget") or {}).get("turns") or 0),
            }
            fallback_card = _interaction_card(session, st, pending)
        append_turn_summary(
            st,
            student=student_message if record_student else "",
            tutor=reply,
        )
        st.pop("mode_override", None)
        await _persist_ta(executor, session, ctx, st, plan)
        yield _token(reply)
        if fallback_card is not None:
            yield _card(fallback_card)
        return

    previous_pending = st.get("pending_interaction")
    output = await _design_interaction(
        executor,
        ctx,
        output,
        st,
        context_plan,
        student_message if record_student else "",
        allow_replace=_should_replace_pending(
            st, judge_result, output, record_student=record_student
        ),
    )
    # free_text 不是卡片；assemble/cloze 缺 spec 也不可用。设计器失败时这些
    # 半成品会残留成 output.interaction，让后续兜底误以为“已有卡”。先归一为 None。
    if output.interaction is not None and not _interaction_usable(output.interaction):
        output.interaction = None
    card_enabled = _text(getattr(output, "card_intent", "next_step")) != "none" and getattr(
        output, "expects_student_action", True
    )
    if not card_enabled:
        output.interaction = None
        if not side_turn:
            st["pending_interaction"] = None
    # 设计器失败/返回不可用 JSON 时，正常回复路径也必须留下可作答入口；
    # 否则学生只能看到一段文字（实测点选卡提交后下一回合直接无卡）。
    finish_status = _text((output.finish_proposal or {}).get("status")).lower()
    if (
        card_enabled
        and output.interaction is None
        and not isinstance(st.get("pending_interaction"), dict)
        and _text(st.get("status")) not in {"complete", "revealed"}
        and finish_status not in {"complete", "revealed"}
        and (record_student or int((st.get("budget") or {}).get("turns") or 0) == 0)
    ):
        fallback_interaction = _fallback_interaction(output, st)
        if fallback_interaction is not None:
            output.interaction = fallback_interaction
            logger.warning(
                "teaching_agent.interaction_fallback",
                form="expr_input",
                prompt=_text(fallback_interaction.prompt)[:120],
                source="design_unavailable",
            )
    # 设计器失败且没有可生成的新卡时，恢复学生原来待作答的卡，不能把
    # “提问/插话”变成“卡消失”。已完成/已揭示时按收口语义清空，不恢复。
    if (
        card_enabled
        and output.interaction is None
        and isinstance(previous_pending, dict)
        and not isinstance(st.get("pending_interaction"), dict)
        and _text(st.get("status")) not in {"complete", "revealed"}
        and finish_status not in {"complete", "revealed"}
    ):
        st["pending_interaction"] = previous_pending

    # 连续失败 3 次后不再“只发卡不示范”；但学生仍需一个可作答入口。
    # 旧逻辑在这里把卡直接清空，实测造成“导师问‘写出来’但页面无卡”。
    # 现在保留设计器/兜底卡，由 retry_directive 约束导师先示范/升级提示。

    # 服务端判答：
    # - 交互提交已由 judge_interaction 判定；
    # - 自由文本只在模型评估包含事实结论（kind=fact）时才做事实判答；
    # - 纯策略（如“先展开 sin2x”）绝不能按当前焦点的事实标准判错——模型认可
    #   该策略即记为 valid strategy 证据，避免复刻 V4“合法路线被判错”的缺陷。
    effective_judge = judge_result
    if (
        effective_judge is None
        and record_student
        and student_message
        and _text(output.assessment.status) == "attempt"
    ):
        if _has_fact_claim(output):
            try:
                effective_judge = await judge_free_text(
                    student_message,
                    focus=_text(st.get("focus")),
                    plan=context_plan,
                    chat_fn=_material_chat(executor, ctx),
                )
            except Exception as exc:  # noqa: BLE001 - 判答失败不得中断回合
                logger.warning("teaching_agent.free_text_judge_failed", error=str(exc)[:200])
                effective_judge = None
        elif _has_evidence_claim(output):
            effective_judge = {
                "verdict": "valid",
                "feedback": "",
                "evidence": [],
                "misconception": None,
                "via": "model_strategy",
                "source": "model",
            }

    # 结构化交互判定为 valid 时，即使主模型本轮没有另写事实 claim，也要把
    # 当前里程碑的第一条必需事实记为 interaction 证据；否则学生通过卡片答对
    # 仍无法完成（旧引擎的“答对不记账”缺陷不能在 TA 复现）。
    if (
        isinstance(effective_judge, dict)
        and _text(effective_judge.get("source")) == "interaction"
        and _text(effective_judge.get("verdict")) == "valid"
        and not effective_judge.get("evidence")
    ):
        try:
            from .disclosure import _focus_milestone  # noqa: PLC0415 - 避免循环导入

            milestone = _focus_milestone(st) or {}
            facts = [_text(fact) for fact in (milestone.get("required_facts") or []) if _text(fact)]
            if facts:
                effective_judge["evidence"] = [
                    {"claim": facts[0], "kind": "fact", "confidence": 0.9}
                ]
                effective_judge["verification"] = "interaction"
        except Exception as exc:  # noqa: BLE001 - 记账失败不得中断回合
            logger.warning("teaching_agent.interaction_evidence_failed", error=str(exc)[:200])

    # 同一微步骤连续失败计数：只驱动提示升级，不改变判答/证据。
    if record_student and isinstance(effective_judge, dict) and not attempts_recorded:
        verdict = _text(effective_judge.get("verdict")).lower()
        if verdict:
            attempts = record_step_outcome(
                st,
                key=_step_attempt_key(st),
                verdict=verdict,
            )
            logger.info(
                "teaching_agent.step_attempts",
                verdict=verdict,
                failures=attempts.get("failures"),
                key=attempts.get("key", "")[:100],
            )

    try:
        apply_assessment(
            st,
            message_id=message_id,
            assessment=output,
            judge_result=effective_judge,
        )
    except Exception as exc:  # noqa: BLE001 - 证据写回失败不伪造成功
        logger.warning("teaching_agent.apply_assessment_failed", error=str(exc)[:200])

    # 学生原话反向核验里程碑：决策模型只给摘要/判答失败时，仍能记录真实事实。
    if record_student and student_message and _looks_like_math_answer(student_message):
        verified = await _verify_student_evidence(executor, ctx, st, context_plan, student_message)
        if verified is not None:
            for item in verified.get("evidence") or []:
                try:
                    add_evidence(
                        st,
                        message_id=message_id,
                        milestone_id=item.get("milestone_id"),
                        claim=item.get("claim") or "",
                        kind="fact",
                        status="valid",
                        verification="milestone_check",
                        assistance="independent",
                    )
                except (TypeError, ValueError):
                    continue

    # 证据驱动的里程碑状态：只由服务端复核，不依赖模型自述。
    for milestone in st.get("milestones") or []:
        if not isinstance(milestone, dict):
            continue
        if _text(milestone.get("status")) != "done" and milestone_ready(st, milestone):
            milestone["status"] = "done"

    if _text(output.focus):
        st["focus"] = _text(output.focus)
    elif not _text(st.get("focus")):
        next_open = next(
            (
                item
                for item in (st.get("milestones") or [])
                if isinstance(item, dict) and _text(item.get("status")) != "done"
            ),
            None,
        )
        if isinstance(next_open, dict):
            st["focus"] = _text(next_open.get("label"))
    if _text(output.active_method):
        st["active_method"] = _text(output.active_method)

    # 学生本轮只是要求“直接算/跳过/看答案”时，不能把模型顺手给的
    # finish_proposal=revealed 当成“学生已看完解答”结束整段引导——那会把
    # 一次跳过计算误判成 guided_completed。示范回合只讲当前步，不落终态。
    if (
        mode_override in {"demonstrate", "hint"}
        and isinstance(output.finish_proposal, dict)
        and _text(output.finish_proposal.get("status")) == "revealed"
    ):
        # 只拦“跳过计算却顺手 revealed 收口”；complete 仍交给证据闸门复核
        # （“我懂了”但没证据时，必须显示“还差……”而不是直接结束）。
        logger.info(
            "teaching_agent.finish_suppressed",
            mode=mode_override,
            status=_text(output.finish_proposal.get("status")),
        )
        output.finish_proposal = None

    # finish 先处理：学生明确查看解答（revealed）时，后续披露守卫不应再拦截终答；
    # 完成提议被闸门拒绝时把“还差……”拼进同一条回复。
    final_answer = _text(context_plan.get("final_answer"))
    finish_gate, finish_text = _apply_finish(
        st,
        message_id,
        output.finish_proposal,
        final_answer=final_answer,
        student_message=student_message,
    )
    if finish_gate is None:
        evidence_gate = evaluate_finish(
            st, final_answer=final_answer, student_message=student_message
        )
        if evidence_gate.get("allowed"):
            for milestone in st.get("milestones") or []:
                if isinstance(milestone, dict) and milestone.get("assistance") != "revealed":
                    milestone["status"] = "done"
            st["status"] = "complete"
            finish_gate = evidence_gate
    completed_now = bool(finish_gate and finish_gate.get("allowed"))
    reply, _blocked = guard_visible_text(output.reply_md, st=st, plan=context_plan)
    # TIR/工具内部代码块不得出现在学生可见回复里（实测模型会贴 import sympy）。
    reply = re.sub(r"```(?:python|py|javascript|js)?[\s\S]*?```", "", reply).strip()
    if not reply:
        reply = "这一步我直接给关键结果，我们继续下一步。"
    if mode_override in {"demonstrate", "skip"}:
        # 模型拒绝展开时，用当前参考步骤补上完整结果（学生已明确要求直接算）。
        demo = _demonstration_text(st, context_plan)
        if demo:
            if re.search(r"先不展开|先看你能写到哪|你先写|你先试|不展开完整", reply):
                reply = "好，我把这一步完整算给你看。"
            if normalize_claim(demo) not in normalize_claim(reply):
                reply = f"{reply.rstrip()}\n\n这一步的完整结果：\n{demo}".strip()
        _record_demonstration_taught(st, message_id, reply)
    if (
        mode_override in {"demonstrate", "skip", "reveal"}
        and _text(context_plan.get("reference_status")) != "matched"
    ):
        # 未命中本地题库时，AI 推导未经独立验证；不伪装成“标准答案”。
        caveat = "（本题未命中本地题库，以上为 AI 推导，未经独立校验，请自行核对。）"
        if caveat not in reply:
            reply = f"{reply.rstrip()}\n\n{caveat}"
    if completed_now:
        reply = "本题的关键结论都已由你独立写出，本次引导完成。"
    if finish_text:
        reply = f"{reply.rstrip()}\n\n{finish_text}" if reply.strip() else finish_text

    # 概念提问/闲聊不算“学生教学动作”，不消耗 8 次引导预算。
    if _text(output.assessment.status) not in {"question", "off_topic"}:
        st["budget"]["turns"] = int(st["budget"].get("turns") or 0) + 1
    append_turn_summary(st, student=student_message if record_student else "", tutor=reply)

    # 交互卡：只有模型明确请求时才发；choice 单独用 socratic_step_choice。
    # free_text 不发卡——聊天主输入框就是该形式，卡会造成“卡还在但已用主输入作答”的陈旧态。
    # 失败兜底：AI 设计器没产出卡、但导师明确在问下一步时，发一张通用式子输入卡，
    # 保证学生不会只看到文字问题而无处作答。它不是教学内容生成，题面仍来自导师回复。
    if (
        card_enabled
        and output.interaction is None
        and record_student
        and not completed_now
        and _retry_failures(st) < RETRY_DEMO_AT
    ):
        pending_now = st.get("pending_interaction")
        can_replace = (
            not isinstance(pending_now, dict) or _text(output.assessment.status) == "attempt"
        )
        if can_replace:
            fallback_interaction = _fallback_interaction(output, st)
            if fallback_interaction is not None:
                output.interaction = fallback_interaction
                logger.warning(
                    "teaching_agent.interaction_fallback",
                    form="expr_input",
                    prompt=_text(fallback_interaction.prompt)[:120],
                )
    interaction = output.interaction
    if completed_now:
        st["pending_interaction"] = None
        interaction = None
    if interaction is not None and _text(interaction.form) == "free_text":
        st["pending_interaction"] = None
        interaction = None
    pending_card: dict | None = None
    if interaction is not None:
        pending = _pending_from(interaction, output.card_intent)
        st["pending_interaction"] = pending
        st["last_interaction"] = {
            "form": _text(pending.get("form")),
            "prompt": _text(pending.get("prompt"))[:300],
            "step_no": int((st.get("budget") or {}).get("turns") or 0),
        }
        pending_card = _interaction_card(session, st, pending)
    else:
        submitted = _text((effective_judge or {}).get("source")) == "interaction"
        if submitted or _text(output.assessment.status) == "attempt":
            st["pending_interaction"] = None

    complete_card: dict | None = None
    if finish_gate is not None:
        complete_card = _complete_card(
            session,
            st,
            context_plan,
            finish_gate,
            reason=_text((output.finish_proposal or {}).get("reason")) or "gate",
        )
        if finish_gate.get("allowed") or _text(finish_gate.get("status")) == "revealed":
            # revealed 也是真实收口（学生看过答案），必须落终态，
            # 否则 TutorSession 永远 active，旅程无法进入课堂。
            if hasattr(session, "status"):
                session.status = "completed" if finish_gate.get("allowed") else "revealed"
            if hasattr(session, "completed_at"):
                from datetime import UTC, datetime

                session.completed_at = datetime.now(UTC)

    # 先持久化再下发：客户端流式中途断连时，本轮证据/预算/待作答卡/图形标记仍可恢复。
    st.pop("mode_override", None)
    await _persist_ta(executor, session, ctx, st, plan)
    yield _token(reply)

    # 图形：只由模型通过 figure_request / make_figure 工具决定，服务端不再按
    # 题型写死“周期就发单位圆”这类规则；知识卡内部图由知识卡构建器负责。
    figure_request = output.figure_request
    if isinstance(figure_request, dict) and figure_request:
        args = {
            "type": figure_request.get("type"),
            "params": (
                figure_request.get("params")
                if isinstance(figure_request.get("params"), dict)
                else {}
            ),
            "caption": _text(figure_request.get("caption")),
        }
        try:
            figure_result = await execute_tool(
                "make_figure",
                args,
                ctx=ctx,
                session=session,
                st=st,
                plan=context_plan,
                chat_fn=_material_chat(executor, ctx),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("teaching_agent.figure_request_failed", error=str(exc)[:200])
            figure_result = {"ok": False}
        if figure_result.get("ok") and isinstance(figure_result.get("result"), dict):
            figures.append(figure_result["result"])
    # 知识卡优先构建：若知识卡内含动态图，则不再单独下发同类型 figure，
    # 让学生看到“知识链 + 图形 + 讲解”在同一张卡里，而不是两张重复卡。
    knowledge_card: dict | None = None
    # 正常路径完全信任模型的结构化 knowledge_request；只有“主模型 JSON 失败且
    # 独立决策器也失败”时，才用自然语言意图做最后兜底，避免关键词覆盖模型判断。
    if (
        not output.knowledge_request
        and _text(output.assessment.observed) == "natural_language_fallback"
    ):
        _infer_knowledge_request(output, student_message, st)
    if not output.knowledge_request:
        concept_request = _concept_knowledge_request(output, student_message)
        if concept_request is not None:
            output.knowledge_request = concept_request
            logger.info(
                "teaching_agent.knowledge_request_concept",
                query=_text(concept_request.get("query"))[:80],
            )
    auto_knowledge = False
    if not output.knowledge_request:
        auto_request = _auto_knowledge_request(st, record_student)
        if auto_request is not None:
            output.knowledge_request = auto_request
            auto_knowledge = True
    knowledge_request = output.knowledge_request
    if (
        isinstance(knowledge_request, dict)
        and knowledge_request
        and _should_emit_knowledge(
            output, student_message, record_student, st, allow_auto=auto_knowledge
        )
    ):
        try:
            card = await build_knowledge_card(
                ctx, st, knowledge_request, _material_chat(executor, ctx)
            )
        except Exception as exc:  # noqa: BLE001 - 无内容就不发卡，绝不发明引用
            logger.warning("teaching_agent.knowledge_card_failed", error=str(exc)[:200])
            card = None
        if isinstance(card, dict) and _text(card.get("body_md")):
            problem = st.get("problem") if isinstance(st.get("problem"), dict) else {}
            if auto_knowledge and not _knowledge_relevant_to_problem(
                card, _text(problem.get("text"))
            ):
                logger.info(
                    "teaching_agent.knowledge_auto_irrelevant",
                    query=_text(knowledge_request.get("query"))[:120],
                )
                card = None
            if isinstance(card, dict):
                card.setdefault("card_type", "socratic_knowledge")
                card["auto"] = bool(auto_knowledge)
                card["session_id"] = str(session.id)
                st["budget"]["knowledge_cards"] = int(st["budget"].get("knowledge_cards") or 0) + 1
                knowledge_card = card

    knowledge_figure_types = set()
    if knowledge_card is not None:
        for block in knowledge_card.get("blocks") or []:
            if not isinstance(block, dict) or not isinstance(block.get("figure"), dict):
                continue
            kind = _text((block["figure"].get("figure_params") or {}).get("type"))
            if kind:
                knowledge_figure_types.add(kind)

    for figure in figures:
        if knowledge_figure_types and _figure_kind(figure) in knowledge_figure_types:
            continue
        yield {"type": "figure", "data": figure}

    if knowledge_card is not None:
        yield _card(knowledge_card)

    if pending_card is not None:
        yield _card(pending_card)
    if complete_card is not None:
        yield _card(complete_card)


async def enter_guided(
    executor: Any, session: Any, ctx: Any, meta: dict
) -> AsyncGenerator[dict, None]:
    """TA 新会话的第一个教学回合：直接进入数学，不复述、不圈画、不默认选择题。"""
    plan = getattr(session, "plan", None) or {}
    st = load_state(plan)
    if not _text((st.get("problem") or {}).get("text")):
        st = new_state(_text(getattr(session, "question_text", "")))

    # 首回合短暂等待参考解：避免在 solve_pending 状态下先做深层微分解。
    # 超时则如实显示 solving，并让 prompt 限制只做题意/方向；绝不伪造步骤。
    if plan.get("solve_pending") and callable(getattr(executor, "_await_solve_ready", None)):
        yield {
            "type": "status",
            "data": {
                "stage": "solving",
                "text": "老师也在做自己的解法，先确认参考步骤，马上回来…",
            },
        }
        try:
            from app.config import settings as _settings  # noqa: PLC0415

            wait_s = float(getattr(_settings, "teaching_agent_first_turn_solve_wait_s", 6.0) or 6.0)
            ready = await executor._await_solve_ready(session, ctx, timeout_s=max(1.0, wait_s))
        except Exception as exc:  # noqa: BLE001 - 等待失败不阻断首回合
            logger.warning("teaching_agent.first_solve_wait_failed", error=str(exc)[:160])
            ready = False
        plan = getattr(session, "plan", None) or plan
        st = load_state(plan)
        if not _text((st.get("problem") or {}).get("text")):
            st = new_state(_text(getattr(session, "question_text", "")))
        logger.info(
            "teaching_agent.first_solve_wait",
            ready=bool(ready),
            solve_pending=bool(plan.get("solve_pending")),
            steps=len(plan.get("steps") or []),
        )
        if isinstance(meta, dict):
            meta["solve_pending"] = bool(plan.get("solve_pending"))

    async for event in _turn_events(
        executor,
        session,
        ctx,
        st,
        plan,
        student_message="（新会话开始：请直接开始引导这道题，不要复述题目，也不要圈画。）",
        message_id=f"enter-{getattr(session, 'id', '')}",
        judge_result=None,
        record_student=False,
        thinking=bool((meta or {}).get("thinking", False)),
    ):
        yield event
    meta.update(
        {
            "engine": ENGINE,
            "session_id": str(getattr(session, "id", "")),
            "turn": int((st.get("budget") or {}).get("turns") or 0),
        }
    )


async def handle_message(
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
    """学生消息统一入口（作答 / 提问 / 插话 / 交互提交都走这里）。"""
    plan = getattr(session, "plan", None) or {}
    st = load_state(plan)
    if not _text((st.get("problem") or {}).get("text")):
        st = new_state(_text(getattr(session, "question_text", "")))
    # 前端结构化求助信号（“我没思路/来点提示/直接看答案/跳过”）不是普通文本：
    # 本轮切换教学模式，服务端强约束不发卡/只给提示。
    action = _text(tutor_action)
    if action == "answer":
        st["mode_override"] = "reveal"
    elif action == "skip":
        st["mode_override"] = "demonstrate"
    elif action in {"hint", "help"}:
        st["mode_override"] = "hint"
    elif len(_text(message)) <= 40:
        # 自由文本与结构化 tutor_action 等价处理；长消息（学生在写推导）不触发。
        if re.search(r"直接看答案|看答案|看解答|给答案", _text(message)):
            st["mode_override"] = "reveal"
        elif re.search(
            r"直接算|帮我算|算出来|跳过|直接告诉|我懂了|不用算|你来算|直接讲解|讲给我",
            _text(message),
        ):
            st["mode_override"] = "demonstrate"

    message_text = _text(message) or _text(attachment_text)
    # 理解检查卡点选后前端会把选项文本作为普通消息发来；即使 pending.intent
    # 在旧会话/旧卡上缺失，也要按文本识别控制信号，避免“再讲一遍”被当成数学作答。
    meta_control = ""
    if len(message_text) <= 16:
        if re.search(r"再讲|没懂|不懂|不明白|没理解", message_text):
            meta_control = "demonstrate"
        elif re.search(r"自己试|我来|练一道|练习", message_text):
            meta_control = "ask"
        elif re.search(r"懂了|明白|继续", message_text):
            pending = st.get("pending_interaction")
            pending = pending if isinstance(pending, dict) else {}
            pending_spec = pending.get("spec") if isinstance(pending.get("spec"), dict) else {}
            if (
                _text(pending.get("intent")) == "understanding_check"
                or _text(pending_spec.get("intent")) == "understanding_check"
            ):
                meta_control = "advance"
    if meta_control:
        st["mode_override"] = meta_control
    message_id = (
        _text(client_msg_id)
        or _text(getattr(ctx, "message_id", ""))
        or f"ta-turn-{int((st.get('budget') or {}).get('turns') or 0) + 1}"
    )

    judge_result, _submitted = await _submitted_interaction(
        executor, ctx, plan, st, message_text, tutor_action, tutor_interaction
    )
    # 理解检查的选择是控制信号：懂了继续；没懂/再讲→示范；自己试→下一步卡。
    if isinstance(judge_result, dict) and judge_result.get("meta") == "understanding_check":
        choice_text = _text(judge_result.get("choice_text")) or message_text
        if re.search(r"没懂|不懂|再讲|不明白|没理解", choice_text):
            st["mode_override"] = "demonstrate"
        elif re.search(r"懂了|明白|继续", choice_text):
            # 学生确认理解：记 taught/done 并强制推进，绝不再对同一里程碑重复检查。
            _acknowledge_milestone(st, st.get("pending_interaction"), message_id)
            st["mode_override"] = "advance"
        elif re.search(r"自己试|我来|试试", choice_text) or re.search(r"练|练习", choice_text):
            st["mode_override"] = "ask"
        judge_result = None
    if meta_control:
        judge_result = None
    if meta_control == "advance":
        _acknowledge_milestone(st, st.get("pending_interaction"), message_id)
        st["mode_override"] = "advance"
    async for event in _turn_events(
        executor,
        session,
        ctx,
        st,
        plan,
        student_message=message_text,
        message_id=message_id,
        judge_result=judge_result,
        record_student=True,
        thinking=bool((meta or {}).get("thinking", False)),
    ):
        yield event
    meta.update(
        {
            "engine": ENGINE,
            "session_id": str(getattr(session, "id", "")),
            "turn": int((st.get("budget") or {}).get("turns") or 0),
        }
    )


__all__ = ["ENGINE", "enter_guided", "handle_message", "initial_plan_payload", "is_ta_session"]
