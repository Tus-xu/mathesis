# AI 对话学习全链路 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让学生从一道数学题出发，经现有引导式解题、个性化课堂、返回原题、针对性变式与真实判答，形成可持久、可恢复、可追溯的完整学习旅程。

**Architecture:** 在现有 `/api/agent/chat`、`teaching_agent_v1`、课堂生成、smart_quiz、学情服务之上增加轻量 `LearningJourney` 领域与状态协调；不新建平行 RAG/消息表/Agent runtime。前后端通过 journey 快照与 `journey_status` 卡片协作。

**Tech Stack:** FastAPI + SQLAlchemy async + Alembic + PostgreSQL/pgvector；Vue 3 + Pinia + Vite；Playwright；DeepSeek（`deepseek-flash`）。

**Spec:** `docs/superpowers/specs/2026-12-03-ai-learning-journey-design.md`

## Global Constraints

- 新引导会话唯一默认 `teaching_agent_v1`；不得重写其求解、提示词、工具循环、完成判定。
- 不新建第二套 RAG、图谱、消息表、SSE、Agent runtime、模型 provider 或任务框架。
- 所有新表/列 additive；只操作隔离库 `math_arena_journey`，禁止 reset/降级/触碰 `math_arena` 既有用户数据。
- 旅程开关默认关闭；关闭时现有行为零变化。
- 作答前答案/解析不得进入 SSE、消息库、前端状态。
- 学生私有对象必须按认证主体隔离；客户端传入的 ID 一律服务端复核。
- 提交原子路径；不提交密钥/用户原始题/盲题；commit 信息中文或英文均可，末尾加 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。
- 真实证据：命令输出、浏览器截图、network/SSE、DB 前后快照；没有证据不得写 PASS。
- 后端命令：`cd services/api && .venv/Scripts/python.exe -m pytest ...`；lint `ruff check .`。
- 前端命令：`cd frontend && pnpm test` / `pnpm typecheck`；真实 e2e 需 API 8000 + Vite 5176。

## Review Focus

- 未开启旅程的学生发送普通题/历史 TA 会话：不得创建 journey、不得多发卡片、不得改变回答。
- 学生 B 用 A 的 journey/classroom/task/attempt ID 或相同 `idempotency_key`：必须 404/403，不得返回 A 的 payload/result。
- 作答前网络：变式卡 SSE/GET/浏览器状态中不得出现 `answer`/`answer_analysis`。
- 课堂 `ready` 但存在失败页/缺页/`verification.overall=failed`：旅程不得进入 classroom_ready。
- 重复提交同一 `client_attempt_id` 或重复课堂完成：事件、错题、掌握度只生效一次。
- 学生退出/暂停/直接看答案：不得写 completed，也不得写 mastered。

---

### Task 1: Journey 领域模型、迁移、服务与读取 API

**Files:**
- Create: `services/api/app/models/learning_journey.py`
- Modify: `services/api/app/models/__init__.py`
- Create: `services/api/alembic/versions/jrn_001_learning_journey.py`
- Create: `services/api/app/services/learning_journey.py`
- Create: `services/api/app/gateway/journey_router.py`
- Modify: `services/api/app/main.py`（include_router）
- Modify: `services/api/app/config.py`（`learning_journey_enabled: bool = True`）
- Test: `services/api/tests/test_learning_journey_service.py`

