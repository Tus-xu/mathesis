"""teaching_agent_v1 判答、证据与完成闸门接线（Task 5）。

判答纪律（设计 §5.5）：
- 自由文本先走 ``mathcheck.judge_fastpath``（SymPy 快速通道）；不可判定再让
  ``JUDGE_PROMPT`` 让模型语义判答；仍不确定标 ``unknown``，不猜错因。
- 结构化交互：``choice`` 只按 ``private["correct_ids"]`` 判，绝不使用选项位置；
  其他 form 复用 ``ix_judge.judge``（未知 form / 非法 payload → unknown，不判错）。
- ``apply_assessment`` 只写模型评估中提出的 evidence，状态由服务端判答决定；
  ``milestone done`` 必须由与 ``state.evaluate_finish`` 相同的必需事实规则复核，
  否则降级为 ``open``。``unknown`` 不产生任何负面证据。
"""

from __future__ import annotations

import re
from typing import Any

from .. import ix_judge, mathcheck
from ..guided_v4 import long_output as g4long
from ..parsing import extract_math_expr, extract_unique_math_expr, normalize_for_compare
from . import prompts
from .contracts import Assessment, EvidenceClaim, TurnOutput
from .disclosure import _focus_milestone
from .state import EVIDENCE_KINDS, add_evidence, normalize_claim

_VERDICTS = frozenset({"valid", "partial", "invalid", "unknown"})
_MILESTONE_UPDATE_STATUSES = frozenset({"open", "partial", "done"})
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_FOCUS_SPLIT_RE = re.compile(r"[\s·•|/\\,，。;；:：()（）\[\]【】\-—_]+")
_FOCUS_STOPWORDS = frozenset({"第", "问", "问题", "步骤", "这一", "一步"})

_VERDICT_MAP = {
    "valid": "valid",
    "correct": "valid",
    "partial": "partial",
    "invalid": "invalid",
    "wrong": "invalid",
    "clarification": "unknown",
    "no_score": "unknown",
    "unknown": "unknown",
}

_DEFAULT_FEEDBACK = {
    "valid": "对，这一步成立。",
    "partial": "方向对，但还差关键的一步，继续写完整。",
    "invalid": "这一步还不成立，我们看看具体卡在哪里。",
    "unknown": "",
}


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _unknown_result(feedback: str = "") -> dict:
    return {
        "verdict": "unknown",
        "feedback": feedback,
        "evidence": [],
        "misconception": None,
        "via": "",
    }


def _normalize_verdict(value: Any) -> str:
    return _VERDICT_MAP.get(_text(value).lower(), "unknown")


def _parse_json_loose(raw: str | None) -> dict | None:
    """容错解析 LLM JSON（围栏 / 前后杂文）；失败返回 None。"""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text, _ = g4long.strip_reasoning(raw, None)
    candidates = [match.group(1).strip() for match in _FENCE_RE.finditer(text)]
    candidates.append(text)
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return g4long.parse_json_object(candidate)
        except ValueError:
            pass
        start = candidate.find("{")
        end = candidate.rfind("}")
        if 0 <= start < end:
            try:
                return g4long.parse_json_object(candidate[start : end + 1])
            except ValueError:
                pass
    return None


async def _chat_json(
    chat_fn: Any,
    prompt: str,
    *,
    scene: str,
    temperature: float,
    max_tokens: int = 420,
) -> dict | None:
    """带统一契约的 LLM JSON 调用；异常/超时/空返回/解析失败一律 None。"""
    if not callable(chat_fn):
        return None
    try:
        raw = await chat_fn(
            [{"role": "user", "content": prompt}],
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=False,
            scene=scene,
        )
    except Exception:  # noqa: BLE001 - 判答失败必须可降级
        return None
    return _parse_json_loose(raw)


def _state_from_plan(plan: dict) -> dict | None:
    """兼容整份 plan（含 ``ta``）或直接传入的 TA 状态。"""
    if not isinstance(plan, dict):
        return None
    inner = plan.get("ta")
    if isinstance(inner, dict):
        return inner
    if plan.get("engine") == "teaching_agent_v1" or "milestones" in plan:
        return plan
    return None


