"""teaching_agent_v1 里程碑播种测试（Task 8）。

覆盖：
- plan 无 steps → False（不产生可完成里程碑）；
- 无 LLM 时按参考步骤确定性播种（每个 assertion 一个 milestone）；
- MILESTONE_PROMPT 提议的 fact 必须能在参考解中找到，否则丢弃；
- 同一会话重复播种幂等；
- required_facts 为空不能标记可完成。
"""

from __future__ import annotations

import json

from app.skills.socratic_solver.teaching_agent import engine as ta_engine
from app.skills.socratic_solver.teaching_agent import state as ta_state
from app.skills.socratic_solver.teaching_agent.state import (
    evaluate_finish,
    new_state,
    seed_milestones,
)

QUESTION = "已知函数 f(x)=((sin x−cos x)sin2x)/sin x。" "（1）求定义域、最小正周期和单调递减区间。"


def _plan(steps=None, final_answer="（1）D=R\\{kπ}，T=2π"):
    return {
        "steps": (
            steps
            if steps is not None
            else [
                {"assertion": "由 sin x ≠ 0 得定义域 x ≠ kπ（k∈Z）", "reason": "分母不为零"},
                {"assertion": "最小正周期 T=2π", "reason": "公共周期"},
            ]
        ),
        "final_answer": final_answer,
    }


def _state(question: str = QUESTION) -> dict:
    return new_state(
        question,
        sub_questions=[{"id": "q1", "label": "第(1)问", "text": "求定义域、最小正周期"}],
    )


async def test_no_steps_returns_false_and_gate_rejects():
    st = _state()
    assert await seed_milestones(st, _plan(steps=[])) is False
    assert evaluate_finish(st)["allowed"] is False
    assert all(m["required_facts"] == [] for m in st["milestones"])


async def test_fallback_creates_one_milestone_per_step():
    st = _state()
    plan = _plan()
    assert await seed_milestones(st, plan) is True

    milestones = st["milestones"]
    assert len(milestones) == 2
    assert [m["required_facts"] for m in milestones] == [
        ["由 sin x ≠ 0 得定义域 x ≠ kπ（k∈Z）"],
        ["最小正周期 T=2π"],
    ]
    assert [m["source_step_indices"] for m in milestones] == [[0], [1]]
    assert all(m["sub_question_id"] == "q1" for m in milestones)
    assert all(m["status"] == "open" for m in milestones)
    # 没有学生证据时不能完成
    assert evaluate_finish(st)["allowed"] is False


async def test_llm_proposed_fact_not_in_reference_is_dropped():
    async def fake_chat(messages, *, temperature, max_tokens, thinking, scene):
        assert scene == "socratic_ta_milestone"
        return json.dumps(
            [
                {
                    "sub_question_id": "q1",
                    "label": "定义域",
                    "required_facts": ["x != k*pi", "伪造的结论 42"],
                    "source_step_indices": [0, 9],
                },
                {
                    "sub_question_id": "q1",
                    "label": "周期",
                    "required_facts": ["T=2π"],
                    "source_step_indices": [1],
                },
            ],
            ensure_ascii=False,
        )

    st = _state()
    assert await seed_milestones(st, _plan(), chat_fn=fake_chat) is True

    milestones = st["milestones"]
    assert len(milestones) == 2
    assert milestones[0]["required_facts"] == ["x != k*pi"]
    assert milestones[0]["source_step_indices"] == [0]
    assert milestones[1]["required_facts"] == ["T=2π"]
    assert all("伪造" not in f for m in milestones for f in m["required_facts"])


async def test_llm_all_invalid_falls_back_to_steps():
    async def fake_chat(messages, *, temperature, max_tokens, thinking, scene):
        return json.dumps(
            [
                {
                    "sub_question_id": "q1",
                    "label": "空",
                    "required_facts": [],
                    "source_step_indices": [],
                }
            ],
            ensure_ascii=False,
        )

    st = _state()
    assert await seed_milestones(st, _plan(), chat_fn=fake_chat) is True
    assert len(st["milestones"]) == 2
    assert all(m["required_facts"] for m in st["milestones"])
    assert evaluate_finish(st)["allowed"] is False


async def test_seed_milestones_is_idempotent():
    st = _state()
    plan = _plan()
    assert await seed_milestones(st, plan) is True
    first = [dict(m) for m in st["milestones"]]
    st["milestones"][0]["status"] = "done"

    calls: list = []

    async def fake_chat(messages, *, temperature, max_tokens, thinking, scene):
        calls.append(1)
        return json.dumps([{"sub_question_id": "q1", "label": "重播", "required_facts": []}])

    assert await seed_milestones(st, plan, chat_fn=fake_chat) is True
    assert calls == []
    assert len(st["milestones"]) == len(first)
    assert [m["id"] for m in st["milestones"]] == [m["id"] for m in first]
    assert st["milestones"][0]["status"] == "done"  # 已有学习状态不被重播覆盖


async def test_llm_sub_question_mapping_and_empty_placeholder_rejected():
    async def fake_chat(messages, *, temperature, max_tokens, thinking, scene):
        # 只给 q1 播种；q2 必须保留空占位 → 完成闸门拒绝
        return json.dumps(
            [
                {
                    "sub_question_id": "q1",
                    "label": "定义域",
                    "required_facts": ["x != k*pi"],
                    "source_step_indices": [0],
                }
            ],
            ensure_ascii=False,
        )

    st = new_state(
        QUESTION + "（2）求参数 m 的取值范围。",
        sub_questions=[
            {"id": "q1", "label": "第(1)问", "text": "求定义域"},
            {"id": "q2", "label": "第(2)问", "text": "求参数 m"},
        ],
    )
    assert await seed_milestones(st, _plan(), chat_fn=fake_chat) is True

    q1_facts = [
        fact
        for milestone in st["milestones"]
        if milestone["sub_question_id"] == "q1"
        for fact in milestone["required_facts"]
    ]
    assert "x != k*pi" in q1_facts
    assert any("T=2π" in fact for fact in q1_facts)
    assert any(
        milestone["sub_question_id"] == "q2" and milestone["required_facts"] == []
        for milestone in st["milestones"]
    )
    assert evaluate_finish(st)["allowed"] is False


def test_engine_reexports_seed_milestones():
    assert ta_engine.seed_milestones is ta_state.seed_milestones
