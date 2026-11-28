# 学生端单 Agent 工具循环 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有 `agent_router → _reply_events → envelope` 主链路内，落地一个 `student_agent` 单 Agent 工具循环编排器，模型自主决定教学与工具调用，程序只保留四类护栏；新会话灰度、旧会话冻结。

**Architecture:** 新增 `services/api/app/agent/` 逻辑包；`StudentAgentExecutor` 实现现有 `SkillExecutor` 协议，网关按 `conversations.agent_engine` 分流；工具为薄适配器（复用 RAG/学情/错题/任务/socratic）；写操作走独立 DB session + DB 幂等 + 确认门；事件在 `_reply_events` 加 `tool_call/tool_result/plan` 加法分支。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy async / Alembic / Pydantic；Vue 3 + Vitest + Playwright；pytest；uv；pnpm。

**Spec:** `docs/superpowers/specs/2026-11-29-student-agent-kernel-design.md`（含 §3.11 R1–R9 裁决）

## Global Constraints

- Python 包管理 `uv`，Node/前端 `pnpm`；禁止 `pip`/`npm`/`yarn`。
- **本机注意**：`uv` 缓存目录损坏（os error 183），执行器统一用 `services/api/.venv/Scripts/python.exe -m pytest ...` / `-m alembic ...`（等价于 `uv run`）。Postgres 由本地容器 `zxsy-postgres`(pg15) 提供，端口 54329。
- `services/api` Python ≥ 3.11；`services/teacher-platform` Python 3.12。
- 数据库变更只用 Alembic；**禁止** `Base.metadata.create_all`。
- **禁止**第二套对话运行时 / 第二套 SSE / 第二套技能注册表 / 第二套消息表。
- 决策层归模型；程序只保留：身份与隔离、写正确性（幂等/单轮写预算/版本）、资源与停止、回执可查。
- 数学复算本期不实现：`math.verify_step` 恒返回 `{"status":"unavailable"}`。
- 旧事件名、错误码（49901/40901/42901…）、`X-Idempotent-Replay` 头、`_reply_events` 的 commit/终态顺序**不改**。
- 所有密钥仅从环境变量读取；**禁止**写入源码/日志/文档/commit。`.env` 已 gitignore。
- 提交原子：`git add -- <明确路径>`；禁止 `git add .`；提交前做 masked secret scan。
- 默认开关关闭：`STUDENT_AGENT_ENABLED=0`。

## Review Focus

1. **regenerate 时模型改写参数导致重复写** —— 期望：不新增写入，回放既有回执。测试放 T4/T11。
2. **停止/断连发生在写工具中途** —— 期望：无半写、无孤儿账单。测试放 T4/T9。
3. **`knowledge.retrieve` 跨学生召回** —— 期望：B 检索不到 A 上传资料。测试放 T5。
4. **新事件名被网关静默丢弃** —— 期望：`tool_call/tool_result` 透传并落 envelope。测试放 T11/T12。
5. **`meta.skill=student_agent` 使 socratic 卡片/状态 UI 失效** —— 期望：卡片按 card_type 正常渲染。测试放 T12 + 视觉验收 T15。
6. **provider 不支持原生 function calling** —— 期望：回退结构化工具结果消息，同一执行器。测试放 T2/T9。

---

## 文件结构（创建 / 修改）

**创建**
- `services/api/app/agent/__init__.py`
- `services/api/app/agent/contracts.py` — ActorContext / FocusRef / TurnPlan / ToolInvocation / ToolReceipt
- `services/api/app/agent/context.py` — `build_turn_context(...)` 组装 AgentTurnContext
- `services/api/app/agent/tools/base.py` — `StudentTool` 协议 + `StudentToolRegistry` + `ToolResult`
- `services/api/app/agent/tools/catalog.py` — 注册默认工具集
- `services/api/app/agent/tools/learner.py` / `knowledge.py` / `practice.py` / `errors.py` / `tutor.py` / `tasks.py`
- `services/api/app/agent/loop.py` — `run_agent_loop(...)`
- `services/api/app/agent/orchestrator.py` — `StudentAgentExecutor`
- `services/api/app/agent/ledger.py` — `ToolInvocationRepo`（DB 幂等）
- `services/api/alembic/versions/xxxx_student_agent_engine.py`
- `services/api/alembic/versions/xxxx_tool_invocation_unique.py`
- 测试：`services/api/tests/test_agent_contracts.py`、`test_agent_tools.py`、`test_agent_loop.py`、`test_student_agent_integration.py`、`test_agent_ledger.py`、`tests/security/test_student_agent_isolation.py`、`tests/eval/test_student_agent_golden.py`
- `frontend/test/student/agentToolEvents.test.ts`、`frontend/e2e/student-agent-golden.spec.ts`

