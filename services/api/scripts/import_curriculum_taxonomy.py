"""导入 cn-math-taxonomy（CC BY-NC 4.0）为课程概念层（kb-problem-linking Task 2）。

数据源为上游 `data/topics.json` + `data/dependencies.json`（从临时下载目录读取，
不把外部原始 JSON 提交进仓库）。只导入 `id` 以 ``cnm_`` 开头的数学节点；语文 /
英语 / 物理等其它学科（``cne_`` / ``cnp_`` ...）全部跳过。先修边只在两侧端点都
已导入（本次新增或库中已存在）时写入。

幂等：按 ``code`` / ``(topic_code, prereq_code)`` 判断，已存在的对象更新可变字段
而不重复 ``add``；embedding 只在缺失（NULL）或显式 ``--force`` 时重建，因此同一
数据第二次普通导入不会重复调用 embedder。

先修图校验同时包含文件内边和库中已有边，避免增量导入写出环。

用法：
    cd services/api
    .venv/Scripts/python.exe scripts/import_curriculum_taxonomy.py \
        --topics "$TAXONOMY_DIR/topics.json" \
        --dependencies "$TAXONOMY_DIR/dependencies.json" \
        --version cn-math-taxonomy-2026-11-27

    # 只校验节点/先修边，不连库、不写库
    .venv/Scripts/python.exe scripts/import_curriculum_taxonomy.py \
        --topics ... --dependencies ... --version ... --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
import json
import logging
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from app.models.curriculum import CurriculumPrerequisite, CurriculumTopic

logger = logging.getLogger(__name__)

SOURCE = "cn-math-taxonomy"
LICENSE = "CC-BY-NC-4.0"
ATTRIBUTION_URL = "https://github.com/xiaoyang111222/cn-math-taxonomy"
MATH_PREFIX = "cnm_"
EMBED_BATCH = 32

EmbedFn = Callable[[list[str]], "list[list[float]] | Awaitable[list[list[float]]]"]


@dataclass
class ImportReport:
    topics: int
    edges: int
    skipped: int
    version: str
    license: str
    manifest: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
# 读取与校验
# --------------------------------------------------------------------------- #


def _load_array(path: str | Path, label: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{label} must be a JSON array: {path}")
    return data


def _file_digest(path: str | Path) -> dict[str, Any]:
    """文件 SHA-256 + 字节数（manifest provenance；不写绝对路径）。"""
    data = Path(path).read_bytes()
    return {
        "path": Path(path).name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
    }


def _question_count(path: str | Path) -> int:
    """题库文件条目数：JSON 数组或 questions/items/data 包装对象。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in ("questions", "items", "data"):
            if isinstance(data.get(key), list):
                return len(data[key])
    raise ValueError(f"questions file has no question list: {path}")


def build_manifest(
    *,
    topics_path: str | Path,
    deps_path: str | Path,
    version: str,
    topic_count: int,
    edge_count: int,
    source_commit: str | None = None,
    questions_path: str | Path | None = None,
) -> dict[str, Any]:
    """导入 manifest（spec §6.3.1）：commit、文件哈希、计数、来源与许可。

    不含导入时间等易变字段，便于 diff/审计。题库为可选输入：只记录条数，
    不把题库原文写进仓库。
    """
    counts: dict[str, int] = {"topics": int(topic_count), "edges": int(edge_count)}
    if questions_path is not None:
        counts["questions"] = _question_count(questions_path)
    return {
        "source": SOURCE,
        "license": LICENSE,
        "attribution": ATTRIBUTION_URL,
        "version": version,
        "source_commit": str(source_commit) if source_commit else None,
        "files": {
            "topics": _file_digest(topics_path),
            "dependencies": _file_digest(deps_path),
        },
        "counts": counts,
    }


def _select_math_topics(raw_topics: Iterable[Any]) -> tuple[list[dict], int]:
    """返回 (数学节点, 被跳过的非数学节点数)。"""
    math_topics: list[dict] = []
    skipped = 0
    for entry in raw_topics:
        if not isinstance(entry, dict):
            raise ValueError("topic entries must be JSON objects")
        code = entry.get("id")
        if isinstance(code, str) and code.startswith(MATH_PREFIX):
            math_topics.append(entry)
        else:
            skipped += 1
    return math_topics, skipped


