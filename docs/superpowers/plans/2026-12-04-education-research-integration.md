# 教育科研模块生产接入 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把已批准的「教育科研」原型接入真实产品：科研端能基于匿名聚合快照做数据分析、形成带证据的发现，经审核后把成果发布到知识库（研究范围），并保留完整的项目隔离与来源。

**Architecture:** 8000 负责读取学生库并生成匿名聚合快照、以及成果写入知识库；8300 只存研究侧的数据集/分析/发现/知识包/审核记录，不直连学生库、不直写知识库；前端新增独立的 `EducationWorkspace` 路由与组件，复用 `GlobalHeader`、`ResearchAgentPanel` 与 `--rw-*` token，不把第三工作区塞进 `ResearchWorkspaceShell` 的 read/write 二元分支。

**Tech Stack:** FastAPI / SQLAlchemy / Alembic / PostgreSQL 15 / pgvector（1024 维）/ Vue 3 / Pinia / ECharts / pytest / vitest / Playwright。

**Spec:** `docs/superpowers/specs/2026-12-04-research-education-module-design.md`（已批准原型基线见 §11.1）

## Global Constraints

- 真实数据只做**匿名聚合**：不得返回 `user_id`、`phone`、`nickname`、`name`、学校、题干/答案原文；小样本 `N < 30` 必须抑制。
- embedding 只能 **1024 维**；禁止写入教师端 768 维索引，禁止交叉写。
- 科研成果发布必须**先审核、后写入**；知识文档不得使用 `source_type=textbook`、`source_kind=TEXTBOOK`、`book_name/volume/section` 等教材字段。
- 8300 只信任 8000 网关注入的 `X-Research-Access-*`；前端禁止直连 8300、禁止自造签名头。
- 所有 8300 行必须带 `tenant_id`，查询必须带租户与项目双重过滤；跨项目/跨租户一律 404。
- 前端只使用 `--rw-*` token；不在组件写死颜色；教育科研区只做低饱和渐变氛围 + 紧凑图表，不做彩色 Dashboard 首页。
- 新增能力默认由 `EDUCATION_RESEARCH_ENABLED` 关闭；关闭时 8000 教育端点返回 404，前端 landing 入口由 `VITE_EDUCATION_RESEARCH_ENABLED` 控制显示（路由保留给深链，API 会 404）。
- 演示数据只允许 `EDUCATION_RESEARCH_DEMO_DATA=1` 的本地/演示环境：`build_snapshot` 在真实聚合不足时返回冻结 fixture，`source="demo_fixture"`，生产默认 0；界面不显示“模拟数据”标识，但 DB/README 必须标记来源。
- 不修改 READ/WRITE 内部布局；不在 `ResearchWorkspaceShell` 里增加第三个 `v-if` 分支。
- 提交必须用显式路径 `git add -- <paths>`；提交前跑仓库 secret scan；禁止 `git add .`。

## Review Focus

- **空数据**：真实库 `mastery_records/error_records/submissions` 可能为 0；快照必须返回 `insufficient=true`，前端显示诚实空态，不伪造数字。测试放在 Task 5 与 Task 9。
- **隐私泄漏**：聚合 payload 中不能出现任何学生标识或自由文本；小样本必须被抑制。测试放在 Task 5。
- **假引用/假教材**：发布时只能写研究来源；不得生成教材字段或伪造 citation。测试放在 Task 7。
- **审核绕过**：任一审核项为 false 时不得发布；重复发布必须幂等。测试放在 Task 4 与 Task 7。
- **8300 绕过**：客户端直接 POST 快照或发布必须被 8000 拦截/重算，不能把客户端 aggregate 落库。测试放在 Task 6。
- **跨租户/项目**：读取/写入其他项目必须 404，不能泄漏存在性。测试放在 Task 4。
- **维度与来源**：embedding 非 1024 必须失败；发布内容必须能被 1024 维检索链路接受。测试放在 Task 7。
- **AI 上下文泄漏**：Agent 消息只能带聚合摘要与样本量，不能带学生标识、手机号或题干原文。测试放在 Task 11。
- **演示数据混淆**：`EDUCATION_RESEARCH_DEMO_DATA=1` 时的注入快照必须标 `source="demo_fixture"`；flag 关闭时不得出现任何 fixture 数字。测试放在 Task 5b。

---

## Milestone A：研究数据面与发布 API（可独立验收）

### Task 1: 契约与视觉规范修订

**Files:**
- Modify: `docs/research-workspace/RESEARCH_PRODUCT_CONTRACT.md`（§3 一级工作空间、§77 禁止 Feature Creep）
- Modify: `docs/research-workspace/VISUAL-SPEC.md`（§7 明令禁止）
- Modify: `docs/research-workspace/ACCEPTANCE-MATRIX.md`（新增 E 区）
- Modify: `docs/superpowers/specs/2026-12-04-research-education-module-design.md`（引用本计划）

**Interfaces:**
- Produces: 契约中允许「教育科研」为**有边界**的第三工作区；视觉规范允许教育科研区使用低饱和渐变与紧凑图表；验收矩阵有 E1–E6 条目。后续任务以此为依据。

- [ ] **Step 1: 写检查断言**

```bash
grep -n "有边界的教育科研" docs/research-workspace/RESEARCH_PRODUCT_CONTRACT.md
grep -n "教育科研" docs/research-workspace/VISUAL-SPEC.md
grep -n "E1" docs/research-workspace/ACCEPTANCE-MATRIX.md
```

Expected: 契约、视觉应为 0 命中；验收矩阵可能已有可靠性 E 区（E1–E8）。改完后 Step 4 三处均命中。

- [ ] **Step 2: 修订契约**

在 `RESEARCH_PRODUCT_CONTRACT.md` §3 明确：正式产品保留阅读、写作，并新增**有边界的教育科研**工作区；它只包含数据集快照、教育数据分析、科研成果反哺三件事，不构成通用 BI。§77 增加同样的例外，并写明禁止会议/经费/绩效/Notebook/流程引擎等仍不放开。

