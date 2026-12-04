"""teaching_agent_v1 回合契约（严格解析 + 字段级校验）。

主模型单回合输出 JSON，经 ``parse_turn_output`` 做容错抽取（围栏 / 前后杂文），
再由 ``validate_turn_output`` 做字段级校验（评估状态、交互形式目录、工具上限、
完成提议、里程碑更新结构）。校验只回答“协议是否合法”，不判断教学好坏。

复用 ``guided_v4.long_output`` 的 JSON 解析与 reasoning 剥离纪律。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..guided_v4.long_output import parse_json_object, strip_reasoning
from .state import EVIDENCE_KINDS, normalize_claim

ASSESSMENT_STATUSES = frozenset(
    {"attempt", "question", "help", "off_topic", "new_problem", "unclear"}
)
MILESTONE_UPDATE_STATUSES = frozenset({"open", "done", "partial"})
FINISH_STATUSES = frozenset({"complete", "partial", "revealed"})
MAX_TOOL_REQUESTS = 2

_FENCE_PATTERN = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
# 模型在 JSON 字符串里直接写 LaTeX（\sin、\frac…）时，JSON 会把 \s 当非法转义。
# 严格解析失败后只修这些数学命令，不动真正的 \n / \t / \" 等合法转义。
_LATEX_IN_JSON_RE = re.compile(
    r"\\(?=(?:sin|cos|tan|cot|sec|csc|arcsin|arccos|arctan|frac|dfrac|tfrac|sqrt|"
    r"pi|alpha|beta|gamma|theta|lambda|mu|Delta|delta|neq|ne|leq|le|geq|ge|"
    r"cdot|times|div|pm|mp|infty|mathbb|mathbf|mathrm|text|left|right|"
    r"begin|end|quad|qquad|to|Rightarrow|rightarrow|in|notin|cup|cap|subset|"
    r"forall|exists|sum|prod|int)\b|[()\[\]])"
)


@dataclass
class EvidenceClaim:
    claim: str = ""
    kind: str = "fact"
    confidence: float = 0.0


@dataclass
class Assessment:
    status: str = "unclear"
    observed: str = ""
    evidence: list[EvidenceClaim] = field(default_factory=list)


@dataclass
class InteractionProposal:
    form: str = ""
    prompt: str = ""
    spec: dict = field(default_factory=dict)
    allow_text_fallback: bool = True


@dataclass
class ToolRequest:
    name: str = ""
    args: dict = field(default_factory=dict)


TEACHING_ACTIONS = frozenset({"ask", "hint", "demonstrate", "summarize", "finish"})
CARD_INTENTS = frozenset({"next_step", "understanding_check", "none"})


@dataclass
class TurnOutput:
    reply_md: str = ""
    assessment: Assessment = field(default_factory=Assessment)
    focus: str = ""
    active_method: str = ""
    milestone_updates: list[dict] = field(default_factory=list)
    interaction: InteractionProposal | None = None
    tool_requests: list[ToolRequest] = field(default_factory=list)
    knowledge_request: dict | None = None
    figure_request: dict | None = None
    finish_proposal: dict | None = None
    # 回合契约（A'）：教学动作与卡片用途分开。
    # - ask/hint → next_step（学生做下一步）
    # - demonstrate/summarize → understanding_check（懂了吗/再讲/自己试）
    # - finish → none 或 understanding_check（模型显式要求时才发）
    teaching_action: str = "ask"
    expects_student_action: bool = True
    card_intent: str = "next_step"


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _confidence(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return min(1.0, max(0.0, float(value)))


def _first_balanced_object(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def _repair_latex_json(text: str) -> str:
    return _LATEX_IN_JSON_RE.sub(lambda _m: "\\\\", text)


def _extract_object(raw: str) -> dict | None:
    text, _ = strip_reasoning(raw, None)
    text = text.lstrip("﻿")
    if not text:
        return None
    candidates: list[str] = [match.group(1).strip() for match in _FENCE_PATTERN.finditer(text)]
    candidates.append(text)
    for candidate in candidates:
        if not candidate:
            continue
        for value in (candidate, _repair_latex_json(candidate)):
            try:
                return parse_json_object(value)
            except ValueError:
                pass
            balanced = _first_balanced_object(value)
            if balanced:
                try:
                    return parse_json_object(balanced)
                except ValueError:
                    pass
    return None


def _parse_evidence(raw: Any) -> list[EvidenceClaim]:
    if not isinstance(raw, list):
        return []
    evidence: list[EvidenceClaim] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        claim = _text(item.get("claim"))
        if not claim:
            continue
        evidence.append(
            EvidenceClaim(
                claim=claim,
                kind=_text(item.get("kind")) or "fact",
                confidence=_confidence(item.get("confidence")),
            )
        )
    return evidence


def _parse_assessment(raw: Any) -> Assessment | None:
    if raw is None:
        return Assessment()
    if not isinstance(raw, dict):
        return None
    return Assessment(
        status=_text(raw.get("status")) or "unclear",
        observed=_text(raw.get("observed")),
        evidence=_parse_evidence(raw.get("evidence")),
    )


def _parse_interaction(raw: Any) -> InteractionProposal | None | bool:
    """``False`` 表示结构非法；``None`` 表示没有交互。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        return False
    spec = raw.get("spec")
    if spec is None:
        spec = {}
    if not isinstance(spec, dict):
        return False
    allow = raw.get("allow_text_fallback")
    return InteractionProposal(
        form=_text(raw.get("form")),
        prompt=_text(raw.get("prompt")),
        spec=dict(spec),
        allow_text_fallback=allow if isinstance(allow, bool) else True,
    )


