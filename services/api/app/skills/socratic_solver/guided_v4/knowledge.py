"""v4 知识上下文薄适配：同一套 RAG + 课程知识图谱，逐步取证。

- 复用 ``app.kernel.rag.RAGPipeline.retrieve``（唯一检索入口），不新建第二套 RAG；
- 查询必须同时带题意、当前目标、学生这句话，避免“只按题干泛检”；
- 最多 6 条教材切片 / 12 条 approved 图谱边；
- 低覆盖 / 提供方故障如实写 ``degraded``，引用只来自真实返回切片，绝不补造；
- 回溯复用 ``backtrack.build_backtrack_plan``，少于 3 个可教学节点时降级，
  没有教材引用的层级不得作为讲解内容下发。
"""

from __future__ import annotations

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


async def retrieve(
    db: Any,
    rag: Any,
    problem_text: str,
    goal_text: str,
    student_text: str,
    kp_codes: list[str] | None = None,
) -> KnowledgeContext:
    """构造一次知识动作的 ``KnowledgeContext``。

    只用传入的 ``rag.retrieve``（``kernel.rag.RAGPipeline`` 的标准入口）；
    provider 级失败按 ``degraded`` 返回，不把故障伪装成“教材没写”。
    """
    query = _compose_query(problem_text, goal_text, student_text)
    trace_id = uuid.uuid4().hex
    raw_chunks: list[Any] = []
    degraded_reason = ""

    retrieve_fn = getattr(rag, "retrieve", None)
    if retrieve_fn is None and callable(rag):
        retrieve_fn = rag
    if retrieve_fn is None:
        degraded_reason = "rag_unavailable"
    else:
        try:
            result = await retrieve_fn(
                query,
                db=db,
                kp_codes=list(kp_codes) if kp_codes else None,
                content_type="textbook",
                scope="student",
            )
            raw_chunks = list(_field(result, "chunks", None) or [])
            degraded_reason = _rag_degraded(result)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "guided_v4.knowledge.retrieve_failed",
                trace_id=trace_id,
                error=str(exc)[:200],
            )
            degraded_reason = "retrieval_error"

    chunks = _normalize_chunks(raw_chunks)
    kg_path = await _retrieve_kg(db, kp_codes, chunks)
    coverage = _coverage(chunks, kg_path)

    if not chunks:
        degraded = degraded_reason or "no_hit"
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
    )
    return KnowledgeContext(
        query=query,
        chunks=chunks,
        kg_path=kg_path,
        coverage=coverage,
        trace_id=trace_id,
        degraded=degraded,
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
) -> dict | None:
    """复用回溯内核生成知识回溯卡；材料不足时返回带 ``degraded`` 的卡或 None。

    ``builder`` 默认是 ``backtrack.build_backtrack_plan``，测试可注入 fake；
    其接口与内核一致：``(chat_fn, db, rag, question, step, judge)`` 关键字参数。
    少于 3 个可教学节点（目标 + 至少两个连续前置）时不编造路径，保留已证层级
    并标 ``degraded="insufficient_nodes"``；完全没有带引用层级时返回 None。
    """
    step = {"assertion": str(goal_text or ""), "kp_code": str(kp_code or "")}
    judge = {"error_move": str(query or ""), "hypothesis_kp": ""}
    try:
        if builder is None:
            from app.skills.socratic_solver.backtrack import build_backtrack_plan

            fn = build_backtrack_plan
        else:
            fn = builder
        raw = fn(
            chat_fn=chat_fn,
            db=db,
            rag=rag,
            question=str(problem_text or ""),
            step=step,
            judge=judge,
        )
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
