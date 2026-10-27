"""V3 题目门禁测试（CHAIN-DESIGN §9 / A6 验收：无题不引导）

覆盖：
1. _problem_gate 三态：带题干 PASS / 出题意图 ROUTE_TO_QUIZ / 无题 NEED_PROBLEM
  （确定性路径 + LLM 四分类兜底 + 超时按 NEED_PROBLEM）；
2. 门禁未过 → TutorSession 零创建（DB 断言，A6 核心）+ need_problem 卡四入口；
3. kernel router 配合：出题意图 L0 直通改派 smart_quiz（共享 GENERATE_INTENT_RE）；
   _has_task_substance 升级门（problem_gate_score<4 不回落 socratic）；
4. 带图消息直接 PASS（上传讲解能力 KEEP）；
5. A15：seed 脚本码映射探测（SET↔MATH-G 两空间）+ assert_code_alignment 口径。
需要 PostgreSQL（会话创建断言）。
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.models.tutor_session import TutorSession
from app.skills.socratic_solver import parsing
from app.skills.socratic_solver.main import SocraticSolverExecutor
from tests.test_socratic_solver import (
    MockLLM,
    _cards,
    _ctx,
    _db,
    _make_conv,
    _make_user,
    _run,
)


# ========== 1. 门禁三态 ==========


class TestProblemGate:
    async def test_real_question_passes(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ex = SocraticSolverExecutor()
            ctx = _ctx(db, MockLLM(), user, conv)
            assert (
                await ex._problem_gate("已知 f(x)=x^2，求 f(2) 的值", [], ctx) == "pass"
            )

    async def test_image_passes_without_text(self):
        """带图消息直接 PASS（图即题目——上传讲解能力 KEEP，门禁放行）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ex = SocraticSolverExecutor()
            ctx = _ctx(db, MockLLM(), user, conv)
            assert await ex._problem_gate("这道题怎么做", ["file-1"], ctx) == "pass"

    async def test_generate_intent_routes_to_quiz(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ex = SocraticSolverExecutor()
            ctx = _ctx(db, MockLLM(), user, conv)
            assert await ex._problem_gate("出一道二次函数的题考考我", [], ctx) == "route_quiz"
            assert await ex._problem_gate("引导我解一道二次函数题", [], ctx) == "route_quiz"

    async def test_short_chat_needs_problem_via_llm(self):
        """分数 <4 + LLM 判 chat → need_problem（宁可多问一句，绝不无题引导）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_problem_gate": [
                        '{"intent": "chat", "reason": "闲聊"}'
                    ]
                }
            )
            ex = SocraticSolverExecutor()
            ctx = _ctx(db, llm, user, conv)
            assert await ex._problem_gate("你好呀", [], ctx) == "need_problem"

    async def test_llm_solve_intent_passes(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_problem_gate": ['{"intent": "solve", "reason": "具体题目"}']
                }
            )
            ex = SocraticSolverExecutor()
            ctx = _ctx(db, llm, user, conv)
            assert await ex._problem_gate("这道题我完全没思路", [], ctx) == "pass"

    async def test_llm_timeout_defaults_need_problem(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)

            async def _hang(*a, **kw):
                import asyncio

                await asyncio.sleep(30)

            llm = MockLLM()
            ex = SocraticSolverExecutor()
            ctx = _ctx(db, llm, user, conv)
            with patch.object(ex, "_chat", new=_hang), patch.object(
                ex, "_GATE_LLM_TIMEOUT_S", 0.05
            ):
                assert await ex._problem_gate("随便说点什么", [], ctx) == "need_problem"


# ========== 2. 无题零会话创建（A6 核心 DB 断言） ==========


class TestGateBlocksSessionCreation:
    async def test_need_problem_no_session_created(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                chat_by_scene={"socratic_problem_gate": ['{"intent": "chat"}']}
            )
            events = await _run({"question": "在吗"}, _ctx(db, llm, user, conv))
            cards = _cards(events, "socratic_need_problem")
            assert len(cards) == 1, "无题 → 门禁卡（四入口）"
            assert {e["kind"] for e in cards[0]["entries"]} == {"upload", "type", "pick", "quiz"}
            n = (
                await db.execute(select(TutorSession).where(TutorSession.user_id == user.id))
            ).scalars().all()
            assert n == [], "A6：门禁未过 → TutorSession 零创建"

    async def test_empty_question_need_problem_card(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            events = await _run({"question": ""}, _ctx(db, MockLLM(), user, conv))
            assert _cards(events, "socratic_need_problem")
            n = (
                await db.execute(select(TutorSession).where(TutorSession.user_id == user.id))
            ).scalars().all()
            assert n == []

    async def test_route_quiz_delegates_smart_quiz_with_guide_hook(self):
        """转告协议验收：socratic 收到出题意图 → 调 smart_quiz.run → 事件白名单透传 +
        quiz_set 卡注入 guide_hook（smart_quiz 自身出题能力由其测试负责，此处 stub）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            from app.skills.registry import get_skill_registry

            calls: list[dict] = []

            class _QuizStub:
                async def run(self, params, ctx):
                    calls.append(params)
                    yield {"type": "card", "data": {"card_type": "quiz_set", "items": [{"question_text": "题"}]}}
                    yield {"type": "meta", "data": {"x": 1}}  # 非白名单事件应被过滤
                    yield {"type": "token", "data": {"text": "出好了"}}

            registry = get_skill_registry()
            real_quiz = registry.get("smart_quiz")
            registry._skills["smart_quiz"] = _QuizStub()
            try:
                events = await _run(
                    {"question": "出一道导数题带我解"}, _ctx(db, MockLLM(), user, conv)
                )
            finally:
                registry._skills["smart_quiz"] = real_quiz
            assert calls and calls[0].get("question"), "必须把出题意图转告 smart_quiz"
            quiz_cards = _cards(events, "quiz_set")
            assert quiz_cards and quiz_cards[0].get("guide_hook") is True, (
                "透传的题卡必须带 guide_hook（带我一步步解回流依据）"
            )
            assert not [e for e in events if e.get("type") == "meta"], "meta/done 由 socratic 统一收尾（白名单过滤）"
            assert "出好了" in "".join(
                e["data"].get("text", "") for e in events if e.get("type") == "token"
            )
            assert not _cards(events, "socratic_start"), "route_quiz 不得开引导会话"

    async def test_real_question_still_creates_reading_session(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=(x-3)(x+1)=0$\n原因：十字相乘\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="读题。",
            )
            events = await _run(
                {"question": "解方程 $x^2-2x-3=0$"}, _ctx(db, llm, user, conv)
            )
            assert _cards(events, "socratic_start"), "带题消息照常进引导链路"
            ts = (
                await db.execute(select(TutorSession).where(TutorSession.user_id == user.id))
            ).scalar_one()
            assert (ts.plan or {}).get("stage") == "reading"


# ========== 3. kernel router 配合（单一事实源） ==========


class TestRouterGate:
    def test_quiz_intent_redirect_deterministic(self):
        from app.kernel.router import _quiz_intent_redirect, _socratic_gate_ok

        assert _quiz_intent_redirect("给我找一道数列题") == "smart_quiz"
        assert _quiz_intent_redirect("解方程 $x^2-2x-3=0$") is None, "带题干不改派"
        assert _socratic_gate_ok("引导我解一道二次函数题") is False, "无题干不回落 socratic"
        assert _socratic_gate_ok("已知 f(x)=x^2, 求 f(2)") is True

    async def test_l0_guide_intent_redirects_to_quiz(self):
        """「引导我解一道二次函数题」L0 引导强意图 → 改派 smart_quiz（§9.2）"""
        from app.kernel.router import IntentRouter

        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            router = IntentRouter()
            decision = await router.route(
                "引导我解一道二次函数题",
                db=db,
                user_id=str(user.id),
            )
            assert decision.skill_id == "smart_quiz", "出题意图的归宿是先出题"

    async def test_l0_guide_with_real_question_stays_socratic(self):
        from app.kernel.router import IntentRouter

        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            router = IntentRouter()
            decision = await router.route(
                "一步步引导我解这道题：已知 f(x)=x^2，求 f(2)",
                db=db,
                user_id=str(user.id),
            )
            assert decision.skill_id == "socratic_solver"


# ========== 4. 门禁打分与共享常量 ==========


class TestGateScoring:
    def test_score_thresholds(self):
        assert parsing.problem_gate_score("你好") == 0
        assert parsing.problem_gate_score("解方程 $x^2-2x-3=0$") >= 4
        assert parsing.problem_gate_score("已知 f(x)=x^2, 求 f(2)") >= 4
        assert parsing.problem_gate_score("在 △ABC 中，已知 a=2, A=45°，求角 B") >= 4

    def test_generate_intent_regex_shared(self):
        for msg in ("出一道题", "来一道", "给我找一道", "考考我", "做一道导数题"):
            assert parsing.GENERATE_INTENT_RE.search(msg), msg
        assert not parsing.GENERATE_INTENT_RE.search("解方程 $x^2-2x-3=0$ 怎么解")


# ========== 5. A15 seed 码映射（探测式两空间翻译） ==========


class TestSeedCodeAliases:
    def test_aliases_cover_all_edge_codes(self):
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from scripts.seed_kp_prerequisites import CODE_ALIASES, EDGES

        edge_codes = {c for e in EDGES for c in e}
        missing = edge_codes - set(CODE_ALIASES)
        assert not missing, f"边码缺映射表项：{sorted(missing)}"
        for code, aliases in CODE_ALIASES.items():
            assert aliases and all(a.startswith("MATH-G") for a in aliases), code

    async def test_resolve_codes_passthrough_when_set_space_present(self):
        """SET 系码全在库 → 原样（两空间一致，不翻译）"""
        from scripts.seed_kp_prerequisites import resolve_codes_to_space

        async with _db() as db:
            edges = [("HS-02", "HS-01"), ("DR-01", "EL-02")]
            out = await resolve_codes_to_space(db, edges)
            assert out == edges