- [ ] **Step 3: 修订视觉规范与验收矩阵**

`VISUAL-SPEC.md` §7 增加教育科研例外：允许低饱和靛蓝渐变氛围、紧凑条形/环形/折线图、12/16px 圆角；仍禁止彩色 Dashboard 首页、玻璃拟态、大圆角、品牌 Hero。`ACCEPTANCE-MATRIX.md` 增加 E1–E6：数据集快照、分析运行、发现保存、审核门、发布来源、诚实空态。

- [ ] **Step 4: 复跑断言**

Run: `grep -n "教育科研\|E1" docs/research-workspace/RESEARCH_PRODUCT_CONTRACT.md docs/research-workspace/VISUAL-SPEC.md docs/research-workspace/ACCEPTANCE-MATRIX.md`
Expected: 契约、视觉、验收三处均命中。

- [ ] **Step 5: Commit**

```bash
git add -- docs/research-workspace/RESEARCH_PRODUCT_CONTRACT.md docs/research-workspace/VISUAL-SPEC.md docs/research-workspace/ACCEPTANCE-MATRIX.md docs/superpowers/specs/2026-12-04-research-education-module-design.md
git commit -m "docs(research): allow bounded education research workspace"
```

### Task 2: 8300 教育科研数据模型与迁移

**Files:**
- Create: `services/research-vnext/research_vnext/core/education/__init__.py`
- Create: `services/research-vnext/research_vnext/core/education/models.py`
- Create: `services/research-vnext/migrations/versions/0020_rv19_education.py`
- Test: `services/research-vnext/tests/migration/test_0020_education.py`

**Interfaces:**
- Produces:
  - `EducationDatasetRow`（表 `research_education_dataset`）：`id, tenant_id, project_id, actor_id, name, source, window_start, window_end, sample_size, record_count, kps_count, variables JSONB, aggregates JSONB, version, status, created_at, updated_at`
  - `EducationAnalysisRow`（`research_education_analysis`）：`id, tenant_id, project_id, dataset_id, actor_id, kind, params JSONB, result JSONB, status, created_at`
  - `EducationFindingRow`（`research_education_finding`）：`id, tenant_id, project_id, analysis_id, actor_id, title, claim, evidence JSONB, applicability, suggestions JSONB, limitations JSONB, status, created_at, updated_at`
  - `EducationPackRow`（`research_education_pack`）：`id, tenant_id, project_id, finding_id, actor_id, title, claim, evidence JSONB, applicability, suggestions JSONB, limitations JSONB, review_checks JSONB, status, reviewer, knowledge_doc_id, created_at, updated_at`
  - `EducationReviewRow`（`research_education_review`）：`id, pack_id, actor_id, decision, checks JSONB, note, created_at`
  - Pydantic 输入：`DatasetCreate`（`name, source, window_start, window_end, sample_size, record_count, kps_count, variables, aggregates, version, status`）、`AnalysisCreate`（`dataset_id, kind, params`）、`FindingCreate`（`analysis_id, title, claim, evidence, applicability, suggestions, limitations`）、`PackCreate`（`finding_id, title, claim, evidence, applicability, suggestions, limitations`）、`ReviewCreate`（`checks, decision, note`）。
- 状态词表：dataset `ready|insufficient`；finding `draft|review|published`；pack `draft|review|approved|published|rejected`；review `approve|reject`。
- 表名用 `research_education_*` 对齐 8300 现有 `research_*` 命名；设计文档 §7 的 `edu_*` 是概念名，不另建一套。
- 迁移 `revision="0020_rv19_education"`，`down_revision="0019_rv18_terminology"`。

- [ ] **Step 1: 写失败测试**

```python
def test_education_tables_and_status_defaults(pg_session):
    from research_vnext.core.education.models import EducationDatasetRow
    row = EducationDatasetRow(tenant_id=uuid4(), project_id=uuid4(), actor_id=uuid4(),
                              name="2026 秋季", source="student_learning",
                              window_start=datetime(2026,9,1,tzinfo=timezone.utc),
                              window_end=datetime(2026,11,30,tzinfo=timezone.utc),
                              sample_size=0, record_count=0, kps_count=0,
                              variables=[], aggregates={}, version="v1", status="insufficient")
    pg_session.add(row); pg_session.commit()
    assert row.id is not None
    assert row.status == "insufficient"
```

Run: `cd services/research-vnext && PYTHONPATH=. .venv/Scripts/python.exe -m pytest tests/migration/test_0020_education.py -q`
Expected: FAIL（模块/表不存在）。

- [ ] **Step 2: 实现模型与迁移**

按 `research_vnext/core/research_workspace/models.py` 的 `Base`/`utcnow`/UUID/JSONB 写法实现五个模型；迁移用 `op.create_table`，为 `(tenant_id, project_id)` 与 `(project_id, dataset_id)` 建索引；`down_revision` 接 `0019_rv18_terminology`。

- [ ] **Step 3: 跑迁移测试**

Run: `cd services/research-vnext && PYTHONPATH=. .venv/Scripts/python.exe -m pytest tests/migration/test_0020_education.py -q`
Expected: PASS；再跑 `alembic upgrade head` 与 `alembic downgrade -1` 往返（测试内已有真实 PG 约束）。

- [ ] **Step 4: Commit**

```bash
git add -- services/research-vnext/research_vnext/core/education/__init__.py services/research-vnext/research_vnext/core/education/models.py services/research-vnext/migrations/versions/0020_rv19_education.py services/research-vnext/tests/migration/test_0020_education.py
git commit -m "feat(research): add education research tables and migration"
```

### Task 3: 8300 分析引擎（纯函数）

**Files:**
- Create: `services/research-vnext/research_vnext/core/education/analysis.py`
- Test: `services/research-vnext/tests/unit/test_education_analysis.py`

