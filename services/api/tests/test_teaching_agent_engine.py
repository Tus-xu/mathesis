"""teaching_agent_v1 回合引擎与 SSE 测试（Task 6）。

使用 fake executor/LLM（参考 ``tests/test_guided_v4_engine.py``），不连真实
数据库/模型/沙箱。覆盖：
- 开局自然文本、无默认选择题；
- 合法策略被 LLM 误判时不自动回溯/恢复；
- 具体错误反馈、无恢复卡；
- 学生插问保持待作答卡；
- 工具循环（≤2）与工具失败诚实降级；
- 无证据完成提议被闸门拒绝并追加“还差……”；
- choice 卡不暴露 correct ids/index；
- plan["ta"] 持久化；
- 解析失败重试一次后安全兜底；
- knowledge / figure / interaction 事件。
"""

from __future__ import annotations

import json

import pytest

from app.skills.socratic_solver.teaching_agent import engine as ta_engine
from app.skills.socratic_solver.teaching_agent import knowledge_card
from app.skills.socratic_solver.teaching_agent import state as ta_state
from app.skills.socratic_solver.teaching_agent.prompts import FALLBACK_TEXT

PROBLEM = (
    "已知函数 f(x)=((sin x−cos x)sin2x)/sin x。"
    "（1）求定义域、最小正周期和单调递减区间；（2）求参数 m 的取值范围。"
)


class _NoopSavepoint:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeDB:
    def __init__(self):
        self.commits = 0

    def begin_nested(self):
        return _NoopSavepoint()

    @property
    def no_autoflush(self):
        import contextlib

        return contextlib.nullcontext()

    async def commit(self):
        self.commits += 1

    async def execute(self, *args, **kwargs):
        return None

    async def flush(self):
        return None


class FakeCtx:
    def __init__(self):
        self.db = FakeDB()
        self.rag = None
        self.request_id = "test"
        self.message_id = "msg-server"


class FakeSession:
    def __init__(self, plan):
        self.id = "00000000-0000-0000-0000-000000000002"
        self.plan = plan
        self.question_text = (plan.get("ta") or {}).get("problem", {}).get("text") or PROBLEM
        self.status = "active"
        self.completed_at = None


class FakeExecutor:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.payloads: list[dict] = []

    async def _chat(self, ctx, messages, *, temperature, max_tokens, thinking, scene):
        self.calls.append(
            {
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "thinking": thinking,
                "scene": scene,
            }
        )
        if scene == "socratic_ta_turn":
            return self.responses.pop(0) if self.responses else None
        if scene == "socratic_ta_interaction":
            # 交互设计器（AI 驱动）在测试里返回一个最小可渲染卡，避免真实模型调用。
            return json.dumps(
                {
                    "form": "expr_input",
                    "prompt": "用符号键写出这一步",
                    "spec": {"prompt": "写出你的结论", "expected": "x", "keypad": ["x"]},
                    "allow_text_fallback": False,
                },
                ensure_ascii=False,
            )
        return None

    async def _write_plan_merge(self, db, session_id, payload):
        self.payloads.append(payload)

    @staticmethod
    def _set_plan_committed(session, plan):
        session.plan = plan


def _turn(reply: str = "我们继续。", *, assessment=None, **extra) -> str:
    data = {
        "reply_md": reply,
        "assessment": assessment or {"status": "unclear", "observed": "", "evidence": []},
    }
    data.update(extra)
    return json.dumps(data, ensure_ascii=False)


def make_plan() -> dict:
    plan = ta_engine.initial_plan_payload(PROBLEM)
    plan["solve_pending"] = False
    plan["solve_failed"] = False
    plan["steps"] = [
        {
            "assertion": "由 sin x ≠ 0 得定义域 x ≠ kπ（k∈Z）",
            "reason": "分母不为零",
            "verified": True,
        },
        {"assertion": "f(x) 化简为 2(sin x−cos x)cos x", "reason": "二倍角展开", "verified": True},
        {"assertion": "最小正周期 T=2π", "reason": "sin2x 与 cosx 公共周期", "verified": True},
        {"assertion": "单调递减区间为 (π/2+kπ, 3π/4+kπ)", "reason": "整体代换", "verified": True},
    ]
    plan["final_answer"] = "（1）D=R\\{kπ}，T=2π；（2）m∈(0,1)"
    return plan


def _seed_milestone(plan: dict, facts: list[str]) -> None:
    st = ta_state.load_state(plan)
    ta_state.set_milestones(
        st,
        [
            {
                "id": "m1",
                "sub_question_id": "q1",
                "label": "定义域",
                "required_facts": facts,
                "source_step_indices": [0],
            }
        ],
    )
    plan["ta"] = st


async def _collect(gen):
    return [event async for event in gen]


