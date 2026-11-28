"""知识回溯计划（真实 RAG + 课程知识图谱 + LLM 组织，零硬编码题目/答案）

输入：当前步骤断言/理由、判答错因、学生问题、目标知识点（可空）。
链路：
1. 目标 KP：step.kp_code → 判答 hypothesis_kp → 教材 RAG top chunk 的 kp_code；
2. `kp_graph.prereq_layers` 沿 approved 前置边反向 BFS（最多 3 层），只保留
   有教材切片的可教学节点；
3. 每层用 RAG 检索该知识点的教材切片（citations 带 doc_title/chunk_id/quote）；
4. LLM 只负责把“教材切片 + 图谱写成的层”组织成学生可读的 2-3 层讲解；
   校验失败则用教材切片做确定性兜底（仍然真实、不写死）。

课标概念层（kb-problem-linking Task 7）：题目标注的 `cnm_*` topic 走外部
`curriculum_prerequisites` 先修 DAG，引用只来自 approved `chunk_topic_links`
+ 教材切片；没有 topic 码时旧 `knowledge_points` 路径保持不变。

输出契约见 evidence/guided-chain/CONTRACT.md。
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chunk import Chunk
from app.models.curriculum import ChunkTopicLink, CurriculumTopic
from app.models.knowledge_doc import KnowledgeDoc
from app.models.knowledge_point import KnowledgePoint
from app.services.curriculum_topics import curriculum_prereq_paths
from app.services.kp_graph import prereq_paths

logger = structlog.get_logger(__name__)

MAX_LAYERS = 3
_RETRIEVE_TIMEOUT_S = 2.5
_LLM_TIMEOUT_S = 12.0

# 外部课标概念层（cnm_*）与旧 knowledge_points 编码空间相互独立：
# 带此前缀的节点只能走 curriculum_prerequisites / chunk_topic_links。
_CURRICULUM_TOPIC_PREFIX = "cnm_"


def is_curriculum_topic(code: Any) -> bool:
    """code 是否属于外部课标概念层（``cnm_*``）。"""
    return str(code or "").strip().startswith(_CURRICULUM_TOPIC_PREFIX)


async def topic_name_map(db: AsyncSession, codes: list[str | None]) -> dict[str, str]:
    """课标 topic code → 名称（与 ``kp_graph.kp_name_map`` 同职责）。

    读包在独立 SAVEPOINT 中：PostgreSQL 的语句错误会中止整条请求事务，仅在
    Python 层 catch 无法恢复；savepoint 回滚后调用方仍可继续检索/提交，只是
    名称缺失（诚实降级）。
    """
    valid = [str(code) for code in codes if code]
    if not valid:
        return {}
    try:
        async with db.begin_nested():
            rows = (
                await db.execute(
                    select(CurriculumTopic.code, CurriculumTopic.name).where(
                        CurriculumTopic.code.in_(valid)
                    )
                )
            ).all()
    except Exception as e:  # noqa: BLE001
        logger.info("backtrack.topic_name_map_failed", error=str(e)[:120])
        return {}
    return {str(code): str(name) for code, name in rows}


# 数学符号/口语 → 知识点名称的通用映射（只用于召回候选，不决定最终层）。
_CONCEPT_HINTS: list[tuple[str, str | None, tuple[str, ...]]] = [
    (r"期望|均值", None, ("离散型随机变量的均值",)),
    (r"方差", None, ("离散型随机变量的方差",)),
    (r"离心率", None, ("离心率",)),
    (r"二项分布|伯努利", None, ("二项分布",)),
    (r"超几何", None, ("超几何分布",)),
    (r"条件概率", None, ("条件概率",)),
]
_PLANE_PAIR_PERP = re.compile(r"平面[^，。；]{0,16}⊥[^，。；]{0,16}平面|二面角")
_PLANE_PAIR_PARA = re.compile(r"平面[^，。；]{0,16}∥[^，。；]{0,16}平面")


def quick_concept_name(question: str, step: dict, judge: dict) -> str | None:
    """错因卡上展示的概念名（同步、无 IO）。

    步骤的 kp 可能被 KC 标注成题目对象（棱柱/空间直角坐标系），而不是学生
    真正卡住的方法。这里只用题干/断言里的数学关系词给出面向学生的概念名，
    与回溯弹层的目标保持同一语义方向；真正的目标 code 仍由路径验证决定。
    """
    text = f"{question} {step.get('assertion') or ''} {judge.get('error_move') or ''}"
    terms = _relation_terms(text)
    if terms:
        return terms[0]
    for pattern, extra_pattern, labels in _CONCEPT_HINTS:
        if re.search(pattern, text) and (not extra_pattern or re.search(extra_pattern, text)):
            return labels[0]
    return None


def _relation_terms(text: str) -> list[str]:
    """按“线线/线面/面面”关系选最具体的一个概念名，避免把线面垂直题
    回溯到面面垂直。"""
    terms: list[str] = []
    if _PLANE_PAIR_PERP.search(text):
        terms.append("平面与平面垂直")
    elif re.search(r"⊥|垂直", text) and "平面" in text:
        terms.append("直线与平面垂直")
    if _PLANE_PAIR_PARA.search(text):
        terms.append("平面与平面平行")
    elif re.search(r"∥|平行", text) and "平面" in text:
        terms.append("直线与平面平行")
    return terms


def _clean_quote(text: str, limit: int = 400) -> str:
    s = re.sub(r"^#+\s*", "", (text or "").strip())
    s = re.sub(r"\s+", " ", s)
    return s[:limit]


def _parse_first_json(raw: str) -> Any:
    """解析模型输出里的第一个完整 JSON 对象/数组，忽略尾随说明文字。

    不能用 `re.search(r"\\{.*\\}")`：模型常见“对象 + 另一段 JSON/说明”，
    贪婪匹配会把两段拼在一起，报 Extra data（真实回溯因此降级过）。
    """
    text = (raw or "").lstrip()
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
        return obj
    except (json.JSONDecodeError, TypeError):
        return None


def _citation_from_chunk(chunk: Any, kp_code: str | None) -> dict:
    meta = getattr(chunk, "meta", None) or {}
    return {
        "doc_title": getattr(chunk, "doc_title", "") or meta.get("book_name") or "教材",
        "chunk_id": getattr(chunk, "chunk_id", "") or meta.get("chunk_id") or "",
        "quote": _clean_quote(getattr(chunk, "content", "") or ""),
        "kp_codes": [kp_code] if kp_code else [],
    }


def _topic_tokens(topic_name: str) -> list[str]:
    """topic 名称里真正区分主题的词（用于切片相关性打分）。

    `chunk_topic_links` 是 section 级链接：一个 topic 的 approved 切片可能来自
    同一节的兄弟小节。这里从名称里取“的/与/和/、”之后的具体词（如
    `函数的奇偶性` → `奇偶性`、`二项分布的均值与方差` → `均值`/`方差`），
    长名称也保留自身作为强匹配词。
    """
    name = str(topic_name or "").strip()
    if not name:
        return []
    # 第一个片段是限定语（如 `函数`），对本主题区分度低，不作为主题词。
    parts = [part.strip() for part in re.split(r"的|与|和|、", name)]
    tokens: list[str] = []
    for part in parts[1:]:
        if len(part) >= 2 and part != name and part not in tokens:
            tokens.append(part)
    if len(name) >= 2:
        tokens.insert(0, name)
    return tokens


def _chunk_topic_score(chunk: Any, topic_name: str, tokens: list[str]) -> float:
    """切片与 topic 的主题相关度：section/正文命中主题词 + 字面 bigram 覆盖。"""
    meta = getattr(chunk, "meta_", None) or getattr(chunk, "meta", None) or {}
    if not isinstance(meta, dict):
        meta = {}
    section = str(meta.get("section") or meta.get("subsection") or "")
    content = str(getattr(chunk, "content", "") or "")
    name = str(topic_name or "").strip()
    score = 0.0
    if name:
        if name in section:
            score += 2.0
        elif name in content[:800]:
            score += 1.5
    for token in tokens:
        if not token or token == name:
            continue
        if token in section:
            score += 1.0
        elif token in content[:800]:
            score += 0.5
    if name:
        score += _semantic_score(f"{section} {content[:600]}", name)
    return score


async def _citations_for_topic(*, db: AsyncSession, topic_code: str, limit: int = 2) -> list[dict]:
    """课标 topic 的教材引用：只认 approved ``chunk_topic_links`` + 教材文档。

    外部概念层没有 ``knowledge_points`` 行，不回落到旧 kp 引用路径。
    section 级链接可能把兄弟小节的切片也链到同一 topic：先按 topic 名称/section
    的主题词打分，只取最相关的 ``limit`` 条；所有切片都不命中主题词时才退回
    ``chunk_index`` 顺序（确定性兜底，绝不返回随机顺序）。
    """
    try:
        names = await topic_name_map(db, [topic_code])
        topic_name = names.get(topic_code, "")
        tokens = _topic_tokens(topic_name)
        # 与 topic_name_map 一样放进独立 SAVEPOINT：语句错误不能中止请求事务。
        async with db.begin_nested():
            rows = (
                await db.execute(
                    select(Chunk, KnowledgeDoc.title)
                    .join(ChunkTopicLink, ChunkTopicLink.chunk_id == Chunk.id)
                    .join(KnowledgeDoc, Chunk.doc_id == KnowledgeDoc.id)
                    .where(
                        ChunkTopicLink.topic_code == topic_code,
                        ChunkTopicLink.status == "approved",
                        Chunk.deleted_at.is_(None),
                        KnowledgeDoc.deleted_at.is_(None),
                        KnowledgeDoc.source_type == "textbook",
                    )
                    .order_by(Chunk.chunk_index)
                    .limit(max(limit * 5, 10))
                )
            ).all()
        scored = [
            (
                _chunk_topic_score(chunk, topic_name, tokens),
                int(getattr(chunk, "chunk_index", 0) or 0),
                str(getattr(chunk, "id", "") or ""),
                chunk,
                title,
            )
            for chunk, title in rows
        ]
        if scored and max(item[0] for item in scored) > 0:
            scored.sort(key=lambda item: (-item[0], item[1], item[2]))
        else:
            scored.sort(key=lambda item: (item[1], item[2]))
        return [
            {
                "doc_title": str(title or "教材"),
                "chunk_id": str(chunk.id),
                "quote": _clean_quote(chunk.content),
                "kp_codes": [topic_code],
            }
            for _score, _index, _cid, chunk, title in scored[:limit]
        ]
    except Exception as e:  # noqa: BLE001
        logger.info("backtrack.topic_chunk_failed", topic_code=topic_code, error=str(e)[:120])
        return []


async def _citations_for_kp(
    *, db: AsyncSession, rag: Any, kp_code: str, kp_name: str, limit: int = 2
) -> list[dict]:
    """优先 RAG（按 kp_codes 过滤），失败/空则直接查教材切片。

    ``cnm_*`` 课标 topic 没有 legacy kp 行，引用只来自 approved
    ``chunk_topic_links``（绝不回落到 ``knowledge_points``）。
    """
    if is_curriculum_topic(kp_code):
        return await _citations_for_topic(db=db, topic_code=kp_code, limit=limit)
    if rag is not None:
        try:
            res = await asyncio.wait_for(
                rag.retrieve(
                    f"{kp_name} 定义 性质 教材",
                    db=db,
                    kp_codes=[kp_code],
                    content_type="textbook",
                    scope="student",
                ),
                timeout=_RETRIEVE_TIMEOUT_S,
            )
            chunks = list(getattr(res, "chunks", []) or [])[:limit]
            if chunks:
                return [_citation_from_chunk(c, kp_code) for c in chunks]
        except Exception as e:  # noqa: BLE001
            logger.info("backtrack.retrieve_failed", kp_code=kp_code, error=str(e)[:120])
    try:
        pid = (
            await db.execute(select(KnowledgePoint.id).where(KnowledgePoint.code == kp_code))
        ).scalar_one_or_none()
        if pid is None:
            return []
        rows = (
            await db.execute(
                select(Chunk, KnowledgeDoc.title)
                .join(KnowledgeDoc, Chunk.doc_id == KnowledgeDoc.id)
                .where(
                    Chunk.deleted_at.is_(None),
                    KnowledgeDoc.deleted_at.is_(None),
                    KnowledgeDoc.source_type == "textbook",
                    Chunk.kp_ids.overlap([pid]),
                )
                .order_by(Chunk.chunk_index)
                .limit(limit)
            )
        ).all()
        return [
            {
                "doc_title": str(title or "教材"),
                "chunk_id": str(c.id),
                "quote": _clean_quote(c.content),
                "kp_codes": [kp_code],
            }
            for c, title in rows
        ]
    except Exception as e:  # noqa: BLE001
        logger.info("backtrack.direct_chunk_failed", kp_code=kp_code, error=str(e)[:120])
        return []


def _norm_chars(text: str) -> str:
    return re.sub(r"[\s$\\{}^_]+", "", text or "")


def _char_bigrams(text: str) -> set[str]:
    s = _norm_chars(text)
    return {s[i : i + 2] for i in range(len(s) - 1)}


def _semantic_score(context: str, name: str) -> float:
    """候选知识点与当前语境的字面相关度（bigram 覆盖率，0-1）。

    只用于在“都有可教学前置链”的候选中挑更贴近这一步的一个；不参与
    教学判断。中文知识点名很短，bigram 比单字更能区分“双曲线/椭圆/练习”。
    """
    name_bg = _char_bigrams(name)
    if not name_bg:
        return 0.0
    return len(name_bg & _char_bigrams(context)) / len(name_bg)


async def _target_content_score(db: AsyncSession, code: str, context: str) -> float:
    """候选目标的首个教材切片与语境的字面相关度。

    同名节点可能分属不同曲线（“4. 离心率”是抛物线，“5. 离心率”是双曲线），
    只比名称无法区分；切片正文里的“双曲线/抛物线”能。
    """
    try:
        pid = (
            await db.execute(select(KnowledgePoint.id).where(KnowledgePoint.code == code))
        ).scalar_one_or_none()
        if pid is None:
            return 0.0
        content = (
            await db.execute(
                select(Chunk.content)
                .join(KnowledgeDoc, Chunk.doc_id == KnowledgeDoc.id)
                .where(
                    Chunk.deleted_at.is_(None),
                    KnowledgeDoc.deleted_at.is_(None),
                    KnowledgeDoc.source_type == "textbook",
                    Chunk.kp_ids.overlap([pid]),
                )
                .order_by(Chunk.chunk_index)
                .limit(1)
            )
        ).scalar_one_or_none()
        return _semantic_score(context, str(content or "")[:600])
    except Exception:  # noqa: BLE001
        return 0.0


async def _candidate_targets(
    *,
    db: AsyncSession,
    rag: Any,
    step: dict,
    judge: dict,
    question: str,
    topic_codes: list[str] | None = None,
) -> tuple[list[tuple[str, str]], set[str]]:
    """收集候选目标知识点（code, 数据库里的真实名称）。

    来源：题目标注的课标 topic（``cnm_*``，强候选）+ RAG top 切片的 kp_code
    （可能 4 个，按排序）+ 当前步骤 kp + 判答假设 kp。上游选择不再“取第一个
    命中”，因为 top1 可能是「练习/探究」这类无前置边的栏目节点——必须逐个
    验证是否有可教学的 approved 前置链。
    """
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    priority: set[str] = set()

    def add(code: Any, name: Any = "", *, strong: bool = False) -> None:
        c = str(code or "").strip()
        if c and c not in seen:
            seen.add(c)
            out.append((c, str(name or "").strip()))
        if c and strong:
            priority.add(c)

    # 题目标注的课标 topic 排在最前：它们和学生这一步的实际概念最贴近，
    # 名称取自 curriculum_topics（缺失时退回 code）。
    tagged = [str(code).strip() for code in (topic_codes or []) if str(code or "").strip()]
    if tagged:
        names = await topic_name_map(db, tagged)
        for code in tagged:
            add(code, names.get(code) or code, strong=True)

    if rag is not None:
        try:
            res = await asyncio.wait_for(
                rag.retrieve(
                    f"{question[:200]} {step.get('assertion') or ''} {judge.get('error_move') or ''}",
                    db=db,
                    content_type="textbook",
                    scope="student",
                ),
                timeout=_RETRIEVE_TIMEOUT_S,
            )
            for c in list(getattr(res, "chunks", []) or []):
                meta = getattr(c, "meta", None) or {}
                add(meta.get("kp_code"), meta.get("kp_name"))
        except Exception as e:  # noqa: BLE001
            logger.info("backtrack.retrieve_failed", error=str(e)[:120])
    add(step.get("kp_code"), step.get("kp_name"))

    hyp = str(judge.get("hypothesis_kp") or "").strip()
    if hyp:
        try:
            row = (
                await db.execute(
                    select(KnowledgePoint.code, KnowledgePoint.name)
                    .where((KnowledgePoint.name == hyp) | (KnowledgePoint.aliases.any(hyp)))
                    .limit(1)
                )
            ).first()
            if row is not None:
                add(row[0], row[1])
        except Exception:  # noqa: BLE001
            pass

    # 名称直配：RAG top4 可能全是「练习/探究」等栏目节点，而学生卡住的概念
    # （如“离心率”）就在题干里。301 个知识点的名称打分是本地、毫秒级的，
    # 不引入题目专用词表。
    try:
        rows = (await db.execute(select(KnowledgePoint.code, KnowledgePoint.name))).all()
        scored = [
            (
                _semantic_score(f"{question} {step.get('assertion') or ''}", str(name)),
                str(code),
                str(name),
            )
            for code, name in rows
            if name
        ]
        scored.sort(reverse=True)
        for score, code, name in scored:
            if score < 0.34:
                break
            add(code, name)
    except Exception:  # noqa: BLE001
        pass

    # 关系词兜底：题干/这一步写的是符号（AD⊥平面），而知识点名是文字
    # （直线与平面垂直）。符号到概念的映射是数学通用词表，不针对某道题；
    # 只负责把候选送进“有无三级前置链”的验证，最终仍由路径打分决定。
    hint_text = f"{question} {step.get('assertion') or ''} {judge.get('error_move') or ''}"
    relation_terms = _relation_terms(hint_text)
    if relation_terms:
        for term in relation_terms:
            try:
                hit_rows = (
                    await db.execute(
                        select(KnowledgePoint.code, KnowledgePoint.name)
                        .where(KnowledgePoint.name.ilike(f"%{term}%"))
                        .limit(3)
                    )
                ).all()
                for code, name in hit_rows:
                    add(code, name, strong=True)
            except Exception:  # noqa: BLE001
                pass
    for pattern, extra_pattern, terms in _CONCEPT_HINTS:
        if not re.search(pattern, hint_text):
            continue
        if extra_pattern and not re.search(extra_pattern, hint_text):
            continue
        for term in terms:
            try:
                hit_rows = (
                    await db.execute(
                        select(KnowledgePoint.code, KnowledgePoint.name)
                        .where(KnowledgePoint.name.ilike(f"%{term}%"))
                        .limit(3)
                    )
                ).all()
                for code, name in hit_rows:
                    add(code, name, strong=True)
            except Exception:  # noqa: BLE001
                pass
    return out, priority


_EDGE_BONUS = {
    "教材层级": 0.15,
    "同节顺序": 0.12,
    "章节顺序": 0.05,
    "课标主题衔接": -0.05,
}


def _edge_bonus(evidence: str) -> float:
    for key, bonus in _EDGE_BONUS.items():
        if key in (evidence or ""):
            return bonus
    return 0.0


def _score_path(path: list[dict], context: str) -> float:
    """一条前置路径的“可讲性”：语义相关 + 同节/层级边优先 + 层数与置信度。"""
    score = 0.15 * len(path)
    for item in path:
        score += _semantic_score(context, str(item.get("kp_name") or ""))
        score += 0.12 * float(item.get("confidence") or 0.5)
        score += _edge_bonus(str(item.get("evidence") or ""))
    return score


def _fallback_plan(
    *, layers: list[dict], target_code: str, target_name: str, error_move: str
) -> dict:
    out_layers = []
    for item in layers:
        cites = item.get("citations") or []
        quote = cites[0]["quote"] if cites else ""
        out_layers.append(
            {
                "kp_code": item["kp_code"],
                "kp_name": item["kp_name"],
                "title": item["kp_name"],
                "body_md": (
                    f"先把这一条接上：{quote}"
                    if quote
                    else f"回顾「{item['kp_name']}」的定义与关键关系。"
                ),
                "citations": cites,
            }
        )
    return {
        "title": f"回到「{target_name or target_code}」补一补",
        "subtitle": error_move or "先沿前置链把卡住的那一步接上，再回原题。",
        "estimated_minutes": 2,
        "target": {"kp_code": target_code, "kp_name": target_name or target_code},
        "layers": out_layers,
        "return_hint": "看完这几层就回原题，用同一句话再推一遍。",
        "source": "fallback",
    }


async def build_backtrack_plan(
    *,
    chat_fn: Any,
    db: AsyncSession,
    rag: Any,
    question: str,
    step: dict,
    judge: dict,
    max_layers: int = MAX_LAYERS,
    topic_codes: list[str] | None = None,
) -> dict | None:
    """构建 2-3 层知识回溯计划；无法定位/无教材材料时返回 None（调用方诚实降级）。

    ``topic_codes`` 是题目标注的课标概念（``cnm_*``）：这些候选走外部
    ``curriculum_prerequisites`` DAG 与 ``chunk_topic_links`` 教材引用；没有
    topic 码时旧 ``knowledge_points`` 路径完全不变。
    """
    cands, priority_codes = await _candidate_targets(
        db=db,
        rag=rag,
        step=step,
        judge=judge,
        question=question,
        topic_codes=topic_codes,
    )
    if not cands:
        return None
    name_rows = (
        await db.execute(
            select(KnowledgePoint.code, KnowledgePoint.name).where(
                KnowledgePoint.code.in_([c for c, _ in cands])
            )
        )
    ).all()
    db_names = {str(code): str(name) for code, name in name_rows}
    db_names.update(await topic_name_map(db, [c for c, _ in cands if is_curriculum_topic(c)]))
    context = f"{question} {step.get('assertion') or ''} {judge.get('error_move') or ''}"

    def _book(code: str) -> str:
        parts = str(code or "").split("-")
        return parts[2] if len(parts) >= 3 else ""

    step_code = str(step.get("kp_code") or "")
    step_book = _book(step_code)
    best: dict | None = None
    for code, hint_name in cands[:14]:
        if is_curriculum_topic(code):
            paths = await curriculum_prereq_paths(db, code, max_depth=max_layers)
        else:
            paths = await prereq_paths(db, code, max_depth=max_layers)
        if not paths:
            continue
        deep = [p for p in paths if len(p) >= 3]
        usable = deep or [p for p in paths if len(p) >= 2]
        if not usable:
            continue
        name = db_names.get(code) or hint_name or code
        target_score = _semantic_score(context, name) + 0.6 * await _target_content_score(
            db, code, context
        )
        # 教材册次与关系词都是先验：关系词（题里明写“⊥平面/离心率/期望”）
        # 强于步骤 kp，强于册次；但只作为加分，最终仍要真有三级前置链。
        # 课标 topic 的 chapter/book 不是旧 kp_code 的三段码，册次先验不适用。
        if is_curriculum_topic(code):
            book_adj = 0.0
        else:
            book_adj = 0.35 if step_book and _book(code) == step_book else -0.4
        prior = book_adj
        if code in priority_codes:
            prior += 0.9
        if code == step_code:
            prior += 0.3
        for path in usable:
            score = 0.8 * target_score + _score_path(path, context) + prior
            if best is None or score > best["score"]:
                best = {"score": score, "code": code, "name": name, "chosen": path}
    if best is None:
        return None
    target_code = str(best["code"])
    target_name = str(best["name"])
    chosen = best["chosen"]
    logger.info(
        "backtrack.target",
        target_code=target_code,
        target_name=target_name,
        layers=len(chosen),
        candidates=len(cands),
    )

    for item in chosen:
        item["citations"] = await _citations_for_kp(
            db=db,
            rag=rag,
            kp_code=item["kp_code"],
            kp_name=item["kp_name"],
        )
    chosen = [x for x in chosen if x.get("citations")] or chosen
    if not chosen:
        return None

    # LLM 组织（严格 JSON；失败→确定性兜底）
    indexed: list[dict] = []
    for i, item in enumerate(chosen, start=1):
        indexed.append(
            {
                "idx": i,
                "kp_code": item["kp_code"],
                "kp_name": item["kp_name"],
                "depth": item["depth"],
                "citations": [
                    {"n": j, "doc_title": c["doc_title"], "quote": c["quote"]}
                    for j, c in enumerate(item["citations"], start=1)
                ],
            }
        )
    system = (
        "你是高中数学老师，正在做一次短知识回溯。只能依据提供的教材切片组织讲解，"
        "不得编造教材没有的定义，不得给出原题最终答案。输出一个 JSON 对象，禁止其他文字。"
    )
    user = (
        f"【原题】{question[:400]}\n"
        f"【学生卡住的步骤】{str(step.get('assertion') or '')[:300]}\n"
        f"【错因】{str(judge.get('error_move') or '')[:200]}\n"
        f"【目标知识点】{target_name or target_code}\n"
        f"【图谱层（由近到远，均来自 approved 前置边）】{json.dumps(indexed, ensure_ascii=False)}\n\n"
        "请输出：\n"
        '{"title":"一句话点出这次回溯要接上的关系（≤18字）",'
        '"subtitle":"为什么卡在这里（≤60字）",'
        '"estimated_minutes":2,'
        '"layers":[{"kp_code":"层1 kp_code","title":"层标题（≤14字）",'
        '"body_md":"用教材切片讲清这一层（≤120字，可含 $latex$）",'
        '"citations_used":[该层引用编号]}],'
        '"return_hint":"回原题时提醒的一句话（≤40字）"}\n'
        "要求：层数 2-3；每层必须引用该层提供的至少 1 个编号；不要输出答案。"
    )
    plan: dict | None = None
    try:
        raw = await asyncio.wait_for(
            chat_fn(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=0.2,
                max_tokens=1200,
                thinking=False,
                scene="socratic_backtrack",
            ),
            timeout=_LLM_TIMEOUT_S,
        )
        data = _parse_first_json(raw or "")
        if isinstance(data, dict):
            by_code = {x["kp_code"]: x for x in chosen}
            out_layers = []
            for layer in data.get("layers") or []:
                if not isinstance(layer, dict):
                    continue
                code = str(layer.get("kp_code") or "").strip()
                src = by_code.get(code)
                body = str(layer.get("body_md") or "").strip()
                if src is None or not body:
                    continue
                used_idx = [
                    int(u)
                    for u in (layer.get("citations_used") or [])
                    if isinstance(u, (int, float))
                ]
                cites = [
                    c
                    for j, c in enumerate(src["citations"], start=1)
                    if not used_idx or j in used_idx
                ] or src["citations"]
                out_layers.append(
                    {
                        "kp_code": code,
                        "kp_name": src["kp_name"],
                        "title": str(layer.get("title") or src["kp_name"])[:40],
                        "body_md": body[:600],
                        "citations": cites,
                    }
                )
            if len(out_layers) >= 2:
                plan = {
                    "title": str(data.get("title") or "")[:60],
                    "subtitle": str(data.get("subtitle") or "")[:160],
                    "estimated_minutes": int(data.get("estimated_minutes") or 2),
                    "target": {"kp_code": target_code, "kp_name": target_name or target_code},
                    "layers": out_layers,
                    "return_hint": str(data.get("return_hint") or "")[:120],
                    "source": "llm",
                }
    except Exception as e:  # noqa: BLE001
        logger.info("backtrack.llm_failed", error=str(e)[:150])

    if plan is None:
        plan = _fallback_plan(
            layers=chosen,
            target_code=target_code,
            target_name=target_name or "",
            error_move=str(judge.get("error_move") or ""),
        )
    plan["kg_path"] = [
        {
            "depth": x["depth"],
            "kp_code": x["kp_code"],
            "kp_name": x["kp_name"],
            "confidence": x.get("confidence"),
            "evidence": x.get("evidence"),
        }
        for x in chosen
    ]
    plan["max_layers"] = len(chosen)
    return plan
