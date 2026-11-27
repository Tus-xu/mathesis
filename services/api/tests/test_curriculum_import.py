"""cn-math-taxonomy 导入脚本测试（kb-problem-linking Task 2）。

覆盖：
- 只导入 `cnm_` 数学节点，跳过 `cne_` 等其它学科；
- 两侧端点都已导入（本次新增或库中已存在）的先修边才写入；
- license / source / source_version 元数据；
- 同一 FakeDB 连续导入两次不重复 add；
- 先修边成环时拒绝导入（三色 DFS）。

不下载外部数据、不调用 embedding API：fixture 为最小样本，embed 用本地假函数。
"""

import json
from pathlib import Path

import pytest

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "curriculum_sample.json"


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
    """记录 add() 的对象，并按查询表名返回库里已存在的 code / 边。

    `existing_codes` 模拟数据库中已有的 topic（例如前一次导入的 cnm_h250）；
    新增对象会同步进 existing_*，因此第二次导入看到的是完整现有状态。
    """

    def __init__(self, existing_codes: set[str] | None = None) -> None:
        self.added: list = []
        self.existing_topic_codes: set[str] = set(existing_codes or ())
        self.existing_edges: set[tuple[str, str]] = set()

    async def execute(self, stmt):
        tables = {table.name for table in stmt.get_final_froms()}
        if "curriculum_topics" in tables:
            return _FakeResult(sorted(self.existing_topic_codes))
        if "curriculum_prerequisites" in tables:
            return _FakeResult(sorted(self.existing_edges))
        raise AssertionError(f"unexpected select tables: {sorted(tables)}")

    def add(self, obj) -> None:
        self.added.append(obj)
        if hasattr(obj, "prereq_code"):
            self.existing_edges.add((obj.topic_code, obj.prereq_code))
        else:
            self.existing_topic_codes.add(obj.code)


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
    db = FakeDB(existing_codes={"cnm_h250"})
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
    db = FakeDB(existing_codes={"cnm_h250"})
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
    assert [getattr(o, "code", "") for o in db.added].count("cnm_h252") == 1
    assert len(db.added) == 2  # 一个 topic + 一条先修边，无重复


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