def _tokens(events) -> str:
    return "".join(str(e["data"].get("text") or "") for e in events if e["type"] == "token")


def _cards(events) -> list[dict]:
    return [e["data"] for e in events if e["type"] == "card"]


def _card_types(events) -> list[str]:
    return [str(card.get("card_type") or "") for card in _cards(events)]


@pytest.fixture(autouse=True)
def _stub_free_text_judge(monkeypatch):
    """默认把自由文本判答固定为 valid（测试不触发真实 SymPy/LLM）。"""

    async def fake_judge(*args, **kwargs):
        return {
            "verdict": "valid",
            "feedback": "",
            "evidence": [],
            "misconception": None,
            "via": "test",
        }

    monkeypatch.setattr(ta_engine, "judge_free_text", fake_judge)


# --------------------------------------------------------------------------- #
# 开局与基本回合
# --------------------------------------------------------------------------- #


async def test_enter_guided_emits_natural_text_and_structured_interaction_card():
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor([_turn("我们从定义域开始。先看分母 sin x，它什么时候为零？")])

    events = await _collect(ta_engine.enter_guided(executor, session, FakeCtx(), {}))

    assert "定义域" in _tokens(events)
    # 新验收要求：每一步数学引导都给结构化交互（公式键/选项），不让学生靠聊天框敲公式；
    # 但也不回到旧的“固定选择题”默认——这里应是 expr_input，不是 step_choice。
    assert "socratic_step_choice" not in _card_types(events)
    assert "socratic_interaction" in _card_types(events)
    assert (
        next(c for c in _cards(events) if c.get("card_type") == "socratic_interaction")["form"]
        == "expr_input"
    )
    assert session.plan["engine"] == ta_engine.ENGINE
    assert session.plan["ta"]["budget"]["turns"] == 1
    assert executor.payloads and executor.payloads[-1]["engine"] == ta_engine.ENGINE


async def test_enter_guided_passes_thinking_preference_and_larger_budget():
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor([_turn("我们从定义域开始。先看分母 sin x，它什么时候为零？")])

    await _collect(ta_engine.enter_guided(executor, session, FakeCtx(), {"thinking": True}))

    call = executor.calls[0]
    assert call["thinking"] is True
    assert call["max_tokens"] > 1_200


async def test_llm_wrong_on_legit_strategy_does_not_emit_backtrack(monkeypatch):
    judge_calls: list[dict] = []

    async def fake_judge(*args, **kwargs):
        # 模拟一个过严的 LLM 判答：合法路线被误判 invalid。
        judge_calls.append({"args": args, "kwargs": kwargs})
        return {
            "verdict": "invalid",
            "feedback": "这个方向还差一点",
            "evidence": [],
            "misconception": None,
            "via": "llm",
        }

    monkeypatch.setattr(ta_engine, "judge_free_text", fake_judge)
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "先展开 sin 2x 是成立的路线。我们把 sin2x 写成 2sinx·cosx，再和分母约分。",
                assessment={
                    "status": "attempt",
                    "observed": "学生提出先展开 sin2x",
                    "evidence": [{"claim": "先展开 sin2x", "kind": "strategy", "confidence": 0.8}],
                },
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor, session, "先展开 sin2x 试试", "attempt", FakeCtx(), {}, client_msg_id="msg-1"
        )
    )

    assert "sin 2x" in _tokens(events)
    types = _card_types(events)
    assert "socratic_backtrack" not in types
    assert "socratic_resume" not in types
    assert "socratic_complete" not in types
    # 纯策略不走事实判答：不会被当前焦点的 expected fact 判错。
    assert judge_calls == []
    evidence = session.plan["ta"]["student_evidence"]
    assert any(item["kind"] == "strategy" and item["status"] == "valid" for item in evidence)
    assert all(item["status"] != "invalid" for item in evidence)


async def test_strategy_only_under_different_focus_is_valid_not_fact_judged(monkeypatch):
    """焦点是定义域时，学生提出“先展开 sin2x”只是策略，不得按定义域事实判错。"""
    judge_calls: list[dict] = []

    async def fake_judge(*args, **kwargs):
        judge_calls.append({"args": args, "kwargs": kwargs})
        return {
            "verdict": "invalid",
            "feedback": "方向还差一点",
            "evidence": [],
            "misconception": None,
            "via": "llm",
        }

    monkeypatch.setattr(ta_engine, "judge_free_text", fake_judge)
    plan = make_plan()
    _seed_milestone(plan, ["x != k*pi"])
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "先展开 sin2x 是合法路线，我们先把 sin2x 写成 2sinx·cosx。",
                assessment={
                    "status": "attempt",
                    "observed": "学生只给出策略方向",
                    "evidence": [{"claim": "先展开 sin2x", "kind": "strategy", "confidence": 0.8}],
                },
            )
        ]
    )

    await _collect(
        ta_engine.handle_message(
            executor, session, "先展开 sin2x", "attempt", FakeCtx(), {}, client_msg_id="msg-s1"
        )
    )

    assert judge_calls == []
    evidence = session.plan["ta"]["student_evidence"]
    strategy = [item for item in evidence if item["kind"] == "strategy"]
    assert strategy and all(item["status"] == "valid" for item in strategy)
    assert not any(item["kind"] == "fact" and item["status"] == "invalid" for item in evidence)
    assert not any(item["status"] == "invalid" for item in evidence)
    # 策略不等于结论：里程碑仍未完成。
    assert session.plan["ta"]["milestones"][0]["status"] == "open"


