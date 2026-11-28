"""v4 move 引擎的离线集成测试（fake executor/LLM，不连真实模型/DB）。"""

from __future__ import annotations

import json

import pytest

from app.skills.socratic_solver.guided_v4 import engine


class _NoopSavepoint:
    """AsyncSession.begin_nested() 的最小替身（真实 DB 上是 SAVEPOINT）。"""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeDB:
    def begin_nested(self):
        return _NoopSavepoint()

    @property
    def no_autoflush(self):
        import contextlib

        return contextlib.nullcontext()

    async def commit(self):
        return None

    async def execute(self, *args, **kwargs):
        return None

    async def flush(self):
        return None


class FakeCtx:
    def __init__(self):
        self.db = FakeDB()
        self.rag = None
        self.request_id = "test"

    @property
    def conversation_id(self):
        return "conv"


class FakeSession:
    def __init__(self, plan):
        self.id = "00000000-0000-0000-0000-000000000001"
        self.plan = plan
        self.question_text = (plan.get("g4_problem") or {}).get("text") or "题"
        self.status = "active"
        self.completed_at = None


class FakeExecutor:
    def __init__(self, intent_kind="answer", verdict="partial"):
        self.intent_kind = intent_kind
        self.verdict = verdict

    async def _chat(self, ctx, messages, *, temperature, max_tokens, thinking, scene):
        if scene == "guided_v4_move":
            return json.dumps(
                {
                    "move": "elicit",
                    "content": "先看第一个条件。你打算从哪儿入手？",
                    "expect": "choice",
                    "need_figure": False,
                    "reason_code": "test",
                },
                ensure_ascii=False,
            )
        if scene == "guided_v4_intent":
            kind = self.intent_kind
            return json.dumps(
                {
                    "kind": kind,
                    "has_attempt": kind == "answer",
                    "question_focus": "离心率" if kind == "knowledge_gap" else None,
                    "kp_hint": "离心率" if kind == "knowledge_gap" else None,
                    "confidence": 0.9,
                    "ambiguity": None,
                    "reason": "test",
                },
                ensure_ascii=False,
            )
        if scene == "guided_v4_judge":
            return json.dumps(
                {"verdict": self.verdict, "feedback": "再想想。", "misconception": None},
                ensure_ascii=False,
            )
        if scene == "guided_v4_qa":
            return json.dumps(
                {
                    "answer": "离心率是 c/a。",
                    "use_backtrack": False,
                    "citations": [],
                    "reason_code": "test",
                },
                ensure_ascii=False,
            )
        return None

    async def _step_choices(self, question, step, ctx):
        return ["先按定义写出条件", "直接代入数值", "先画图观察"]

    async def _write_plan_merge(self, db, session_id, payload):
        return None

    @staticmethod
    def _set_plan_committed(session, plan):
        # 非 ORM 替身：与 SocraticSolverExecutor._set_plan_committed 的回退一致
        session.plan = plan


def make_plan(solve_pending=False, with_steps=True):
    text = "已知函数 f(x)=x^2-2x。 (1) 求最小值； (2) 求单调区间。"
    plan = engine.initial_plan_payload(text)
    plan["solve_pending"] = solve_pending
    plan["solve_failed"] = False
    plan["steps"] = (
        [
            {"assertion": "配方得 f(x)=(x-1)^2-1", "reason": "配方法", "verified": True},
            {"assertion": "最小值是 -1", "reason": "平方非负", "verified": True},
            {"assertion": "递减区间 (-∞,1]，递增区间 [1,+∞)", "reason": "对称轴", "verified": True},
        ]
        if with_steps
        else []
    )
    return plan


def test_snapshot_hides_claims_and_reasoning():
    plan = make_plan()
    session = FakeSession(plan)
    snap = engine.snapshot_payload(session)
    blob = json.dumps(snap, ensure_ascii=False)
    assert "claims" not in blob
    assert "reasoning" not in blob
    assert "statement" not in blob
    assert snap["session_id"] == session.id
    assert snap["readiness"] in ("waiting", "ready")