**Interfaces:**
- Produces:
  - `LearningJourney`, `JourneyAttempt` ORM models.
  - `async create_journey(db, *, user_id: uuid.UUID, conversation_id: uuid.UUID, tutor_session_id: uuid.UUID | None, problem_text: str, problem_image_ref: dict | None = None, title: str | None = None, evidence: dict | None = None) -> LearningJourney`
  - `async get_owned(db, journey_id: uuid.UUID, user_id: uuid.UUID) -> LearningJourney | None`
  - `async get_latest_for_conversation(db, conversation_id: uuid.UUID, user_id: uuid.UUID) -> LearningJourney | None`
  - `def public_snapshot(journey: LearningJourney, *, classroom_status: str | None = None) -> dict`
  - `async transition(db, journey, *, milestone: str | None = None, status: str | None = None, expected_version: int | None = None, **fields) -> LearningJourney`（版本冲突抛 `JourneyConflict`）
  - `async advance_after_guided(db, *, user_id, tutor_session_id) -> LearningJourney | None`
  - `async bind_classroom(db, journey, session_id: uuid.UUID) -> LearningJourney`
  - `async mark_classroom_ready(db, journey_id: uuid.UUID, *, ready: bool, reason: str | None = None) -> LearningJourney | None`
  - `async complete_classroom(db, journey, *, at: datetime) -> LearningJourney`
  - 路由：`GET /api/journeys/{journey_id}`、`GET /api/journeys/by-conversation/{conversation_id}`、`POST /api/journeys/{journey_id}/pause`、`POST /api/journeys/{journey_id}/exit`。
- `public_snapshot` 键：`journey_id,status,milestone,title,classroom_session_id,classroom_status,can_prepare,can_enter,can_complete,can_variant,can_report,reason,version,created_at,updated_at`；永远不含 `variant.answer`。

- [ ] **Step 1: 写失败测试（模型/状态机/幂等/快照不泄答案）**

```python
async def test_create_and_snapshot_hides_answer(db, student_user):
    j = await create_journey(db, user_id=student_user.id, conversation_id=uuid.uuid4(),
                             tutor_session_id=None, problem_text="解方程 2x+3=7")
    assert j.milestone == "guiding" and j.status == "active"
    j.variant = {"question_text": "变式", "options": ["A.1", "B.2"], "answer": "A"}
    snap = public_snapshot(j)
    assert "answer" not in snap.get("variant", {})

async def test_transition_cas_conflict(db, student_user):
    j = await create_journey(...)
    with pytest.raises(JourneyConflict):
        await transition(db, j, milestone="guided_completed", expected_version=999)
```

- [ ] **Step 2: 运行确认失败**

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_learning_journey_service.py -q`
Expected: FAIL（ImportError/表不存在）。

- [ ] **Step 3: 实现模型+迁移+服务+路由**

模型字段严格按设计文档 5.1；`learning_journeys` 加 `UniqueConstraint("user_id","idempotency_key")` 与部分唯一索引 `uq_journey_active_conversation (conversation_id) WHERE status='active' AND deleted_at IS NULL`。`transition` 用 `select(...).with_for_update()`，校验 `version`，更新后 `version += 1`。迁移 `down_revision="curriculum_001_topic_layer"`，`revision="jrn_001_learning_journey"`。

- [ ] **Step 4: 运行测试与迁移**

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_learning_journey_service.py -q`
Expected: PASS。
Run: `DATABASE_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:54329/math_arena_journey .venv/Scripts/python.exe -m alembic upgrade head`
Expected: `jrn_001_learning_journey` 应用成功。

- [ ] **Step 5: Commit**

```bash
git add services/api/app/models/learning_journey.py services/api/app/models/__init__.py services/api/alembic/versions/jrn_001_learning_journey.py services/api/app/services/learning_journey.py services/api/app/gateway/journey_router.py services/api/app/main.py services/api/app/config.py services/api/tests/test_learning_journey_service.py
git commit -m "feat(journey): add learning journey domain, migration and read API"
```

### Task 2: 聊天入口绑定 journey 与旅程状态卡

**Files:**
- Modify: `services/api/app/gateway/agent_router.py:410-451,1431-1460`
- Modify: `services/api/app/skills/socratic_solver/main.py:478-644,231-381,2331-2353`
- Test: `services/api/tests/test_journey_chat_binding.py`

**Interfaces:**
- Consumes: Task 1 的 `create_journey / get_latest_for_conversation / advance_after_guided / public_snapshot`。
- Produces: `ChatContext.journey_mode: bool = False`、`ChatContext.journey_id: str | None = None`；socratic params 携带 `journey_mode`；SSE 卡片 `{"type":"card","data":{"type":"journey_status","card_type":"journey_status",...snapshot}}`。

