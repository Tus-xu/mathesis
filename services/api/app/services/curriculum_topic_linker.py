"""题目 → 课标概念 tagger（kb-problem-linking Task 4）。

在线把题目标注到 `cn-math-taxonomy` 概念（`curriculum_topics`）：

1. 缓存优先：`sha256(归一化题面) + taxonomy_version` 唯一，跨版本不复用；
2. 两路候选召回：topic embedding cosine top12 + name/aliases pg_trgm top8，去重 cap 20；
3. LLM 只能从候选 `code` 中选 1–3 个（严格 JSON），未知 code 一律丢弃；
4. 置信度 < 0.45 / 无 topic 时诚实标记 `low_confidence`，空候选标记 `empty`，
   LLM 失败/坏 JSON 标记 `error`；error / 未知 code-only 不写缓存，绝不编造 KP。

本模块不直接发起外部调用：embedding / chat 都由调用方注入。默认 embedding 路径与
其他请求链路一致，先 `resolve_embedding_config(db)`（system_configs 优先 → env），
再构造 provider；解析/调用失败会记录日志并跳过向量路，不会静默假装“没有候选”。
"""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.curriculum import CurriculumTopic, ProblemTopicTag

log = structlog.get_logger()

# 召回配额（spec：embedding top12 + trgm top8，合并去重后最多 20）。
EMBEDDING_TOP_K = 12
TRGM_TOP_K = 8
MAX_CANDIDATES = 20
MIN_TRGM_SIMILARITY = 0.05

# LLM 输出约束。
MAX_TOPICS = 3
MAX_QUERIES = 3
MAX_EVIDENCE_CHARS = 200
MAX_QUERY_CHARS = 120
MAX_PROBLEM_CHARS = 1500
LOW_CONFIDENCE_THRESHOLD = 0.45

STATUS_OK = "ok"
STATUS_LOW_CONFIDENCE = "low_confidence"
STATUS_EMPTY = "empty"
STATUS_ERROR = "error"

# 课标版本：导入、后台标注与 guided-v4 检索必须共用同一版本串；
# 缓存 / chunk link 都按版本隔离，跨版本不得复用（Task 8/11 复用本常量）。
DEFAULT_TAXONOMY_VERSION = "cn-math-taxonomy-2026-11-27"

SCENE = "curriculum_topic_tag"

_SYSTEM_PROMPT = (
    "你是人教A版高中数学课程概念标注器。只能从候选 code 中选择 1–3 个最贴合的知识点；"
    "不确定返回空；不得编造 ID，不得自由命名，不得输出候选之外的 code。只输出 JSON 对象。"
)

# spec §6.4：few-shot 示例来自题库高中题（3–5 条），每次 prompt 固定；示例 topic
# 与 200 道评测 gold 按 topic 隔离（eval 跳过这些 topic 的题，见 FEWSHOT_TOPIC_CODES）。
FEWSHOT_EXAMPLES: tuple[dict[str, Any], ...] = (
    {
        "problem": "已知随机变量 X 的分布列，求 X 的数学期望 E(X)。",
        "output": {
            "topics": [
                {"code": "cnm_h252", "confidence": 0.93, "evidence": "数学期望 E(X)"}
            ],
            "queries": ["离散型随机变量的均值 定义 性质 教材"],
        },
    },
    {
        "problem": "判断函数 f(x)=x^3+x 的奇偶性。",
        "output": {
            "topics": [
                {"code": "cnm_h035", "confidence": 0.92, "evidence": "判断奇偶性"}
            ],
            "queries": ["函数的奇偶性 定义 性质 教材"],
        },
    },
    {
        "problem": "已知函数 f(x)=x^2-2x，求它的单调区间。",
        "output": {
            "topics": [
                {"code": "cnm_h224", "confidence": 0.9, "evidence": "求单调区间"}
            ],
            "queries": ["导数与单调性 定义 性质 教材"],
        },
    },
    {
        "problem": "从 10 件产品（3 件次品）中不放回取 3 件，求次品数 X 的分布列。",
        "output": {
            "topics": [
                {"code": "cnm_h257", "confidence": 0.9, "evidence": "不放回抽取的分布列"}
            ],
            "queries": ["超几何分布 定义 性质 教材"],
        },
    },
)

