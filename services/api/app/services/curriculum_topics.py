"""课程概念层链接器（kb-problem-linking Task 3）。

把外部课标概念（`curriculum_topics`）与既有知识库连接起来：

- `link_topics_to_kps`：topic → 旧 section `knowledge_points`（同册 + 精确名称；
  同章号但名称不匹配时只写 `candidate`）；
- `link_chunks_to_topics`：教材 `chunks` → topic（册+章精确匹配 → legacy `kp_code`
  → embedding top1），任何路径都不允许跨册链接；
- `curriculum_prereq_paths`：回溯用的课标先修连贯路径（只走 approved 边、只
  保留有 approved 教材链接的可教学节点）；
- `coverage_report`：只统计 `status="approved"` 的链接覆盖率。

册别归一化是本模块的红线：`7.3` 在不同册重复，禁止只按章号跨册匹配。
本模块只读 `knowledge_points` / `chunks`，只写 `curriculum_topic_links` /
`chunk_topic_links`，不修改既有知识库表。
"""

from __future__ import annotations

import inspect
import math
import re
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from sqlalchemy import select

from app.models.chunk import Chunk
from app.models.curriculum import (
    ChunkTopicLink,
    CurriculumPrerequisite,
    CurriculumTopic,
    CurriculumTopicLink,
)
from app.models.knowledge_point import KnowledgePoint
from app.services.kp_graph import _bounded_prereq_dfs

logger = structlog.get_logger(__name__)

EmbedFn = Callable[[list[str]], "list[list[float]] | Awaitable[list[list[float]]]"]

# 精确名称/同册链接的置信度；只有 >= confidence_threshold 才 approved。
EXACT_LINK_CONFIDENCE = 0.95
SECTION_ONLY_CONFIDENCE = 0.5
CHUNK_SECTION_CONFIDENCE = 0.9
LEGACY_KP_CONFIDENCE = 0.8

_CN_DIGITS = {
    "1": "一",
    "2": "二",
    "3": "三",
    "4": "四",
    "5": "五",
    "一": "一",
    "二": "二",
    "三": "三",
    "四": "四",
    "五": "五",
}

_SELECTIVE_BOOK_RE = re.compile(r"(?:选择性必修|选必)\s*第?\s*([一二三四五1-5])\s*册?")
_MANDATORY_BOOK_RE = re.compile(r"必修\s*第?\s*([一二三四五1-5])\s*册?")
_GRADE_BOOK_RE = re.compile(r"高([一二三])")

_CANONICAL_BOOK_RE = re.compile(r"^(?:必修[一二三]|选必[一二三四五])$")

# 唯一教材来源：人教 A 版 2019（五册）。代码前缀是 parent 关系缺失时的兜底。
_CODE_BOOKS = {
    "MATH-PEP-BIXI1": "必修一",
    "MATH-PEP-BIXI2": "必修二",
    "MATH-PEP-XBIXI1": "选必一",
    "MATH-PEP-XBIXI2": "选必二",
    "MATH-PEP-XBIXI3": "选必三",
}

_NUMBER_RE = re.compile(r"(\d+)(?:\.(\d+))?")
_SECTION_NAME_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)(?:[\s、.．:：\-]+(.*))?$")
_NAME_NOISE_RE = re.compile(r"[\s$\\{}^_`'\"“”‘’·•,，.。;；:：、\-—()（）\[\]【】/]+")


# --------------------------------------------------------------------------- #
# 纯归一化函数
# --------------------------------------------------------------------------- #


def normalize_book(value: str) -> str:
    """把册别书写统一为 `必修一` / `选必三` 等规范 token。

    支持 `选择性必修第三册`、`选必三`、`必修第一册`、`高一`、`高二` 以及
    带出版社前缀的教材名（如 `人教A版2019·选择性必修第二册`）。无法识别时
    返回去空白后的原值——调用方仍可用它做“同字符串才算同册”的安全匹配。
    """
    text = str(value or "").strip()
    if not text:
        return ""

    selective = _SELECTIVE_BOOK_RE.search(text)
    if selective:
        return "选必" + _CN_DIGITS[selective.group(1)]

    mandatory = _MANDATORY_BOOK_RE.search(text)
    if mandatory:
        return "必修" + _CN_DIGITS[mandatory.group(1)]

    grade = _GRADE_BOOK_RE.search(text)
    if grade:
        return "必修" + grade.group(1)

    return text