**修改**
- `services/api/app/providers/{base,deepseek,spark,router}.py`（R1）
- `services/api/app/skills/registry.py`（注册）
- `services/api/app/kernel/router.py:573-585`（过滤 `engine_only`）
- `services/api/app/gateway/agent_router.py`（引擎分流 :537，建立点 :743/:2946，事件分支 :1504，regenerate/edit :2150/:2458）
- `services/api/app/models/conversation.py`（两列）
- `services/api/app/config.py`（flags）
- `frontend/src/components/chat/messageModel.js`、`MessageBubble.vue`

---

## Task 0：P0 基线与可行性验证（无产品代码）

**Files:** Create `docs/superpowers/plans/baseline_manifest.json`

- [ ] **Step 1: 记录基线清单** — commit、`uv.lock`/`pnpm-lock.yaml` hash、模型/场景配置（不含密钥）、`STUDENT_AGENT_ENABLED`、DB 版本头（`uv run alembic current`）、当前 `agent_engine` 无此列。
- [ ] **Step 2: 旧测试全绿** — `cd services/api && .venv/Scripts/python.exe -m pytest tests/test_m2_chat_refactor.py tests/test_butler_*.py -q`；`cd frontend && pnpm test`。**任一失败先修环境，不进入下一步。**（`tests/unit` 目录不存在，实际测试在 `tests/`。）
- [ ] **Step 3: provider function-calling 实测** — 写 `services/api/scripts/probe_fc.py`，用 `get_model_router().chat(messages, functions=[...], scene="student_agent")` 对 `deepseek-v4.1-flash` 发一次带 2 个工具的单轮；断言返回 `tool_calls` 且能拿到 `id`（若拿不到，记录并启用 R1 fallback 分支）。
- [ ] **Step 4: 两用户 ACL 实测** — 用测试库造 A/B 两生 + A 上传一条 `scope=student` 资料，调用 `RAGPipeline.retrieve`，断言 B 检索不到（当前预期**失败**，作为 P3 修复前基线，记录为已知债务）。
- [ ] **Step 5: socratic 委托边界** — 读 `socratic_solver/main.py` 的 `run()` 入口与 commit 点，写 `docs/.../socratic-delegate-notes.md` 记录其流内 commit 位置与是否自发 SSE（预期：不 yield meta/done，但会 commit `plan`）。
- [ ] **Step 6: 截图基线** — 用现状跑 3 条代表会话（引导/答疑/出题），存 `frontend/e2e/visual_acceptance/baseline/*.png`。
- [ ] **Step 7: Commit** — `git add -- docs/superpowers/plans/baseline_manifest.json docs/.../socratic-delegate-notes.md`（截图如纳入则一并；否则保留工作区）。

> P0 退出门：旧测试全绿 + provider FC 结论 + ACL 基线 + 委托边界结论 + 截图基线。安全关键失败阻断 P1。

---

## Task 1：契约数据类

**Files:** Create `services/api/app/agent/__init__.py`, `services/api/app/agent/contracts.py`; Test `services/api/tests/test_agent_contracts.py`

**Interfaces:**
- Produces: `ActorContext(user_id:str, role:str, workspace:str, conversation_id:str, engine:str, trace_id:str)`；`FocusRef(kind:str, id:str, revision:str|None, source_message_id:str|None)`；`ToolInvocation(run_id,tool_call_id,tool,version:int,args:dict,idempotency_key,target:FocusRef|None)`；`ToolReceipt(status:str, result_ref:dict|None, error:str|None, evidence_refs:list, side_effect_ref:str|None)`；`TurnPlan(object:FocusRef, steps:list[dict])`。全部 Pydantic v2 `BaseModel`，`status` 为 Literal。

- [ ] **Step 1: 写失败测试** — 断言 `ToolReceipt(status="completed").status=="completed"`；`ToolReceipt(status="bogus")` 抛 `ValidationError`；`FocusRef(kind="problem",id="p1",revision="1").model_dump()["kind"]=="problem"`。
- [ ] **Step 2: 运行** — `uv run pytest tests/test_agent_contracts.py -q`，预期失败（模块不存在）。
- [ ] **Step 3: 实现 contracts.py** — 按上面签名定义 Pydantic 模型；`ToolReceipt.status: Literal["completed","failed","pending","unknown","cancelled"]`。
- [ ] **Step 4: 运行** — 预期 PASS。
- [ ] **Step 5: Commit** — `git add -- services/api/app/agent/__init__.py services/api/app/agent/contracts.py services/api/tests/test_agent_contracts.py && git commit -m "feat(agent): add turn contracts"`。