@pytest.mark.asyncio
async def test_enter_guiding_emits_online_choice_without_step_index():
    plan = make_plan()
    session = FakeSession(plan)
    events = [e async for e in engine.enter_guiding(FakeExecutor(), session, FakeCtx(), {})]
    cards = [e["data"] for e in events if e["type"] == "card"]
    assert cards and cards[0]["card_type"] == "socratic_step_choice"
    assert cards[0]["options"]
    assert "step_no" not in json.dumps(cards[0].get("options"))
    assert plan["g4_budget"]["moves_used"] == 2  # 读题 1 + 首个引导动作 1
    assert plan["g4_moves"][-1]["kind"] == "elicit"


@pytest.mark.asyncio
async def test_wait_card_when_belief_pending():
    plan = make_plan(solve_pending=True, with_steps=False)
    session = FakeSession(plan)
    events = [e async for e in engine.enter_guiding(FakeExecutor(), session, FakeCtx(), {})]
    cards = [e["data"] for e in events if e["type"] == "card"]
    assert cards and cards[0]["card_type"] == "socratic_wait"
    assert cards[0]["can_continue"] is False
    assert plan["g4_dialogue"]["state"] == "waiting_for_belief"


@pytest.mark.asyncio
async def test_plain_question_answers_then_offers_resume():
    plan = make_plan()
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    events = [
        e
        async for e in engine.handle_followup(
            FakeExecutor(intent_kind="question"), session, "为什么先配方？", None, ctx, {}
        )
    ]
    types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    assert "socratic_qa" in types
    assert "socratic_resume" in types
    assert plan["g4_budget"]["moves_used"] == 2  # 读题 1 + 首个引导 1；提问不消耗预算


@pytest.mark.asyncio
async def test_knowledge_gap_emits_backtrack_and_resume():
    plan = make_plan()
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    events = [
        e
        async for e in engine.handle_followup(
            FakeExecutor(intent_kind="knowledge_gap"), session, "离心率怎么求？", None, ctx, {}
        )
    ]
    types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    # 回溯材料不足时允许先用教材片段回答（socratic_qa），但必须给恢复按钮
    assert "socratic_backtrack" in types or "socratic_qa" in types
    assert "socratic_resume" in types


@pytest.mark.asyncio
async def test_blank_image_mid_guide_clarifies_and_keeps_original_problem():
    plan = make_plan()
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    original = plan["g4_problem"]["text"]
    events = [
        e
        async for e in engine.handle_followup(
            FakeExecutor(),
            session,
            "这道题怎么做",
            "attempt",
            ctx,
            {},
            attachment_text="第 1 页",
            image_file_ids=["file-blank"],
        )
    ]
    texts = [e["data"].get("text", "") for e in events if e["type"] == "token"]
    types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    assert any("没有可识别的完整数学题" in t for t in texts)
    assert "socratic_resume" in types
    assert "socratic_complete" not in types
    assert session.plan["g4_problem"]["text"] == original


@pytest.mark.asyncio
async def test_wrong_choice_forces_backtrack():
    plan = make_plan()
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    wrong = plan["g4_moves"][-1]["options"][1]
    events = [
        e
        async for e in engine.handle_followup(
            FakeExecutor(intent_kind="answer"), session, wrong, "attempt", ctx, {}
        )
    ]
    types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    assert "socratic_backtrack" in types
    assert "socratic_resume" in types


@pytest.mark.asyncio
async def test_structured_option_bypasses_intent_classification():
    plan = make_plan()
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    right = plan["g4_moves"][-1]["options"][0]
    # 即使文本看起来像问句，协议动作 attempt + 命中选项也必须先判答
    events = [
        e
        async for e in engine.handle_followup(
            FakeExecutor(intent_kind="question"), session, right, "attempt", ctx, {}
        )
    ]
    types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    assert "socratic_qa" not in types
    assert plan["g4_budget"]["moves_used"] == 3  # 读题 1 + 两个引导动作


