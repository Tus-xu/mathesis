"""guided_v4 多查询知识上下文（课程概念 tag → 多 query + 课标过滤 + RRF）。

覆盖 kb-problem-linking Task 6：
- 缓存/注入 topics：多 query 扩展、高置信 topic 过滤、低置信不过滤；
- tagger 的 low_confidence 别名回退 queries 仍参与检索（只是不带过滤）；
- 过滤后为空 → 同一 query 无过滤重试；最终仍为空才标 ``topic_filter_empty``；
- 无 topics 保持单次 base query；
- tagger 超时/异常/db None 诚实降级为 ``missing``，chat_fn 缺失保持空状态；
- ``_rrf_chunks`` 去重、保留最大原始分、多路重复 chunk 排名靠前。

不连数据库、不调用外部 API：fake RAG / fake tagger。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.services import curriculum_topic_linker
from app.services.curriculum_topic_linker import TopicTag, TopicTagResult
from app.skills.socratic_solver.guided_v4 import knowledge
from app.skills.socratic_solver.guided_v4.knowledge import _rrf_chunks, retrieve

TOPIC = {
    "code": "cnm_h252",
    "name": "离散型随机变量的均值",
    "confidence": 0.95,
    "evidence": "E(X)",
}


class FakeRag:
    """每次调用都返回同一批切片；记录 query 与过滤参数。"""

    def __init__(self, chunks: list[dict] | None = None, degraded_reason: str = ""):
        self._chunks = list(chunks or [])
        self.degraded_reason = degraded_reason
        self.calls: list[dict] = []

    async def retrieve(self, query: str, **kwargs):
        self.calls.append({"query": query, **kwargs})
        return SimpleNamespace(
            chunks=[dict(chunk) for chunk in self._chunks],
            degraded_reason=self.degraded_reason,
            topic_filter_applied=kwargs.get("topic_codes") is not None,
        )


class ScriptedRag:
    """按 ``(query, topic_codes)`` 返回结果，用于过滤/回退测试。"""

    def __init__(self, resolver):
        self._resolver = resolver
        self.calls: list[dict] = []

    async def retrieve(self, query: str, **kwargs):
        self.calls.append({"query": query, **kwargs})
        chunks, degraded = self._resolver(query, kwargs.get("topic_codes"))
        return SimpleNamespace(
            chunks=list(chunks or []),
            degraded_reason=degraded or "",
            topic_filter_applied=kwargs.get("topic_codes") is not None,
        )


def _tagger_returning(result: TopicTagResult):
    async def fake_tag_problem(*args, **kwargs):
        return result

    return fake_tag_problem


# --------------------------------------------------------------------------- #
# 注入缓存 topics
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_injected_topic_queries_are_consumed(monkeypatch):
    """F3：后台标注持久化的 topic_queries 必须在运行时参与检索，而不是被丢弃。"""
    fake = FakeRag([{"chunk_id": "c1", "quote": "离散型随机变量的均值"}])

    ctx = await retrieve(
        None,
        fake,
        "5个球 有放回 E(X)",
        "求期望",
        "",
        topics=[TOPIC],
        topic_queries=["离散型随机变量 数学期望 教材", "有放回抽样 教材"],
    )

    queries = [call["query"] for call in fake.calls]
    assert "离散型随机变量 数学期望 教材" in queries
    assert "有放回抽样 教材" in queries
    assert "离散型随机变量 数学期望 教材" in ctx.topic_queries
    assert len(fake.calls) == 4  # base + 1 概念 query + 2 缓存 query
    assert all(call["topic_codes"] == ["cnm_h252"] for call in fake.calls)


@pytest.mark.asyncio
async def test_injected_low_confidence_queries_still_do_not_filter():
    fake = FakeRag([{"chunk_id": "c1", "quote": "均值"}])
    weak = {**TOPIC, "confidence": 0.3}

    ctx = await retrieve(
        None,
        fake,
        "题",
        "目标",
        "",
        topics=[weak],
        topic_queries=["数学期望 教材"],
    )

    queries = [call["query"] for call in fake.calls]
    assert "数学期望 教材" in queries
    assert all(call.get("topic_codes") is None for call in fake.calls)
    assert ctx.topic_status == "low_confidence"


@pytest.mark.asyncio
async def test_cached_topics_add_queries_and_filter():
    fake = FakeRag([{"chunk_id": "c1", "quote": "离散型随机变量的均值"}])

    ctx = await retrieve(
        None, fake, "5个球 有放回 E(X)", "求期望", "", topics=[TOPIC]
    )

    assert len(fake.calls) >= 2
    assert fake.calls[0]["topic_codes"] == ["cnm_h252"]
    assert fake.calls[1]["topic_codes"] == ["cnm_h252"]
    assert ctx.topics[0]["code"] == "cnm_h252"
    assert ctx.chunks[0]["chunk_id"] == "c1"
    assert ctx.topic_status == "ok"
    assert any(
        call["query"] == "离散型随机变量的均值 定义 性质 教材" for call in fake.calls
    )
    assert ctx.topic_queries


@pytest.mark.asyncio
async def test_injected_high_confidence_topics_mark_ok():
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材"}])

    ctx = await retrieve(None, fake, "题", "目标", "", topics=[TOPIC])

    assert ctx.topic_status == "ok"
    assert fake.calls[0]["topic_codes"] == ["cnm_h252"]


@pytest.mark.asyncio
async def test_injected_low_confidence_topics_skip_topic_filter():
    fake = FakeRag([{"chunk_id": "c1", "quote": "均值"}])
    weak = {**TOPIC, "confidence": 0.55}

    ctx = await retrieve(None, fake, "题", "目标", "", topics=[weak])

    # 注入缓存的 status 由最高置信度推断；低置信仍用概念名扩展查询，但不过滤。
    assert len(fake.calls) >= 2
    assert all(call.get("topic_codes") is None for call in fake.calls)
    assert ctx.topic_status == "low_confidence"
    assert "离散型随机变量的均值 定义 性质 教材" in [c["query"] for c in fake.calls]


@pytest.mark.asyncio
async def test_injected_topic_without_confidence_is_low_confidence():
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材"}])

    ctx = await retrieve(
        None, fake, "题", "目标", "", topics=[{"code": "cnm_x", "name": "概念X"}]
    )

    assert ctx.topic_status == "low_confidence"
    assert all(call.get("topic_codes") is None for call in fake.calls)
    assert "概念X 定义 性质 教材" in [c["query"] for c in fake.calls]


@pytest.mark.asyncio
async def test_injected_empty_topic_list_keeps_base_query():
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材"}])

    ctx = await retrieve(None, fake, "题", "目标", "", topics=[])

    assert len(fake.calls) == 1
    assert fake.calls[0]["topic_codes"] is None
    assert ctx.topic_status == "empty"
    assert ctx.topic_queries == []


# --------------------------------------------------------------------------- #
# tagger 结果
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_tagger_ok_adds_definition_and_tagger_queries(monkeypatch):
    result = TopicTagResult(
        topics=[TopicTag("cnm_h252", "离散型随机变量的均值", 0.9, "E(X)")],
        queries=["离散型随机变量 期望 教材", "有放回抽样 期望 教材", "第三条不应出现"],
        status="ok",
        taxonomy_version="v",
    )
    monkeypatch.setattr(
        curriculum_topic_linker, "tag_problem", _tagger_returning(result)
    )
    fake = FakeRag([{"chunk_id": "c1", "quote": "均值"}])

    ctx = await retrieve(
        object(), fake, "5个球 有放回 E(X)", "求期望", "", chat_fn=lambda *a, **k: "{}"
    )

    queries = [call["query"] for call in fake.calls]
    assert queries[0].startswith("题意：")
    assert "离散型随机变量的均值 定义 性质 教材" in queries
    assert "离散型随机变量 期望 教材" in queries
    assert "有放回抽样 期望 教材" in queries
    assert "第三条不应出现" not in queries
    assert len(fake.calls) == 4  # base + 1 概念 query + 2 tagger queries（上限 2）
    assert all(call["topic_codes"] == ["cnm_h252"] for call in fake.calls)
    assert ctx.topic_status == "ok"
    assert len(ctx.topic_queries) == 3


@pytest.mark.asyncio
async def test_low_confidence_uses_queries_without_topic_filter(monkeypatch):
    result = TopicTagResult(
        topics=[TopicTag("cnm_h252", "离散型随机变量的均值", 0.3, "E(X)")],
        queries=["离散型随机变量 期望 教材", "有放回抽样 期望 教材"],
        status="low_confidence",
        taxonomy_version="v",
    )
    monkeypatch.setattr(
        curriculum_topic_linker, "tag_problem", _tagger_returning(result)
    )
    fake = FakeRag([{"chunk_id": "c1", "quote": "均值"}])

    ctx = await retrieve(
        object(), fake, "题", "目标", "问题", chat_fn=lambda *a, **k: "{}"
    )

    queries = [call["query"] for call in fake.calls]
    # low_confidence 仍保留“问题 + 别名/fallback queries”回退，只是不带过滤。
    assert queries[0].startswith("题意：")
    assert "离散型随机变量的均值 定义 性质 教材" in queries
    assert "离散型随机变量 期望 教材" in queries
    assert "有放回抽样 期望 教材" in queries
    assert len(fake.calls) == 4  # base + 1 概念 query + 2 tagger queries
    assert all(call.get("topic_codes") is None for call in fake.calls)
    assert ctx.topic_status == "low_confidence"
    assert len(ctx.topic_queries) == 3
    assert ctx.topics[0]["confidence"] == 0.3


# --------------------------------------------------------------------------- #
# 过滤为空 → 回退
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_topic_filter_empty_falls_back_to_unfiltered():
    def resolver(query: str, topic_codes):
        if topic_codes:
            return [], ""
        return [{"chunk_id": "c1"}, {"chunk_id": "c2"}, {"chunk_id": "c3"}], ""

    fake = ScriptedRag(resolver)

    ctx = await retrieve(None, fake, "题", "目标", "", topics=[TOPIC])

    filtered = [call for call in fake.calls if call["topic_codes"]]
    retried = [call for call in fake.calls if call["topic_codes"] is None]
    assert filtered and retried
    # 同一个 query 过滤为空后用 topic_codes=None 重试。
    assert any(f["query"] == r["query"] for f in filtered for r in retried)
    assert {chunk["chunk_id"] for chunk in ctx.chunks} == {"c1", "c2", "c3"}
    assert ctx.degraded is None


@pytest.mark.asyncio
async def test_topic_filter_empty_degrades_when_all_calls_empty():
    fake = ScriptedRag(lambda query, topic_codes: ([], ""))

    ctx = await retrieve(None, fake, "题", "目标", "", topics=[TOPIC])

    assert ctx.chunks == []
    assert ctx.degraded == "topic_filter_empty"


# --------------------------------------------------------------------------- #
# 无 topics / 降级
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_no_topics_keeps_single_query():
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材"}])

    ctx = await retrieve(None, fake, "题", "目标", "问题")

    assert len(fake.calls) == 1
    assert fake.calls[0]["topic_codes"] is None
    assert ctx.topic_status == "missing"  # db 缺失 → 不标注
    assert ctx.topics == []
    assert ctx.topic_queries == []


@pytest.mark.asyncio
async def test_chat_fn_none_leaves_topic_status_empty(monkeypatch):
    async def must_not_run(*args, **kwargs):
        raise AssertionError("tagger must not run without chat_fn")

    monkeypatch.setattr(curriculum_topic_linker, "tag_problem", must_not_run)
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材"}])

    ctx = await retrieve(object(), fake, "题", "目标", "问题")

    assert ctx.topic_status == ""
    assert len(fake.calls) == 1


@pytest.mark.asyncio
async def test_db_none_skips_tagging_even_with_chat_fn(monkeypatch):
    async def must_not_run(*args, **kwargs):
        raise AssertionError("tagger must not run without db")

    monkeypatch.setattr(curriculum_topic_linker, "tag_problem", must_not_run)
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材"}])

    ctx = await retrieve(
        None, fake, "题", "目标", "问题", chat_fn=lambda *a, **k: "{}"
    )

    assert ctx.topic_status == "missing"
    assert len(fake.calls) == 1


@pytest.mark.asyncio
async def test_tagger_timeout_marks_missing_and_uses_base_query_only(monkeypatch):
    async def slow_tag_problem(*args, **kwargs):
        await asyncio.sleep(0.2)
        return TopicTagResult(
            topics=[TopicTag("cnm_h252", "均值", 0.9, "E(X)")],
            queries=["均值 教材"],
            status="ok",
        )

    monkeypatch.setattr(curriculum_topic_linker, "tag_problem", slow_tag_problem)
    monkeypatch.setattr(knowledge, "_TAG_TIMEOUT_SECONDS", 0.01)
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材"}])

    ctx = await retrieve(
        object(), fake, "题", "目标", "问题", chat_fn=lambda *a, **k: "{}"
    )

    assert ctx.topic_status == "missing"
    assert ctx.topics == []
    assert len(fake.calls) == 1
    assert fake.calls[0]["query"].startswith("题意：")


@pytest.mark.asyncio
async def test_tagger_exception_marks_missing_without_raising(monkeypatch):
    async def broken_tag_problem(*args, **kwargs):
        raise RuntimeError("tagger down")

    monkeypatch.setattr(curriculum_topic_linker, "tag_problem", broken_tag_problem)
    fake = FakeRag([{"chunk_id": "c1", "quote": "教材"}])

    ctx = await retrieve(
        object(), fake, "题", "目标", "问题", chat_fn=lambda *a, **k: "{}"
    )

    assert ctx.topic_status == "missing"
    assert len(fake.calls) == 1


# --------------------------------------------------------------------------- #
# 融合
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_multi_query_dedupes_chunk_ids():
    fake = FakeRag(
        [
            {"chunk_id": "c1", "quote": "一"},
            {"chunk_id": "c2", "quote": "二"},
            {"chunk_id": "c1", "quote": "重复"},
        ]
    )

    ctx = await retrieve(
        None,
        fake,
        "题",
        "目标",
        "",
        topics=[
            {"code": "cnm_a", "name": "概念A", "confidence": 0.9, "evidence": ""},
            {"code": "cnm_b", "name": "概念B", "confidence": 0.9, "evidence": ""},
        ],
    )

    assert [chunk["chunk_id"] for chunk in ctx.chunks] == ["c1", "c2"]


def test_rrf_prefers_repeated_chunks_and_keeps_max_score():
    first = {"chunk_id": "c1", "score": 0.2}
    results = [
        [first, {"chunk_id": "c2", "score": 0.95}],
        [{"chunk_id": "c3", "score": 0.5}, {"chunk_id": "c1", "score": 0.9}],
    ]

    fused = _rrf_chunks(results)

    assert [chunk["chunk_id"] for chunk in fused] == ["c1", "c3", "c2"]
    assert fused[0]["score"] == 0.9
    # 纯函数：不写回入参。
    assert first["score"] == 0.2