async def test_legitimate_alternate_expression_not_invalidated(monkeypatch):
    """等价替代写法（2sinxcosx 代替 sin2x）经判答为 valid，不得写负面证据。"""

    async def fake_judge(*args, **kwargs):
        return {
            "verdict": "valid",
            "feedback": "等价变形成立",
            "evidence": [{"claim": "2sinxcosx", "kind": "fact", "confidence": 0.95}],
            "misconception": None,
            "via": "sympy",
        }

    monkeypatch.setattr(ta_engine, "judge_free_text", fake_judge)
    plan = make_plan()
    _seed_milestone(plan, ["sin2x = 2 sinx cosx"])
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "2sinx·cosx 与 sin2x 等价，写法成立。",
                assessment={
                    "status": "attempt",
                    "observed": "学生写出等价形式",
                    "evidence": [{"claim": "2sinxcosx", "kind": "fact", "confidence": 0.9}],
                },
            )
        ]
    )

    await _collect(
        ta_engine.handle_message(
            executor, session, "2sinxcosx", "attempt", FakeCtx(), {}, client_msg_id="msg-a1"
        )
    )

    evidence = session.plan["ta"]["student_evidence"]
    assert evidence
    assert all(item["status"] == "valid" for item in evidence)
    assert not any(item["status"] == "invalid" for item in evidence)


async def test_wrong_emits_specific_feedback_no_resume_card(monkeypatch):
    async def fake_judge(*args, **kwargs):
        return {
            "verdict": "invalid",
            "feedback": "部分周期推不出整体周期",
            "evidence": [],
            "misconception": "周期误概念",
            "via": "llm",
        }

    monkeypatch.setattr(ta_engine, "judge_free_text", fake_judge)
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "你把 sin2x 的周期当成了 f(x) 的周期。部分的周期推不出整体的周期，"
                "我们回到周期定义再检查一次。",
                assessment={"status": "attempt", "observed": "周期误概念", "evidence": []},
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor, session, "sin2x 的周期是 π，所以 f 的周期是 π", "attempt", FakeCtx(), {}
        )
    )

    assert "部分的周期推不出整体的周期" in _tokens(events)
    types = _card_types(events)
    assert "socratic_resume" not in types
    assert "socratic_backtrack" not in types


async def test_attempt_turn_replaces_stale_pending_with_new_interaction():
    """学生用自由文本推进到下一步时，旧待作答卡必须被新卡替换。

    真实缺陷：上一张 cloze/expr_input 卡还在 pending，学生发「回到题目，继续」；
    主模型只回自然语言（未按 JSON），交互设计器因 pending 被跳过，随后
    assessment.status=attempt 又把 pending 清空 → 学生看到问题但没有可作答卡。
    """
    plan = make_plan()
    plan["ta"]["pending_interaction"] = {
        "form": "cloze",
        "prompt": "先把分母约掉",
        "spec": {"body_latex": "x=□_1", "blanks": [{"id": "b1"}]},
        "allow_text_fallback": False,
        "private": {"_answers": {"b1": "1"}, "interaction_id": "ix-stale"},
    }
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            "好，回到刚才卡住的地方。把 sin2x 代进去，约掉 sin x，先把它展开成两项写出来。",
            "好，回到刚才那一步。约掉 sin x 后，把剩下的式子展开成两项写出来。",
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor, session, "回到题目，继续刚才的步骤。", None, FakeCtx(), {}
        )
    )

    types = _card_types(events)
    assert "socratic_interaction" in types
    st = session.plan["ta"]
    assert st["pending_interaction"]["form"] == "expr_input"
    assert st["pending_interaction"]["private"]["interaction_id"] != "ix-stale"
    assert st["pending_interaction"]["prompt"] == "用符号键写出这一步"