**Interfaces:**
- Produces:
  - `ANALYSIS_KINDS = ("gaps", "mastery", "errors", "trend")`
  - `run_analysis(kind: str, aggregates: dict, params: dict | None = None) -> dict`
  - 返回统一结构：`{"kind": str, "status": "ok"|"insufficient", "summary": str, "series": list[dict], "findings": list[str], "limitations": list[str]}`。
  - `UnknownAnalysisKind(Exception)`。
- 输入 `aggregates` 的字段：`kps: [{code,name,mastery,n}]`、`errors: [{type,count}]`、`gaps: [{from,to,gap,count}]`、`trend: {labels, series:[{name,values}]}`；`n<30` 的条目一律排除。

- [ ] **Step 1: 写失败测试**

```python
def test_gaps_sorts_and_drops_small_samples():
    result = run_analysis("gaps", {"gaps": [
        {"from": "A", "to": "B", "gap": 0.2, "count": 12},
        {"from": "C", "to": "D", "gap": 0.4, "count": 80},
    ]})
    assert result["status"] == "ok"
    assert [x["from"] for x in result["series"]] == ["C"]
    assert result["series"][0]["count"] == 80

def test_empty_aggregates_is_insufficient():
    result = run_analysis("mastery", {"kps": []})
    assert result["status"] == "insufficient"
    assert result["series"] == []
```

Run: `cd services/research-vnext && PYTHONPATH=. .venv/Scripts/python.exe -m pytest tests/unit/test_education_analysis.py -q`
Expected: FAIL（`run_analysis` 不存在）。

- [ ] **Step 2: 实现纯函数**

四种 kind 分别返回：gaps（按 gap desc）、mastery（按 mastery asc）、errors（按 count desc 并计算百分比）、trend（保留 labels 与 series）。所有分支先过滤 `n<30`/`count<30`；空数据返回 `insufficient`；未知 kind 抛 `UnknownAnalysisKind`。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（至少 4 个 kind + 空数据 + 未知 kind）。

- [ ] **Step 4: Commit**

```bash
git add -- services/research-vnext/research_vnext/core/education/analysis.py services/research-vnext/tests/unit/test_education_analysis.py
git commit -m "feat(research): add deterministic education analysis engine"
```

### Task 4: 8300 教育科研服务与路由

**Files:**
- Create: `services/research-vnext/research_vnext/core/education/service.py`
- Create: `services/research-vnext/research_vnext/core/api/education_routes.py`
- Modify: `services/research-vnext/research_vnext/core/api/app.py`（在双前缀循环内 include `education_router`）
- Test: `services/research-vnext/tests/integration/test_education_routes.py`

**Interfaces:**
- Produces（service，全部接收 `db: Session` 和 `tenant_id/project_id/actor_id`）：
  - `create_dataset(db, *, tenant_id, project_id, actor_id, payload: DatasetCreate) -> EducationDatasetRow`
  - `list_datasets(db, *, tenant_id, project_id) -> list[EducationDatasetRow]`
  - `get_dataset(db, *, tenant_id, project_id, dataset_id) -> EducationDatasetRow`
  - `create_analysis(db, *, tenant_id, project_id, actor_id, dataset_id, kind, params) -> EducationAnalysisRow`
  - `get_analysis(...) -> EducationAnalysisRow`
  - `create_finding(...) -> EducationFindingRow` / `list_findings(...)`
  - `create_pack(...) -> EducationPackRow` / `list_packs(...)` / `get_pack(...)`
  - `review_pack(db, *, tenant_id, project_id, pack_id, actor_id, checks: dict, decision: str, note: str) -> EducationPackRow`
  - `mark_pack_published(db, *, tenant_id, project_id, pack_id, knowledge_doc_id: uuid.UUID) -> EducationPackRow`
- 路由（`APIRouter` 不写 prefix，由 app.py 双前缀注入）：
  - `GET/POST /projects/{project_id}/edu/datasets`
  - `GET /projects/{project_id}/edu/datasets/{dataset_id}`
  - `POST /projects/{project_id}/edu/analyses`；`GET /projects/{project_id}/edu/analyses/{analysis_id}`
  - `GET/POST /projects/{project_id}/edu/findings`
  - `GET/POST /projects/{project_id}/edu/knowledge-packs`；`GET .../knowledge-packs/{pack_id}`
  - `POST /projects/{project_id}/edu/knowledge-packs/{pack_id}/review`
  - `POST /projects/{project_id}/edu/knowledge-packs/{pack_id}/publish`（body 必须含 `knowledge_doc_id`；由 8000 调用）
- 鉴权复用 `authorize_project(db, ctx, project_id, capability=READ_CAPABILITY/WRITE_CAPABILITY)` 与 `load_access_context`。
- 审核规则：`checks` 必须恰为 `authenticity/math_correctness/applicability` 三个布尔；`decision=approve` 且三项全 true 才置 `approved`；`publish` 只接受 `approved`，重复 publish 幂等返回原行。

- [ ] **Step 1: 写失败测试**

```python
def test_cross_project_dataset_returns_404(client, ctx_a, ctx_b, project_a):
    resp = client.get(f"/api/research-vnext/projects/{project_a.id}/edu/datasets",
                      headers=ctx_b.headers)
    assert resp.status_code == 404

def test_review_requires_all_checks(client, ctx_a, project_a, pack_id):
    resp = client.post(f"/api/research-vnext/projects/{project_a.id}/edu/knowledge-packs/{pack_id}/review",
                       headers=ctx_a.headers,
                       json={"checks": {"authenticity": True, "math_correctness": False,
                                        "applicability": True}, "decision": "approve"})
    assert resp.status_code == 422
```

Run: `cd services/research-vnext && PYTHONPATH=. .venv/Scripts/python.exe -m pytest tests/integration/test_education_routes.py -q`
Expected: FAIL（路由不存在）。

- [ ] **Step 2: 实现 service 与 routes**

