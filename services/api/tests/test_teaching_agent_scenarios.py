"""teaching_agent_v1 场景矩阵 G01–G12（Task 11）。

用脚本化 fake LLM 驱动 ``engine.handle_message``，断言真实发出的 SSE 事件与
``session.plan["ta"]`` 状态。覆盖本轮计划要求的 8 个场景：

- G01 学生提出“先展开 sin2x” → 合法路线，不被判错、不回溯定义域，但要求真实演算；
- G02 学生只说“先看分母” → 不标记定义域完成、不假完成，要求写出条件与集合；
- G03 周期误概念（part≠whole）→ 局部纠错，不退回定义域、不发恢复卡；
- G05 第一问推进到第二问 → 未证据化的递减区间答案不得出现在可见文本；
- G08 学生明确不会 ``sinx=0`` → 真实知识卡（教材引用）后回到题目短验证；
- G09 学生明确要求直接解答 → revealed 展示答案，但不等于掌握、不算 complete；
- G10 中途插问/刷新恢复 → 会话、待作答卡、证据、预算不被污染；
- G12 教材工具超时 → 诚实降级，不发知识卡、不伪造引用与成功状态。

参考 ``tests/test_teaching_agent_engine.py`` 的 fake executor/DB 模式，不连真实
数据库、模型、RAG 或 SymPy 沙箱。
"""

from __future__ import annotations

import json

import pytest

from app.skills.socratic_solver.teaching_agent import engine as ta_engine
from app.skills.socratic_solver.teaching_agent import knowledge_card
from app.skills.socratic_solver.teaching_agent import state as ta_state
from app.skills.socratic_solver.teaching_agent.disclosure import SAFE_REPLACEMENT

PROBLEM = (
    "已知函数 f(x)=((sin x−cos x)sin2x)/sin x。"
    "（1）求定义域、最小正周期和单调递减区间；（2）求参数 m 的取值范围。"
)

TRIG_SUB_QUESTIONS = [
    {"id": "q1", "label": "第(1)问", "text": "求定义域、最小正周期和单调递减区间"},
    {"id": "q2", "label": "第(2)问", "text": "求参数 m 的取值范围"},
]

TRIG_STEPS = [
    {"assertion": "由 sin x ≠ 0 得定义域 x ≠ kπ（k∈Z）", "reason": "分母不为零"},
    {"assertion": "f(x)=2cosx(sinx−cosx)", "reason": "二倍角展开与约分"},
    {"assertion": "最小正周期 T=2π", "reason": "sin2x 与 cosx 的公共周期"},
    {"assertion": "单调递减区间为 (π/2+kπ, 3π/4+kπ)（k∈Z）", "reason": "整体代换与单调性"},
    {"assertion": "m 的取值范围是 (0,1)", "reason": "第二问参数约束"},
]

# 与 final_answer 分开放：递减区间只在 steps 里，便于验证“未证据不得泄露”。
TRIG_FINAL_ANSWER = "（1）D={x|x≠kπ,k∈Z}，T=2π；（2）m∈(0,1)"

TRIG_MILESTONES = [
    {
        "id": "m1",
        "sub_question_id": "q1",
        "label": "定义域",
        "required_facts": ["由 sin x ≠ 0 得定义域 x ≠ kπ（k∈Z）"],
        "status": "open",
        "assistance": "independent",
        "source_step_indices": [0],
    },
    {
        "id": "m2",
        "sub_question_id": "q1",
        "label": "化简",
        "required_facts": ["f(x)=2cosx(sinx−cosx)"],
        "status": "open",
        "assistance": "independent",
        "source_step_indices": [1],
    },
    {
        "id": "m3",
        "sub_question_id": "q1",
        "label": "最小正周期",
        "required_facts": ["最小正周期 T=2π"],
        "status": "open",
        "assistance": "independent",
        "source_step_indices": [2],
    },
    {
        "id": "m4",
        "sub_question_id": "q1",
        "label": "单调递减区间",
        "required_facts": ["单调递减区间为 (π/2+kπ, 3π/4+kπ)（k∈Z）"],
        "status": "open",
        "assistance": "independent",
        "source_step_indices": [3],
    },
    {
        "id": "m5",
        "sub_question_id": "q2",
        "label": "第(2)问·参数范围",
        "required_facts": ["m 的取值范围是 (0,1)"],
        "status": "open",
        "assistance": "independent",
        "source_step_indices": [4],
    },
]

