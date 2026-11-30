"""teaching_agent_v1 判答、证据与完成闸门接线测试（Task 5）。

覆盖：自由文本先走 mathcheck 快速通道（等价式不得判错）、LLM unknown 不写负面
证据、选择题按 private correct ids 而非选项位置判答、apply_assessment 只在全部
必需事实有证据时才接受 milestone done、partial 不会自动完成或重发目标。
"""

from __future__ import annotations

import json

from app.skills.socratic_solver.teaching_agent import judge as ta_judge
from app.skills.socratic_solver.teaching_agent import prompts
from app.skills.socratic_solver.teaching_agent.contracts import (
    Assessment,
    EvidenceClaim,
    TurnOutput,
)
from app.skills.socratic_solver.teaching_agent.judge import (
    apply_assessment,
    judge_free_text,
    judge_interaction,
)
from app.skills.socratic_solver.teaching_agent.state import (
    evaluate_finish,
    new_state,
    set_milestones,
)

PROBLEM = "已知 f(x)=((sin x−cos x)sin2x)/sin x，求定义域、最小正周期和单调递减区间。"
QUESTIONS = [
    {"id": "q1", "label": "第(1)问", "text": "求定义域、最小正周期和单调递减区间"},
    {"id": "q2", "label": "第(2)问", "text": "求参数 m 的取值范围"},
]