所有查询带 `tenant_id + project_id`；写操作先 `authorize_project(..., WRITE_CAPABILITY)`；错误用现有 `DomainError`/`input_error_response` 形状，跨项目 404。`create_analysis` 调用 Task 3 的 `run_analysis` 并把结果存 `result`；`status` 由结果决定（`ok/insufficient`）。`review_pack` 在 transaction 内写 `EducationReviewRow` 并更新 pack；`mark_pack_published` 写 `knowledge_doc_id` 与 `status=published`。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（鉴权、404、创建/列表、审核 422、发布幂等至少 6 个用例）。

- [ ] **Step 4: Commit**

```bash
git add -- services/research-vnext/research_vnext/core/education/service.py services/research-vnext/research_vnext/core/api/education_routes.py services/research-vnext/research_vnext/core/api/app.py services/research-vnext/tests/integration/test_education_routes.py
git commit -m "feat(research): add education research service and routes"
```

### Task 5: 8000 匿名聚合快照服务

**Files:**
- Create: `services/api/app/services/education_analytics.py`
- Test: `services/api/tests/test_education_analytics.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class EducationSnapshotPayload`：`sample_size:int, record_count:int, kps_count:int, variables:list[dict], aggregates:dict, insufficient:bool, suppressed:list[str], source:str`。
  - `async def build_snapshot(db: AsyncSession, *, window_start: datetime, window_end: datetime, grade: str | None = None, min_sample: int = 30) -> EducationSnapshotPayload`
- 聚合字段：`kps`（code/name/mastery/n）、`errors`（type/count）、`gaps`（from/to/gap/count）、`trend`（labels/series）。
- 数据源：`mastery_records` + `mastery_snapshots` + `error_records` + `kp_prerequisites` + `knowledge_points`；不读 `question_text/answer_text/note/messages`。
- 空库/样本不足：`insufficient=True`，`kps/errors/gaps/trend` 全空，**不生成任何占位数字**。

- [ ] **Step 1: 写失败测试**

```python
async def test_empty_database_is_insufficient(db_session):
    payload = await build_snapshot(db_session, window_start=..., window_end=...)
    assert payload.insufficient is True
    assert payload.sample_size == 0
    assert payload.aggregates == {"kps": [], "errors": [], "gaps": [], "trend": {"labels": [], "series": []}}

async def test_payload_has_no_pii(db_session, seeded_students):
    payload = await build_snapshot(db_session, ...)
    blob = json.dumps(payload.aggregates, ensure_ascii=False)
    assert "138" not in blob and "phone" not in blob and "user_id" not in blob

async def test_small_kp_is_suppressed(db_session, seeded_29_students_for_kp):
    payload = await build_snapshot(db_session, ..., min_sample=30)
    assert all(k["n"] >= 30 for k in payload.aggregates["kps"])
```

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_education_analytics.py -q`
Expected: FAIL（模块不存在）。

- [ ] **Step 2: 实现聚合**

用 SQLAlchemy `select`/`func` 按 `kp_code`/`error_type` 聚合；`mastery` 取 `mastery_snapshots` 最新日期的均值（无数据则用 `mastery_records`）；`gaps` 只遍历 `kp_prerequisites.status='approved'` 的边，`gap = avg(prereq) - avg(target)`，`count = distinct user with target error and prereq mastery < 0.4`；`trend` 按周分组。所有 `n<min_sample` 的条目移入 `suppressed`。任何查询失败不得伪造数据，直接抛错由路由转 503。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（空库、隐私、抑制、正常聚合至少 4 个用例）。

- [ ] **Step 4: Commit**

```bash
git add -- services/api/app/services/education_analytics.py services/api/tests/test_education_analytics.py
git commit -m "feat(api): add anonymous education snapshot aggregation"
```

### Task 5b: 演示快照回退（dev/demo only）

**Files:**
- Create: `services/api/app/services/education_demo.py`
- Modify: `services/api/app/services/education_analytics.py`（真实聚合不足且 `settings.education_research_demo_data` 为真时返回 demo payload）
- Modify: `services/api/app/config.py`（`education_research_demo_data: bool = False`）
- Test: `services/api/tests/test_education_demo.py`

**Interfaces:**
- Produces:
  - `DEMO_AGGREGATES: dict`：与 Task 5 `EducationSnapshotPayload.aggregates` 同形；`sample_size=1284`、`record_count=18642`、6 个 KP、5 类错因、4 条前置缺口、12 周趋势。
  - `def demo_snapshot_payload() -> EducationSnapshotPayload`：`insufficient=False`，`variables` 与 Task 5 的变量字典一致，`source="demo_fixture"` 由调用方写入。
- 规则：只有 `settings.education_research_demo_data` 为真且真实聚合 `insufficient=True` 时才回退；flag 关闭时永远返回真实空态。demo payload 不含任何学生标识/原文。

- [ ] **Step 1: 写失败测试**

```python
async def test_demo_flag_off_keeps_empty(db_session, monkeypatch):
    monkeypatch.setattr(settings, "education_research_demo_data", False)
    payload = await build_snapshot(db_session, window_start=..., window_end=...)
    assert payload.insufficient is True
    assert payload.aggregates["kps"] == []

async def test_demo_flag_on_returns_marked_fixture(db_session, monkeypatch):
    monkeypatch.setattr(settings, "education_research_demo_data", True)
    payload = await build_snapshot(db_session, window_start=..., window_end=...)
    assert payload.insufficient is False
    assert payload.sample_size == 1284
    assert payload.source == "demo_fixture"
    assert "phone" not in json.dumps(payload.aggregates, ensure_ascii=False)
```

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_education_demo.py -q`
Expected: FAIL（fixture/回退不存在）。

- [ ] **Step 2: 实现 demo fixture 与回退**

`education_demo.py` 只存冻结聚合值（不查库）；`build_snapshot` 在真实 `payload.insufficient` 且 flag 为真时返回 `demo_snapshot_payload()`，并把 `source="demo_fixture"` 写入 payload。flag 关闭或真实数据充足时绝不使用 fixture。类型 `EducationSnapshotPayload` 增加 `source: str` 字段（Task 5 同步）。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（flag 关、flag 开、来源标记、无 PII 至少 3 个用例）。

