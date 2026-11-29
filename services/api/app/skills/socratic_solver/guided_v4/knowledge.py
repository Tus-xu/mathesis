"""v4 知识上下文薄适配：同一套 RAG + 课程知识图谱，逐步取证。

- 复用 ``app.kernel.rag.RAGPipeline.retrieve``（唯一检索入口），不新建第二套 RAG；
- 查询必须同时带题意、当前目标、学生这句话，避免“只按题干泛检”；
- 可选课程概念层：topic 概念扩展多条教材查询（含 low_confidence 的别名回退），
  仅高置信（≥0.6）才以 ``topic_codes`` 收窄召回；过滤为空自动放宽重试，
  结果按 chunk id 做 RRF 融合；
- 最多 6 条教材切片 / 12 条 approved 图谱边；
- 低覆盖 / 提供方故障如实写 ``degraded``，引用只来自真实返回切片，绝不补造；
- 回溯复用 ``backtrack.build_backtrack_plan``，少于 3 个可教学节点时降级，
  没有教材引用的层级不得作为讲解内容下发。
"""

from __future__ import annotations

import asyncio
import inspect
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

MAX_CHUNKS = 6
MAX_KG_EDGES = 12
LOW_COVERAGE_THRESHOLD = 0.5
_QUOTE_LIMIT = 400

# 高置信 topic 才用于 RAG 过滤；低于阈值的 topic 只能扩展查询，不能收窄召回。
TOPIC_CONFIDENCE_THRESHOLD = 0.6
# tagger 预算：超过 2s 回退单 query，不阻塞引导（spec p95 ≤2s）。
_TAG_TIMEOUT_SECONDS = 2.0


class MissingCitations(Exception):
    """讲解/回溯动作没有可回溯的教材引用（硬门槛，不得 fail-open）。"""


@dataclass
class KnowledgeContext:
    """一次知识动作的检索收据。"""

    query: str
    chunks: list[dict] = field(default_factory=list)
    kg_path: list[dict] = field(default_factory=list)
    coverage: float = 0.0
    trace_id: str = ""
    degraded: str | None = None
    # 课程概念层（kb-problem-linking）：本次判定使用的 topic、扩展出来的
    # 额外检索 query（不含 base query），以及 tagger 状态
    # （ok|low_confidence|empty|error|missing|""）。
    topics: list[dict] = field(default_factory=list)
    topic_queries: list[str] = field(default_factory=list)
    topic_status: str = ""