def first_two_numbers(value: str) -> str | None:
    """取文本中的第一个两级章号：`7.3.1 ...` → `7.3`。

    只接受两级编号。列表项 / 例题编号（`2. 正弦定理`、`例2 …`、`6. 函数…`）
    属于单级编号，不能当作章号，否则会跨册误命中；返回 None。
    """
    for major, minor in _NUMBER_RE.findall(str(value or "")):
        if minor:
            return f"{major}.{minor}"
    return None


def section_key(meta: dict) -> tuple[str, str] | None:
    """`chunks.meta` → `(规范册别, 前两段章号)`；信息不足时返回 None。"""
    if not isinstance(meta, dict):
        return None
    volume = meta.get("volume") or meta.get("book_name")
    section = meta.get("section") or meta.get("subsection")
    if not volume or not section:
        return None
    book = normalize_book(str(volume))
    prefix = first_two_numbers(str(section))
    if not book or not prefix:
        return None
    return book, prefix


def topic_chapter_key(chapter: str | None) -> tuple[str, str] | None:
    """topic `chapter`（如 `选必三 第七章 … 7.3`）→ 与 chunk 相同的 key。"""
    if not chapter:
        return None
    book = normalize_book(str(chapter))
    prefix = first_two_numbers(str(chapter))
    if not book or not prefix:
        return None
    return book, prefix


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #


def _normalize_name(value: Any) -> str:
    return _NAME_NOISE_RE.sub("", str(value or "")).lower()


def _split_section_name(name: str | None) -> tuple[str | None, str]:
    """`7.3.1 离散型随机变量的均值` → (`7.3.1`, `离散型随机变量的均值`)。"""
    text = str(name or "").strip()
    match = _SECTION_NAME_RE.match(text)
    if not match:
        return None, text
    return match.group(1), (match.group(2) or "").strip()


def _is_canonical_book(book: str) -> bool:
    return bool(_CANONICAL_BOOK_RE.fullmatch(book or ""))


def _book_from_code(code: str | None) -> str | None:
    text = str(code or "")
    prefix = "-".join(text.split("-")[:3])
    return _CODE_BOOKS.get(prefix)


def _as_vector(value: Any) -> list[float] | None:
    if value is None:
        return None
    try:
        vector = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    return vector or None


def _cosine(left: list[float], right: list[float]) -> float | None:
    if len(left) != len(right):
        return None
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return None
    return dot / (left_norm * right_norm)


async def _load_all(db, model) -> list:
    result = await db.execute(select(model))
    return list(result.scalars().all())


async def _embed(embed_fn: EmbedFn, texts: list[str]) -> list[list[float]] | None:
    try:
        result = embed_fn(texts)
        if inspect.isawaitable(result):
            result = await result
        if result is None or len(result) != len(texts):
            return None
        return [list(vector) for vector in result if vector is not None]
    except Exception:  # noqa: BLE001 - 兜底路径失败/空向量按无向量处理
        return None


def _status_for(confidence: float, threshold: float) -> str:
    return "approved" if confidence >= threshold else "candidate"


def _write_allowed(existing, new_status: str) -> bool:
    """保护人工维护的 `rejected` / `approved` 状态不被重跑覆盖。

    - `rejected`：永久跳过（人工否决）；
    - 本次计算为 `candidate`、库中已是 `approved`：保留 approved（人工提升）；
    - 其余情况由 linker 更新（含 candidate → approved 升级）。
    """
    if existing is None:
        return True
    if getattr(existing, "status", None) == "rejected":
        return False
    return not (
        new_status == "candidate" and getattr(existing, "status", None) == "approved"
    )


# --------------------------------------------------------------------------- #
# topic → legacy KP
# --------------------------------------------------------------------------- #


def _kp_book(kp: KnowledgePoint, kp_by_id: dict[Any, KnowledgePoint]) -> str | None:
    parent = kp_by_id.get(kp.parent_id) if kp.parent_id else None
    if parent is not None:
        book = normalize_book(parent.name)
        if _is_canonical_book(book):
            return book
    return _book_from_code(kp.code)


def _topic_names(topic: CurriculumTopic) -> set[str]:
    names = {_normalize_name(topic.name)}
    for alias in topic.aliases or []:
        names.add(_normalize_name(alias))
    names.discard("")
    return names