FEWSHOT_TOPIC_CODES = frozenset(
    str(example["output"]["topics"][0]["code"]) for example in FEWSHOT_EXAMPLES
)

# 示例放在 system prompt 里：体积小、每次都固定（不随候选变化），只示范输出契约。
_FEWSHOT_PROMPT = "【示例】（只示范输出格式与判断粒度；实际输出只能用【候选知识点】里的 code）\n" + "\n".join(
    f"题：{example['problem']}\n输出：{json.dumps(example['output'], ensure_ascii=False)}"
    for example in FEWSHOT_EXAMPLES
)

_WHITESPACE_RE = re.compile(r"\s+")


# --------------------------------------------------------------------------- #
# 数据契约
# --------------------------------------------------------------------------- #


@dataclass
class TopicTag:
    """一个课标概念标签；`evidence` 是题面依据（不参与召回时为空）。"""

    code: str
    name: str
    confidence: float
    evidence: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "confidence": self.confidence,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TopicTag:
        return cls(
            code=str(data.get("code") or "").strip(),
            name=str(data.get("name") or "").strip(),
            confidence=_clamp_confidence(data.get("confidence")),
            evidence=str(data.get("evidence") or "").strip()[:MAX_EVIDENCE_CHARS],
        )


@dataclass
class TopicTagResult:
    topics: list[TopicTag] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    status: str = STATUS_OK
    taxonomy_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "topics": [topic.to_dict() for topic in self.topics],
            "queries": list(self.queries),
            "status": self.status,
            "taxonomy_version": self.taxonomy_version,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TopicTagResult:
        topics: list[TopicTag] = []
        for item in data.get("topics") or []:
            if isinstance(item, TopicTag):
                topics.append(item)
            elif isinstance(item, dict):
                topics.append(TopicTag.from_dict(item))
        return cls(
            topics=topics,
            queries=[str(query) for query in data.get("queries") or []],
            status=str(data.get("status") or STATUS_OK),
            taxonomy_version=str(data.get("taxonomy_version") or ""),
        )


# --------------------------------------------------------------------------- #
# 纯函数
# --------------------------------------------------------------------------- #


def _clamp_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(confidence):
        return 0.0
    return max(0.0, min(1.0, confidence))


def _one_line(text: Any) -> str:
    return _WHITESPACE_RE.sub(" ", str(text or "")).strip()


def _normalized_problem(problem_text: str) -> str:
    """空白归一化 + casefold；中文与公式符号保持不变。"""
    return _one_line(problem_text).casefold()


def problem_hash(problem_text: str) -> str:
    """归一化题面的 sha256（空白/case 不同但语义相同的题面得到同一 hash）。"""
    return hashlib.sha256(_normalized_problem(problem_text).encode("utf-8")).hexdigest()


def _status_for_topics(topics: list[TopicTag]) -> str:
    if not topics:
        return STATUS_LOW_CONFIDENCE
    if max(topic.confidence for topic in topics) >= LOW_CONFIDENCE_THRESHOLD:
        return STATUS_OK
    return STATUS_LOW_CONFIDENCE


def _parse_json_object(raw: str | None) -> dict[str, Any] | None:
    """从 LLM 输出中提取第一个 JSON 对象；坏 JSON 返回 None。"""
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()

    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return None


def _normalize_queries(raw_queries: Any, fallback_topics: list[TopicTag]) -> list[str]:
    queries: list[str] = []
    if isinstance(raw_queries, list):
        for item in raw_queries:
            if not isinstance(item, str):
                continue
            text = _one_line(item)[:MAX_QUERY_CHARS]
            if text and text not in queries:
                queries.append(text)
            if len(queries) >= MAX_QUERIES:
                break
    if not queries:
        for topic in fallback_topics[:2]:
            name = _one_line(topic.name)
            if name:
                queries.append(f"{name} 定义 性质 教材"[:MAX_QUERY_CHARS])
    return queries


