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
import inspect
import json
import logging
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


# --------------------------------------------------------------------------- #
# 读取与校验
# --------------------------------------------------------------------------- #


def _load_array(path: str | Path, label: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{label} must be a JSON array: {path}")
    return data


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


def _aliases(raw: dict) -> list[str]:
    value = raw.get("aliases") or []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [str(alias).strip() for alias in value if str(alias).strip()]


def _meta(raw: dict) -> dict:
    keys = ("external", "standards", "diagnostic_question", "root_reason")
    return {key: raw[key] for key in keys if key in raw}


def _embedding_text(raw: dict) -> str:
    parts = [
        raw.get("name"),
        " ".join(_aliases(raw)),
        raw.get("description"),
        raw.get("chapter"),
    ]
    return "\n".join(str(part).strip() for part in parts if part and str(part).strip())


async def _embed_topic_texts(
    math_topics: list[dict], embed_fn: EmbedFn | None
) -> list[list[float] | None]:
    """按 32 条/批生成 embedding；单批失败保留 NULL（检索走 trgm fallback）。"""
    vectors: list[list[float] | None] = [None] * len(math_topics)
    if not math_topics:
        return vectors

    if embed_fn is None:
        from app.providers.embedding import EmbeddingProvider

        embed_fn = EmbeddingProvider().embed

    for start in range(0, len(math_topics), EMBED_BATCH):
        batch = math_topics[start : start + EMBED_BATCH]
        texts = [_embedding_text(topic) for topic in batch]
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


def _apply_topic_fields(topic: CurriculumTopic, raw: dict, version: str) -> None:
    """刷新上游可变字段。aliases 不覆盖（可能有人工补充的同义词）。"""
    code = raw["id"]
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

    new_topics = [topic for topic in math_topics if topic["id"] not in existing_topics]
    stale_topics = [
        topic
        for topic in math_topics
        if topic["id"] in existing_topics
        and (force or existing_topics[topic["id"]].embedding is None)
    ]
    embed_targets = new_topics + stale_topics
    vectors = await _embed_topic_texts(embed_targets, embed_fn)
    vector_by_code = {
        topic["id"]: vector for topic, vector in zip(embed_targets, vectors)
    }

    for topic in math_topics:
        code = topic["id"]
        vector = vector_by_code.get(code)
        if code in existing_topics:
            existing_topic = existing_topics[code]
            _apply_topic_fields(existing_topic, topic, version)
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
        )
        await db.commit()
    return report


def _dry_run(topics_path: str, deps_path: str, version: str) -> ImportReport:
    raw_topics = _load_array(topics_path, "topics")
    raw_dependencies = _load_array(deps_path, "dependencies")
    math_topics, skipped, edges = _prepare(raw_topics, raw_dependencies)
    return ImportReport(
        topics=len(math_topics),
        edges=len(edges),
        skipped=skipped,
        version=version,
        license=LICENSE,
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
    args = parser.parse_args(argv)

    try:
        if args.dry_run:
            report = _dry_run(args.topics, args.dependencies, args.version)
        else:
            embed_fn = _no_embed if args.no_embed else None
            report = asyncio.run(
                _run_import(
                    args.topics,
                    args.dependencies,
                    args.version,
                    embed_fn,
                    args.force,
                )
            )
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return 1

    print(json.dumps(asdict(report), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
