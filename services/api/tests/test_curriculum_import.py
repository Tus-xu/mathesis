"""cn-math-taxonomy 导入脚本测试（kb-problem-linking Task 2）。

覆盖：
- 只导入 `cnm_` 数学节点，跳过 `cne_` 等其它学科；
- 两侧端点都已导入（本次新增或库中已存在）的先修边才写入；
- license / source / source_version 元数据；
- 同一 FakeDB 连续导入两次不重复 add，且第二次不调用 embedder；
- 已存在 topic 的字段刷新与 NULL embedding 修复；`--force` 才强制重嵌；
- 先修边成环时拒绝导入（三色 DFS），文件边 + 库中已有边一起校验。

不下载外部数据、不调用 embedding API：fixture 为最小样本，embed 用本地假函数。
"""

import json
from pathlib import Path

import pytest

from app.models.curriculum import CurriculumPrerequisite, CurriculumTopic

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "curriculum_sample.json"


def _make_topic(
    code: str,
    *,
    name: str | None = None,
    source_version: str = "old-v0",
    embedding: list[float] | None = None,
    **fields,
) -> CurriculumTopic:
    topic = CurriculumTopic(
        code=code,
        name=name or code,
        source="cn-math-taxonomy",
        source_version=source_version,
        license="CC-BY-NC-4.0",
        mastery_criteria=[],
        aliases=[],
        meta_={},
        embedding=embedding,
    )
    for key, value in fields.items():
        setattr(topic, key, value)
    return topic


class _FakeScalars:
    def __init__(self, rows: list) -> None:
        self._rows = list(rows)

    def all(self) -> list:
        return list(self._rows)


class _FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = list(rows)

    def scalars(self) -> _FakeScalars:
        return _FakeScalars(self._rows)

    def all(self) -> list:
        return list(self._rows)


class FakeDB:
    """记录 add() 的对象，并按查询表名 / 实体返回库中已有状态。

    `existing_topics` 模拟数据库中已有的 topic 模型对象（含旧字段和可能为 NULL
    的 embedding）；新增/更新的对象会同步回 existing_topics，第二次导入看到的是
    完整现有状态。
    """

    def __init__(self, existing_topics: dict[str, CurriculumTopic] | None = None) -> None:
        self.added: list = []
        self.existing_topics: dict[str, CurriculumTopic] = dict(existing_topics or {})
        self.existing_edges: set[tuple[str, str]] = set()

    async def execute(self, stmt):
        tables = {table.name for table in stmt.get_final_froms()}
        if "curriculum_topics" in tables:
            descriptions = stmt.column_descriptions
            if any(
                description.get("expr") is CurriculumTopic
                for description in descriptions
            ):
                return _FakeResult(list(self.existing_topics.values()))
            return _FakeResult(sorted(self.existing_topics))
        if "curriculum_prerequisites" in tables:
            return _FakeResult(sorted(self.existing_edges))
        raise AssertionError(f"unexpected select tables: {sorted(tables)}")

    def add(self, obj) -> None:
        self.added.append(obj)
        if isinstance(obj, CurriculumPrerequisite):
            self.existing_edges.add((obj.topic_code, obj.prereq_code))
        elif isinstance(obj, CurriculumTopic):
            self.existing_topics[obj.code] = obj
        else:
            raise AssertionError(f"unexpected ORM object: {type(obj)!r}")


class FakeEmbedder:
    """记录每批文本，返回可识别但不落库的 1024 维向量。"""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def __call__(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[0.01] * 1024 for _ in texts]


def _split_fixture(tmp_path: Path) -> tuple[Path, Path]:
    """把单文件 fixture 拆成脚本要求的 topics / dependencies 两个 JSON 数组。"""
    data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    topics_path = tmp_path / "topics.json"
    deps_path = tmp_path / "dependencies.json"
    topics_path.write_text(json.dumps(data["topics"], ensure_ascii=False), encoding="utf-8")
    deps_path.write_text(
        json.dumps(data["dependencies"], ensure_ascii=False), encoding="utf-8"
    )
    return topics_path, deps_path


def _write_arrays(tmp_path: Path, topics: list[dict], deps: list[dict]) -> tuple[Path, Path]:
    topics_path = tmp_path / "topics.json"
    deps_path = tmp_path / "dependencies.json"
    topics_path.write_text(json.dumps(topics, ensure_ascii=False), encoding="utf-8")
    deps_path.write_text(json.dumps(deps, ensure_ascii=False), encoding="utf-8")
    return topics_path, deps_path