def parse_tag_response(raw: str, candidates: list[TopicTag]) -> TopicTagResult:
    """解析 LLM 选择结果：只保留候选中的 code，未知 code 丢弃，置信度 clamp。"""
    data = _parse_json_object(raw)
    if data is None:
        return TopicTagResult(topics=[], queries=[], status=STATUS_ERROR)

    raw_topics = data.get("topics", [])
    if raw_topics is None:
        raw_topics = []
    if not isinstance(raw_topics, list):
        return TopicTagResult(topics=[], queries=[], status=STATUS_ERROR)

    by_code = {candidate.code: candidate for candidate in candidates}
    topics: list[TopicTag] = []
    index_by_code: dict[str, int] = {}

    for item in raw_topics:
        if len(topics) >= MAX_TOPICS:
            break
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        source = by_code.get(code)
        if source is None:
            # 严格约束：未知 code 不落库、不返回、不自由命名。
            continue
        tag = TopicTag(
            code=source.code,
            name=source.name,
            confidence=_clamp_confidence(item.get("confidence")),
            evidence=_one_line(item.get("evidence"))[:MAX_EVIDENCE_CHARS],
        )
        existing_index = index_by_code.get(code)
        if existing_index is not None:
            if tag.confidence > topics[existing_index].confidence:
                topics[existing_index] = tag
            continue
        index_by_code[code] = len(topics)
        topics.append(tag)

    queries = _normalize_queries(data.get("queries"), topics or candidates)
    return TopicTagResult(
        topics=topics,
        queries=queries,
        status=_status_for_topics(topics),
    )


def merge_topic_tags(plan: dict, result: TopicTagResult) -> dict:
    """把 tag 结果合并进 `g4_problem`，保留 plan 与 `g4_problem` 的其它键。"""
    merged = dict(plan or {})
    problem = dict(merged.get("g4_problem") or {})
    problem["topics"] = [topic.to_dict() for topic in result.topics]
    problem["topic_queries"] = list(result.queries)
    merged["g4_problem"] = problem
    return merged


# --------------------------------------------------------------------------- #
# 召回
# --------------------------------------------------------------------------- #


async def _query_embedding(db, embed_fn: Any, text: str) -> list[float] | None:
    """题面向量化：注入优先；默认按请求链路约定解析 DB embedding 配置。"""
    try:
        if embed_fn is None:
            # 与其他请求链路一致：system_configs["embedding"] 优先 → env 兜底。
            # 库内配置（aliyun/tencent）在 env 为空时也能用，避免向量路永久死掉。
            from app.providers.embedding import EmbeddingProvider, resolve_embedding_config

            config = await resolve_embedding_config(db)
            result = EmbeddingProvider(config).embed([text], text_type="query")
        else:
            result = embed_fn([text])
        if inspect.isawaitable(result):
            result = await result
    except Exception as e:  # noqa: BLE001 - embedding 不可用只降级，不阻塞 trgm
        log.warning("curriculum.topic_embedding_failed", error=str(e)[:200])
        return None
    if not result or not result[0]:
        log.warning("curriculum.topic_embedding_empty")
        return None
    try:
        return [float(value) for value in result[0]]
    except (TypeError, ValueError) as e:
        log.warning("curriculum.topic_embedding_invalid", error=str(e)[:200])
        return None


def _merge_candidates(
    rows: list[tuple[Any, Any]], output: list[TopicTag], seen: dict[str, TopicTag]
) -> None:
    for topic, raw_score in rows:
        code = str(getattr(topic, "code", "") or "").strip()
        if not code:
            continue
        confidence = _clamp_confidence(raw_score)
        existing = seen.get(code)
        if existing is not None:
            if confidence > existing.confidence:
                existing.confidence = confidence
            continue
        tag = TopicTag(
            code=code,
            name=str(getattr(topic, "name", "") or ""),
            confidence=confidence,
            evidence="",
        )
        seen[code] = tag
        output.append(tag)