def _focus_keywords(focus: str) -> list[str]:
    parts = _FOCUS_SPLIT_RE.split(focus or "")
    return [
        part.strip()
        for part in parts
        if len(part.strip()) >= 2 and part.strip() not in _FOCUS_STOPWORDS
    ]


def _plan_steps(plan: dict) -> list[dict]:
    raw = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(raw, list):
        return []
    return [step for step in raw if isinstance(step, dict) and _text(step.get("assertion"))]


def _resolve_expected_candidates(focus: str, plan: dict) -> list[str]:
    """解析当前焦点对应的期望事实（可多个：里程碑 required_facts / 参考步骤）。"""
    if not isinstance(plan, dict):
        return []
    for key in ("expected_assertion", "expected", "assertion"):
        value = _text(plan.get(key))
        if value:
            return [value]

    steps = _plan_steps(plan)
    state = _state_from_plan(plan)
    if state is not None:
        milestone = _focus_milestone(state)
        if isinstance(milestone, dict):
            facts_raw = milestone.get("required_facts")
            facts = (
                [_text(fact) for fact in facts_raw if _text(fact)]
                if isinstance(facts_raw, list)
                else []
            )
            if facts:
                return facts
            indices_raw = milestone.get("source_step_indices")
            if isinstance(indices_raw, list):
                assertions: list[str] = []
                for value in indices_raw:
                    try:
                        index = int(value)
                    except (TypeError, ValueError):
                        continue
                    if 0 <= index < len(steps):
                        assertion = _text(steps[index].get("assertion"))
                        if assertion:
                            assertions.append(assertion)
                if assertions:
                    return assertions

    current = plan.get("current_step")
    if current is not None:
        try:
            index = int(current)
        except (TypeError, ValueError):
            index = 0
        if 1 <= index <= len(steps):
            return [_text(steps[index - 1].get("assertion"))]

    keywords = _focus_keywords(focus)
    if keywords and steps:
        scored: list[tuple[int, int]] = []
        for index, step in enumerate(steps):
            blob = _text(step.get("assertion")) + " " + _text(step.get("reason"))
            scored.append((sum(1 for keyword in keywords if keyword in blob), index))
        best_score, best_index = max(scored)
        if best_score > 0:
            return [_text(steps[best_index].get("assertion"))]

    if len(steps) == 1:
        return [_text(steps[0].get("assertion"))]
    return []


def _problem_text(plan: dict) -> str:
    if not isinstance(plan, dict):
        return ""
    for container in (plan, _state_from_plan(plan)):
        if not isinstance(container, dict):
            continue
        problem = container.get("problem")
        if isinstance(problem, dict):
            text = _text(problem.get("text"))
            if text:
                return text
    for key in ("problem_text", "question", "question_text"):
        text = _text(plan.get(key))
        if text:
            return text
    return ""


def _fastpath_gate_ok(message: str, expected: str) -> bool:
    """变量集合门（防无关式恰好等价）：快速通道 False 只有过门才可判 invalid。"""
    student_expr = extract_math_expr(message)
    step_expr = extract_unique_math_expr(expected)
    if not student_expr or not step_expr:
        return False
    return bool(mathcheck.variable_gate_ok(student_expr, step_expr))


def _fastpath_evidence(message: str, *, verdict: str) -> list[dict]:
    return [
        {
            "claim": message[:500],
            "kind": "fact",
            "confidence": 0.95 if verdict == "valid" else 0.9,
            "verification": "sympy_checked",
        }
    ]