- [ ] **Step 1: 写失败测试**

```python
async def test_journey_mode_creates_journey_and_card(...):
    # 调用 socratic run，params={"question":"解方程 2x+3=7","journey_mode":True}
    events = [e async for e in skill.run(params, ctx)]
    cards = [e for e in events if e["type"] == "card" and e["data"].get("card_type") == "journey_status"]
    assert cards and cards[0]["data"]["milestone"] == "guiding"
    j = await get_latest_for_conversation(db, conversation_id, user_id)
    assert j and j.problem_text == "解方程 2x+3=7"

async def test_journey_mode_off_creates_no_journey(...):
    assert await get_latest_for_conversation(...) is None
```

- [ ] **Step 2: 运行确认失败**

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_chat_binding.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现**

`ChatContext` 加字段；`agent_router` 组装 socratic params 时透传 `journey_mode=bool(context.journey_mode)`。`_new_problem(..., journey_mode=False)` 在 TutorSession commit 后创建 journey、`_write_plan_merge` 写 `plan["journey"]={"id":...}`，然后 yield `journey_status` 卡（在 `socratic_start` 之后）。`_followup` 在 TA 事件流结束后，如果 `session.status=="completed"` 且 journey.milestone=="guiding"，调用 `advance_after_guided` 并 yield 更新卡。失败不得阻断原回答（try/except 记录日志，卡片可缺但回答必须成功）。

- [ ] **Step 4: 运行测试与回归**

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_chat_binding.py tests/test_teaching_agent_entry.py tests/test_teaching_agent_engine.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add services/api/app/gateway/agent_router.py services/api/app/skills/socratic_solver/main.py services/api/tests/test_journey_chat_binding.py
git commit -m "feat(journey): bind journey on new problem and emit journey status card"
```

### Task 3: 任务幂等隔离、检索主体 ACL 与 kb scope 收紧

**Files:**
- Modify: `services/api/app/gateway/task_router.py:88-117`
- Modify: `services/api/app/services/task_runner.py:88-115`
- Modify: `services/api/app/kernel/rag.py:153-167,523-709,711-803`
- Modify: `services/api/app/gateway/kb_router.py:388-427`
- Modify: `services/api/app/domains/classroom/rag_orchestrator.py:267-304`（透传 viewer_id）
- Modify: `services/api/app/skills/qa_rag/main.py:192-204`、`services/api/app/skills/smart_quiz/main.py:1598-1605`、`services/api/app/skills/socratic_solver/main.py:5642-5648,8470-8479`（透传 viewer_id）
- Test: `services/api/tests/test_journey_security.py`

**Interfaces:**
- Produces: `RAGPipeline.retrieve(..., viewer_id: uuid.UUID | str | None = None)`；`retrieve_classroom_evidence(plan, *, db, rag=None, viewer_id=None)`；`create_task(..., user_id=...)` 查询带 `user_id`；task_router 对客户端 key 命名空间化 `u:{user_id}:{key}`。
- 规则：viewer 非空时三路 SQL 与 fallback 追加 `or_(KnowledgeDoc.uploader_id.is_(None), KnowledgeDoc.uploader_id == viewer)`；`viewer_id=None` 时 SQL 与现状一致。

- [ ] **Step 1: 写失败测试**

```python
async def test_retrieve_with_viewer_excludes_other_student_private_doc(db):
    # 造 A 私有 doc(scope=student, uploader=A) + B 查询 viewer=B
    res = await rag.retrieve("关键词", db=db, scope="student", viewer_id=B.id)
    assert all(c.doc_id != private_doc.id for c in res.chunks)

async def test_task_idempotency_scoped_by_user(db):
    t1 = await create_task(db, user_id=A, kind="classroom.session", payload={"x":1}, idempotency_key="k")
    t2 = await create_task(db, user_id=B, kind="classroom.session", payload={"x":2}, idempotency_key="k")
    assert t1.id != t2.id

