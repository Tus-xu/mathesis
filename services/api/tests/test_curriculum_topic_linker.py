"""题目 → 课标概念 tagger 测试（kb-problem-linking Task 4）。

覆盖：
- `parse_tag_response`：未知 code 丢弃、坏 JSON 降级、置信度 clamp、空 topics 低置信；
- `problem_hash`：空白/大小写归一化后稳定；
- `merge_topic_tags`：只改 `g4_problem.topics/topic_queries`，保留其它键且不改入参；
- `tag_problem`：缓存优先、空候选不调 LLM、error/unknown-only 不写缓存、
  缓存按 taxonomy_version 隔离；
- `recall_candidates`：embedding / trgm 两路合并去重并 cap。

不连数据库、不调用外部 API：使用内存 FakeDB、假 chat 与假 embedder。
"""

import json
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.curriculum import CurriculumTopic, ProblemTopicTag
from app.services import curriculum_topic_linker as linker
from app.services.curriculum_topic_linker import (
    FEWSHOT_EXAMPLES,
    FEWSHOT_TOPIC_CODES,
    TopicTag,
    TopicTagResult,
    merge_topic_tags,
    parse_tag_response,
    problem_hash,
    recall_candidates,
    tag_problem,
)

CANDIDATES = [TopicTag("cnm_h252", "离散型随机变量的均值", 0.0, "")]
TWO_CANDIDATES = [
    TopicTag("cnm_h252", "离散型随机变量的均值", 0.0, ""),
    TopicTag("cnm_h253", "离散型随机变量的方差", 0.0, ""),
]


# --------------------------------------------------------------------------- #
# Fake DB
# --------------------------------------------------------------------------- #


class _FakeScalars:
    def __init__(self, rows: list) -> None:
        self._rows = list(rows)

    def all(self) -> list:
        return list(self._rows)


class _FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = list(rows)

    def all(self) -> list:
        return list(self._rows)

    def scalars(self) -> _FakeScalars:
        return _FakeScalars(self._rows)


class _FakeSavepoint:
    """模拟 AsyncSession.begin_nested()：异常时回滚（丢弃）本次 pending 行。"""

    def __init__(self, db: "FakeDB") -> None:
        self.db = db

    async def __aenter__(self) -> "_FakeSavepoint":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            self.db.pending.clear()
        return False


class FakeDB:
    """按 SELECT 目标表返回内存集合；recall 的两路查询用 selected label 区分。"""

    def __init__(
        self,
        *,
        topics: list | None = None,
        vector_rows: list | None = None,
        trgm_rows: list | None = None,
        cache_rows: list | None = None,
    ) -> None:
        self.topics = list(topics or [])
        self.vector_rows = list(vector_rows or [])
        self.trgm_rows = list(trgm_rows or [])
        self.cache_rows = list(cache_rows or [])
        self.added: list = []
        self.pending: list = []
        self.executed: list = []
        # 模拟并发写入方已抢先插入同一 (problem_hash, taxonomy_version)。
        self.flush_conflict = False

    async def execute(self, stmt):
        tables = {table.name for table in stmt.get_final_froms()}
        keys = set(stmt.selected_columns.keys())
        self.executed.append((sorted(tables), sorted(keys)))
        if "problem_topic_tags" in tables:
            return _FakeResult(self.cache_rows)
        if "curriculum_topics" in tables:
            if "distance" in keys:
                return _FakeResult(self.vector_rows)
            if "similarity" in keys:
                return _FakeResult(self.trgm_rows)
            return _FakeResult(self.topics)
        raise AssertionError(f"unexpected select tables: {sorted(tables)}")

    def add(self, obj) -> None:
        self.added.append(obj)
        self.pending.append(obj)

    def begin_nested(self) -> _FakeSavepoint:
        return _FakeSavepoint(self)

    async def flush(self) -> None:
        """模拟 caller commit/flush：唯一键冲突在这里抛 IntegrityError。"""
        for obj in list(self.pending):
            if isinstance(obj, ProblemTopicTag) and (
                self.flush_conflict
                or any(
                    row.problem_hash == obj.problem_hash
                    and row.taxonomy_version == obj.taxonomy_version
                    for row in self.cache_rows
                )
            ):
                raise IntegrityError(
                    "duplicate key value violates unique constraint",
                    None,
                    Exception("uq_problem_topic_tags_hash_version"),
                )
            self.cache_rows.append(obj)
        self.pending.clear()


