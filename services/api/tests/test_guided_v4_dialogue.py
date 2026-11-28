"""guided_v4 对话解释与暂停/恢复状态机测试（Task 2）。

覆盖：六类意图、坏 JSON 安全降级、混合消息不判分、暂停不耗预算、
连续提问旧票失效、一次性恢复票、checkpoint 恢复。
"""

import pytest

from app.skills.socratic_solver.guided_v4.dialogue import (
    TurnIntent,
    answer_completed,
    consume_resume_ticket,
    parse_intent,
    pause_for_question,
    restore_checkpoint,
)
from app.skills.socratic_solver.guided_v4.state import new_state

INTENT_KINDS = (
    "answer",
    "question",
    "knowledge_gap",
    "help",
    "off_topic",
    "new_problem",
)


def _state(difficulty: str = "medium") -> dict:
    return new_state({"text": "已知椭圆……", "sub_questions": []}, difficulty, [])


def _intent(kind: str = "question", **overrides) -> TurnIntent:
    values = {
        "kind": kind,
        "has_attempt": False,
        "question_focus": None,
        "kp_hint": None,
        "confidence": 0.9,
        "ambiguity": None,
        "reason": "",
    }
    values.update(overrides)
    return TurnIntent(**values)


class TestTurnIntent:
    def test_low_confidence_intent_is_clarification_not_answer(self):
        intent = TurnIntent(
            kind="answer",
            has_attempt=True,
            question_focus=None,
            kp_hint=None,
            confidence=0.4,
            ambiguity="mixed",
            reason="",
        )
        assert intent.needs_clarification is True

    def test_confidence_at_threshold_is_accepted(self):
        intent = _intent("answer", has_attempt=True, confidence=0.8)
        assert intent.needs_clarification is False

    def test_ambiguity_forces_clarification(self):
        intent = _intent("answer", has_attempt=True, confidence=0.99, ambiguity="mixed")
        assert intent.needs_clarification is True


class TestParseIntent:
    @pytest.mark.parametrize("kind", INTENT_KINDS)
    def test_parse_intent_accepts_all_six_kinds(self, kind):
        intent = parse_intent(
            f'{{"kind":"{kind}","has_attempt":false,"confidence":0.9,"reason":"r"}}'
        )
        assert intent.kind == kind
        assert intent.confidence == pytest.approx(0.9)
        assert intent.ambiguity is None

    def test_mixed_attempt_keeps_answer_candidate_unjudged(self):
        intent = parse_intent(
            '{"kind":"question","has_attempt":true,"confidence":0.9,"question_focus":"为什么"}'
        )
        assert intent.has_attempt is True
        assert intent.kind == "question"
        assert intent.question_focus == "为什么"

    def test_unknown_kind_is_safe_question(self):
        intent = parse_intent('{"kind":"lecture","confidence":0.99}')
        assert intent.kind == "question"
        assert intent.confidence == 0.0
        assert intent.ambiguity == "unknown"
        assert intent.needs_clarification is True

    def test_bad_json_is_safe_question(self):
        intent = parse_intent("not json at all")
        assert intent.kind == "question"
        assert intent.confidence == 0.0
        assert intent.ambiguity == "unknown"

    def test_fenced_json_is_accepted_and_confidence_clamped(self):
        intent = parse_intent(
            '```json\n{"kind":"answer","has_attempt":"true","confidence":1.7}\n```'
        )
        assert intent.kind == "answer"
        assert intent.has_attempt is True
        assert intent.confidence == 1.0

    def test_negative_confidence_is_clamped(self):
        intent = parse_intent('{"kind":"help","confidence":-0.4}')
        assert intent.kind == "help"
        assert intent.confidence == 0.0


class TestPauseResume:
    def test_question_pauses_and_offers_resume(self):
        state = _state()
        intent = TurnIntent(
            kind="knowledge_gap",
            has_attempt=False,
            question_focus="离心率",
            kp_hint="离心率",
            confidence=0.9,
            ambiguity=None,
            reason="",
        )
        pause_for_question(state, intent, {"state": "guiding", "goal_id": "g1"})
        assert state["dialogue"]["state"] == "paused_for_question"
        ticket = answer_completed(state)["resume_ticket"]["id"]
        assert state["dialogue"]["state"] == "resume_offer"
        assert consume_resume_ticket(state, ticket) is True
        assert state["dialogue"]["state"] == "guiding"
        assert consume_resume_ticket(state, ticket) is False

    def test_pause_does_not_touch_budget_or_committed_moves(self):
        state = _state()
        before = dict(state["budget"])
        pause_for_question(state, _intent("knowledge_gap"), {"state": "guiding"})
        assert state["budget"]["moves_used"] == before["moves_used"] == 0
        assert state["committed_moves"] == []
        assert len(state["dialogue"]["questions"]) == 1

    def test_pause_keeps_original_checkpoint_on_consecutive_questions(self):
        state = _state()
        pause_for_question(
            state,
            _intent("question"),
            {"state": "guiding", "goal_id": "g1", "card_ref": "card-1"},
        )
        pause_for_question(
            state,
            _intent("question"),
            {"state": "guiding", "goal_id": "g2", "card_ref": "card-2"},
        )
        checkpoint = state["dialogue"]["checkpoint"]
        assert checkpoint["goal_id"] == "g1"
        assert checkpoint["card_ref"] == "card-1"
        assert len(state["dialogue"]["questions"]) == 2

    def test_second_question_keeps_first_ticket_invalid(self):
        state = _state()
        pause_for_question(state, _intent("question"), {"state": "guiding"})
        first = answer_completed(state)["resume_ticket"]["id"]
        pause_for_question(state, _intent("question"), {"state": "guiding"})
        second = answer_completed(state)["resume_ticket"]["id"]
        assert first != second
        assert consume_resume_ticket(state, first) is False
        assert consume_resume_ticket(state, second) is True

    def test_consume_restores_checkpoint_card_and_pending_input(self):
        state = _state()
        pause_for_question(
            state,
            _intent("question"),
            {
                "state": "guiding",
                "goal_id": "g1",
                "card_ref": "card-7",
                "pending_input": "我先试试求导",
            },
        )
        ticket = answer_completed(state)["resume_ticket"]["id"]
        assert consume_resume_ticket(state, ticket) is True
        assert state["dialogue"]["state"] == "guiding"
        assert state["dialogue"]["active_card_ref"] == "card-7"
        assert state["dialogue"]["pending_input"] == "我先试试求导"
        assert state["dialogue"]["checkpoint"] is None
        assert state["dialogue"]["resume_ticket"] is None

    def test_wrong_ticket_is_rejected_without_state_change(self):
        state = _state()
        pause_for_question(state, _intent("question"), {"state": "guiding"})
        answer_completed(state)
        assert consume_resume_ticket(state, "rt-bogus") is False
        assert consume_resume_ticket(state, "") is False
        assert state["dialogue"]["state"] == "resume_offer"

    def test_restore_checkpoint_without_pause_returns_empty(self):
        state = _state()
        assert restore_checkpoint(state) == {}
        assert state["dialogue"]["state"] == "reading"

    def test_questions_are_numbered_and_linked_to_ticket(self):
        state = _state()
        pause_for_question(state, _intent("question"), {"state": "guiding"})
        ticket = answer_completed(state)["resume_ticket"]["id"]
        question = state["dialogue"]["questions"][0]
        assert question["id"] == "q1"
        assert question["answered"] is True
        assert question["resume_ticket_id"] == ticket