async def test_imports_math_topics_and_edges_and_skips_other_subjects(tmp_path):
    from scripts.import_curriculum_taxonomy import import_taxonomy

    topics_path, deps_path = _split_fixture(tmp_path)
    # cnm_h250 已在前序导入中存在；cnm_h252 是本次新增，两者共同构成边端点。
    db = FakeDB(
        {"cnm_h250": _make_topic("cnm_h250", name="分布列", embedding=[0.0] * 1024)}
    )
    embed = FakeEmbedder()

    report = await import_taxonomy(
        db,
        topics_path=str(topics_path),
        deps_path=str(deps_path),
        version="test-v1",
        embed_fn=embed,
    )

    assert report.topics == 1
    assert report.skipped == 1  # cne_001
    assert report.edges == 1
    assert report.version == "test-v1"
    assert report.license == "CC-BY-NC-4.0"

    topic = next(o for o in db.added if getattr(o, "code", "") == "cnm_h252")
    assert topic.name == "离散型随机变量的均值"
    assert topic.grade == "14"
    assert topic.source == "cn-math-taxonomy"
    assert topic.source_version == "test-v1"
    assert topic.license == "CC-BY-NC-4.0"
    assert topic.topic_type == "procedural"
    assert len(topic.embedding) == 1024

    edge = next(o for o in db.added if getattr(o, "prereq_code", None) == "cnm_h250")
    assert edge.topic_code == "cnm_h252"
    assert edge.strength == "hard"
    assert edge.status == "approved"
    assert edge.source == "cn-math-taxonomy"

    assert not any(getattr(o, "code", "") == "cne_001" for o in db.added)
    assert "离散型随机变量的均值" in embed.calls[0][0]


async def test_second_run_is_idempotent(tmp_path):
    from scripts.import_curriculum_taxonomy import import_taxonomy

    topics_path, deps_path = _split_fixture(tmp_path)
    db = FakeDB(
        {"cnm_h250": _make_topic("cnm_h250", name="分布列", embedding=[0.0] * 1024)}
    )
    embed = FakeEmbedder()

    first = await import_taxonomy(
        db, topics_path=str(topics_path), deps_path=str(deps_path), version="test-v1",
        embed_fn=embed,
    )
    second = await import_taxonomy(
        db, topics_path=str(topics_path), deps_path=str(deps_path), version="test-v1",
        embed_fn=embed,
    )

    assert first.topics == 1
    assert second.topics == 0
    assert second.edges == 0
    assert len(embed.calls) == 1  # 第二次没有 NULL embedding，不再调用 embedder
    assert [getattr(o, "code", "") for o in db.added].count("cnm_h252") == 1
    assert len(db.added) == 2  # 一个 topic + 一条先修边，无重复


async def test_reimport_updates_stale_topic_and_repairs_embedding(tmp_path):
    from scripts.import_curriculum_taxonomy import import_taxonomy

    topics_path, deps_path = _split_fixture(tmp_path)
    stale = _make_topic(
        "cnm_h252",
        name="旧名称",
        source_version="old-v0",
        embedding=None,
        domain="旧领域",
        grade="1",
        semester="旧学期",
        chapter="旧章节",
        topic_type="conceptual",
        description="旧描述",
        mastery_criteria=["旧标准"],
        license="OLD-LICENSE",
        aliases=["人工别名"],
        meta_={"old": True},
    )
    db = FakeDB(
        {
            "cnm_h252": stale,
            "cnm_h250": _make_topic("cnm_h250", embedding=[0.0] * 1024),
        }
    )
    embed = FakeEmbedder()

    report = await import_taxonomy(
        db,
        topics_path=str(topics_path),
        deps_path=str(deps_path),
        version="test-v1",
        embed_fn=embed,
    )

    assert report.topics == 0  # 已存在，不重复插入
    assert stale.name == "离散型随机变量的均值"
    assert stale.domain == "统计与概率"
    assert stale.grade == "14"
    assert stale.semester == "春"
    assert stale.chapter == "选必三 第七章 随机变量及其分布 7.3"
    assert stale.topic_type == "procedural"
    assert stale.description.startswith("均值是")
    assert stale.mastery_criteria == ["能按分布列求均值", "能说明均值是加权平均"]
    assert stale.source == "cn-math-taxonomy"
    assert stale.source_version == "test-v1"
    assert stale.license == "CC-BY-NC-4.0"
    assert stale.meta_["external"] is False
    assert "standards" in stale.meta_
    assert stale.aliases == ["人工别名"]  # aliases 可能人工补充，不能被覆盖
    assert stale.embedding is not None and len(stale.embedding) == 1024
    assert len(embed.calls) == 1 and len(embed.calls[0]) == 1  # 只补缺失的 embedding

    # 第二次普通导入：字段已一致、embedding 已存在 → 不再调用 embedder。
    second = await import_taxonomy(
        db,
        topics_path=str(topics_path),
        deps_path=str(deps_path),
        version="test-v1",
        embed_fn=embed,
    )
    assert second.topics == 0
    assert second.edges == 0
    assert len(embed.calls) == 1