def test_kb_scope_intersection():
    assert intersect_scopes("student", ["student","teacher","research"]) == ["student"]
```

- [ ] **Step 2: 运行确认失败**
- [ ] **Step 3: 实现**（fallback 补齐 scope/content_type/source_kinds/kp/topic/viewer；kb_router 用角色上限交集；注意不改变 `topic_codes=[]` 空集语义）
- [ ] **Step 4: 运行**

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_security.py tests/test_rag_topic_filter.py tests/test_rag_trgm_scope.py tests/test_task_center.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add services/api/app/gateway/task_router.py services/api/app/services/task_runner.py services/api/app/kernel/rag.py services/api/app/gateway/kb_router.py services/api/app/domains/classroom/rag_orchestrator.py services/api/app/skills/qa_rag/main.py services/api/app/skills/smart_quiz/main.py services/api/app/skills/socratic_solver/main.py services/api/tests/test_journey_security.py
git commit -m "fix(security): scope task idempotency and retrieval ACL by principal"
```

### Task 4: 课堂绑定 journey、description 生效、金标就绪门与完成回执

**Files:**
- Modify: `services/api/app/domains/classroom/stage_router.py:1115-1134,2533-2996,2692-2700,3014-3059,3314-3360`
- Modify: `services/api/app/services/task_handlers_classroom.py:55-115`
- Test: `services/api/tests/test_journey_classroom.py`

**Interfaces:**
- Consumes: Task 1 `get_owned / bind_classroom / mark_classroom_ready / complete_classroom`。
- Produces: `SessionCreateRequest.journey_id: UUID | None`、`source_type` 允许 `journey`；`POST /api/classroom/sessions/{id}/complete`；课堂生成结束按金标门更新 journey；handler 校验 course/session owner。

- [ ] **Step 1: 写失败测试**

```python
async def test_create_session_with_journey_binds_and_uses_problem(client, student_token, journey):
    r = await client.post("/api/classroom/sessions", json={"journey_id": str(journey.id), "topic": None, "slide_count": 6, "mode": "topic", "source_type": "journey"})
    sid = r.json()["data"]["session_id"]
    j = await get_owned(db, journey.id, journey.user_id)
    assert j.classroom_session_id == uuid.UUID(sid) and j.milestone == "classroom_pending"

async def test_journey_ready_rejects_failed_pages(...):
    # 构造 verification.per_slide 含 failed → mark_classroom_ready(ready=False) → milestone 仍 classroom_pending

async def test_complete_requires_owner_and_ready(...):
    # 非 owner 404；ready 后 complete 返回服务端 completed_at，重复调用只一次事件
```

- [ ] **Step 2: 运行确认失败**
- [ ] **Step 3: 实现**
  - create_session：校验 journey 归属；`topic = req.topic or journey.problem_text`；`description` 写入 `source_ref`；`source_ref["journey_id"]`；commit 后 `bind_classroom`。
  - `_gen_outline` 调用传 `description=req.description or ...`。
  - 生成结束：计算 `journey_ready`（status ready、无 failed 页、页数齐、overall != failed），调用 `mark_classroom_ready`；未过门则 milestone 保持 pending 并写 reason。
  - `complete`：owner、status ready；服务端 `datetime.now(UTC)`；`complete_classroom`；`LearningEventBus.emit` 键 `journey:{id}:classroom_completed`；返回快照。
  - handler：course.user_id 与 session.user_id 必须等于 task.user_id，否则 failed。
