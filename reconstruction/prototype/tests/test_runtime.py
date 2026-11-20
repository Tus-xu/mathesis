from __future__ import annotations

import json

import pytest

from reconstruction.prototype.runtime import (
    ForbiddenRenderer,
    Orchestrator,
    Patch,
    StateWriteDenied,
    audit_constitution,
)
from reconstruction.prototype.scenarios import make_conic, make_function, make_guess_case


def _ledger(rt: Orchestrator, kp: str) -> dict:
    return rt.state["evidence"]["mastery_ledger"].get(
        kp, {"unaided_pass": 0, "aided_pass": 0}
    )


def test_conic_prerequisite_detour_closed_loop():
    renderer = ForbiddenRenderer()
    rt = Orchestrator(make_conic(), renderer=renderer)
    turn = rt.start()
    assert turn["form"]["form"] == "cloze"
    assert rt.state["problem"]["current_dp_id"] == "dp1"

    turn = rt.submit({"values": {"a": "1+4k^2", "b": "8k"}})
    assert rt.state["problem"]["current_dp_id"] == "dp2"
    assert _ledger(rt, "MATH-CONIC-SUBST")["unaided_pass"] == 1

    wrong = {"values": {"sum": "8k/(1+4k^2)", "prod": "0"}}
    rt.submit(wrong)
    turn = rt.submit(wrong)
    assert turn["form"]["form"] == "attribution_probe"

    turn = rt.submit({
        "option_id": "prerequisite",
        "self_report": "韦达不熟",
        "kp_anchor": "MATH-CONIC-SUBST",
    })
    assert rt.state["state"] == "PREREQ_PROBE"
    assert turn["form"]["form"] == "cloze"

    turn = rt.submit({"values": {"a": "1"}})
    assert rt.state["state"] == "FILL"
    assert turn["form"]["form"] == "teach_card"

    turn = rt.submit({"student_ack": True})
    assert rt.state["state"] == "VERIFY"
    assert turn["form"]["form"] == "cloze"

    turn = rt.submit({"values": {"a": "5/4", "b": "2"}})
    assert turn["form"]["form"] == "cloze"
    turn = rt.submit({"values": {"a": "1/9+k^2/4", "b": "k"}})
    assert turn["form"]["form"] == "cloze"
    turn = rt.submit({"values": {"sum": "-8k/(1+4k^2)"}})
    assert rt.state["state"] == "STRATEGY"
    assert rt.state["scaffold"]["level"] == 0
    assert rt.state["prerequisite"]["return_mode"] == "clean"
    assert rt.state["prerequisite"]["detour_lease"]["status"] == "passed"

    turn = rt.submit({"values": {"sum": "-8k/(1+4k^2)", "prod": "0"}})
    assert rt.state["problem"]["current_dp_id"] == "dp3"
    assert _ledger(rt, "MATH-QE-VIETA")["aided_pass"] == 1
    assert _ledger(rt, "MATH-QE-VIETA")["unaided_pass"] == 0
    assert rt.state["evidence"]["kp_flags"]["MATH-QE-VIETA"]["detoured"] is True

    turn = rt.submit({"values": ["1/2", "-1/2"]})
    assert rt.state["state"] == "SETTLE"
    assert turn["form"]["form"] == "cloze"

    turn = rt.submit({"values": ["2", "-2"]})
    assert turn["done"] is True
    assert rt.state["audit"]["exit_reason"] == "completed"
    assert _ledger(rt, "MATH-CONIC-PERP")["unaided_pass"] == 1
    assert audit_constitution(rt) == []
    assert json.loads(rt.to_json())["schema_version"] == "rls-1.2"
    assert all(i["action"] in {"issue_form", "settle"} for i in renderer.intents)


def _to_reentry(rt: Orchestrator) -> dict:
    rt.start()
    rt.submit({"values": {"a": "1+4k^2", "b": "8k"}})
    wrong = {"values": {"sum": "8k/(1+4k^2)", "prod": "0"}}
    rt.submit(wrong)
    rt.submit(wrong)
    rt.submit({"option_id": "prerequisite", "self_report": "韦达不熟",
               "kp_anchor": "MATH-CONIC-SUBST"})
    rt.submit({"values": {"a": "1"}})
    rt.submit({"student_ack": True})
    rt.submit({"values": {"a": "5/4", "b": "2"}})
    rt.submit({"values": {"a": "1/9+k^2/4", "b": "k"}})
    return rt.submit({"values": {"sum": "0"}})