PROB_QUESTION = "古典概型题：袋中取球，求事件 A 的概率 P(A)。"
PROB_STEPS = [
    {"assertion": "样本空间共有 25 个等可能基本事件", "reason": "计数"},
    {"assertion": "事件 A 包含 6 个等可能基本事件", "reason": "计数"},
    {"assertion": "所求概率 P(A)=6/25", "reason": "古典概型定义"},
]
PROB_FINAL_ANSWER = "6/25"
PROB_MILESTONES = [
    {
        "id": "m1",
        "sub_question_id": None,
        "label": "概率计算",
        "required_facts": ["所求概率 P(A)=6/25"],
        "status": "open",
        "assistance": "independent",
        "source_step_indices": [2],
    }
]


class FakeDB:
    """最小 DB 替身：只记录 commit，不触碰真实数据库。"""

    def __init__(self):
        self.commits = 0

    @property
    def no_autoflush(self):
        import contextlib

        return contextlib.nullcontext()

    async def commit(self):
        self.commits += 1


class FakeCtx:
    def __init__(self):
        self.db = FakeDB()
        self.rag = None
        self.request_id = "scenario-test"
        self.message_id = "msg-server"


class FakeSession:
    def __init__(self, plan):
        self.id = "00000000-0000-0000-0000-00000000c0de"
        self.plan = plan
        self.question_text = (plan.get("ta") or {}).get("problem", {}).get("text") or ""
        self.status = "active"
        self.completed_at = None


class FakeExecutor:
    """按顺序返回脚本化回合 JSON；其余 scene 返回 None。"""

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


def _make_plan(
    question: str = PROBLEM,
    *,
    sub_questions=None,
    steps=None,
    final_answer: str = TRIG_FINAL_ANSWER,
    milestones=None,
) -> dict:
    st = ta_state.new_state(
        question,
        sub_questions=sub_questions
        if sub_questions is not None
        else TRIG_SUB_QUESTIONS,
    )
    ta_state.set_milestones(st, milestones if milestones is not None else TRIG_MILESTONES)
    plan = ta_state.persist_payload(st)
    plan["steps"] = list(steps if steps is not None else TRIG_STEPS)
    plan["final_answer"] = final_answer
    plan["solve_pending"] = False
    plan["solve_failed"] = False
    return plan


def _seed_evidence(plan: dict, entries: list[tuple[str, str | None, str]]) -> None:
    st = ta_state.load_state(plan)
    for message_id, milestone_id, claim in entries:
        ta_state.add_evidence(
            st,
            message_id=message_id,
            milestone_id=milestone_id,
            claim=claim,
            kind="fact",
            status="valid",
            verification="scenario_fixture",
            assistance="independent",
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
    """默认判答 valid（不触发真实 SymPy/LLM）；需要 invalid 的场景在测试内覆盖。"""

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
# G01 合法替代路线：先展开 sin2x
# --------------------------------------------------------------------------- #


async def test_g01_accepts_expand_sin2x_and_asks_for_real_work(monkeypatch):
    judge_calls: list[str] = []

    async def must_not_fact_judge(message, *args, **kwargs):
        judge_calls.append(message)
        raise AssertionError("纯策略不应走事实判答")

    monkeypatch.setattr(ta_engine, "judge_free_text", must_not_fact_judge)
    plan = _make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "好，先展开 sin2x 是成立的路线。请把 sin2x 写成 2sinx·cosx，"
                "再和分母 sinx 约分，并写出化简后的解析式。",
                assessment={
                    "status": "attempt",
                    "observed": "学生选择先展开 sin2x",
                    "evidence": [
                        {"claim": "先展开 sin2x", "kind": "strategy", "confidence": 0.8}
                    ],
                },
                focus="第(1)问·化简",
                active_method="展开 sin2x 后约分",
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "我想先展开 sin2x 试试",
            "attempt",
            FakeCtx(),
            {},
            client_msg_id="g01-msg",
        )
    )

    text = _tokens(events)
    assert "sin2x" in text
    assert ("2sinx" in text or "约分" in text)
    # 合法策略不得走按当前焦点事实判错；不得回溯定义域或发恢复卡。
    assert judge_calls == []
    assert "socratic_backtrack" not in _card_types(events)
    assert "socratic_resume" not in _card_types(events)
    assert "socratic_complete" not in _card_types(events)

    st = session.plan["ta"]
    strategy = [item for item in st["student_evidence"] if item["kind"] == "strategy"]
    assert strategy and all(item["status"] == "valid" for item in strategy)
    assert not any(item["status"] == "invalid" for item in st["student_evidence"])
    # 策略 ≠ 结论：化简里程碑仍未完成。
    assert st["milestones"][1]["status"] == "open"
    assert st["focus"] == "第(1)问·化简"
    assert st["active_method"] == "展开 sin2x 后约分"
    assert st["budget"]["turns"] == 1
    assert executor.payloads[-1]["ta"]["student_evidence"] == st["student_evidence"]


