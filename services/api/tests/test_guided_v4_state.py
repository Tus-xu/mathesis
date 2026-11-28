"""guided_v4 状态 / 预算 / 分段纯函数测试（Task 1）。

覆盖：难度硬上限、目标 4 动作、最后一格收束、单段 / 两段、上段预留、
段上限、公共快照白名单、ensure_state 幂等、桥接就绪。
"""

import json

from app.skills.socratic_solver.guided_v4.budget import (
    can_spend,
    segment_bridge_ready,
    spend,
)
from app.skills.socratic_solver.guided_v4.state import (
    GOAL_MAX_MOVES,
    MOVES_LIMIT,
    MOVES_TARGET,
    ensure_state,
    new_state,
    plan_segments,
    public_snapshot,
)

SNAPSHOT_KEYS = {
    "session_id",
    "problem_revision",
    "turn_revision",
    "job_generation",
    "job_status_seq",
    "belief_version",
    "stage",
    "status_text",
    "readiness",
    "current_segment",
    "active_goal_public",
    "active_card_ref",
    "can_actions",
    "safe_error_code",
}


def _questions(count: int) -> list[dict]:
    return [
        {"id": f"q{i}", "label": f"第({i})问", "text": f"小问 {i}"} for i in range(1, count + 1)
    ]


def _state(difficulty: str = "easy", count: int = 0) -> dict:
    questions = _questions(count)
    return new_state(
        {"text": "已知椭圆的离心率……", "sub_questions": questions}, difficulty, questions
    )


def _move(move_id: str, kind: str = "elicit", goal_id: str = "g1", **extra) -> dict:
    return {"id": move_id, "kind": kind, "goal_id": goal_id, "budget_cost": 1, **extra}


class TestBudgetConstants:
    def test_limits_and_targets_match_spec(self):
        assert MOVES_LIMIT == {"easy": 6, "medium": 10, "hard": 15}
        assert MOVES_TARGET == {"easy": (2, 4), "medium": (5, 8), "hard": (10, 15)}
        assert GOAL_MAX_MOVES == 4

    def test_unknown_difficulty_defaults_to_medium(self):
        state = new_state({"text": "q"}, "impossible", [])
        assert state["budget"]["difficulty"] == "medium"
        assert state["budget"]["moves_limit"] == MOVES_LIMIT["medium"]


class TestBudgetLedger:
    def test_easy_budget_caps_at_six(self):
        state = _state("easy")
        assert state["budget"]["moves_limit"] == 6
        for i in range(5):
            spend(state, _move(f"m{i}"))
        # 最后一个预算位只能收束，不能再发教学动作
        assert can_spend(state, "elicit") == (False, "reserved_for_close")
        assert can_spend(state, "close") == (True, None)
        spend(state, _move("m6"))
        assert can_spend(state, "elicit") == (False, "budget_exhausted")

    def test_goal_cap_four(self):
        state = _state("hard")
        for i in range(4):
            spend(state, _move(f"m{i}", kind="hint", goal_id="g1"))
        assert can_spend(state, "hint", goal_id="g1") == (False, "goal_cap")

    def test_last_slot_is_reserved_for_close(self):
        state = _state("easy")
        for i in range(5):
            spend(state, _move(f"m{i}"))
        assert can_spend(state, "elicit") == (False, "reserved_for_close")
        assert can_spend(state, "close") == (True, None)

    def test_spend_only_writes_ledger_and_committed_moves(self):
        state = _state("medium")
        assert "steps" not in state
        spend(state, {"id": "m1", "kind": "elicit", "goal_id": "g1", "budget_cost": 1})
        assert "steps" not in state
        assert state["budget"]["moves_used"] == 1
        assert state["budget"]["goal_moves"]["g1"] == 1
        assert state["budget"]["segment_moves"]["seg1"] == 1
        assert state["budget"]["last_move_id"] == "m1"
        assert state["committed_moves"][0]["kind"] == "elicit"
        assert state["committed_moves"][0]["goal_id"] == "g1"
        assert state["solution_belief"]["goals"][0]["moves_used"] == 1
        assert state["turn_revision"] == 1

    def test_budget_exhaustion_closes_honestly(self):
        state = _state("easy")
        for i in range(6):
            spend(state, _move(f"m{i}"))
        assert can_spend(state, "elicit") == (False, "budget_exhausted")
        snapshot = public_snapshot({"session_id": "s1", "v4": state})
        assert snapshot["can_actions"] == ["close"]

    def test_spend_syncs_agenda_and_belief_goal_moves(self):
        state = _state("hard", 2)
        # JSONB 落库后 agenda.goals 与 solution_belief.goals 是两份数组
        state["agenda"]["goals"] = [dict(g) for g in state["solution_belief"]["goals"]]
        spend(state, _move("m1", goal_id="g1"))
        assert state["budget"]["goal_moves"]["g1"] == 1
        assert state["agenda"]["goals"][0]["moves_used"] == 1
        assert state["solution_belief"]["goals"][0]["moves_used"] == 1

    def test_question_kinds_do_not_consume_budget(self):
        state = _state("easy")
        for i in range(6):
            spend(state, _move(f"m{i}"))
        assert can_spend(state, "question") == (True, None)
        assert can_spend(state, "knowledge_gap") == (True, None)
        assert state["budget"]["moves_used"] == 6