async def link_topics_to_kps(
    db, *, confidence_threshold: float = 0.75
) -> dict[str, int]:
    """把 topic 链到旧 section KP（同册；精确名称优先，章号兜底 candidate）。

    返回本次处理的链接数：`{"linked": approved 数, "candidates": candidate 数}`。
    重复运行会更新同一 `(topic_code, kp_code)`，不会重复插入。
    """
    topics = await _load_all(db, CurriculumTopic)
    kps = await _load_all(db, KnowledgePoint)
    existing = {
        (link.topic_code, link.kp_code): link
        for link in await _load_all(db, CurriculumTopicLink)
    }
    kp_by_id = {kp.id: kp for kp in kps if kp.id is not None}

    by_book: dict[str, list[KnowledgePoint]] = defaultdict(list)
    for kp in kps:
        book = _kp_book(kp, kp_by_id)
        if book:
            by_book[book].append(kp)

    linked = 0
    candidates = 0

    for topic in sorted(topics, key=lambda item: item.code or ""):
        key = topic_chapter_key(topic.chapter)
        if key is None:
            continue
        book, prefix = key
        names = _topic_names(topic)
        if not names:
            continue

        exact: list[KnowledgePoint] = []
        section_only: list[KnowledgePoint] = []
        for kp in sorted(by_book.get(book, []), key=lambda item: item.code or ""):
            kp_prefix, kp_title = _split_section_name(kp.name)
            if kp_title and _normalize_name(kp_title) in names:
                exact.append(kp)
            elif kp_prefix and first_two_numbers(kp_prefix) == prefix:
                section_only.append(kp)

        # 精确名称优先；没有精确名称时才写同章号 candidate，避免制造大量噪声链接。
        pairs = (
            [(kp, EXACT_LINK_CONFIDENCE) for kp in exact]
            if exact
            else [(kp, SECTION_ONLY_CONFIDENCE) for kp in section_only]
        )
        for kp, confidence in pairs:
            status = _status_for(confidence, confidence_threshold)
            link = existing.get((topic.code, kp.code))
            if link is None:
                link = CurriculumTopicLink(
                    topic_code=topic.code,
                    kp_code=kp.code,
                )
                db.add(link)
                existing[(topic.code, kp.code)] = link
            elif not _write_allowed(link, status):
                # 人工 rejected 不计数；人工 approved 保留并计入已链接。
                if link.status == "approved":
                    linked += 1
                continue
            link.confidence = confidence
            link.method = "section_match"
            link.status = status
            if status == "approved":
                linked += 1
            else:
                candidates += 1

    return {"linked": linked, "candidates": candidates}


# --------------------------------------------------------------------------- #
# chunk → topic
# --------------------------------------------------------------------------- #


def _upsert_chunk_link(
    db,
    existing: dict[tuple[Any, str], ChunkTopicLink],
    *,
    chunk_id,
    topic_code: str,
    confidence: float,
    method: str,
    status: str,
) -> ChunkTopicLink:
    link = existing.get((chunk_id, topic_code))
    if link is None:
        link = ChunkTopicLink(chunk_id=chunk_id, topic_code=topic_code)
        db.add(link)
        existing[(chunk_id, topic_code)] = link
    elif not _write_allowed(link, status):
        return link
    link.confidence = confidence
    link.method = method
    link.status = status
    return link