def _topic(code: str, name: str, *, chapter: str = "", description: str = "") -> CurriculumTopic:
    return CurriculumTopic(
        code=code,
        name=name,
        chapter=chapter,
        description=description,
        aliases=[],
        mastery_criteria=[],
        meta_={},
    )


# --------------------------------------------------------------------------- #
# parse_tag_response
# --------------------------------------------------------------------------- #


def test_parse_tag_response_rejects_unknown_codes():
    candidates = [TopicTag("cnm_h252", "离散型随机变量的均值", 0.0, "")]
    result = parse_tag_response(
        '{"topics":[{"code":"cnm_h252","confidence":0.9,"evidence":"E(X)"},'
        '{"code":"FAKE","confidence":0.9,"evidence":"x"}],"queries":["均值 教材"]}',
        candidates,
    )
    assert [t.code for t in result.topics] == ["cnm_h252"]
    assert result.status == "ok"


def test_invalid_json_degrades_without_cache():
    result = parse_tag_response("not json", CANDIDATES)
    assert result.status == "error" and result.topics == []


def test_parse_tag_response_clamps_confidence_and_uses_candidate_name():
    result = parse_tag_response(
        json.dumps(
            {
                "topics": [
                    {"code": "cnm_h252", "confidence": 1.7, "evidence": "E(X)"},
                    {"code": "cnm_h253", "confidence": -0.5, "evidence": ""},
                ]
            }
        ),
        TWO_CANDIDATES,
    )
    assert result.topics[0].confidence == 1.0
    assert result.topics[1].confidence == 0.0
    # 名称永远来自候选，不信任 LLM 自由命名
    assert result.topics[0].name == "离散型随机变量的均值"


def test_parse_tag_response_without_topics_is_low_confidence_with_fallback_query():
    result = parse_tag_response('{"topics":[],"queries":[]}', CANDIDATES)
    assert result.status == "low_confidence"
    assert result.topics == []
    assert result.queries and "离散型随机变量的均值" in result.queries[0]


def test_parse_tag_response_caps_topics_and_queries():
    candidates = [TopicTag(f"cnm_{i}", f"概念{i}", 0.0, "") for i in range(5)]
    raw = json.dumps(
        {
            "topics": [
                {"code": f"cnm_{i}", "confidence": 0.9, "evidence": f"e{i}"} for i in range(5)
            ],
            "queries": [f"查询{i}" for i in range(5)],
        }
    )
    result = parse_tag_response(raw, candidates)
    assert len(result.topics) == 3
    assert len(result.queries) == 3


# --------------------------------------------------------------------------- #
# problem_hash
# --------------------------------------------------------------------------- #


def test_problem_hash_is_stable():
    left = problem_hash("Given X ~ B(3, p), 求 E(X)\n")
    right = problem_hash("  given   x ~ b(3, p), 求 e(x)  ")
    assert left == right
    assert len(left) == 64
    assert left != problem_hash("另一道题")


# --------------------------------------------------------------------------- #
# merge_topic_tags
# --------------------------------------------------------------------------- #


def test_merge_topic_tags_preserves_plan():
    plan = {"g4_problem": {"text": "题", "revision": 1}, "g4_goal": {"text": "目标"}}
    result = TopicTagResult(
        topics=[TopicTag("cnm_h252", "均值", 0.9, "E(X)")],
        queries=["均值 教材"],
        status="ok",
        taxonomy_version="v1",
    )
    merged = merge_topic_tags(plan, result)
    assert merged["g4_problem"]["topics"][0]["code"] == "cnm_h252"
    assert merged["g4_problem"]["topic_queries"] == ["均值 教材"]
    assert merged["g4_problem"]["text"] == "题"
    assert merged["g4_goal"] == {"text": "目标"}
    # 不修改调用方传入的 plan
    assert "topics" not in plan["g4_problem"]


# --------------------------------------------------------------------------- #
# TopicTagResult 序列化
# --------------------------------------------------------------------------- #


def test_topic_tag_result_roundtrip():
    result = TopicTagResult(
        topics=[TopicTag("cnm_h252", "均值", 0.8, "E(X)")],
        queries=["均值 教材"],
        status="ok",
        taxonomy_version="v1",
    )
    restored = TopicTagResult.from_dict(result.to_dict())
    assert restored == result


# --------------------------------------------------------------------------- #
# tag_problem
# --------------------------------------------------------------------------- #


@pytest.fixture
def fake_recall(monkeypatch):
    calls: list[tuple[str, int]] = []

    def _install(topics: list[TopicTag]):
        async def _recall(db, text, *, limit=20, embed_fn=None):
            calls.append((text, limit))
            return list(topics)

        monkeypatch.setattr(linker, "recall_candidates", _recall)
        return calls

    return _install


