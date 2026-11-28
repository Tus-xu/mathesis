"""guided_v4 belief 转换与 job 代际复核（纯函数，无 DB / 无网络）。"""

from __future__ import annotations

import pytest

from app.skills.socratic_solver.guided_v4.belief import build_belief, readiness
from app.skills.socratic_solver.guided_v4.jobs import (
    JOB_STATUSES,
    job_is_current,
    job_update,
)

CLAIM_FIELDS = {
    "id",
    "sub_question_id",
    "statement",
    "depends_on",
    "verified",
    "verification",
    "source_spans",
    "domain",
}


def test_build_belief_does_not_expose_step_order():
    plan = {
        "steps": [
            {"assertion": "a1", "reason": "r1", "verified": True},
            {"assertion": "a2", "reason": "r2", "verified": True},
        ],
        "final_answer": "x",
    }
    belief = build_belief(plan, [{"id": "q1", "label": "第(1)问"}])

    assert [c["statement"] for c in belief["claims"]] == ["a1", "a2"]
    assert all("step_no" not in c for c in belief["claims"])
    assert all(set(c) == CLAIM_FIELDS for c in belief["claims"])
    assert belief["goals"][0]["required_claim_ids"] == ["c1", "c2"]
    assert all(c["sub_question_id"] == "q1" for c in belief["claims"])


def test_goal_claims_follow_sub_question_id_or_anchor():
    plan = {
        "steps": [
            {"assertion": "a1", "sub_question_id": "q1", "verified": True},
            {"assertion": "a2", "anchor": "第(2)问", "verified": True},
            {"assertion": "a3", "verified": False},
        ]
    }
    sub_questions = [
        {"id": "q1", "label": "第(1)问", "anchor": "第(1)问"},
        {"id": "q2", "label": "第(2)问", "anchor": "第(2)问"},
    ]
    belief = build_belief(plan, sub_questions)

    assert [c["sub_question_id"] for c in belief["claims"]] == ["q1", "q2", None]
    by_sub = {g["sub_question_id"]: g for g in belief["goals"]}
    assert by_sub["q1"]["required_claim_ids"] == ["c1"]
    assert by_sub["q2"]["required_claim_ids"] == ["c2"]
    # 无法归属的 claim 不猜测小问
    assert all("c3" not in g["required_claim_ids"] for g in belief["goals"])


def test_partial_belief_ready_for_first_goal_only():
    belief = build_belief(
        {"steps": [{"assertion": "a1", "sub_question_id": "q1", "verified": True}]},
        [{"id": "q1"}, {"id": "q2"}],
    )

    assert belief["status"] == "partial"
    assert readiness(belief, belief["goals"][0]) is True
    assert readiness(belief, belief["goals"][1]) is False
    # 没有必需 claim 的目标不假装就绪
    belief["goals"][1]["required_claim_ids"] = []
    assert readiness(belief, belief["goals"][1]) is False


def test_unverified_or_blocked_goal_is_not_ready():
    belief = build_belief(
        {"steps": [{"assertion": "a1", "sub_question_id": "q1", "verified": False}]},
        [{"id": "q1"}],
    )
    assert readiness(belief, belief["goals"][0]) is False

    belief["goals"][0]["status"] = "blocked"
    assert readiness(belief, belief["goals"][0]) is False
    belief["goals"][0]["status"] = "done"
    assert readiness(belief, belief["goals"][0]) is True


def test_empty_solve_plan_is_failed_without_claims():
    belief = build_belief({"steps": []}, [{"id": "q1"}])
    assert belief["status"] == "failed"
    assert belief["claims"] == []
    assert belief["goals"][0]["required_claim_ids"] == []
    assert readiness(belief, belief["goals"][0]) is False


def test_stale_job_generation_and_lease_are_rejected():
    state = {"job": {"generation": 2, "lease_token": "new", "status_seq": 3}}

    assert job_is_current(state, 1, "old") is False
    assert job_is_current(state, 2, "new") is True
    assert job_is_current(state, 2, "old") is False
    assert job_is_current(state, 2, "") is False
    assert job_is_current({"job": {}}, 1, "lease") is False
    # 直接传 job 字典同样支持
    assert job_is_current(state["job"], 2, "new") is True


def test_job_update_increments_status_seq_and_sets_stage():
    state = {"job": {"status": "queued", "status_seq": 0}}

    job_update(state, "retrieving", stage_text="正在检索教材")
    assert state["job"]["status_seq"] == 1
    assert state["job"]["status"] == "retrieving"
    assert state["job"]["stage_text"] == "正在检索教材"

    job_update(state, "solving", stage_text="正在求解")
    assert state["job"]["status_seq"] == 2
    assert state["job"]["status"] == "solving"
    assert state["job"]["stage_text"] == "正在求解"

    direct = {"status_seq": 7}
    job_update(direct, "ready")
    assert direct["status"] == "ready"
    assert direct["status_seq"] == 8


def test_job_update_rejects_unknown_status_and_reserved_override():
    with pytest.raises(ValueError):
        job_update({"job": {}}, "thinking")
    with pytest.raises(ValueError):
        job_update({"job": {}}, "queued", status_seq=99)
    # status 是位置参数：同名关键字在 Python 绑定阶段即被拒绝
    with pytest.raises(TypeError):
        job_update({"job": {}}, "queued", status="ready")


def test_all_documented_job_statuses_are_accepted():
    assert {
        "queued",
        "retrieving",
        "solving",
        "verifying",
        "ready",
        "failed",
        "partial",
        "stale",
    } == JOB_STATUSES
    state = {"job": {}}
    for index, status in enumerate(sorted(JOB_STATUSES), start=1):
        job_update(state, status)
        assert state["job"]["status_seq"] == index
