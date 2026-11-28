# 题目—教材—知识图谱连接（B）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 引入 `cn-math-taxonomy` 作为课程概念层，把题目先映射到 concept/topic，再由 topic 检索教材切片并沿先修图生成带 citation 的回溯卡；保持现有 301 KP、mastery/error、legacy RAG 不动。

**Architecture:** 新增 5 张并行表（topics / topic-links / prerequisites / chunk-links / problem-tag-cache），离线导入并做 topic↔KP↔chunk 链接；在线用 embedding 候选 + mini LLM 从候选 ID 中选 1–3 个 topic，缓存后由 `knowledge.retrieve` 做多 query RRF + `topic_codes` 过滤；`backtrack` 优先走外部先修图，citation 只来自真实教材 chunk。`curriculum_topic_linking` 默认关闭，关闭时旧链路零变化。

**Tech Stack:** FastAPI + SQLAlchemy async + PostgreSQL（pgvector/pg_trgm）+ Alembic；Vue 3 + Vitest；pytest；`deepseek-v4.1-flash`/`doubao-seed-2.0-mini`；`cn-math-taxonomy`（CC BY-NC 4.0）。

**Spec:** `docs/superpowers/specs/2026-11-27-kb-problem-linking-design.md`

## Global Constraints

- 不接入 SymPy/交叉验证；沿用“模型自洽”口径。
- `cn-math-taxonomy` CC BY-NC 4.0：仅非商业使用；保留 source/license/attribution；不把原始 13MB 题库提交进仓库。
- K12-KGraph（CC BY-NC-SA 4.0）只做离线评测/参考，**不进生产表**。
- 不替换/迁移/删除现有 `knowledge_points`、`mastery_records`、`error_records`、`chunks.kp_ids`；新概念层是并行表。
- 外部 topic 只服务检索/回溯，不改学情 mastery/error 计分。
- `settings.curriculum_topic_linking` 默认 `False`；关闭时旧 RAG/回溯行为完全不变。
- 只允许从候选 topic 中选 ID，禁止 LLM 自由命名 KP；无引用层不生成讲解。
- 当前教材 chunks 只有高中五册；K-9 topic 只用于先修图完整性，没有 chunk 的层不生成讲解。
- Windows 本机命令用 `services/api/.venv/Scripts/python.exe -m pytest`；仓库标准是 `uv run pytest`。前端用 `pnpm -C frontend ...`。
- 原子提交：`git add -- <明确路径>`；禁止 `git add .`；commit 前做 masked secret scan。

## Review Focus

1. **No tag / low confidence**：题目没有命中 topic 时必须回退问题+别名查询并标 `low_confidence`，不能编造 KP 或假装有 citation（Task 4/6）。
2. **Book collision**：`7.3` 在不同册可能重复；topic→chunk 必须先做册别归一化，错册不能链接（Task 3）。
3. **K-9 topic without high-school chunk**：先修图可经过 K-9，但没有 chunk 的层不能生成讲解；不足 3 个可教学节点时诚实降级（Task 7）。
4. **Invalid LLM output**：tagger 返回未知 code/坏 JSON/空 topics 时必须丢弃/降级，不能写入 cache 或自由命名（Task 4）。
5. **Topic filter returns empty**：带 `topic_codes` 的检索为空时必须回退到无过滤问题查询，不能把“过滤太窄”报告成“教材没有”（Task 5/6）。
6. **History card regression**：`socratic_resume` 在实时/历史两条路径都必须走 `SocraticResumeCard`，不能落 `GenericCard` 原始 JSON（Task 9）。

---

### Task 1: Curriculum schema + migration

**Files:**
- Create: `services/api/app/models/curriculum.py`
- Modify: `services/api/app/models/__init__.py`
- Create: `services/api/alembic/versions/curriculum_001_topic_layer.py`
- Test: `services/api/tests/test_curriculum_models.py`