class FakeChat:
    """按序返回预置响应的 chat_fn（ix_materials 同款调用契约）。"""

    def __init__(self, responses: list[str | None]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def __call__(self, messages, *, temperature, max_tokens, thinking, scene):
        self.calls.append(
            {
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "thinking": thinking,
                "scene": scene,
            }
        )
        return self.responses.pop(0) if self.responses else None


def _state(*, facts: list[str] | None = None) -> dict:
    st = new_state(PROBLEM, sub_questions=QUESTIONS[:1])
    st["focus"] = "第(1)问·定义域"
    milestones = [
        {
            "id": "m1",
            "sub_question_id": "q1",
            "label": "定义域",
            "required_facts": list(facts or ["x != k*pi"]),
            "source_step_indices": [0],
        }
    ]
    set_milestones(st, milestones)
    return st


def _plan() -> dict:
    return {
        "steps": [
            {"assertion": "由 sin x ≠ 0 得 x ≠ kπ", "reason": "分母不为零"},
            {"assertion": "当 x∈(π/2,π) 时 f(x) 单调递减", "reason": "第二问单调性"},
        ],
        "final_answer": "61/25",
    }


# --------------------------------------------------------------------------- #
# 自由文本判答
# --------------------------------------------------------------------------- #


async def test_free_text_equivalent_expression_is_valid_not_invalid(monkeypatch):
    """合法等价式必须走 SymPy 快通道判 valid，而不是落成 invalid。"""

    async def fake_equivalent(a, b, **kwargs):
        return True

    monkeypatch.setattr(ta_judge.mathcheck, "exprs_equivalent", fake_equivalent)
    chat = FakeChat([])
    plan = {"steps": [{"assertion": "$\\sin 2x = 2\\sin x\\cos x$", "reason": "二倍角"}]}

    result = await judge_free_text("$2\\sin x\\cos x$", focus="化简", plan=plan, chat_fn=chat)

    assert result["verdict"] == "valid"
    assert result["misconception"] is None
    assert result["evidence"]
    # 快速通道已判定，不应再调用 LLM
    assert chat.calls == []


async def test_free_text_fastpath_false_with_variable_gate_marks_invalid(monkeypatch):
    """快通道确认不等价（且变量门通过）时，可确定性判 invalid，不再浪费 LLM。"""

    async def fake_equivalent(a, b, **kwargs):
        return False

    monkeypatch.setattr(ta_judge.mathcheck, "exprs_equivalent", fake_equivalent)
    chat = FakeChat([])
    plan = {"steps": [{"assertion": "$\\sin 2x = 2\\sin x\\cos x$", "reason": "二倍角"}]}

    result = await judge_free_text("$\\sin x$", focus="化简", plan=plan, chat_fn=chat)

    assert result["verdict"] == "invalid"
    assert result["misconception"] is None
    assert chat.calls == []


async def test_free_text_uses_milestone_required_fact_from_ta_plan():
    """plan 内含 plan['ta'] 时，期望事实应取当前里程碑的 required_facts。"""

    class CapturingChat(FakeChat):
        async def __call__(self, messages, **kwargs):
            result = await super().__call__(messages, **kwargs)
            self.last_prompt = messages[0]["content"]
            return result

    chat = CapturingChat(
        [
            json.dumps(
                {"verdict": "valid", "feedback": "对", "evidence": [], "misconception": None},
                ensure_ascii=False,
            )
        ]
    )
    st = _state(facts=["x != k*pi"])
    plan = {"steps": [{"assertion": "由 sin x ≠ 0 得 x ≠ kπ", "reason": "分母"}], "ta": st}

    result = await judge_free_text(
        "分母不能为零，所以定义域是 x≠kπ", focus="第(1)问·定义域", plan=plan, chat_fn=chat
    )

    assert result["verdict"] == "valid"
    assert "x != k*pi" in chat.last_prompt


async def test_free_text_llm_judge_uses_socratic_ta_judge_scene():
    chat = FakeChat(
        [
            json.dumps(
                {
                    "verdict": "partial",
                    "feedback": "只差 k∈Z 的说明",
                    "evidence": [{"claim": "x ≠ kπ", "kind": "fact", "confidence": 0.7}],
                    "misconception": None,
                },
                ensure_ascii=False,
            )
        ]
    )

    result = await judge_free_text(
        "分母 sin x 不能为零，所以 x≠kπ", focus="定义域", plan=_plan(), chat_fn=chat
    )

    assert result["verdict"] == "partial"
    assert result["feedback"] == "只差 k∈Z 的说明"
    assert chat.calls[0]["scene"] == "socratic_ta_judge"
    assert chat.calls[0]["temperature"] == 0.2


async def test_free_text_unknown_does_not_create_negative_evidence():
    chat = FakeChat(
        [
            json.dumps(
                {
                    "verdict": "unknown",
                    "feedback": "我需要再确认你的意思",
                    "evidence": [
                        {"claim": "我不太确定怎么开始", "kind": "fact", "confidence": 0.2}
                    ],
                    "misconception": "计算错误",
                },
                ensure_ascii=False,
            )
        ]
    )

    result = await judge_free_text("我不太确定怎么开始", focus="定义域", plan=_plan(), chat_fn=chat)
    assert result["verdict"] == "unknown"
    assert result["evidence"] == []
    assert result["misconception"] is None

    st = _state()
    assessment = Assessment(
        status="attempt",
        evidence=[EvidenceClaim(claim="我不太确定怎么开始", kind="fact", confidence=0.2)],
    )
    apply_assessment(st, message_id="msg-1", assessment=assessment, judge_result=result)

    assert st["student_evidence"] == []
    assert st["milestones"][0]["status"] == "open"


async def test_free_text_llm_invalid_json_falls_back_to_unknown_without_negative_evidence():
    chat = FakeChat(["这不是 JSON"])
    result = await judge_free_text("我随便写一句", focus="定义域", plan=_plan(), chat_fn=chat)
    assert result["verdict"] == "unknown"
    assert result["evidence"] == []


# --------------------------------------------------------------------------- #
# 结构化交互判答
# --------------------------------------------------------------------------- #


def test_choice_judge_uses_private_correct_ids_not_position():
    spec = {
        "correct_ids": ["b"],
        "options": [
            {"id": "a", "text": "先展开 sin2x"},
            {"id": "b", "text": "先看分母不为零"},
        ],
    }

    # 正确项在第二位：按位置判会把它判错，按 id 判必须 valid。
    assert judge_interaction("choice", spec, {"option_id": "b"})["verdict"] == "valid"
    # 首位选项不是正确项。
    assert judge_interaction("choice", spec, {"option_id": "a"})["verdict"] == "invalid"
    # 位置索引不是 id：未知 payload，不判错。
    assert judge_interaction("choice", spec, {"option_index": 0})["verdict"] == "unknown"
    # 多选部分命中 → partial。
    multi = {"correct_ids": ["a", "b"], "options": spec["options"]}
    assert judge_interaction("choice", multi, {"option_ids": ["a"]})["verdict"] == "partial"


def test_choice_judge_works_with_private_correct_ids_only():
    """pending_interaction["private"] 只存 correct_ids 时，按 id 仍可判答。"""
    spec = {"correct_ids": ["b"]}
    assert judge_interaction("choice", spec, {"option_id": "b"})["verdict"] == "valid"
    assert judge_interaction("choice", spec, {"option_id": "a"})["verdict"] == "invalid"


def test_choice_judge_maps_option_text_to_id_without_using_position():
    spec = {
        "correct_ids": ["b"],
        "options": [
            {"id": "a", "text": "先展开 sin2x"},
            {"id": "b", "text": "先看分母不为零"},
        ],
    }
    out = judge_interaction("choice", spec, {"text": "先看分母不为零"})
    assert out["verdict"] == "valid"


def test_judge_interaction_delegates_known_forms_to_ix_judge(monkeypatch):
    captured: dict = {}

    def fake_judge(form, spec, payload):
        captured.update({"form": form, "spec": spec, "payload": payload})
        return {
            "verdict": "correct",
            "feedback_hint": "空位全对",
            "misconception": None,
            "form_detail": {},
        }

    monkeypatch.setattr(ta_judge.ix_judge, "judge", fake_judge)
    out = judge_interaction("cloze", {"_answers": {"b1": "2"}}, {"blanks": {"b1": "2"}})

    assert out["verdict"] == "valid"
    assert out["feedback"] == "空位全对"
    assert captured == {
        "form": "cloze",
        "spec": {"_answers": {"b1": "2"}},
        "payload": {"blanks": {"b1": "2"}},
    }


def test_judge_interaction_unknown_form_is_unknown_not_invalid():
    out = judge_interaction("free_text", {}, {"text": "先看分母"})
    assert out["verdict"] == "unknown"
    assert out["misconception"] is None


# --------------------------------------------------------------------------- #
# 证据写回与完成闸门
# --------------------------------------------------------------------------- #


def test_apply_assessment_marks_milestone_done_only_when_all_facts_evidenced():
    st = _state(facts=["x != k*pi", "T = pi"])
    partial_output = TurnOutput(
        reply_md="",
        assessment=Assessment(
            status="attempt",
            evidence=[
                EvidenceClaim(claim="x ≠ kπ", kind="fact", confidence=0.95),
            ],
        ),
        milestone_updates=[{"id": "m1", "status": "done", "reason": "只写了一个事实"}],
    )
    summary = apply_assessment(
        st,
        message_id="msg-1",
        assessment=partial_output,
        judge_result={"verdict": "valid", "verification": "sympy_checked"},
    )

    # 只覆盖部分 required facts：done 必须降级为 open
    assert st["milestones"][0]["status"] == "open"
    assert summary["downgraded"] == ["m1"]
    assert evaluate_finish(st)["allowed"] is False

    complete_output = TurnOutput(
        reply_md="",
        assessment=Assessment(
            status="attempt",
            evidence=[
                EvidenceClaim(claim="x ≠ kπ", kind="fact", confidence=0.95),
                EvidenceClaim(claim="T = π", kind="fact", confidence=0.95),
            ],
        ),
        milestone_updates=[{"id": "m1", "status": "done", "reason": "两个事实都成立"}],
    )
    apply_assessment(
        st,
        message_id="msg-2",
        assessment=complete_output,
        judge_result={"verdict": "valid", "verification": "sympy_checked"},
    )

    assert st["milestones"][0]["status"] == "done"
    assert evaluate_finish(st) == {"allowed": True, "status": "complete", "missing": []}


def test_apply_assessment_ignores_unknown_verdict_and_unknown_milestone():
    st = _state()
    output = TurnOutput(
        reply_md="",
        assessment=Assessment(
            status="attempt",
            evidence=[EvidenceClaim(claim="x ≠ kπ", kind="fact", confidence=0.9)],
        ),
        milestone_updates=[
            {"id": "m1", "status": "done", "reason": "模型提议"},
            {"id": "m99", "status": "done", "reason": "不存在的里程碑"},
        ],
    )
    summary = apply_assessment(
        st, message_id="msg-1", assessment=output, judge_result={"verdict": "unknown"}
    )

    assert st["student_evidence"] == []
    assert st["milestones"][0]["status"] == "open"
    assert all(item["id"] != "m99" for item in summary["milestones_updated"])


def test_partial_does_not_reissue_or_complete_goal():
    st = _state()
    pending_before = {
        "form": "expr_input",
        "prompt": "写出定义域",
        "spec": {"skeleton": "x ≠ ?"},
        "allow_text_fallback": True,
        "private": {},
    }
    st["pending_interaction"] = dict(pending_before)
    output = TurnOutput(
        reply_md="",
        assessment=Assessment(
            status="attempt",
            evidence=[EvidenceClaim(claim="先看分母", kind="strategy", confidence=0.6)],
        ),
        milestone_updates=[{"id": "m1", "status": "done", "reason": "只是方向"}],
    )

    summary = apply_assessment(
        st, message_id="msg-1", assessment=output, judge_result={"verdict": "partial"}
    )

    assert st["milestones"][0]["status"] == "open"
    assert summary["downgraded"] == ["m1"]
    assert evaluate_finish(st)["allowed"] is False
    # partial 不重发/不撤销原交互卡
    assert st["pending_interaction"] == pending_before


def test_apply_assessment_writes_strategy_evidence_without_milestone_binding():
    st = _state()
    output = TurnOutput(
        reply_md="",
        assessment=Assessment(
            status="attempt",
            evidence=[EvidenceClaim(claim="先展开 sin2x", kind="strategy", confidence=0.8)],
        ),
    )
    apply_assessment(st, message_id="msg-1", assessment=output, judge_result={"verdict": "valid"})

    assert len(st["student_evidence"]) == 1
    assert st["student_evidence"][0]["kind"] == "strategy"
    assert st["student_evidence"][0]["milestone_id"] is None
    assert st["student_evidence"][0]["status"] == "valid"


# --------------------------------------------------------------------------- #
# 提示词资产
# --------------------------------------------------------------------------- #


def test_prompts_include_teaching_system_prompt_and_templates():
    system = prompts.SYSTEM_PROMPT
    for field in ("reply_md", "assessment", "milestone_updates", "interaction", "tool_requests"):
        assert field in system
    # 设计 §5.2 的核心纪律：合法解法不得判错、不提前泄露后续答案、证据才算完成
    assert "成立" in system
    assert "不提前" in system
    assert "证据" in system

    assert "{expected}" in prompts.JUDGE_PROMPT
    assert "{answer}" in prompts.JUDGE_PROMPT
    assert "unknown" in prompts.JUDGE_PROMPT
    assert "{steps}" in prompts.MILESTONE_PROMPT
    assert "required_facts" in prompts.MILESTONE_PROMPT
    assert prompts.FALLBACK_TEXT.strip()