---

## Task 2：Provider 工具调用 id 与 tool 消息透传（R1）

**Files:** Modify `services/api/app/providers/base.py`, `providers/deepseek.py`, `providers/spark.py`, `providers/router.py`; Test `services/api/tests/test_provider_tool_thread.py`

**Interfaces:**
- Produces: `ChatResult.tool_calls: list[dict]` 每项含 `{"id","name","arguments"}`；`ChatMessage` 支持 `tool_call_id: str|None`、`tool_calls: list|None`；`ModelRouter.chat(..., functions=...)` 原样透传 assistant `tool_calls` 与 `role="tool"` 消息。

- [ ] **Step 1: 写失败测试** — mock 一个 OpenAI 兼容响应含 `tool_calls:[{"id":"call_1","function":{"name":"x","arguments":"{}"}}]`，断言 `parse_tool_calls` 保留 `id=="call_1"`；构造 `ChatMessage(role="tool", tool_call_id="call_1", content="{}")` 断言可序列化进 payload。
- [ ] **Step 2: 运行** — `uv run pytest tests/test_provider_tool_thread.py -q`，预期 FAIL。
- [ ] **Step 3: 实现** — 在 `base.py:131-155` 的 `parse_tool_calls` 保留 `id`；扩展 `ChatMessage` 字段与 to_payload；`deepseek.py:73,96` / `spark.py:67,85` 组装时带上 `tool_calls` 与 `tool` 消息；`router.py:181` chat 分支透传。**若某 provider 不支持**，实现 `supports_native_tools=False` 标记，loop 走 structured fallback。
- [ ] **Step 4: 运行** — 预期 PASS。
- [ ] **Step 5: Commit** — `git add -- <四文件> tests/test_provider_tool_thread.py && git commit -m "feat(provider): thread tool_call ids and tool messages"`。

---

## Task 3：工具协议与注册表 + 复用 PolicyGate

**Files:** Create `app/agent/tools/base.py`, `app/agent/tools/catalog.py`; Test `tests/test_agent_tools.py`

**Interfaces:**
- Produces: `@dataclass ToolResult(status, data, cards:list[dict], citation:list[dict], error:str|None, object_ref:dict|None)`；`class StudentTool(Protocol)`：`name:str`, `kind:Literal["read","write","internal","task"]`, `requires_confirmation:bool`, `input_schema:type[BaseModel]`, `async def run(ctx:ActorContext, args:BaseModel, db:AsyncSession)->ToolResult`；`StudentToolRegistry.register/get/all_schemas()`；复用 `app.butler.policy.PolicyGate` 做 role/scene/risk 检查。

- [ ] **Step 1: 写失败测试** — 未知工具 `registry.get("nope")` 返回 None；`registry.all_schemas()` 只含 `kind!="internal"` 的公开工具；PolicyGate 对 `kind="write"` 且 `requires_confirmation` 且未确认时返回 deny/reason。
- [ ] **Step 2: 运行** — 预期 FAIL。
- [ ] **Step 3: 实现** — 定义协议/注册表；`all_schemas()` 输出 OpenAI function schema（`{"type":"function","function":{"name","description","parameters"}}`）；write 工具默认 `requires_confirmation=True`。
- [ ] **Step 4: 运行** — 预期 PASS。
- [ ] **Step 5: Commit**。

---

## Task 4：DB 幂等账本（R4）

**Files:** Create `app/agent/ledger.py`, `services/api/alembic/versions/xxxx_tool_invocation_unique.py`; Test `tests/test_agent_ledger.py`

**Interfaces:**
- Produces: `class ToolInvocationRepo`：`async def claim(db, *, user_id, conversation_id, user_client_msg_id, tool, target_ref, args)->tuple[ToolInvocation, bool]`（新建/命中返回 `(row, is_new)`）；`async def complete(db, row, status, result_ref, error=None)`。幂等键 = `sha256(f"{conversation_id}|{user_client_msg_id}|{tool}|{target_key}")`（**不含 args**）。
- 迁移：`tool_invocations` 加唯一约束 `(user_id, idempotency_key)`（若表无 `user_id` 列则 `idempotency_key` 全局唯一；NULL 不参与）。