async def recall_candidates(
    db, problem_text: str, *, limit: int = MAX_CANDIDATES, embed_fn: Any = None
) -> list[TopicTag]:
    """两路召回候选 topic：embedding cosine top12 + name/alias trgm top8，去重。

    任一路失败都静默降级（embedding 未配置 / pg_trgm 异常），返回另一路结果。
    """
    if limit <= 0:
        return []

    output: list[TopicTag] = []
    seen: dict[str, TopicTag] = {}
    query = _one_line(problem_text)
    if not query:
        return []

    # 1) embedding cosine：pgvector 距离升序（相似度 = 1 - cosine_distance）
    vector = await _query_embedding(db, embed_fn, problem_text)
    if vector is not None:
        with contextlib.suppress(Exception):
            distance = CurriculumTopic.embedding.cosine_distance(vector).label("distance")
            stmt = (
                select(CurriculumTopic, distance)
                .where(CurriculumTopic.embedding.isnot(None))
                .order_by(distance)
                .limit(EMBEDDING_TOP_K)
            )
            rows = (await db.execute(stmt)).all()
            _merge_candidates(
                [(topic, 1.0 - float(dist)) for topic, dist in rows], output, seen
            )

    # 2) name/aliases pg_trgm：题面（长文本）匹配 topic 名称/别名（短文本），
    #    因此 query 用 topic 字段、document 用题面（word_similarity 的方向约定）。
    with contextlib.suppress(Exception):
        alias_text = func.array_to_string(CurriculumTopic.aliases, " ")
        score = func.greatest(
            func.word_similarity(CurriculumTopic.name, query),
            func.word_similarity(alias_text, query),
        )
        stmt = (
            select(CurriculumTopic, score.label("similarity"))
            .where(score > MIN_TRGM_SIMILARITY)
            .order_by(score.desc())
            .limit(TRGM_TOP_K)
        )
        rows = (await db.execute(stmt)).all()
        _merge_candidates(rows, output, seen)

    return output[:limit]


# --------------------------------------------------------------------------- #
# Prompt
# --------------------------------------------------------------------------- #


async def _load_topic_context(db, codes: list[str]) -> dict[str, tuple[str, str]]:
    """为 prompt 补齐候选的 chapter/description（失败时返回空 map）。"""
    if not codes:
        return {}
    try:
        stmt = select(CurriculumTopic).where(CurriculumTopic.code.in_(codes))
        rows = (await db.execute(stmt)).scalars().all()
    except Exception:  # noqa: BLE001 - prompt 富信息失败不阻塞标注
        return {}
    wanted = set(codes)
    context: dict[str, tuple[str, str]] = {}
    for topic in rows:
        code = str(getattr(topic, "code", "") or "")
        if code in wanted:
            context[code] = (
                _one_line(getattr(topic, "chapter", "")),
                _one_line(getattr(topic, "description", "")),
            )
    return context


def _build_messages(
    problem_text: str, candidates: list[TopicTag], context: dict[str, tuple[str, str]]
) -> list[dict]:
    lines = []
    for candidate in candidates:
        chapter, description = context.get(candidate.code, ("", ""))
        lines.append(
            f"- {candidate.code} | {_one_line(candidate.name)[:80]} | "
            f"{chapter[:80]} | {description[:120]}"
        )
    user = (
        f"【题目】\n{_one_line(problem_text)[:MAX_PROBLEM_CHARS]}\n\n"
        "【候选知识点】（只能选其中的 code，不得编造或自由命名）\n"
        + "\n".join(lines)
        + "\n\n【输出契约】\n"
        '{"topics":[{"code":"候选中的 code","confidence":0.0,'
        '"evidence":"引用题面词说明依据"}],"queries":["教材式查询词"]}\n'
        "要求：topics 0–3 个；confidence 取 0–1；不确定就返回空数组；"
        "queries 1–3 条，格式为「概念名 定义 性质 教材」。只输出 JSON。"
    )
    return [
        {"role": "system", "content": f"{_SYSTEM_PROMPT}\n\n{_FEWSHOT_PROMPT}"},
        {"role": "user", "content": user},
    ]


# --------------------------------------------------------------------------- #
# 缓存
# --------------------------------------------------------------------------- #


