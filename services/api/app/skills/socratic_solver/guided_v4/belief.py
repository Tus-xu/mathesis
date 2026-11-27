"""v4 求解信念（solution_belief）转换。

后台整题求解产出 ``solve_plan["steps"]``（assertion / reason / verified）。本模块只
把这些证据转成 claim 图：教学顺序由当轮 move 引擎在线决定，**不保留 step_no**，
也不把 steps 的先后当成教学顺序；``depends_on`` 只在求解结果显式给出依赖时映射为
claim id。

claim 字段契约（spec §2）：

    id / sub_question_id / statement / depends_on / verified /
    verification / source_spans / domain

goals 由题面小问派生，``required_claim_ids`` 按 ``sub_question_id`` 或 ``anchor``
归属；无法归属的 claim 保持 ``sub_question_id=None``，不猜测。
"""

from __future__ import annotations

import re
from typing import Any

from .verification import VERIFICATION_MODE, verify_claims

# verification 只接受 spec 声明的四种口径；无法确认时如实记 unresolved，
# 不因为 ``verified=True`` 就编造 sympy/substitution 等方法。
_VERIFICATION_KINDS = frozenset(
    {"sympy", "substitution", "sample", "self_consistency", "unresolved"}
)
_GOAL_KINDS = frozenset({"establish", "derive", "verify", "reflect"})
# 与 spec §5.1 一致：同一目标最多 4 个计费动作。budget.py 是账本实现方，
# 这里只给 belief 的 goal 一个初始上限，最终以预算账本为准。
_GOAL_MAX_MOVES = 4

_STEP_REF_RE = re.compile(r"^(?:c|s|step)[_\-\s]?(\d+)$", re.IGNORECASE)


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return bool(value)


def _sub_question_id(step: dict, sub_questions: list[dict]) -> Any:
    """按显式 sub_question_id / anchor 归属；只有一个子问时唯一归属。"""
    for key in ("sub_question_id", "sub_question", "qid"):
        raw = step.get(key)
        if raw is None or raw == "":
            continue
        raw_s = str(raw)
        for sq in sub_questions:
            if str(sq.get("id")) == raw_s:
                return sq.get("id")
    anchor = step.get("anchor")
    if anchor not in (None, ""):
        for sq in sub_questions:
            if sq.get("anchor") == anchor:
                return sq.get("id")
    if len(sub_questions) == 1:
        return sub_questions[0].get("id")
    return None


def _source_spans(step: dict) -> list[str]:
    for key in ("source_spans", "source_span", "spans"):
        raw = step.get(key)
        if raw is None:
            continue
        if isinstance(raw, str):
            return [raw] if raw.strip() else []
        if isinstance(raw, (list, tuple, set)):
            return [str(item) for item in raw if str(item).strip()]
    return []


def _verification(step: dict, verified: bool) -> str:
    if not verified:
        return "unresolved"
    raw = str(step.get("verification") or "").strip().lower()
    # solver 单路成稿 + 自洽检查是当前内核的验证口径；不冒充 sympy
    return raw if raw in _VERIFICATION_KINDS else "self_consistency"


def _statement(step: dict) -> str:
    statement = str(step.get("assertion") or "").strip()
    if not statement:
        statement = str(step.get("reason") or "").strip()
    return statement


def _domain(step: dict) -> str:
    return str(step.get("domain") or step.get("kp_name") or step.get("kp_code") or "").strip()