# --------------------------------------------------------------------------- #
# G02 只给方向，不算求出定义域
# --------------------------------------------------------------------------- #


async def test_g02_direction_only_does_not_complete_definition_domain():
    plan = _make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "先看分母是对的。但“看分母”还不是结论：请把 sin x 不为零的条件"
                "和对应的定义域集合真正写出来，我们再继续。",
                assessment={
                    "status": "attempt",
                    "observed": "学生只给出了关注分母的方向",
                    "evidence": [{"claim": "先看分母", "kind": "strategy", "confidence": 0.7}],
                },
                focus="第(1)问·定义域",
                milestone_updates=[{"id": "m1", "status": "done", "reason": "模型自认为完成"}],
                finish_proposal={"status": "complete", "reason": "模型自述第一问完成"},
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "先看分母就行了吧",
            "attempt",
            FakeCtx(),
            {},
            client_msg_id="g02-msg",
        )
    )

    text = _tokens(events)
    assert "条件" in text and "集合" in text
    assert "还差" in text  # 完成提议被闸门拒绝的同轮提示
    assert "socratic_complete" not in _card_types(events)

    st = session.plan["ta"]
    assert st["milestones"][0]["status"] == "open"
    assert st["status"] != "complete"
    evidence = st["student_evidence"]
    assert evidence and all(item["kind"] == "strategy" for item in evidence)
    assert all(item["status"] != "invalid" for item in evidence)
    # 没有事实证据，完成闸门拒绝。
    assert ta_state.evaluate_finish(st)["allowed"] is False


# --------------------------------------------------------------------------- #
# G03 周期误概念：局部纠错，不退回定义域
# --------------------------------------------------------------------------- #


async def test_g03_period_misconception_gets_local_correction_not_domain_backtrack(
    monkeypatch,
):
    judge_calls: list[str] = []

    async def fake_judge(message, *args, **kwargs):
        judge_calls.append(message)
        return {
            "verdict": "invalid",
            "feedback": "sin2x 的周期是 π，但 f(x) 还含 cosx 因子，部分周期推不出整体周期。",
            "evidence": [
                {"claim": "sin2x 的周期是 π", "kind": "fact", "confidence": 0.6}
            ],
            "misconception": "部分周期推不出整体周期",
            "via": "llm",
        }

    monkeypatch.setattr(ta_engine, "judge_free_text", fake_judge)
    plan = _make_plan()
    plan["ta"]["focus"] = "第(1)问·最小正周期"
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "sin2x 的周期确实是 π，但 f(x) 还包含 cosx 因子，所以 f(x) 的最小正周期"
                "不能直接等于 π。部分的周期推不出整体的周期；请用最小正周期的定义，"
                "检查 cosx 与 sin2x 的公共周期。",
                assessment={
                    "status": "attempt",
                    "observed": "学生用 sin2x 的周期代替 f(x) 的周期",
                    "evidence": [
                        {"claim": "sin2x 的周期是 π", "kind": "fact", "confidence": 0.7}
                    ],
                },
                focus="第(1)问·最小正周期",
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "sin2x 的周期是 π，所以 f 的周期是 π",
            "attempt",
            FakeCtx(),
            {},
            client_msg_id="g03-msg",
        )
    )

    text = _tokens(events)
    assert "部分的周期推不出整体的周期" in text
    assert judge_calls == ["sin2x 的周期是 π，所以 f 的周期是 π"]
    types = _card_types(events)
    assert "socratic_backtrack" not in types
    assert "socratic_resume" not in types
    assert "socratic_complete" not in types

    st = session.plan["ta"]
    # 局部纠错：负证据落在周期里程碑，定义域里程碑不受牵连。
    negative = [item for item in st["student_evidence"] if item["status"] == "invalid"]
    assert negative and all(item["milestone_id"] == "m3" for item in negative)
    assert st["milestones"][2]["status"] == "open"
    assert st["milestones"][0]["status"] == "open"
    assert st["milestones"][0]["assistance"] == "independent"
    assert st["focus"] == "第(1)问·最小正周期"