def _parse_tool_requests(raw: Any) -> list[ToolRequest] | None:
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    requests: list[ToolRequest] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        args = item.get("args")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return None
        requests.append(ToolRequest(name=_text(item.get("name")), args=dict(args)))
    return requests


def _parse_milestone_updates(raw: Any) -> list[dict] | None:
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    updates: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        updates.append(dict(item))
    return updates


def _optional_object(raw: Any) -> tuple[dict | None, bool]:
    """返回 ``(对象, 是否合法)``；JSON null 视为缺省。"""
    if raw is None:
        return None, True
    if not isinstance(raw, dict):
        return None, False
    return dict(raw), True


def _build_output(data: dict) -> TurnOutput | None:
    assessment = _parse_assessment(data.get("assessment"))
    if assessment is None:
        return None
    interaction = _parse_interaction(data.get("interaction"))
    if interaction is False:
        return None
    tool_requests = _parse_tool_requests(data.get("tool_requests"))
    if tool_requests is None:
        return None
    milestone_updates = _parse_milestone_updates(data.get("milestone_updates"))
    if milestone_updates is None:
        return None
    knowledge, knowledge_ok = _optional_object(data.get("knowledge_request"))
    if not knowledge_ok:
        return None
    figure, figure_ok = _optional_object(data.get("figure_request"))
    if not figure_ok:
        return None
    finish, finish_ok = _optional_object(data.get("finish_proposal"))
    if not finish_ok:
        return None
    action = _text(data.get("teaching_action")).lower()
    if action not in TEACHING_ACTIONS:
        action = "ask"
    intent = _text(data.get("card_intent")).lower()
    if intent not in CARD_INTENTS:
        # 向后兼容：老输出没有 card_intent 时按动作推断。
        if action in {"demonstrate", "summarize"}:
            intent = "understanding_check"
        elif action == "finish":
            intent = "none"
        else:
            intent = "next_step"
    # 示范/总结回合不允许“下一步计算卡”，只能是理解检查（binary/choice）；
    # 若模型给了计算卡，交给 engine 替换成默认理解卡。
    if action in {"demonstrate", "summarize"} and intent == "next_step":
        intent = "understanding_check"
    expects = data.get("expects_student_action")
    if not isinstance(expects, bool):
        expects = action in {"ask", "hint"} or intent == "understanding_check"
    if intent == "understanding_check":
        # 理解检查卡本身就是一次学生交互（点懂了/没懂），必须可点击。
        expects = True
    if intent == "none":
        interaction = None
    if (
        intent == "understanding_check"
        and interaction is not None
        and _text(interaction.form) not in {"binary", "choice"}
    ):
        interaction = None
    return TurnOutput(
        reply_md=_text(data.get("reply_md")),
        assessment=assessment,
        focus=_text(data.get("focus")),
        active_method=_text(data.get("active_method")),
        milestone_updates=milestone_updates,
        interaction=interaction,
        tool_requests=tool_requests,
        knowledge_request=knowledge,
        figure_request=figure,
        finish_proposal=finish,
        teaching_action=action,
        expects_student_action=expects,
        card_intent=intent,
    )