def _reject_duplicate_codes(math_topics: Iterable[dict]) -> None:
    seen: set[str] = set()
    for topic in math_topics:
        code = topic["id"]
        if code in seen:
            raise ValueError(f"duplicate topic code: {code}")
        seen.add(code)


def _select_edges(
    raw_dependencies: Iterable[Any], imported_ids: set[str]
) -> list[dict]:
    """只保留两侧端点都已导入的边；同一 (topic, prereq) 去重。"""
    selected: dict[tuple[str, str], dict] = {}
    for entry in raw_dependencies:
        if not isinstance(entry, dict):
            raise ValueError("dependency entries must be JSON objects")
        topic_id = entry.get("topicId")
        prereq_id = entry.get("prerequisiteId")
        if not isinstance(topic_id, str) or not isinstance(prereq_id, str):
            raise ValueError(
                "dependency entries require string topicId / prerequisiteId"
            )
        if topic_id not in imported_ids or prereq_id not in imported_ids:
            continue
        selected.setdefault((topic_id, prereq_id), entry)
    return list(selected.values())


def _assert_dag(nodes: set[str], edges: Iterable[dict]) -> None:
    """三色 DFS 校验先修图无环；发现环立即抛 ValueError（含环路径）。"""
    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    for edge in edges:
        adjacency.setdefault(edge["topicId"], []).append(edge["prerequisiteId"])

    white, gray, black = 0, 1, 2
    color = {node: white for node in nodes}

    for start in sorted(nodes):
        if color[start] != white:
            continue
        color[start] = gray
        path = [start]
        stack: list[tuple[str, Iterable[str]]] = [
            (start, iter(adjacency.get(start, ())))
        ]
        while stack:
            node, children = stack[-1]
            advanced = False
            for child in children:
                state = color.get(child, white)
                if state == gray:
                    cycle = path[path.index(child) :] + [child]
                    raise ValueError(
                        "prerequisite cycle detected: " + " -> ".join(cycle)
                    )
                if state == white:
                    color[child] = gray
                    path.append(child)
                    stack.append((child, iter(adjacency.get(child, ()))))
                    advanced = True
                    break
            if not advanced:
                color[node] = black
                path.pop()
                stack.pop()


def _prepare(
    raw_topics: list[dict],
    raw_dependencies: list[dict],
    *,
    known_ids: Iterable[str] = (),
    known_edges: Iterable[tuple[str, str]] = (),
) -> tuple[list[dict], int, list[dict]]:
    math_topics, skipped = _select_math_topics(raw_topics)
    _reject_duplicate_codes(math_topics)
    imported_ids = set(known_ids) | {topic["id"] for topic in math_topics}
    edges = _select_edges(raw_dependencies, imported_ids)

    existing_pairs = list(known_edges)
    validation_edges = list(edges) + [
        {"topicId": topic_id, "prerequisiteId": prereq_id}
        for topic_id, prereq_id in existing_pairs
    ]
    validation_nodes = imported_ids | {topic_id for topic_id, _ in existing_pairs}
    validation_nodes |= {prereq_id for _, prereq_id in existing_pairs}
    _assert_dag(validation_nodes, validation_edges)
    return math_topics, skipped, edges


# --------------------------------------------------------------------------- #
# 映射与 embedding
# --------------------------------------------------------------------------- #


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


# 高中数学常用同义词（spec §5.1：上游没有 aliases，人工补充常用同义词）。
# key = 名称里出现的表面词；value = 一并加入该 topic 检索别名的同义表达。
# 没有安全同义表达的条目保留空元组：只作为词表覆盖记录，不向 aliases 注入噪声。
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "均值": ("数学期望", "期望"),
    "数学期望": ("均值", "期望"),
    "期望": ("数学期望", "均值"),
    "分布列": ("概率分布列",),
    "概率分布列": ("分布列",),
    "二项分布": ("伯努利分布",),
    "超几何分布": (),
    "方差": (),
    "椭圆": (),
    "离心率": (),
    "导数": ("导函数",),
    "导函数": ("导数",),
    "单调性": (),
    "奇偶性": (),
    "向量": ("矢量",),
    "数列": (),
    "概率": (),
    "统计": (),
}

_ALIAS_SPLIT_RE = re.compile(r"的|与|和|、")
_CHAPTER_TITLE_RE = re.compile(r"(\d+(?:\.\d+)*)[\s、.．:：\-]+([^\d\s].*)$")