- [ ] **Step 4: Commit**

```bash
git add -- services/api/app/services/education_demo.py services/api/app/services/education_analytics.py services/api/app/config.py services/api/tests/test_education_demo.py
git commit -m "feat(api): add gated education demo snapshot fixture"
```

### Task 6: 8000 教育科研网关路由

**Files:**
- Create: `services/api/app/gateway/research_edu_router.py`
- Modify: `services/api/app/main.py`（import 并在 `research_gateway_router` **之前** include）
- Modify: `services/api/app/gateway/research_gateway.py`（把 `_build_signed_headers`/`_derive_access_context` 提为可复用公开 helper，保留旧名别名）
- Modify: `services/api/app/config.py`（`education_research_enabled: bool = False`、`education_research_min_sample: int = 30`）
- Test: `services/api/tests/test_research_edu_router.py`

**Interfaces:**
- Produces:
  - `POST /api/research-vnext/projects/{project_id}/edu/datasets`：body `{name, window_start, window_end, grade?}`；**先用签名头调 8300 `GET /projects/{project_id}` 做对象级授权**，授权通过才调 `build_snapshot`，忽略客户端 aggregate，带签名转发到 8300 的同一路径；返回 8300 的 201 JSON。禁止先聚合后授权。
  - `POST /api/research-vnext/projects/{project_id}/edu/knowledge-packs/{pack_id}/publish`：先从 8300 `GET .../knowledge-packs/{pack_id}` 找到 pack，校验 `status="approved"`；调 Task 7 `publish_pack_to_kb`；再调 8300 `POST .../publish` 带 `knowledge_doc_id`；返回 `{knowledge_doc_id, pack_id}`。
  - 关闭 `EDUCATION_RESEARCH_ENABLED` 时两个端点都返回 404。
- 复用 `get_current_user` + `require_role("researcher")`；转发头用 `build_signed_headers(identity, trace_id)`。

- [ ] **Step 1: 写失败测试**

```python
def test_feature_flag_off_returns_404(client, researcher_token, monkeypatch):
    monkeypatch.setattr(settings, "education_research_enabled", False)
    resp = client.post("/api/research-vnext/projects/p/edu/datasets", headers=..., json=...)
    assert resp.status_code == 404

async def test_snapshot_ignores_client_aggregate(client, researcher_token, fake_8300, monkeypatch):
    resp = client.post(..., json={"name": "x", "window_start": "...", "window_end": "...",
                                  "aggregates": {"kps": [{"mastery": 1.0}]}})
    forwarded = fake_8300.last_json
    assert forwarded["aggregates"] == {"kps": [], "errors": [], "gaps": [], "trend": {"labels": [], "series": []}}
```

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_research_edu_router.py -q`
Expected: FAIL（路由不存在）。

- [ ] **Step 2: 实现路由与转发**

在 `research_edu_router.py` 定义两个具体路径；`main.py` 的 include 必须在 `app.include_router(research_gateway_router)` 之前（否则被 `/api/research-vnext/{path:path}` 吞掉）。转发用 `httpx.AsyncClient`，URL 取 `settings.research_vnext_base_url`，头用公开 helper。发布失败时不得留下半写知识库（Task 7 内部事务负责）。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（flag、重算、发布校验至少 3 个用例）。

- [ ] **Step 4: Commit**

```bash
git add -- services/api/app/gateway/research_edu_router.py services/api/app/gateway/research_gateway.py services/api/app/main.py services/api/app/config.py services/api/tests/test_research_edu_router.py
git commit -m "feat(api): add education research gateway routes"
```

### Task 7: 8000 知识库发布服务

**Files:**
- Create: `services/api/app/services/education_publish.py`
- Test: `services/api/tests/test_education_publish.py`

**Interfaces:**
- Produces:
  - `async def publish_pack_to_kb(db: AsyncSession, *, pack: dict, actor_id: uuid.UUID, embedder: EmbeddingProvider) -> uuid.UUID`
  - 输入 pack 必须含 `title/claim/evidence/applicability/suggestions/limitations`，且 `review_checks` 三项全 true、`status="approved"`。
  - 写入 `knowledge_docs`（`source_type="paper"`，`meta={"scope":"research","research_pack_id":..., "review":...}`）与 `chunks`（`meta={"source_kind":"RESEARCH_OUTPUT", "research_pack_id":..., "evidence":...}`，`embedding` 1024 维，`kp_ids` 由 `kp_codes` 映射）。
  - 幂等：按 `research_pack_id` 查已存在的 doc，命中直接返回其 id。

- [ ] **Step 1: 写失败测试**

```python
async def test_publish_rejects_unapproved_pack(db_session, fake_embedder):
    with pytest.raises(InvalidPackState):
        await publish_pack_to_kb(db_session, pack={... "status": "review" ...}, actor_id=..., embedder=fake_embedder)

async def test_publish_writes_1024_and_research_source(db_session, fake_embedder, approved_pack):
    doc_id = await publish_pack_to_kb(db_session, pack=approved_pack, ...)
    doc = await db_session.get(KnowledgeDoc, doc_id)
    chunks = (await db_session.execute(select(Chunk).where(Chunk.doc_id == doc_id))).scalars().all()
    assert doc.source_type == "paper"
    assert doc.meta_["scope"] == "research"
    assert all(len(c.embedding) == 1024 for c in chunks)
    assert all(c.meta_["source_kind"] == "RESEARCH_OUTPUT" for c in chunks)
    assert "book_name" not in chunks[0].meta_
```

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_education_publish.py -q`
Expected: FAIL（模块不存在）。

- [ ] **Step 2: 实现发布**

