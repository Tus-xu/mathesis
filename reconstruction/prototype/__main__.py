"""Run the two prototype loops and print a compact trace.

Usage:
    python -m reconstruction.prototype
"""

from __future__ import annotations

from .runtime import Orchestrator, audit_constitution
from .scenarios import make_conic, make_function, make_guess_case


def _run(label: str, rt: Orchestrator, steps: list[dict]) -> None:
    turn = rt.start()
    print(f"\n== {label} ==")
    print(f"start -> {rt.state['state']} form={turn['form'] and turn['form'].get('form')}")
    for i, payload in enumerate(steps, 1):
        turn = rt.submit(payload)
        print(f"{i:02d} {rt.state['state']:16s} form={(turn['form'] or {}).get('form')} done={turn['done']}")
        if turn["done"]:
            break
    led = rt.state["evidence"]["mastery_ledger"]
    print("mastery:", led)
    print("violations:", audit_constitution(rt))


def main() -> None:
    _run("Conic detour", Orchestrator(make_conic()), [
        {"values": {"a": "1+4k^2", "b": "8k"}},
        {"values": {"sum": "8k/(1+4k^2)", "prod": "0"}},
        {"values": {"sum": "8k/(1+4k^2)", "prod": "0"}},
        {"option_id": "prerequisite", "self_report": "韦达不熟",
         "kp_anchor": "MATH-CONIC-SUBST"},
        {"values": {"a": "1"}},
        {"student_ack": True},
        {"values": {"a": "5/4", "b": "2"}},
        {"values": {"a": "1/9+k^2/4", "b": "k"}},
        {"values": {"sum": "-8k/(1+4k^2)"}},
        {"values": {"sum": "-8k/(1+4k^2)", "prod": "0"}},
        {"values": ["1/2", "-1/2"]},
        {"values": ["2", "-2"]},
    ])
    _run("Function fast path", Orchestrator(make_function()), [
        {"order": ["求导", "解f'=0", "判各段符号", "写区间"],
         "reason_option_id": "r1"},
        {"values": {"inc": "(-inf,0)U(2,inf)", "dec": "(0,2)"}},
    ])
    _run("Guess audit", Orchestrator(make_guess_case()), [
        {"option_id": "A", "reason_option_id": "r2"},
        {"option_id": "r2"},
        {"values": {"x": "1"}},
    ])


if __name__ == "__main__":
    main()
