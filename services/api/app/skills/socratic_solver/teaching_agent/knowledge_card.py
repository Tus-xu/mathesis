"""teaching_agent_v1 知识卡构建（Task 6）。

主模型只发 ``knowledge_request``（query / kp_code / reason），由服务端复用
``guided_v4.knowledge.build_backtrack`` 的真实 RAG + 知识图谱链路生成内容：

- 有真实教材切片 → ``source="textbook"`` 并携带 citations；
- 无教材切片 → 不发卡（``None``），引擎绝不发明引用或空壳知识卡；
- LLM body 由 build_backtrack 组织（失败走其确定性兜底），本模块只做字段映射
  与来源标注，不新增第二套讲解内核。
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import structlog

from app.services import figure_renderer
from app.services.curriculum_topic_linker import DEFAULT_TAXONOMY_VERSION, tag_problem

from ..guided_v4.knowledge import build_backtrack

logger = structlog.get_logger(__name__)

_TRIG_RE = re.compile(
    r"sin|cos|tan|正弦|余弦|正切|三角函数|单位圆|周期|单调|零点|角度|弧度|辅助角",
    re.IGNORECASE,
)
_ZERO_RE = re.compile(r"零点|等于\s*0|=0|根|解", re.IGNORECASE)
_INTERVAL_RE = re.compile(r"单调|递增|递减|区间|最值", re.IGNORECASE)

_AI_KNOWLEDGE_PROMPT = """\
你是高中数学老师。学生正在做这道题：
{problem}

他此刻问/卡在：{query}
当前教学焦点：{focus}