async def test_question_interruption_answers_and_keeps_pending_interaction():
    plan = make_plan()
    pending = {
        "form": "expr_input",
        "prompt": "写出定义域",
        "spec": {"skeleton": "x ≠ ?"},
        "allow_text_fallback": True,
        "private": {"_answers": {"b1": "x≠kπ"}, "interaction_id": "ix-keep"},
    }
    plan["ta"]["pending_interaction"] = dict(pending)
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "因为 sin x 在分母上，分母不能为零，所以 sin x ≠ 0。",
                assessment={
                    "status": "question",
                    "observed": "学生问为什么要看分母",
                    "evidence": [],
                },
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(executor, session, "为什么要看分母？", None, FakeCtx(), {})
    )

    assert "分母不能为零" in _tokens(events)
    assert "socratic_resume" not in _card_types(events)
    kept = session.plan["ta"]["pending_interaction"]
    assert kept["form"] == "expr_input"
    assert kept["prompt"] == "写出定义域"
    assert kept["private"]["interaction_id"] == "ix-keep"


# --------------------------------------------------------------------------- #
# 工具循环 / 解析重试
# --------------------------------------------------------------------------- #


async def test_tool_loop_executes_and_second_call_produces_reply(monkeypatch):
    executed: list[dict] = []

    async def fake_execute_tool(name, args, *, ctx, session, st, plan, chat_fn):
        executed.append({"name": name, "args": args})
        return {"ok": True, "tool": name, "result": {"verdict": "valid"}, "reason": None}

    monkeypatch.setattr(ta_engine, "execute_tool", fake_execute_tool)
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "我先核对一下你写的定义域。",
                tool_requests=[
                    {"name": "check_math", "args": {"expr": "x != k*pi", "expected": "x != k*pi"}}
                ],
            ),
            _turn("核对成立：定义域就是 x ≠ kπ。你写得很完整。"),
        ]
    )

    events = await _collect(
        ta_engine.handle_message(executor, session, "定义域是 x≠kπ", "attempt", FakeCtx(), {})
    )

    assert executed == [
        {"name": "check_math", "args": {"expr": "x != k*pi", "expected": "x != k*pi"}}
    ]
    turn_calls = [call for call in executor.calls if call["scene"] == "socratic_ta_turn"]
    assert len(turn_calls) == 2
    # 第三个调用是 AI 交互设计器；不会影响工具二次回复的消息。
    second_messages = json.dumps(turn_calls[1]["messages"], ensure_ascii=False)
    assert "工具执行结果" in second_messages
    assert "check_math" in second_messages
    assert "核对成立" in _tokens(events)
    assert session.plan["ta"]["budget"]["tool_calls"] == 1


async def test_parse_failure_retries_once_then_safe_fallback():
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(["这不是 JSON", "这也不是 JSON"])

    events = await _collect(
        ta_engine.handle_message(executor, session, "随便写点", "attempt", FakeCtx(), {})
    )

    turn_calls = [call for call in executor.calls if call["scene"] == "socratic_ta_turn"]
    assert len(turn_calls) == 2
    assert turn_calls[1]["temperature"] == 0.1
    assert _tokens(events) == FALLBACK_TEXT
    # 解析失败仍尝试让 AI 设计器给一张真实交互卡；不是让学生只能看兜底文本。
    assert "socratic_interaction" in _card_types(events)
    assert session.plan["ta"]["budget"]["turns"] == 1


# --------------------------------------------------------------------------- #
# 完成闸门
# --------------------------------------------------------------------------- #


async def test_turn_unavailable_still_emits_fallback_card(monkeypatch):
    """provider 整体不可用时，兜底文案仍要带一个可作答组件，不能只留一句问句。"""
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor([])

    async def no_design(executor, ctx, output, st, plan, student_message, *, allow_replace=False):
        return output

    monkeypatch.setattr(ta_engine, "_design_interaction", no_design)
    events = await _collect(
        ta_engine.handle_message(executor, session, "随便写点", "attempt", FakeCtx(), {})
    )

    assert _tokens(events) == FALLBACK_TEXT
    assert "socratic_interaction" in _card_types(events)


async def test_completion_rejected_without_evidence_emits_partial_text():
    plan = make_plan()
    _seed_milestone(plan, ["x != k*pi"])
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "好，这道题就到这里。",
                finish_proposal={"status": "complete", "reason": "模型自述完成"},
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(executor, session, "我懂了", "attempt", FakeCtx(), {})
    )

    assert "socratic_complete" not in _card_types(events)
    assert "还差" in _tokens(events)
    assert session.plan["ta"]["status"] != "complete"


async def test_revealed_proposal_shows_answer_but_not_mastery():
    plan = make_plan()
    _seed_milestone(plan, ["x != k*pi"])
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "完整解答如下：定义域为 x≠kπ，最小正周期 T=2π。",
                finish_proposal={"status": "revealed", "reason": "学生请求直接看解答"},
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(executor, session, "直接给我看答案吧", None, FakeCtx(), {})
    )

    cards = _cards(events)
    complete = [card for card in cards if card.get("card_type") == "socratic_complete"]
    assert complete and complete[0]["completed"] is False
    assert complete[0]["status"] == "revealed"
    assert complete[0]["final_answer"]
    assert session.plan["ta"]["status"] == "revealed"
    assert session.plan["ta"]["milestones"][0]["assistance"] == "revealed"
    # 看过答案也是真实收口：会话必须落终态，旅程才能继续到课堂。
    assert session.status == "revealed"
    assert session.completed_at is not None