class TestSegments:
    def test_two_subquestions_make_two_segments_with_reserve(self):
        questions = _questions(2)
        segments = plan_segments(questions, "hard")
        assert [segment["id"] for segment in segments] == ["seg1", "seg2"]
        assert segments[0]["reserved_for_next"] >= 3
        assert segments[1]["reserved_for_next"] == 0
        assert all(segment["move_cap"] <= 10 for segment in segments)
        covered = [qid for segment in segments for qid in segment["sub_question_ids"]]
        assert covered == ["q1", "q2"]

    def test_single_question_has_one_segment(self):
        segments = plan_segments([{"id": "q1", "text": "..."}], "medium")
        assert len(segments) == 1
        assert segments[0]["id"] == "seg1"
        assert segments[0]["sub_question_ids"] == ["q1"]

    def test_no_subquestion_still_has_one_segment(self):
        segments = plan_segments([], "easy")
        assert len(segments) == 1
        assert segments[0]["sub_question_ids"] == []
        assert segments[0]["move_cap"] <= 10

    def test_three_plus_subquestions_are_covered_by_two_segments(self):
        questions = _questions(5)
        segments = plan_segments(questions, "hard")
        assert len(segments) == 2
        covered = [qid for segment in segments for qid in segment["sub_question_ids"]]
        assert covered == [q["id"] for q in questions]
        assert all(segment["move_cap"] <= 10 for segment in segments)
        assert segments[0]["reserved_for_next"] >= 3

    def test_dependency_grouping_puts_dependents_in_second_segment(self):
        questions = [
            {"id": "q1", "text": "求切线"},
            {"id": "q2", "text": "求焦点"},
            {"id": "q3", "text": "用切线结论求面积", "depends_on": ["q1"]},
        ]
        segments = plan_segments(questions, "hard")
        assert segments[0]["sub_question_ids"] == ["q1", "q2"]
        assert segments[1]["sub_question_ids"] == ["q3"]

    def test_singular_dependency_field_is_supported(self):
        questions = [
            {"id": "q1", "text": "求切线"},
            {"id": "q2", "text": "求面积", "dependency": "q1"},
            {"id": "q3", "text": "求最值", "dependency": ["q2"]},
        ]
        segments = plan_segments(questions, "hard")
        assert segments[0]["sub_question_ids"] == ["q1"]
        assert segments[1]["sub_question_ids"] == ["q2", "q3"]

    def test_upper_segment_reserve_blocks_late_spend(self):
        state = _state("medium", count=5)
        for i in range(4):
            spend(state, _move(f"a{i}", goal_id="g1"))
        for i in range(3):
            spend(state, _move(f"b{i}", goal_id="g2"))
        assert can_spend(state, "hint", "seg1", goal_id="g2") == (False, "reserved_for_next")

    def test_bridge_transition_is_not_blocked_by_goal_cap(self):
        state = _state("hard", count=2)
        for i in range(4):
            spend(state, _move(f"a{i}", goal_id="g1"))
        assert can_spend(state, "hint", goal_id="g1") == (False, "goal_cap")
        # 桥接属于段落切换，不受上一目标 4 动作上限阻断
        assert can_spend(state, "bridge", "seg1") == (True, None)

    def test_segment_move_cap(self):
        state = _state("hard", count=5)
        for i in range(4):
            spend(state, _move(f"a{i}", goal_id="g1"))
        for i in range(4):
            spend(state, _move(f"b{i}", goal_id="g2"))
        for i in range(2):
            spend(state, _move(f"c{i}", goal_id="g3"))
        assert state["budget"]["segment_moves"]["seg1"] == 10
        assert can_spend(state, "hint", "seg1", goal_id="g3") == (False, "segment_cap")


