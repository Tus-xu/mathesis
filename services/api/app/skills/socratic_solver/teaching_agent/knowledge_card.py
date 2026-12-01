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

from ..guided_v4 import long_output as g4long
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

_AI_FIGURE_PROMPT = """\
你是高中数学图形规划师。知识卡将以文字和真实教材引用为主，你只决定是否需要一张
能显著帮助理解的确定性数学图，并输出 figure_params；你不写 SVG/代码，也不直接渲染。

题目：
{problem}

知识卡主题 / 学生问题：
{query}

当前教学焦点：
{focus}

教材正文（图形必须与这段正文的取点/标注一致；若正文把 P 取在短轴端点推导 b，
图中 P 必须放在 t=90 或 270 的短轴端点，不能随意放到第一象限）：
{body}

规则：
1. 只有图形能明显帮助理解时才画；纯概念记忆、纯代数变形、无直观关系的主题输出空。
2. 一张知识卡最多一张图；不得画出当前题目的最终答案或后续步骤结论。
3. 参数必须来自下方 schema；无法确定参数就输出空，不要猜。
4. 几何关系/圆锥曲线/函数图像类主题通常应配图；例如“椭圆焦点、长轴、短轴关系”
   应优先选择 conic + curve=ellipse，并给出可渲染的 a/b/焦点参数，而不是直接放弃。
5. 只输出单个 JSON 对象：
   需要图：{{"type":"function","params":{{...}},"caption":"一句不含答案的说明"}}
   不需要图：{{"figure": null}}
   不要 Markdown 代码块，不要解释文字。

{schema}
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


def _render_figure_block(fig: dict, *, caption: str = "") -> dict | None:
    """把已校验的 figure_params 渲染为知识卡 block；失败不阻断知识卡。"""
    try:
        figure_renderer.validate_figure_params(fig)
        payload = figure_renderer.render_figure_frames(
            fig, caption=caption or _text(fig.get("caption")), frame_limit=5
        )
        return {"type": "figure", "figure": payload}
    except Exception as exc:  # noqa: BLE001 - 图形失败不阻断知识卡
        logger.info("teaching_agent.knowledge_figure_failed", error=str(exc)[:200])
        return None


def _parse_figure_payload(raw: str | None) -> tuple[bool, dict | None]:
    """解析 AI 图形决策。

    返回 ``(handled, figure)``：
    - ``(True, None)``：AI 明确说这张卡不需要图；
    - ``(True, dict)``：AI 给出 figure_params；
    - ``(False, None)``：解析/调用失败，允许走旧三角确定性兜底。
    """
    if not isinstance(raw, str) or not raw.strip():
        return False, None
    text, _ = g4long.strip_reasoning(raw, None)
    candidates = [text.strip()]
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if match:
        candidates.insert(0, match.group(1).strip())
    for candidate in candidates:
        if not candidate:
            continue
        try:
            data = g4long.parse_json_object(candidate)
        except ValueError:
            start, end = candidate.find("{"), candidate.rfind("}")
            if not (0 <= start < end):
                continue
            try:
                data = g4long.parse_json_object(candidate[start : end + 1])
            except ValueError:
                continue
        if not isinstance(data, dict):
            continue
        if "figure" in data:
            figure = data.get("figure")
            if figure is None:
                return True, None
            if not isinstance(figure, dict):
                return False, None
            if "caption" in data:
                figure = {**figure, "caption": _text(data.get("caption"))}
            return True, figure
        if _text(data.get("type")) and isinstance(data.get("params"), dict):
            return True, data
        return True, None
    return False, None


async def _plan_ai_figure(
    chat_fn: Any,
    *,
    query: str,
    problem: str,
    focus: str,
    body: str = "",
) -> tuple[bool, dict | None]:
    """让模型按题目/知识卡主题决定是否画、画什么；只返回结构化参数。"""
    if not callable(chat_fn):
        return False, None
    prompt = _AI_FIGURE_PROMPT.format(
        problem=problem[:1000] or "（题目未提供）",
        query=query[:500],
        focus=focus[:160] or "当前知识卡主题",
        body=(body or "（正文未提供）")[:1800],
        schema=figure_renderer.FIGURE_SCHEMA_DOC,
    )

    async def _ask(content: str) -> str | None:
        try:
            return await asyncio.wait_for(
                chat_fn(
                    [{"role": "user", "content": content}],
                    temperature=0.2,
                    max_tokens=900,
                    thinking=False,
                    scene="socratic_ta_figure",
                ),
                timeout=12.0,
            )
        except Exception as exc:  # noqa: BLE001 - 图形规划失败走确定性兜底
            logger.info("teaching_agent.knowledge_figure_plan_failed", error=str(exc)[:200])
            return None

    raw = await _ask(prompt)
    handled, figure = _parse_figure_payload(raw)
    if figure is None:
        # 图规划是同样的模型自主判断；但 prod 实测同一问题会偶发直接返回 null。
        # 给一次“复核”机会（不是关键词兜底），让模型重新看知识卡主题。
        raw_retry = await _ask(
            prompt + "\n\n复核：上一次判断为不需要图。请再检查知识卡主题是否属于几何关系/"
            "圆锥曲线/函数图像；若图能帮助学生理解，请给出最合适的 figure_params；"
            '确实不需要才返回 {"figure": null}。'
        )
        handled_retry, figure_retry = _parse_figure_payload(raw_retry)
        if figure_retry is not None:
            handled, figure = True, figure_retry
        elif not handled and handled_retry:
            handled = True
        if figure is None:
            logger.info(
                "teaching_agent.knowledge_figure_plan_no_figure",
                query=query[:120],
                raw_preview=(raw or "")[:200],
            )
    if not handled:
        logger.info(
            "teaching_agent.knowledge_figure_plan_unparsed",
            raw_preview=(raw or "")[:300],
        )
        return False, None
    if figure is None:
        return True, None
    try:
        figure_renderer.validate_figure_params(figure)
    except Exception as exc:  # noqa: BLE001 - 参数非法时回到旧兜底
        logger.info("teaching_agent.knowledge_figure_plan_invalid", error=str(exc)[:200])
        return False, None
    return True, figure


async def _knowledge_figure(
    *,
    query: str,
    problem: str,
    focus: str,
    body: str = "",
    chat_fn: Any = None,
) -> dict | None:
    """知识卡内嵌动态图：先由 AI 规划，失败/不可用时回退三角单位圆。"""
    handled, figure = await _plan_ai_figure(
        chat_fn,
        query=query,
        problem=problem,
        focus=focus,
        body=body,
    )
    if handled:
        if figure is None:
            return None
        block = _render_figure_block(figure)
        if block is not None:
            logger.info(
                "teaching_agent.knowledge_figure_planned",
                figure_type=_text(figure.get("type")),
            )
            return block
        # AI 给了参数但渲染失败：继续走确定性兜底，避免知识卡无图。

    # 旧行为兜底：仅三角/单位圆语境生成单位圆演示；其它主题不塞图。
    blob = f"{query} {problem} {focus}"
    if not _TRIG_RE.search(blob):
        return None
    logger.info(
        "teaching_agent.knowledge_figure_fallback", reason="ai_unavailable", kind="trig_unit_circle"
    )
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
    return _render_figure_block(fig)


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
    *,
    text: str = "",
) -> tuple[list[str], list[dict]]:
    """把“本次知识卡主题”挂到 cn-math-taxonomy 概念层。

    注意：知识卡可能问的是与当前题目无关的概念（例如正在解三角题，学生问椭圆）。
    因此优先用 ``text``（学生问题/知识卡 query），不能拿原题面代替；只有 query
    太短时才回退到题面。否则 topic_codes 会把 RAG/回溯强行拉回当前题目。
    """
    db = getattr(ctx, "db", None)
    topic_text = _text(text) or _problem_text(st)
    if db is None or not callable(chat_fn) or not topic_text:
        return [], []
    try:
        result = await asyncio.wait_for(
            tag_problem(
                db,
                chat_fn,
                topic_text,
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
    # 知识卡按“学生问的主题”检索/回溯，不按当前题面检索。否则在三角题里问椭圆，
    # topic_codes 和 RAG 会被原题强制拉回“函数定义域”。
    knowledge_text = query if len(query) >= 4 else _problem_text(state)
    topic_codes, topic_meta = await _curriculum_topics(ctx, state, chat_fn, text=knowledge_text)

    backtrack: dict | None = None
    try:
        backtrack = await build_backtrack(
            db=getattr(ctx, "db", None),
            problem_text=knowledge_text,
            goal_text=query,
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

    figure_block = await _knowledge_figure(
        query=query,
        problem=_problem_text(state),
        focus=focus,
        body="\n\n".join(body_parts),
        chat_fn=chat_fn,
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