- [ ] **Step 4: 运行测试与回归**

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_classroom.py tests/test_classroom_history.py tests/test_classroom_rag_orchestrator.py tests/test_task_handlers_ext.py -q`

- [ ] **Step 5: Commit**

```bash
git add services/api/app/domains/classroom/stage_router.py services/api/app/services/task_handlers_classroom.py services/api/tests/test_journey_classroom.py
git commit -m "feat(journey): bind classroom to journey with server-side completion receipt"
```

### Task 5: 旅程变式、服务端判答、学习事件与报告

**Files:**
- Modify: `services/api/app/skills/smart_quiz/main.py:2026-2140`（`context_block` + `generate_journey_variant`）
- Create: `services/api/app/gateway/journey_practice_router.py`
- Modify: `services/api/app/main.py`（include_router）
- Test: `services/api/tests/test_journey_practice.py`

**Interfaces:**
- Produces:
  - `SmartQuizExecutor.generate_journey_variant(question: str, ctx: SkillContext, *, context_block: str = "") -> tuple[dict | None, list[str]]`
  - `POST /api/journeys/{id}/variant` → `{question_text, options, difficulty, verified, source}`（无 answer/analysis）
  - `POST /api/journeys/{id}/attempts` body `{answer, client_attempt_id}` → `{verdict, score, method, explanation, error_recorded}`
  - `GET /api/journeys/{id}/report` → `{journey_id,title,stages,evidence,classroom,attempt,events,caveats}`
- 判答复用 `app.gateway.student_router._match_choice` 与 `app.providers.sandbox.check_equivalence`；错题复用 `_upsert_error_record`；事件键 `journey:{id}:attempt:{attempt_id}`。

- [ ] **Step 1: 写失败测试**

```python
async def test_variant_response_hides_answer(client, student_token, journey_completed):
    r = await client.post(f"/api/journeys/{journey_completed.id}/variant")
    item = r.json()["data"]
    assert "answer" not in item and "answer_analysis" not in item
    j = await get_owned(db, journey_completed.id, journey_completed.user_id)
    assert j.variant["answer"]

async def test_attempt_idempotent_and_grades(client, student_token, journey_with_variant):
    body = {"answer": "A", "client_attempt_id": "c1"}
    r1 = await client.post(f"/api/journeys/{jid}/attempts", json=body)
    r2 = await client.post(f"/api/journeys/{jid}/attempts", json=body)
    assert r1.json()["data"]["verdict"] == r2.json()["data"]["verdict"]
    assert (await count_events(db, jid)) == 1
```

- [ ] **Step 2: 运行确认失败**
- [ ] **Step 3: 实现**
  - 变式生成需要 `SkillContext`：`llm=await get_model_router_for_user(user_id, db)`、`rag=get_rag_pipeline()`；从 registry 取 `smart_quiz`。`context_block` 拼接 journey 的原题、课堂 citations、学生缺口摘要。
  - 答案只写 `journey.variant`，SSE/响应不含。
  - attempt：先查 `JourneyAttempt(journey_id, client_attempt_id)`；存在直接返回；插入后判答；更新 `journey.attempt` 与 milestone=`completed`；错误时 `_upsert_error_record`；事件 emit；返回解析（提交后才给）。
  - 报告只聚合真实字段，含 `caveats`（BKT-lite、课堂完成≠掌握、向量降级如适用）。
- [ ] **Step 4: 运行**

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_practice.py tests/test_learning_events_backflow.py -q`

- [ ] **Step 5: Commit**

```bash
git add services/api/app/skills/smart_quiz/main.py services/api/app/gateway/journey_practice_router.py services/api/app/main.py services/api/tests/test_journey_practice.py
git commit -m "feat(journey): add grounded variant, server-side grading and report"
```

### Task 6: 教材共享元数据修复（数据）

**Files:**
- Create: `services/api/alembic/versions/jrn_002_textbook_shared_meta.py`
- Create: `services/api/scripts/refresh_foundation_snapshot_meta.py`
- Test: `services/api/tests/test_journey_knowledge_visibility.py`

**Interfaces:**
- 迁移：对 `knowledge_docs` 中 `source_type IN ('textbook','TEXTBOOK')` 且 `meta->>'shared'` 为空的行写 `meta = meta || '{"shared": true}'`；down 移除该键。
- 脚本：重写 `foundation/knowledge/snapshot/knowledge_docs.jsonl.gz` 的 `meta.shared=true`，并更新 `MANIFEST.json` 的 `sha256/bytes/rows`。

- [ ] **Step 1: 写失败测试**