def _field(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _clean_quote(text: Any, limit: int = _QUOTE_LIMIT) -> str:
    s = re.sub(r"^#+\s*", "", str(text or "").strip())
    s = re.sub(r"\s+", " ", s)
    return s[:limit]


def _compose_query(problem_text: str, goal_text: str, student_text: str) -> str:
    """题意 + 当前目标 + 学生这句话（三者都进查询，空段不虚构占位内容）。"""
    parts: list[str] = []
    if str(problem_text or "").strip():
        parts.append(f"题意：{str(problem_text).strip()}")
    if str(goal_text or "").strip():
        parts.append(f"当前目标：{str(goal_text).strip()}")
    if str(student_text or "").strip():
        parts.append(f"学生问题：{str(student_text).strip()}")
    return "\n".join(parts) if parts else "高中数学 教材 概念"


def _chunk_to_dict(chunk: Any) -> dict | None:
    """把 ``ScoredChunk`` 或 fake dict 归一成 §7 的切片形状。

    没有 ``chunk_id`` 的切片不能作为引用，直接丢弃而不是补一个假 id。
    """
    meta = _field(chunk, "meta", None) or {}
    if not isinstance(meta, dict):
        meta = {}
    chunk_id = _field(chunk, "chunk_id", None) or meta.get("chunk_id")
    if not chunk_id:
        return None
    content = _field(chunk, "quote", None) or _field(chunk, "content", "") or ""
    kp_code = meta.get("kp_code") or _field(chunk, "kp_code", None)
    content_type = meta.get("content_type") or _field(chunk, "content_type", None) or "textbook"
    try:
        score = float(_field(chunk, "score", 0.0) or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    return {
        "chunk_id": str(chunk_id),
        "doc_id": str(_field(chunk, "doc_id", "") or meta.get("doc_id") or ""),
        "doc_title": str(_field(chunk, "doc_title", "") or meta.get("book_name") or "教材"),
        "kp_code": str(kp_code) if kp_code else None,
        "quote": _clean_quote(content),
        "score": score,
        "content_type": str(content_type),
    }


def _normalize_chunks(raw_chunks: Any) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for chunk in raw_chunks or []:
        item = _chunk_to_dict(chunk)
        if item is None or item["chunk_id"] in seen:
            continue
        seen.add(item["chunk_id"])
        out.append(item)
        if len(out) >= MAX_CHUNKS:
            break
    return out


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _rrf_chunks(results: list[list[dict]], k: int = 60) -> list[dict]:
    """按 ``chunk_id`` 融合多路检索结果（Reciprocal Rank Fusion，k=60）。

    RRF 只决定顺序；每个 chunk 的 ``score`` 保留各路返回中的**最大原始分**
    （``_coverage`` 与下游看的是原始相关分，不是 RRF 分）。重复 id 只出现一次，
    没有有效 ``chunk_id`` 的条目丢弃。纯函数：不修改入参。
    """
    rrf_score: dict[str, float] = {}
    best: dict[str, dict] = {}
    first_seen: dict[str, int] = {}
    for result in results or []:
        for rank, chunk in enumerate(result or [], start=1):
            if not isinstance(chunk, dict):
                continue
            chunk_id = str(chunk.get("chunk_id") or "")
            if not chunk_id:
                continue
            rrf_score[chunk_id] = rrf_score.get(chunk_id, 0.0) + 1.0 / (k + rank)
            existing = best.get(chunk_id)
            if existing is None:
                first_seen[chunk_id] = len(first_seen)
                best[chunk_id] = dict(chunk)
                continue
            score = _as_float(chunk.get("score"))
            if score > _as_float(existing.get("score")):
                existing["score"] = score
    ranked = sorted(rrf_score, key=lambda cid: (-rrf_score[cid], first_seen[cid]))
    return [best[chunk_id] for chunk_id in ranked]


def _rag_degraded(result: Any) -> str:
    if result is None:
        return ""
    return str(_field(result, "degraded_reason", "") or "")


async def _retrieve_kg(db: Any, kp_codes: list[str] | None, chunks: list[dict]) -> list[dict]:
    """局部 approved 前置边（最多 12 条）；无 db / 无知识点时返回空。"""
    if db is None:
        return []
    codes = [str(code) for code in (kp_codes or []) if code]
    if not codes:
        codes = [c["kp_code"] for c in chunks if c.get("kp_code")][:1]
    if not codes:
        return []
    try:
        from app.services.kp_graph import prereq_layers

        layers = await prereq_layers(db, codes[0], max_depth=3)
    except Exception as exc:  # noqa: BLE001
        logger.info("guided_v4.knowledge.kg_failed", kp_code=codes[0], error=str(exc)[:160])
        return []

    out: list[dict] = []
    seen: set[str] = set()
    for item in layers or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("kp_code") or "")
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(
            {
                "kp_code": code,
                "kp_name": str(item.get("kp_name") or code),
                "depth": int(item.get("depth") or 0),
                "confidence": float(item.get("confidence") or 0.0),
                "edge_status": "approved",
            }
        )
        if len(out) >= MAX_KG_EDGES:
            break
    return out


def _coverage(chunks: list[dict], kg_path: list[dict]) -> float:
    """覆盖度只看“有真实返回”的切片/边数量，不看 RRF 与 rerank 的混合分数。"""
    chunk_part = min(1.0, len(chunks) / 3.0)
    kg_part = min(1.0, len(kg_path) / 3.0)
    return round(0.7 * chunk_part + 0.3 * kg_part, 4)


def _topic_to_dict(topic: Any) -> dict:
    """把注入的 dict / ``TopicTag`` 统一成可读 dict；未知形状返回空 code。"""
    if isinstance(topic, dict):
        return dict(topic)
    to_dict = getattr(topic, "to_dict", None)
    if callable(to_dict):
        data = to_dict()
        if isinstance(data, dict):
            return dict(data)
    return {
        "code": str(_field(topic, "code", "") or ""),
        "name": str(_field(topic, "name", "") or ""),
        "confidence": _as_float(_field(topic, "confidence", 0.0)),
        "evidence": str(_field(topic, "evidence", "") or ""),
    }


def _topic_filter_codes(topics: list[dict]) -> list[str] | None:
    """高置信 topic 才收窄召回；没有任何高置信 topic 时返回 None（绝不用 ``[]``）。"""
    codes: list[str] = []
    for topic in topics:
        if _as_float(topic.get("confidence")) < TOPIC_CONFIDENCE_THRESHOLD:
            continue
        code = str(topic.get("code") or "")
        if code and code not in codes:
            codes.append(code)
    return codes or None


def _build_queries(base_query: str, topics: list[dict], tagger_queries: list[str]) -> list[str]:
    """base query + 每个 topic 的概念 query + 最多 2 条 tagger query。

    扩展与 tagger status 无关：low_confidence / 空 topic 时 Task 4 会把候选名
    作为 alias fallback queries 回填，必须保留（“回退问题 + 别名查询”）。状态只
    影响 ``topic_status`` 与 RAG 过滤——只有 ≥0.6 的高置信 topic 才收窄召回。
    """
    queries = [base_query]
    candidates = [
        f"{str(topic.get('name') or '').strip()} 定义 性质 教材"
        for topic in topics
        if str(topic.get("name") or "").strip()
    ]
    candidates.extend(
        str(query).strip() for query in tagger_queries[:2] if str(query or "").strip()
    )
    for candidate in candidates:
        if candidate not in queries:
            queries.append(candidate)
    return queries


async def _resolve_topics(
    db: Any,
    problem_text: str,
    topics: list[Any] | None,
    chat_fn: Any,
    trace_id: str,
    topic_queries: list[str] | None = None,
) -> tuple[list[dict], list[str], str]:
    """确定本次检索使用的 topic 列表与状态。

    注入列表（缓存/后台标注结果）直接采用；Task 4 缓存只存 topics/queries、
    不存 status，因此按最高置信度推断：``max(confidence) >= 0.6`` → ``ok``，
    否则 ``low_confidence``（缺失 confidence 视为低置信），空列表 → ``empty``。
    注入的 ``topic_queries``（后台标注持久化的教材式查询）同样参与扩展，最多 2 条。
    否则在 ``db`` 与 ``chat_fn`` 都存在时带 2s 预算调用 tagger；tagger 超时/异常
    只降级为 ``missing``，绝不阻塞引导，也不编造 topic。

    注意：``chat_fn`` 路径会在 ``db`` 上写 tag 缓存且受 2s 超时取消。调用方必须
    传入**专用于标注**的 session，绝不能复用请求共享的 ``AsyncSession``——
    取消可能落在 savepoint/flush 中间并破坏该 session 的后续事务。
    """
    if topics is not None:
        items = [_topic_to_dict(topic) for topic in topics if topic]
        items = [item for item in items if item.get("code")]
        if not items:
            return [], [], "empty"
        best_confidence = max(_as_float(item.get("confidence")) for item in items)
        status = "ok" if best_confidence >= TOPIC_CONFIDENCE_THRESHOLD else "low_confidence"
        queries = [
            str(query).strip() for query in (topic_queries or []) if str(query or "").strip()
        ][:2]
        return items, queries, status

    if db is None:
        return [], [], "missing"

    if chat_fn is None:
        return [], [], ""

    try:
        from app.services.curriculum_topic_linker import (
            DEFAULT_TAXONOMY_VERSION,
            tag_problem,
        )

        result = await asyncio.wait_for(
            tag_problem(
                db,
                chat_fn,
                problem_text,
                taxonomy_version=DEFAULT_TAXONOMY_VERSION,
            ),
            timeout=_TAG_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - tagger 只影响检索扩展，失败必须降级
        logger.info(
            "guided_v4.knowledge.topic_tag_failed",
            trace_id=trace_id,
            error=str(exc)[:160],
        )
        return [], [], "missing"

    items = [_topic_to_dict(topic) for topic in (getattr(result, "topics", None) or [])]
    items = [item for item in items if item.get("code")]
    queries = [
        str(query).strip()
        for query in (getattr(result, "queries", None) or [])
        if str(query or "").strip()
    ]
    status = str(getattr(result, "status", "") or "")
    return items, queries, status


async def _call_rag(
    retrieve_fn: Any,
    query: str,
    *,
    db: Any,
    kp_codes: list[str] | None,
    topic_codes: list[str] | None,
    trace_id: str = "",
    uploader_allowlist: list[str] | None = None,
) -> tuple[Any, str]:
    """单次 RAG 调用；provider 级失败返回 ``(None, "retrieval_error")``，不抛出。"""
    try:
        result = await retrieve_fn(
            query,
            db=db,
            kp_codes=kp_codes,
            content_type="textbook",
            scope="student",
            topic_codes=topic_codes,
            uploader_allowlist=uploader_allowlist,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "guided_v4.knowledge.retrieve_failed",
            trace_id=trace_id,
            error=str(exc)[:200],
            topic_filter=topic_codes is not None,
        )
        return None, "retrieval_error"
    return result, _rag_degraded(result)


async def retrieve(
    db: Any,
    rag: Any,
    problem_text: str,
    goal_text: str,
    student_text: str,
    kp_codes: list[str] | None = None,
    *,
    topics: list[Any] | None = None,
    topic_queries: list[str] | None = None,
    chat_fn: Any = None,
    uploader_allowlist: list[str] | None = None,
) -> KnowledgeContext:
    """构造一次知识动作的 ``KnowledgeContext``。

    只用传入的 ``rag.retrieve``（``kernel.rag.RAGPipeline`` 的标准入口）；
    provider 级失败按 ``degraded`` 返回，不把故障伪装成“教材没写”。

    topic 层：注入的 ``topics`` 优先（缓存/后台标注结果，status 按最高置信度推断）；
    没有注入且 ``chat_fn`` 存在时以 2s 预算调用 tagger。topics 非空时按「概念名
    定义 性质 教材」扩展检索，tagger 有 queries 时再追加最多 2 条（low_confidence
    的别名回退查询也保留）；只有高置信 topic（≥0.6）才以 ``topic_codes`` 收窄召回。
    被过滤收窄的 query 若返回空，自动用 ``topic_codes=None`` 重试同一 query；只有
    最终融合结果仍为空且曾应用过滤时，才标记 ``degraded="topic_filter_empty"``。

    传入 ``chat_fn`` 的调用方必须给 ``db`` 一个专用于标注的 session；2s 超时可能
    在 tagger 写 savepoint 的中途取消它，绝不能是请求共享的 ``AsyncSession``。
    """
    query = _compose_query(problem_text, goal_text, student_text)
    trace_id = uuid.uuid4().hex

    resolved_topics, tagger_queries, topic_status = await _resolve_topics(
        db, problem_text, topics, chat_fn, trace_id, topic_queries
    )
    queries = _build_queries(query, resolved_topics, tagger_queries)
    topic_codes = _topic_filter_codes(resolved_topics)

    retrieve_fn = getattr(rag, "retrieve", None)
    if retrieve_fn is None and callable(rag):
        retrieve_fn = rag

    raw_results: list[list[Any]] = []
    degraded_reason = ""
    filter_empty_seen = False

    if retrieve_fn is None:
        degraded_reason = "rag_unavailable"
    else:
        # 共享 AsyncSession 并发不安全：逐 query 串行调用。
        kp_filter = list(kp_codes) if kp_codes else None
        for item in queries:
            result, reason = await _call_rag(
                retrieve_fn,
                item,
                db=db,
                kp_codes=kp_filter,
                topic_codes=topic_codes,
                trace_id=trace_id,
                uploader_allowlist=uploader_allowlist,
            )
            degraded_reason = degraded_reason or reason
            if result is None:
                continue
            raw_chunks = list(_field(result, "chunks", None) or [])
            if topic_codes is not None and not raw_chunks:
                # 过滤过窄 ≠ 教材没有：同一 query 放宽过滤再取一次。
                filter_empty_seen = True
                result, reason = await _call_rag(
                    retrieve_fn,
                    item,
                    db=db,
                    kp_codes=kp_filter,
                    topic_codes=None,
                    trace_id=trace_id,
                )
                degraded_reason = degraded_reason or reason
                if result is None:
                    continue
                raw_chunks = list(_field(result, "chunks", None) or [])
            raw_results.append(raw_chunks)

    chunks = _rrf_chunks([_normalize_chunks(raw) for raw in raw_results])[:MAX_CHUNKS]
    kg_path = await _retrieve_kg(db, kp_codes, chunks)
    coverage = _coverage(chunks, kg_path)

    if not chunks:
        if degraded_reason:
            degraded = degraded_reason
        elif filter_empty_seen:
            degraded = "topic_filter_empty"
        else:
            degraded = "no_hit"
    elif degraded_reason:
        degraded = degraded_reason
    elif coverage < LOW_COVERAGE_THRESHOLD:
        degraded = "low_coverage"
    else:
        degraded = None

    logger.info(
        "guided_v4.knowledge.retrieved",
        trace_id=trace_id,
        chunks=len(chunks),
        kg_edges=len(kg_path),
        coverage=coverage,
        degraded=degraded,
        queries=len(queries),
        topics=len(resolved_topics),
        topic_status=topic_status,
    )
    return KnowledgeContext(
        query=query,
        chunks=chunks,
        kg_path=kg_path,
        coverage=coverage,
        trace_id=trace_id,
        degraded=degraded,
        topics=resolved_topics,
        topic_queries=queries[1:],
        topic_status=topic_status,
    )


def require_citations(ctx: KnowledgeContext) -> list[dict]:
    """返回可回溯引用；没有真实切片时抛 :class:`MissingCitations`。

    引用字段只取检索返回的 ``chunk_id/doc_title/quote``，不补造出处。
    """
    if not isinstance(ctx, KnowledgeContext) or not ctx.chunks:
        raise MissingCitations("knowledge context has no citations")
    citations: list[dict] = []
    seen: set[str] = set()
    for chunk in ctx.chunks:
        if not isinstance(chunk, dict):
            continue
        chunk_id = str(chunk.get("chunk_id") or "")
        if not chunk_id or chunk_id in seen:
            continue
        seen.add(chunk_id)
        citations.append(
            {
                "chunk_id": chunk_id,
                "doc_title": str(chunk.get("doc_title") or "教材"),
                "quote": str(chunk.get("quote") or ""),
            }
        )
    if not citations:
        raise MissingCitations("knowledge context has no citations")
    return citations


def _cited_layers(plan: dict) -> list[dict]:
    """只保留带真实教材引用的层；无引用的讲解不得下发。"""
    layers: list[dict] = []
    for layer in plan.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        citations = [c for c in (layer.get("citations") or []) if isinstance(c, dict)]
        if not citations:
            continue
        item = dict(layer)
        item["citations"] = citations
        layers.append(item)
    return layers


async def build_backtrack(
    db: Any,
    problem_text: str,
    goal_text: str,
    query: str,
    kp_code: str | None = None,
    builder: Any = None,
    rag: Any = None,
    chat_fn: Any = None,
    topic_codes: list[str] | None = None,
) -> dict | None:
    """复用回溯内核生成知识回溯卡；材料不足时返回带 ``degraded`` 的卡或 None。

    ``builder`` 默认是 ``backtrack.build_backtrack_plan``，测试可注入 fake；
    其接口与内核一致：``(chat_fn, db, rag, question, step, judge)`` 关键字参数
    （``topic_codes`` 仅在非 None 时透传，旧 fake 不受影响）。少于 3 个可教学
    节点（目标 + 至少两个连续前置）时不编造路径，保留已证层级并标
    ``degraded="insufficient_nodes"``；完全没有带引用层级时返回 None。
    """
    step = {"assertion": str(goal_text or ""), "kp_code": str(kp_code or "")}
    judge = {"error_move": str(query or ""), "hypothesis_kp": ""}
    try:
        if builder is None:
            from app.skills.socratic_solver.backtrack import build_backtrack_plan

            fn = build_backtrack_plan
        else:
            fn = builder
        kwargs: dict[str, Any] = {
            "chat_fn": chat_fn,
            "db": db,
            "rag": rag,
            "question": str(problem_text or ""),
            "step": step,
            "judge": judge,
        }
        if topic_codes:
            kwargs["topic_codes"] = [str(code) for code in topic_codes if code]
        raw = fn(**kwargs)
        if inspect.isawaitable(raw):
            raw = await raw
    except Exception as exc:  # noqa: BLE001
        logger.info("guided_v4.knowledge.backtrack_failed", error=str(exc)[:200])
        return None

    if not isinstance(raw, dict):
        return None

    layers = _cited_layers(raw)
    if not layers:
        logger.info("guided_v4.knowledge.backtrack_without_citations")
        return None

    target = raw.get("target") if isinstance(raw.get("target"), dict) else {}
    teachable: list[str] = []
    if target.get("kp_code"):
        teachable.append(str(target["kp_code"]))
    for layer in layers:
        code = str(layer.get("kp_code") or "")
        if code and code not in teachable:
            teachable.append(code)

    card = dict(raw)
    card["layers"] = layers
    card["teachable_nodes"] = len(teachable)
    kept_codes = set(teachable)
    card["kg_path"] = [
        dict(item)
        for item in (raw.get("kg_path") or [])
        if isinstance(item, dict) and str(item.get("kp_code") or "") in kept_codes
    ]
    if len(teachable) < 3:
        card["degraded"] = "insufficient_nodes"
    else:
        card["degraded"] = None
    return card