- [ ] **Step 1: 写失败测试** — 同 `(conv,user_msg,tool,target)` 连续两次 `claim` 第二次 `is_new=False` 且返回同一行；不同 args 仍命中（证明不基于 args）；并发用 `asyncio.gather` 两个 claim 断言只有一行成功插入（唯一约束）。
- [ ] **Step 2: 运行** — 预期 FAIL。
- [ ] **Step 3: 实现 ledger + 迁移** — 用 `INSERT ... ON CONFLICT DO NOTHING` 或捕获 `IntegrityError` 后回查；`claim` 用独立传入的 `db`（调用方传独立 session）。
- [ ] **Step 4: 运行** — 预期 PASS。
- [ ] **Step 5: Commit**。

---

## Task 5：只读工具（learner / knowledge / problem）+ 两用户隔离

**Files:** Create `app/agent/tools/learner.py`, `knowledge.py`; Test `tests/test_agent_tools.py`, `tests/security/test_student_agent_isolation.py`

**Interfaces:**
- Produces: `LearnerGetProfile.run(ctx,args,db)->ToolResult`（data=学情快照）；`KnowledgeRetrieve.run(...)->ToolResult`（data={chunks,sources}, citation=[...]）；`ProblemInspect.run(...)->ToolResult`（data={problem_text, image_ids, revision}）。

- [ ] **Step 1: 写失败测试** — `KnowledgeRetrieve` 调 `RAGPipeline.retrieve` 时**必须**传 `user_id` allowlist；构造 A 上传 `scope=student` 资料后，B 的 retrieve 结果不含 A 的 chunk（先在 `kernel/rag.py` 补 owner 过滤使该测试可过）。
- [ ] **Step 2: 运行** — 预期 FAIL（当前无 owner 过滤）。
- [ ] **Step 3: 实现** — `knowledge.py` 封装 `get_rag_pipeline().retrieve(query, scope="student", ...)`；`kernel/rag.py` 增加 `owner_id`/`uploader` 过滤参数并在 SQL 中生效；`learner.py` 复用 learning_profile 聚合；`problem.py` 复用 socratic 读题解析。
- [ ] **Step 4: 运行** — 预期 PASS（含两用户隔离）。
- [ ] **Step 5: Commit**。

---

## Task 6：写工具 error.save + 确认门

**Files:** Create `app/agent/tools/errors.py`; Test `tests/test_student_agent_integration.py`

**Interfaces:**
- Produces: `ErrorSave`（kind=write, requires_confirmation=True）。`run` 仅在 `args.confirmed is True` 时调用 `student_router._upsert_error_record`（复用），并用 `ToolInvocationRepo` claim/complete；未确认返回 `ToolResult(status="pending", cards=[confirm_card])`。

- [ ] **Step 1: 写失败测试** — 未确认调用返回 pending 且 DB 无 ErrorRecord；确认调用后 DB 仅一条；同 `(conv,user_msg,tool,target)` 重放不再新增。
- [ ] **Step 2: 运行** — 预期 FAIL。
- [ ] **Step 3: 实现** — 独立 session（`async_session_factory()`）内 claim→写入→complete→commit；错误如实 `status="failed"`。
- [ ] **Step 4: 运行** — 预期 PASS。
- [ ] **Step 5: Commit**。

---

## Task 7：learning.record_evidence 原子事件

**Files:** Create `app/agent/tools/learning.py`; Test `tests/test_agent_tools.py`

**Interfaces:**
- Produces: `LearningRecordEvidence`（kind=internal）。仅经 `LearningEventBus.emit` 单一入口写，`kind=internal` 不出现在模型工具目录。

- [ ] **Step 1: 写失败测试** — 断言 emit 次数为 1 且幂等键稳定；同一证据重复提交不新增。
- [ ] **Step 2–5:** 运行失败 → 实现（复用 `event_bus.emit`，不新增写路径）→ 运行 PASS → Commit。

---

## Task 8：tutor 委托工具（socratic）

**Files:** Create `app/agent/tools/tutor.py`; Test `tests/test_agent_tools.py`

**Interfaces:**
- Produces: `TutorStart` / `TutorContinue`（kind="read" 视角，实际委托 socratic 轮次）。`run` 返回 `ToolResult(cards=[...], data={"tutor_session_id","focus":FocusRef})`，**不** yield meta/done，**不**重复落 envelope。