@pytest.mark.asyncio
async def test_correct_first_segment_emits_bridge():
    plan = make_plan()
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    types: list[str] = []
    for _ in range(6):
        right = plan["g4_moves"][-1]["options"][0]
        events = [
            e
            async for e in engine.handle_followup(
                FakeExecutor(intent_kind="answer"), session, right, "attempt", ctx, {}
            )
        ]
        types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
        if "socratic_bridge" in types:
            break
    assert "socratic_bridge" in types
    assert plan["g4_dialogue"]["state"] == "bridge_pending"
    bridge = next(
        e["data"]
        for e in events
        if e["type"] == "card" and e["data"].get("card_type") == "socratic_bridge"
    )
    assert bridge["verification_level"] == "self_consistency"
    assert all(c["verification"] == "self_consistency" for c in bridge["claims"])


@pytest.mark.asyncio
async def test_last_segment_move_attaches_dynamic_figure():
    text = (
        "已知直线 l 与椭圆 x^2/a^2 + y^2/b^2 = 1（a>b>0）只有一个公共点 P。"
        "（1）用 a、b、k 表示点 P 的坐标；（2）证明 P 到 l1 的距离最大值为 a-b。"
    )
    plan = engine.initial_plan_payload(text)
    plan["solve_pending"] = False
    plan["solve_failed"] = False
    plan["verified"] = True
    plan["difficulty"] = "hard"
    plan["steps"] = [
        {"assertion": "设 P(x0,y0)，切线方程为 x0x/a^2+y0y/b^2=1", "verified": True},
        {"assertion": "l1 与 l 垂直，距离 d=|x0+ky0|/sqrt(1+k^2)", "verified": True},
        {"assertion": "d 的最大值为 a-b", "verified": True},
    ]
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    types: list[str] = []
    for _ in range(4):
        if plan.get("g4_dialogue", {}).get("state") == "bridge_pending":
            break
        right = plan["g4_moves"][-1]["options"][0]
        events = [
            e
            async for e in engine.handle_followup(
                FakeExecutor(intent_kind="answer"), session, right, "attempt", ctx, {}
            )
        ]
        types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    assert "socratic_bridge" in types
    ticket = plan["g4_dialogue"]["bridge_ticket"]
    events = [
        e
        async for e in engine.handle_followup(
            FakeExecutor(intent_kind="answer"),
            session,
            plan["g4_moves"][-1]["options"][0],
            "enter_next_segment",
            ctx,
            {},
            tutor_interaction={"ticket": ticket},
        )
    ]
    assert any(e["type"] == "figure" for e in events)
    assert plan["g4_evidence"]["figure_refs"]
    assert len(session.plan["g4_belief"]["goals"]) == 4  # 两问 × 理解/推导
    assert session.plan["g4_budget"]["difficulty"] == "hard"


@pytest.mark.asyncio
async def test_budget_exhaustion_closes_honestly():
    plan = make_plan()
    plan["g4_budget"]["moves_used"] = plan["g4_budget"]["moves_limit"] - 1
    session = FakeSession(plan)
    events = [e async for e in engine.enter_guiding(FakeExecutor(), session, FakeCtx(), {})]
    types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    assert "socratic_complete" in types
    card = next(
        e["data"]
        for e in events
        if e["type"] == "card" and e["data"].get("card_type") == "socratic_complete"
    )
    assert card["completed"] is False
    assert card["pending_goals"]


@pytest.mark.asyncio
async def test_wait_continue_splits_hard_goals_and_counts_reading_once():
    plan = make_plan(solve_pending=True, with_steps=False)
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    assert plan["g4_dialogue"]["state"] == "waiting_for_belief"

    # 后台求解完成：走 wait_continue，目标拆分与读题记账必须在这里补上
    # （_persist 会替换 session.plan，所以后续改动要写在 session.plan 上）
    plan = session.plan
    plan["solve_pending"] = False
    plan["steps"] = [
        {"assertion": "配方得 f(x)=(x-1)^2-1", "verified": True},
        {"assertion": "最小值是 -1", "verified": True},
    ]
    events = [
        e
        async for e in engine.handle_followup(
            FakeExecutor(), session, "继续", "wait_continue", ctx, {}
        )
    ]
    types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    assert "socratic_step_choice" in types
    assert len(session.plan["g4_agenda"]["goals"]) == 4
    assert len(session.plan["g4_belief"]["goals"]) == 4
    assert session.plan["g4_budget"]["moves_used"] == 2  # 读题 1 + 首个引导 1