**Interfaces:**
- Produces: `CurriculumTopic`, `CurriculumTopicLink`, `CurriculumPrerequisite`, `ChunkTopicLink`, `ProblemTopicTag` ORM classes.
- `CurriculumTopic.__tablename__ = "curriculum_topics"`; columns: `code` (String 64, unique), `name`, `domain`, `grade`, `semester`, `chapter`, `topic_type`, `description`, `mastery_criteria` (JSONB), `aliases` (ARRAY(Text)), `source`, `source_version`, `license`, `embedding` (Vector 1024), `meta_` mapped to DB column `meta` (JSONB).
- `CurriculumTopicLink.__tablename__ = "curriculum_topic_links"`: `topic_code`, `kp_code`, `confidence`, `method`, `status`; unique `(topic_code,kp_code)`.
- `CurriculumPrerequisite.__tablename__ = "curriculum_prerequisites"`: `topic_code`, `prereq_code`, `strength`, `reason`, `status`, `source`; unique `(topic_code,prereq_code)`.
- `ChunkTopicLink.__tablename__ = "chunk_topic_links"`: `chunk_id` FK `chunks.id`, `topic_code`, `confidence`, `method`, `status`; unique `(chunk_id,topic_code)`.
- `ProblemTopicTag.__tablename__ = "problem_topic_tags"`: `id` UUID PK (from `TimestampMixin`), `problem_hash` (String 64), `taxonomy_version` (String 32), `topics` JSONB, `queries` JSONB, `model`; unique `(problem_hash, taxonomy_version)`.

- [ ] **Step 1: Write the failing schema test**

```python
def test_curriculum_tables_and_key_columns():
    assert CurriculumTopic.__tablename__ == "curriculum_topics"
    assert {"code", "name", "domain", "chapter", "topic_type", "description",
            "aliases", "license", "embedding", "meta"}.issubset(
        set(CurriculumTopic.__table__.columns.keys())
    )
    assert CurriculumPrerequisite.__table__.c.topic_code is not None
    assert ChunkTopicLink.__table__.c.chunk_id.foreign_keys
    assert {"problem_hash", "taxonomy_version", "topics", "queries"}.issubset(
        set(ProblemTopicTag.__table__.columns.keys())
    )
```

- [ ] **Step 2: Run test to verify it fails**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_models.py -q`
Expected: FAIL with `ModuleNotFoundError: app.models.curriculum` / import error.

- [ ] **Step 3: Implement models and register them**

Create `services/api/app/models/curriculum.py` with the five classes above, using `Base`, `TimestampMixin`, `JSONB`, `ARRAY`, `Vector(1024)`, `ForeignKey("chunks.id")`, and `UniqueConstraint`/composite PK exactly as listed. Import the classes in `services/api/app/models/__init__.py` and add them to `__all__`.

Create `services/api/alembic/versions/curriculum_001_topic_layer.py` with `revision = "curriculum_001_topic_layer"` and `down_revision = "sgv2_kp_graph_extension"`; create the five tables/indexes (HNSW on `curriculum_topics.embedding`, btree on `topic_code` columns) and drop them in `downgrade()`.

- [ ] **Step 4: Run test to verify it passes**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_models.py -q`
Expected: PASS.

- [ ] **Step 5: Verify migration round-trip**

Run: `cd services/api && .venv/Scripts/alembic.exe upgrade head && .venv/Scripts/alembic.exe downgrade -1 && .venv/Scripts/alembic.exe upgrade head`
Expected: each command exits 0; tables exist after final upgrade.

- [ ] **Step 6: Commit**

```bash
git add -- services/api/app/models/curriculum.py services/api/app/models/__init__.py services/api/alembic/versions/curriculum_001_topic_layer.py services/api/tests/test_curriculum_models.py
git commit -m "feat(curriculum): add topic layer schema and migration"
```

---

### Task 2: Import cn-math-taxonomy

**Files:**
- Create: `services/api/scripts/import_curriculum_taxonomy.py`
- Create: `services/api/tests/fixtures/curriculum_sample.json`
- Test: `services/api/tests/test_curriculum_import.py`

**Interfaces:**
- `ImportReport` dataclass: `topics: int`, `edges: int`, `skipped: int`, `version: str`, `license: str`.
- `import_taxonomy(db, *, topics_path: str, deps_path: str, version: str, embed_fn=None) -> ImportReport`.
- `main(argv: list[str] | None = None) -> int`; args `--topics`, `--dependencies`, `--version`, `--dry-run`, `--no-embed`.
- Only `id.startswith("cnm_")` topics and edges whose both endpoints are imported; `license="CC-BY-NC-4.0"`, `source="cn-math-taxonomy"`.

- [ ] **Step 1: Write the failing import test**

Fixture: one `cnm_h252` topic, one `cne_001` non-math topic, one edge `cnm_h252 -> cnm_h250`, one question not needed. Fake DB records `add()` objects and `execute()` existing codes. Assert:

```python
report = await import_taxonomy(fake_db, topics_path=..., deps_path=..., version="test-v1", embed_fn=fake_embed)
assert report.topics == 1
assert report.skipped == 1  # cne_001
assert report.edges == 1
assert report.license == "CC-BY-NC-4.0"
assert any(getattr(o, "code", "") == "cnm_h252" for o in fake_db.added)
```