请用 3-6 段清晰中文解释这个概念，要求：
- 先给定义或关键结论，再给一个最小例子，最后点出 1 个常见误区；
- 可以使用 Markdown 和 LaTeX（$...$）；
- 不要给出当前题目的最终答案，不要编造教材页码或引用；
- 如果无法确定，明确说明需要核对，不要猜测。\
"""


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


def _clean_citations(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        chunk_id = _text(item.get("chunk_id"))
        if chunk_id and chunk_id in seen:
            continue
        if chunk_id:
            seen.add(chunk_id)
        out.append(
            {
                "chunk_id": chunk_id,
                "doc_title": _text(item.get("doc_title")) or "教材",
                "quote": _text(item.get("quote")),
            }
        )
    return out


def _layer_payload(layer: dict, index: int) -> dict:
    return {
        "index": index,
        "title": _text(layer.get("title")) or _text(layer.get("kp_name")) or f"第 {index + 1} 层",
        "kp_name": _text(layer.get("kp_name")),
        "kp_code": _text(layer.get("kp_code")),
        "body_md": _text(layer.get("body_md")),
        "citations": _clean_citations(layer.get("citations")),
        "depth": layer.get("depth"),
        "confidence": layer.get("confidence"),
    }


def _knowledge_figure(*, query: str, problem: str, focus: str) -> dict | None:
    """知识卡内嵌动态图：只在三角/单位圆语境生成，避免每张卡都塞图。"""
    blob = f"{query} {problem} {focus}"
    if not _TRIG_RE.search(blob):
        return None
    params = {
        "angle_deg": 30.0,
        "show_sin": True,
        "show_cos": True,
        "highlight_zero": bool(_ZERO_RE.search(blob)),
        "highlight_intervals": bool(_INTERVAL_RE.search(blob)),
    }
    fig = {
        "type": "trig_unit_circle",
        "params": params,
        "caption": "单位圆：观察 sin θ 的纵坐标、零点与单调变化",
    }
    try:
        figure_renderer.validate_figure_params(fig)
        payload = figure_renderer.render_figure_frames(
            fig, caption=str(fig["caption"]), frame_limit=5
        )
        return {
            "type": "figure",
            "figure": payload,
        }
    except Exception as exc:  # noqa: BLE001 - 图形失败不阻断知识卡
        logger.info("teaching_agent.knowledge_figure_failed", error=str(exc)[:200])
        return None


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


async def _curriculum_topics(
    ctx: Any,
    st: dict,
    chat_fn: Any,
) -> tuple[list[str], list[dict]]:
    """把题面挂到 cn-math-taxonomy 概念层；失败/无命中不影响知识卡。"""
    db = getattr(ctx, "db", None)
    problem_text = _problem_text(st)
    if db is None or not callable(chat_fn) or not problem_text:
        return [], []
    try:
        result = await asyncio.wait_for(
            tag_problem(
                db,
                chat_fn,
                problem_text,
                taxonomy_version=DEFAULT_TAXONOMY_VERSION,
            ),
            timeout=8.0,
        )
    except Exception as exc:  # noqa: BLE001 - 外部图谱失败必须降级，不阻断知识卡
        logger.info("teaching_agent.curriculum_tag_failed", error=str(exc)[:200])
        return [], []
    topics = []
    codes: list[str] = []
    for item in getattr(result, "topics", None) or []:
        code = _text(
            getattr(item, "code", "") or (item.get("code") if isinstance(item, dict) else "")
        )
        if not code:
            continue
        codes.append(code)
        topics.append(
            {
                "code": code,
                "name": _text(
                    getattr(item, "name", "")
                    or (item.get("name") if isinstance(item, dict) else "")
                ),
                "confidence": (
                    getattr(item, "confidence", None)
                    if not isinstance(item, dict)
                    else item.get("confidence")
                ),
            }
        )
    return codes, topics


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
    topic_codes, topic_meta = await _curriculum_topics(ctx, state, chat_fn)

    backtrack: dict | None = None
    try:
        backtrack = await build_backtrack(
            db=getattr(ctx, "db", None),
            problem_text=_problem_text(state),
            goal_text=focus,
            query=query,
            kp_code=kp_code,
            rag=getattr(ctx, "rag", None),
            chat_fn=chat_fn,
            topic_codes=topic_codes or None,
        )
    except Exception as exc:  # noqa: BLE001 - 知识卡失败不得中断教学回合
        logger.info("teaching_agent.knowledge_card_failed", error=str(exc)[:200])
        backtrack = None

    layers = [item for item in ((backtrack or {}).get("layers") or []) if isinstance(item, dict)]
    body_parts: list[str] = []
    for layer in layers:
        body = _text(layer.get("body_md"))
        if not body:
            continue
        title = _text(layer.get("title")) or _text(layer.get("kp_name")) or "知识回顾"
        body_parts.append(f"### {title}\n\n{body}")

    figure_block = _knowledge_figure(
        query=query,
        problem=_problem_text(state),
        focus=focus,
    )
    blocks = [figure_block] if figure_block else []

    if body_parts:
        citations = _dedupe_citations(layers)
        return {
            "card_type": "socratic_knowledge",
            "title": _text((backtrack or {}).get("title")) or query[:40],
            "summary_md": _text((backtrack or {}).get("subtitle")),
            "body_md": "\n\n".join(body_parts),
            "source": "textbook" if citations else "ai",
            "citations": citations,
            "layers": [_layer_payload(layer, index) for index, layer in enumerate(layers)],
            "curriculum_topics": topic_meta,
            "kg_path": [
                dict(item)
                for item in ((backtrack or {}).get("kg_path") or [])
                if isinstance(item, dict)
            ],
            "return_hint": _text((backtrack or {}).get("return_hint")),
            "blocks": blocks,
            "degraded": (backtrack or {}).get("degraded"),
            "return_label": "回到题目",
        }

    # 真实教材链路无可用正文时：明确生成 AI 概念解释，来源徽标会显示
    # “AI 概念解释（未匹配教材出处）”，绝不冒充教材引用，也不显示空白卡。
    ai_body = await _ai_explanation(
        chat_fn,
        query=query,
        problem=_problem_text(state),
        focus=focus,
    )
    if not ai_body:
        return None
    return {
        "card_type": "socratic_knowledge",
        "title": query[:48],
        "summary_md": "",
        "body_md": ai_body,
        "source": "ai",
        "citations": [],
        "curriculum_topics": topic_meta,
        "layers": [
            {
                "index": 0,
                "title": query[:60] or "知识回顾",
                "kp_name": "",
                "kp_code": kp_code or "",
                "body_md": ai_body,
                "citations": [],
                "depth": None,
                "confidence": None,
            }
        ],
        "kg_path": [],
        "return_hint": "先回到题目，把刚才那一步自己写一遍。",
        "blocks": blocks,
        "degraded": "no_hit",
        "return_label": "回到题目",
    }


async def _ai_explanation(
    chat_fn: Any,
    *,
    query: str,
    problem: str,
    focus: str,
) -> str:
    if not callable(chat_fn):
        return ""
    try:
        raw = await chat_fn(
            [
                {
                    "role": "user",
                    "content": _AI_KNOWLEDGE_PROMPT.format(
                        problem=problem[:900] or "（题目未提供）",
                        query=query[:300],
                        focus=focus[:120] or "当前步骤",
                    ),
                }
            ],
            temperature=0.3,
            max_tokens=700,
            thinking=False,
            scene="socratic_ta_knowledge",
        )
    except Exception as exc:  # noqa: BLE001 - 生成失败就不发卡
        logger.info("teaching_agent.knowledge_ai_fallback_failed", error=str(exc)[:200])
        return ""
    return _text(raw)


__all__ = ["build_card"]