def _chat_returning(payload: Any, calls: list | None = None):
    async def _chat(messages, **kwargs):
        if calls is not None:
            calls.append((messages, kwargs))
        if isinstance(payload, Exception):
            raise payload
        return payload

    return _chat


@pytest.mark.asyncio
async def test_tag_problem_with_fake_recall_and_chat(fake_recall):
    recall_calls = fake_recall([TopicTag("cnm_h252", "离散型随机变量的均值", 0.4, "")])
    chat_calls: list = []
    db = FakeDB(
        topics=[
            _topic(
                "cnm_h252",
                "离散型随机变量的均值",
                chapter="选必三 7.3",
                description="E(X)",
            )
        ]
    )
    raw = json.dumps(
        {
            "topics": [{"code": "cnm_h252", "confidence": 0.9, "evidence": "求 E(X)"}],
            "queries": ["离散型随机变量的均值 定义 性质 教材"],
        }
    )
    result = await tag_problem(
        db,
        _chat_returning(raw, chat_calls),
        "设 X 的分布列...求 E(X)",
        taxonomy_version="test-v1",
    )

    assert result.status == "ok"
    assert result.taxonomy_version == "test-v1"
    assert [t.code for t in result.topics] == ["cnm_h252"]
    assert result.queries == ["离散型随机变量的均值 定义 性质 教材"]
    assert recall_calls and recall_calls[0][1] == 20

    # chat 契约：temperature=0 / max_tokens=500 / thinking=False / scene
    _, kwargs = chat_calls[0]
    assert kwargs == {
        "temperature": 0,
        "max_tokens": 500,
        "thinking": False,
        "scene": "curriculum_topic_tag",
    }
    # prompt 必须包含候选 code / chapter / description 与输出契约
    messages = chat_calls[0][0]
    joined = "\n".join(str(m.get("content") or "") for m in messages)
    assert "cnm_h252" in joined and "选必三 7.3" in joined and "E(X)" in joined
    assert '"queries"' in joined

    # 缓存写入：hash + version + topics
    assert len(db.added) == 1
    cached = db.added[0]
    assert isinstance(cached, ProblemTopicTag)
    assert cached.problem_hash == problem_hash("设 X 的分布列...求 E(X)")
    assert cached.taxonomy_version == "test-v1"
    assert cached.topics[0]["code"] == "cnm_h252"


def test_prompt_includes_fixed_fewshot_examples():
    """F7：每次 prompt 固定包含 3–5 条 few-shot 示例（spec §6.4），并给出隔离码集。"""
    from app.services.curriculum_topic_linker import _build_messages

    messages = _build_messages(
        "求 E(X)", [TopicTag("cnm_h252", "离散型随机变量的均值", 0.0, "")], {}
    )
    system = str(messages[0]["content"])
    joined = "\n".join(str(m.get("content") or "") for m in messages)

    assert 3 <= len(FEWSHOT_EXAMPLES) <= 5
    assert 3 <= len(FEWSHOT_TOPIC_CODES) <= 5
    assert FEWSHOT_TOPIC_CODES == {
        example["output"]["topics"][0]["code"] for example in FEWSHOT_EXAMPLES
    }
    for example in FEWSHOT_EXAMPLES:
        assert example["problem"] in system
        assert example["output"]["topics"][0]["code"] in system
    assert '"topics"' in joined and '"queries"' in joined
    # 示例不得削弱候选约束。
    assert "候选" in system


@pytest.mark.asyncio
async def test_tag_problem_empty_candidates_skips_llm(fake_recall):
    fake_recall([])
    chat_calls: list = []
    db = FakeDB()
    result = await tag_problem(
        db, _chat_returning("{}", chat_calls), "题", taxonomy_version="v1"
    )
    assert result.status == "empty"
    assert result.topics == []
    assert chat_calls == []
    assert db.added == []


@pytest.mark.asyncio
async def test_tag_problem_chat_error_is_error_and_not_cached(fake_recall):
    fake_recall(CANDIDATES)
    db = FakeDB()
    result = await tag_problem(
        db,
        _chat_returning(RuntimeError("provider down")),
        "题",
        taxonomy_version="v1",
    )
    assert result.status == "error"
    assert result.topics == []
    assert db.added == []