```python
async def test_textbook_docs_visible_to_student_scope(db):
    res = await rag.retrieve("函数 单调性", db=db, scope="student", content_type="textbook")
    assert res.chunks, "教材切片应可被学生 scope 检索到"
```

- [ ] **Step 2: 运行确认失败（隔离库）**
- [ ] **Step 3: 实现迁移与脚本；在隔离库执行 `alembic upgrade head` 与脚本**
- [ ] **Step 4: 运行**

Run: `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_knowledge_visibility.py tests/test_restore_knowledge_foundation.py -q`

- [ ] **Step 5: Commit**

```bash
git add services/api/alembic/versions/jrn_002_textbook_shared_meta.py services/api/scripts/refresh_foundation_snapshot_meta.py services/api/tests/test_journey_knowledge_visibility.py foundation/knowledge
git commit -m "fix(knowledge): make licensed textbook slices shared to student scope"
```

### Task 7: 前端旅程开关、状态卡、变式与报告 UI

**Files:**
- Modify: `frontend/src/components/chat/ChatInput.vue:72-134`
- Modify: `frontend/src/pages/student/DialogView.vue:103-158,203-214,447-473`
- Modify: `frontend/src/composables/useChat.js:466-499`
- Create: `frontend/src/components/chat/JourneyStatusCard.vue`
- Modify: `frontend/src/components/chat/messageModel.js:434-444`
- Modify: `frontend/src/components/chat/MessageBubble.vue:97-307`
- Create: `frontend/src/api/journey.js`
- Test: `frontend/test/journeyCard.test.ts`、`frontend/test/journeyPayload.test.ts`

**Interfaces:**
- Consumes: Task 2/4/5 的 API 与 `journey_status` 卡。
- Produces: `v-model:journey`；localStorage key `ma_learning_journey`；发送优先级 `journey > guided > skillStore`；payload `context.journey_mode=true`；卡组件事件 `prepare/enter/complete/variant/submit/report/pause/exit`。

- [ ] **Step 1: 写失败测试**（`journeyPayload.test.ts` 断言 journey 开时 `skills=["socratic"]` 且 `context.journey_mode===true`；`journeyCard.test.ts` 断言卡片阶段文案与按钮可见性）
- [ ] **Step 2: 运行确认失败** `cd frontend && pnpm test -- journey`
- [ ] **Step 3: 实现**
  - 开关加在 `.ci-guide` 行；开启时 guided 呈受控选中；关闭恢复 `ma_guided_solving`。
  - `JourneyStatusCard` 挂载后 `GET /api/journeys/{id}` 每 4s 轮询（milestone 非终态），卸载清理；按钮按 `can_*` 显示；错误用文字。
  - `prepare` → `POST /api/classroom/sessions {journey_id, source_type:"journey", slide_count:6, mode:"topic"}`；`enter` → `router.push('/dual/'+sid+'?journey_id='+id+'&return='+encodeURIComponent('/dialog/'+cid))`。
  - `variant` → `POST /journeys/{id}/variant` → 卡内渲染题干/选项；`submit` → `POST /journeys/{id}/attempts` → 展示 verdict/解析；`report` → `GET /journeys/{id}/report` → 卡内展开。
  - 防止 guided 误点亮：`hasSocraticMessage` watch 在 `journeyMode` 为真时不自动打开 guided。