Add a second test: run import twice with the same fake DB; second report `topics == 0` and no duplicate `add`.

- [ ] **Step 2: Run test to verify it fails**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_import.py -q`
Expected: FAIL with import error.

- [ ] **Step 3: Implement importer**

Load JSON arrays, filter `cnm_`, validate code duplicates and DAG (three-color DFS), embed `name + aliases + description + chapter` in batches of 32 via `embed_fn` (default `EmbeddingProvider.embed`), insert/update `CurriculumTopic`, insert `CurriculumPrerequisite` with `status="approved"`, `source="cn-math-taxonomy"`, `strength` from file. Return `ImportReport`. `main()` prints JSON report; `--dry-run` validates only.

- [ ] **Step 4: Run test to verify it passes**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_import.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- services/api/scripts/import_curriculum_taxonomy.py services/api/tests/fixtures/curriculum_sample.json services/api/tests/test_curriculum_import.py
git commit -m "feat(curriculum): import cn-math-taxonomy with license metadata"
```

---

### Task 3: Link topics to legacy KP and chunks

**Files:**
- Create: `services/api/app/services/curriculum_topics.py`
- Create: `services/api/scripts/link_curriculum_chunks.py`
- Test: `services/api/tests/test_curriculum_links.py`

**Interfaces:**
- `normalize_book(value: str) -> str`: `选择性必修第三册/选必三` → `选必三`; `必修第一册/高一` → `必修一`; `必修第二册/高二` → `必修二`.
- `section_key(meta: dict) -> tuple[str, str] | None`: `(normalized_book(meta["volume"]), first_two_numbers(meta["section"]))`.
- `link_topics_to_kps(db, *, confidence_threshold=0.75) -> dict`: exact chapter/name match; returns `{"linked": n, "candidates": n}`.
- `link_chunks_to_topics(db, *, embed_fn=None, threshold=0.72) -> dict`: exact book+section first, legacy `kp_code` second, embedding only for unmatched; returns `{"linked": n, "unmatched": n}`.
- `coverage_report(db) -> dict`: `{"chunks_total", "chunks_linked", "topics_total", "topics_with_chunk"}`.
- `services/api/scripts/link_curriculum_chunks.py` CLI: `--report <path>`; calls both linkers + coverage and writes JSON.

- [ ] **Step 1: Write failing tests**

```python
def test_normalize_book_and_section_key():
    assert normalize_book("选择性必修第三册") == "选必三"
    assert normalize_book("选必三") == "选必三"
    assert section_key({"volume": "选择性必修第三册", "section": "7.3.1 离散型随机变量的均值"}) == ("选必三", "7.3")
    assert section_key({"volume": "选择性必修第二册", "section": "7.3.1 离散型随机变量的均值"}) == ("选必二", "7.3")

def test_same_section_wrong_book_is_not_linked():
    # topic chapter "选必三 ... 7.3" must not link chunk volume "选必二" section "7.3.1 ..."
```

Add `test_exact_chunk_topic_link_is_approved` and `test_coverage_report_counts`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_links.py -q`
Expected: FAIL with import error.

- [ ] **Step 3: Implement the linker**

Implement pure normalization helpers first. `link_topics_to_kps` reads `CurriculumTopic` + `KnowledgePoint`, normalizes names, inserts `CurriculumTopicLink` with `method="section_match"` or `"embedding"`, `status="approved"` only at/above threshold, else `"candidate"`. `link_chunks_to_topics` reads chunk `meta.volume/section/kp_code`, matches exact `(book, section_prefix)`, then legacy KP link, then embedding top1; inserts `ChunkTopicLink`; never links across books. `coverage_report` counts only `status="approved"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_links.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- services/api/app/services/curriculum_topics.py services/api/scripts/link_curriculum_chunks.py services/api/tests/test_curriculum_links.py
git commit -m "feat(curriculum): link topics to legacy KPs and textbook chunks"
```

---

### Task 4: Topic linker service + cache

**Files:**
- Create: `services/api/app/services/curriculum_topic_linker.py`
- Test: `services/api/tests/test_curriculum_topic_linker.py`

**Interfaces:**
- `@dataclass TopicTag`: `code: str`, `name: str`, `confidence: float`, `evidence: str`.
- `@dataclass TopicTagResult`: `topics: list[TopicTag]`, `queries: list[str]`, `status: str` (`ok|low_confidence|empty|error`), `taxonomy_version: str`; `to_dict()`/`from_dict()`.
- `problem_hash(problem_text: str) -> str` (sha256 of normalized whitespace/case).
- `recall_candidates(db, problem_text, *, limit=20, embed_fn=None) -> list[TopicTag]`: topic embedding cosine top12 + name/alias trgm top8, dedupe.
- `parse_tag_response(raw: str, candidates: list[TopicTag]) -> TopicTagResult`: only known codes; drop unknown; clamp confidence [0,1].
- `tag_problem(db, chat_fn, problem_text, *, taxonomy_version, limit=20, embed_fn=None) -> TopicTagResult`: cache lookup first; on valid response save `ProblemTopicTag`; no cache on error/unknown-only.
- `merge_topic_tags(plan: dict, result: TopicTagResult) -> dict`: set `plan["g4_problem"]["topics"]` and `topic_queries`, preserve other keys.

- [ ] **Step 1: Write failing tests**

```python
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
    result = parse_tag_response("not json", candidates)
    assert result.status == "error" and result.topics == []