def _normalize_llm_evidence(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        return []
    evidence: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        claim = _text(item.get("claim"))
        kind = _text(item.get("kind")) or "fact"
        if not claim or kind not in EVIDENCE_KINDS:
            continue
        try:
            confidence = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        evidence.append(
            {
                "claim": claim,
                "kind": kind,
                "confidence": max(0.0, min(1.0, confidence)),
                "verification": "model",
            }
        )
    return evidence


async def judge_free_text(
    message: str,
    *,
    focus: str,
    plan: dict,
    chat_fn: Any = None,
    expected_assertion: str | None = None,
) -> dict:
    """自由文本判答：SymPy 快速通道优先，不可判定走 LLM；不确定返回 unknown。

    返回 ``{"verdict": "valid|partial|invalid|unknown", "feedback": str,
    "evidence": list[dict], "misconception": str | None, "via": str}``。
    """
    text = _text(message)
    focus_text = _text(focus)
    plan_dict = plan if isinstance(plan, dict) else {}
    if expected_assertion is not None and _text(expected_assertion):
        candidates = [_text(expected_assertion)]
    else:
        candidates = _resolve_expected_candidates(focus_text, plan_dict)

    fast_invalid = False
    for expected in candidates:
        try:
            fast = await mathcheck.judge_fastpath(text, expected)
        except Exception:  # noqa: BLE001 - 沙箱异常不得判错
            fast = None
        if fast is True:
            return {
                "verdict": "valid",
                "feedback": _DEFAULT_FEEDBACK["valid"],
                "evidence": _fastpath_evidence(text, verdict="valid"),
                "misconception": None,
                "via": "sympy",
            }
        if fast is False and _fastpath_gate_ok(text, expected):
            fast_invalid = True
    if fast_invalid:
        return {
            "verdict": "invalid",
            "feedback": _DEFAULT_FEEDBACK["invalid"],
            "evidence": _fastpath_evidence(text, verdict="invalid"),
            "misconception": None,
            "via": "sympy",
        }

    expected_text = candidates[0] if candidates else ""
    prompt = prompts.JUDGE_PROMPT.format(
        problem=_problem_text(plan_dict)[:900],
        focus=focus_text,
        expected=expected_text[:500],
        answer=text[:800],
    )
    data = await _chat_json(
        chat_fn,
        prompt,
        scene="socratic_ta_judge",
        temperature=0.2,
        max_tokens=420,
    )
    if not isinstance(data, dict):
        return _unknown_result()

    verdict = _normalize_verdict(data.get("verdict"))
    feedback = _text(data.get("feedback")) or _DEFAULT_FEEDBACK.get(verdict, "")
    misconception = _text(data.get("misconception")) or None
    if verdict == "unknown":
        # 不确定不得产生负面证据（也不保留模型猜的错因）。
        return {
            "verdict": "unknown",
            "feedback": feedback,
            "evidence": [],
            "misconception": None,
            "via": "llm",
        }
    return {
        "verdict": verdict,
        "feedback": feedback,
        "evidence": _normalize_llm_evidence(data.get("evidence")),
        "misconception": misconception,
        "via": "llm",
    }


def _choice_options(spec: dict) -> dict[str, str]:
    """id → 可见文本（options 支持 dict 或纯字符串）。"""
    options = spec.get("options")
    if not isinstance(options, list):
        return {}
    mapping: dict[str, str] = {}
    for option in options:
        if isinstance(option, dict):
            option_id = _text(option.get("id")) or _text(option.get("option_id"))
            if option_id:
                mapping[option_id] = _text(option.get("text")) or option_id
        elif isinstance(option, str) and option.strip():
            mapping[option.strip()] = option.strip()
    return mapping


def _selected_choice_ids(payload: dict, id_to_text: dict[str, str]) -> set[str]:
    raw: Any = None
    for key in ("option_ids", "selected_ids", "selected"):
        if key in payload:
            raw = payload[key]
            break
    if raw is None:
        for key in ("option_id", "selected_id", "choice_id", "choice", "id", "answer"):
            if key in payload:
                raw = payload[key]
                break
    if isinstance(raw, bool):
        return set()
    if isinstance(raw, list):
        return {_text(item) for item in raw if not isinstance(item, bool) and _text(item)}
    if isinstance(raw, int):
        # 选项位置不是 id：按位置判答是旧引擎的缺陷，这里直接拒绝。
        return set()
    if isinstance(raw, str):
        value = raw.strip()
        if not value:
            return set()
        if value in id_to_text:
            return {value}
        normalized = normalize_for_compare(value)
        for option_id, option_text in id_to_text.items():
            if normalized and normalized == normalize_for_compare(option_text):
                return {option_id}
        return {value}
    for key in ("text", "answer_text"):
        value = _text(payload.get(key))
        if not value:
            continue
        normalized = normalize_for_compare(value)
        for option_id, option_text in id_to_text.items():
            if normalized and normalized == normalize_for_compare(option_text):
                return {option_id}
    return set()


def _judge_choice(spec: dict, payload: dict) -> dict:
    id_to_text = _choice_options(spec)
    correct_raw = spec.get("correct_ids")
    if correct_raw is None:
        correct_raw = spec.get("correct_id")
    if isinstance(correct_raw, (str, int)) and not isinstance(correct_raw, bool):
        correct = {_text(correct_raw)}
    elif isinstance(correct_raw, list):
        correct = {_text(item) for item in correct_raw if _text(item)}
    else:
        correct = set()
    correct.discard("")

    selected = _selected_choice_ids(payload, id_to_text)
    if not selected or not correct:
        return _unknown_result("我没看清你的选择，能再说一次吗？")

    known_ids = set(id_to_text)
    if known_ids and any(option_id not in known_ids for option_id in selected):
        return _unknown_result("这个选项不在本次卡片里，能重新选一次吗？")

    if selected == correct:
        verdict = "valid"
    elif selected & correct:
        verdict = "partial"
    else:
        verdict = "invalid"

    evidence: list[dict] = []
    if verdict != "unknown":
        claims = [id_to_text.get(option_id, option_id) for option_id in sorted(selected)]
        evidence = [
            {
                "claim": claim,
                "kind": "fact",
                "confidence": 0.9 if verdict == "valid" else 0.6,
                "verification": "interaction",
            }
            for claim in claims
            if claim
        ]
    return {
        "verdict": verdict,
        "feedback": _DEFAULT_FEEDBACK[verdict],
        "evidence": evidence,
        "misconception": None,
        "via": "ix_choice",
    }


def judge_interaction(form: str, private_spec: dict, payload: dict) -> dict:
    """结构化交互判答。

    - ``choice``：按 ``private_spec["correct_ids"]`` 按 id 判，绝不用选项位置；
    - 其他 form：委托 ``ix_judge.judge``（含 V4 注册表）；
    - 未知 form / 非法 payload → ``unknown``（澄清），不判错。
    """
    form_text = _text(form)
    spec = private_spec if isinstance(private_spec, dict) else {}
    data = payload if isinstance(payload, dict) else None
    if not form_text or data is None:
        return _unknown_result()
    if form_text == "choice":
        return _judge_choice(spec, data)

    try:
        raw = ix_judge.judge(form_text, spec, data)
    except Exception:  # noqa: BLE001 - 判定异常永不白屏/不误判
        return _unknown_result()
    if not isinstance(raw, dict):
        return _unknown_result()

    verdict = _normalize_verdict(raw.get("verdict"))
    feedback = _text(raw.get("feedback_hint")) or _text(raw.get("feedback"))
    misconception = _text(raw.get("misconception")) or None
    if verdict == "unknown":
        return _unknown_result(feedback)
    return {
        "verdict": verdict,
        "feedback": feedback or _DEFAULT_FEEDBACK.get(verdict, ""),
        "evidence": [],
        "misconception": misconception,
        "via": f"ix_{form_text}",
    }


def _coerce_assessment(value: Any) -> tuple[Any, list[dict]]:
    if isinstance(value, TurnOutput):
        return value.assessment, list(value.milestone_updates or [])
    if isinstance(value, Assessment):
        return value, []
    if isinstance(value, dict):
        evidence = [
            EvidenceClaim(
                claim=_text(item.get("claim")),
                kind=_text(item.get("kind")) or "fact",
                confidence=(
                    item.get("confidence")
                    if isinstance(item.get("confidence"), (int, float))
                    else 0.0
                ),
            )
            for item in (value.get("evidence") or [])
            if isinstance(item, dict) and _text(item.get("claim"))
        ]
        assessment = Assessment(
            status=_text(value.get("status")) or "unclear",
            observed=_text(value.get("observed")),
            evidence=evidence,
        )
        updates_raw = value.get("milestone_updates")
        updates = (
            [dict(item) for item in updates_raw if isinstance(item, dict)]
            if isinstance(updates_raw, list)
            else []
        )
        return assessment, updates
    return None, []


def _assessment_claims(assessment: Any) -> list[dict]:
    if assessment is None:
        return []
    raw = getattr(assessment, "evidence", None)
    if not isinstance(raw, list):
        return []
    claims: list[dict] = []
    for item in raw:
        if isinstance(item, EvidenceClaim):
            claim = _text(item.claim)
            kind = _text(item.kind) or "fact"
            confidence = item.confidence
        elif isinstance(item, dict):
            claim = _text(item.get("claim"))
            kind = _text(item.get("kind")) or "fact"
            confidence = item.get("confidence")
        else:
            continue
        if not claim:
            continue
        try:
            confidence_value = max(0.0, min(1.0, float(confidence or 0.0)))
        except (TypeError, ValueError):
            confidence_value = 0.0
        claims.append({"claim": claim, "kind": kind, "confidence": confidence_value})
    return claims


def _judge_evidence_claims(judge_result: dict) -> list[dict]:
    raw = judge_result.get("evidence")
    if not isinstance(raw, list):
        return []
    claims: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        claim = _text(item.get("claim"))
        kind = _text(item.get("kind")) or "fact"
        if not claim:
            continue
        claims.append({"claim": claim, "kind": kind, "confidence": item.get("confidence")})
    return claims


def _resolve_claim_milestone(st: dict, claim: str) -> str | None:
    """事实证据绑定：优先按 required_facts 文本匹配，其次当前焦点里程碑。"""
    normalized = normalize_claim(claim)
    milestones = [item for item in (st.get("milestones") or []) if isinstance(item, dict)]
    if normalized:
        for milestone in milestones:
            facts = milestone.get("required_facts")
            if not isinstance(facts, list):
                continue
            for fact in facts:
                fact_norm = normalize_claim(_text(fact))
                if fact_norm and (
                    fact_norm == normalized or (len(fact_norm) >= 3 and fact_norm in normalized)
                ):
                    return _text(milestone.get("id")) or None
    current = _focus_milestone(st)
    if isinstance(current, dict):
        return _text(current.get("id")) or None
    if len(milestones) == 1:
        return _text(milestones[0].get("id")) or None
    return None


def _milestone_ready(st: dict, milestone: dict) -> bool:
    """与 ``state.evaluate_finish`` 相同的必需事实规则（单里程碑复核）。"""
    milestone_id = _text(milestone.get("id"))
    disclosure = st.get("disclosure")
    disclosure = disclosure if isinstance(disclosure, dict) else {}
    revealed_raw = disclosure.get("revealed_milestones")
    revealed_ids = (
        {_text(item) for item in revealed_raw if _text(item)}
        if isinstance(revealed_raw, list)
        else set()
    )
    if _text(milestone.get("assistance")) == "revealed" or milestone_id in revealed_ids:
        return False

    facts_raw = milestone.get("required_facts")
    facts = (
        [_text(fact) for fact in facts_raw if _text(fact)] if isinstance(facts_raw, list) else []
    )
    if not facts:
        return False

    valid_claims: set[str] = set()
    for evidence in st.get("student_evidence") or []:
        if not isinstance(evidence, dict):
            continue
        if _text(evidence.get("status")) != "valid":
            continue
        if _text(evidence.get("assistance")) == "revealed":
            continue
        normalized = normalize_claim(_text(evidence.get("claim")))
        if normalized:
            valid_claims.add(normalized)
    taught_claims = {
        normalize_claim(_text(item.get("claim")))
        for item in (st.get("taught_claims") or [])
        if isinstance(item, dict) and normalize_claim(_text(item.get("claim")))
    }
    for fact in facts:
        normalized = normalize_claim(fact)
        if normalized and (normalized in valid_claims or normalized in taught_claims):
            continue
        return False
    return True


def _apply_milestone_updates(st: dict, updates: list[dict], summary: dict) -> None:
    by_id = {
        _text(item.get("id")): item
        for item in (st.get("milestones") or [])
        if isinstance(item, dict) and _text(item.get("id"))
    }
    for update in updates:
        if not isinstance(update, dict):
            continue
        milestone_id = _text(update.get("id"))
        requested = _text(update.get("status"))
        if milestone_id not in by_id or requested not in _MILESTONE_UPDATE_STATUSES:
            summary["rejected"].append(
                {"id": milestone_id, "status": requested, "reason": "invalid_update"}
            )
            continue
        milestone = by_id[milestone_id]
        applied = requested
        if requested == "done" and not _milestone_ready(st, milestone):
            applied = "open"
            summary["downgraded"].append(milestone_id)
        milestone["status"] = applied
        summary["milestones_updated"].append(
            {"id": milestone_id, "status": applied, "requested": requested}
        )


def apply_assessment(
    st: dict,
    *,
    message_id: str,
    assessment: Any,
    judge_result: dict | None = None,
) -> dict:
    """把模型评估与服务端判答写入证据/里程碑，返回变更摘要。

    ``assessment`` 可为 ``contracts.TurnOutput``（含 assessment + milestone_updates）
    或单独的 ``contracts.Assessment``。只有 ``verdict in {valid,partial,invalid}``
    且评估状态为 ``attempt``（或结构化交互判答）时才写证据；``unknown`` 不写。
    """
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    message_id = _text(message_id)
    if not message_id:
        raise ValueError("message_id is required")

    judge = judge_result if isinstance(judge_result, dict) else {}
    verdict = _normalize_verdict(judge.get("verdict"))
    assessment_obj, updates = _coerce_assessment(assessment)
    if not updates and isinstance(judge.get("milestone_updates"), list):
        updates = [dict(item) for item in judge["milestone_updates"] if isinstance(item, dict)]

    summary: dict = {
        "verdict": verdict,
        "evidence_added": [],
        "evidence_skipped": 0,
        "milestones_updated": [],
        "downgraded": [],
        "rejected": [],
    }

    assessment_status = _text(getattr(assessment_obj, "status", "")) if assessment_obj else ""
    source = _text(judge.get("source"))
    can_write = verdict in {"valid", "partial", "invalid"} and (
        assessment_status == "attempt" or source == "interaction" or assessment_obj is None
    )

    if can_write:
        claims = _assessment_claims(assessment_obj)
        if not claims and source == "interaction":
            claims = _judge_evidence_claims(judge)
        verification = _text(judge.get("verification")) or (
            "sympy_checked" if _text(judge.get("via")) == "sympy" else "model"
        )
        for claim in claims:
            kind = claim.get("kind") if claim.get("kind") in EVIDENCE_KINDS else "fact"
            milestone_id = _resolve_claim_milestone(st, claim["claim"]) if kind == "fact" else None
            if kind == "fact" and milestone_id is None:
                summary["evidence_skipped"] += 1
                continue
            try:
                record = add_evidence(
                    st,
                    message_id=message_id,
                    milestone_id=milestone_id,
                    claim=claim["claim"],
                    kind=kind,
                    status=verdict,
                    verification=verification,
                    assistance="independent",
                )
            except (TypeError, ValueError):
                summary["evidence_skipped"] += 1
                continue
            summary["evidence_added"].append(record["id"])

    _apply_milestone_updates(st, updates, summary)
    return summary


milestone_ready = _milestone_ready

__all__ = [
    "apply_assessment",
    "judge_free_text",
    "judge_interaction",
    "milestone_ready",
]