- [ ] **Step 4: 运行** `cd frontend && pnpm test -- journey && pnpm typecheck`
- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/chat/ChatInput.vue frontend/src/pages/student/DialogView.vue frontend/src/composables/useChat.js frontend/src/components/chat/JourneyStatusCard.vue frontend/src/components/chat/messageModel.js frontend/src/components/chat/MessageBubble.vue frontend/src/api/journey.js frontend/test/journeyCard.test.ts frontend/test/journeyPayload.test.ts
git commit -m "feat(journey): add journey toggle, status card, variant and report UI"
```

### Task 8: 课堂页返回原对话与完成本课

**Files:**
- Modify: `frontend/src/pages/student/DualView.vue:1283-1288,1333-1341,2129-2143`
- Test: `frontend/test/journeyDualView.test.ts`

**Interfaces:**
- Consumes: Task 4 `POST /api/classroom/sessions/{id}/complete`；路由 query `journey_id`、`return`。
- Produces: 顶栏“返回原对话”按钮（仅 journey 参数存在时显示）；“完成本课”按钮；完成后显示服务端时间并跳回原对话。

- [ ] **Step 1: 写失败测试**（解析 query、按钮可见性、完成调用参数）
- [ ] **Step 2: 运行确认失败**
- [ ] **Step 3: 实现**：`onMounted` 读取 `route.query.journey_id/return`；`returnToDialog()` → `router.push(return || '/dialog')`；`completeClassroom()` → POST complete，成功后 `returnToDialog()`；原有 `goHome/goBack` 保留。
- [ ] **Step 4: 运行** `cd frontend && pnpm test -- journeyDualView && pnpm typecheck`
- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/student/DualView.vue frontend/test/journeyDualView.test.ts
git commit -m "feat(journey): return to original dialog and complete classroom"
```

### Task 9: 真实链路集成脚本、浏览器盲测与视觉验收

**Files:**
- Create: `frontend/e2e/journey-blind-2026-12-03.mjs`
- Create: `services/api/scripts/journey_smoke.py`
- Create: `docs/superpowers/evidence/learning-journey-2026-12-03/README.md`
- Create: `docs/superpowers/evidence/learning-journey-2026-12-03/visual-review.md`

**Interfaces:**
- 脚本读取环境变量 `JOURNEY_STUDENT_PHONE`、`JOURNEY_STUDENT_B`，不得硬编码答案；盲题在运行时由测试者提供（本会话使用未见题）。
- 截图命名 `NN-stage-*.png`；同时保存 `console.log`、network JSON、journey 快照 JSON。

- [ ] **Step 1: 写 smoke 脚本**：登录 A → 开旅程 → 发题 → 跟随后端引导真实作答（用模型输出决定下一步，不写死选项）→ 准备课堂 → 等 ready → 进入 → 完成 → 返回 → 变式 → 先错后对 → 报告；B 尝试读 A 资源断言 404。
- [ ] **Step 2: 运行 smoke**：`cd services/api && .venv/Scripts/python.exe scripts/journey_smoke.py` → 输出各阶段 PASS/FAIL 与 ID。
- [ ] **Step 3: 写 Playwright 脚本并运行**：`cd frontend && E2E_MOCK=0 node e2e/journey-blind-2026-12-03.mjs`（手动起 8000/5176）→ 生成截图与证据。
- [ ] **Step 4: 逐图视觉审查**：用 Read 打开每张 PNG，按 06 册字段记录到 `visual-review.md`；失败项修复后重跑。
- [ ] **Step 5: Commit**

```bash
git add frontend/e2e/journey-blind-2026-12-03.mjs services/api/scripts/journey_smoke.py docs/superpowers/evidence/learning-journey-2026-12-03
git commit -m "test(journey): add real-stack blind run and visual evidence"
```

### Task 10: 文档、回归与收尾

**Files:**
- Modify: `docs/superpowers/specs/2026-12-03-ai-learning-journey-design.md`（已知限制/证据回填）
- Create: `docs/superpowers/evidence/learning-journey-2026-12-03/acceptance-matrix.md`

- [ ] **Step 1: 跑后端相关测试** `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_learning_journey_service.py tests/test_journey_chat_binding.py tests/test_journey_security.py tests/test_journey_classroom.py tests/test_journey_practice.py tests/test_teaching_agent_entry.py tests/test_teaching_agent_engine.py tests/test_rag_topic_filter.py -q`
- [ ] **Step 2: 跑前端测试与构建** `cd frontend && pnpm test -- journey && pnpm typecheck && pnpm build`
- [ ] **Step 3: 写 Acceptance Matrix**（PR-01..PR-15/UI-01/UI-02 映射到证据；未过项 BLOCKED）
- [ ] **Step 4: Commit**（仅相关路径）
