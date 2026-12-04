"""teaching_agent_v1 状态模型（纯函数）。

状态写入 ``TutorSession.plan["ta"]``，schema_version=1；参考解仍留在
``plan["steps"]`` / ``plan["final_answer"]``，不复制成学生证据。

纪律：
- 证据必须绑定真实 ``message_id``；模型只能提议，服务端校验后写入；
- 完成闸门只认里程碑 ``required_facts`` 的学生有效证据或明确讲授记录；
- ``revealed``（查看解答）可用于结束会话，但不等于掌握，也不允许标 complete；
- 公开快照剔除私有交互规格（correct ids / rubric）与参考步骤索引。
"""

from __future__ import annotations

import copy
import json
import re
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .prompts import MILESTONE_PROMPT

ENGINE = "teaching_agent_v1"
SCHEMA_VERSION = 1

EVIDENCE_KINDS = frozenset({"fact", "strategy"})
EVIDENCE_STATUSES = frozenset({"valid", "partial", "invalid"})
ASSISTANCE_LEVELS = frozenset({"independent", "hinted", "taught", "revealed"})
MILESTONE_STATUSES = frozenset({"open", "partial", "done"})

TURNS_LIMIT = 8
MAX_MILESTONES = 4
TOOL_LIMIT_PER_TURN = 2
RECENT_TURNS_LIMIT = 6

# 元请求（跳过/直接算/我懂了/看答案）不是数学证据；短消息整体跳过，
# 长消息仍按其中真实写出的 required_facts 记账。
_META_REQUEST_RE = re.compile(
    r"跳过|直接算|直接告诉|我懂了|懂了|明白|看答案|不用算|帮我算|继续吧|再讲|自己试|练一道"
)

_SESSION_STATUSES = frozenset({"active", "revealed", "complete", "partial", "closed"})
_MODES = frozenset({"guided", "reveal", "direct"})

# 归一化：数学等价写法在证据匹配时尽量收敛（不替代 SymPy 语义校验）。
_TRANSLATIONS = str.maketrans(
    {
        "−": "-",
        "–": "-",
        "—": "-",
        "‐": "-",
        "≠": "!=",
        "≤": "<=",
        "≥": ">=",
        "π": "pi",
        "Π": "pi",
        "·": "*",
        "×": "*",
        "÷": "/",
        "∈": " in ",
        "∉": " notin ",
        "∪": " union ",
        "∩": " intersect ",
        "，": ",",
        "。": ".",
        "：": ":",
        "；": ";",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
    }
)

# 顺序敏感：长命令必须先替换（``\neq`` 先于 ``\ne``）。
_LATEX_REPLACEMENTS = (
    ("\\mathbb{r}", "r"),
    ("\\mathbb{z}", "z"),
    ("\\mathbb{n}", "n"),
    ("\\mathbb{q}", "q"),
    ("\\mathbb{c}", "c"),
    ("\\varnothing", "empty"),
    ("\\emptyset", "empty"),
    ("\\sin", "sin"),
    ("\\cos", "cos"),
    ("\\tan", "tan"),
    ("\\cot", "cot"),
    ("\\sec", "sec"),
    ("\\csc", "csc"),
    ("\\neq", "!="),
    ("\\ne", "!="),
    ("\\leq", "<="),
    ("\\le", "<="),
    ("\\geq", ">="),
    ("\\ge", ">="),
    ("\\cdot", "*"),
    ("\\times", "*"),
    ("\\div", "/"),
    ("\\pi", "pi"),
    ("\\in", " in "),
    ("\\left", ""),
    ("\\right", ""),
)