async def test_completion_allowed_with_real_evidence_emits_complete_card(monkeypatch):
    async def fake_judge(*args, **kwargs):
        return {
            "verdict": "valid",
            "feedback": "",
            "evidence": [{"claim": "x ≠ kπ", "kind": "fact", "confidence": 0.95}],
            "misconception": None,
            "via": "sympy",
        }

    monkeypatch.setattr(ta_engine, "judge_free_text", fake_judge)
    plan = make_plan()
    _seed_milestone(plan, ["x != k*pi"])
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "定义域写对了。",
                assessment={
                    "status": "attempt",
                    "observed": "学生给出定义域",
                    "evidence": [{"claim": "x ≠ kπ", "kind": "fact", "confidence": 0.95}],
                },
                milestone_updates=[{"id": "m1", "status": "done", "reason": "学生写出"}],
                finish_proposal={"status": "complete", "reason": "唯一里程碑完成"},
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "定义域是 x≠kπ，k∈Z",
            "attempt",
            FakeCtx(),
            {},
            client_msg_id="msg-e1",
        )
    )

    cards = _cards(events)
    complete = [card for card in cards if card.get("card_type") == "socratic_complete"]
    assert complete and complete[0]["completed"] is True
    assert session.plan["ta"]["status"] == "complete"


# --------------------------------------------------------------------------- #
# 卡片协议：choice 私有答案 / 其他 form
# --------------------------------------------------------------------------- #


async def test_choice_card_does_not_expose_correct_index_or_ids():
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "判断一下哪个方向成立。",
                interaction={
                    "form": "choice",
                    "prompt": "选一个方向",
                    "spec": {
                        "options": [
                            {"id": "a", "text": "先展开 sin2x"},
                            {"id": "b", "text": "先看分母不为零"},
                            {"id": "c", "text": "先求周期"},
                        ],
                        "correct_ids": ["b"],
                    },
                    "allow_text_fallback": True,
                },
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(executor, session, "怎么开始？", None, FakeCtx(), {})
    )

    cards = _cards(events)
    assert len(cards) == 1
    card = cards[0]
    assert card["card_type"] == "socratic_step_choice"
    assert card["options"] == ["先展开 sin2x", "先看分母不为零", "先求周期"]
    blob = json.dumps(card, ensure_ascii=False)
    assert "correct_ids" not in blob
    assert "correct_index" not in blob
    pending = session.plan["ta"]["pending_interaction"]
    assert pending["form"] == "choice"
    assert pending["private"]["correct_ids"] == ["b"]
    assert "correct_ids" not in json.dumps(pending["spec"], ensure_ascii=False)


async def test_non_choice_form_emits_socratic_interaction_without_private_spec():
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "把定义域写进空格。",
                interaction={
                    "form": "expr_input",
                    "prompt": "写出定义域",
                    "spec": {"skeleton": "x ≠ ?", "_answers": {"b1": "x≠kπ"}},
                    "allow_text_fallback": True,
                },
            )
        ]
    )

    events = await _collect(ta_engine.handle_message(executor, session, "好", None, FakeCtx(), {}))

    cards = _cards(events)
    assert len(cards) == 1
    card = cards[0]
    assert card["card_type"] == "socratic_interaction"
    assert card["form"] == "expr_input"
    assert card["prompt_lead"] == "写出定义域"
    assert "_answers" not in json.dumps(card["spec"], ensure_ascii=False)
    pending = session.plan["ta"]["pending_interaction"]
    assert pending["private"]["_answers"] == {"b1": "x≠kπ"}
    assert pending["private"]["interaction_id"]


async def test_interaction_submission_injects_judge_result_and_clears_pending():
    plan = make_plan()
    plan["ta"]["pending_interaction"] = {
        "form": "choice",
        "prompt": "选一个方向",
        "spec": {
            "options": [
                {"id": "a", "text": "先展开 sin2x"},
                {"id": "b", "text": "先看分母不为零"},
            ]
        },
        "allow_text_fallback": True,
        "private": {
            "options": [
                {"id": "a", "text": "先展开 sin2x"},
                {"id": "b", "text": "先看分母不为零"},
            ],
            "correct_ids": ["b"],
            "interaction_id": "ix-submit",
        },
    }
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "对，先看分母不为零。",
                assessment={"status": "attempt", "observed": "学生选择先看分母", "evidence": []},
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "先看分母不为零",
            "interact",
            FakeCtx(),
            {},
            tutor_interaction={"interaction_id": "ix-submit", "payload": {"option_id": "b"}},
            client_msg_id="msg-ix",
        )
    )

    first_user = executor.calls[0]["messages"][-1]["content"]
    assert "服务端判答结果" in first_user
    assert '"verdict": "valid"' in first_user
    assert "socratic_resume" not in _card_types(events)
    # 提交上一张卡后，交互设计器会为下一步生成新卡（不是旧卡残留）。
    pending = session.plan["ta"]["pending_interaction"]
    assert pending is not None
    assert pending["form"] == "expr_input"
    assert "先看分母" in _tokens(events)