class TestSnapshot:
    def test_public_snapshot_is_whitelisted_and_hides_claims(self):
        state = _state("hard", count=2)
        state["solution_belief"]["claims"] = [
            {"id": "c1", "statement": "SECRET_CLAIM_TEXT", "verified": True, "confidence": 0.97}
        ]
        state["dialogue"]["questions"] = [
            {"id": "q1", "kind": "question", "confidence": 0.93, "reason": "SECRET_REASON"}
        ]
        state["dialogue"]["checkpoint"] = {"state": "guiding", "card_ref": "card-9"}
        snapshot = public_snapshot({"session_id": "sess-1", "v4": state})
        assert set(snapshot) == SNAPSHOT_KEYS
        assert snapshot["session_id"] == "sess-1"
        assert snapshot["current_segment"] == "seg1"
        assert snapshot["active_card_ref"] == "card-9"
        payload = json.dumps(snapshot, ensure_ascii=False)
        assert "SECRET_CLAIM_TEXT" not in payload
        assert "SECRET_REASON" not in payload
        assert "confidence" not in payload
        assert "claims" not in snapshot

    def test_active_goal_public_has_no_claim_ids(self):
        state = _state("medium", count=1)
        goal = public_snapshot({"v4": state})["active_goal_public"]
        assert goal["id"] == "g1"
        assert "required_claim_ids" not in goal


class TestEnsureState:
    def test_ensure_state_is_idempotent(self):
        plan = {"v4": _state("medium")}
        assert ensure_state(plan) is plan["v4"]
        assert ensure_state(plan) is plan["v4"]

    def test_ensure_state_reads_engine_top_level_g4_layout(self):
        engine_plan = {
            "engine": "guided_v4",
            "g4_problem": {
                "revision": 2,
                "text": "已知椭圆",
                "sub_questions": [{"id": "q1", "label": "第(1)问"}],
            },
            "g4_budget": {
                "difficulty": "hard",
                "moves_used": 3,
                "moves_limit": 15,
                "goal_moves": {"g1": 3},
                "segment_moves": {"seg1": 3},
            },
            "g4_dialogue": {
                "state": "paused_for_question",
                "checkpoint": {"state": "guiding", "goal_id": "g1"},
                "resume_ticket": None,
                "pending_input": None,
                "questions": [],
            },
        }
        state = ensure_state(engine_plan)
        assert state["problem"]["revision"] == 2
        assert state["budget"]["moves_used"] == 3
        assert state["dialogue"]["state"] == "paused_for_question"
        assert "v4" not in engine_plan

    def test_ensure_state_creates_and_backfills(self):
        plan = {}
        state = ensure_state(plan)
        assert plan["v4"] is state
        assert state["budget"]["moves_limit"] == MOVES_LIMIT["medium"]
        assert state["dialogue"]["state"] == "reading"

        partial = {"v4": {"budget": {"moves_used": 2}}}
        state2 = ensure_state(partial)
        assert state2["budget"]["moves_used"] == 2
        assert state2["budget"]["moves_limit"] == MOVES_LIMIT["medium"]
        assert state2["agenda"]["current_segment_id"] == "seg1"
        assert state2["dialogue"]["questions"] == []


class TestBridge:
    def test_bridge_requires_upper_goal_done_and_next_dependencies(self):
        state = _state("hard", count=2)
        assert segment_bridge_ready(state) is False

        state["solution_belief"]["goals"][0]["status"] = "done"
        assert segment_bridge_ready(state) is True

        state["solution_belief"]["goals"][1]["required_claim_ids"] = ["c1"]
        assert segment_bridge_ready(state) is False

        state["solution_belief"]["claims"].append({"id": "c1", "verified": True})
        assert segment_bridge_ready(state) is True

    def test_bridge_not_ready_for_single_segment(self):
        assert segment_bridge_ready(_state("medium", count=1)) is False
