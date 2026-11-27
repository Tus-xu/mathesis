"""guided_v4 知识上下文适配（fake RAG / fake KG，不连真实库与网络）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.skills.socratic_solver.guided_v4.knowledge import (
    KnowledgeContext,
    MissingCitations,
    build_backtrack,
    require_citations,
    retrieve,
)


class FakeRag:
    def __init__(self, chunks: list[dict] | None = None, degraded_reason: str = ""):
        self._chunks = list(chunks or [])
        self.degraded_reason = degraded_reason
        self.calls: list[dict] = []

    async def retrieve(self, query: str, **kwargs):
        self.calls.append({"query": query, **kwargs})
        return SimpleNamespace(chunks=self._chunks, degraded_reason=self.degraded_reason)


@pytest.mark.asyncio
async def test_retrieve_uses_problem_goal_and_student_question():
    fake = FakeRag(
        [
            {
                "chunk_id": "c1",
                "doc_title": "选择性必修第一册",
                "quote": "离心率 e=c/a，椭圆中 0<e<1。",
                "kp_code": "KP-ECCENTRICITY",
            }
        ]
    )

    ctx = await retrieve(None, fake, "已知椭圆 x^2/a^2+y^2/b^2=1", "建立切点条件", "离心率怎么求")

    assert "已知椭圆" in ctx.query
    assert "建立切点条件" in ctx.query
    assert "离心率怎么求" in ctx.query
    assert len(ctx.chunks) == 1
    assert ctx.chunks[0]["chunk_id"] == "c1"
    assert ctx.chunks[0]["doc_title"] == "选择性必修第一册"
    assert ctx.coverage > 0
    assert ctx.trace_id
    assert fake.calls and fake.calls[0]["scope"] == "student"
    assert fake.calls[0]["content_type"] == "textbook"


@pytest.mark.asyncio
async def test_retrieve_caps_chunks_at_six():
    fake = FakeRag([{"chunk_id": f"c{i}", "quote": f"片段{i}"} for i in range(10)])

    ctx = await retrieve(None, fake, "题", "目标", "问题")

    assert len(ctx.chunks) == 6
    assert ctx.degraded is None
    assert ctx.coverage > 0.5


@pytest.mark.asyncio
async def test_retrieve_caps_kg_edges_at_twelve(monkeypatch):
    import app.services.kp_graph as kp_graph

    async def fake_layers(db, kp_code, *, max_depth=3):
        return [
            {"kp_code": f"KP-{i}", "kp_name": f"前置{i}", "depth": 1, "confidence": 0.9}
            for i in range(20)
        ]

    monkeypatch.setattr(kp_graph, "prereq_layers", fake_layers)
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材片段"}])

    ctx = await retrieve(object(), fake, "题", "目标", "问题", kp_codes=["KP-TARGET"])

    assert len(ctx.kg_path) == 12
    assert ctx.kg_path[0]["edge_status"] == "approved"


@pytest.mark.asyncio
async def test_empty_retrieval_is_degraded_not_fabricated():
    ctx = await retrieve(None, FakeRag([]), "题", "目标", "问题")

    assert ctx.chunks == []
    assert ctx.coverage == 0.0
    assert ctx.degraded == "no_hit"
    with pytest.raises(MissingCitations):
        require_citations(ctx)


@pytest.mark.asyncio
async def test_require_citations_rejects_context_without_chunks():
    with pytest.raises(MissingCitations):
        require_citations(
            KnowledgeContext(
                query="q",
                chunks=[],
                kg_path=[],
                coverage=0.0,
                trace_id="t",
                degraded="no_hit",
            )
        )


@pytest.mark.asyncio
async def test_require_citations_returns_real_chunks_only():
    fake = FakeRag(
        [
            {"chunk_id": "c1", "doc_title": "必修一", "quote": "函数的定义"},
            {"chunk_id": "", "doc_title": "伪造切片", "quote": "不应出现"},
        ]
    )
    ctx = await retrieve(None, fake, "题", "目标", "问题")

    citations = require_citations(ctx)

    assert citations == [
        {"chunk_id": "c1", "doc_title": "必修一", "quote": "函数的定义"}
    ]


@pytest.mark.asyncio
async def test_backtrack_below_three_nodes_degrades():
    seen: dict = {}

    async def fake_two_node_builder(**kwargs):
        seen.update(kwargs)
        return {
            "title": "补前置",
            "target": {"kp_code": "KP-2", "kp_name": "目标概念"},
            "layers": [
                {
                    "kp_code": "KP-1",
                    "kp_name": "唯一前置",
                    "body_md": "教材里的定义。",
                    "citations": [
                        {"chunk_id": "c9", "doc_title": "教材", "quote": "前置定义"}
                    ],
                }
            ],
            "kg_path": [{"kp_code": "KP-1", "depth": 1, "confidence": 0.9}],
        }

    card = await build_backtrack(
        None, "原题", "建立切点条件", "离心率怎么求", kp_code="KP-2", builder=fake_two_node_builder
    )

    assert card is not None
    assert card["degraded"] == "insufficient_nodes"
    assert card["teachable_nodes"] == 2
    assert len(card["layers"]) == 1
    # 目标/学生问题进入回溯内核的输入
    assert "建立切点条件" in seen["step"]["assertion"]
    assert "离心率怎么求" in seen["judge"]["error_move"]


@pytest.mark.asyncio
async def test_backtrack_with_three_cited_nodes_is_not_degraded():
    async def fake_three_node_builder(**kwargs):
        return {
            "title": "补前置",
            "target": {"kp_code": "KP-3", "kp_name": "目标概念"},
            "layers": [
                {
                    "kp_code": "KP-1",
                    "kp_name": "前置一",
                    "citations": [{"chunk_id": "c1", "doc_title": "教材", "quote": "一"}],
                },
                {
                    "kp_code": "KP-2",
                    "kp_name": "前置二",
                    "citations": [{"chunk_id": "c2", "doc_title": "教材", "quote": "二"}],
                },
            ],
            "kg_path": [
                {"kp_code": "KP-1", "depth": 1, "confidence": 0.9},
                {"kp_code": "KP-2", "depth": 2, "confidence": 0.8},
            ],
        }

    card = await build_backtrack(
        None, "原题", "目标", "问题", builder=fake_three_node_builder
    )

    assert card is not None
    assert card["degraded"] is None
    assert card["teachable_nodes"] == 3
    assert [layer["kp_code"] for layer in card["layers"]] == ["KP-1", "KP-2"]


@pytest.mark.asyncio
async def test_backtrack_without_citations_is_refused():
    async def fake_uncited_builder(**kwargs):
        return {
            "target": {"kp_code": "KP-3"},
            "layers": [
                {"kp_code": "KP-1", "body_md": "无出处讲解"},
                {"kp_code": "KP-2", "body_md": "无出处讲解"},
            ],
            "kg_path": [{"kp_code": "KP-1"}, {"kp_code": "KP-2"}],
        }

    card = await build_backtrack(None, "原题", "目标", "问题", builder=fake_uncited_builder)

    assert card is None