# --------------------------------------------------------------------------- #
# G05 第一问→第二问桥接：不得提前泄露递减区间
# --------------------------------------------------------------------------- #


async def test_g05_bridge_does_not_leak_decreasing_interval():
    plan = _make_plan()
    _seed_evidence(
        plan,
        [
            ("g05-m1", "m1", TRIG_STEPS[0]["assertion"]),
            ("g05-m2", "m2", TRIG_STEPS[1]["assertion"]),
        ],
    )
    session = FakeSession(plan)
    leaked = TRIG_STEPS[3]["assertion"]
    executor = FakeExecutor(
        [
            _turn(
                f"你已经写出了定义域和化简式。{leaked}，现在进入第二问。",
                assessment={
                    "status": "unclear",
                    "observed": "学生自称第一问已完成",
                    "evidence": [],
                },
                focus="第(1)问·化简",
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "定义域和化简我都写好了，直接开始第二问吧",
            None,
            FakeCtx(),
            {},
            client_msg_id="g05-msg",
        )
    )

    text = _tokens(events)
    assert leaked not in text
    assert "递减区间为" not in text
    assert SAFE_REPLACEMENT in text
    assert "socratic_complete" not in _card_types(events)

    st = session.plan["ta"]
    assert st["disclosure"]["blocked_leaks"] == 1
    # 只继承已公开事实/学生证据：没有新增证据、没有污染里程碑。
    assert len(st["student_evidence"]) == 2
    assert [item["claim"] for item in st["student_evidence"]] == [
        TRIG_STEPS[0]["assertion"],
        TRIG_STEPS[1]["assertion"],
    ]
    assert st["milestones"][2]["status"] == "open"
    assert st["milestones"][3]["status"] == "open"
    assert st["budget"]["turns"] == 1


# --------------------------------------------------------------------------- #
# G08 不会 sinx=0：真实知识卡后回到题目
# --------------------------------------------------------------------------- #


async def test_g08_unknown_sinx_zeros_produces_knowledge_card_then_returns(monkeypatch):
    backtrack_queries: list[str] = []

    async def fake_backtrack(**kwargs):
        backtrack_queries.append(str(kwargs.get("query") or ""))
        return {
            "title": "正弦函数的零点",
            "subtitle": "先回顾 sin x=0 的解。",
            "layers": [
                {
                    "kp_code": "k1",
                    "title": "正弦函数的零点",
                    "body_md": "由 sin x=0 得 x=kπ（k∈Z）。",
                    "citations": [
                        {
                            "chunk_id": "c1",
                            "doc_title": "必修一",
                            "quote": "sin x=0 的解为 x=kπ",
                        }
                    ],
                }
            ],
            "degraded": None,
        }

    monkeypatch.setattr(knowledge_card, "build_backtrack", fake_backtrack)
    plan = _make_plan()
    plan["ta"]["focus"] = "第(1)问·定义域"
    plan["ta"]["pending_interaction"] = {
        "form": "expr_input",
        "prompt": "写出 sin x=0 的解",
        "spec": {"skeleton": "x = ?"},
        "allow_text_fallback": True,
        "private": {"_answers": {"b1": "x=kπ"}, "interaction_id": "ix-g08"},
    }
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "不用死记。先看一张知识卡，看完我们马上回到题目：写出 sin x=0 的解。",
                assessment={
                    "status": "help",
                    "observed": "学生表示不会 sinx=0 的解法",
                    "evidence": [],
                },
                knowledge_request={
                    "query": "sin x=0 的解",
                    "kp_code": None,
                    "reason": "学生明确不知道 sinx=0",
                },
            ),
            _turn(
                "对，sin x=0 的解是 x=kπ（k∈Z）。现在回到定义域：请写出 sin x≠0 对应的定义域集合。",
                assessment={
                    "status": "attempt",
                    "observed": "学生答出 sinx=0 的解",
                    "evidence": [
                        {
                            "claim": "sin x=0 的解为 x=kπ（k∈Z）",
                            "kind": "fact",
                            "confidence": 0.9,
                        }
                    ],
                },
                focus="第(1)问·定义域",
            ),
        ]
    )

    first = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "我不知道 sinx=0 的解是什么",
            None,
            FakeCtx(),
            {},
            client_msg_id="g08-msg-1",
        )
    )

    cards = _cards(first)
    knowledge = [card for card in cards if card.get("card_type") == "socratic_knowledge"]
    assert len(knowledge) == 1
    card = knowledge[0]
    assert card["title"] == "正弦函数的零点"
    assert card["source"] == "textbook"
    assert card["citations"][0]["chunk_id"] == "c1"
    assert "sin x=0" in card["body_md"]
    assert card["return_label"] == "回到题目"
    assert card["session_id"] == session.id
    assert "socratic_backtrack" not in _card_types(first)
    assert backtrack_queries == ["sin x=0 的解"]
    # 知识卡不强制三层，也不打断正在等待的作答卡。
    assert session.plan["ta"]["pending_interaction"]["private"]["interaction_id"] == "ix-g08"

    second = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "sin x=0 的解是 x=kπ，对吗？",
            "attempt",
            FakeCtx(),
            {},
            client_msg_id="g08-msg-2",
        )
    )

    assert "回到定义域" in _tokens(second)
    st = session.plan["ta"]
    fact_evidence = [item for item in st["student_evidence"] if item["kind"] == "fact"]
    assert fact_evidence and fact_evidence[-1]["status"] == "valid"
    assert fact_evidence[-1]["milestone_id"] == "m1"
    assert st["pending_interaction"] is None
    assert st["focus"] == "第(1)问·定义域"
    assert "socratic_complete" not in _card_types(second)