校验 pack 状态与三项 checks；拼接发布内容为：标题、结论、证据、适用范围、教学建议、局限；调 `embedder.embed([...], text_type="document")`，断言每维 1024；查 `KnowledgePoint.code in kp_codes`，任一缺失抛 `InvalidPackState`（禁止伪造 KP 关联）；`KnowledgeDoc.status="ready"`；同一事务写 doc + chunks；重复 pack id 返回旧 doc。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（未审核拒绝、1024 维、研究来源、幂等至少 4 个用例）。

- [ ] **Step 4: Commit**

```bash
git add -- services/api/app/services/education_publish.py services/api/tests/test_education_publish.py
git commit -m "feat(api): publish reviewed education findings to knowledge base"
```

---

## Milestone B：前端教育科研工作区（可独立验收）

### Task 8: 前端 API client 与 education store

**Files:**
- Create: `frontend/src/features/research-workspace/api/education.ts`
- Create: `frontend/src/features/research-workspace/stores/education.ts`
- Modify: `frontend/src/features/research-workspace/api/types.ts`（新增教育科研类型）
- Test: `frontend/test/research-workspace/education-store.test.ts`

**Interfaces:**
- Produces（client，全部经 `rwGet/rwPost`）：
  - `listDatasets(projectId): Promise<EduDataset[]>`
  - `createDataset(projectId, input: CreateDatasetInput): Promise<EduDataset>`
  - `listAnalyses(projectId): Promise<EduAnalysis[]>`
  - `createAnalysis(projectId, input: {dataset_id, kind, params?}): Promise<EduAnalysis>`
  - `listFindings(projectId): Promise<EduFinding[]>`
  - `createFinding(projectId, input): Promise<EduFinding>`
  - `listPacks(projectId): Promise<EduPack[]>`
  - `createPack(projectId, input): Promise<EduPack>`
  - `reviewPack(projectId, packId, input: {checks, decision, note?}): Promise<EduPack>`
  - `publishPack(projectId, packId): Promise<{knowledge_doc_id: string}>`
- Store `useEducationStore`：`datasets, analyses, findings, packs, loading, error, insufficient`；actions 对应 client；空数据时 `insufficient=true`，不填占位数字。

- [ ] **Step 1: 写失败测试**

```ts
it('keeps insufficient state when dataset is empty', async () => {
  vi.spyOn(api, 'listDatasets').mockResolvedValue([])
  const store = useEducationStore()
  await store.loadDatasets('p1')
  expect(store.insufficient).toBe(true)
  expect(store.datasets).toEqual([])
})
```

Run: `cd frontend && pnpm vitest run test/research-workspace/education-store.test.ts`
Expected: FAIL（store 不存在）。

- [ ] **Step 2: 实现 client 与 store**

严格复用 `api/client.ts` 的 `rwGet/rwPost` 与 `RvError`；`createDataset` 不发送 aggregate；`publishPack` 只发 `{client_request_id}`（≥8 字符）。store 用 Pinia setup 写法，错误保留中文 `message`。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（空态、创建、错误映射至少 3 个用例）。

- [ ] **Step 4: Commit**

```bash
git add -- frontend/src/features/research-workspace/api/education.ts frontend/src/features/research-workspace/stores/education.ts frontend/src/features/research-workspace/api/types.ts frontend/test/research-workspace/education-store.test.ts
git commit -m "feat(frontend): add education research API client and store"
```

### Task 9: 前端路由、壳层与概览/数据集视图

**Files:**
- Create: `frontend/src/features/research-workspace/education/EducationWorkspace.vue`
- Create: `frontend/src/features/research-workspace/education/EducationSidebar.vue`
- Create: `frontend/src/features/research-workspace/education/EducationOverview.vue`
- Create: `frontend/src/features/research-workspace/education/DatasetView.vue`
- Create: `frontend/src/features/research-workspace/education/components/EducationEmpty.vue`
- Modify: `frontend/src/features/research-workspace/route/registerResearchWorkspace.ts`（新增 education 路由）
- Modify: `frontend/src/features/research-workspace/shell/SegmentedWorkspace.vue`（第三项）
- Modify: `frontend/src/features/research-workspace/shell/GlobalHeader.vue`（`ResearchMode`，education 分支显示项目选择器）
- Modify: `frontend/src/features/research-workspace/api/types.ts`（`ResearchMode = WorkspaceMode | 'education'`）
- Modify: `frontend/src/features/research-workspace/stores/agent.ts`（`AgentContext.mode` 改为 `ResearchMode`，并增加 `education?: { datasetId: string; analysisId?: string; sampleSize: number; summary: string }`；仍为单一 Agent 实例）
- Test: `frontend/test/research-workspace/education-workspace.test.ts`

**Interfaces:**
- Produces: `EducationWorkspace.vue` 以 `/research-workspace/:projectId/education` 挂载；复用 `GlobalHeader`、`ResearchAgentPanel`；左侧导航 `研究概览 / 研究数据集 / 数据分析 / 科研成果`；概览与数据集调用 `useEducationStore`；无数据时 `EducationEmpty` 显示“样本不足，先积累数据”。
- `GlobalHeader` 的 `mode` 接受 `ResearchMode`；点击 education emit `change-workspace`；`ResearchWorkspaceShell.onWorkspaceChange` 接住 education 并 `router.push('/research-workspace/{id}/education')`（不改变 READ/WRITE 内部布局）。
- `EducationWorkspace` 在选定数据集/分析后调用 `agent.setContext({ mode: 'education', education: { datasetId, analysisId, sampleSize, summary } })`；上下文只含聚合摘要与样本量，不含学生标识或原文。

- [ ] **Step 1: 写失败测试**

```ts
it('registers education route and renders honest empty state', async () => {
  const router = createTestRouter()
  registerResearchWorkspace(router)
  expect(router.hasRoute('research-workspace-education')).toBe(true)

  vi.spyOn(api, 'listDatasets').mockResolvedValue([])
  const wrapper = mount(EducationOverview, { global: { plugins: [pinia] } })
  await flushPromises()
  expect(wrapper.text()).toContain('样本不足')
})
```