def parse_turn_output(raw: str) -> TurnOutput | None:
    """容错解析单个回合 JSON；结构性非法返回 ``None``（由引擎降级/重试）。"""
    if not isinstance(raw, str):
        return None
    data = _extract_object(raw)
    if data is None:
        return None
    try:
        return _build_output(data)
    except (TypeError, ValueError):
        return None


def validate_turn_output(
    output: TurnOutput,
    allowed_forms: frozenset[str],
) -> tuple[TurnOutput | None, str | None]:
    """字段级校验；返回 ``(合法输出, None)`` 或 ``(None, 原因)``。"""
    if not isinstance(output, TurnOutput):
        return None, "missing_turn_output"

    reply = _text(output.reply_md)
    if not reply:
        return None, "empty_reply"

    if _text(output.teaching_action) not in TEACHING_ACTIONS:
        return None, "invalid_teaching_action"
    if _text(output.card_intent) not in CARD_INTENTS:
        return None, "invalid_card_intent"
    if not isinstance(output.expects_student_action, bool):
        return None, "invalid_expects_student_action"

    assessment = output.assessment
    if not isinstance(assessment, Assessment):
        return None, "invalid_assessment"
    if assessment.status not in ASSESSMENT_STATUSES:
        return None, "invalid_assessment_status"
    for evidence in assessment.evidence:
        if not isinstance(evidence, EvidenceClaim) or not _text(evidence.claim):
            return None, "invalid_evidence"
        if evidence.kind not in EVIDENCE_KINDS:
            return None, "invalid_evidence_kind"

    if not isinstance(output.milestone_updates, list):
        return None, "invalid_milestone_updates"
    for update in output.milestone_updates:
        if not isinstance(update, dict) or not _text(update.get("id")):
            return None, "invalid_milestone_update"
        if _text(update.get("status")) not in MILESTONE_UPDATE_STATUSES:
            return None, "invalid_milestone_update"

    interaction = output.interaction
    if interaction is not None:
        if not isinstance(interaction, InteractionProposal):
            return None, "invalid_interaction"
        form = _text(interaction.form)
        if not form or form not in allowed_forms:
            return None, "invalid_interaction_form"
        if not isinstance(interaction.spec, dict):
            return None, "invalid_interaction_spec"

    if not isinstance(output.tool_requests, list):
        return None, "invalid_tool_requests"
    if len(output.tool_requests) > MAX_TOOL_REQUESTS:
        return None, "too_many_tool_requests"
    for request in output.tool_requests:
        if not isinstance(request, ToolRequest) or not _text(request.name):
            return None, "invalid_tool_request"
        if not isinstance(request.args, dict):
            return None, "invalid_tool_request"

    if output.knowledge_request is not None:
        if not isinstance(output.knowledge_request, dict):
            return None, "invalid_knowledge_request"
        if not _text(output.knowledge_request.get("query")):
            return None, "invalid_knowledge_request"

    if output.figure_request is not None:
        if not isinstance(output.figure_request, dict):
            return None, "invalid_figure_request"
        if not _text(output.figure_request.get("type")):
            return None, "invalid_figure_request"

    if output.finish_proposal is not None:
        if not isinstance(output.finish_proposal, dict):
            return None, "invalid_finish_proposal"
        if _text(output.finish_proposal.get("status")) not in FINISH_STATUSES:
            return None, "invalid_finish_status"

    output.reply_md = reply
    if interaction is not None:
        interaction.form = _text(interaction.form)
    for request in output.tool_requests:
        request.name = _text(request.name)
    return output, None


__all__ = [
    "ASSESSMENT_STATUSES",
    "Assessment",
    "EVIDENCE_KINDS",
    "EvidenceClaim",
    "FINISH_STATUSES",
    "InteractionProposal",
    "MAX_TOOL_REQUESTS",
    "MILESTONE_UPDATE_STATUSES",
    "ToolRequest",
    "TurnOutput",
    "normalize_claim",
    "parse_turn_output",
    "validate_turn_output",
]