# --------------------------------------------------------------------------- #
# G09 直接解答：revealed ≠ 掌握
# --------------------------------------------------------------------------- #


async def test_g09_direct_solution_marks_revealed_not_complete():
    plan = _make_plan(
        PROB_QUESTION,
        sub_questions=[],
        steps=PROB_STEPS,
        final_answer=PROB_FINAL_ANSWER,
        milestones=PROB_MILESTONES,
    )
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "完整解答：样本空间共有 25 个等可能基本事件，事件 A 包含 6 个，"
                "按古典概型定义 P(A)=6/25。",
                assessment={
                    "status": "help",
                    "observed": "学生明确要求直接看解答",
                    "evidence": [],
                },
                finish_proposal={"status": "revealed", "reason": "学生明确请求直接解答"},
            )
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "我完全没有思路，请直接给我完整讲解和答案",
            None,
            FakeCtx(),
            {},
            client_msg_id="g09-msg",
        )
    )

    text = _tokens(events)
    assert "6/25" in text
    complete = [
        card for card in _cards(events) if card.get("card_type") == "socratic_complete"
    ]
    assert len(complete) == 1
    assert complete[0]["completed"] is False
    assert complete[0]["status"] == "revealed"
    assert complete[0]["final_answer"] == PROB_FINAL_ANSWER
    assert "socratic_backtrack" not in _card_types(events)
    assert "socratic_resume" not in _card_types(events)

    st = session.plan["ta"]
    assert st["status"] == "revealed"
    assert st["milestones"][0]["assistance"] == "revealed"
    assert st["student_evidence"] == []  # 查看答案不产生掌握证据
    assert ta_state.evaluate_finish(st) == {
        "allowed": False,
        "status": "revealed",
        "missing": [f"m1:{PROB_MILESTONES[0]['required_facts'][0]}"],
    }
    assert session.status != "completed"
    assert st["disclosure"]["blocked_leaks"] == 0  # 已 reveal，守卫不再误拦答案


# --------------------------------------------------------------------------- #
# G10 中途插问 + 刷新恢复：会话/待作答卡/证据/预算不被污染
# --------------------------------------------------------------------------- #