# --------------------------------------------------------------------------- #
# 知识卡 / 图形事件
# --------------------------------------------------------------------------- #


async def test_knowledge_request_emits_socratic_knowledge_card(monkeypatch):
    async def fake_build_card(ctx, st, request, chat_fn):
        assert request["query"] == "sinx 的零点"
        return {
            "card_type": "socratic_knowledge",
            "title": "正弦函数的零点",
            "summary_md": "先回顾 sin x=0 的解。",
            "body_md": "由 sin x=0 得 x=kπ（k∈Z）。",
            "source": "textbook",
            "citations": [{"chunk_id": "c1", "doc_title": "必修一", "quote": "sin x=0"}],
            "blocks": [],
            "degraded": None,
            "return_label": "回到题目",
        }

    monkeypatch.setattr(ta_engine, "build_knowledge_card", fake_build_card)
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "我不直接讲答案，先看一张知识卡。",
                knowledge_request={"query": "sinx 的零点", "reason": "学生不会解 sinx=0"},
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(executor, session, "sinx=0 怎么解？", None, FakeCtx(), {})
    )

    cards = _cards(events)
    knowledge = [card for card in cards if card.get("card_type") == "socratic_knowledge"]
    assert knowledge and knowledge[0]["title"] == "正弦函数的零点"
    assert knowledge[0]["session_id"] == session.id


async def test_make_figure_tool_result_emits_figure_event(monkeypatch):
    async def fake_execute_tool(name, args, *, ctx, session, st, plan, chat_fn):
        assert name == "make_figure"
        return {
            "ok": True,
            "tool": "make_figure",
            "result": {
                "frames": [{"data_uri": "data:image/svg+xml;base64,AA==", "label": "单位圆"}],
                "figure_params": {"type": "trig_unit_circle", "params": {}},
            },
            "reason": None,
        }

    monkeypatch.setattr(ta_engine, "execute_tool", fake_execute_tool)
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "先看这张图。",
                tool_requests=[
                    {
                        "name": "make_figure",
                        "args": {"type": "trig_unit_circle", "params": {"angle_deg": 30}},
                    }
                ],
            ),
            _turn("图里能看到 sin θ 和 cos θ 的投影。"),
        ]
    )

    events = await _collect(
        ta_engine.handle_message(executor, session, "画个图看看", None, FakeCtx(), {})
    )

    figures = [event for event in events if event["type"] == "figure"]
    assert len(figures) == 1
    assert figures[0]["data"]["frames"][0]["label"] == "单位圆"


# --------------------------------------------------------------------------- #
# 持久化 / knowledge_card 单元
# --------------------------------------------------------------------------- #


async def test_state_persisted_under_ta_key():
    plan = make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor([_turn("我们从化简开始。")])

    await _collect(
        ta_engine.handle_message(
            executor, session, "开始吧", None, FakeCtx(), {}, client_msg_id="msg-p"
        )
    )

    assert executor.payloads
    payload = executor.payloads[-1]
    assert payload["engine"] == ta_engine.ENGINE
    assert "ta" in payload
    assert payload["ta"]["engine"] == ta_engine.ENGINE
    assert session.plan["engine"] == ta_engine.ENGINE
    assert session.plan["ta"]["budget"]["turns"] == 1


async def test_knowledge_card_maps_backtrack_layers_to_textbook_source(monkeypatch):
    async def fake_backtrack(**kwargs):
        return {
            "title": "回到「正弦函数」补一补",
            "subtitle": "先回顾 sin x=0 的解。",
            "layers": [
                {
                    "kp_code": "k1",
                    "title": "正弦函数的零点",
                    "body_md": "由 sin x=0 得 x=kπ（k∈Z）。",
                    "citations": [
                        {"chunk_id": "c1", "doc_title": "必修一", "quote": "sin x=0 的解为 x=kπ"}
                    ],
                }
            ],
            "degraded": None,
        }

    monkeypatch.setattr(knowledge_card, "build_backtrack", fake_backtrack)
    st = ta_state.new_state(
        PROBLEM, sub_questions=[{"id": "q1", "label": "第(1)问", "text": "定义域"}]
    )
    st["focus"] = "第(1)问·定义域"

    card = await knowledge_card.build_card(FakeCtx(), st, {"query": "sinx 的零点"}, None)

    assert card["card_type"] == "socratic_knowledge"
    assert card["source"] == "textbook"
    assert card["citations"][0]["chunk_id"] == "c1"
    assert "正弦函数的零点" in card["body_md"]
    assert card["return_label"] == "回到题目"