def _raw_aliases(raw: dict) -> list[str]:
    """上游 / 人工写入的 aliases 字段（上游当前为空）。"""
    value = raw.get("aliases") or []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [str(alias).strip() for alias in value if str(alias).strip()]


def _dedupe_aliases(aliases: Iterable[Any], name: str) -> list[str]:
    """去掉空白、与正式名称相同、以及重复的别名（保持首次出现顺序）。"""
    out: list[str] = []
    seen: set[str] = set()
    full_name = str(name or "").strip()
    for alias in aliases:
        text = str(alias or "").strip()
        if not text or text == full_name or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def _name_tails(name: str) -> list[str]:
    """名称按 `的/与/和/、` 切开后，取 `的` 之后的有意义尾词。

    `离散型随机变量的均值` → `均值`；`二项分布的均值与方差` → `均值`/`方差`。
    第一个片段是限定语（离散型随机变量），不作为别名。
    """
    parts = [part.strip() for part in _ALIAS_SPLIT_RE.split(str(name or ""))]
    return [part for part in parts[1:] if len(part) >= 2]


def _chapter_section_title(chapter: Any) -> str | None:
    """`选必一 … 3.1.1 椭圆及其标准方程` → `椭圆及其标准方程`。"""
    text = str(chapter or "").strip()
    if not text:
        return None
    match = _CHAPTER_TITLE_RE.search(text)
    if not match:
        return None
    title = match.group(2).strip()
    return title if len(title) >= 2 else None


def _derive_aliases(raw: dict) -> list[str]:
    """从 name / chapter / 人工同义词表派生检索别名（spec §5.1）。"""
    name = str(raw.get("name") or "").strip()
    aliases: list[str] = []
    aliases.extend(_name_tails(name))
    title = _chapter_section_title(raw.get("chapter"))
    if title:
        aliases.append(title)
    for surface, extras in _SYNONYMS.items():
        if surface and surface in name:
            aliases.extend(extras)
    return _dedupe_aliases(aliases, name)


def _aliases(raw: dict) -> list[str]:
    """完整别名 = 上游/人工 aliases ∪ 派生别名（去重、去名称本身）。"""
    return _dedupe_aliases(
        [*_raw_aliases(raw), *_derive_aliases(raw)], str(raw.get("name") or "")
    )


def _meta(raw: dict) -> dict:
    keys = ("external", "standards", "diagnostic_question", "root_reason")
    return {key: raw[key] for key in keys if key in raw}


def _embedding_text(raw: dict, aliases: list[str] | None = None) -> str:
    parts = [
        raw.get("name"),
        " ".join(_aliases(raw) if aliases is None else aliases),
        raw.get("description"),
        raw.get("chapter"),
    ]
    return "\n".join(str(part).strip() for part in parts if part and str(part).strip())


async def _embed_topic_texts(
    math_topics: list[dict],
    embed_fn: EmbedFn | None,
    aliases_by_code: dict[str, list[str]] | None = None,
) -> list[list[float] | None]:
    """按 32 条/批生成 embedding；单批失败保留 NULL（检索走 trgm fallback）。

    embedding 文本与入库 aliases 使用同一份派生别名，避免“别名可检索但向量里
    没有”的不一致。
    """
    vectors: list[list[float] | None] = [None] * len(math_topics)
    if not math_topics:
        return vectors

    if embed_fn is None:
        from app.providers.embedding import EmbeddingProvider

        embed_fn = EmbeddingProvider().embed

    alias_map = aliases_by_code or {}
    for start in range(0, len(math_topics), EMBED_BATCH):
        batch = math_topics[start : start + EMBED_BATCH]
        texts = [
            _embedding_text(topic, alias_map.get(str(topic.get("id") or "")))
            for topic in batch
        ]
        try:
            result = embed_fn(texts)
            if inspect.isawaitable(result):
                result = await result
            if result is None or len(result) != len(texts):
                raise ValueError(
                    f"embedding returned {0 if result is None else len(result)} "
                    f"vectors for {len(texts)} texts"
                )
            vectors[start : start + len(batch)] = list(result)
        except Exception as exc:  # noqa: BLE001 - 保留 NULL，不阻断 taxonomy 导入
            logger.warning(
                "embedding batch failed (topics %s..%s): %s",
                start,
                start + len(batch) - 1,
                exc,
            )
    return vectors