```

Add `test_problem_hash_is_stable`, `test_merge_topic_tags_preserves_plan`, `test_cache_version_isolation` (fake DB or `ProblemTopicTag` roundtrip).

- [ ] **Step 2: Run tests to verify they fail**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_topic_linker.py -q`
Expected: FAIL with import error.

- [ ] **Step 3: Implement linker + prompt**

Prompt: system “只能从候选 code 中选择 1–3 个；不确定返回空；不得编造 ID”；user includes problem, candidate lines `- code | name | chapter | description`, and contract:
`{"topics":[{"code":"...","confidence":0.0,"evidence":"题面依据"}],"queries":["教材式查询词"]}`.
`tag_problem` uses `chat_fn(messages, temperature=0, max_tokens=500, thinking=False, scene="curriculum_topic_tag")`, parses JSON, validates codes, saves cache only for `ok`/`low_confidence` with topics; `status="empty"` when no candidates.

- [ ] **Step 4: Run tests to verify they pass**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_topic_linker.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- services/api/app/services/curriculum_topic_linker.py services/api/tests/test_curriculum_topic_linker.py
git commit -m "feat(curriculum): tag problems to candidate taxonomy topics"
```

---

### Task 5: RAG topic filter

**Files:**
- Modify: `services/api/app/kernel/rag.py:143` (`retrieve`), `:496` (`_vector_search`), `:567` (`_trgm_search`), `:659` (`_kp_tag_search`)
- Test: `services/api/tests/test_rag_topic_filter.py`

**Interfaces:**
- `RAGPipeline.retrieve(..., topic_codes: list[str] | None = None)`.
- All three routes accept `topic_codes`; vector/trgm join `chunk_topic_links` when provided; `_kp_tag_search` also matches `CurriculumTopic.name/aliases`.
- `topic_codes=None` leaves SQL/behavior unchanged.

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.asyncio
async def test_retrieve_forwards_topic_codes_to_kp_route(monkeypatch):
    pipe = RAGPipeline()
    route = AsyncMock(return_value=[])
    monkeypatch.setattr(pipe, "_kp_tag_search", route)
    await pipe.retrieve("题", db=MagicMock(), mode="kp", topic_codes=["cnm_h252"])
    assert route.await_args.kwargs["topic_codes"] == ["cnm_h252"]

@pytest.mark.asyncio
async def test_retrieve_without_topic_codes_keeps_old_call_shape(monkeypatch):
    ...
    assert "topic_codes" not in route.await_args.kwargs or route.await_args.kwargs["topic_codes"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_rag_topic_filter.py -q`
Expected: FAIL `TypeError: retrieve() got an unexpected keyword argument 'topic_codes'`.

- [ ] **Step 3: Implement filtering**

Add parameter and pass through. In vector/trgm SQL add `EXISTS (SELECT 1 FROM chunk_topic_links l WHERE l.chunk_id=c.id AND l.topic_code = ANY(:topic_codes) AND l.status='approved')`; in ORM vector path use `Chunk.id.in_(select(ChunkTopicLink.chunk_id)...)`. `_kp_tag_search` extends alias match with `CurriculumTopic` and resolves chunks through `chunk_topic_links`; keep existing `kp_ids` path when `topic_codes` absent.