async def test_knowledge_card_returns_none_without_content(monkeypatch):
    async def fake_backtrack(**kwargs):
        return None

    monkeypatch.setattr(knowledge_card, "build_backtrack", fake_backtrack)
    st = ta_state.new_state(PROBLEM)
    assert await knowledge_card.build_card(FakeCtx(), st, {"query": "sinx 的零点"}, None) is None


def test_auto_knowledge_request_only_once_at_journey_open():
    st = ta_state.new_state("双曲线离心率")
    first = ta_engine._auto_knowledge_request(st, False)
    assert first is not None and first["query"]
    assert ta_engine._auto_knowledge_request(st, False) is None
    other = ta_state.new_state("双曲线离心率")
    assert ta_engine._auto_knowledge_request(other, True) is None


def test_auto_knowledge_relevance_blocks_wrong_conic_topic():
    problem = "已知双曲线 x^2/a^2-y^2/b^2=1 的离心率"
    assert (
        ta_engine._knowledge_relevant_to_problem(
            {"title": "抛物线的定义", "body_md": "到焦点与准线距离相等"}, problem
        )
        is False
    )
    assert (
        ta_engine._knowledge_relevant_to_problem(
            {"title": "双曲线的定义", "body_md": "到两焦点距离之差的绝对值为 2a"}, problem
        )
        is True
    )


def test_infer_knowledge_request_from_natural_card_intent():
    st = make_plan()["ta"]
    st["focus"] = "椭圆 a,b,c 关系"
    output = ta_engine.contracts.TurnOutput(
        reply_md="先给你放一张椭圆 a,b,c 关系的知识卡，看完你就清楚了。",
        assessment=ta_engine.contracts.Assessment(status="attempt", observed="fallback"),
    )
    ta_engine._infer_knowledge_request(output, "椭圆焦点和长轴、短轴是什么关系？给我一个卡片", st)
    assert output.knowledge_request["query"].startswith("椭圆焦点")
    assert ta_engine._should_emit_knowledge(output, "给我一个卡片", True, st) is True


def test_parse_design_json_repairs_latex_escapes():
    raw = (
        '{"form":"expr_input","prompt":"化简","spec":'
        '{"expected":"\\frac{4}{3}","hint":"\\sin x"}}'
    )
    data = ta_engine._parse_design_json(raw)
    assert data is not None
    assert data["spec"]["expected"] == r"\frac{4}{3}"
    assert data["spec"]["hint"] == r"\sin x"


def test_fallback_interaction_when_designer_returns_nothing():
    output = ta_engine.contracts.TurnOutput(
        reply_md="回到刚才那一步：φ 要同时满足两个条件，你试着定一下 φ 是多少？",
        assessment=ta_engine.contracts.Assessment(status="attempt", observed="fallback"),
    )
    interaction = ta_engine._fallback_interaction(output)
    assert interaction is not None
    assert interaction.form == "expr_input"
    assert interaction.prompt.endswith("？")
    assert interaction.allow_text_fallback is True


def test_fallback_interaction_recognises_imperative_math_actions():
    output = ta_engine.contracts.TurnOutput(
        reply_md="请判断下列结论是否正确。",
        assessment=ta_engine.contracts.Assessment(status="attempt", observed="fallback"),
    )
    interaction = ta_engine._fallback_interaction(output)
    assert interaction is not None and interaction.form == "expr_input"
    assert interaction.prompt.endswith("。")


def test_fallback_interaction_skips_demo_or_close_turn():
    output = ta_engine.contracts.TurnOutput(
        reply_md="以上是完整解答，本题到这里就收口了。",
        assessment=ta_engine.contracts.Assessment(status="attempt", observed="fallback"),
    )
    assert ta_engine._fallback_interaction(output) is None


def test_fallback_interaction_not_emitted_without_question():
    output = ta_engine.contracts.TurnOutput(
        reply_md="这一步先把分母消掉，没有别的变换。",
        assessment=ta_engine.contracts.Assessment(status="attempt", observed="fallback"),
    )
    assert ta_engine._fallback_interaction(output) is None