async def test_force_reembeds_existing_topics(tmp_path):
    from scripts.import_curriculum_taxonomy import import_taxonomy

    topics_path, deps_path = _split_fixture(tmp_path)
    existing = _make_topic(
        "cnm_h252",
        name="离散型随机变量的均值",
        source_version="test-v1",
        embedding=[0.5] * 1024,
    )
    db = FakeDB(
        {
            "cnm_h252": existing,
            "cnm_h250": _make_topic("cnm_h250", embedding=[0.0] * 1024),
        }
    )
    embed = FakeEmbedder()

    await import_taxonomy(
        db, topics_path=str(topics_path), deps_path=str(deps_path), version="test-v1",
        embed_fn=embed,
    )
    assert embed.calls == []  # 无 --force，不重嵌

    report = await import_taxonomy(
        db, topics_path=str(topics_path), deps_path=str(deps_path), version="test-v1",
        embed_fn=embed, force=True,
    )
    assert report.topics == 0
    assert len(embed.calls) == 1 and len(embed.calls[0]) == 1
    assert existing.embedding[0] == 0.01  # FakeEmbedder 的新向量


async def test_rejects_cyclic_prerequisites(tmp_path):
    from scripts.import_curriculum_taxonomy import import_taxonomy

    topics = [
        {"id": "cnm_a", "name": "A"},
        {"id": "cnm_b", "name": "B"},
    ]
    deps = [
        {"topicId": "cnm_a", "prerequisiteId": "cnm_b", "strength": "hard"},
        {"topicId": "cnm_b", "prerequisiteId": "cnm_a", "strength": "hard"},
    ]
    topics_path, deps_path = _write_arrays(tmp_path, topics, deps)

    with pytest.raises(ValueError, match="cycle"):
        await import_taxonomy(
            FakeDB(),
            topics_path=str(topics_path),
            deps_path=str(deps_path),
            version="test-v1",
            embed_fn=FakeEmbedder(),
        )


async def test_rejects_cycle_formed_with_existing_edges(tmp_path):
    from scripts.import_curriculum_taxonomy import import_taxonomy

    topics = [
        {"id": "cnm_a", "name": "A"},
        {"id": "cnm_b", "name": "B"},
    ]
    # 文件新增 B -> A；库中已有 A -> B，合起来成环，必须在写库前拒绝。
    deps = [{"topicId": "cnm_b", "prerequisiteId": "cnm_a", "strength": "hard"}]
    topics_path, deps_path = _write_arrays(tmp_path, topics, deps)

    db = FakeDB(
        {
            "cnm_a": _make_topic("cnm_a", embedding=[0.0] * 1024),
            "cnm_b": _make_topic("cnm_b", embedding=[0.0] * 1024),
        }
    )
    db.existing_edges.add(("cnm_a", "cnm_b"))

    with pytest.raises(ValueError, match="cycle"):
        await import_taxonomy(
            db,
            topics_path=str(topics_path),
            deps_path=str(deps_path),
            version="test-v1",
            embed_fn=FakeEmbedder(),
        )


async def test_drops_edges_with_unimported_endpoints(tmp_path):
    from scripts.import_curriculum_taxonomy import import_taxonomy

    topics = [{"id": "cnm_a", "name": "A"}]
    deps = [
        {"topicId": "cnm_a", "prerequisiteId": "cnm_missing", "strength": "soft"},
        {"topicId": "cne_001", "prerequisiteId": "cnm_a", "strength": "soft"},
    ]
    topics_path, deps_path = _write_arrays(tmp_path, topics, deps)
    db = FakeDB()

    report = await import_taxonomy(
        db,
        topics_path=str(topics_path),
        deps_path=str(deps_path),
        version="test-v1",
        embed_fn=FakeEmbedder(),
    )

    assert report.topics == 1
    assert report.edges == 0
    assert [o for o in db.added if hasattr(o, "prereq_code")] == []