- [ ] **Step 4: Run tests to verify they pass**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_rag_topic_filter.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- services/api/app/kernel/rag.py services/api/tests/test_rag_topic_filter.py
git commit -m "feat(rag): filter textbook retrieval by curriculum topics"
```

---

### Task 6: Guided v4 multi-query knowledge context

**Files:**
- Modify: `services/api/app/skills/socratic_solver/guided_v4/knowledge.py:164` (`KnowledgeContext`, `retrieve`)
- Test: `services/api/tests/test_guided_v4_knowledge_topics.py`

**Interfaces:**
- `KnowledgeContext` adds `topics: list[dict] = field(default_factory=list)`, `topic_queries: list[str] = field(default_factory=list)`, `topic_status: str = ""`.
- `retrieve(db, rag, problem_text, goal_text, student_text, kp_codes=None, topics=None, chat_fn=None)`.
- If `topics` is `None` and `chat_fn` is not None: call `tag_problem` with `asyncio.wait_for(..., 2.0)`; timeout/error -> `topics=[]`, `topic_status="missing"`.
- Build query list: base `_compose_query`, then each `f"{name} 定义 性质 教材"` and up to 2 `queries`; call `rag.retrieve` per query; high-confidence (`>=0.6`) passes `topic_codes`, otherwise no filter; fuse by chunk id with RRF, cap 6.
- If first topic-filtered call returns empty, retry that query without `topic_codes`; mark `degraded="topic_filter_empty"` only if all fail.

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.asyncio
async def test_cached_topics_add_queries_and_filter():
    fake = FakeRag([{"chunk_id":"c1","quote":"离散型随机变量的均值"}])
    ctx = await retrieve(None, fake, "5个球 有放回 E(X)", "求期望", "",
                         topics=[{"code":"cnm_h252","name":"离散型随机变量的均值","confidence":0.95,"evidence":"E(X)"}])
    assert len(fake.calls) >= 2
    assert fake.calls[1]["topic_codes"] == ["cnm_h252"]
    assert ctx.topics[0]["code"] == "cnm_h252"
    assert ctx.chunks[0]["chunk_id"] == "c1"

@pytest.mark.asyncio
async def test_low_confidence_uses_queries_without_topic_filter():
    ...
    assert all(c.get("topic_codes") is None for c in fake.calls[1:])
```

Add `test_topic_filter_empty_falls_back_to_unfiltered`, `test_no_topics_keeps_single_query`, `test_multi_query_dedupes_chunk_ids`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_guided_v4_knowledge_topics.py -q`
Expected: FAIL `unexpected keyword argument 'topics'`.

- [ ] **Step 3: Implement multi-query + RRF**

Add `_rrf_chunks(results: list[list[dict]], k=60) -> list[dict]` pure helper, dedupe by `chunk_id`, preserve max score. `retrieve` builds `queries`, calls `rag.retrieve` for each (reuse existing `retrieve_fn`), handles exceptions per query, merges `degraded_reason`; compute coverage from fused chunks + KG as before. `KnowledgeContext.query` remains base query; keep `retrieval_trace` caller behavior.

- [ ] **Step 4: Run tests to verify they pass**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_guided_v4_knowledge_topics.py services/api/tests/test_guided_v4_knowledge.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- services/api/app/skills/socratic_solver/guided_v4/knowledge.py services/api/tests/test_guided_v4_knowledge_topics.py
git commit -m "feat(guided-v4): multi-query textbook retrieval from topic tags"
```

---

### Task 7: Backtrack topic integration

**Files:**
- Modify: `services/api/app/skills/socratic_solver/backtrack.py:115` (`_citations_for_kp`), `:222` (`_candidate_targets`), `:392` (`build_backtrack_plan`)
- Modify: `services/api/app/skills/socratic_solver/guided_v4/knowledge.py:280` (`build_backtrack`)
- Modify: `services/api/app/services/curriculum_topics.py` (add `curriculum_prereq_paths`)
- Test: `services/api/tests/test_backtrack_topics.py`

**Interfaces:**
- `backtrack.build_backtrack_plan(..., topic_codes: list[str] | None = None)`.
- `_candidate_targets(..., topic_codes=None)`: add tagged topic codes/names first; priority set includes them.
- `_citations_for_kp`: if code starts `cnm_`, query `ChunkTopicLink` join `Chunk/KnowledgeDoc` (`status='approved'`), return `doc_title/chunk_id/quote/kp_codes=[code]`; else existing path.
- `curriculum_prereq_paths(db, topic_code, *, max_depth=3, max_paths=48, branch=4) -> list[list[dict]]`: analogous to `kp_graph.prereq_paths`, using `CurriculumPrerequisite` and `chunk_topic_links`; only nodes with chunks are "teachable".
- `guided_v4.knowledge.build_backtrack(..., topic_codes=None)` passes through.

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.asyncio
async def test_candidate_targets_prioritizes_tagged_topic():
    cands, priority = await _candidate_targets(
        db=fake_db, rag=None, step={"assertion": "求期望"}, judge={"error_move": ""},
        question="E(X)", topic_codes=["cnm_h252"],
    )
    assert cands[0][0] == "cnm_h252"
    assert "cnm_h252" in priority