async def test_decision_recovery_is_model_driven_not_keyword_matching():
    class DecisionExecutor:
        calls: list = []

        async def _chat(self, ctx, messages, *, temperature, max_tokens, thinking, scene):
            self.calls.append({"messages": messages, "scene": scene})
            return json.dumps(
                {
                    "assessment": {
                        "status": "attempt",
                        "observed": "学生请求椭圆知识卡，导师要求继续化简",
                        "evidence": [],
                    },
                    "focus": "辅助角化简",
                    "interaction": None,
                    "knowledge_request": {
                        "query": "椭圆焦点与长轴短轴的关系",
                        "reason": "学生明确要求知识卡",
                    },
                    "figure_request": None,
                    "finish_proposal": None,
                },
                ensure_ascii=False,
            )

    executor = DecisionExecutor()
    st = make_plan()["ta"]
    output = await ta_engine._recover_structured_output(
        executor,
        FakeCtx(),
        st=st,
        plan=make_plan(),
        natural_reply="先给你放一张椭圆 a,b,c 关系的知识卡。回头继续化简。",
        student_message="椭圆焦点和长轴、短轴是什么关系？给我一个卡片",
    )

    assert output is not None
    assert output.reply_md.startswith("先给你放一张")
    assert output.knowledge_request["query"].startswith("椭圆")
    assert output.interaction is None
    assert executor.calls[0]["scene"] == "socratic_ta_decision"


async def test_generate_turn_recovers_structured_decision_after_natural_fallback():
    class NaturalThenDecision:
        calls: list = []

        async def _chat(self, ctx, messages, *, temperature, max_tokens, thinking, scene):
            self.calls.append(scene)
            if scene == "socratic_ta_turn":
                return "先给你放一张椭圆 a,b,c 关系的知识卡。回头继续化简。"
            if scene == "socratic_ta_decision":
                return json.dumps(
                    {
                        "assessment": {
                            "status": "attempt",
                            "observed": "学生请求知识卡，导师要求继续化简",
                            "evidence": [],
                        },
                        "interaction": None,
                        "knowledge_request": {
                            "query": "椭圆焦点与长轴短轴的关系",
                            "reason": "导师回复明确要展示知识卡",
                        },
                    },
                    ensure_ascii=False,
                )
            return None

    executor = NaturalThenDecision()
    output = await ta_engine._generate_turn(
        executor,
        FakeCtx(),
        [{"role": "user", "content": "x"}],
        st=make_plan()["ta"],
        plan=make_plan(),
        student_message="椭圆焦点和长轴、短轴是什么关系？给我一个卡片",
    )
    assert output is not None
    assert output.knowledge_request
    assert output.knowledge_request["query"].startswith("椭圆")
    assert executor.calls[:3] == [
        "socratic_ta_turn",
        "socratic_ta_turn",
        "socratic_ta_decision",
    ]


def test_stale_part1_card_guard_when_tutor_enters_part2():
    st = {
        "last_interaction": {"form": "expr_input", "prompt": "第(1)问收尾：写出 P", "step_no": 11}
    }
    assert ta_engine._stale_part1_card("第(1)问收尾：写出 P", "第(1)问完成，进第(2)问。", st)
    assert not ta_engine._stale_part1_card(
        "第(2)问：写出 l1 的方程", "第(2)问：写出 l1 的方程。", st
    )
    assert not ta_engine._stale_part1_card("第(1)问：写出 P", "先写出 P 的坐标。", st)


def test_retry_directive_escalates_without_breaking_focus():
    assert "升级提示" in ta_engine._retry_directive(2)
    assert "完整示范" in ta_engine._retry_directive(3)
    assert "参考解尚未就绪" in ta_engine._retry_directive(0, solve_pending=True)
    assert ta_engine._retry_directive(1) == ""


async def test_enter_guided_waits_briefly_for_background_solution(monkeypatch):
    plan = ta_engine.initial_plan_payload(PROBLEM)
    plan["solve_pending"] = True
    session = FakeSession(plan)
    executor = FakeExecutor([])

    async def fake_wait(session, ctx, *, timeout_s=0):
        session.plan["solve_pending"] = False
        session.plan["steps"] = [{"assertion": "由 sin x ≠ 0 得 x ≠ kπ"}]
        return True

    executor._await_solve_ready = fake_wait

    async def fake_turn_events(*args, **kwargs):
        yield {"type": "token", "data": {"text": "开始"}}

    monkeypatch.setattr(ta_engine, "_turn_events", fake_turn_events)
    events = await _collect(ta_engine.enter_guided(executor, session, FakeCtx(), {}))
    assert any(e.get("type") == "status" and e["data"].get("stage") == "solving" for e in events)
    assert _tokens(events) == "开始"


def test_retry_failures_uses_per_focus_failures_not_global_streak():
    st = {
        "step_attempts": {"key": "focus-a", "failures": 1, "streak": 3, "last_verdict": "invalid"}
    }
    assert ta_engine._retry_failures(st) == 1
    assert "升级提示" not in ta_engine._retry_directive(ta_engine._retry_failures(st))