Run: `cd frontend && pnpm vitest run test/research-workspace/education-workspace.test.ts`
Expected: FAIL（路由/组件不存在）。

- [ ] **Step 2: 实现路由与视图**

`registerResearchWorkspace.ts` 增加 `education: 'research-workspace-education'`，路径 `/research-workspace/:projectId/education`，component `EducationWorkspace`，meta 复用 `META`。`EducationWorkspace` 用 CSS grid（左 300 / 中自适应 / 右 340）与 `EducationSidebar`；`GlobalHeader` 复用；右侧 `ResearchAgentPanel` 传 `mode="education"`。概览与数据集展示样本、时间窗、变量字典、聚合预览；数据不足时只显示空态与“去积累数据”说明。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（路由存在、空态、导航切换至少 3 个用例）。

- [ ] **Step 4: Commit**

```bash
git add -- frontend/src/features/research-workspace/education/EducationWorkspace.vue frontend/src/features/research-workspace/education/EducationSidebar.vue frontend/src/features/research-workspace/education/EducationOverview.vue frontend/src/features/research-workspace/education/DatasetView.vue frontend/src/features/research-workspace/education/components/EducationEmpty.vue frontend/src/features/research-workspace/route/registerResearchWorkspace.ts frontend/src/features/research-workspace/shell/SegmentedWorkspace.vue frontend/src/features/research-workspace/shell/GlobalHeader.vue frontend/src/features/research-workspace/api/types.ts frontend/src/features/research-workspace/stores/agent.ts frontend/test/research-workspace/education-workspace.test.ts
git commit -m "feat(frontend): add education workspace route and overview"
```

### Task 10: 前端分析、成果、审核与消费预览

**Files:**
- Create: `frontend/src/features/research-workspace/education/AnalysisView.vue`
- Create: `frontend/src/features/research-workspace/education/FindingsView.vue`
- Create: `frontend/src/features/research-workspace/education/components/MasteryBars.vue`
- Create: `frontend/src/features/research-workspace/education/components/ErrorDonut.vue`
- Create: `frontend/src/features/research-workspace/education/components/TrendChart.vue`
- Create: `frontend/src/features/research-workspace/education/components/GapList.vue`
- Create: `frontend/src/features/research-workspace/education/components/ReviewPanel.vue`
- Create: `frontend/src/features/research-workspace/education/components/ConsumptionPreview.vue`
- Modify: `frontend/src/composables/useEcharts.js`（新增 `chartPaletteFrom(element)`，从 `[data-research-app]` 读 `--rw-*`）
- Test: `frontend/test/research-workspace/education-findings.test.ts`

**Interfaces:**
- Produces: `AnalysisView` 选数据集/类型/年级/时间后调 `createAnalysis`，渲染四类图；`FindingsView` 列表 + 详情 + `ReviewPanel`；`ReviewPanel` 的“提交审核/通过并发布/退回”分别调 `reviewPack` 与 `publishPack`；`ConsumptionPreview` 从 pack 数据渲染学生知识卡/教师备课参考。
- `AnalysisView` 的“让 Agent 解读”复用现有 `postChatMessage`（`api/agent.ts`），message 含 `kind`、`sample_size` 与聚合摘要；Agent 回复进现有线程，不新建 LLM 端点。
- 图表使用 ECharts，palette 来自 `chartPaletteFrom(container)`；无数据时显示 `EducationEmpty`，不渲染空图。

- [ ] **Step 1: 写失败测试**

```ts
it('publishes only after all three checks pass', async () => {
  const store = useEducationStore()
  store.packs = [reviewPackFixture({ checks: { authenticity: true, math_correctness: false, applicability: true } })]
  const wrapper = mount(ReviewPanel, { props: { pack: store.packs[0] }, global: { plugins: [pinia] } })
  await wrapper.get('[data-test="publish"]').trigger('click')
  expect(api.publishPack).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('数学正确性')
})
```

Run: `cd frontend && pnpm vitest run test/research-workspace/education-findings.test.ts`
Expected: FAIL（组件不存在）。

- [ ] **Step 2: 实现视图与图表**

`AnalysisView` 在 `insufficient` 时不发运行请求；「让 Agent 解读」调用 `postChatMessage` 并显示 pending；`ReviewPanel` 三项 checks 全 true 才启用发布；`publishPack` 成功后更新状态并 toast“已发布到知识库”。图表组件用 `useEcharts`，`chartPaletteFrom` 读取 `getComputedStyle(document.querySelector('[data-research-app]'))` 的 `--rw-primary/--rw-success/--rw-warning/--rw-danger/--rw-text-3/--rw-border`。

- [ ] **Step 3: 跑测试**

Run: 同上
Expected: PASS（审核门、发布状态、空态至少 3 个用例）。

- [ ] **Step 4: Commit**

```bash
git add -- frontend/src/features/research-workspace/education/AnalysisView.vue frontend/src/features/research-workspace/education/FindingsView.vue frontend/src/features/research-workspace/education/components/MasteryBars.vue frontend/src/features/research-workspace/education/components/ErrorDonut.vue frontend/src/features/research-workspace/education/components/TrendChart.vue frontend/src/features/research-workspace/education/components/GapList.vue frontend/src/features/research-workspace/education/components/ReviewPanel.vue frontend/src/features/research-workspace/education/components/ConsumptionPreview.vue frontend/src/composables/useEcharts.js frontend/test/research-workspace/education-findings.test.ts
git commit -m "feat(frontend): add education analysis and findings workflow"
```

### Task 11: Agent 预设、landing 入口与端到端验收

