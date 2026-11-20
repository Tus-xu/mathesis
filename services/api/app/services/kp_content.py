"""KP 教材溯源内容供给（student-guided-solving-v4 DESIGN §6 / B8）

detour 讲解卡与 L2 概念卡共用的「KP→真实教材内容+出处归一」薄服务：
- 服务内直调 RAGPipeline.retrieve（kernel/rag.py get_rag_pipeline；kb_router.py
  同款调用，同一管线非第二套——禁平行内核）；kp_codes 过滤 + scope=student 端隔离；
- 门槛：top1 raw_score ≥ KB_SCORE_GATE（kb_router /retrieve gate 0.35 同口径）；
- citations 归一：doc_title/chunk_id/kp_codes/quote（chunks.meta_ 册章级出处键透传）；
- fail-open：kb 服务异常/0 命中/门槛不达 → degraded=True 显式声明（why 填原因），
  绝不抛异常、绝不静默编造——调用方（main._detour_material / _issue_concept_card）
  据 degraded 走 LLM 兜底并在卡片下发降级标签（DESIGN §6.3 降级策略）。
"""

from __future__ import annotations

from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

logger = structlog.get_logger(__name__)

# top1 原始分门槛（kb_router.py /retrieve 的 gate threshold 同口径 0.35）
KB_SCORE_GATE = 0.35
# 取回片段上限（微补课/概念卡注入预算：3 片段 × 500 字）
KB_TOP_K = 3
# 片段引用摘录长度（citations[].quote）
KB_QUOTE_LEN = 160


async def get_kp_teaching_content(
    db: AsyncSession,
    *,
    kp_codes: list[str] | None = None,
    query: str,
    top_k: int = KB_TOP_K,
    scope: str = "student",
) -> dict[str, Any]:
    """检索与 KP 关联的真实教材内容。

    返回（恒 dict，绝不抛异常）::
        {
          "chunks": [ {content, doc_title, chunk_id, kp_codes, score, quote, meta} ],
          "citations": [ {doc_title, chunk_id, kp_codes, quote} ],   # 供卡片下发
          "chunks_block": "[出处1] ...\n[出处2] ...",               # 供 grounded prompt 注入
          "degraded": bool,
          "why": "kb_no_hit|kb_below_gate|kb_service_error" | None,
        }
    """
    result: dict[str, Any] = {
        "chunks": [],
        "citations": [],
        "chunks_block": "",
        "degraded": True,
        "why": None,
    }
    try:
        from app.kernel.rag import get_rag_pipeline

        rag = get_rag_pipeline().retrieve(
            (query or "")[:500],
            db=db,
            kp_codes=[c for c in (kp_codes or []) if c] or None,
            scope=scope,
        )
        res = await rag
    except Exception as e:  # fail-open：kb 服务异常 → 显式降级，不阻塞补课链
        logger.warning("kp_content_failed", error=str(e)[:150])
        result["why"] = "kb_service_error"
        return result
    chunks = list(getattr(res, "chunks", None) or [])
    if not chunks:
        result["why"] = "kb_no_hit"
        return result
    if float(getattr(chunks[0], "raw_score", 0.0) or 0.0) < KB_SCORE_GATE:
        result["why"] = "kb_below_gate"
        return result
    lines: list[str] = []
    for i, c in enumerate(chunks[:top_k], start=1):
        content = str(getattr(c, "content", "") or "")[:500]
        if not content:
            continue
        meta = getattr(c, "meta", None) if isinstance(getattr(c, "meta", None), dict) else {}
        chunk = {
            "content": content,
            "doc_title": str(getattr(c, "doc_title", "") or meta.get("book_name") or "知识库内容"),
            "chunk_id": str(getattr(c, "chunk_id", "") or ""),
            "kp_codes": [str(k) for k in (getattr(c, "kp_ids", None) or [])][:6],
            "score": round(float(getattr(c, "score", 0.0) or 0.0), 4),
            "quote": content[:KB_QUOTE_LEN],
            "meta": {
                k: meta.get(k)
                for k in (
                    "book_name",
                    "volume",
                    "section",
                    "subsection",
                    "source_kind",
                    "source_chunk_id",
                )
                if meta.get(k) is not None
            },
        }
        result["chunks"].append(chunk)
        result["citations"].append(
            {
                "doc_title": chunk["doc_title"],
                "chunk_id": chunk["chunk_id"],
                "kp_codes": chunk["kp_codes"],
                "quote": chunk["quote"],
            }
        )
        lines.append(f"[出处{i}]《{chunk['doc_title']}》 {content}")
    if not result["chunks"]:
        result["why"] = "kb_no_hit"
        return result
    result["degraded"] = False
    result["chunks_block"] = "\n\n".join(lines)
    return result
