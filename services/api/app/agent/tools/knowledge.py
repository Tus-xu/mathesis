"""只读工具 ``knowledge.retrieve``：知识库检索 + 引用（计划 Task 5）。

薄适配器：**复用** :class:`app.kernel.rag.RAGPipeline`（三路召回 → RRF → rerank →
拒答闸门），不新建第二套 RAG（AGENTS.md §2.4）。

安全（AGENTS.md §20 / 设计 §3.6 + §3.11）：检索必须同时带：

- ``scope="student"``（端隔离）；
- ``uploader_allowlist=[ctx.user_id]``（**两用户隔离**：B 检索不到 A 上传的私有资料；
  全局共享教材 ``meta.shared=true`` 仍在 SQL 层放行）。

输出类型化结果 ``data={chunks, sources, answerable, refuse_reason}`` 与 ``citation``，
供模型基于真实切片作答，杜绝编造引用。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.contracts import ActorContext
from app.agent.tools.base import ToolResult
from app.kernel.rag import get_rag_pipeline


class KnowledgeRetrieveArgs(BaseModel):
    """知识库检索参数。"""

    query: str = Field(min_length=1, max_length=500, description="检索问题（自然语言）")
    top_k: int | None = Field(default=None, ge=1, le=10, description="最多返回切片数")


class KnowledgeRetrieve:
    """学生知识库检索（只读，带 user allowlist 隔离）。"""

    name = "knowledge.retrieve"
    kind = "read"
    requires_confirmation = False
    description = "从学生知识库检索可引用的知识切片，返回带出处的 citation。"
    input_schema = KnowledgeRetrieveArgs

    async def run(
        self, ctx: ActorContext, args: BaseModel, db: AsyncSession
    ) -> ToolResult:
        query = str(getattr(args, "query", "") or "").strip()
        if not query:
            return ToolResult(status="failed", error="empty_query")

        pipeline = get_rag_pipeline()
        result = await pipeline.retrieve(
            query,
            db=db,
            scope="student",
            uploader_allowlist=[ctx.user_id],
        )

        chunks = [
            {
                "chunk_id": str(chunk.chunk_id),
                "doc_id": str(chunk.doc_id),
                "doc_title": chunk.doc_title or "",
                "content": chunk.content or "",
                "score": float(chunk.score or 0.0),
                "raw_score": float(chunk.raw_score or 0.0),
                "meta": dict(chunk.meta or {}),
            }
            for chunk in result.chunks
        ]
        top_k = getattr(args, "top_k", None)
        if top_k is not None:
            chunks = chunks[: int(top_k)]

        sources = _dedup_sources(chunks)
        citation = [
            {
                "chunk_id": entry["chunk_id"],
                "doc_id": entry["doc_id"],
                "title": entry["doc_title"],
            }
            for entry in chunks
        ]
        return ToolResult(
            status="completed",
            data={
                "chunks": chunks,
                "sources": sources,
                "answerable": bool(result.answerable),
                "refuse_reason": result.refuse_reason or "",
            },
            citation=citation,
        )


def _dedup_sources(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 doc_id 归并切片出处，保留首次出现顺序。"""
    by_doc: dict[str, dict[str, Any]] = {}
    for chunk in chunks:
        doc_id = chunk["doc_id"]
        entry = by_doc.get(doc_id)
        if entry is None:
            entry = {
                "doc_id": doc_id,
                "title": chunk["doc_title"],
                "chunk_ids": [],
            }
            by_doc[doc_id] = entry
        entry["chunk_ids"].append(chunk["chunk_id"])
    return list(by_doc.values())


__all__ = ["KnowledgeRetrieve", "KnowledgeRetrieveArgs"]