- [ ] **Step 1: 写失败测试** — 用 fake socratic（返回 2 个 card 事件）断言 `ToolResult.cards` 长度 2 且无 `meta/done`；`tutor_session_id` 透传。
- [ ] **Step 2–5:** 失败 → 实现（包装 socratic 轮次入口，收集 card/figure/action，丢弃 meta/done；使用请求 session 复现今日行为）→ PASS → Commit。

---

## Task 9：Agent 循环

**Files:** Create `app/agent/loop.py`; Test `tests/test_agent_loop.py`

**Interfaces:**
- Produces: `async def run_agent_loop(*, ctx:ActorContext, llm, tools:StudentToolRegistry, messages:list, emit:Callable[[dict],Awaitable[None]], max_steps:int=6, max_tool_calls:int=8, allow_write:bool=True) -> None`。产出事件经 `emit({"type":...})`。
- 行为：非流式 `llm.chat(functions=tools.all_schemas())` → 若有 tool_calls，逐个 `emit(tool_call)` → 执行 → `emit(tool_result)` → 回灌 → 继续；给出最终文本时用 `llm.chat_stream(functions=None)` 逐 token `emit(token)`。超预算 → `emit(status)` + 停止。

- [ ] **Step 1: 写失败测试** — fake llm 序列：第 1 次返回 2 个 tool_calls，第 2 次返回文本；断言 emit 顺序含 `tool_call,tool_result,tool_call,tool_result,token`；`allow_write=False` 时 write 工具被拒且发出 `tool_result status=failed`；`max_steps` 触发停止不抛异常；非法工具名 → `tool_result failed`。
- [ ] **Step 2: 运行** — 预期 FAIL。
- [ ] **Step 3: 实现 loop** — 严格预算；每次工具执行前 PolicyGate；写工具用独立 session；`emit` 由 orchestrator 注入为 yield 队列。
- [ ] **Step 4: 运行** — 预期 PASS。
- [ ] **Step 5: Commit**。

---

## Task 10：StudentAgentExecutor + 注册 + engine_only 排除

**Files:** Create `app/agent/orchestrator.py`, `app/agent/context.py`; Modify `app/skills/registry.py:84`, `app/kernel/router.py:573-585`; Test `tests/test_student_agent_integration.py`

**Interfaces:**
- Produces: `StudentAgentExecutor(SkillExecutor)`，`manifest={"id":"student_agent","name":"学生 Agent","version":"0.1.0","routing":"engine_only"}`；`async def run(params, ctx)` 组装 `AgentTurnContext`（复用 `ContextAssembler`+`memory`+画像+附件+`FocusRef`），用 `asyncio.Queue` 把 loop 的 `emit` 转成 `yield`。
- `SkillRegistry.get_manifests_for_routing()` 与 `kernel/router.py` 过滤 `manifest.get("routing")=="engine_only"`。

- [ ] **Step 1: 写失败测试** — 注册后 `get_active_ids()` 含 `student_agent`；`get_manifests_for_routing()` **不含**它；用 fake llm 跑 `executor.run({...})` 收集事件，断言含 `token` 且 `meta` 不由 executor 发。
- [ ] **Step 2: 运行** — 预期 FAIL。
- [ ] **Step 3: 实现 orchestrator/context + 注册 + 过滤**。
- [ ] **Step 4: 运行** — 预期 PASS。
- [ ] **Step 5: Commit**。

---

## Task 11：网关引擎分流 + 事件分支 + regenerate/edit

**Files:** Modify `app/gateway/agent_router.py:537,743-747,1504-1541,2150,2458,2946-2964`; Test `tests/test_student_agent_integration.py`

**Interfaces:**
- `_build_chat_stream` 读 `conversation.agent_engine`；`student_agent` 时构造 `RouteDecision(skill_id="student_agent", params={...context...})` 跳过 precheck/L0/L2；`legacy` 原样。
- `_reply_events` 白名单加 `tool_call/tool_result/plan/degraded` 分支（落 envelope `tool` block）；default 分支改为记日志透传。
- `_build_regenerate_stream`/`_build_edit_stream` 也按 engine 分流；regenerate/edit 模式传 `allow_write=False`。
- 两个建会话点写入 `agent_engine`（仅 `active_role=="student"` 且 flag/比例命中）。

