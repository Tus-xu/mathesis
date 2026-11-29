"""teaching_agent_v1 知识卡构建（Task 6）。

主模型只发 ``knowledge_request``（query / kp_code / reason），由服务端复用
``guided_v4.knowledge.build_backtrack`` 的真实 RAG + 知识图谱链路生成内容：

- 有真实教材切片 → ``source="textbook"`` 并携带 citations；
- 无教材切片 → 不发卡（``None``），引擎绝不发明引用或空壳知识卡；
- LLM body 由 build_backtrack 组织（失败走其确定性兜底），本模块只做字段映射
  与来源标注，不新增第二套讲解内核。
"""

from __future__ import annotations

from typing import Any

import structlog

from ..guided_v4.knowledge import build_backtrack

logger = structlog.get_logger(__name__)


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _problem_text(st: dict) -> str:
    problem = st.get("problem") if isinstance(st, dict) else None
    problem = problem if isinstance(problem, dict) else {}
    return _text(problem.get("text"))


def _dedupe_citations(layers: list[dict]) -> list[dict]:
    citations: list[dict] = []
    seen: set[str] = set()
    for layer in layers:
        raw = layer.get("citations")
        if not isinstance(raw, list):
            continue
        for item in raw:
            if not isinstance(item, dict):
                continue
            chunk_id = _text(item.get("chunk_id"))
            if not chunk_id or chunk_id in seen:
                continue
            seen.add(chunk_id)
            citations.append(
                {
                    "chunk_id": chunk_id,
                    "doc_title": _text(item.get("doc_title")) or "教材",
                    "quote": _text(item.get("quote")),
                }
            )
    return citations


async def build_card(
    ctx: Any,
    st: dict,
    request: dict,
    chat_fn: Any = None,
) -> dict | None:
    """把 ``knowledge_request`` 变成 ``socratic_knowledge`` 卡片载荷。

    无真实内容（build_backtrack 返回 None / 无带 body 的层）时返回 ``None``，
    由引擎跳过卡片事件——不发明“AI 已讲解”的空壳。
    """
    if not isinstance(request, dict):
        return None
    query = _text(request.get("query"))
    if not query:
        return None
    state = st if isinstance(st, dict) else {}
    focus = _text(state.get("focus"))
    kp_code = _text(request.get("kp_code")) or None

    try:
        backtrack = await build_backtrack(
            db=getattr(ctx, "db", None),
            problem_text=_problem_text(state),
            goal_text=focus,
            query=query,
            kp_code=kp_code,
            rag=getattr(ctx, "rag", None),
            chat_fn=chat_fn,
        )
    except Exception as exc:  # noqa: BLE001 - 知识卡失败不得中断教学回合
        logger.info("teaching_agent.knowledge_card_failed", error=str(exc)[:200])
        return None
    if not isinstance(backtrack, dict):
        return None

    raw_layers = backtrack.get("layers")
    layers = [item for item in (raw_layers or []) if isinstance(item, dict)]
    body_parts: list[str] = []
    for layer in layers:
        body = _text(layer.get("body_md"))
        if not body:
            continue
        title = _text(layer.get("title")) or _text(layer.get("kp_name")) or "知识回顾"
        body_parts.append(f"### {title}\n\n{body}")
    if not body_parts:
        return None

    citations = _dedupe_citations(layers)
    return {
        "card_type": "socratic_knowledge",
        "title": _text(backtrack.get("title")) or query[:40],
        "summary_md": _text(backtrack.get("subtitle")),
        "body_md": "\n\n".join(body_parts),
        "source": "textbook" if citations else "ai",
        "citations": citations,
        "blocks": [],
        "degraded": backtrack.get("degraded"),
        "return_label": "回到题目",
    }


__all__ = ["build_card"]