@pytest.mark.asyncio
async def test_tag_problem_unknown_only_is_low_confidence_and_not_cached(fake_recall):
    fake_recall(CANDIDATES)
    db = FakeDB()
    raw = json.dumps(
        {"topics": [{"code": "FAKE", "confidence": 0.9, "evidence": "x"}], "queries": ["q"]}
    )
    result = await tag_problem(db, _chat_returning(raw), "题", taxonomy_version="v1")
    assert result.status == "low_confidence"
    assert result.topics == []
    assert db.added == []


@pytest.mark.asyncio
async def test_tag_problem_cache_version_isolation(fake_recall):
    recall_calls = fake_recall([TopicTag("cnm_h252", "离散型随机变量的均值", 0.4, "")])
    chat_calls: list = []
    raw = json.dumps(
        {"topics": [{"code": "cnm_h252", "confidence": 0.9, "evidence": "E(X)"}]}
    )
    db = FakeDB(topics=[_topic("cnm_h252", "离散型随机变量的均值")])
    chat = _chat_returning(raw, chat_calls)

    first = await tag_problem(db, chat, "求   E(X)", taxonomy_version="v1")
    second = await tag_problem(db, chat, " 求 e(x) ", taxonomy_version="v1")
    third = await tag_problem(db, chat, "求 E(X)", taxonomy_version="v2")

    assert first.status == second.status == third.status == "ok"
    # 同版本且归一化后同题 → 命中缓存，不重跑 recall/LLM
    assert len(recall_calls) == 2
    assert len(chat_calls) == 2
    assert {row.taxonomy_version for row in db.cache_rows} == {"v1", "v2"}
    assert len({row.problem_hash for row in db.cache_rows}) == 1


@pytest.mark.asyncio
async def test_tag_problem_cache_unique_conflict_does_not_escape(fake_recall):
    """并发写入同一 (hash, version)：缓存冲突不能把异常留给调用方 commit。"""
    fake_recall(CANDIDATES)
    raw = json.dumps(
        {"topics": [{"code": "cnm_h252", "confidence": 0.9, "evidence": "E(X)"}]}
    )
    db = FakeDB(topics=[_topic("cnm_h252", "离散型随机变量的均值")])
    db.flush_conflict = True

    result = await tag_problem(db, _chat_returning(raw), "题", taxonomy_version="v1")

    assert result.status == "ok"
    assert [topic.code for topic in result.topics] == ["cnm_h252"]
    # savepoint 回滚了本次插入，caller 的 commit/flush 不再抛唯一键冲突
    assert db.pending == []
    await db.flush()


# --------------------------------------------------------------------------- #
# recall_candidates
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_recall_candidates_merges_dedupes_and_caps():
    first = _topic("a", "A")
    shared = _topic("b", "B")
    text_only = _topic("c", "C")
    db = FakeDB(
        vector_rows=[(first, 0.1), (shared, 0.9)],
        trgm_rows=[(shared, 0.4), (text_only, 0.8)],
    )

    async def fake_embed(texts):
        assert texts == ["题目"]
        return [[1.0, 0.0]]

    result = await recall_candidates(db, "题目", embed_fn=fake_embed)
    assert [t.code for t in result] == ["a", "b", "c"]
    # b 同时命中两路，保留更高的 1-0.9=0.1 vs trgm 0.4 → 0.4
    assert result[1].confidence == pytest.approx(0.4)

    capped = await recall_candidates(db, "题目", limit=2, embed_fn=fake_embed)
    assert [t.code for t in capped] == ["a", "b"]


@pytest.mark.asyncio
async def test_recall_uses_db_resolved_embedding_provider(monkeypatch):
    """默认向量路必须走 resolve_embedding_config(db)，而不是裸 EmbeddingProvider()。"""
    import app.providers.embedding as embedding_module

    seen: dict = {}
    sentinel = object()

    async def fake_resolve(db):
        seen["resolve_db"] = db
        return sentinel

    class FakeProvider:
        def __init__(self, config) -> None:
            seen["config"] = config

        async def embed(self, texts, *, text_type="document"):
            seen["texts"] = texts
            seen["text_type"] = text_type
            return [[1.0, 0.0]]

    monkeypatch.setattr(embedding_module, "resolve_embedding_config", fake_resolve)
    monkeypatch.setattr(embedding_module, "EmbeddingProvider", FakeProvider)

    topic = _topic("a", "A")
    db = FakeDB(vector_rows=[(topic, 0.2)], trgm_rows=[])
    result = await recall_candidates(db, "题目")

    assert seen["resolve_db"] is db
    assert seen["config"] is sentinel
    assert seen["texts"] == ["题目"]
    assert seen["text_type"] == "query"
    assert [t.code for t in result] == ["a"]