- [ ] **Step 1: 写失败测试** — legacy 会话走原 decision（断言 skill_id 非 student_agent）；`student_agent` 会话走 student_agent；`tool_call` 事件被转发且落 envelope；regenerate 同 user_msg 第二次不新增 ErrorRecord。
- [ ] **Step 2: 运行** — 预期 FAIL。
- [ ] **Step 3: 实现** — 只加分支，不动 commit/终态顺序。输出 guard：在最终 `chat_stream` 的 token 发出前做窗口缓冲清洗（新引擎路径）；partial/stopped 路径维持现状并记录为已知范围外。
- [ ] **Step 4: 运行** — 预期 PASS；再跑 `tests/test_m2_chat_refactor.py` 必须全绿。
- [ ] **Step 5: Commit**。

---

## Task 12：前端工具事件与 socratic 兼容（R2）

**Files:** Modify `frontend/src/components/chat/messageModel.js`, `MessageBubble.vue`; Test `frontend/test/student/agentToolEvents.test.ts`

**Interfaces:**
- `applySseEvent` 增 `tool_call/tool_result/plan` case → `msg.toolCalls[]`；`MessageBubble` 用 `statuses` 折叠面板渲染工具进度；socratic 兼容判定改为 `['socratic_solver','student_agent'].includes(msg.skill)`。

- [ ] **Step 1: 写失败测试** — reducer 收到 `tool_call` 后 `msg.toolCalls` 长度 1；未知事件不报错；`student_agent` 消息仍渲染 socratic 交互卡（组件级断言）。
- [ ] **Step 2: 运行** — `cd frontend && pnpm vitest run test/student/agentToolEvents.test.ts`，预期 FAIL。
- [ ] **Step 3: 实现**。
- [ ] **Step 4: 运行** — 预期 PASS；`pnpm test` 全绿。
- [ ] **Step 5: Commit**。

---

## Task 13：会话列迁移 + 配置开关

**Files:** Create `alembic/versions/xxxx_student_agent_engine.py`; Modify `models/conversation.py`, `config.py`; Test `tests/test_agent_migration.py`

**Interfaces:** `conversations.agent_engine VARCHAR(32) NULL`、`conversations.focus JSONB NULL`；`Settings.student_agent_enabled: bool=False`、`student_agent_percent: int=0`。

- [ ] **Step 1: 写失败测试** — 迁移 up/down 可跑；新会话默认 `agent_engine=None`（=legacy）。
- [ ] **Step 2–5:** 失败 → 实现 → PASS → Commit。

---

## Task 14：classroom.create（P4）

**Files:** Create `app/agent/tools/tasks.py`; Test `tests/test_agent_tools.py`

**Interfaces:** `ClassroomCreate`（kind=task, requires_confirmation=True）；`run(ctx,args,db)`：有 `course_id` → `task_runner.create_task(kind="classroom.session", payload=...)` 返回 `ToolResult(status="pending", object_ref={"task_id":...})`；无 → 列可见课程出澄清卡；无课程 → `status="failed"`。`LessonDeckGenerate` 占位返回 `unavailable`。

- [ ] **Step 1–5:** 失败 → 实现 → PASS（断言真实 Task 行、pending 回执、不伪造 PPTX）→ Commit。

---

## Task 15：E2E + 视觉验收

**Files:** Create `frontend/e2e/student-agent-golden.spec.ts`, `frontend/e2e/visual_acceptance/manifest.json`; Create `docs/superpowers/specs/student-agent-visual-acceptance-report.md`

- [ ] **Step 1: 写 E2E** — 覆盖 G01–G18 可达场景：真实后端（`E2E_MOCK=0`）、每场景四态截图（初始/触发/结果/异常）、并调用测试 API 取 DB 终态写入 `manifest.json`。
- [ ] **Step 2: 运行** — `cd frontend && E2E_MOCK=0 E2E_BASE_URL=... pnpm exec playwright test e2e/student-agent-golden.spec.ts`。
- [ ] **Step 3: 视觉复核** — 我 + 独立子代理逐张打开 `visual_acceptance/<scenario>/*.png`，按 §8.3 六维量表打分；任一 <4 或死卡/假进度 → FAIL 并回退对应任务。
- [ ] **Step 4: 报告** — 写 `visual-acceptance-report.md`（逐图批注 + DB 终态 + console/network 证据）。
- [ ] **Step 5: Commit**。

---

## 执行方式

用户已指定：**Workflow / 子代理驱动**。按 P0 → P1(Task1–4) → P2(Task5–11 引导切片) → P3 → P4 → P5 分批，每批以通过对应测试门为退出门；每批结束跑旧协议回归与视觉门。改动之间不共享文件时并行；`agent_router.py`、`messageModel.js` 等热点文件串行改。
