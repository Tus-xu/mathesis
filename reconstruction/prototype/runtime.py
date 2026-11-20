"""R4 executable prototype for runtime link spec rls-1.2.

Scope: conic prerequisite detour, function fast path, strict mastery,
and failure-chain detection (guess without reason/transfer, fastpath
transfer failure). No production imports and no network calls.
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any


# ---------------------------------------------------------------- enums

class State:
    INTAKE = "INTAKE"
    DIAGNOSE = "DIAGNOSE"
    STRATEGY = "STRATEGY"
    PREREQ_PROBE = "PREREQ_PROBE"
    FILL = "FILL"
    VERIFY = "VERIFY"
    L4 = "L4"
    FAST_LANE = "FAST_LANE"
    DOWNGRADE = "DOWNGRADE"
    SELF_SOLVE_AUDIT = "SELF_SOLVE_AUDIT"
    SETTLE = "SETTLE"
    SAFE_EXIT = "SAFE_EXIT"


CONSTRUCTIVE_FORMS = {"assemble", "cloze"}
GUESS_FORMS = {"binary", "choice", "triage", "multi_select"}
ACTIVE_ONLY_FORMS = {
    "binary", "choice", "triage", "multi_select",
    "numline", "figure_probe", "sequence", "restate", "selfex",
}
GAP_MIS = {"concept", "formula", "logic"}


# ---------------------------------------------------------------- state store

WRITER_MAP = {
    "intake": [
        "problem.problem_id", "problem.problem_hash", "problem.source",
        "problem.solve_state", "problem.placement_required",
        "problem.difficulty_prior", "problem.dp_plan", "problem.transfer_spec",
    ],
    "profile_adapter": ["strategy_params"],
    "diagnoser": ["problem.dp_cap", "cognitive.p_prior", "cognitive.prereq_risk",
                  "fastpath.eligible"],
    "judge_gateway": ["form", "cognitive.placement_verdict", "welfare.self_report"],
    "form_router": ["scaffold.form_current", "input_budget"],
    "scaffolder": [
        "scaffold.level", "scaffold.turn_level", "scaffold.hint_ledger",
        "scaffold.hint_count_total", "scaffold.reveal_flag",
        "scaffold.l4_postcheck", "scaffold.form_failure_count",
        "scaffold.cx_result",
    ],
    "counter": [
        "scaffold.invalid_streak", "scaffold.valid_fail_streak",
        "scaffold.valid_attempt_count", "scaffold.same_wrong_signature_streak",
        "scaffold.independent_streak", "scaffold.hint_this_turn",
        "scaffold.dp_rounds", "scaffold.dp_attempt_no", "scaffold.dp_hint_count",
        "scaffold.form_fail_streak", "scaffold.select_streak",
        "scaffold.tap_turns", "scaffold.constructive_turns",
        "scaffold.last_verdict", "scaffold.last_wrong_signature",
        "welfare.affect_neg_hits", "welfare.skip_count",
        "welfare.frustration_score", "welfare.dwell_ratio",
        "welfare.baseline_calibrated", "prerequisite.post_bridge_attempts",
        "audit.noop_streak", "audit.judge_fault_count",
    ],
    "prereq": [
        "prerequisite.active", "prerequisite.attribution", "prerequisite.gap_signal",
        "prerequisite.gap_kp", "prerequisite.repair_kind",
        "prerequisite.gap_edge_type", "prerequisite.depth",
        "prerequisite.fill_attempt", "prerequisite.blocked_kps",
        "prerequisite.excluded_kps", "prerequisite.material_available",
        "prerequisite.verify_template_exists", "prerequisite.teach_done",
        "prerequisite.check_spec", "prerequisite.check_form",
        "prerequisite.origin_dp_detour_count", "prerequisite.return_frame",
        "prerequisite.return_mode", "prerequisite.detour_lease",
        "prerequisite.reentry_count", "prerequisite.input_cost",
        "prerequisite.prereq_unclosed", "prerequisite.form_mismatch",
        "prerequisite.unlearned", "prerequisite.probe_confirmed",
    ],
    "verifier": ["prerequisite.verify"],
    "evidence_ledger": [
        "evidence.claim_tickets", "evidence.self_solve_audit",
        "evidence.transfer_pass_by_dp",
        "cognitive.misconception_hits", "cognitive.misconception_hypotheses",
        "cognitive.fragile_flag", "cognitive.guess_flag",
    ],
    "mastery_updater": [
        "cognitive.p_known", "cognitive.p_known_ci_hi", "cognitive.evidence_n",
        "evidence.mastery_ledger", "evidence.mastery_write_log",
        "evidence.pending_evidence", "evidence.kp_flags",
    ],
    "fastlane_ctl": ["fastpath"],
    "welfare_ctl": [
        "welfare.exit_signal", "welfare.exit_confirm", "welfare.exit_offer",
        "welfare.explicit_giveup", "welfare.giveup_confirm",
        "welfare.downgrade_state", "welfare.variant_id",
    ],
    "orchestrator": [
        "state", "problem.current_dp_id", "problem.dp_status",
        "problem.open_dp_count", "cognitive.evidence_tainted",
        "audit.state_version", "audit.turn_index", "audit.idle_rounds",
        "audit.session_timeout", "audit.evidence_gap_by_dp",
        "audit.signal_log", "audit.transition_log", "audit.rule_log",
        "audit.loop_guard", "audit.leak_events", "audit.replan_count",
        "audit.choice_serial_risk", "audit.exposure_only",
        "audit.transfer_unverified", "audit.ungrounded_decisions",
    ],
    "settler": ["audit.exit_reason", "audit.backlog_debt", "audit.false_gap_count"],
    "renderer": [],
}


class StateWriteDenied(RuntimeError):
    pass


def _allowed(role: str, path: str) -> bool:
    if role == "prereq" and (path == "prerequisite.verify"
                             or path.startswith("prerequisite.verify.")):
        return False
    for prefix in WRITER_MAP.get(role, []):
        if path == prefix or path.startswith(prefix + "."):
            return True
    return False


def _set_path(obj: dict, path: str, value: Any) -> None:
    parts = path.split(".")
    for part in parts[:-1]:
        obj = obj[part]
    obj[parts[-1]] = copy.deepcopy(value)


def _get_path(obj: dict, path: str, default: Any = None) -> Any:
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


@dataclass
class Patch:
    role: str
    path: str
    value: Any


class StateStore:
    def __init__(self, state: dict):
        self.state = state

    def commit(self, patches: list[Patch], event: dict | None = None) -> dict:
        for p in patches:
            if not _allowed(p.role, p.path):
                raise StateWriteDenied(f"{p.role} cannot write {p.path}")
        new_state = copy.deepcopy(self.state)
        for p in patches:
            _set_path(new_state, p.path, p.value)
        new_state["audit"]["state_version"] += 1
        self.state = new_state
        return new_state


# ---------------------------------------------------------------- problem / KG

@dataclass
class Node:
    kp_code: str
    name: str
    cognitive_type: str
    grain: str = "kc"
    difficulty_prior: float = 0.5
    teachability: dict = field(default_factory=dict)
    repair: dict = field(default_factory=dict)


@dataclass
class Edge:
    src: str
    dst: str
    weight: float = 0.8
    edge_type: str = "procedural"
    status: str = "approved"
    verified_at: str | None = "2026-10-20"


class KG:
    def __init__(self, nodes: dict[str, Node], edges: list[Edge]):
        self.nodes = nodes
        self.edges = edges
        self.version = "kg-rls-1.2-fixture"

    def ancestors(self, kp: str, max_depth: int = 2) -> list[tuple[int, Edge]]:
        out: list[tuple[int, Edge]] = []
        frontier = [(kp, 0)]
        seen = {kp}
        while frontier:
            cur, depth = frontier.pop(0)
            if depth >= max_depth:
                continue
            for e in self.edges:
                if e.src == cur and e.dst not in seen:
                    out.append((depth + 1, e))
                    seen.add(e.dst)
                    frontier.append((e.dst, depth + 1))
        return out


@dataclass
class DpSpec:
    dp_id: str
    target_kp: str
    criterion_kind: str
    subgoal: str
    l0_form: dict
    transfer_spec: dict | None = None
    s9_reason: dict | None = None
    s9_transfer: dict | None = None
    t2_cap: int = 0
    reveals_downstream: bool = True


@dataclass
class Problem:
    problem_id: str
    difficulty_prior: float
    dp_plan: list[DpSpec]
    kg: KG | None = None
    fastpath_confirm: dict | None = None
    fastpath_transfer: dict | None = None
    final_transfer: dict | None = None
    p_prior: dict = field(default_factory=dict)
    p_known: dict = field(default_factory=dict)
    evidence_n: dict = field(default_factory=dict)
    profile: dict = field(default_factory=dict)


# ---------------------------------------------------------------- judging

def norm(s: Any) -> str:
    text = str(s).strip().lower()
    text = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", text)
    text = text.replace("−", "-").replace("×", "*").replace("÷", "/")
    text = text.replace("**", "^").replace("{", "").replace("}", "")
    text = text.replace(" ", "").replace("\\", "")
    return text


def _num_equal(a: Any, b: Any) -> bool:
    try:
        fa, fb = Fraction(str(a)), Fraction(str(b))
        return fa == fb
    except (ValueError, ZeroDivisionError):
        try:
            return abs(float(a) - float(b)) <= 1e-6
        except (ValueError, TypeError):
            return False


def _value_equal(value: Any, accept: list[Any]) -> bool:
    for cand in accept:
        if _num_equal(value, cand) or norm(value) == norm(cand):
            return True
    return False


def _interval_set(text: str) -> set[tuple[float, float, bool, bool]]:
    text = norm(text).replace("∞", "inf").replace("u", "∪")
    out: set[tuple[float, float, bool, bool]] = set()
    for part in re.split(r"∪|\+", text):
        part = part.strip()
        m = re.fullmatch(r"([\[(])([^,]+),([^\])]+)([\])])", part)
        if not m:
            continue
        lo_s, hi_s = m.group(2), m.group(3)
        lo = float("-inf") if lo_s in {"-inf", "-∞"} else float(Fraction(lo_s))
        hi = float("inf") if hi_s in {"inf", "∞"} else float(Fraction(hi_s))
        out.add((lo, hi, m.group(1) == "[", m.group(4) == "]"))
    return out


def _interval_equal(value: Any, accept: list[Any], closure_equiv: bool) -> bool:
    got = _interval_set(str(value))
    for cand in accept:
        want = _interval_set(str(cand))
        if got == want:
            return True
        if closure_equiv:
            got_open = {(a, b) for a, b, _, _ in got}
            want_open = {(a, b) for a, b, _, _ in want}
            if got_open == want_open:
                return True
    return False


@dataclass
class Signal:
    form: str
    verdict: str
    verdict_source: str = "deterministic"
    reason_correct: bool = False
    signature: str = ""
    form_failure: str = "none"
    misconception_id: str | None = None


def judge(form_spec: dict, payload: dict) -> Signal:
    form = form_spec["form"]
    truth = form_spec.get("truth", {})
    if form == "teach_card":
        return Signal(form=form, verdict="no_score")
    if form == "attribution_probe":
        return Signal(form=form, verdict="no_score")
    if form == "cloze":
        mode = truth.get("mode", "all")
        if mode == "set":
            values = payload.get("values", [])
            want = truth.get("values", [])
            ok = len(values) == len(want) and all(
                any(_num_equal(v, w) or norm(v) == norm(w) for w in want) for v in values
            )
            sig = "" if ok else norm("|".join(str(v) for v in values))
            return Signal(form=form, verdict="correct" if ok else "wrong", signature=sig)
        blanks = truth.get("blanks", {})
        results = {}
        wrong = []
        for key, accept in blanks.items():
            val = payload.get("values", {}).get(key, "")
            if truth.get("interval"):
                ok = _interval_equal(
                    val, accept, truth.get("endpoint_closure_equiv", False)
                )
            else:
                ok = _value_equal(val, accept)
            results[key] = ok
            if not ok:
                wrong.append(str(val))
        if all(results.values()):
            verdict = "correct"
        elif any(results.values()):
            verdict = "partial"
        else:
            verdict = "wrong"
        return Signal(form=form, verdict=verdict, signature=norm("|".join(sorted(wrong))))
    if form == "assemble":
        accept = truth.get("accept", [])
        value = payload.get("expression", "")
        ok = any(norm(value) == norm(c) for c in accept)
        return Signal(form=form, verdict="correct" if ok else "wrong",
                      signature="" if ok else norm(value))
    if form == "binary":
        ok = payload.get("option_id") == truth.get("correct_option")
        reason_ok = payload.get("reason_option_id") == truth.get("correct_reason")
        return Signal(form=form, verdict="correct" if ok else "wrong",
                      reason_correct=reason_ok,
                      signature="" if ok else str(payload.get("option_id")))
    if form == "sequence":
        ok = payload.get("order") == truth.get("order")
        reason_ok = payload.get("reason_option_id") == truth.get("correct_reason")
        return Signal(form=form, verdict="correct" if ok else "wrong",
                      reason_correct=reason_ok,
                      signature="" if ok else norm("|".join(payload.get("order", []))))
    if form == "selfex":
        ok = payload.get("option_id") == truth.get("correct_option")
        return Signal(form=form, verdict="correct" if ok else "wrong",
                      reason_correct=ok,
                      signature="" if ok else str(payload.get("option_id")))
    if form == "numline":
        ok = _interval_equal(payload.get("value", ""), truth.get("accept", []),
                             truth.get("endpoint_closure_equiv", False))
        return Signal(form=form, verdict="correct" if ok else "wrong",
                      signature="" if ok else norm(payload.get("value", "")))
    return Signal(form=form, verdict="clarification", verdict_source="none",
                  form_failure="unparsed")


# ---------------------------------------------------------------- renderer

class TemplateRenderer:
    """Only renders a pre-selected action; never chooses one."""

    def __init__(self):
        self.intents: list[dict] = []

    def render(self, intent: dict) -> str:
        self.intents.append(copy.deepcopy(intent))
        slots = intent.get("slots", {})
        return slots.get("prompt", "")


class ForbiddenRenderer:
    """Test double: fails if the runtime asks the renderer to decide anything."""

    def __init__(self):
        self.intents: list[dict] = []

    def render(self, intent: dict) -> str:
        self.intents.append(copy.deepcopy(intent))
        if "choose" in intent.get("action", "") or "decide" in intent.get("action", ""):
            raise AssertionError("renderer must not choose actions")
        return intent.get("slots", {}).get("prompt", "")


# ---------------------------------------------------------------- initial state

def _initial_state(problem: Problem, profile: dict) -> dict:
    dp_status = {dp.dp_id: "open" for dp in problem.dp_plan}
    first = problem.dp_plan[0].dp_id
    p_known = {**problem.p_known}
    evidence_n = {**problem.evidence_n}
    return {
        "schema_version": "rls-1.2",
        "state": State.INTAKE,
        "problem": {
            "problem_id": problem.problem_id,
            "problem_hash": f"hash-{problem.problem_id}",
            "source": "manual",
            "solve_state": "ready",
            "placement_required": False,
            "difficulty_prior": problem.difficulty_prior,
            "dp_plan": [
                {
                    "dp_id": dp.dp_id,
                    "target_kp": dp.target_kp,
                    "criterion_kind": dp.criterion_kind,
                    "subgoal": dp.subgoal,
                    "l0_form": dp.l0_form,
                    "transfer_spec": dp.transfer_spec,
                    "s9_reason": dp.s9_reason,
                    "s9_transfer": dp.s9_transfer,
                    "t2_cap": dp.t2_cap,
                    "reveals_downstream": dp.reveals_downstream,
                }
                for dp in problem.dp_plan
            ],
            "dp_cap": len(problem.dp_plan),
            "current_dp_id": first,
            "open_dp_count": len(problem.dp_plan),
            "dp_status": dp_status,
            "transfer_spec": {
                dp.dp_id: dp.transfer_spec for dp in problem.dp_plan if dp.transfer_spec
            },
        },
        "cognitive": {
            "p_prior": {**problem.p_prior},
            "prereq_risk": False,
            "placement_verdict": "none",
            "p_known": p_known,
            "p_known_ci_hi": {k: min(1.0, v + 0.5) for k, v in p_known.items()},
            "evidence_n": evidence_n,
            "fragile_flag": False,
            "guess_flag": False,
            "misconception_hits": {},
            "misconception_hypotheses": [],
            "evidence_tainted": {},
        },
        "scaffold": {
            "level": 0,
            "turn_level": 0,
            "hint_ledger": [],
            "hint_count_total": 0,
            "dp_hint_count": 0,
            "invalid_streak": 0,
            "valid_fail_streak": 0,
            "valid_attempt_count": 0,
            "same_wrong_signature_streak": 0,
            "independent_streak": 0,
            "hint_this_turn": False,
            "dp_rounds": 0,
            "dp_attempt_no": 0,
            "reveal_flag": False,
            "l4_postcheck": None,
            "form_current": None,
            "form_failure_count": {},
            "form_fail_streak": 0,
            "cx_result": "none",
            "select_streak": 0,
            "tap_turns": 0,
            "constructive_turns": 0,
            "last_verdict": None,
            "last_wrong_signature": "",
        },
        "prerequisite": {
            "active": False,
            "attribution": {},
            "gap_signal": {"I": 0, "K": 0, "S": 0, "P": 0, "n": 0, "vetoed_by": []},
            "gap_kp": None,
            "repair_kind": None,
            "gap_edge_type": "unknown",
            "depth": 0,
            "fill_attempt": 0,
            "blocked_kps": [],
            "excluded_kps": [],
            "material_available": False,
            "verify_template_exists": False,
            "teach_done": False,
            "check_spec": None,
            "check_form": None,
            "origin_dp_detour_count": {},
            "probe_confirmed": False,
            "verify": {
                "check_pass": False, "transfer_pass": False, "reentry_pass": False,
                "failed_gates": 0, "check_attempt_no": 0, "transfer_attempt_no": 0,
                "reentry_attempt_no": 0, "verify_pass": False,
            },
            "return_frame": [],
            "return_mode": "none",
            "detour_lease": {"entry_turn": None, "expires_turn": None,
                             "origin_dp": None, "status": "none"},
            "reentry_count": {},
            "post_bridge_attempts": 0,
            "input_cost": {"chars": 0, "taps": 0, "turns": 0},
            "prereq_unclosed": False,
            "form_mismatch": False,
            "unlearned": False,
        },
        "fastpath": {
            "eligible": False,
            "state": "none",
            "armed": False,
            "confirm_verdict": "none",
            "reason_correct": False,
            "transfer_pass": False,
            "skipped": [],
            "fallback_count": 0,
            "audit": {},
        },
        "welfare": {
            "affect_neg_hits": 0,
            "skip_count": 0,
            "frustration_score": 0,
            "dwell_ratio": 0.0,
            "baseline_calibrated": False,
            "self_report": {"matched": False, "kp_anchor": None, "text_hash": ""},
            "exit_signal": False,
            "exit_confirm": False,
            "exit_offer": False,
            "explicit_giveup": False,
            "giveup_confirm": False,
            "downgrade_state": "none",
            "variant_id": None,
        },
        "strategy_params": {
            "guidance_granularity": 0.5,
            "representation_weight": {},
            "hint_withdraw_threshold": 2,
            "prereq_depth": 2,
            "frustration_threshold": 3,
            "accessibility_mode": "pointer",
        },
        "input_budget": {
            "t0_turns": 0, "t1_turns": 0, "t2_turns": 0,
            "t2_dp_used": {}, "session_t2_ratio": 0.0,
            "target": {"t0": 0.55, "t1": 0.30, "t2": 0.15},
        },
        "form": {
            "turn_id": None, "dp_id": None, "criterion_id": None,
            "form": None, "form_family": None, "tax_tier": None,
            "icap_claim": None, "verdict": None, "verdict_source": "none",
            "form_failure": "none", "spent_ms": 0, "edit_count": 0,
            "switch_count": 0, "trial_count": 0, "moved": False,
            "reason_option_id": None, "reason_correct": False,
            "student_ack": False, "wrong_value_signature": "",
            "misconception_id": None, "leak_check": "none",
        },
        "evidence": {
            "claim_tickets": [],
            "self_solve_audit": {"selfex_pass": False, "transfer_pass": False,
                                 "fail_count": 0, "verdict": "none"},
            "mastery_ledger": {},
            "mastery_write_log": [],
            "pending_evidence": [],
            "transfer_pass_by_dp": {},
            "kp_flags": {},
        },
        "audit": {
            "state_version": 0,
            "turn_index": 0,
            "idle_rounds": 0,
            "session_timeout": False,
            "evidence_gap_by_dp": {},
            "signal_log": [],
            "transition_log": [],
            "rule_log": [],
            "loop_guard": {"state_repeat": 0, "detour_reentries": 0,
                           "l4_returns": 0, "fastpath_fallbacks": 0},
            "judge_fault_count": 0,
            "noop_streak": 0,
            "exit_reason": None,
            "backlog_debt": 0,
            "false_gap_count": 0,
            "leak_events": [],
            "replan_count": 0,
            "choice_serial_risk": False,
            "exposure_only": False,
            "transfer_unverified": False,
            "ungrounded_decisions": [],
        },
        "strategy_profile": profile,
    }


# ---------------------------------------------------------------- orchestrator

class Orchestrator:
    def __init__(self, problem: Problem, renderer=None, profile: dict | None = None):
        self.problem = problem
        self.renderer = renderer or TemplateRenderer()
        self.store = StateStore(_initial_state(problem, profile or {}))
        self.current_form: dict | None = None
        self.phase: str | None = None
        self.done = False
        self._last_signal: Signal | None = None
        self._s9_phase: str | None = None
        self.fastpath = problem.fastpath_confirm is not None

    # -------- public API

    @property
    def state(self) -> dict:
        return self.store.state

    def start(self) -> dict:
        s = self.state
        first = s["problem"]["dp_plan"][0]
        patches = [
            Patch("orchestrator", "state", State.STRATEGY),
            Patch("orchestrator", "audit.transition_log",
                  s["audit"]["transition_log"] + [self._event("T01", "S0→S1", "TRANSITION")]),
            Patch("orchestrator", "audit.turn_index", 1),
        ]
        self.store.commit(patches)
        if self.fastpath and self._fastpath_eligible():
            self._apply("T02", [
                Patch("orchestrator", "state", State.FAST_LANE),
                Patch("fastlane_ctl", "fastpath.eligible", True),
                Patch("fastlane_ctl", "fastpath.state", "confirming"),
                Patch("fastlane_ctl", "fastpath.armed", True),
                Patch("fastlane_ctl", "fastpath.audit", {
                    "eligible_inputs": {
                        "dp_count": len(self.state["problem"]["dp_plan"]),
                        "p_prior": self.problem.p_prior.get(first["dp_id"], 0),
                        "difficulty_prior": self.problem.difficulty_prior,
                    },
                    "FASTPATH_UNVERIFIED": True,
                }),
            ], "enter_fast_lane")
            return self._issue(self.problem.fastpath_confirm, first["dp_id"], "fastpath_confirm")
        self._apply("T04", [
            Patch("orchestrator", "state", State.STRATEGY),
        ], "enter_strategy")
        return self._issue(first["l0_form"], first["dp_id"], "l0")

    def submit(self, payload: dict) -> dict:
        if self.done:
            return self._turn("会话已结束", None, True)
        s = self.state
        lease = s["prerequisite"]["detour_lease"]
        if (s["state"] in {State.PREREQ_PROBE, State.FILL, State.VERIFY}
                and lease.get("status") in {"probing", "filling", "verifying"}
                and lease.get("expires_turn") is not None
                and s["audit"]["turn_index"] > lease["expires_turn"]):
            return self._detour_expire(self._current_dp())
        form = self.current_form
        if form is None:
            raise RuntimeError("no active form")
        form_name = form["form"]
        if form_name == "teach_card":
            return self._handle_fill(payload)
        if form_name == "attribution_probe":
            return self._handle_attribution(payload)
        signal = judge(form, payload)
        self._last_signal = signal
        self._turn_counter(signal, payload)
        return self._dispatch(signal)

    def to_json(self) -> str:
        return json.dumps(self.state, ensure_ascii=False, indent=2)

    # -------- patches / events

    def _event(self, rule_id: str, action: str, rule_type: str,
               preconditions: list[dict] | None = None,
               patches: list[Patch] | None = None) -> dict:
        s = self.state
        return {
            "event_id": f"evt-{uuid.uuid4().hex[:8]}",
            "session_id": self.problem.problem_id,
            "turn_id": s["audit"]["turn_index"],
            "state_version_before": s["audit"]["state_version"],
            "state_version_after": s["audit"]["state_version"] + 1,
            "rule_id": rule_id,
            "rule_type": rule_type,
            "state_from": s["state"],
            "state_to": _get_path(s, "state"),
            "action": action,
            "preconditions": preconditions or [{"name": "rule_matched", "ok": True}],
            "patches": [{"role": p.role, "path": p.path} for p in (patches or [])],
            "writer_roles": sorted({p.role for p in (patches or [])}),
            "spec_version": "rls-1.2",
            "kg_version": self.problem.kg.version if self.problem.kg else None,
        }

    def _apply(self, rule_id: str, patches: list[Patch], action: str,
               rule_type: str = "TRANSITION") -> None:
        state = self.state
        event = self._event(rule_id, action, rule_type, patches=patches)
        if any(p.path == "state" for p in patches):
            event["state_to"] = next(p.value for p in patches if p.path == "state")
        all_patches = list(patches) + [
            Patch("orchestrator", "audit.transition_log",
                  state["audit"]["transition_log"] + [event]),
            Patch("orchestrator", "audit.rule_log",
                  state["audit"]["rule_log"] + [{
                      "rule_id": rule_id,
                      "inputs": {"state": state["state"], "turn": state["audit"]["turn_index"]},
                      "action": action,
                      "patches": [p.path for p in patches],
                  }]),
        ]
        self.store.commit(all_patches)

    def _issue(self, form_spec: dict, dp_id: str, phase: str) -> dict:
        if not form_spec:
            raise RuntimeError(f"no form spec for {phase}")
        self.current_form = {**form_spec, "dp_id": dp_id, "phase": phase}
        self.phase = phase
        level = self.state["scaffold"]["level"]
        level = max(level, 0)
        patches = [
            Patch("form_router", "scaffold.form_current", form_spec["form"]),
            Patch("scaffolder", "scaffold.turn_level", level),
            Patch("counter", "scaffold.dp_rounds", self.state["scaffold"]["dp_rounds"] + 1),
            Patch("counter", "scaffold.hint_this_turn", level > 0),
        ]
        if level > 0:
            patches += [
                Patch("counter", "scaffold.dp_hint_count",
                      self.state["scaffold"]["dp_hint_count"] + 1),
                Patch("scaffolder", "scaffold.hint_ledger",
                      self.state["scaffold"]["hint_ledger"] + [{
                          "turn_id": self.state["audit"]["turn_index"],
                          "level": level,
                          "before_attempt": True,
                      }]),
            ]
        self._apply("ISSUE_FORM", patches, "issue_form", "ACTION")
        public = {k: v for k, v in form_spec.items() if k != "truth"}
        text = self.renderer.render({
            "action": "issue_form",
            "slots": {"prompt": form_spec.get("prompt", ""), "phase": phase},
        })
        return self._turn(text, public, False)

    def _turn(self, text: str, form: dict | None, done: bool) -> dict:
        return {
            "text": text,
            "form": form,
            "state": self.state["state"],
            "done": done,
            "events": self.state["audit"]["transition_log"][-3:],
        }

    # -------- counters

    def _turn_counter(self, signal: Signal, payload: dict) -> None:
        s = self.state
        sc = s["scaffold"]
        correct = signal.verdict == "correct"
        invalid = signal.verdict in {"wrong", "partial", "skipped"}
        valid_fail = signal.verdict in {"wrong", "partial"}
        same_sig = (
            signal.verdict == "wrong"
            and signal.signature
            and signal.signature == sc.get("last_wrong_signature", "")
        )
        patches = [
            Patch("counter", "scaffold.dp_attempt_no", sc["dp_attempt_no"] + 1),
            Patch("counter", "scaffold.valid_attempt_count",
                  sc["valid_attempt_count"] + (1 if payload else 0)),
            Patch("counter", "scaffold.invalid_streak",
                  0 if correct else sc["invalid_streak"] + (1 if invalid else 0)),
            Patch("counter", "scaffold.valid_fail_streak",
                  0 if correct else sc["valid_fail_streak"] + (1 if valid_fail else 0)),
            Patch("counter", "scaffold.same_wrong_signature_streak",
                  sc["same_wrong_signature_streak"] + 1 if same_sig else (1 if signal.verdict == "wrong" else 0)),
            Patch("counter", "scaffold.independent_streak",
                  sc["independent_streak"] + 1 if correct and sc["turn_level"] == 0 and not sc["hint_this_turn"] else 0),
            Patch("counter", "scaffold.last_verdict", signal.verdict),
            Patch("counter", "scaffold.last_wrong_signature",
                  signal.signature if signal.verdict == "wrong" else ""),
            Patch("counter", "scaffold.hint_this_turn", False),
            Patch("counter", "welfare.frustration_score",
                  min(4, (0 if correct else sc["invalid_streak"] + 1)
                      + (2 if sc["invalid_streak"] + 1 >= 3 else 0))),
            Patch("judge_gateway", "form", {
                **s["form"],
                "turn_id": f"turn-{s['audit']['turn_index']}",
                "dp_id": self.current_form.get("dp_id"),
                "criterion_id": self.current_form.get("criterion_id"),
                "form": self.current_form.get("form"),
                "form_family": self.current_form.get("form"),
                "tax_tier": self.current_form.get("tax_tier", "T0"),
                "icap_claim": "constructive" if self.current_form.get("form") in CONSTRUCTIVE_FORMS else "active",
                "verdict": signal.verdict,
                "verdict_source": signal.verdict_source,
                "form_failure": signal.form_failure,
                "reason_correct": signal.reason_correct,
                "wrong_value_signature": signal.signature,
                "misconception_id": signal.misconception_id,
                "student_ack": bool(payload.get("student_ack")),
            }),
            Patch("orchestrator", "audit.signal_log",
                  s["audit"]["signal_log"] + [{
                      "turn_id": s["audit"]["turn_index"],
                      "payload": payload,
                      "judge_output": {
                          "verdict": signal.verdict,
                          "verdict_source": signal.verdict_source,
                          "signature": signal.signature,
                          "reason_correct": signal.reason_correct,
                      },
                      "form": self.current_form.get("form"),
                  }]),
            Patch("orchestrator", "audit.turn_index", s["audit"]["turn_index"] + 1),
        ]
        if payload.get("self_report"):
            patches.append(Patch("judge_gateway", "welfare.self_report", {
                "matched": True,
                "kp_anchor": payload.get("kp_anchor"),
                "text_hash": str(hash(payload["self_report"])),
            }))
        if (s["prerequisite"]["return_mode"] in {"clean", "scaffolded"}
                and self.phase == "l0"):
            patches.append(Patch("counter", "prerequisite.post_bridge_attempts",
                                 s["prerequisite"]["post_bridge_attempts"] + 1))
        self._apply("TURN_COUNTER", patches, "count_turn", "GUARD")

    # -------- dispatch

    def _dispatch(self, signal: Signal) -> dict:
        state = self.state["state"]
        if state == State.STRATEGY:
            return self._handle_strategy(signal)
        if state == State.PREREQ_PROBE:
            return self._handle_probe(signal)
        if state == State.VERIFY:
            return self._handle_verify(signal)
        if state == State.SELF_SOLVE_AUDIT:
            return self._handle_s9(signal)
        if state == State.FAST_LANE:
            return self._handle_fastlane(signal)
        if state == State.SETTLE:
            return self._handle_final(signal)
        return self._turn("状态未处理", None, False)

    def _handle_strategy(self, signal: Signal) -> dict:
        s = self.state
        dp = self._current_dp()
        if signal.verdict == "correct":
            active_without_reason = (
                signal.form in ACTIVE_ONLY_FORMS and not signal.reason_correct
                and (signal.form not in GUESS_FORMS
                     or not s["evidence"]["transfer_pass_by_dp"].get(dp["dp_id"], False))
            )
            if active_without_reason:
                return self._enter_s9(dp, signal)
            return self._advance(dp, signal)
        if signal.verdict in {"wrong", "partial", "skipped"}:
            if s["scaffold"]["invalid_streak"] >= 2 and not s["prerequisite"].get("attribution"):
                return self._issue_attribution(dp)
            if (s["scaffold"]["invalid_streak"] >= 2
                    and s["prerequisite"].get("attribution", {}).get("kind") == "prerequisite"):
                return self._enter_detour(dp, signal)
            return self._escalate(dp)
        return self._issue(dp["l0_form"], dp["dp_id"], "l0")

    def _issue_attribution(self, dp: dict) -> dict:
        spec = {
            "form": "attribution_probe",
            "prompt": "你觉得卡在哪里？",
            "options": [
                {"id": "prerequisite", "label": "前置知识不熟"},
                {"id": "current_step", "label": "这一步本身不会"},
                {"id": "format", "label": "看懂了但不会写"},
                {"id": "fatigue", "label": "太累了"},
            ],
            "tax_tier": "T0",
            "criterion_id": "attribution",
        }
        self._apply("A05", [
            Patch("prereq", "prerequisite.attribution", {}),
        ], "issue_attribution_probe", "ACTION")
        return self._issue(spec, dp["dp_id"], "attribution")

    def _handle_attribution(self, payload: dict) -> dict:
        s = self.state
        dp = self._current_dp()
        kind = payload.get("option_id", "unknown")
        patches = [
            Patch("prereq", "prerequisite.attribution", {
                "kind": kind, "source": "student",
                "evidence_turn": s["audit"]["turn_index"],
            }),
        ]
        if payload.get("self_report"):
            patches.append(Patch("judge_gateway", "welfare.self_report", {
                "matched": True,
                "kp_anchor": payload.get("kp_anchor"),
                "text_hash": str(hash(payload["self_report"])),
            }))
        self._apply("A05", patches, "record_attribution", "ACTION")
        if kind == "prerequisite":
            return self._enter_detour(dp, self._last_signal or Signal("attribution", "no_score"))
        return self._escalate(dp)

    def _enter_detour(self, dp: dict, signal: Signal) -> dict:
        s = self.state
        if s["prerequisite"]["origin_dp_detour_count"].get(dp["dp_id"], 0) >= 2:
            return self._escalate(dp)
        if (s["prerequisite"]["return_mode"] in {"clean", "scaffolded"}
                and s["prerequisite"]["post_bridge_attempts"] < 1):
            return self._escalate(dp)
        gap = self._locate_gap(dp, signal)
        if gap is None:
            return self._escalate(dp)
        node, depth, edge = gap
        if s["prerequisite"]["reentry_count"].get(node.kp_code, 0) >= 2:
            return self._escalate(dp)
        self._apply("T05", [
            Patch("orchestrator", "state", State.PREREQ_PROBE),
            Patch("prereq", "prerequisite.active", True),
            Patch("prereq", "prerequisite.gap_kp", node.kp_code),
            Patch("prereq", "prerequisite.repair_kind", "prerequisite"),
            Patch("prereq", "prerequisite.gap_edge_type", edge.edge_type),
            Patch("prereq", "prerequisite.depth", depth),
            Patch("prereq", "prerequisite.material_available", bool(node.teachability)),
            Patch("prereq", "prerequisite.verify_template_exists", bool(node.repair)),
            Patch("prereq", "prerequisite.gap_signal", self._gap_signal(dp, node)),
            Patch("prereq", "prerequisite.origin_dp_detour_count", {
                **s["prerequisite"]["origin_dp_detour_count"],
                dp["dp_id"]: s["prerequisite"]["origin_dp_detour_count"].get(dp["dp_id"], 0) + 1,
            }),
            Patch("prereq", "prerequisite.reentry_count", {
                **s["prerequisite"]["reentry_count"],
                node.kp_code: s["prerequisite"]["reentry_count"].get(node.kp_code, 0) + 1,
            }),
            Patch("prereq", "prerequisite.detour_lease", {
                "entry_turn": s["audit"]["turn_index"],
                "expires_turn": s["audit"]["turn_index"] + 8,
                "origin_dp": dp["dp_id"],
                "status": "filling",
            }),
            Patch("counter", "prerequisite.post_bridge_attempts", 0),
            Patch("prereq", "prerequisite.return_frame", [{
                "origin_dp_id": dp["dp_id"],
                "origin_step_no": 0,
                "anchor_text": dp["subgoal"],
                "level": s["scaffold"]["level"],
                "subgoal_spec": dp["subgoal"],
            }]),
            Patch("mastery_updater", f"evidence.kp_flags.{dp['target_kp']}", {
                "detoured": True, "downgraded": False,
                "revealed": False, "transfer_failed": False,
            }),
            Patch("counter", "scaffold.dp_hint_count", s["scaffold"]["dp_hint_count"] + 1),
        ], "open_detour", "TRANSITION")
        return self._issue(node.repair["probe"], dp["dp_id"], "probe")

    def _handle_probe(self, signal: Signal) -> dict:
        s = self.state
        dp = self._current_dp()
        if signal.verdict == "correct":
            self._apply("T06b", [
                Patch("orchestrator", "state", State.STRATEGY),
                Patch("prereq", "prerequisite.attribution", {
                    "kind": "current_step", "source": "system",
                    "evidence_turn": s["audit"]["turn_index"],
                }),
                Patch("scaffolder", "scaffold.level", min(3, s["scaffold"]["level"] + 1)),
                Patch("prereq", "prerequisite.active", False),
                Patch("prereq", "prerequisite.detour_lease", {
                    **s["prerequisite"]["detour_lease"], "status": "failed",
                }),
            ], "probe_disconfirmed", "TRANSITION")
            return self._issue(dp["l0_form"], dp["dp_id"], "l0")
        self._apply("T06", [
            Patch("orchestrator", "state", State.FILL),
            Patch("prereq", "prerequisite.probe_confirmed", True),
            Patch("prereq", "prerequisite.gap_signal", {
                **s["prerequisite"]["gap_signal"],
                "P": 1,
                "n": s["prerequisite"]["gap_signal"]["n"] + 1,
            }),
        ], "probe_confirmed", "TRANSITION")
        node = self.problem.kg.nodes[self.state["prerequisite"]["gap_kp"]]
        return self._issue(node.repair["teach"], dp["dp_id"], "teach")

    def _handle_fill(self, payload: dict) -> dict:
        s = self.state
        dp = self._current_dp()
        self._apply("A06b", [
            Patch("orchestrator", "state", State.VERIFY),
            Patch("prereq", "prerequisite.teach_done", True),
            Patch("prereq", "prerequisite.check_spec", {"ready": True}),
            Patch("prereq", "prerequisite.check_form", "cloze"),
            Patch("prereq", "prerequisite.fill_attempt",
                  s["prerequisite"]["fill_attempt"] + 1),
            Patch("counter", "scaffold.dp_hint_count", s["scaffold"]["dp_hint_count"] + 1),
        ], "teach_done", "ACTION")
        node = self.problem.kg.nodes[self.state["prerequisite"]["gap_kp"]]
        return self._issue(node.repair["check"], dp["dp_id"], "check")

    def _handle_verify(self, signal: Signal) -> dict:
        s = self.state
        dp = self._current_dp()
        node = self.problem.kg.nodes[s["prerequisite"]["gap_kp"]]
        phase = self.phase
        verify = s["prerequisite"]["verify"]
        if phase == "check":
            if signal.verdict == "correct":
                self._apply("T07", [
                    Patch("verifier", "prerequisite.verify.check_pass", True),
                    Patch("verifier", "prerequisite.verify.check_attempt_no", 1),
                ], "check_pass", "TRANSITION")
                return self._issue(node.repair["transfer"], dp["dp_id"], "transfer")
            self._apply("T09", [
                Patch("verifier", "prerequisite.verify.failed_gates", verify["failed_gates"] + 1),
                Patch("verifier", "prerequisite.verify.check_attempt_no", verify["check_attempt_no"] + 1),
                Patch("scaffolder", "scaffold.level", min(3, s["scaffold"]["level"] + 1)),
            ], "check_fail", "TRANSITION")
            if verify["failed_gates"] + 1 >= 2:
                return self._detour_expire(dp)
            return self._issue(node.repair["check"], dp["dp_id"], "check")
        if phase == "transfer":
            if signal.verdict == "correct":
                self._apply("T07", [
                    Patch("verifier", "prerequisite.verify.transfer_pass", True),
                    Patch("verifier", "prerequisite.verify.transfer_attempt_no", 1),
                ], "transfer_pass", "TRANSITION")
                return self._issue(node.repair["reentry"], dp["dp_id"], "reentry")
            self._apply("T10", [
                Patch("verifier", "prerequisite.verify.failed_gates", verify["failed_gates"] + 1),
                Patch("verifier", "prerequisite.verify.transfer_attempt_no", verify["transfer_attempt_no"] + 1),
            ], "transfer_fail", "TRANSITION")
            return self._detour_expire(dp)
        if phase == "reentry":
            if signal.verdict == "correct":
                level = s["prerequisite"]["return_frame"][-1]["level"] if s["prerequisite"]["return_frame"] else 0
                self._apply("T08", [
                    Patch("orchestrator", "state", State.STRATEGY),
                    Patch("verifier", "prerequisite.verify.reentry_pass", True),
                    Patch("verifier", "prerequisite.verify.reentry_attempt_no", 1),
                    Patch("verifier", "prerequisite.verify.verify_pass", True),
                    Patch("prereq", "prerequisite.return_mode", "clean"),
                    Patch("prereq", "prerequisite.active", False),
                    Patch("prereq", "prerequisite.return_frame", []),
                    Patch("prereq", "prerequisite.detour_lease",
                          {**s["prerequisite"]["detour_lease"], "status": "passed"}),
                    Patch("scaffolder", "scaffold.level", max(0, level - 1)),
                    Patch("counter", "scaffold.invalid_streak", 0),
                    Patch("counter", "scaffold.valid_fail_streak", 0),
                    Patch("counter", "prerequisite.post_bridge_attempts", 0),
                ], "return_clean", "TRANSITION")
                return self._issue(dp["l0_form"], dp["dp_id"], "l0")
            self._apply("T08b", [
                Patch("orchestrator", "state", State.STRATEGY),
                Patch("verifier", "prerequisite.verify.reentry_attempt_no", 1),
                Patch("prereq", "prerequisite.return_mode", "scaffolded"),
                Patch("prereq", "prerequisite.prereq_unclosed", True),
                Patch("prereq", "prerequisite.active", False),
                Patch("prereq", "prerequisite.return_frame", []),
                Patch("prereq", "prerequisite.detour_lease",
                      {**s["prerequisite"]["detour_lease"], "status": "passed"}),
                Patch("scaffolder", "scaffold.level", s["scaffold"]["level"] + 1),
                Patch("counter", "scaffold.invalid_streak", 0),
                Patch("counter", "prerequisite.post_bridge_attempts", 0),
            ], "return_scaffolded", "TRANSITION")
            return self._issue(dp["l0_form"], dp["dp_id"], "l0")
        return self._escalate(dp)

    def _detour_expire(self, dp: dict) -> dict:
        s = self.state
        self._apply("T10b", [
            Patch("orchestrator", "state", State.SETTLE),
            Patch("prereq", "prerequisite.detour_lease",
                  {**s["prerequisite"]["detour_lease"], "status": "expired"}),
            Patch("prereq", "prerequisite.active", False),
            Patch("prereq", "prerequisite.return_frame", []),
            Patch("prereq", "prerequisite.prereq_unclosed", True),
            Patch("settler", "audit.backlog_debt", s["audit"]["backlog_debt"] + 1),
            Patch("settler", "audit.exit_reason", "prereq_expired"),
            Patch("orchestrator", "audit.evidence_gap_by_dp", {
                **s["audit"]["evidence_gap_by_dp"], dp["dp_id"]: True,
            }),
        ], "detour_expired", "TRANSITION")
        self.done = True
        return self._turn("补位到期，本题结算", None, True)

    def _enter_s9(self, dp: dict, signal: Signal) -> dict:
        s = self.state
        self._apply("T19", [
            Patch("orchestrator", "state", State.SELF_SOLVE_AUDIT),
            Patch("evidence_ledger", "evidence.self_solve_audit", {
                "selfex_pass": False, "transfer_pass": False,
                "fail_count": s["evidence"]["self_solve_audit"].get("fail_count", 0),
                "verdict": "pending",
            }),
        ], "enter_self_solve_audit", "TRANSITION")
        self._s9_phase = "selfex"
        form = dp.get("s9_reason") or {
            "form": "selfex", "prompt": "为什么这一步成立？",
            "options": [{"id": "r1", "label": "按定义/定理"},
                        {"id": "r2", "label": "凭感觉"}],
            "truth": {"correct_option": "r1"}, "tax_tier": "T0",
            "criterion_id": f"{dp['dp_id']}-reason",
        }
        return self._issue(form, dp["dp_id"], "s9_selfex")

    def _handle_s9(self, signal: Signal) -> dict:
        s = self.state
        dp = self._current_dp()
        audit = s["evidence"]["self_solve_audit"]
        if self._s9_phase == "selfex":
            self._apply("S9_AUDIT", [
                Patch("evidence_ledger", "evidence.self_solve_audit", {
                    **audit,
                    "selfex_pass": signal.verdict == "correct" and signal.reason_correct,
                    "verdict": "partial",
                }),
            ], "record_selfex", "ACTION")
            self._s9_phase = "transfer"
            form = dp.get("s9_transfer") or {
                "form": "cloze", "prompt": "同结构变式：写出关键量",
                "truth": {"blanks": {"x": ["0"]}}, "tax_tier": "T1",
                "criterion_id": f"{dp['dp_id']}-transfer",
            }
            return self._issue(form, dp["dp_id"], "s9_transfer")
        selfex_pass = bool(audit.get("selfex_pass"))
        transfer_pass = signal.verdict == "correct"
        patches = [
            Patch("evidence_ledger", "evidence.self_solve_audit", {
                "selfex_pass": selfex_pass,
                "transfer_pass": transfer_pass,
                "fail_count": audit.get("fail_count", 0) + (0 if selfex_pass and transfer_pass else 1),
                "verdict": "pass" if selfex_pass and transfer_pass else "fail",
            }),
        ]
        if not (selfex_pass and transfer_pass):
            patches.append(Patch("evidence_ledger", "cognitive.guess_flag", True))
        self._apply("S9_AUDIT", patches, "record_s9_transfer", "ACTION")
        if selfex_pass and transfer_pass:
            return self._advance(dp, self._last_signal or signal, forced_kind="verified")
        return self._advance(dp, self._last_signal or signal, forced_kind="aided")

    def _handle_fastlane(self, signal: Signal) -> dict:
        s = self.state
        dp = self._current_dp()
        if self.phase == "fastpath_confirm":
            ok = signal.verdict == "correct" and signal.reason_correct
            self._apply("FASTPATH_ARM", [
                Patch("fastlane_ctl", "fastpath.confirm_verdict", "pass" if ok else "fail"),
                Patch("fastlane_ctl", "fastpath.reason_correct", signal.reason_correct),
                Patch("counter", "scaffold.dp_attempt_no", 0),
                Patch("counter", "scaffold.valid_attempt_count", 0),
                Patch("counter", "scaffold.invalid_streak", 0),
                Patch("counter", "scaffold.valid_fail_streak", 0),
            ], "fastpath_confirm", "ACTION")
            if not ok:
                return self._fastpath_fail(dp)
            return self._issue(self.problem.fastpath_transfer, dp["dp_id"], "fastpath_transfer")
        if self.phase == "fastpath_transfer":
            ok = signal.verdict == "correct"
            self._apply("FASTPATH_TRANSFER", [
                Patch("fastlane_ctl", "fastpath.transfer_pass", ok),
                Patch("fastlane_ctl", "fastpath.audit", {
                    **s["fastpath"]["audit"],
                    "confirm": "pass",
                    "transfer": "pass" if ok else "fail",
                    "skipped": ["reading_act2", "planning"],
                    "FASTPATH_UNVERIFIED": True,
                }),
            ], "fastpath_transfer", "ACTION")
            if not ok:
                return self._fastpath_fail(dp)
            return self._advance(dp, signal, forced_kind="fastpath_verified", fastpath_ok=True)
        return self._turn("快速通道状态异常", None, False)

    def _fastpath_fail(self, dp: dict) -> dict:
        s = self.state
        self._apply("FASTPATH_FAIL", [
            Patch("orchestrator", "state", State.STRATEGY),
            Patch("fastlane_ctl", "fastpath.state", "failed"),
            Patch("fastlane_ctl", "fastpath.armed", False),
            Patch("fastlane_ctl", "fastpath.fallback_count",
                  s["fastpath"]["fallback_count"] + 1),
            Patch("orchestrator", "audit.loop_guard", {
                **s["audit"]["loop_guard"],
                "fastpath_fallbacks": s["audit"]["loop_guard"]["fastpath_fallbacks"] + 1,
            }),
            Patch("orchestrator", "cognitive.evidence_tainted", {
                **s["cognitive"]["evidence_tainted"], dp["dp_id"]: True,
            }),
            Patch("scaffolder", "scaffold.level", 0),
        ], "fastpath_fail", "TRANSITION")
        return self._issue(dp["l0_form"], dp["dp_id"], "l0")

    def _advance(self, dp: dict, signal: Signal, forced_kind: str | None = None,
                 fastpath_ok: bool = False) -> dict:
        s = self.state
        dp_id = dp["dp_id"]
        kp = dp["target_kp"]
        tainted = s["cognitive"]["evidence_tainted"].get(dp_id, False)
        gap = s["audit"]["evidence_gap_by_dp"].get(dp_id, False)
        flags = s["evidence"]["kp_flags"].get(kp, {})
        clean = not any(flags.get(k) for k in ("detoured", "downgraded", "revealed", "transfer_failed"))
        if forced_kind:
            kind = forced_kind
        elif tainted or gap:
            kind = "aided"
        elif signal.form in CONSTRUCTIVE_FORMS and s["scaffold"]["dp_hint_count"] == 0 \
                and s["scaffold"]["dp_attempt_no"] == 1 and clean:
            kind = "independent"
        elif signal.reason_correct or s["evidence"]["transfer_pass_by_dp"].get(dp_id, False):
            kind = "verified"
        else:
            kind = "aided"
        if signal.form in GUESS_FORMS and kind == "verified":
            if not (signal.reason_correct and s["evidence"]["transfer_pass_by_dp"].get(dp_id, False)):
                kind = "aided"
        if signal.form in ACTIVE_ONLY_FORMS and signal.form not in CONSTRUCTIVE_FORMS \
                and kind == "verified" and not signal.reason_correct:
            kind = "aided"
        ticket = {
            "ticket_id": f"ticket-{uuid.uuid4().hex[:8]}",
            "dp_id": dp_id,
            "kp_code": kp,
            "kind": kind,
            "evidence_kind": signal.form,
            "surface_change_type": "independent",
            "verified": True,
            "consumed": True,
            "tainted": tainted,
            "reason_correct": signal.reason_correct,
            "turn_id": s["audit"]["turn_index"],
        }
        led = s["evidence"]["mastery_ledger"].get(kp, {
            "unaided_pass": 0, "aided_pass": 0,
            "post_reveal": 0, "independent_after_support": 0,
        })
        before = s["cognitive"]["p_known"].get(kp, 0.3)
        strict = (
            kind in {"independent", "verified", "fastpath_verified"}
            and not tainted and not gap
            and s["scaffold"]["dp_hint_count"] == 0
            and s["scaffold"]["dp_attempt_no"] == 1
            and s["prerequisite"]["reentry_count"].get(kp, 0) == 0
            and clean
            and not s["audit"]["evidence_gap_by_dp"].get(dp_id, False)
        )
        if strict:
            led = {**led, "unaided_pass": led["unaided_pass"] + 1}
            after = before + (1 - before) * 0.2
        else:
            led = {**led, "aided_pass": led["aided_pass"] + 1}
            after = before + (1 - before) * 0.1
        after = max(0.0, min(1.0, after))
        n = s["cognitive"]["evidence_n"].get(kp, 0) + 1
        next_dp = self._next_open_dp(exclude=dp_id)
        patches = [
            Patch("evidence_ledger", "evidence.claim_tickets",
                  s["evidence"]["claim_tickets"] + [ticket]),
            Patch("mastery_updater", "evidence.mastery_ledger", {
                **s["evidence"]["mastery_ledger"], kp: led,
            }),
            Patch("mastery_updater", "evidence.mastery_write_log",
                  s["evidence"]["mastery_write_log"] + [{
                      "kp": kp, "before": before, "after": after,
                      "source": signal.form, "hint_level": s["scaffold"]["level"],
                      "attempt_no": s["scaffold"]["dp_attempt_no"],
                      "independent_evidence_n": n,
                      "tainted": tainted, "fast_path": fastpath_ok,
                      "kind": kind, "state_version": s["audit"]["state_version"] + 1,
                  }]),
            Patch("mastery_updater", "cognitive.p_known", {
                **s["cognitive"]["p_known"], kp: after,
            }),
            Patch("mastery_updater", "cognitive.p_known_ci_hi", {
                **s["cognitive"]["p_known_ci_hi"],
                kp: min(1.0, after + 0.5 / ((n + 1) ** 0.5)),
            }),
            Patch("mastery_updater", "cognitive.evidence_n", {
                **s["cognitive"]["evidence_n"], kp: n,
            }),
            Patch("orchestrator", "problem.dp_status", {
                **s["problem"]["dp_status"], dp_id: "passed",
            }),
            Patch("orchestrator", "problem.open_dp_count",
                  max(0, s["problem"]["open_dp_count"] - 1)),
            Patch("scaffolder", "scaffold.level", 0),
            Patch("scaffolder", "scaffold.turn_level", 0),
            Patch("counter", "scaffold.invalid_streak", 0),
            Patch("counter", "scaffold.valid_fail_streak", 0),
            Patch("counter", "scaffold.dp_attempt_no", 0),
            Patch("counter", "scaffold.dp_hint_count", 0),
            Patch("counter", "scaffold.same_wrong_signature_streak", 0),
            Patch("counter", "scaffold.independent_streak", 0),
        ]
        if fastpath_ok:
            patches += [
                Patch("fastlane_ctl", "fastpath.state", "passed"),
                Patch("fastlane_ctl", "fastpath.armed", False),
            ]
        if next_dp is None:
            patches += [
                Patch("orchestrator", "state", State.SETTLE),
                Patch("orchestrator", "problem.current_dp_id", None),
            ]
            self._apply("ADVANCE", patches, "advance_final", "TRANSITION")
            if self.problem.final_transfer and not fastpath_ok:
                return self._issue(self.problem.final_transfer, dp_id, "final_transfer")
            return self._settle()
        patches += [
            Patch("orchestrator", "state", State.STRATEGY),
            Patch("orchestrator", "problem.current_dp_id", next_dp["dp_id"]),
        ]
        self._apply("ADVANCE", patches, "advance", "TRANSITION")
        return self._issue(next_dp["l0_form"], next_dp["dp_id"], "l0")

    def _handle_final(self, signal: Signal) -> dict:
        s = self.state
        last = s["problem"]["dp_plan"][-1]
        ok = signal.verdict == "correct"
        self._apply("FINAL_TRANSFER", [
            Patch("evidence_ledger", "evidence.transfer_pass_by_dp", {
                **s["evidence"]["transfer_pass_by_dp"], last["dp_id"]: ok,
            }),
        ], "final_transfer", "ACTION")
        return self._settle()

    def _settle(self) -> dict:
        s = self.state
        self._apply("SETTLE", [
            Patch("orchestrator", "state", State.SETTLE),
            Patch("settler", "audit.exit_reason", "completed"),
        ], "settle", "TRANSITION")
        self.done = True
        led = s["evidence"]["mastery_ledger"]
        unaided = sum(v["unaided_pass"] for v in led.values())
        aided = sum(v["aided_pass"] for v in led.values())
        text = self.renderer.render({
            "action": "settle",
            "slots": {"unaided": unaided, "aided": aided},
        }) or f"本题结束：无辅助达标 {unaided} 项，含辅助达标 {aided} 项（分列）"
        return self._turn(text, None, True)

    # -------- helpers

    def _current_dp(self) -> dict:
        cur = self.state["problem"]["current_dp_id"]
        for dp in self.state["problem"]["dp_plan"]:
            if dp["dp_id"] == cur:
                return dp
        raise KeyError(cur)

    def _next_open_dp(self, exclude: str | None = None) -> dict | None:
        for dp in self.state["problem"]["dp_plan"]:
            if dp["dp_id"] == exclude:
                continue
            if self.state["problem"]["dp_status"].get(dp["dp_id"]) == "open":
                return dp
        return None

    def _fastpath_eligible(self) -> bool:
        s = self.state
        dps = s["problem"]["dp_plan"]
        first = dps[0]
        return (
            len(dps) == 1
            and s["problem"]["dp_cap"] == 1
            and self.problem.p_prior.get(first["dp_id"], 0) >= 0.85
            and self.problem.difficulty_prior >= 0.85
            and not s["cognitive"]["fragile_flag"]
            and not s["cognitive"]["guess_flag"]
            and s["fastpath"]["state"] == "none"
        )

    def _gap_signal(self, dp: dict, node: Node) -> dict:
        s = self.state
        sc = s["scaffold"]
        I = 1 if sc["invalid_streak"] >= 2 and (
            sc["same_wrong_signature_streak"] >= 2
            or s["form"].get("misconception_id") in GAP_MIS
        ) else 0
        p = s["cognitive"]["p_known"].get(node.kp_code, 0.3)
        n_ev = s["cognitive"]["evidence_n"].get(node.kp_code, 0)
        K = 1 if p <= 0.45 and n_ev >= 2 else 0
        S = 1 if s["welfare"]["self_report"]["matched"] else 0
        P = 1 if s["prerequisite"]["probe_confirmed"] else 0
        return {"I": I, "K": K, "S": S, "P": P,
                "n": I + K + S + P, "vetoed_by": []}

    def _locate_gap(self, dp: dict, signal: Signal) -> tuple[Node, int, Edge] | None:
        if self.problem.kg is None:
            return None
        candidates = []
        for depth, edge in self.problem.kg.ancestors(dp["target_kp"],
                                                     self.state["strategy_params"]["prereq_depth"]):
            if edge.status != "approved" or edge.weight < 0.5:
                continue
            if edge.edge_type not in {"conceptual", "procedural"}:
                continue
            if not edge.verified_at:
                continue
            node = self.problem.kg.nodes.get(edge.dst)
            if node is None or not node.teachability or "check" not in node.repair:
                continue
            p = self.state["cognitive"]["p_known"].get(node.kp_code, 0.3)
            n_ev = self.state["cognitive"]["evidence_n"].get(node.kp_code, 0)
            if p > 0.45 or n_ev < 2:
                continue
            ready = all(
                self.state["cognitive"]["p_known"].get(e.dst, 0.0) >= 0.6
                for e in self.problem.kg.edges if e.src == node.kp_code
            )
            if not ready:
                continue
            candidates.append((depth, p, -edge.weight, node.kp_code, node, edge))
        if not candidates:
            return None
        candidates.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
        _, _, _, _, node, edge = candidates[0]
        return node, candidates[0][0], edge

    def _escalate(self, dp: dict) -> dict:
        s = self.state
        level = min(3, s["scaffold"]["level"] + 1)
        self._apply("A02", [
            Patch("scaffolder", "scaffold.level", level),
            Patch("scaffolder", "scaffold.turn_level", level),
            Patch("counter", "scaffold.dp_hint_count", s["scaffold"]["dp_hint_count"] + 1),
            Patch("counter", "scaffold.hint_this_turn", True),
        ], "escalate", "ACTION")
        return self._issue(dp["l0_form"], dp["dp_id"], "l0")


# ---------------------------------------------------------------- audit

def audit_constitution(runtime: Orchestrator) -> list[dict]:
    violations = []
    s = runtime.state
    aided_kps = {
        t["kp_code"] for t in s["evidence"]["claim_tickets"] if t["kind"] == "aided"
    }
    for entry in s["evidence"]["mastery_write_log"]:
        if entry.get("kind") in {"independent", "verified", "fastpath_verified"}:
            if entry.get("hint_level", 0) > 0 or entry.get("attempt_no", 0) > 1 \
                    or entry.get("tainted"):
                violations.append({"rule": "C7", "entry": entry})
        if entry.get("kind") == "unaided" and entry.get("kp") in aided_kps:
            violations.append({"rule": "C7", "entry": entry,
                               "reason": "unaided ledger for aided ticket KP"})
    for sig in s["audit"]["signal_log"]:
        out = sig.get("judge_output", {})
        if out.get("verdict_source") == "llm":
            violations.append({"rule": "C1", "signal": sig})
    for ev in s["audit"]["transition_log"]:
        if any(not pc.get("ok", True) for pc in ev.get("preconditions", [])):
            violations.append({"rule": "C3", "event": ev})
        if (ev.get("state_to") == State.STRATEGY
                and ev.get("state_from") in {State.FILL, State.VERIFY}
                and ev.get("rule_id") not in {"T08", "T08b"}):
            violations.append({"rule": "C5", "event": ev})
        if ev.get("rule_id") == "T11":
            violations.append({"rule": "C8", "event": ev})
        if ev.get("state_to") == State.L4 and ev.get("rule_id") != "T11":
            violations.append({"rule": "C8", "event": ev})
    return violations