async def link_chunks_to_topics(
    db, *, embed_fn: EmbedFn | None = None, threshold: float = 0.72
) -> dict[str, int]:
    """把教材 chunk 链到 topic：册+章精确 → legacy kp_code → embedding top1。

    - 册别归一化后必须完全一致，`7.3` 不允许跨册命中；
    - embedding 只在前面两条路径都未命中时使用；chunk 已有向量时不调用
      `embed_fn`，测试与离线运行可完全无外呼；
    - 返回 `{"linked": 有 approved 链接的 chunk 数, "unmatched": 其余 chunk 数}`。
    """
    topics = await _load_all(db, CurriculumTopic)
    chunks = [chunk for chunk in await _load_all(db, Chunk) if chunk.deleted_at is None]
    topic_links = await _load_all(db, CurriculumTopicLink)
    topic_codes = {topic.code for topic in topics}

    existing = {
        (link.chunk_id, link.topic_code): link
        for link in await _load_all(db, ChunkTopicLink)
    }
    existing_by_chunk: dict[Any, list[tuple[str, ChunkTopicLink]]] = defaultdict(list)
    approved_by_chunk: dict[Any, set[str]] = defaultdict(set)
    for (chunk_id, topic_code), link in existing.items():
        existing_by_chunk[chunk_id].append((topic_code, link))
        if link.status == "approved" and topic_code in topic_codes:
            approved_by_chunk[chunk_id].add(topic_code)

    by_section: dict[tuple[str, str], list[CurriculumTopic]] = defaultdict(list)
    by_book: dict[str, list[CurriculumTopic]] = defaultdict(list)
    for topic in sorted(topics, key=lambda item: item.code or ""):
        key = topic_chapter_key(topic.chapter)
        if key is None:
            continue
        by_section[key].append(topic)
        by_book[key[0]].append(topic)

    # 向量只转换一次，避免 chunk 循环里反复 O(chunks × topics) 反序列化。
    topic_vectors: dict[str, list[float] | None] = {
        topic.code: _as_vector(topic.embedding) for topic in topics
    }

    kp_to_topics: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for link in topic_links:
        if link.status == "approved" and link.topic_code in topic_codes:
            kp_to_topics[link.kp_code].append(
                (
                    link.topic_code,
                    link.confidence
                    if link.confidence is not None
                    else LEGACY_KP_CONFIDENCE,
                )
            )

    for chunk in chunks:
        meta = chunk.meta_ or {}
        chunk_approved = set(approved_by_chunk.get(chunk.id, set()))
        produced: set[str] = set()
        handled = False

        # 1) 册 + 章精确匹配（section_key 只接受两级章号）
        key = section_key(meta)
        for topic in by_section.get(key, []) if key else []:
            link = _upsert_chunk_link(
                db,
                existing,
                chunk_id=chunk.id,
                topic_code=topic.code,
                confidence=CHUNK_SECTION_CONFIDENCE,
                method="section_match",
                status=_status_for(CHUNK_SECTION_CONFIDENCE, threshold),
            )
            produced.add(topic.code)
            if link.status == "approved":
                chunk_approved.add(topic.code)
            handled = True

        # 2) legacy kp_code → 已批准的 topic-KP 链接
        if not handled:
            for topic_code, confidence in kp_to_topics.get(
                str(meta.get("kp_code") or ""), []
            ):
                link = _upsert_chunk_link(
                    db,
                    existing,
                    chunk_id=chunk.id,
                    topic_code=topic_code,
                    confidence=confidence,
                    method="legacy_kp",
                    status=_status_for(confidence, threshold),
                )
                produced.add(topic_code)
                if link.status == "approved":
                    chunk_approved.add(topic_code)
                handled = True

        # 3) embedding top1（必须同册；跨册永不链接）
        if not handled:
            book = normalize_book(str(meta.get("volume") or meta.get("book_name") or ""))
            candidates = [
                topic
                for topic in by_book.get(book, [])
                if topic_vectors.get(topic.code) is not None
            ]
            chunk_vector = _as_vector(chunk.embedding)
            if candidates and chunk_vector is None and embed_fn is not None:
                embedded = await _embed(embed_fn, [chunk.content])
                if embedded:
                    chunk_vector = _as_vector(embedded[0])
            if candidates and chunk_vector is not None:
                best_topic = None
                best_score = -1.0
                for topic in candidates:
                    score = _cosine(chunk_vector, topic_vectors[topic.code] or [])
                    if score is not None and score > best_score:
                        best_topic, best_score = topic, score
                if best_topic is not None:
                    confidence = max(0.0, min(1.0, best_score))
                    link = _upsert_chunk_link(
                        db,
                        existing,
                        chunk_id=chunk.id,
                        topic_code=best_topic.code,
                        confidence=confidence,
                        method="embedding",
                        status=_status_for(confidence, threshold),
                    )
                    produced.add(best_topic.code)
                    if link.status == "approved":
                        chunk_approved.add(best_topic.code)
                    handled = True

        # 4) 当前匹配集不再产生旧的 approved pair → 降级 candidate，
        #    防止 coverage / RAG 继续使用过期链接。
        for topic_code, link in existing_by_chunk.get(chunk.id, []):
            if link.status == "approved" and topic_code not in produced:
                link.status = "candidate"
                chunk_approved.discard(topic_code)

        approved_by_chunk[chunk.id] = chunk_approved

    linked = sum(1 for chunk in chunks if approved_by_chunk.get(chunk.id))
    return {"linked": linked, "unmatched": len(chunks) - linked}