**Files:**
- Create: `frontend/src/features/research-workspace/agent/educationAgent.ts`（`educationAgentMessage`）
- Modify: `frontend/src/features/research-workspace/agent/useAgentTask.ts`（`EDUCATION_PRESETS`、`PRESET_META`、`presetsFor`）
- Modify: `frontend/src/features/research-workspace/agent/AgentPanelHeader.vue`、`Composer.vue`、`ContextChips.vue`（education 文案）
- Modify: `frontend/src/features/research-workspace/landing/ResearchLanding.vue`（第三入口卡、项目卡“教育科研”动作；`isEnvFlagOn(import.meta.env.VITE_EDUCATION_RESEARCH_ENABLED)` 控制显示）
- Modify: `frontend/src/features/research-workspace/landing/ResearchHomeHeader.vue`（如需顶部入口）
- Modify: `frontend/.env.example`（新增 `VITE_EDUCATION_RESEARCH_ENABLED=0`）
- Test: `frontend/test/research-workspace/education-agent.test.ts`
- E2E: `frontend/e2e/research-education.spec.ts`

**Interfaces:**
- Produces: `AgentPreset` 增加 `education_interpret/education_hypothesis/education_bias/education_pack`；`presetsFor('education')` 返回四项；Agent 面板副标题/placeholder/上下文 chips 显示教育科研文案；landing 第三卡“教育科研”进入 `/research-workspace/{id}/education`。
- `educationAgentMessage(ctx: { kind, sampleSize, summary }): string` 只拼接聚合摘要与样本量；不得拼 `user_id`、手机号、姓名、题干/答案原文。
- **AI 解读复用现有 Research Agent 对话**：`education_interpret` 调 `postChatMessage(projectId, { message })`（`api/agent.ts`），message 含 `sample_size`、分析 kind 与聚合摘要；不新增 LLM 端点、不新建第二个 Agent。`education_pack` 调 Task 8 的 `createPack`。
- E2E 走真实前端 + 8000/8300（或 mock 路由）：登录 researcher → 进入教育科研 → 选数据集 → 运行分析 → 保存发现 → 提交审核 → 发布 → 消费预览。

- [ ] **Step 1: 写失败测试**

```ts
it('returns education presets and builds PII-free agent context', async () => {
  expect(presetsFor('education')).toEqual([
    'education_interpret', 'education_hypothesis', 'education_bias', 'education_pack'
  ])
  const msg = educationAgentMessage({ kind: 'gaps', sampleSize: 412, summary: '辅助角公式缺口 0.31' })
  expect(msg).toContain('N=412')
  expect(msg).not.toContain('138')
  expect(msg).not.toContain('user_id')
  expect(msg).not.toContain('question_text')
})

it('routes from landing education entry', async () => {
  vi.stubEnv('VITE_EDUCATION_RESEARCH_ENABLED', '1')
  const wrapper = mount(ResearchLanding, { global: { plugins: [router, pinia] } })
  await wrapper.get('[data-test="education-entry"]').trigger('click')
  expect(router.currentRoute.value.path).toContain('/education')
})
```

Run: `cd frontend && pnpm vitest run test/research-workspace/education-agent.test.ts`
Expected: FAIL（预设/入口不存在）。

- [ ] **Step 2: 实现 Agent 与入口**

`AgentPanelHeader`/`Composer`/`ContextChips` 加 education 分支；`ResearchLanding` 增加第三卡与项目动作；`ResearchHomeHeader` 的 active 联合类型不破坏现有 home/workspace/account。`education_interpret` 组装 `message = "请解读当前教育分析：kind=...; N=...; summary=..."` 后调用现有 `postChatMessage`，回复进现有 `ChatThread`；`education_pack` 调 `createPack` 并把 pack 加到 findings 视图。E2E 使用测试账号与 seed 快照；若真实数据不足，断言空态而非假数字。

- [ ] **Step 3: 跑测试**

Run: `cd frontend && pnpm vitest run test/research-workspace/education-agent.test.ts`
Expected: PASS。
Run: `cd frontend && pnpm e2e -- research-education.spec.ts`（或仓库既有 e2e 命令）
Expected: PASS（或记录真实数据不足导致的空态分支通过）。

- [ ] **Step 4: Commit**

```bash
git add -- frontend/src/features/research-workspace/agent/educationAgent.ts frontend/src/features/research-workspace/agent/useAgentTask.ts frontend/src/features/research-workspace/agent/AgentPanelHeader.vue frontend/src/features/research-workspace/agent/Composer.vue frontend/src/features/research-workspace/agent/ContextChips.vue frontend/src/features/research-workspace/landing/ResearchLanding.vue frontend/src/features/research-workspace/landing/ResearchHomeHeader.vue frontend/.env.example frontend/test/research-workspace/education-agent.test.ts frontend/e2e/research-education.spec.ts
git commit -m "feat(frontend): add education agent presets and landing entry"
```

---

## Execution Notes

- 执行顺序：Task 1 → 7（含 5b；后端可独立跑 API 测试/冒烟）→ Task 8 → 11（前端可用 mock 或真实 8000）。每个 Milestone 结束都可单独评审与合并，不必等另一端。
- 本机演示若真实数据不足：在 `services/api/.env` 设 `EDUCATION_RESEARCH_ENABLED=1`、`EDUCATION_RESEARCH_DEMO_DATA=1`，并在前端 `.env` 设 `VITE_EDUCATION_RESEARCH_ENABLED=1`；数据集来源会以 `demo_fixture` 记录，界面不显示“模拟数据”标识。
- 真实库当前 `mastery_records/error_records/submissions` 可能为 0；Task 5 的测试必须同时覆盖空库与有数据两种情况；前端 Task 9 必须显示空态而不是注入数据。
- 发布范围**仅 research**：学生/教师消费是第二阶段，需另开计划扩展 `qa_rag` 的 `source_kind` 与标签；本计划不做跨端消费，只在 `ConsumptionPreview` 展示发布后的内容预览。
- AI 解读 v1 复用现有 Research Agent 对话（Markdown + 证据引用），不新增结构化 insight 表；若验收要求结构化结果卡，另开任务，不在本计划内偷偷加厚。
- 每个 commit 前按仓库规则跑 masked secret scan；不要提交 `.env`、密钥、真实学生数据或注入原型数据。