@pytest.mark.asyncio
async def test_goal_cap_advances_instead_of_fake_completion():
    plan = make_plan()
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    assert len(plan["g4_agenda"]["goals"]) == 4
    plan["g4_budget"]["goal_moves"]["g1"] = 4
    plan["g4_agenda"]["goals"][0]["moves_used"] = 4
    plan["g4_belief"]["goals"][0]["moves_used"] = 4

    events = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    cards = [e["data"] for e in events if e["type"] == "card"]
    types = [c.get("card_type") for c in cards]
    assert "socratic_complete" not in types
    assert "socratic_step_choice" in types
    assert plan["g4_agenda"]["goals"][0]["status"] == "blocked"
    assert plan["g4_agenda"]["current_goal_id"] == "g2"


@pytest.mark.asyncio
async def test_complete_card_lists_pending_goals_and_marks_partial():
    plan = make_plan()
    session = FakeSession(plan)
    ctx = FakeCtx()
    _ = [e async for e in engine.enter_guiding(FakeExecutor(), session, ctx, {})]
    goals = session.plan["g4_agenda"]["goals"]
    goals[0]["status"] = "done"
    goals[1]["status"] = "pending"
    st = engine.load_state(session.plan)
    events = [
        e
        async for e in engine._emit_complete(
            FakeExecutor(), session, ctx, {}, st, "budget_exhausted"
        )
    ]
    card = next(
        e["data"]
        for e in events
        if e["type"] == "card" and e["data"].get("card_type") == "socratic_complete"
    )
    assert card["completed"] is False
    assert card["pending_goals"]
    assert session.status == "active"


# --------------------------------------------------------------------------- #
# F4（控制器裁决）：检索拿全部缓存 topics；回溯只拿 ≥0.6 的强候选
# --------------------------------------------------------------------------- #

_WEAK_TOPIC = {"code": "cnm_weak", "name": "弱概念", "confidence": 0.2}
_STRONG_TOPIC = {"code": "cnm_strong", "name": "强概念", "confidence": 0.9}


def _plan_with_topics() -> dict:
    plan = make_plan()
    plan["g4_problem"]["topics"] = [dict(_WEAK_TOPIC), dict(_STRONG_TOPIC)]
    plan["g4_problem"]["topic_queries"] = ["强概念 教材"]
    return plan


@pytest.mark.asyncio
async def test_engine_retrieval_receives_all_cached_topics(monkeypatch):
    from types import SimpleNamespace

    from app.config import settings

    plan = _plan_with_topics()
    session = FakeSession(plan)
    st = engine.load_state(plan)
    monkeypatch.setattr(settings, "curriculum_topic_linking", True)
    seen: dict = {}

    async def fake_retrieve(
        db,
        rag,
        problem_text,
        goal_text,
        student_text,
        kp_codes=None,
        *,
        topics=None,
        topic_queries=None,
    ):
        seen["topics"] = topics
        seen["topic_queries"] = topic_queries
        return SimpleNamespace(
            trace_id="trace", query=problem_text, coverage=0.0, degraded=None, chunks=[]
        )

    monkeypatch.setattr(engine, "retrieve", fake_retrieve)

    move = await engine._decide_move(FakeExecutor(), session, FakeCtx(), st)

    assert move["kind"] == "elicit"
    assert [t["code"] for t in seen["topics"]] == ["cnm_weak", "cnm_strong"]
    assert seen["topic_queries"] == ["强概念 教材"]


@pytest.mark.asyncio
async def test_backtrack_receives_only_confident_topics(monkeypatch):
    from app.config import settings

    plan = _plan_with_topics()
    st = engine.load_state(plan)
    monkeypatch.setattr(settings, "curriculum_topic_linking", True)
    seen: dict = {}

    async def fake_backtrack(db, problem_text, goal_text, query, **kwargs):
        seen["topic_codes"] = kwargs.get("topic_codes")
        return {"layers": []}

    monkeypatch.setattr(engine, "build_backtrack", fake_backtrack)

    card = await engine._build_backtrack_card(FakeExecutor(), FakeCtx(), st, "怎么算")

    assert card == {"layers": []}
    assert seen["topic_codes"] == ["cnm_strong"]
