"""Teaching Agent v1 上下文预算测试（2026-11-30 上下文整改）。"""

from __future__ import annotations

from app.skills.socratic_solver.teaching_agent.context import build_messages
from app.skills.socratic_solver.teaching_agent.context_budget import (
    fit_history,
    load_conversation_history,
)
from app.skills.socratic_solver.teaching_agent.state import new_state


def test_fit_history_keeps_recent_user_messages_and_order():
    history = []
    for index in range(20):
        history.append({"role": "user", "content": f"学生发言{index}"})
        history.append({"role": "assistant", "content": f"导师回复{index}"})

    kept, meta = fit_history(
        history,
        max_chars=2_000,
        max_messages=16,
        min_user_messages=8,
        per_message_chars=500,
    )

    student_texts = [item["content"] for item in kept if item["role"] == "user"]
    assert "学生发言19" in student_texts
    assert "学生发言12" in student_texts
    assert "学生发言11" not in student_texts
    assert kept == sorted(kept, key=lambda item: history.index(item))
    assert meta["loaded"] == 40
    assert meta["kept"] < 40
    assert meta["dropped"] > 0


def test_fit_history_respects_char_budget_and_clips_single_message():
    history = [
        {"role": "user", "content": "旧" * 5_000},
        {"role": "assistant", "content": "答" * 5_000},
        {"role": "user", "content": "最新问题"},
    ]
    kept, meta = fit_history(
        history,
        max_chars=1_000,
        max_messages=10,
        min_user_messages=1,
        per_message_chars=300,
    )
    assert kept
    assert all(len(item["content"]) <= 301 for item in kept)
    assert kept[-1]["content"] == "最新问题"
    assert meta["chars"] <= 1_100


async def test_load_history_without_conversation_is_safe():
    class Ctx:
        message_id = "m1"

    history, meta = await load_conversation_history(Ctx())
    assert history == []
    assert meta["reason"] == "no_conversation_id"


def test_build_messages_uses_real_history_roles_and_current_message_once():
    st = new_state("求 f(x) 的定义域。")
    st["focus"] = "定义域"
    history = [
        {"role": "user", "content": "我先看分母"},
        {"role": "assistant", "content": "可以，分母要满足什么？"},
    ]
    messages = build_messages(
        st,
        {"steps": [], "final_answer": ""},
        student_message="分母不能为 0",
        history=history,
        history_meta={"kept": 2},
    )

    assert messages[0]["role"] == "system"
    assert messages[1] == history[0]
    assert messages[2] == history[1]
    assert messages[-1]["role"] == "user"
    assert messages[-1]["content"] == "分母不能为 0"
    assert sum(1 for item in messages if item["content"] == "分母不能为 0") == 1
    assert "本轮对话窗口" in messages[0]["content"]