# --------------------------------------------------------------------------- #
# 课标先修路径（回溯用）
# --------------------------------------------------------------------------- #

# approved 先修边的教学置信度：hard 边必讲，soft 边是补充。
_PREREQ_CONFIDENCE = {"hard": 1.0, "soft": 0.6}


def prereq_confidence(strength: str | None) -> float:
    """先修边强度 → 回溯层置信度（未标注强度的 approved 边按 hard 处理）。"""
    return _PREREQ_CONFIDENCE.get(str(strength or "").strip().lower(), 1.0)


async def curriculum_prereq_paths(
    db,
    topic_code: str,
    *,
    max_depth: int = 3,
    max_paths: int = 48,
    branch: int = 4,
) -> list[list[dict]]:
    """从目标 topic 出发的**连贯**课标先修路径（逐跳相连，不跨层拼接）。

    与 ``kp_graph.prereq_paths`` 同形同规则，只是换成外部概念层：
    - 只消费 ``curriculum_prerequisites.status='approved'`` 的边；
    - 可教学节点 = 至少有一条 ``chunk_topic_links.status='approved'`` 链接的
      topic（没有教材切片的节点不能作为补课层）；
    - 有界 DFS（每跳最多 ``branch`` 条、总路径 ``max_paths`` 条），带环保护；
    - 返回项：depth/kp_code/kp_name/confidence/evidence/via/has_material。
    """
    try:
        # 回溯链路上的 topic-layer 读取：放进独立 SAVEPOINT。PostgreSQL 的语句
        # 错误会中止整条请求事务，Python 层 catch 救不回事务；savepoint 回滚后
        # 调用方仍可继续（回溯诚实降级为“无可参考材料”，不毒化整轮对话）。
        async with db.begin_nested():
            edge_rows = (
                await db.execute(
                    select(
                        CurriculumPrerequisite.topic_code,
                        CurriculumPrerequisite.prereq_code,
                        CurriculumPrerequisite.strength,
                        CurriculumPrerequisite.reason,
                    ).where(CurriculumPrerequisite.status == "approved")
                )
            ).all()
            name_rows = (
                await db.execute(
                    select(CurriculumTopic.code, CurriculumTopic.name).where(
                        CurriculumTopic.code.in_(
                            {
                                str(code)
                                for code, *_rest in edge_rows
                            }
                            | {
                                str(pre)
                                for _code, pre, *_rest in edge_rows
                            }
                        )
                    )
                )
            ).all()
            material_rows = (
                await db.execute(
                    select(ChunkTopicLink.topic_code).where(
                        ChunkTopicLink.status == "approved"
                    )
                )
            ).all()
    except Exception as exc:  # noqa: BLE001 - 读失败只让回溯降级
        logger.warning(
            "curriculum.prereq_paths_read_failed",
            topic_code=topic_code,
            error=str(exc)[:160],
        )
        return []

    adj: dict[str, list[dict]] = {}
    for code, pre, strength, reason in edge_rows:
        adj.setdefault(code, []).append(
            {
                "code": pre,
                "confidence": prereq_confidence(strength),
                "evidence": reason or "课标先修",
            }
        )
    if not adj:
        return []

    names = {str(code): str(name) for code, name in name_rows}
    material_codes = {str(row[0]) for row in material_rows}

    return _bounded_prereq_dfs(
        adj,
        names,
        material_codes,
        topic_code,
        max_depth=max_depth,
        max_paths=max_paths,
        branch=branch,
    )


# --------------------------------------------------------------------------- #
# coverage
# --------------------------------------------------------------------------- #


async def coverage_report(db) -> dict[str, int]:
    """只统计 approved 链接的覆盖率。"""
    chunks = [chunk for chunk in await _load_all(db, Chunk) if chunk.deleted_at is None]
    topics = await _load_all(db, CurriculumTopic)
    links = await _load_all(db, ChunkTopicLink)

    chunk_ids = {chunk.id for chunk in chunks}
    topic_codes = {topic.code for topic in topics}
    approved = [
        link
        for link in links
        if link.status == "approved"
        and link.chunk_id in chunk_ids
        and link.topic_code in topic_codes
    ]
    return {
        "chunks_total": len(chunks),
        "chunks_linked": len({link.chunk_id for link in approved}),
        "topics_total": len(topics),
        "topics_with_chunk": len({link.topic_code for link in approved}),
    }