@pytest.mark.asyncio
async def test_external_topic_citations_come_from_chunk_topic_links():
    cites = await _citations_for_kp(db=fake_db, rag=None, kp_code="cnm_h252", kp_name="离散型随机变量的均值")
    assert cites[0]["chunk_id"] == "chunk-1"
    assert "均值" in cites[0]["quote"]

@pytest.mark.asyncio
async def test_build_backtrack_passes_topic_codes_to_builder():
    # fake builder captures topic_codes and returns 2 cited layers
```

Add `test_topic_layer_without_chunk_is_dropped` and `test_no_citations_returns_none_or_degraded`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_backtrack_topics.py -q`
Expected: FAIL `unexpected keyword argument 'topic_codes'`.

- [ ] **Step 3: Implement topic-aware backtrack**

Add helpers `is_curriculum_topic(code) -> bool` and `topic_name_map`. `_candidate_targets` adds topic codes before RAG; `build_backtrack_plan` chooses `curriculum_prereq_paths` for `cnm_` codes and legacy `prereq_paths` otherwise; `db_names` merges `KnowledgePoint` + `CurriculumTopic`. `_citations_for_kp` external branch. Keep 2–3 layer and `insufficient_nodes` rules; drop uncited layers.

- [ ] **Step 4: Run tests to verify they pass**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_backtrack_topics.py services/api/tests/test_guided_v4_knowledge.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- services/api/app/skills/socratic_solver/backtrack.py services/api/app/skills/socratic_solver/guided_v4/knowledge.py services/api/app/services/curriculum_topics.py services/api/tests/test_backtrack_topics.py
git commit -m "feat(backtrack): traverse curriculum topics with textbook citations"
```

---

### Task 8: Background tagging + feature flag

**Files:**
- Modify: `services/api/app/config.py:48` (add `curriculum_topic_linking: bool = False`)
- Modify: `services/api/app/skills/socratic_solver/main.py:714` (`_bg_solve_and_writeback`)
- Modify: `services/api/app/skills/socratic_solver/guided_v4/engine.py:641` (`_decide_move`), `:986` (`_handle_question`)
- Test: `services/api/tests/test_curriculum_topic_linking_flag.py`

**Interfaces:**
- `settings.curriculum_topic_linking: bool = False`.
- `_bg_solve_and_writeback` after `_write_v4_belief` and before commit: if flag and v4 session, call `tag_problem` with `self._material_chat(bg_ctx)`, then `_write_plan_merge` `{"g4_problem": {**problem, "topics": [...], "topic_queries": [...]}}`; failures log and do not fail solve.
- `engine._decide_move` / `_handle_question` pass `topics=(st["problem"].get("topics") or None)` and `chat_fn` to `retrieve`.

- [ ] **Step 1: Write failing tests**

```python
def test_curriculum_topic_linking_defaults_off():
    from app.config import Settings
    assert Settings().curriculum_topic_linking is False

def test_merge_topic_tags_sets_g4_problem_only():
    plan = {"g4_problem": {"text": "题", "revision": 1}}
    result = TopicTagResult(topics=[TopicTag("cnm_h252", "均值", 0.9, "E(X)")], queries=["均值 教材"], status="ok", taxonomy_version="v1")
    merged = merge_topic_tags(plan, result)
    assert merged["g4_problem"]["topics"][0]["code"] == "cnm_h252"
    assert merged["g4_problem"]["text"] == "题"
```

Add `test_bg_topic_tag_failure_does_not_break_writeback` with a fake tagger raising `RuntimeError`; assert no exception and belief still written.

- [ ] **Step 2: Run tests to verify they fail**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_topic_linking_flag.py -q`
Expected: FAIL `curriculum_topic_linking` missing.

- [ ] **Step 3: Implement flag + background hook**

Add setting. In `_bg_solve_and_writeback` after `_write_v4_belief`, read current `g4_problem` via `_write_plan_merge`? Avoid extra query: `_write_v4_belief` already selects `subqs`; add `plan->'g4_problem' AS problem` to its SELECT and return/store, or do a small `SELECT plan->'g4_problem'`. Call `tag_problem` with `bg_db`, `self._material_chat(bg_ctx)`, `session.question_text`, `settings.curriculum_topic_linking`; merge. In engine `retrieve` calls pass `topics`; `chat_fn` only if flag and no topics. Tests use helpers, not full background.