async def _load_cached(db, problem_digest: str, taxonomy_version: str) -> TopicTagResult | None:
    try:
        stmt = select(ProblemTopicTag).where(
            ProblemTopicTag.problem_hash == problem_digest,
            ProblemTopicTag.taxonomy_version == taxonomy_version,
        )
        rows = (await db.execute(stmt)).scalars().all()
    except Exception:  # noqa: BLE001 - 缓存不可读时按 miss 处理
        return None

    row = next(
        (
            item
            for item in rows
            if item.problem_hash == problem_digest
            and item.taxonomy_version == taxonomy_version
        ),
        None,
    )
    if row is None:
        return None

    topics: list[TopicTag] = []
    for item in row.topics or []:
        if not isinstance(item, dict):
            continue
        tag = TopicTag.from_dict(item)
        if tag.code:
            topics.append(tag)
    if not topics:
        return None
    return TopicTagResult(
        topics=topics,
        queries=[str(query) for query in row.queries or []],
        status=_status_for_topics(topics),
        taxonomy_version=taxonomy_version,
    )


async def _save_cache(
    db,
    *,
    problem_digest: str,
    taxonomy_version: str,
    result: TopicTagResult,
) -> bool:
    """冲突安全写入缓存。

    唯一键 `(problem_hash, taxonomy_version)` 在并发提交同一题时会竞争：必须在
    SAVEPOINT 内 flush，把 IntegrityError 收敛在这里，否则异常会延迟到调用方
    `commit()` 并中止其事务。并发冲突等价于“缓存已存在”，返回 False。
    """
    row = ProblemTopicTag(
        problem_hash=problem_digest,
        taxonomy_version=taxonomy_version,
        topics=[topic.to_dict() for topic in result.topics],
        queries=list(result.queries),
        model=None,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        log.info(
            "curriculum.topic_tag_cache_conflict",
            problem_hash=problem_digest,
            taxonomy_version=taxonomy_version,
        )
        return False
    return True


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #


async def tag_problem(
    db,
    chat_fn,
    problem_text: str,
    *,
    taxonomy_version: str,
    limit: int = MAX_CANDIDATES,
    embed_fn: Any = None,
) -> TopicTagResult:
    """题目 → 候选 topic → LLM 严格选择 → 缓存。

    只有 `ok` / `low_confidence` 且带 topic 的结果会写缓存；`empty` / `error` /
    未知 code-only 不写，避免把一次坏响应固化成长期事实。
    """
    digest = problem_hash(problem_text)

    cached = await _load_cached(db, digest, taxonomy_version)
    if cached is not None:
        return cached

    candidates = await recall_candidates(
        db, problem_text, limit=limit, embed_fn=embed_fn
    )
    if not candidates:
        return TopicTagResult(
            topics=[],
            queries=[],
            status=STATUS_EMPTY,
            taxonomy_version=taxonomy_version,
        )

    context = await _load_topic_context(db, [candidate.code for candidate in candidates])
    messages = _build_messages(problem_text, candidates, context)

    try:
        raw = chat_fn(
            messages,
            temperature=0,
            max_tokens=500,
            thinking=False,
            scene=SCENE,
        )
        if inspect.isawaitable(raw):
            raw = await raw
    except Exception:  # noqa: BLE001 - provider 失败诚实降级为 error
        return TopicTagResult(
            topics=[],
            queries=[],
            status=STATUS_ERROR,
            taxonomy_version=taxonomy_version,
        )

    if not raw:
        return TopicTagResult(
            topics=[],
            queries=[],
            status=STATUS_ERROR,
            taxonomy_version=taxonomy_version,
        )

    result = parse_tag_response(str(raw), candidates)
    result.taxonomy_version = taxonomy_version

    if result.status in (STATUS_OK, STATUS_LOW_CONFIDENCE) and result.topics:
        try:
            await _save_cache(
                db,
                problem_digest=digest,
                taxonomy_version=taxonomy_version,
                result=result,
            )
        except Exception as e:  # noqa: BLE001 - savepoint 已隔离，缓存失败不影响标注
            log.warning("curriculum.topic_tag_cache_write_failed", error=str(e)[:200])

    return result
