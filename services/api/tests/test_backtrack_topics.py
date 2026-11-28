"""回溯的课程概念层接入（kb-problem-linking Task 7）。

覆盖：
- 注入的 topic（``cnm_*``）作为强候选进入 ``_candidate_targets``，名称取自
  ``CurriculumTopic`` 而不是代码；
- ``cnm_*`` 的知识点引用只来自 approved ``chunk_topic_links`` + 教材切片；
- ``curriculum_prereq_paths`` 只沿 approved 先修边走，只保留有 approved 教材
  链接的可教学节点，返回连贯路径（与 ``kp_graph.prereq_paths`` 同形）；
- ``build_backtrack_plan`` 对 ``cnm_*`` 候选走课标先修 DAG，无引用的层被丢弃；
- 全程无引用时 ``build_backtrack`` 返回 None（没有出处就不下发讲解）；
- ``guided_v4.knowledge.build_backtrack`` 把 ``topic_codes`` 透传给 builder。

不连数据库、不调用外部 API：内存 FakeDB + 假 chat。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services.curriculum_topics import curriculum_prereq_paths
from app.skills.socratic_solver.backtrack import (
    _candidate_targets,
    _citations_for_kp,
    _citations_for_topic,
    build_backtrack_plan,
    topic_name_map,
)
from app.skills.socratic_solver.guided_v4.knowledge import build_backtrack


class _FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = list(rows)

    def all(self) -> list:
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        if not self._rows:
            return None
        first = self._rows[0]
        return first[0] if isinstance(first, tuple) else first


def _tables(stmt) -> set[str]:
    names: set[str] = set()

    def walk(entity) -> None:
        name = getattr(entity, "name", None)
        if name:
            names.add(name)
            return
        for key in ("left", "right"):
            child = getattr(entity, key, None)
            if child is not None:
                walk(child)

    for item in stmt.get_final_froms():
        walk(item)
    return names


def _param_topic_code(stmt) -> str | None:
    """从编译参数里取 ``cnm_*`` 主题码（引用查询的 where 参数）。"""
    try:
        params = stmt.compile().params
    except Exception:  # noqa: BLE001
        return None
    for value in params.values():
        if isinstance(value, str) and value.startswith("cnm_"):
            return value
    return None


class _NoopSavepoint:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


def _citation_chunk(entry: tuple) -> SimpleNamespace:
    """`(chunk_id, content[, chunk_index[, section]])` → 假 Chunk。"""
    chunk_id, content = entry[0], entry[1]
    chunk_index = entry[2] if len(entry) > 2 else 0
    section = entry[3] if len(entry) > 3 else ""
    return SimpleNamespace(
        id=chunk_id,
        content=content,
        chunk_index=chunk_index,
        meta={"section": section} if section else {},
    )


class FakeDB:
    """按查询涉及的表返回内存数据，模拟 tiny curriculum / knowledge 库。"""

    def __init__(
        self,
        *,
        topics: list[tuple[str, str]] | None = None,
        prereqs: list[tuple[str, str, str, str]] | None = None,
        material: set[str] | None = None,
        citations: dict[str, list[tuple]] | None = None,
        kp_names: list[tuple[str, str]] | None = None,
    ) -> None:
        self.topics = list(topics or [])
        self.prereqs = list(prereqs or [])
        self.material = set(material or set())
        self.citations = dict(citations or {})
        self.kp_names = list(kp_names or [])

    def begin_nested(self):
        return _NoopSavepoint()

    async def execute(self, stmt):
        tables = _tables(stmt)
        if "chunk_topic_links" in tables and "chunks" in tables:
            topic_code = _param_topic_code(stmt)
            rows = [
                (
                    _citation_chunk(entry),
                    "数学选择性必修第三册（人教A版2019）",
                )
                for entry in self.citations.get(topic_code or "", [])
            ]
            return _FakeResult(rows)
        if tables == {"curriculum_topics"}:
            return _FakeResult(self.topics)
        if tables == {"curriculum_prerequisites"}:
            return _FakeResult(self.prereqs)
        if tables == {"chunk_topic_links"}:
            return _FakeResult([(code,) for code in sorted(self.material)])
        if tables == {"knowledge_points"}:
            # 只回答全表 code/name 查询；带 where 的精确/ilike 查询返回空。
            if stmt.whereclause is None:
                return _FakeResult(self.kp_names)
            return _FakeResult([])
        if tables == {"chunks", "knowledge_docs"}:
            return _FakeResult([])
        return _FakeResult([])


def _fake_chat_for(codes: list[str]):
    async def fake_chat(messages, **kwargs):
        return json.dumps(
            {
                "title": "补前置",
                "subtitle": "先接上这一步的前置关系",
                "estimated_minutes": 2,
                "layers": [
                    {
                        "kp_code": code,
                        "title": "教材定义",
                        "body_md": "用教材切片讲清这一层。",
                        "citations_used": [1],
                    }
                    for code in codes
                ],
                "return_hint": "回原题再推一遍。",
            },
            ensure_ascii=False,
        )

    return fake_chat


# --------------------------------------------------------------------------- #
# 候选与引用
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_candidate_targets_prioritizes_tagged_topic():
    db = FakeDB(topics=[("cnm_h252", "离散型随机变量的均值")])

    cands, priority = await _candidate_targets(
        db=db,
        rag=None,
        step={"assertion": "求期望"},
        judge={"error_move": ""},
        question="E(X)",
        topic_codes=["cnm_h252"],
    )

    assert cands[0][0] == "cnm_h252"
    assert "cnm_h252" in priority


@pytest.mark.asyncio
async def test_candidate_targets_names_come_from_curriculum_topic():
    db = FakeDB(topics=[("cnm_h252", "离散型随机变量的均值")])

    cands, _ = await _candidate_targets(
        db=db,
        rag=None,
        step={"assertion": ""},
        judge={},
        question="E(X)",
        topic_codes=["cnm_h252"],
    )

    assert cands[0] == ("cnm_h252", "离散型随机变量的均值")


@pytest.mark.asyncio
async def test_external_topic_citations_come_from_chunk_topic_links():
    db = FakeDB(citations={"cnm_h252": [("chunk-1", "离散型随机变量的均值是 ……")]})

    cites = await _citations_for_kp(
        db=db, rag=None, kp_code="cnm_h252", kp_name="离散型随机变量的均值"
    )

    assert cites[0]["chunk_id"] == "chunk-1"
    assert "均值" in cites[0]["quote"]
    assert cites[0]["kp_codes"] == ["cnm_h252"]


@pytest.mark.asyncio
async def test_topic_citation_prefers_topical_chunk_over_sibling_section():
    """F1：section 级链接可跨小节；引用必须先按主题词过滤，不能按 chunk_index 抓兄弟节。"""
    db = FakeDB(
        topics=[("cnm_h035", "函数的奇偶性")],
        citations={
            "cnm_h035": [
                (11, "3.2.1 单调性：函数值随自变量的增大而增大。", 1, "3.2.1 单调性"),
                (12, "3.2 函数的基本性质：研究函数值域与最值。", 2, "3.2 函数的基本性质"),
                (13, "3.2.3 函数的奇偶性：f(-x)=f(x) 为偶函数。", 7, "3.2.3 函数的奇偶性"),
            ]
        },
    )

    cites = await _citations_for_topic(db=db, topic_code="cnm_h035", limit=1)

    assert len(cites) == 1
    assert cites[0]["chunk_id"] == "13"
    assert "奇偶性" in cites[0]["quote"]


@pytest.mark.asyncio
async def test_topic_citation_falls_back_to_chunk_index_when_no_chunk_scores():
    """没有任何切片命中主题词时，仍返回确定性的 chunk_index 顺序引用。"""
    db = FakeDB(
        topics=[("cnm_h035", "函数的奇偶性")],
        citations={
            "cnm_h035": [
                (21, "本章复习要点。", 1, "复习"),
                (22, "例题讲解：求最值的方法。", 2, "例题"),
            ]
        },
    )

    first = await _citations_for_topic(db=db, topic_code="cnm_h035", limit=1)
    second = await _citations_for_topic(db=db, topic_code="cnm_h035", limit=1)

    assert first == second
    assert first[0]["chunk_id"] == "21"



# --------------------------------------------------------------------------- #
# F6：topic 层读取不能毒化请求事务
# --------------------------------------------------------------------------- #


class _PoisonSavepoint:
    """真实 PostgreSQL SAVEPOINT 语义：只回滚 savepoint 内的 aborted 标记。"""

    def __init__(self, db: "PoisonDB") -> None:
        self.db = db

    async def __aenter__(self):
        self._aborted = self.db.aborted
        self.db.savepoints += 1
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            self.db.aborted = self._aborted
        return False


class PoisonDB:
    """第一次 SELECT 触发语句错误并中止事务；savepoint 之外无法恢复。"""

    def __init__(self) -> None:
        from sqlalchemy.exc import DBAPIError

        self._error = DBAPIError("SELECT", {}, Exception("current transaction is aborted"))
        self.aborted = False
        self.savepoints = 0
        self.commits = 0
        self.rolled_back = 0
        self.executes = 0

    def begin_nested(self):
        return _PoisonSavepoint(self)

    async def execute(self, stmt, params=None):
        self.executes += 1
        if self.aborted:
            raise self._error
        if self.executes == 1:
            self.aborted = True
            raise self._error
        return _FakeResult([])

    async def commit(self) -> None:
        if self.aborted:
            self.rolled_back += 1
            return
        self.commits += 1


@pytest.mark.asyncio
async def test_citations_for_topic_survives_poisoned_statement():
    db = PoisonDB()

    cites = await _citations_for_topic(db=db, topic_code="cnm_h035", limit=1)

    assert cites == []
    assert db.savepoints >= 1
    await db.commit()
    assert db.aborted is False
    assert db.commits == 1
    assert db.rolled_back == 0


@pytest.mark.asyncio
async def test_curriculum_prereq_paths_survives_poisoned_statement():
    db = PoisonDB()

    paths = await curriculum_prereq_paths(db, "cnm_a")

    assert paths == []
    assert db.savepoints >= 1
    await db.commit()
    assert db.aborted is False and db.commits == 1


@pytest.mark.asyncio
async def test_topic_name_map_survives_poisoned_statement():
    db = PoisonDB()

    names = await topic_name_map(db, ["cnm_h035"])

    assert names == {}
    await db.commit()
    assert db.aborted is False and db.commits == 1


# --------------------------------------------------------------------------- #
# 课标先修路径
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_curriculum_prereq_paths_keep_only_teachable_nodes_and_connectivity():
    db = FakeDB(
        topics=[
            ("cnm_a", "随机变量"),
            ("cnm_b", "离散型随机变量"),
            ("cnm_c", "分布列"),
            ("cnm_d", "无教材节点"),
        ],
        prereqs=[
            ("cnm_a", "cnm_b", "hard", "课标先修"),
            ("cnm_b", "cnm_c", "soft", "课标先修"),
            ("cnm_b", "cnm_d", "hard", "课标先修"),
        ],
        material={"cnm_b", "cnm_c"},
    )

    paths = await curriculum_prereq_paths(db, "cnm_a")

    assert [item["kp_code"] for item in paths[0]] == ["cnm_b", "cnm_c"]
    assert [item["confidence"] for item in paths[0]] == [1.0, 0.6]
    assert [item["kp_name"] for item in paths[0]] == ["离散型随机变量", "分布列"]
    assert set(paths[0][0]) >= {
        "depth",
        "kp_code",
        "kp_name",
        "confidence",
        "evidence",
        "via",
    }
    # 路径逐跳相连（via 是上一跳 / 起点），且无教材链接的节点永不出现在路径里。
    assert paths[0][0]["via"] == "cnm_a"
    assert paths[0][1]["via"] == "cnm_b"
    assert all(item["kp_code"] != "cnm_d" for path in paths for item in path)


# --------------------------------------------------------------------------- #
# build_backtrack_plan 的 cnm_ 分支
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_topic_layer_without_chunk_is_dropped():
    db = FakeDB(
        topics=[
            ("cnm_a", "离散型随机变量的均值"),
            ("cnm_b", "离散型随机变量"),
            ("cnm_c", "样本空间"),
        ],
        prereqs=[
            ("cnm_a", "cnm_b", "hard", "课标先修"),
            ("cnm_b", "cnm_c", "soft", "课标先修"),
        ],
        material={"cnm_b", "cnm_c"},
        # cnm_c 只有 approved 链接但不在教材文档里（source_type != textbook），
        # 因此没有可引用切片。
        citations={"cnm_b": [("chunk-1", "离散型随机变量取值可以一一列出。")]},
    )

    plan = await build_backtrack_plan(
        chat_fn=_fake_chat_for(["cnm_b", "cnm_c"]),
        db=db,
        rag=None,
        question="E(X)",
        step={"assertion": "求期望", "kp_code": ""},
        judge={"error_move": ""},
        topic_codes=["cnm_a"],
    )

    assert plan is not None
    assert plan["target"]["kp_code"] == "cnm_a"
    assert [layer["kp_code"] for layer in plan["layers"]] == ["cnm_b"]
    assert all(layer["citations"] for layer in plan["layers"])


@pytest.mark.asyncio
async def test_no_citations_returns_none_or_degraded():
    db = FakeDB(
        topics=[("cnm_a", "离散型随机变量的均值"), ("cnm_b", "离散型随机变量")],
        prereqs=[("cnm_a", "cnm_b", "hard", "课标先修")],
        material={"cnm_b"},
        citations={},
    )

    card = await build_backtrack(
        db,
        "求 E(X)",
        "求期望",
        "怎么做",
        kp_code=None,
        builder=None,
        rag=None,
        chat_fn=_fake_chat_for(["cnm_b"]),
        topic_codes=["cnm_a"],
    )

    assert card is None


# --------------------------------------------------------------------------- #
# guided_v4 透传
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_build_backtrack_passes_topic_codes_to_builder():
    seen: dict = {}

    async def fake_builder(**kwargs):
        seen.update(kwargs)
        return {
            "title": "补前置",
            "target": {"kp_code": "cnm_a", "kp_name": "离散型随机变量的均值"},
            "layers": [
                {
                    "kp_code": "cnm_b",
                    "kp_name": "离散型随机变量",
                    "body_md": "教材定义。",
                    "citations": [
                        {"chunk_id": "chunk-1", "doc_title": "教材", "quote": "取值可列"}
                    ],
                },
                {
                    "kp_code": "cnm_c",
                    "kp_name": "样本空间",
                    "body_md": "教材定义。",
                    "citations": [
                        {"chunk_id": "chunk-2", "doc_title": "教材", "quote": "样本空间"}
                    ],
                },
            ],
            "kg_path": [
                {"kp_code": "cnm_b", "depth": 1, "confidence": 1.0},
                {"kp_code": "cnm_c", "depth": 2, "confidence": 0.6},
            ],
        }

    card = await build_backtrack(
        None,
        "求 E(X)",
        "求期望",
        "怎么做",
        kp_code="cnm_a",
        builder=fake_builder,
        topic_codes=["cnm_a", "cnm_h252"],
    )

    assert seen["topic_codes"] == ["cnm_a", "cnm_h252"]
    assert card is not None
    assert card["degraded"] is None
    assert [layer["kp_code"] for layer in card["layers"]] == ["cnm_b", "cnm_c"]


@pytest.mark.asyncio
async def test_engine_backtrack_card_passes_problem_topic_codes(monkeypatch):
    from app.config import settings as _settings
    from app.skills.socratic_solver.guided_v4 import engine

    monkeypatch.setattr(_settings, "curriculum_topic_linking", True)
    seen: dict = {}

    async def fake_build(*args, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setattr(engine, "build_backtrack", fake_build)
    st = {
        "problem": {
            "text": "求 E(X)",
            "topics": [{"code": "cnm_a", "confidence": 0.9}, {"code": "", "confidence": 0.9}],
        },
        "agenda": {"current_goal_id": None, "goals": []},
        "solution_belief": {"goals": []},
    }

    await engine._build_backtrack_card(
        SimpleNamespace(_material_chat=None), SimpleNamespace(db=object(), rag=None), st, "怎么做"
    )

    assert seen["topic_codes"] == ["cnm_a"]


@pytest.mark.asyncio
async def test_engine_backtrack_card_never_uses_low_confidence_topics(monkeypatch):
    """F4：0.2 置信度的 tag 不能硬推成回溯强候选（检索本身也不按 <0.6 过滤）。"""
    from app.skills.socratic_solver.guided_v4 import engine

    seen: dict = {}

    async def fake_build(*args, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setattr(engine, "build_backtrack", fake_build)
    st = {
        "problem": {"text": "求 E(X)", "topics": [{"code": "cnm_a", "confidence": 0.2}]},
        "agenda": {"current_goal_id": None, "goals": []},
        "solution_belief": {"goals": []},
    }

    await engine._build_backtrack_card(
        SimpleNamespace(_material_chat=None), SimpleNamespace(db=object(), rag=None), st, "怎么做"
    )

    assert seen["topic_codes"] is None


@pytest.mark.asyncio
async def test_engine_backtrack_card_ignores_topics_when_flag_off(monkeypatch):
    """Task 8：flag 关时旧 plan 残留 topics 也不得改变回溯行为。"""
    from app.config import settings as _settings
    from app.skills.socratic_solver.guided_v4 import engine

    monkeypatch.setattr(_settings, "curriculum_topic_linking", False)
    seen: dict = {}

    async def fake_build(*args, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setattr(engine, "build_backtrack", fake_build)
    st = {
        "problem": {"text": "求 E(X)", "topics": [{"code": "cnm_a"}]},
        "agenda": {"current_goal_id": None, "goals": []},
        "solution_belief": {"goals": []},
    }

    await engine._build_backtrack_card(
        SimpleNamespace(_material_chat=None), SimpleNamespace(db=object(), rag=None), st, "怎么做"
    )

    assert seen["topic_codes"] is None


@pytest.mark.asyncio
async def test_engine_backtrack_card_sends_none_without_topics(monkeypatch):
    from app.skills.socratic_solver.guided_v4 import engine

    seen: dict = {}

    async def fake_build(*args, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setattr(engine, "build_backtrack", fake_build)
    st = {
        "problem": {"text": "求 E(X)"},
        "agenda": {"current_goal_id": None, "goals": []},
        "solution_belief": {"goals": []},
    }

    await engine._build_backtrack_card(
        SimpleNamespace(_material_chat=None), SimpleNamespace(db=object(), rag=None), st, "怎么做"
    )

    assert seen["topic_codes"] is None