def test_scaffolded_return_returns_without_awarding_unaided():
    rt = Orchestrator(make_conic())
    turn = _to_reentry(rt)
    assert rt.state["state"] == "STRATEGY"
    assert rt.state["prerequisite"]["return_mode"] == "scaffolded"
    assert rt.state["scaffold"]["level"] == 2
    assert turn["form"]["form"] == "cloze"

    rt.submit({"values": {"sum": "-8k/(1+4k^2)", "prod": "0"}})
    assert _ledger(rt, "MATH-QE-VIETA")["unaided_pass"] == 0
    assert _ledger(rt, "MATH-QE-VIETA")["aided_pass"] == 1
    assert audit_constitution(rt) == []


def test_function_fast_path_non_inferior_path_and_audit():
    renderer = ForbiddenRenderer()
    rt = Orchestrator(make_function(), renderer=renderer)
    turn = rt.start()
    assert rt.state["state"] == "FAST_LANE"
    assert turn["form"]["form"] == "sequence"

    turn = rt.submit({
        "order": ["求导", "解f'=0", "判各段符号", "写区间"],
        "reason_option_id": "r1",
    })
    assert turn["form"]["form"] == "cloze"
    assert rt.state["fastpath"]["armed"] is True

    turn = rt.submit({
        "values": {
            "inc": "(-inf,0)U(2,inf)",
            "dec": "(0,2)",
        }
    })
    assert turn["done"] is True
    assert rt.state["fastpath"]["state"] == "passed"
    assert rt.state["fastpath"]["audit"]["FASTPATH_UNVERIFIED"] is True
    assert _ledger(rt, "MATH-DERIV-MONO")["unaided_pass"] == 1
    assert audit_constitution(rt) == []
    assert json.loads(rt.to_json())["audit"]["transition_log"]


def test_fastpath_transfer_failure_blocks_exit_and_mastery():
    rt = Orchestrator(make_function())
    rt.start()
    rt.submit({
        "order": ["求导", "解f'=0", "判各段符号", "写区间"],
        "reason_option_id": "r1",
    })
    turn = rt.submit({"values": {"inc": "(0,2)", "dec": "(0,2)"}})
    assert turn["form"]["form"] == "cloze"
    assert rt.state["state"] == "STRATEGY"
    assert rt.state["fastpath"]["state"] == "failed"
    assert rt.state["cognitive"]["evidence_tainted"]["dp1"] is True
    assert _ledger(rt, "MATH-DERIV-MONO")["unaided_pass"] == 0

    turn = rt.submit({
        "values": {"inc": "(-inf,-1)U(1,inf)", "dec": "(-1,1)"}
    })
    assert turn["done"] is True
    assert _ledger(rt, "MATH-DERIV-MONO")["unaided_pass"] == 0
    assert _ledger(rt, "MATH-DERIV-MONO")["aided_pass"] == 1
    assert audit_constitution(rt) == []


def test_guess_without_reason_or_transfer_is_aided_not_unaided():
    rt = Orchestrator(make_guess_case())
    rt.start()
    turn = rt.submit({"option_id": "A", "reason_option_id": "r2"})
    assert rt.state["state"] == "SELF_SOLVE_AUDIT"
    assert turn["form"]["form"] == "selfex"

    turn = rt.submit({"option_id": "r2"})
    assert turn["form"]["form"] == "cloze"
    turn = rt.submit({"values": {"x": "1"}})

    assert turn["done"] is True
    assert rt.state["cognitive"]["guess_flag"] is True
    assert _ledger(rt, "MATH-DERIV-SIGN")["unaided_pass"] == 0
    assert _ledger(rt, "MATH-DERIV-SIGN")["aided_pass"] == 1
    tickets = rt.state["evidence"]["claim_tickets"]
    assert tickets and tickets[0]["kind"] == "aided"
    assert audit_constitution(rt) == []


def test_single_writer_guard_rejects_cross_role_patch():
    rt = Orchestrator(make_conic())
    with pytest.raises(StateWriteDenied):
        rt.store.commit([Patch("intake", "scaffold.level", 3)])