def _set_if_changed(topic: CurriculumTopic, field: str, value: Any) -> None:
    """只在值变化时赋值，保证相同数据的重复导入不产生无意义 UPDATE。"""
    if getattr(topic, field) != value:
        setattr(topic, field, value)


def _apply_topic_fields(
    topic: CurriculumTopic,
    raw: dict,
    version: str,
    *,
    aliases: list[str] | None = None,
) -> None:
    """刷新上游可变字段；aliases 由调用方给出“人工 ∪ 派生”的合并结果。"""
    code = raw["id"]
    if aliases is not None:
        _set_if_changed(topic, "aliases", aliases)
    _set_if_changed(topic, "name", _optional_text(raw.get("name")) or code)
    _set_if_changed(topic, "domain", _optional_text(raw.get("domain")))
    _set_if_changed(topic, "grade", _optional_text(raw.get("grade")))
    _set_if_changed(topic, "semester", _optional_text(raw.get("semester")))
    _set_if_changed(topic, "chapter", _optional_text(raw.get("chapter")))
    _set_if_changed(topic, "topic_type", _optional_text(raw.get("type")))
    _set_if_changed(topic, "description", _optional_text(raw.get("description")))
    _set_if_changed(topic, "mastery_criteria", raw.get("mastery_criteria") or [])
    _set_if_changed(topic, "source", SOURCE)
    _set_if_changed(topic, "source_version", version)
    _set_if_changed(topic, "license", LICENSE)
    _set_if_changed(topic, "meta_", _meta(raw))


def _to_topic(raw: dict, version: str, embedding: list[float] | None) -> CurriculumTopic:
    topic = CurriculumTopic(
        code=raw["id"],
        aliases=_aliases(raw),
        embedding=embedding,
    )
    _apply_topic_fields(topic, raw, version)
    return topic


def _to_prerequisite(raw: dict) -> CurriculumPrerequisite:
    return CurriculumPrerequisite(
        topic_code=raw["topicId"],
        prereq_code=raw["prerequisiteId"],
        strength=_optional_text(raw.get("strength")),
        reason=_optional_text(raw.get("reason")),
        status="approved",
        source=SOURCE,
    )


# --------------------------------------------------------------------------- #
# 导入
# --------------------------------------------------------------------------- #


async def _existing_topics(db) -> dict[str, CurriculumTopic]:
    rows = await db.execute(select(CurriculumTopic))
    return {
        topic.code: topic
        for topic in rows.scalars().all()
        if topic.code and topic.code.startswith(MATH_PREFIX)
    }


async def _existing_edge_pairs(db) -> set[tuple[str, str]]:
    rows = await db.execute(
        select(CurriculumPrerequisite.topic_code, CurriculumPrerequisite.prereq_code)
    )
    return {(topic_code, prereq_code) for topic_code, prereq_code in rows.all()}


async def import_taxonomy(
    db,
    *,
    topics_path: str,
    deps_path: str,
    version: str,
    embed_fn: EmbedFn | None = None,
    force: bool = False,
    source_commit: str | None = None,
    questions_path: str | None = None,
) -> ImportReport:
    """幂等导入 cn-math-taxonomy；调用方负责 commit。

    已存在的 topic 更新上游可变字段；embedding 仅在缺失或 ``force=True`` 时重建。
    """
    raw_topics = _load_array(topics_path, "topics")
    raw_dependencies = _load_array(deps_path, "dependencies")

    existing_topics = await _existing_topics(db)
    existing_edges = await _existing_edge_pairs(db)
    math_topics, skipped, edges = _prepare(
        raw_topics,
        raw_dependencies,
        known_ids=existing_topics,
        known_edges=existing_edges,
    )
    manifest = build_manifest(
        topics_path=topics_path,
        deps_path=deps_path,
        version=version,
        topic_count=len(math_topics),
        edge_count=len(edges),
        source_commit=source_commit,
        questions_path=questions_path,
    )

    new_topics = [topic for topic in math_topics if topic["id"] not in existing_topics]
    stale_topics = [
        topic
        for topic in math_topics
        if topic["id"] in existing_topics
        and (force or existing_topics[topic["id"]].embedding is None)
    ]
    aliases_by_code = {topic["id"]: _aliases(topic) for topic in math_topics}
    embed_targets = new_topics + stale_topics
    vectors = await _embed_topic_texts(embed_targets, embed_fn, aliases_by_code)
    vector_by_code = {
        topic["id"]: vector for topic, vector in zip(embed_targets, vectors)
    }

    for topic in math_topics:
        code = topic["id"]
        vector = vector_by_code.get(code)
        if code in existing_topics:
            existing_topic = existing_topics[code]
            # 人工别名永远保留；派生别名只做并集，且不重复。
            merged_aliases = _dedupe_aliases(
                [*(existing_topic.aliases or []), *aliases_by_code[code]],
                str(topic.get("name") or ""),
            )
            _apply_topic_fields(
                existing_topic, topic, version, aliases=merged_aliases
            )
            if vector is not None:
                existing_topic.embedding = vector
        else:
            db.add(_to_topic(topic, version, vector))

    new_edges = [
        edge
        for edge in edges
        if (edge["topicId"], edge["prerequisiteId"]) not in existing_edges
    ]
    for edge in new_edges:
        db.add(_to_prerequisite(edge))

    return ImportReport(
        topics=len(new_topics),
        edges=len(new_edges),
        skipped=skipped,
        version=version,
        license=LICENSE,
        manifest=manifest,
    )


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


