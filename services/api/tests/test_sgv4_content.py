"""V4 教材溯源内容供给测试（student-guided-solving-v4 DESIGN §6 / B14）

覆盖：
1. grounded 生成链：检索命中 → chunks_block 注入 → citations_used 归一 → 缓存
   source="kb"（payload 扩 citations/degraded 键）；
2. 降级三场景（0 命中 / gate 不达 / kb 服务异常）→ degraded 标签 + source=llm_fallback
   ——**不得静默编造**断言（无出处时 citations=[]、degraded.why 非 None）；
3. kb 覆盖率实测基线守卫：evidence/kb-coverage.md 已落盘（未落盘前内容链集成测试
   显式 skip 的前置条件——本文件以落盘存在性断言代替 skip 闸门）；
4. learner_snapshot 第 6 源 fragile_hit（fail-open）。

kb 实测基线见 docs/design/student-guided-saving-v4/evidence/kb-coverage.md
（本机开发库实测：kp 定向 0/4、主题级 1/2——集成断言全部基于 mock 检索，防假绿）。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.services import kp_content
from tests.test_socratic_solver import (
    MockLLM,
    _ctx,
    _db,
    _make_conv,
    _make_tutor_session,
    _make_user,
)

_EVIDENCE = (
    Path(__file__).resolve().parents[3]
    / "docs/design/student-guided-solving-v4/evidence/kb-coverage.md"
)


class _Chunk:
    def __init__(self, cid: str, content: str, title: str, score: float, raw: float):
        self.chunk_id = cid
        self.content = content
        self.doc_title = title
        self.score = score
        self.raw_score = raw
        self.kp_ids = ["MATH-SIM-FACTOR"]
        self.meta = {"book_name": "人教A版 必修第一册", "section": "第二章"}


def _rag_result(chunks):
    res = MagicMock()
    res.chunks = chunks
    res.answerable = True
    return res


# ========== 1. grounded 检索归一 ==========


class TestKpContentRetrieval:
    async def test_hit_normalizes_citations(self):
        chunks = [
            _Chunk("ck-1", "因式分解是把一个多项式化为几个整式的积。", "必修一 §2.3", 0.9, 0.82),
            _Chunk("ck-2", "十字相乘法适用于二次三项式。", "必修一 §2.3", 0.7, 0.61),
        ]
        with patch(
            "app.kernel.rag.get_rag_pipeline",
            return_value=MagicMock(retrieve=AsyncMock(return_value=_rag_result(chunks))),
        ):
            out = await kp_content.get_kp_teaching_content(
                None, kp_codes=["MATH-SIM-FACTOR"], query="因式分解"
            )
        assert out["degraded"] is False and out["why"] is None
        assert len(out["chunks"]) == 2
        c0 = out["citations"][0]
        assert c0["doc_title"] == "必修一 §2.3" and c0["chunk_id"] == "ck-1"
        assert c0["quote"], "citations 归一带 quote（出处可回溯）"
        assert "[出处1]" in out["chunks_block"] and "[出处2]" in out["chunks_block"]

    async def test_gate_below_threshold_degrades(self):
        chunks = [_Chunk("ck-low", "内容", "标题", 0.3, 0.2)]
        with patch(
            "app.kernel.rag.get_rag_pipeline",
            return_value=MagicMock(retrieve=AsyncMock(return_value=_rag_result(chunks))),
        ):
            out = await kp_content.get_kp_teaching_content(None, kp_codes=None, query="q")
        assert out["degraded"] is True and out["why"] == "kb_below_gate"
        assert out["citations"] == [], "gate 不达不给 citations（不伪装有出处）"

    async def test_zero_hit_degrades(self):
        with patch(
            "app.kernel.rag.get_rag_pipeline",
            return_value=MagicMock(retrieve=AsyncMock(return_value=_rag_result([]))),
        ):
            out = await kp_content.get_kp_teaching_content(None, kp_codes=None, query="q")
        assert out["degraded"] is True and out["why"] == "kb_no_hit"

    async def test_service_error_fail_open(self):
        with patch(
            "app.kernel.rag.get_rag_pipeline",
            side_effect=RuntimeError("kb down"),
        ):
            out = await kp_content.get_kp_teaching_content(None, kp_codes=None, query="q")
        assert (
            out["degraded"] is True and out["why"] == "kb_service_error"
        ), "fail-open：kb 异常显式降级，绝不抛给补课链"


# ========== 2. grounded 物料生成与缓存 ==========


class TestGroundedMaterial:
    def _detour(self):
        from types import SimpleNamespace

        return SimpleNamespace(gap_kp="MATH-SIM-FACTOR", gap_name="因式分解", gap_mastery=0.2)

    async def test_grounded_chain_source_kb(self):
        """检索命中 → grounded prompt 注入 → citations_used 归一 → source=kb"""
        payload = json.dumps(
            {
                "worked_example": "例：$x^2-5x+6=(x-2)(x-3)$",
                "check_question": "分解 $x^2-7x+12$",
                "check_answer": "$(x-3)(x-4)$",
                "citations_used": [1],
            },
            ensure_ascii=False,
        )
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts = await _make_tutor_session(db, user, conv)
            llm = MockLLM(chat_by_scene={"socratic_detour": [payload]})
            ctx = _ctx(db, llm, user, conv)
            from app.skills.socratic_solver.main import SocraticSolverExecutor

            with patch(
                "app.services.kp_content.get_kp_teaching_content",
                AsyncMock(
                    return_value={
                        "chunks": [],
                        "citations": [
                            {
                                "doc_title": "必修一",
                                "chunk_id": "ck-1",
                                "kp_codes": [],
                                "quote": "q",
                            }
                        ],
                        "chunks_block": "[出处1]《必修一》 因式分解：…",
                        "degraded": False,
                        "why": None,
                    }
                ),
            ):
                ex = SocraticSolverExecutor()
                material = await ex._detour_material(ts, self._detour(), ctx, use_cache=False)
            # grounded prompt 必须注入教材片段 +「仅基于给定内容」硬约束（场景调用审计）
            detour_calls = llm.scenes("socratic_detour")
            assert (
                detour_calls and "[出处1]" in detour_calls[0]["messages"][0]["content"]
            ), "grounded prompt 注入教材片段"
            assert "只能基于" in detour_calls[0]["messages"][0]["content"]
            assert material is not None
            assert material["source"] == "kb"
            assert material["citations"] and material["citations"][0]["doc_title"] == "必修一"
            assert material["degraded"] is None, "grounded 命中无降级声明"

    async def test_degraded_chain_never_silent(self):
        """0 命中 → LLM 兜底 + degraded 声明 + source=llm_fallback（绝不静默编造出处）"""
        payload = json.dumps(
            {"worked_example": "AI 兜底讲解", "check_question": "q?", "check_answer": "a"},
            ensure_ascii=False,
        )
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts = await _make_tutor_session(db, user, conv)
            llm = MockLLM(chat_by_scene={"socratic_detour": [payload]})
            ctx = _ctx(db, llm, user, conv)
            gap = SimpleNamespace(gap_kp="K", gap_name="k", gap_mastery=None)
            from app.skills.socratic_solver.main import SocraticSolverExecutor

            with patch(
                "app.services.kp_content.get_kp_teaching_content",
                AsyncMock(
                    return_value={
                        "chunks": [],
                        "citations": [],
                        "chunks_block": "",
                        "degraded": True,
                        "why": "kb_no_hit",
                    }
                ),
            ):
                ex = SocraticSolverExecutor()
                material = await ex._detour_material(ts, gap, ctx, use_cache=False)
            assert material is not None
            assert material["source"] == "llm_fallback"
            assert material["citations"] == [], "降级路径 citations 必空（无出处不伪装）"
            assert material["degraded"]["why"] == "kb_no_hit"
            assert "AI 生成" in material["degraded"]["zh"], "降级声明学生可见文案"

    async def test_cache_payload_extends_citations(self):
        """§6.2⑤：KpResource payload 扩 citations/degraded；source 扩枚举（无迁移）"""
        from app.skills.socratic_solver.main import SocraticSolverExecutor

        ex = SocraticSolverExecutor()
        gap = SimpleNamespace(gap_kp="K1", gap_name="k")
        material = {
            "worked_example": "w",
            "check_question": "q",
            "check_answer": "a",
            "citations": [{"doc_title": "t", "chunk_id": "c", "kp_codes": [], "quote": "x"}],
            "degraded": None,
            "source": "kb",
        }
        store = MagicMock()
        store.add = MagicMock()

        class _Nested:
            async def __aenter__(self):
                return None

            async def __aexit__(self, *a):
                return False

        ctx = MagicMock()
        ctx.db.begin_nested = MagicMock(return_value=_Nested())
        with patch("app.models.growth.KpResource", MagicMock()) as kpr:
            await ex._detour_cache_store(ctx, gap, material)
            kwargs = kpr.call_args.kwargs
        assert kwargs["source"] == "kb", "source 扩枚举 kb"
        assert kwargs["payload"]["citations"], "payload 扩 citations 键"
        assert "degraded" in kwargs["payload"], "payload 扩 degraded 键"


# ========== 3. 概念卡（L2 同源消费） ==========


class TestConceptCard:
    async def test_concept_card_with_citations_and_degraded(self):
        """L2 概念卡：kb 命中带 citations；未命中带 degraded（两路径都出卡）"""
        from app.skills.socratic_solver.main import SocraticSolverExecutor

        payload = json.dumps(
            {"content_md": "十字相乘：拆常数项两因子使和等于一次项系数。", "citations_used": [1]},
            ensure_ascii=False,
        )
        step = {"kp_code": "MATH-SIM-FACTOR", "kp_name": "因式分解", "reason": "卡在分解"}

        kb_hit = {
            "chunks": [],
            "citations": [
                {"doc_title": "必修一", "chunk_id": "ck-1", "kp_codes": [], "quote": "q"}
            ],
            "chunks_block": "[出处1]《必修一》…",
            "degraded": False,
            "why": None,
        }
        kb_miss = {
            "chunks": [],
            "citations": [],
            "chunks_block": "",
            "degraded": True,
            "why": "kb_no_hit",
        }
        for kb in (kb_hit, kb_miss):
            async with _db() as db:
                user = await _make_user(db)
                conv = await _make_conv(db, user)
                ts = await _make_tutor_session(db, user, conv)
                llm = MockLLM(chat_by_scene={"socratic_concept": [payload]})
                ctx = _ctx(db, llm, user, conv)
                ex = SocraticSolverExecutor()
                with patch(
                    "app.services.kp_content.get_kp_teaching_content",
                    AsyncMock(return_value=kb),
                ):
                    cards = []
                    async for ev in ex._issue_concept_card(ts, step, ctx):
                        if ev.get("type") == "card":
                            cards.append(ev["data"])
                assert cards and cards[0]["card_type"] == "socratic_concept_card"
                if kb["degraded"]:
                    assert (
                        cards[0]["citations"] == [] and cards[0]["degraded"]["why"] == "kb_no_hit"
                    )
                else:
                    assert cards[0]["citations"] and cards[0]["degraded"] is None


# ========== 4. learner_snapshot 第 6 源 fragile_hit（fail-open） ==========


class TestFragileHitSource:
    async def test_fragile_hit_true_on_recent_event(self):
        """近 7 天存在 payload.fragile=true 的 socratic_step 事件 → fragile_hit"""
        from app.services.learning_profile import learner_snapshot
        from tests.test_socratic_solver import _db, _make_conv, _make_user

        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)

            from app.models.learning_event import LearningEvent

            db.add(
                LearningEvent(
                    user_id=user.id,
                    event_type="socratic_step",
                    source_type="chat",
                    source_id=str(conv.id),
                    payload={"kp_code": "MATH-SIM-FACTOR", "fragile": True},
                )
            )
            await db.flush()
            snap = await learner_snapshot(db, user.id, kp_codes=["MATH-SIM-FACTOR"])
            assert snap.get("fragile_hit") is True

    async def test_fragile_hit_false_fail_open(self):
        from app.services.learning_profile import learner_snapshot
        from tests.test_socratic_solver import _db, _make_user

        async with _db() as db:
            user = await _make_user(db)
            snap = await learner_snapshot(db, user.id, kp_codes=["MATH-SIM-QE-001"])
            assert snap.get("fragile_hit") is False


# ========== 5. kb 覆盖率实测基线守卫（B14 前置条件） ==========


class TestKbCoverageEvidence:
    def test_kb_coverage_md_landed(self):
        """施工首日 kb_retrieve 抽样实测必须落盘（未落盘前内容链集成测试显式 skip
        的前置条件——本断言即 skip 闸门的替身：落盘存在 + 含实测表）"""
        assert _EVIDENCE.exists(), "evidence/kb-coverage.md 未落盘（kb 覆盖率未实测）"
        text = _EVIDENCE.read_text(encoding="utf-8")
        assert "kp_codes 定向命中率" in text
        assert "0/4" in text, "实测结论：当前语料 kp 定向覆盖率 0/4（降级链承保）"

    def test_gate_threshold_matches_kb_router(self):
        assert kp_content.KB_SCORE_GATE == 0.35, "与 kb_router /retrieve gate 同口径"