async def test_g10_interruption_keeps_session_and_pending_card():
    plan = _make_plan()
    plan["ta"]["pending_interaction"] = {
        "form": "expr_input",
        "prompt": "写出定义域",
        "spec": {"skeleton": "x ≠ ?"},
        "allow_text_fallback": True,
        "private": {"_answers": {"b1": "x≠kπ"}, "interaction_id": "ix-keep"},
    }
    _seed_evidence(plan, [("g10-prior", "m1", TRIG_STEPS[0]["assertion"])])
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "因为分母是 sin x，分母不能为零，所以先要求 sin x ≠ 0。"
                "我们的作答卡还在，回到它：写出定义域。",
                assessment={
                    "status": "question",
                    "observed": "学生插问为什么要看分母",
                    "evidence": [],
                },
            ),
            _turn(
                "我们停在写出定义域这一步。继续把它写完整。",
                assessment={
                    "status": "question",
                    "observed": "学生刷新后询问进度",
                    "evidence": [],
                },
            ),
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "等一下，为什么要看分母？",
            None,
            FakeCtx(),
            {},
            client_msg_id="g10-msg-1",
        )
    )

    assert "分母不能为零" in _tokens(events)
    assert "socratic_resume" not in _card_types(events)
    assert "socratic_backtrack" not in _card_types(events)
    st = session.plan["ta"]
    assert st["pending_interaction"]["private"]["interaction_id"] == "ix-keep"
    assert st["pending_interaction"]["prompt"] == "写出定义域"
    assert len(st["student_evidence"]) == 1
    assert st["problem"]["text"] == PROBLEM
    assert st["budget"]["turns"] == 1

    # 刷新/断流恢复：仅用上一轮持久化 payload 重建会话。
    payload = executor.payloads[-1]
    restored_state = ta_state.load_state(payload)
    assert restored_state["pending_interaction"]["private"]["interaction_id"] == "ix-keep"
    assert restored_state["problem"]["text"] == PROBLEM
    assert len(restored_state["student_evidence"]) == 1
    assert restored_state["budget"]["turns"] == 1

    refreshed = FakeSession(payload)
    followup = await _collect(
        ta_engine.handle_message(
            executor,
            refreshed,
            "刷新后我该继续做什么？",
            None,
            FakeCtx(),
            {},
            client_msg_id="g10-msg-2",
        )
    )

    assert "写出定义域" in _tokens(followup)
    restored_after = refreshed.plan["ta"]
    assert restored_after["pending_interaction"]["private"]["interaction_id"] == "ix-keep"
    assert len(restored_after["student_evidence"]) == 1
    assert restored_after["budget"]["turns"] == 2
    assert restored_after["problem"]["text"] == PROBLEM


# --------------------------------------------------------------------------- #
# G12 教材工具失败：诚实降级，不发假引用
# --------------------------------------------------------------------------- #


async def test_g12_tool_failure_emits_degraded_without_fake_citation(monkeypatch):
    tool_calls: list[tuple[str, dict]] = []

    async def failing_tool(name, args, *, ctx, session, st, plan, chat_fn):
        tool_calls.append((name, dict(args)))
        return {"ok": False, "tool": name, "result": None, "reason": "timeout"}

    monkeypatch.setattr(ta_engine, "execute_tool", failing_tool)

    async def no_content(**kwargs):
        return None

    monkeypatch.setattr(knowledge_card, "build_backtrack", no_content)
    plan = _make_plan()
    session = FakeSession(plan)
    executor = FakeExecutor(
        [
            _turn(
                "我先检索一下教材里 sin x=0 的出处。",
                assessment={
                    "status": "question",
                    "observed": "学生要求教材依据",
                    "evidence": [],
                },
                tool_requests=[{"name": "retrieve_textbook", "args": {"query": "sin x=0"}}],
            ),
            _turn(
                "教材检索超时（降级处理），我不能给出确切引用，也不会编造出处。"
                "我们先用定义确认 sin x=0 的解，再回到题目。",
                assessment={
                    "status": "question",
                    "observed": "教材工具超时，诚实说明降级",
                    "evidence": [],
                },
                knowledge_request={
                    "query": "sin x=0 的教材出处",
                    "kp_code": None,
                    "reason": "工具失败，无真实引用",
                },
            ),
        ]
    )

    events = await _collect(
        ta_engine.handle_message(
            executor,
            session,
            "教材里是怎么讲 sinx=0 的？给我引用",
            None,
            FakeCtx(),
            {},
            client_msg_id="g12-msg",
        )
    )

    text = _tokens(events)
    assert "降级" in text and "引用" in text
    assert tool_calls == [("retrieve_textbook", {"query": "sin x=0"})]
    second_messages = json.dumps(executor.calls[1]["messages"], ensure_ascii=False)
    assert "工具执行结果" in second_messages
    assert "timeout" in second_messages
    assert "retrieve_textbook" in second_messages
    # 工具失败/无真实教材内容 → 不发知识卡，不伪造 chunk/citation。
    assert "socratic_knowledge" not in _card_types(events)
    assert "socratic_backtrack" not in _card_types(events)
    assert "chunk_id" not in json.dumps(events, ensure_ascii=False)
    st = session.plan["ta"]
    assert st["budget"]["tool_calls"] == 1
    assert st["status"] != "complete"
    assert ta_state.evaluate_finish(st)["allowed"] is False