- [ ] **Step 4: Run tests to verify they pass**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_topic_linking_flag.py services/api/tests/test_guided_v4_engine.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- services/api/app/config.py services/api/app/skills/socratic_solver/main.py services/api/app/skills/socratic_solver/guided_v4/engine.py services/api/tests/test_curriculum_topic_linking_flag.py
git commit -m "feat(guided-v4): tag curriculum topics in background behind flag"
```

---

### Task 9: Fix `socratic_resume` rendering + topic labels

**Files:**
- Modify: `frontend/src/components/chat/MessageBubble.vue:579` (`cardType`)
- Modify: `frontend/src/components/chat/SocraticBacktrackCard.vue` (display optional topic label)
- Test: `frontend/test/guided-v4-resume-render.test.ts`

**Interfaces:**
- `cardType(c)` returns `c?.card_type || c?.type || ''` (backend `card_type` wins over wrapper `type`).
- Backtrack card shows `plan.target.kp_name`/`plan.title` but never a raw topic ID.
- History envelope card (`blocks:[{type:'card',data:{card_type:'socratic_resume',...}}]`) and live SSE card both render `SocraticResumeCard`.

- [ ] **Step 1: Write the failing test**

```ts
import MessageBubble from '@/components/chat/MessageBubble.vue'
import { mount } from '@vue/test-utils'

it('renders socratic_resume as a card, not GenericCard JSON', () => {
  const msg = {
    key: 'm1', role: 'assistant', text: '', cards: [{
      card_type: 'socratic_resume', session_id: 's1',
      goal_label: '本题', goal_hint: '回到原题', resume_ticket: 'rt-1',
    }], status: 'done',
  }
  const w = mount(MessageBubble, { props: { msg } })
  expect(w.find('[data-soc-resume]').exists()).toBe(true)
  expect(w.find('.generic-card').exists()).toBe(false)
})
```

Add a history test using `msgFromEnvelope`/`applySseEvent` with `blocks:[{type:'card',data:{card_type:'socratic_resume',...}}]`.

- [ ] **Step 2: Run test to verify it fails**

Run: `pnpm -C frontend vitest run test/guided-v4-resume-render.test.ts`
Expected: FAIL if the current `cardType`/history path falls through to `.generic-card`.

- [ ] **Step 3: Fix dispatch**

Change `cardType` precedence to `card_type || type`; ensure the `socratic_resume` branch is before `GenericCard`; add `data-soc-resume` assertion. If the history path wraps card data twice, normalize `b.data?.data ?? b.data` in `messageModel.mergeCardInto`; do not change other card shapes. In `SocraticBacktrackCard`, render `plan.target?.kp_name` as a small label if present; no UUIDs.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pnpm -C frontend vitest run test/guided-v4-resume-render.test.ts test/chatCardContract.test.ts test/guided-v4-cards.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- frontend/src/components/chat/MessageBubble.vue frontend/src/components/chat/SocraticBacktrackCard.vue frontend/src/components/chat/messageModel.js frontend/test/guided-v4-resume-render.test.ts
git commit -m "fix(chat): render socratic_resume through its card component"
```

---

### Task 10: Evaluation harness

**Files:**
- Create: `services/api/scripts/eval_curriculum_linking.py`
- Test: `services/api/tests/test_curriculum_eval_metrics.py`

**Interfaces:**
- `recall_at_k(ranked: list[str], gold: str, k: int) -> float`
- `mrr(ranked: list[str], gold: str) -> float`
- CLI `--questions`, `--topics`, `--limit 200`, `--out`; outputs JSON `{taxonomy_version, n, recall@1/3/5, mrr, latency_ms}`; uses `tag_problem` with fake/real chat; no writes except output.
- Gold set: `questions.json` high-school questions with `topicId`; few-shot topics disjoint.

- [ ] **Step 1: Write failing metric tests**

```python
def test_recall_and_mrr():
    ranked = ["a", "b", "c"]
    assert recall_at_k(ranked, "a", 1) == 1.0
    assert recall_at_k(ranked, "b", 1) == 0.0
    assert recall_at_k(ranked, "c", 3) == 1.0
    assert mrr(ranked, "b") == 0.5
```