async def _no_embed(texts: list[str]) -> list[None]:
    return [None for _ in texts]


async def _run_import(
    topics_path: str,
    deps_path: str,
    version: str,
    embed_fn: EmbedFn | None,
    force: bool,
    source_commit: str | None = None,
    questions_path: str | None = None,
) -> ImportReport:
    from app.models.database import async_session_factory, init_db

    await init_db()
    async with async_session_factory() as db:
        report = await import_taxonomy(
            db,
            topics_path=topics_path,
            deps_path=deps_path,
            version=version,
            embed_fn=embed_fn,
            force=force,
            source_commit=source_commit,
            questions_path=questions_path,
        )
        await db.commit()
    return report


def _dry_run(
    topics_path: str,
    deps_path: str,
    version: str,
    source_commit: str | None = None,
    questions_path: str | None = None,
) -> ImportReport:
    raw_topics = _load_array(topics_path, "topics")
    raw_dependencies = _load_array(deps_path, "dependencies")
    math_topics, skipped, edges = _prepare(raw_topics, raw_dependencies)
    manifest = build_manifest(
        topics_path=topics_path,
        deps_path=deps_path,
        version=version,
        topic_count=len(math_topics),
        edge_count=len(edges),
        source_commit=source_commit,
        questions_path=questions_path,
    )
    return ImportReport(
        topics=len(math_topics),
        edges=len(edges),
        skipped=skipped,
        version=version,
        license=LICENSE,
        manifest=manifest,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import cn-math-taxonomy (CC BY-NC 4.0) into curriculum tables"
    )
    parser.add_argument("--topics", required=True, help="path to topics.json")
    parser.add_argument(
        "--dependencies", required=True, help="path to dependencies.json"
    )
    parser.add_argument("--version", required=True, help="taxonomy source version")
    parser.add_argument(
        "--dry-run", action="store_true", help="validate only; do not touch the DB"
    )
    parser.add_argument(
        "--no-embed", action="store_true", help="skip embedding; store NULL vectors"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="re-embed existing topics even when their embedding is present",
    )
    parser.add_argument(
        "--manifest",
        help="write import manifest JSON (source hashes/counts/license) to this path",
    )
    parser.add_argument(
        "--source-commit",
        help="pinned upstream commit SHA recorded in the manifest",
    )
    parser.add_argument(
        "--questions",
        help="optional questions.json path; only its count is recorded in the manifest",
    )
    args = parser.parse_args(argv)

    try:
        if args.dry_run:
            report = _dry_run(
                args.topics,
                args.dependencies,
                args.version,
                source_commit=args.source_commit,
                questions_path=args.questions,
            )
        else:
            embed_fn = _no_embed if args.no_embed else None
            report = asyncio.run(
                _run_import(
                    args.topics,
                    args.dependencies,
                    args.version,
                    embed_fn,
                    args.force,
                    source_commit=args.source_commit,
                    questions_path=args.questions,
                )
            )
        if args.manifest:
            manifest_path = Path(args.manifest)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(
                json.dumps(report.manifest or {}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return 1

    print(json.dumps(asdict(report), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