def _dep_claim_id(raw: Any, claim_ids: list[str]) -> str | None:
    """把显式 step 引用（1-based int / "2" / "s2" / "c2"）转成 claim id。

    step 编号只作为输入引用被消化，绝不作为 claim 字段或教学顺序输出。
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        index = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if text in claim_ids:
            return text
        match = re.fullmatch(r"(\d+)", text) or _STEP_REF_RE.fullmatch(text)
        if match is None:
            return None
        index = int(match.group(1))
    else:
        return None
    if 1 <= index <= len(claim_ids):
        return claim_ids[index - 1]
    return None


def _goal_text(sub_question: dict) -> str:
    return str(sub_question.get("text") or sub_question.get("label") or "").strip()


def build_belief(solve_plan: dict, sub_questions: list[dict]) -> dict:
    """把 ``solve_plan["steps"]`` 转成 claim 图 + 按小问派生的 goals。

    - 输出 claim 不含 ``step_no`` / 顺序字段；
    - 声明了 ``sub_question_id`` 或 ``anchor`` 的 step 归到对应小问；
    - 只有一个子问时全部 claim 归它；多个子问且无法匹配时不猜测归属；
    - 无有效 steps 时 status=failed（调用方可保留旧 claim 并标降级）。
    """
    plan = solve_plan if isinstance(solve_plan, dict) else {}
    raw_steps = plan.get("steps") or []
    subs = [sq for sq in (sub_questions or []) if isinstance(sq, dict)]
    # 单路 solver 的 verified 可能为 False，但 consistency=True 表示自洽检查通过
    plan_verified = _as_bool(plan.get("verified")) or _as_bool(plan.get("consistency"))

    rows: list[dict] = []
    for step in raw_steps:
        if not isinstance(step, dict):
            continue
        statement = _statement(step)
        if not statement:
            continue
        # 单步未显式标注时继承整题 verified（solver 成稿即采信；不把整题成功拆成假单步）
        verified = _as_bool(step.get("verified")) if "verified" in step else plan_verified
        rows.append(
            {
                "sub_question_id": _sub_question_id(step, subs),
                "statement": statement,
                "verified": verified,
                "verification": _verification(step, verified),
                "source_spans": _source_spans(step),
                "domain": _domain(step),
                "_raw_depends_on": step.get("depends_on"),
            }
        )

    claims: list[dict] = []
    claim_ids: list[str] = []
    for index, row in enumerate(rows, start=1):
        claim_id = f"c{index}"
        claim_ids.append(claim_id)
        claims.append(
            {
                "id": claim_id,
                "sub_question_id": row["sub_question_id"],
                "statement": row["statement"],
                "depends_on": [],
                "verified": row["verified"],
                "verification": row["verification"],
                "source_spans": row["source_spans"],
                "domain": row["domain"],
            }
        )

    for claim, row in zip(claims, rows, strict=True):
        raw_deps = row["_raw_depends_on"] or []
        if isinstance(raw_deps, (str, int)):
            raw_deps = [raw_deps]
        mapped: list[str] = []
        for raw in raw_deps:
            dep = _dep_claim_id(raw, claim_ids)
            if dep and dep != claim["id"] and dep not in mapped:
                mapped.append(dep)
        claim["depends_on"] = mapped

    goals: list[dict] = []
    for index, sq in enumerate(subs, start=1):
        sq_id = sq.get("id")
        required = [c["id"] for c in claims if c["sub_question_id"] == sq_id]
        kind = str(sq.get("kind") or "establish").strip().lower()
        if kind not in _GOAL_KINDS:
            kind = "establish"
        goals.append(
            {
                "id": f"g{index}",
                "sub_question_id": sq_id,
                "label": str(sq.get("label") or ""),
                "text": _goal_text(sq),
                "kind": kind,
                "required_claim_ids": required,
                "status": "pending",
                "moves_used": 0,
                "max_moves": _GOAL_MAX_MOVES,
                "evidence": [],
            }
        )

    # 当前为 no-op 的模型自洽策略；后续 SymPy/交叉验证在此接入，
    # 前端已按 claim["verification"] 显示对应标签。
    claims = verify_claims(claims, solve_plan=plan)

    verified_by_id = {c["id"]: c["verified"] for c in claims}
    all_verified = bool(claims) and all(c["verified"] for c in claims)
    goals_complete = all(
        goal["required_claim_ids"]
        and all(verified_by_id.get(cid, False) for cid in goal["required_claim_ids"])
        for goal in goals
    )
    if not claims:
        status = "failed"
    elif all_verified and goals_complete:
        status = "ready"
    elif any(c["verified"] for c in claims):
        status = "partial"
    else:
        status = "pending"

    return {
        "status": status,
        "version": 1,
        "verification_mode": VERIFICATION_MODE,
        "claims": claims,
        "goals": goals,
    }


def readiness(belief: dict, goal: dict) -> bool:
    """当前目标是否已有可推进的证据。

    已 ``done`` 的目标直接就绪；``blocked`` 目标不就绪；其余目标要求
    ``required_claim_ids`` 全部存在且 verified。没有必需 claim 的目标不假装就绪。
    """
    if not isinstance(belief, dict) or not isinstance(goal, dict):
        return False
    status = str(goal.get("status") or "pending").lower()
    if status == "done":
        return True
    if status == "blocked":
        return False
    required = [cid for cid in (goal.get("required_claim_ids") or []) if cid]
    if not required:
        return False
    claims = {
        c.get("id"): c
        for c in (belief.get("claims") or [])
        if isinstance(c, dict) and c.get("id")
    }
    return all(bool(claims.get(cid, {}).get("verified")) for cid in required)