Add `test_missing_gold_is_zero` and `test_invalid_ranked_ids_are_ignored`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_eval_metrics.py -q`
Expected: FAIL with import error.

- [ ] **Step 3: Implement metrics + CLI**

Implement pure metrics; CLI loads JSON, filters `cnm_` high-school, calls `tag_problem` per question with `limit=20`, ranks candidates by confidence, computes metrics, writes JSON. No product code changes.

- [ ] **Step 4: Run tests to verify they pass**

Run: `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_eval_metrics.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -- services/api/scripts/eval_curriculum_linking.py services/api/tests/test_curriculum_eval_metrics.py
git commit -m "test(curriculum): add topic linking evaluation metrics"
```

---

### Task 11: End-to-end acceptance + report

**Files:**
- Create: `frontend/e2e/guided-v4-kb-backtrack.mjs`
- Create: `docs/superpowers/evidence/guided-v4/KB-LINKING-ACCEPTANCE.md`
- Modify: `docs/superpowers/evidence/guided-v4/ACCEPTANCE-REPORT.md` (link new report)

**Interfaces:**
- E2E: login student, send screenshot problem, handle reading forms, wait/continue, intentionally choose a non-first option to trigger backtrack; assert `[data-soc-backtrack]`, text contains `离散型随机变量的均值` or a textbook citation, no `.generic-card` with `socratic_resume`; screenshots/JSON to `docs/superpowers/evidence/guided-v4/kb-linking/`.
- Report records: topic tag `cnm_h252`, retrieval chunk `302425e6…`, 2–3 layers, citations, latency, count of no-citation fallbacks, and all tests.

- [ ] **Step 1: Run migrations/import/link on the dev DB**

Run (set `TAXONOMY_DIR` to the downloaded `topics.json`/`dependencies.json` directory outside the repo):
```bash
cd services/api
.venv/Scripts/alembic.exe upgrade head
.venv/Scripts/python.exe scripts/import_curriculum_taxonomy.py --topics "$TAXONOMY_DIR/topics.json" --dependencies "$TAXONOMY_DIR/dependencies.json" --version cn-math-taxonomy-2026-11-27
.venv/Scripts/python.exe scripts/link_curriculum_chunks.py --report "$TAXONOMY_DIR/coverage.json"
```
Expected: import report 870 topics/1459 edges; coverage report ≥261/271 HS topics with chunk links; no destructive changes.

- [ ] **Step 2: Run the E2E script**

Run: `cd frontend && PHONE=13800001010 OUTDIR=../docs/superpowers/evidence/guided-v4/kb-linking node e2e/guided-v4-kb-backtrack.mjs`（脚本需复用 `guided-v4-circle.mjs` 的 onboarding 补全）。
Expected: JSON `topic_codes` includes `cnm_h252`, `backtrack_layers >= 2`, `citations > 0`, `resume_raw_json=false`, screenshots saved.

- [ ] **Step 3: Run regression suites**

Run:
```bash
services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_*.py services/api/tests/test_guided_v4_*.py services/api/tests/test_problem_resolver.py -q
pnpm -C frontend vitest run test/guided-v4-resume-render.test.ts test/guided-v4-cards.test.ts test/chatCardContract.test.ts
pnpm -C frontend typecheck
```
Expected: all pass; existing legacy `test_socratic_solver.py`/`test_socratic_v2.py` also pass.

- [ ] **Step 4: Write the acceptance report**

Create `KB-LINKING-ACCEPTANCE.md` with: environment, branch/commit, migration/import counts, coverage, tag/retrieval metrics, E2E screenshots, known caveats (K-9 no chunks, NC license, untriggered paths), and status (PASS/PARTIAL). Link it from `ACCEPTANCE-REPORT.md`.

- [ ] **Step 5: Commit**

```bash
git add -- frontend/e2e/guided-v4-kb-backtrack.mjs docs/superpowers/evidence/guided-v4/KB-LINKING-ACCEPTANCE.md docs/superpowers/evidence/guided-v4/ACCEPTANCE-REPORT.md
git commit -m "test(curriculum): add textbook backtrack acceptance evidence"
```

---

## Self-Review

- **Spec coverage:** 概念层表（Task 1）、导入（2）、topic↔KP/chunk（3）、题目→topic（4）、RAG topic filter（5）、多 query（6）、回溯（7）、后台缓存/flag（8）、前端 resume（9）、评测（10）、验收（11）。
- **Type consistency:** `TopicTagResult`/`TopicTag` used in Tasks 4/6/7/8/10; `topic_codes` same spelling in RAG/backtrack; `KnowledgeContext.topics` same field.
- **Review Focus tests:** no tag/low confidence (Task 4/6), book collision (Task 3), K-9 no chunk (Task 7), invalid LLM (Task 4), empty topic filter (Task 5/6), resume raw JSON (Task 9).
- **Proportion:** plan is task/signature-level, not a code transcript; thresholds and SQL details reference the spec.