# 公开快照中禁止出现的私有交互字段（递归剔除）。
_PRIVATE_INTERACTION_KEYS = frozenset(
    {
        "private",
        "correct",
        "correct_ids",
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


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _display_label(value: Any, fallback: str) -> str:
    """里程碑展示名：去掉数学片段/未闭合 TeX，只保留可读中文短名。

    参考解 assertion 常包含 ``$$...$$``；直接 ``[:40]`` 会把公式截成
    ``$$((a+3c)/(2a))^`` 这类残片。展示层只取公式外的语义文字，完整事实仍
    保留在 required_facts，不影响完成闸门。
    """
    text = _text(value)
    if not text:
        return fallback
    for pattern in (
        r"\$\$.*?\$\$",
        r"\$[^$]+\$",
        r"\\\[.*?\\\]",
        r"\\\(.*?\\\)",
    ):
        text = re.sub(pattern, " ", text, flags=re.S)
    if "$" in text:
        text = text.split("$", 1)[0]
    text = re.sub(r"\\[A-Za-z]+", " ", text)
    text = re.sub(r"[{}^_]+", " ", text)
    text = re.sub(r"(?:，|,|：|:)?(?:则|即|故|所以|因此|从而|且|并|于是)+$", "", text)
    text = re.sub(r"\s+", " ", text).strip(" ：:，,。;；")
    if text.startswith("取") and "轴上方" in text:
        return "确定点的位置"
    # 去掉连接词/虚词后没有实质语义（如“中，故，，从而”），回退到第 N 步，
    # 不把标点残渣当成里程碑名展示。
    core = re.sub(
        r"[其中由因为所以故从而即则得且并于是这那个的了在有是为，,。；;：:、\s]",
        "",
        text,
    )
    if len(core) < 3:
        return fallback
    return text[:40]


def display_milestone_label(value: Any, fallback: str) -> str:
    """公开的里程碑展示名清洗入口（报告/前端复用同一规则）。"""
    return _display_label(value, fallback)


def _as_int(value: Any, default: int, *, minimum: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if minimum is not None and number < minimum:
        return minimum
    return number


def normalize_claim(text: str) -> str:
    """把证据/事实文本归一化为可比较的键（不判断数学真值）。"""
    if not isinstance(text, str):
        return ""
    value = unicodedata.normalize("NFKC", text).casefold()
    # 常见 LaTeX 结构先转成学生手写的等价形式，避免 \frac{3π}{8} 与 3π/8 无法相遇。
    value = re.sub(
        r"\\d?frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}",
        lambda match: f"{match.group(1).strip()}/{match.group(2).strip()}",
        value,
    )
    # 兼容模型常见的紧凑写法 \frac43 / \dfrac43（无花括号）。
    value = re.sub(
        r"\\d?frac\s*([0-9a-zA-Z])\s*([0-9a-zA-Z])",
        lambda match: f"{match.group(1)}/{match.group(2)}",
        value,
    )
    value = value.replace("\\sqrt", "√")
    value = value.translate(_TRANSLATIONS)
    for source, target in _LATEX_REPLACEMENTS:
        value = value.replace(source, target)
    value = value.replace("*", "").replace(" ", "").replace("\t", "")
    value = value.strip("\"'`$")
    return value.strip(".,;:")


def _fact_present(fact: str, message_norm: str) -> bool:
    """事实是否已由学生本条消息写出（归一化子串 / 关键数学 token 全包含）。"""
    cleaned = (
        str(fact or "")
        .replace(r"\left", "")
        .replace(r"\right", "")
        .replace(r"\dfrac", r"\frac")
        .replace(r"\tfrac", r"\frac")
        .replace("$", "")
    )
    normalized = normalize_claim(cleaned)
    if not normalized:
        return False
    if normalized in message_norm:
        return True
    tokens = set(re.findall(r"[a-z0-9+*/^=().√|\-]{3,}", normalized))
    tokens = {
        token
        for token in tokens
        if not token.isdigit()
        and token not in {"frac", "dfrac", "left", "right", "sqrt", "text", "cdot"}
    }
    if tokens and all(token in message_norm for token in tokens):
        return True
    # 含分式/坐标的复合事实：normalize_claim 可能丢失分子括号，退化为
    # 检查 2 个以上有区分度的符号片段（如 a+3c、a+c、√3）。
    symbols = {
        symbol
        for symbol in re.findall(r"[a-z](?:\+[0-9]*[a-z])?", cleaned.casefold())
        if len(symbol) >= 2
        and symbol not in {"frac", "dfrac", "sqrt", "left", "right", "text", "cdot"}
    }
    return len(symbols) >= 2 and all(symbol in message_norm for symbol in symbols)


def record_message_fact_evidence(st: dict, message: str, message_id: str) -> list[str]:
    """把学生消息中已写出的 required facts 记为真实证据。

    仅当某里程碑的全部 required_facts 都在本条学生消息中出现时才记账；
    不猜测、不补写，未写出的里程碑保持 open。用于完成闸门能识别学生用
    自然语言/结构化交互写出的关键结论（否则会出现“已写出全部结论但仍
    反复追问”的死循环）。
    """
    if not isinstance(st, dict):
        return []
    raw_message = str(message or "")
    # 元请求不是数学事实：短消息（如“跳过这步/直接帮我算/我懂了”）直接跳过，
    # 避免把“我懂了”记成 valid evidence 却没有任何数学结论。
    if _META_REQUEST_RE.search(raw_message) and len(normalize_claim(raw_message)) < 16:
        return []
    message_norm = normalize_claim(raw_message)
    if not message_norm:
        return []
    added: list[str] = []
    for milestone in st.get("milestones") or []:
        if not isinstance(milestone, dict):
            continue
        if _text(milestone.get("status")) == "done":
            continue
        facts = [str(f) for f in (milestone.get("required_facts") or []) if str(f).strip()]
        if not facts or not all(_fact_present(fact, message_norm) for fact in facts):
            continue
        for fact in facts:
            try:
                add_evidence(
                    st,
                    message_id=message_id,
                    milestone_id=_text(milestone.get("id")) or None,
                    claim=fact,
                    kind="fact",
                    status="valid",
                    verification="student_text",
                    assistance="independent",
                )
            except (TypeError, ValueError):
                continue
        added.append(_text(milestone.get("id")) or "?")
    return added


def _unique_id(base: str, used: set[str]) -> str:
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _normalize_sub_questions(sub_questions: Any) -> list[dict]:
    items = sub_questions if isinstance(sub_questions, list) else []
    used: set[str] = set()
    questions: list[dict] = []
    for index, raw in enumerate(items):
        if isinstance(raw, dict):
            question = copy.deepcopy(raw)
        elif raw is None:
            question = {}
        else:
            question = {"text": str(raw)}
        candidate = _text(question.get("id")) or f"q{index + 1}"
        question_id = _unique_id(candidate, used)
        question["id"] = question_id
        question["label"] = _text(question.get("label")) or f"第({index + 1})问"
        question["text"] = _text(question.get("text"))
        questions.append(question)
    return questions


def _placeholder_milestones(questions: list[dict]) -> list[dict]:
    if not questions:
        return [
            {
                "id": "m1",
                "sub_question_id": None,
                "label": "整题",
                "required_facts": [],
                "status": "open",
                "assistance": "independent",
                "source_step_indices": [],
            }
        ]
    return [
        {
            "id": f"m{index + 1}",
            "sub_question_id": question["id"],
            "label": question["label"],
            "required_facts": [],
            "status": "open",
            "assistance": "independent",
            "source_step_indices": [],
        }
        for index, question in enumerate(questions)
    ]


def new_state(
    problem_text: str,
    *,
    image_sha: str | None = None,
    sub_questions: list[dict] | None = None,
) -> dict:
    """创建全新的 TA 会话状态（每个子问题一个占位里程碑）。"""
    questions = _normalize_sub_questions(sub_questions)
    return {
        "schema_version": SCHEMA_VERSION,
        "engine": ENGINE,
        "problem": {
            "revision": 1,
            "text": _text(problem_text),
            "sub_questions": questions,
            "image_sha256": _text(image_sha) or None,
        },
        "mode": "guided",
        "status": "active",
        "focus": "",
        "active_method": "",
        "milestones": _placeholder_milestones(questions),
        "student_evidence": [],
        "taught_claims": [],
        "open_questions": [],
        "pending_interaction": None,
        "last_interaction": None,
        "step_attempts": {"key": "", "failures": 0, "streak": 0, "last_verdict": ""},
        "figure_emitted": False,
        "summary": "",
        "disclosure": {"revealed_milestones": [], "blocked_leaks": 0},
        "budget": {
            "turns": 0,
            "turns_limit": TURNS_LIMIT,
            "tool_calls": 0,
            "tool_limit_per_turn": TOOL_LIMIT_PER_TURN,
            "knowledge_cards": 0,
        },
        "recent_turns": [],
    }


def _normalize_milestones(raw: Any) -> list[dict]:
    items = raw if isinstance(raw, list) else []
    used: set[str] = set()
    milestones: list[dict] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        raw_id = _text(item.get("id")) or f"m{index + 1}"
        if raw_id in used:
            continue
        milestone_id = _unique_id(raw_id, used)
        status = _text(item.get("status"))
        assistance = _text(item.get("assistance"))
        facts_raw = item.get("required_facts")
        facts = (
            [text for text in (_text(fact) for fact in facts_raw) if text]
            if isinstance(facts_raw, list)
            else []
        )
        indices_raw = item.get("source_step_indices")
        indices: list[int] = []
        if isinstance(indices_raw, list):
            for value in indices_raw:
                try:
                    number = int(value)
                except (TypeError, ValueError):
                    continue
                if number >= 0 and number not in indices:
                    indices.append(number)
        milestones.append(
            {
                "id": milestone_id,
                "sub_question_id": _text(item.get("sub_question_id")) or None,
                "label": _text(item.get("label")),
                "required_facts": facts,
                "status": status if status in MILESTONE_STATUSES else "open",
                "assistance": assistance if assistance in ASSISTANCE_LEVELS else "independent",
                "source_step_indices": sorted(indices),
            }
        )
    return milestones


def _normalize_evidence(raw: Any, milestone_ids: set[str]) -> list[dict]:
    items = raw if isinstance(raw, list) else []
    evidence: list[dict] = []
    used_ids: set[str] = set()
    seen: set[tuple[str, str, str]] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        message_id = _text(item.get("message_id"))
        claim = _text(item.get("claim"))
        kind = _text(item.get("kind"))
        status = _text(item.get("status"))
        assistance = _text(item.get("assistance"))
        milestone_id = _text(item.get("milestone_id")) or None
        if not message_id or not claim:
            continue
        if (
            kind not in EVIDENCE_KINDS
            or status not in EVIDENCE_STATUSES
            or assistance not in ASSISTANCE_LEVELS
        ):
            continue
        if milestone_id is not None and milestone_id not in milestone_ids:
            if kind == "fact":
                continue
            milestone_id = None
        if milestone_id is None and kind == "fact":
            continue
        key = (message_id, kind, normalize_claim(claim))
        if key in seen:
            continue
        seen.add(key)
        evidence.append(
            {
                "id": _unique_id(_text(item.get("id")) or f"e{index + 1}", used_ids),
                "message_id": message_id,
                "milestone_id": milestone_id,
                "claim": claim,
                "kind": kind,
                "status": status,
                "verification": _text(item.get("verification")) or "unspecified",
                "assistance": assistance,
                "created_at": _text(item.get("created_at")) or _now_iso(),
            }
        )
    return evidence


def _normalize_taught(raw: Any, milestone_ids: set[str]) -> list[dict]:
    items = raw if isinstance(raw, list) else []
    taught: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        message_id = _text(item.get("message_id"))
        claim = _text(item.get("claim"))
        if not message_id or not claim:
            continue
        key = (message_id, normalize_claim(claim))
        if key in seen:
            continue
        seen.add(key)
        milestone_id = _text(item.get("milestone_id")) or None
        if milestone_id is not None and milestone_id not in milestone_ids:
            milestone_id = None
        taught.append(
            {
                "claim": claim,
                "message_id": message_id,
                "milestone_id": milestone_id,
                "taught_at": _text(item.get("taught_at")) or _now_iso(),
            }
        )
    return taught


def _normalize_last_interaction(raw: Any) -> dict | None:
    """上一张已发卡的摘要（只用于交互设计器防重复，不参与判答）。"""
    if not isinstance(raw, dict):
        return None
    form = _text(raw.get("form"))
    prompt = _text(raw.get("prompt"))
    if not form and not prompt:
        return None
    return {
        "form": form,
        "prompt": prompt[:300],
        "step_no": _as_int(raw.get("step_no"), 0, minimum=0),
    }


def _normalize_step_attempts(raw: Any) -> dict:
    """同一微步骤的连续失败计数（只驱动提示升级，不参与判答）。"""
    data = raw if isinstance(raw, dict) else {}
    verdict = _text(data.get("last_verdict"))
    if verdict not in {"valid", "partial", "invalid", "unknown"}:
        verdict = ""
    return {
        "key": _text(data.get("key"))[:300],
        "failures": _as_int(data.get("failures"), 0, minimum=0),
        "streak": _as_int(data.get("streak"), 0, minimum=0),
        "last_verdict": verdict,
    }


def _normalize_pending(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    form = _text(raw.get("form"))
    if not form:
        return None
    spec = raw.get("spec")
    private = raw.get("private")
    allow = raw.get("allow_text_fallback")
    return {
        "form": form,
        "prompt": _text(raw.get("prompt")),
        "spec": copy.deepcopy(spec) if isinstance(spec, dict) else {},
        "allow_text_fallback": allow if isinstance(allow, bool) else True,
        "private": copy.deepcopy(private) if isinstance(private, dict) else {},
    }


def _normalize_recent_turns(raw: Any) -> list[dict]:
    items = raw if isinstance(raw, list) else []
    turns: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        role = _text(item.get("role"))
        text = _text(item.get("text"))
        if role and text:
            turns.append({"role": role, "text": text})
    return turns[-RECENT_TURNS_LIMIT:]


def _normalize_state(data: dict) -> dict:
    problem_raw = data.get("problem")
    problem_raw = problem_raw if isinstance(problem_raw, dict) else {}
    questions_raw = problem_raw.get("sub_questions")
    if not isinstance(questions_raw, list):
        questions_raw = data.get("sub_questions")
    state = new_state(
        _text(problem_raw.get("text")),
        image_sha=_text(problem_raw.get("image_sha256")) or None,
        sub_questions=questions_raw if isinstance(questions_raw, list) else None,
    )
    state["schema_version"] = SCHEMA_VERSION
    state["engine"] = ENGINE

    revision = _as_int(problem_raw.get("revision"), 1, minimum=1)
    state["problem"]["revision"] = revision

    mode = _text(data.get("mode"))
    state["mode"] = mode if mode in _MODES else "guided"
    status = _text(data.get("status"))
    state["status"] = status if status in _SESSION_STATUSES else "active"
    state["focus"] = _text(data.get("focus"))
    state["active_method"] = _text(data.get("active_method"))
    state["summary"] = _text(data.get("summary"))

    milestones = _normalize_milestones(data.get("milestones"))
    if milestones:
        state["milestones"] = milestones
    milestone_ids = {milestone["id"] for milestone in state["milestones"]}

    state["student_evidence"] = _normalize_evidence(data.get("student_evidence"), milestone_ids)
    state["taught_claims"] = _normalize_taught(data.get("taught_claims"), milestone_ids)
    state["open_questions"] = (
        [text for text in (_text(item) for item in (data.get("open_questions") or [])) if text]
        if isinstance(data.get("open_questions"), list)
        else []
    )
    state["pending_interaction"] = _normalize_pending(data.get("pending_interaction"))
    state["last_interaction"] = _normalize_last_interaction(data.get("last_interaction"))
    state["step_attempts"] = _normalize_step_attempts(data.get("step_attempts"))
    state["figure_emitted"] = bool(data.get("figure_emitted"))

    disclosure_raw = data.get("disclosure")
    disclosure_raw = disclosure_raw if isinstance(disclosure_raw, dict) else {}
    revealed_raw = disclosure_raw.get("revealed_milestones")
    revealed = (
        sorted({text for text in (_text(item) for item in revealed_raw) if text} & milestone_ids)
        if isinstance(revealed_raw, list)
        else []
    )
    state["disclosure"] = {
        "revealed_milestones": revealed,
        "blocked_leaks": _as_int(disclosure_raw.get("blocked_leaks"), 0, minimum=0),
    }

    budget_raw = data.get("budget")
    budget_raw = budget_raw if isinstance(budget_raw, dict) else {}
    state["budget"] = {
        "turns": _as_int(budget_raw.get("turns"), 0, minimum=0),
        "turns_limit": _as_int(budget_raw.get("turns_limit"), TURNS_LIMIT, minimum=1),
        "tool_calls": _as_int(budget_raw.get("tool_calls"), 0, minimum=0),
        "tool_limit_per_turn": _as_int(
            budget_raw.get("tool_limit_per_turn"), TOOL_LIMIT_PER_TURN, minimum=0
        ),
        "knowledge_cards": _as_int(budget_raw.get("knowledge_cards"), 0, minimum=0),
    }
    state["recent_turns"] = _normalize_recent_turns(data.get("recent_turns"))
    return state


def load_state(plan: dict | None) -> dict:
    """从 ``plan``（或 ``plan["ta"]`` / 内层状态）读取并补全默认值。

    不信任外部 ``status`` / ``assistance`` / evidence 状态值：非法值会被丢弃或
    回落为安全默认；里程碑缺失时恢复占位里程碑。
    """
    if not isinstance(plan, dict):
        return new_state("")
    inner = plan.get("ta")
    if not isinstance(inner, dict):
        looks_like_state = (
            plan.get("engine") == ENGINE
            or "milestones" in plan
            or plan.get("schema_version") == SCHEMA_VERSION
        )
        if not looks_like_state:
            return new_state("")
        inner = plan
    return _normalize_state(inner)


def persist_payload(st: dict) -> dict:
    """JSONB 浅合并载荷：引擎标记 + 完整 TA 状态。"""
    return {"engine": ENGINE, "ta": st, "stage": "", "phase": "guiding"}


def record_step_outcome(st: dict, *, key: str, verdict: str) -> dict:
    """记录同一微步骤的连续失败；只用于升级提示，不改变数学判定。

    - valid：清零并更新 key；
    - invalid/partial：同 key 累加，换 key 从 1 开始；
    - unknown：保持原计数（不把“判不清”当失败）。
    """
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    attempts = _normalize_step_attempts(st.get("step_attempts"))
    step_key = _text(key)[:300]
    normalized = _text(verdict).lower()
    if normalized == "valid":
        attempts = {
            "key": step_key,
            "failures": 0,
            "streak": 0,
            "last_verdict": "valid",
        }
    elif normalized in {"invalid", "partial"}:
        failures = attempts["failures"] + 1 if attempts["key"] == step_key else 1
        attempts = {
            "key": step_key,
            "failures": failures,
            "streak": attempts["streak"] + 1,
            "last_verdict": normalized,
        }
    elif normalized == "unknown":
        attempts["last_verdict"] = "unknown"
    st["step_attempts"] = attempts
    return attempts


def set_milestones(st: dict, milestones: list[dict]) -> None:
    """服务端播种/替换里程碑；保留同 id 里程碑已有的状态与辅助程度。

    A' 收敛预算：每道题最多 ``MAX_MILESTONES`` 个里程碑，防止参考解过度拆分
    把学生拖进无限微步骤。
    """
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    if not isinstance(milestones, list):
        raise ValueError("milestones must be a list")
    if len(milestones) > MAX_MILESTONES:
        # 超出预算时合并尾部里程碑，而不是直接丢弃：required_facts 必须全部保留，
        # 否则完成闸门会因“被丢掉的里程碑”提前放行。
        head = milestones[: MAX_MILESTONES - 1]
        tail = milestones[MAX_MILESTONES - 1 :]
        merged = copy.deepcopy(tail[0])
        facts: list[str] = []
        indices: list[int] = []
        for item in tail:
            facts.extend(
                str(fact) for fact in (item.get("required_facts") or []) if str(fact).strip()
            )
            indices.extend(
                int(idx) for idx in (item.get("source_step_indices") or []) if isinstance(idx, int)
            )
        merged["required_facts"] = list(dict.fromkeys(facts))
        merged["source_step_indices"] = sorted(set(indices))
        head.append(merged)
        milestones = head
    prior = {
        milestone.get("id"): milestone
        for milestone in (st.get("milestones") or [])
        if isinstance(milestone, dict)
    }
    normalized = _normalize_milestones(milestones)
    for milestone in normalized:
        previous = prior.get(milestone["id"])
        if previous:
            if milestone["status"] == "open":
                milestone["status"] = previous.get("status", "open")
            if milestone["assistance"] == "independent":
                milestone["assistance"] = previous.get("assistance", "independent")
    st["milestones"] = normalized


def _milestone_ids(st: dict) -> set[str]:
    return {
        milestone["id"]
        for milestone in (st.get("milestones") or [])
        if isinstance(milestone, dict) and milestone.get("id")
    }


# --------------------------------------------------------------------------- #
# 里程碑播种（Task 8）
# --------------------------------------------------------------------------- #

_MILESTONE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def _parse_json_array(raw: Any) -> list[Any]:
    """从 LLM 输出中容错抽取 JSON 数组（围栏/前后杂文容忍）。"""
    text = raw if isinstance(raw, str) else ""
    text = text.strip()
    if not text:
        return []
    candidates = [match.group(1).strip() for match in _MILESTONE_FENCE_RE.finditer(text)]
    candidates.append(text)
    for candidate in candidates:
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except (TypeError, ValueError):
            data = None
        if isinstance(data, list):
            return data
        start = candidate.find("[")
        if start < 0:
            continue
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(candidate)):
            char = candidate[index]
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
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    try:
                        data = json.loads(candidate[start : index + 1])
                    except (TypeError, ValueError):
                        break
                    if isinstance(data, list):
                        return data
                    break
    return []


def _steps_block(steps: list[dict]) -> str:
    lines: list[str] = []
    for index, step in enumerate(steps):
        assertion = _text(step.get("assertion"))
        reason = _text(step.get("reason"))
        lines.append(f"[{index}] {assertion}" + (f"（{reason}）" if reason else ""))
    return "\n".join(lines)


def _supporting_step_indices(fact: str, steps: list[dict], final_answer: str) -> list[int]:
    """fact 必须能在参考步骤或最终答案中找到（归一化后子串匹配）。"""
    normalized = normalize_claim(fact)
    if not normalized:
        return []
    hits = [
        index
        for index, step in enumerate(steps)
        if normalized in normalize_claim(_text(step.get("assertion")))
    ]
    if hits:
        return hits
    if final_answer and normalized in normalize_claim(final_answer) and steps:
        # 终答事实无法定位到单步时，归到最后一步（披露守卫按当前步拦截）。
        return [len(steps) - 1]
    return []


def _validated_proposal(
    item: Any,
    *,
    steps: list[dict],
    final_answer: str,
    default_sub_id: str | None,
    known_sub_ids: set[str],
    position: int,
) -> dict | None:
    """服务端复核 LLM 提议：fact 必须来自参考解，index 必须有效；否则丢弃该 fact。"""
    if not isinstance(item, dict):
        return None
    sub_id = _text(item.get("sub_question_id")) or default_sub_id
    if known_sub_ids and sub_id not in known_sub_ids:
        sub_id = default_sub_id
    label = _display_label(item.get("label"), f"里程碑 {position}")
    facts_raw = item.get("required_facts")
    facts: list[str] = []
    indices: set[int] = set()
    if isinstance(facts_raw, list):
        for fact in facts_raw:
            fact_text = _text(fact)
            supporting = _supporting_step_indices(fact_text, steps, final_answer)
            if not supporting:
                continue
            if fact_text not in facts:
                facts.append(fact_text)
            indices.update(supporting)
    if not facts:
        return None
    provided = item.get("source_step_indices")
    if isinstance(provided, list):
        for value in provided:
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if 0 <= number < len(steps):
                indices.add(number)
    return {
        "id": f"m{position}",
        "sub_question_id": sub_id or None,
        "label": label[:80],
        "required_facts": facts,
        "status": "open",
        "assistance": "independent",
        "source_step_indices": sorted(indices),
    }


def _sub_id_for_assertion(assertion: str, sub_questions: list[dict]) -> str | None:
    """按断言关键词把步骤归到子问题（启发式，仅用于里程碑分组/展示）。"""
    if not sub_questions:
        return None
    if len(sub_questions) == 1:
        return _text(sub_questions[0].get("id")) or None
    text = assertion or ""
    if any(keyword in text for keyword in ("单调", "递减", "递增", "区间")):
        return _text(sub_questions[-1].get("id")) or None
    if any(keyword in text for keyword in ("定义域", "周期", "化简", "分母")):
        return _text(sub_questions[0].get("id")) or None
    return None


def _fallback_milestones(steps: list[dict], sub_questions: list[dict]) -> list[dict]:
    """LLM 不可用时的确定性兜底：每个参考步骤一个里程碑。"""
    milestones: list[dict] = []
    for index, step in enumerate(steps):
        assertion = _text(step.get("assertion"))
        milestones.append(
            {
                "id": f"m{index + 1}",
                "sub_question_id": _sub_id_for_assertion(assertion, sub_questions),
                "label": _display_label(assertion, f"第{index + 1}步"),
                "required_facts": [assertion],
                "status": "open",
                "assistance": "independent",
                "source_step_indices": [index],
            }
        )
    return milestones


async def seed_milestones(
    st: dict,
    plan: dict,
    *,
    chat_fn: Callable[..., Any] | None = None,
) -> bool:
    """从后台参考解播种可验证里程碑（设计 §5.6）。

    - 已有非空 ``required_facts`` → 幂等返回 True（不重复调用模型）；
    - 优先 ``MILESTONE_PROMPT``；fact 必须能在参考步骤/终答中归一化匹配，否则丢弃；
    - LLM 失败/无有效输出 → 每个 step 一个确定性里程碑；
    - plan 无 steps → False（完成闸门保持拒绝 complete）。
    """
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    if not isinstance(plan, dict):
        return False

    existing = [item for item in (st.get("milestones") or []) if isinstance(item, dict)]
    if any(_text(fact) for item in existing for fact in (item.get("required_facts") or [])):
        return True

    steps = [
        step
        for step in (plan.get("steps") or [])
        if isinstance(step, dict) and _text(step.get("assertion"))
    ]
    if not steps:
        return False
    final_answer = _text(plan.get("final_answer"))

    problem = st.get("problem") if isinstance(st.get("problem"), dict) else {}
    sub_questions = [
        question
        for question in (problem.get("sub_questions") or [])
        if isinstance(question, dict) and _text(question.get("id"))
    ]
    known_sub_ids = {_text(question.get("id")) for question in sub_questions}

    # 已验证的 golden 参考解直接用确定性步骤里程碑，避免小模型漏项/错拆。
    if plan.get("reference_source") == "golden":
        set_milestones(st, _fallback_milestones(steps, sub_questions))
        return True

    proposals: list[dict] = []
    seen: set[tuple[Any, tuple[str, ...]]] = set()
    if callable(chat_fn):
        targets = sub_questions or [
            {
                "id": "",
                "label": "整题",
                "text": _text(problem.get("text")),
            }
        ]
        for target in targets:
            prompt = MILESTONE_PROMPT.format(
                sub_question=_text(target.get("text")) or _text(target.get("label")),
                steps=_steps_block(steps),
                final_answer=final_answer,
                sub_question_id=_text(target.get("id")) or "",
            )
            try:
                raw = await chat_fn(
                    [{"role": "user", "content": prompt}],
                    temperature=0.2,
                    max_tokens=700,
                    thinking=False,
                    scene="socratic_ta_milestone",
                )
            except Exception:  # noqa: BLE001 - 播种失败保持未播种，绝不伪造事实
                continue
            for item in _parse_json_array(raw):
                proposal = _validated_proposal(
                    item,
                    steps=steps,
                    final_answer=final_answer,
                    default_sub_id=_text(target.get("id")) or None,
                    known_sub_ids=known_sub_ids,
                    position=len(proposals) + 1,
                )
                if proposal is None:
                    continue
                key = (
                    proposal["sub_question_id"],
                    tuple(normalize_claim(fact) for fact in proposal["required_facts"]),
                )
                if key in seen:
                    continue
                seen.add(key)
                proposals.append(proposal)

    if proposals:
        # 强制覆盖全部参考步骤：LLM 漏掉的步骤用确定性里程碑补齐，防止
        # “定义域/第一问被跳过、只盯周期”这类漏项（第一小问必须真实闭环）。
        covered_steps: set[int] = set()
        for proposal in proposals:
            covered_steps.update(proposal.get("source_step_indices") or [])
        for index, step in enumerate(steps):
            if index in covered_steps:
                continue
            assertion = _text(step.get("assertion"))
            if not assertion:
                continue
            proposals.append(
                {
                    "id": "",
                    "sub_question_id": _sub_id_for_assertion(assertion, sub_questions),
                    "label": _display_label(assertion, f"第{index + 1}步"),
                    "required_facts": [assertion],
                    "status": "open",
                    "assistance": "independent",
                    "source_step_indices": [index],
                }
            )
            covered_steps.add(index)
        proposals.sort(
            key=lambda item: (
                min(item.get("source_step_indices") or [999]),
                _text(item.get("label")),
            )
        )
        covered_subs = {proposal["sub_question_id"] for proposal in proposals}
        for question in sub_questions:
            question_id = _text(question.get("id"))
            if question_id not in covered_subs:
                # 没有参考步骤可归的子问题保留空占位 → 完成闸门拒绝 complete。
                proposals.append(
                    {
                        "id": "",
                        "sub_question_id": question_id,
                        "label": _text(question.get("label")) or question_id,
                        "required_facts": [],
                        "status": "open",
                        "assistance": "independent",
                        "source_step_indices": [],
                    }
                )
        for index, proposal in enumerate(proposals):
            proposal["id"] = f"m{index + 1}"
        set_milestones(st, proposals)
        return True

    set_milestones(st, _fallback_milestones(steps, sub_questions))
    return True


def add_evidence(
    st: dict,
    *,
    message_id: str,
    milestone_id: str | None,
    claim: str,
    kind: str,
    status: str,
    verification: str,
    assistance: str,
) -> dict:
    """写入学生证据（服务端校验后）。

    - ``message_id`` 必须是真实消息 id；
    - ``kind=fact`` 必须绑定已有里程碑；``kind=strategy`` 可不绑定；
    - 按 ``(message_id, kind, normalized claim)`` 去重，重复返回已有记录。
    """
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    message_id = _text(message_id)
    claim = _text(claim)
    kind = _text(kind)
    status = _text(status)
    assistance = _text(assistance)
    verification = _text(verification) or "unspecified"
    if not message_id:
        raise ValueError("message_id is required")
    if not claim:
        raise ValueError("claim is required")
    if kind not in EVIDENCE_KINDS:
        raise ValueError(f"invalid evidence kind: {kind!r}")
    if status not in EVIDENCE_STATUSES:
        raise ValueError(f"invalid evidence status: {status!r}")
    if assistance not in ASSISTANCE_LEVELS:
        raise ValueError(f"invalid assistance: {assistance!r}")

    known_ids = _milestone_ids(st)
    milestone_id = _text(milestone_id) or None
    if milestone_id is not None:
        if milestone_id not in known_ids:
            raise ValueError(f"unknown milestone_id: {milestone_id!r}")
    elif kind != "strategy":
        raise ValueError("fact evidence requires a milestone binding")

    evidence = st.get("student_evidence")
    if not isinstance(evidence, list):
        evidence = []
        st["student_evidence"] = evidence
    key = (message_id, kind, normalize_claim(claim))
    for existing in evidence:
        if not isinstance(existing, dict):
            continue
        existing_key = (
            _text(existing.get("message_id")),
            _text(existing.get("kind")),
            normalize_claim(_text(existing.get("claim"))),
        )
        if existing_key == key:
            return existing

    used_ids = {
        _text(item.get("id")) for item in evidence if isinstance(item, dict) and item.get("id")
    }
    record = {
        "id": _unique_id(f"e{len(evidence) + 1}", used_ids),
        "message_id": message_id,
        "milestone_id": milestone_id,
        "claim": claim,
        "kind": kind,
        "status": status,
        "verification": verification,
        "assistance": assistance,
        "created_at": _now_iso(),
    }
    evidence.append(record)
    return record


def record_taught(
    st: dict,
    *,
    message_id: str,
    milestone_id: str | None,
    claim: str,
) -> dict:
    """记录“导师已讲授”的事实；可计入完成闸门，但不改变里程碑 done 状态。"""
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    message_id = _text(message_id)
    claim = _text(claim)
    if not message_id:
        raise ValueError("message_id is required")
    if not claim:
        raise ValueError("claim is required")

    known_ids = _milestone_ids(st)
    milestone_id = _text(milestone_id) or None
    if milestone_id is not None and milestone_id not in known_ids:
        raise ValueError(f"unknown milestone_id: {milestone_id!r}")

    taught = st.get("taught_claims")
    if not isinstance(taught, list):
        taught = []
        st["taught_claims"] = taught
    normalized = normalize_claim(claim)
    for existing in taught:
        if not isinstance(existing, dict):
            continue
        if (
            _text(existing.get("message_id")) == message_id
            and normalize_claim(_text(existing.get("claim"))) == normalized
        ):
            return existing

    record = {
        "claim": claim,
        "message_id": message_id,
        "milestone_id": milestone_id,
        "taught_at": _now_iso(),
    }
    taught.append(record)
    if milestone_id is not None:
        for milestone in st.get("milestones") or []:
            if isinstance(milestone, dict) and milestone.get("id") == milestone_id:
                if milestone.get("assistance") != "revealed":
                    milestone["assistance"] = "taught"
                break
    return record


def mark_revealed(st: dict, milestone_ids: list[str], message_id: str) -> None:
    """标记里程碑为“已查看解答”：不算掌握，完成闸门返回 revealed。"""
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    requested = (
        {_text(item) for item in milestone_ids if _text(item)}
        if isinstance(milestone_ids, list)
        else set()
    )
    known_ids = _milestone_ids(st)
    marked = sorted(requested & known_ids)
    for milestone in st.get("milestones") or []:
        if isinstance(milestone, dict) and milestone.get("id") in marked:
            milestone["assistance"] = "revealed"

    disclosure = st.get("disclosure")
    if not isinstance(disclosure, dict):
        disclosure = {"revealed_milestones": [], "blocked_leaks": 0}
        st["disclosure"] = disclosure
    current = disclosure.get("revealed_milestones")
    current_ids = {_text(item) for item in current} if isinstance(current, list) else set()
    disclosure["revealed_milestones"] = sorted(current_ids | set(marked))


def evaluate_finish(st: dict, final_answer: str = "", student_message: str = "") -> dict:
    """完成闸门：必需事实 != 空，且全部被学生有效证据/讲授记录覆盖。

    模型播种的里程碑偶尔会要求与学生实际解法不同的中间等式（例如
    ``(3e-1)(e-1)=1`` vs 学生写出的 ``3e^3+2e^2-5e-4=0``）。当学生已独立
    写出权威最终答案、且只剩一个里程碑未覆盖时，视为该中间步骤已由完整
    推导替代，允许收口；仍不把 revealed/猜测记为掌握。
    """
    if not isinstance(st, dict):
        raise TypeError("state must be a dict")
    milestones = [
        milestone for milestone in (st.get("milestones") or []) if isinstance(milestone, dict)
    ]
    if not milestones:
        return {"allowed": False, "status": "in_progress", "missing": ["milestones"]}

    disclosure = st.get("disclosure")
    disclosure = disclosure if isinstance(disclosure, dict) else {}
    revealed_ids_raw = disclosure.get("revealed_milestones")
    revealed_ids = (
        {_text(item) for item in revealed_ids_raw if _text(item)}
        if isinstance(revealed_ids_raw, list)
        else set()
    )

    valid_claims: set[str] = set()
    revealed_claims: set[str] = set()
    progress = False
    for evidence in st.get("student_evidence") or []:
        if not isinstance(evidence, dict):
            continue
        status = _text(evidence.get("status"))
        assistance = _text(evidence.get("assistance"))
        if status not in ("valid", "partial"):
            continue
        if status == "valid":
            progress = True
        normalized = normalize_claim(_text(evidence.get("claim")))
        if not normalized:
            continue
        if status == "valid" and assistance == "revealed":
            revealed_claims.add(normalized)
        elif status == "valid":
            valid_claims.add(normalized)

    taught_claims: set[str] = set()
    for taught in st.get("taught_claims") or []:
        if not isinstance(taught, dict):
            continue
        normalized = normalize_claim(_text(taught.get("claim")))
        if normalized:
            taught_claims.add(normalized)
            progress = True

    revealed = bool(revealed_ids)
    missing: list[str] = []
    for milestone in milestones:
        milestone_id = _text(milestone.get("id")) or "?"
        if _text(milestone.get("assistance")) == "revealed" or milestone_id in revealed_ids:
            revealed = True
        if _text(milestone.get("status")) in ("partial", "done"):
            progress = True
        facts_raw = milestone.get("required_facts")
        facts = (
            [text for text in (_text(fact) for fact in facts_raw) if text]
            if isinstance(facts_raw, list)
            else []
        )
        if not facts:
            missing.append(f"{milestone_id}:required_facts")
            continue
        for fact in facts:
            normalized = normalize_claim(fact)
            if normalized and (normalized in valid_claims or normalized in taught_claims):
                continue
            if normalized and normalized in revealed_claims:
                revealed = True
            missing.append(f"{milestone_id}:{fact}")

    # 学生已写出权威最终答案，且只剩一个里程碑的中间等式未逐字命中：
    # 以完整推导替代该中间步骤，允许收口（不改变 revealed 语义）。
    final_norm = normalize_claim(final_answer)
    message_norm = normalize_claim(student_message)
    final_covered = len(final_norm) >= 2 and (
        final_norm in message_norm
        or any(final_norm in claim or claim in final_norm for claim in valid_claims)
    )
    missing_ids = {item.split(":", 1)[0] for item in missing}
    # 长消息 = 学生写出的完整推导（不是只丢一个答案）；允许用它替代
    # 模型播种的所有中间等式差异。短消息仍要求只剩一个里程碑未覆盖。
    if (
        missing
        and not revealed
        and progress
        and final_covered
        and (len(missing_ids) <= 1 or len(message_norm) >= 20)
    ):
        missing = []

    if revealed:
        return {"allowed": False, "status": "revealed", "missing": missing}
    if not missing:
        return {"allowed": True, "status": "complete", "missing": []}
    return {
        "allowed": False,
        "status": "partial" if progress else "in_progress",
        "missing": missing,
    }


def _strip_private(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_private(item)
            for key, item in value.items()
            if str(key) not in _PRIVATE_INTERACTION_KEYS
        }
    if isinstance(value, list):
        return [_strip_private(item) for item in value]
    return copy.deepcopy(value)


def public_snapshot(st: dict) -> dict:
    """前端可用的安全快照：无私有交互规格、无参考步骤索引/必需事实原文。"""
    state = load_state(st)
    problem = state.get("problem") or {}
    milestones = [
        {
            "id": milestone.get("id"),
            "sub_question_id": milestone.get("sub_question_id"),
            "label": milestone.get("label"),
            "status": milestone.get("status"),
            "assistance": milestone.get("assistance"),
        }
        for milestone in state.get("milestones") or []
        if isinstance(milestone, dict)
    ]
    evidence = [
        {
            "id": item.get("id"),
            "milestone_id": item.get("milestone_id"),
            "claim": item.get("claim"),
            "kind": item.get("kind"),
            "status": item.get("status"),
            "assistance": item.get("assistance"),
        }
        for item in state.get("student_evidence") or []
        if isinstance(item, dict)
    ]
    taught = [
        {"claim": item.get("claim"), "milestone_id": item.get("milestone_id")}
        for item in state.get("taught_claims") or []
        if isinstance(item, dict)
    ]
    pending = state.get("pending_interaction")
    pending_public = None
    if isinstance(pending, dict) and pending.get("form"):
        public_spec = pending.get("spec")
        pending_public = {
            "form": pending.get("form"),
            "prompt": pending.get("prompt"),
            "spec": _strip_private(public_spec if isinstance(public_spec, dict) else {}),
            "allow_text_fallback": bool(pending.get("allow_text_fallback", True)),
        }
    return {
        "engine": ENGINE,
        "schema_version": SCHEMA_VERSION,
        "problem": {
            "revision": problem.get("revision", 1),
            "text": problem.get("text", ""),
            "sub_questions": copy.deepcopy(problem.get("sub_questions") or []),
            "image_sha256": problem.get("image_sha256"),
        },
        "mode": state.get("mode"),
        "status": state.get("status"),
        "focus": state.get("focus"),
        "active_method": state.get("active_method"),
        "milestones": milestones,
        "student_evidence": evidence,
        "taught_claims": taught,
        "open_questions": list(state.get("open_questions") or []),
        "pending_interaction": pending_public,
        "summary": state.get("summary"),
        "disclosure": copy.deepcopy(state.get("disclosure") or {}),
        "budget": copy.deepcopy(state.get("budget") or {}),
    }


__all__ = [
    "ASSISTANCE_LEVELS",
    "ENGINE",
    "EVIDENCE_KINDS",
    "EVIDENCE_STATUSES",
    "MILESTONE_STATUSES",
    "RECENT_TURNS_LIMIT",
    "SCHEMA_VERSION",
    "TOOL_LIMIT_PER_TURN",
    "TURNS_LIMIT",
    "add_evidence",
    "evaluate_finish",
    "load_state",
    "mark_revealed",
    "new_state",
    "normalize_claim",
    "persist_payload",
    "public_snapshot",
    "record_step_outcome",
    "record_taught",
    "seed_milestones",
    "set_milestones",
]
