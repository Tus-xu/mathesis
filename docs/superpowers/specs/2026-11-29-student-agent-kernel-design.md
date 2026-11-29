# 学生端对话内核重构设计：单学生学习 Agent + 工具循环（路线 B）

- 日期：2026-11-29
- 基线：`main@32ec671`
- 状态：**已批准（2026-11-29，用户"批准开工"）**；进入 writing-plans → 实施
- 关联：`docs/superpowers/specs/Mathesis.md`、`docs/superpowers/specs/Mathesis_Agent_Architecture_Review_20261128/`、`D:\zxsyAI对话重构工程书\AI对话架构文档`

---

## 0. 决策摘要

把学生端 AI 对话从"四技能 + 确定性预检 + LLM 意图路由"的多真相流水线，演进为**一个学生 Agent**：一个模型、一个上下文窗口、一个开放式工具循环，由模型自主决定这一轮教什么、怎么教、调哪些工具。它**不新建第二套运行时不落 SSE、不新建第二套技能注册表**，而是作为一个实现现有 `SkillExecutor` 协议的编排器，嵌进现有 `agent_router → _reply_events → envelope` 主链路。

程序只保留四类非智能护栏：**身份与隔离、写正确性（幂等/单轮写预算/版本）、资源与停止、回执可查**。数学复算只留可插拔空位（`math.verify_step` 返回 `unavailable`），本期不实现。

已选定路线：**B 单 Agent 工具循环**（用户 2026-11-29 确认）。A（Prompt-first 薄改）无法解决跨能力组合与五处路由真相；C（LangGraph 重写）违反仓库八条红线且回归风险最高，均不选。

---

## 1. 现状事实（逐文件，证据到 file:line）

> 证据等级：CODE（逐文件读源码），**未 LIVE**（本次分析未起服务、未连真实 DB、未调真实模型）。行号取自当前 HEAD，实现前按符号复核。

### 1.1 入口与协议层

- **唯一 SSE 入口**：`POST /api/agent/chat`（`app/main.py:263` + `app/gateway/agent_router.py:500`）。另有 `/chat/regenerate`、`/chat/edit`、`/chat/stop` 三个分支端点。`student_router.py` 是纯 JSON 写/查入口，全文件无 `text/event-stream`，**不存在第二条对话流**。
- **单一事件翻译**：所有技能只 `yield {type,data}`，由 `_reply_events`（`agent_router.py:1323`）统一翻译为 SSE、统一落 `envelope.blocks`、统一发 citation/badge/title/done；`_sse`（`:3370`）单点格式化。技能被禁止 yield `meta/citation/badge/done`（`skills/base.py:58-75`）。
- **事件白名单是显式 elif**（`agent_router.py:1504-1541`）：仅处理 `error/_result_meta/status/token/thinking/card/action/figure`，**无 default 透传**；`qa_rag` 的 `degraded` 事件（`skills/qa_rag/main.py:220,291`）被静默丢弃。
- **幂等**：不是 `idempotency_key` 字段，而是 `client_msg_id` 成对（user 原值 / assistant `"ai_"+cmid`）+ `messages(conversation_id,client_msg_id)` 唯一约束（`models/message.py:18-19`）+ Redis run 租约 + 历史重放。`idempotency_key` 只在 `agent_run.py:104/115`、`learning_event.py:47`、`task.py:41` 的工具/事件账本里。
- **停止**：本地 `asyncio.Event` + Redis 取消键双通道，终态 `error 49901`（`agent_router.py:2671-2739`）；三端点取消键命名不同（`rg_/edit_/ai_`），`regenerate/edit` 不登记跨进程租约（`:2363-2369,2606-2609`）。
- **输出 guard 在流之后**：`check_output` 在全部 token 已发出后才执行（`:1616-1624`），只清洗 `full_text`，不覆盖 card/action/figure/graph 与 partial/stopped 落库。thinking 原始推理进入 SSE 与历史（`:1521-1524,3488-3489`）。

### 1.2 路由层（本设计的核心治理对象）

四层流水线，优先级自上而下：

1. 显式 `tutor_action` / active TutorSession 粘连（`agent_router.py:923-1062`）——**排在 precheck 之前**，导致引导中"我不想学了 / 打开错题本 / 帮我分析学情"被状态机吞掉（P0-12）。
2. 确定性预检 `run_precheck`（`kernel/precheck.py:227-288`）：情绪 > 考试 > 页面 > 错题本 > 变式，纯本地关键词/正则。
3. L0 slash/承接词（`kernel/router.py:24-87,434-571`）+ L2 Function Calling（`:175-...`）+ L2b 文本分类（`:705-765`）+ L3 置信闸。
4. `chat` 兜底。

同一语义的触发词/正则在**至少 5 处**并存：`precheck.py`、`router.py` L0、L2b prompt、`services/platform_context.py`、`butler/chat_bridge.py`；变式触发词有 3 份（`agent_router.py:3586` 的 `_VARIANT_INTENT_RE` 比 `smart_quiz/main.py:1800-1821` 窄）。
**结论：这五处"路由真相"就是"集成度不好"的根因；新增任何工具都会变成第六处。**

### 1.3 技能层

- 统一协议：`SkillExecutor.run(params:dict, ctx:SkillContext) -> AsyncIterator[dict]`（`skills/base.py:52-74`）。`SkillContext` 已注入 `llm/rag/memory/context_assembler/db/user_id/...`（`base.py:15-49`）。
- 四技能：`chat`（兜底 + 管家直查 + 唯一写点 `_add_error_book`）、`qa_rag`（RAG 引用）、`smart_quiz`（生成 + 质检，判分在前端/后端 practice）、`socratic_solver`（9989 行，全教学状态在 `TutorSession.plan` JSONB，流内多次 commit）。
- **双向耦合**：socratic → `smart_quiz.run` 同 ctx 嵌套执行（`socratic_solver/main.py:440-461`）；smart_quiz → socratic 的 `figures/prompts` 配图。`recent_seed_question` 反向依赖 smart_quiz 并解析 `Message.envelope`。
- 注册：`registry.register_builtin_skills()` 静态注册四技能（`skills/registry.py:84-95`），`sync_to_db` upsert `skills` 表；L2 FC 依赖 manifest。

### 1.4 模型网关

- `ModelRouter.chat(messages, functions=..., scene=...)` **非流式支持 tools**（`providers/router.py:181-...`）；`chat_stream` **不支持** `functions`（`:385`）。`deepseek.py:96` / `spark.py:85` 均把 `functions` 转为 tools 请求。
- 场景化多通道 + 主备降级 + per-user 三层配置；`.env` 实际：`DEEPSEEK_MODEL=deepseek-v4.1-flash`、`ARK_MODEL=deepseek-v4.1-flash`、`ARK_MODEL_MINI=doubao-seed-2.0-mini`、`SPARK_MODEL=doubao-seed-2.0-mini`。
- `ContextAssembler`（`kernel/context.py`）只被 `chat`/`qa_rag` 使用；`socratic/smart_quiz` 各自组装 prompt。RAG 是进程内 `RAGPipeline`（`kernel/rag.py`），**无 uploader/owner 过滤**（跨学生泄露面）。

### 1.5 持久化与学情

- 消息：线性 `parent_id` + `superseded_at` 应用级版本分支；**无活动分支 DB 唯一约束**（`m2_009:74-76` 仅非唯一索引），并发 regenerate/edit/activate 可产生多个活动兄弟。
- `TutorSession`：一题一会话，`plan` JSONB 无 schema 版本（`models/tutor_session.py:53`）。
- 学情：`LearningEvent` 有"总线 emit + socratic 三处直写"双写路径；`MasteryRecord` 有 `student_router` 与 `teacher/grading` 两个写方且非原子。
- 已有 `AgentRun/AgentStep/ToolInvocation` 三表 + 迁移（`models/agent_run.py`、`m2_018`），**可复用为工具调用账本与 DB 幂等**。

### 1.6 Butler v2（工具运行时）可复用性

- 机制层可复用：`ToolDefinition` + `ToolRegistry` + `PolicyGate`（十步）+ `ButlerExecutor`（超时/幂等/账本）+ `AgentRun` 账本（`butler/registry.py:55-127`、`policy.py:89-211`、`executor.py:94-274`、`runtime.py:82-217`）。
- 编排层不可直接复用：只有一次 planner、工具结果不回灌、无流式 tool_call/tool_result、无会话检查点、WRITE 幂等只在进程内 dict、`ContextAssembler` 不读 `conversation_id`、`ButlerRequest` 不带附件/页面/选区/tutor 状态。
- 默认关闭：`.env BUTLER_V2_ENABLED=false`。

### 1.7 相邻能力（PPT / 课堂）

- `classroom.session` 真实存在（Task kind + `stage_router` 生成 JSON 课件），但**产出是 JSON 幻灯片不是 PPTX**，且只接受 `course_id`。
- 真 PPTX 在 `teacher-platform(8100) ppt_v2`（taskiq/Valkey → 8200 → MinIO），**仅教师鉴权、无学生创建入口、无 8000→8100 桥**。学生对话发起 PPT 缺 6 层，本期只留工具位与契约。

### 1.8 前端

- `sse.js` 未知事件原样透传；`messageModel.applySseEvent` 未知事件静默忽略、未知 block 占位不白屏；`MessageBubble.vue` 用 `card_type` 200 行 `v-else-if` 链分发（27 种），**无注册表**；`msg.skill==='socratic_solver'` 驱动 socratic UI（`MessageBubble.vue:43,399`）。
- `DialogView`/`DualView` 两套动作映射（DualView 只绑 6 个事件，对象类 action 静默无反应）。

---

## 2. 目标 / 非目标 / 反目标

**目标**
1. 一个学生 Agent 统一负责学生可见的教学决策，跨能力组合（引导→查教材→出变式→建议错题→发起课堂）在同一轮或相邻轮自然发生。
2. 决策层完全由模型决定；不存在"关键词表替模型做教学判断"。
3. 保留并复用 SSE 契约、envelope、停止、幂等、学情写闭环、16 种交互卡片、RAG、任务底座。
4. 对将来"对话内生成双师课堂 PPT"只新增工具与契约，不新增对话栈。
5. 全套验证：单元 / 契约 / 集成 / 真实模型 / 真实浏览器 / **视觉逐张验收** / DB 终态。

**非目标（本期不做）**
- 不实现 SymPy/数值复算；`math.verify_step` 仅空接口。
- 不实现学生端 PPTX 生成（只留 `lesson.deck.generate` 工具位与 `classroom.create` 真任务）。
- 不重写 `socratic_solver`（先"委托为工具"，后续再抽纯函数）。
- 不迁移历史会话数据；旧会话固定旧引擎。
- 不新建第二套对话服务 / 消息表 / 技能注册表。

**反目标（即使能跑也算失败）**
- 出现模型自报 `user_id`、跨用户检索、未确认的持久写入。
- 同一用户消息产生两条活动 assistant、一次写入重复两次。
- 新引擎改变旧事件名/envelope/49901 语义导致旧前端丢内容。
- 用截图替代 DB 断言，或"看起来对"就判通过。

---

## 3. 架构（逻辑模块，非新增部署）

```mermaid
flowchart TD
  UI[DialogView / DualView / 既有卡片] --> GW[agent_router / _reply_events 不变]
  GW --> PICK{会话引擎?}
  PICK -->|legacy 旧会话| OLD[原四技能+precheck 冻结]
  PICK -->|student_agent 新会话| ORCH[StudentAgentExecutor]
  ORCH <--> CTX[AgentTurnContext: FocusRef + 记忆 + 画像 + 附件 + allowlist]
  ORCH --> LOOP[Agent Loop：模型↔工具 多步]
  LOOP --> TR[Tool 目录 + Policy + DB 账本]
  TR --> T[tutor.* 委托 socratic 状态机]
  TR --> K[knowledge.retrieve → 现有 RAG]
  TR --> Q[practice.* / error.save / learning.record_evidence]
  TR --> J[classroom.create → 现有 Task]
  ORCH --> PROJ[现有 envelope / SSE 投影]
  PROJ --> GW
```

### 3.1 落点：一个 SkillExecutor，不是第二套 runtime

- 新目录 `services/api/app/agent/`（**逻辑包，不是服务**）：
  - `contracts.py`：`ActorContext`、`FocusRef`、`TurnPlan`、`ToolInvocation`、`ToolReceipt`（纯数据类 + Pydantic）。
  - `loop.py`：单 Agent 循环（模型调用 → 工具调用 → 结果回灌 → 收尾）。
  - `orchestrator.py`：`StudentAgentExecutor(SkillExecutor)`，`skill_id = "student_agent"`，`run(params, ctx)` 产出既有 `{type,data}` 事件。
  - `tools/`：各工具适配器（薄封装现有 service/RAG/任务），返回**类型化结果**，绝不递归触发 SSE/路由。
- 注册：在 `skills/registry.py:84` 增加 `registry.register(StudentAgentExecutor())`。这只是现有注册表的加法，不是第二套注册表。
- 主链路零重写：`_reply_events` 继续做 SSE/envelope/stop/幂等/title/done。**新增的只是事件分支**（见 §3.5）。

### 3.2 会话级灰度与旧引擎冻结

- `conversations` 增加 `agent_engine VARCHAR NULL`（`legacy` / `student_agent`）与 `focus JSONB NULL`（Alembic 最小增量，§6）。
- 新建会话时若 `STUDENT_AGENT_ENABLED=1` 则写入 `student_agent`；否则 `legacy`。
- `_build_chat_stream`（`agent_router.py:537`）在路由前读取 `conversation.agent_engine`：
  - `legacy`：完全走现状代码（active Tutor 粘连 / precheck / L0/L2/L2b）——**一行不改**。
  - `student_agent`：跳过这四层，构造 `RouteDecision(skill_id="student_agent", params={...})`，把 `tutor_session_id/tutor_action/kb_doc_ids/attachments/workspace/page/client_msg_id` 作为**上下文**放进 params（不是技能锁）。
- 会话创建后引擎不再改变（回滚只对新会话生效）；旧会话历史与回放不变。

### 3.3 决策权分配（模型 vs 程序）

| 归模型 | 归程序（非智能护栏） |
|---|---|
| 当前意图、教学法（引导/直接讲/自由问答）、是否继续/暂停/补课、推荐、这一轮调哪些工具、组合回应、何时停止 | 认证与 `ActorContext`（模型不可指定身份）、对象权限与版本、写操作合法性与幂等、单轮写预算、披露策略（think/private 不外泄）、配额/超时/取消、回执持久化 |

**取消 precheck/active-tutor 作为"决策者"**：它们不再决定"走哪个技能"；其中真正必要的确定性动作降级为**工具**（如 `platform.open_page`、`error.save`），由模型调用。旧会话仍用旧逻辑，保证不回归。

### 3.4 最小共享契约

```python
ActorContext(user_id, role, workspace, conversation_id, engine, trace_id)  # 服务端签名，模型不可覆盖
FocusRef(kind, id, revision, source_message_id)  # kind: problem|quiz_item|error_record|lesson|job
TurnPlan(object: FocusRef, steps: list[Step])     # Step: {tool, intent, status}
ToolInvocation(run_id, tool_call_id, tool, version, args_hash, idempotency_key, target: FocusRef|None)
ToolReceipt(status: completed|failed|pending|unknown|cancelled, result_ref, error, evidence_refs, side_effect_ref)
```
- `FocusRef` 从现有对象派生：`tutor_session_id → problem@rev`、`quiz_id`、`error_record.id`、`kb_doc_ids`。自然语言"最近那道题"**不能**直接用于写操作。
- 账本复用 `AgentRun/AgentStep/ToolInvocation`（`m2_018` 已存在），`idempotency_key` 落该表做 **DB 级**写幂等（替换 Butler 的进程内 dict）。

### 3.5 事件协议（向后兼容的加法）

在 `_reply_events` 增加分支（并把默认改为"未知事件记日志 + 透传"，避免静默丢弃）：

| 事件 | 载荷 | 落 envelope | 前端 |
|---|---|---|---|
| `plan` | `{steps:[{tool,intent,status}]}` | meta（可选） | 进度条/计划条（可先不渲染） |
| `tool_call` | `{tool_call_id,name,args_summary,status:"started"}` | `tool` block | 状态条折叠面板（复用 `statuses`） |
| `tool_result` | `{tool_call_id,status,summary,object_ref?}` | `tool` block | 同上，完成态勾 |
| `degraded` | `{reason}` | notice | 已有 `messageModel:143` 归约，补齐透传 |

- **禁止**把原始 `thinking`/模型推理下发给学生（新引擎不 yield thinking；保留字段仅为兼容旧技能）。
- 旧事件名、错误码（49901/40901/42901…）、`X-Idempotent-Replay` 头**一律不改**。

### 3.6 工具目录（首批，语义即能力，不追求把 `SkillExecutor.run` 整个包成工具）

| 工具 | 类型 | 复用实现 | 本期 |
|---|---|---|---|
| `tutor.start` / `tutor.continue` | 教学（委托） | 调 `socratic_solver` 的轮次处理，保留 `TutorSession` 状态机 | 是 |
| `problem.inspect` | 只读 | socratic 读题/附件 OCR 解析 | 是 |
| `knowledge.retrieve` | 只读 | `RAGPipeline.retrieve`（先补 owner/allowlist） | 是 |
| `learner.get_profile` | 只读 | learning_profile / 学情聚合 | 是 |
| `practice.preview_variant` | 只读 | `smart_quiz.generate_quiz_item` + `run_quiz_gates`（不落库） | 是 |
| `practice.create_variant` | 写（需确认） | 生成 + 服务端权威题组（P3） | 后期 |
| `error.save` | 写（需确认+幂等） | `student_router._upsert_error_record` | 是 |
| `learning.record_evidence` | 内部原子事件 | `LearningEventBus.emit`（唯一入口） | 是 |
| `classroom.create` | 长任务 | `Task kind=classroom.session` | 是（异步） |
| `lesson.deck.generate` | 长任务 | 适配 8100（接口待查） | 否，仅占位 |
| `math.verify_step` | 校验占位 | 返回 `unavailable` | 空接口 |

**原则**：所有学生写工具复用现有领域权限与幂等；模型不得绕过 service 直接写表；不同轮最多一项外部持久变更，第二项以"下一步待执行"呈现。

### 3.7 Agent 循环

1. 组装 `AgentTurnContext`（复用 `ContextAssembler` + 工作记忆 + 画像 + 附件 + `FocusRef` + `allowlist`）。
2. 循环（`max_steps` 默认 6，`max_tool_calls` 默认 8，总超时受 SSE 槽保护）：
   - `ctx.llm.chat(messages, functions=tool_schemas, scene="student_agent")` **非流式** → 得到 `tool_calls` 或最终文本。
   - 若有 `tool_calls`：逐个过 `PolicyGate`（身份/角色/场景/参数/风险/写幂等/确认），执行（独立 DB session + `ToolInvocation` 幂等），回灌 `tool` 消息，`yield tool_call/tool_result/status`，继续。
   - 若模型给出最终回答：用 `chat_stream(functions=None)` 以已累积的工具结果生成**流式**最终文本（`yield token`），避免长时间无输出；工具阶段用 `status` 心跳。
3. 收尾：`ctx.set_citations(...)`；写操作返回真实 `ToolReceipt`；无证据不宣称完成。
4. 若需用户确认写：yield `action`/确认卡 + `ToolReceipt(status="pending")` 后结束本轮；用户点击作为新回合带 `client_msg_id + confirm_token` 回来执行。

> 说明：非流式"每步规划"是当前 provider 能力决定的（流式不支持 `functions`）。P0 会实测 `deepseek-v4.1-flash` 在 `ark` 通道的 function calling 稳定性与时延；若不稳，降级为"结构化 JSON 动作 + 同一执行器"，**不建第二语义协议**（与 Mathesis ADR 门一致）。

### 3.8 socratic 的"委托为工具"（避免 9989 行重写）

- `tutor.continue` 不复制教学逻辑：调用 socratic 现有的轮次入口，把其产出的 `card/figure/action/status` 事件**转交**给 orchestrator，再由 orchestrator 统一 yield（不重复落 envelope、不发 meta/done）。
- 需要 socratic 提供一个"只返回事件、不自行发包"的调用方式；若当前 `run()` 会自行 commit 属于它的域数据（`TutorSession.plan` 等），保留其域内事务，但**不得**触发网关级 SSE/persist。P0 先验证其事务边界。
- 后续（非本期）再把 `policy/interactions/ix_judge/ix_materials` 等纯函数抽成独立包，供 orchestrator 直接调用。

### 3.9 长任务与 PPT

- `classroom.create`：走现有 `task_runner.create_task(kind="classroom.session")`，返回 `ToolReceipt(pending, result_ref=task_id)`；前端显示真实任务状态（不伪造课件）。
- `lesson.deck.generate`：本期只登记契约（输入 `TeachingDeckSpec`-like、输出 `artifact_ref`），实现留到教师端桥接完成之后；**不得**把 `classroom` 的 JSON 课件冒充 PPTX。

### 3.10 前端最小改动

- `meta.skill="student_agent"`，另加 `meta.agent="student_agent"`、`meta.tools=[...]`（R2）。前端把 `MessageBubble` 的"socratic 兼容"判定放宽为 `['socratic_solver','student_agent'].includes(skill)`，卡片仍按 `card_type` 渲染，其余旧逻辑不动。
- `messageModel.applySseEvent` 增加 `tool_call/tool_result/plan` case（累计到 `msg.toolCalls`）；`MessageBubble` 复用 `statuses` 折叠面板展示工具进度；未知事件仍安全忽略。
- 后续再评估 `DualView` 动作映射补齐（先加契约测试）。

### 3.11 实现细节裁决（独立构建者审阅后，R1–R9）

> 以下 9 条是"答错会改方案"的问题，已核对源码并给出裁决；括号内为证据。

**R1 工具调用线格式（provider 层需小改）**：`ChatResult.tool_calls` 当前被 `parse_tool_calls` 归一为 `[{name,arguments}]`、丢弃调用 `id`（`providers/base.py:131-155`），`ChatMessage` 只有 `role/content`（`base.py:119-121`），`chat_stream` 不收 `functions`（`router.py:385-395`）。裁决：**扩展 provider 层最小字段**——`ChatResult.tool_calls` 保留 `id`；`ChatMessage` 支持 `tool_call_id` / `tool_calls` 透传；`deepseek.py`/`spark.py` 映射 assistant 的 `tool_calls` 与 `role=tool` 消息；`router.chat` 继续用非流式 functions。若 P0 实测某 provider 不支持，则回退为"结构化 `tool_result` 用户消息 + 同一执行器"，**不引入第三套语义协议**。

**R2 `meta.skill` 时序**：`meta` 在 `skill.run()` 之前由 `decision.skill_id` 发出（`agent_router.py:1380-1389`），技能不能改 meta（白名单禁止）。裁决：**接受 `meta.skill="student_agent"`**；前端把"socratic 兼容"判定从 `=== 'socratic_solver'` 放宽为 `['socratic_solver','student_agent'].includes(skill)`（`MessageBubble.vue:43,48,399`），卡片渲染本就按 `card_type`，不受影响。`envelope.meta.skill` 与 `SkillRun.skill_id` 同为 `student_agent`。**不缓冲 meta**（保持 meta-first 契约）。

**R3 regenerate/edit 也走新引擎，且不重放写**：`_build_regenerate_stream`（`:2150`）与 `_build_edit_stream`（`:2458`）目前各自用 legacy 路由建 `RouteDecision`，不读 `agent_engine`。裁决：两处都加引擎选择；在 regenerate/edit 模式下 **WRITE 工具禁用**——从 `ToolInvocation` 读既有回执并显示"已完成"（no-op），任何新写只在**新的用户回合**里经确认执行。

**R4 幂等键与唯一约束**：`tool_invocations.idempotency_key` 仅非唯一索引（`m2_018:79`）。裁决：(a) 幂等键**不基于 args_hash**（模型改写参数会穿透），而基于 `(conversation_id, user_client_msg_id, tool, normalized_target_ref)`——同一用户消息的 regenerate 复用它从而复用回执，edit 产生新用户消息则得到新键；(b) 新增 Alembic 迁移，加唯一约束 `(user_id, idempotency_key)`（若表无 `user_id` 则以 `idempotency_key` 全局唯一；PG 唯一索引对 NULL 不生效，pending 行可为 NULL）。

**R5 `student_agent` 不得进入 legacy L2 候选**：`sync_to_db` 把新技能写 `status="active"`（`registry.py:50-57`），L2 从所有 active（除 chat）行构建候选（`kernel/router.py:573-585`）。裁决：manifest 加 `"routing": "engine_only"`；`get_manifests_for_routing()` 与 `kernel/router.py` 过滤掉 `engine_only`；`skills` 表仍可显示为可用，但路由不选它。

**R6 `classroom.create` 的 `course_id`**：处理器硬依赖 `payload.course_id`（`task_handlers_classroom.py:56-63`），而 `ChatContext` 无 course（`agent_router.py:410-436`）。裁决（P4）：工具签名 `classroom.create(topic, course_id=None)`；缺省时列出该生可见课程（复用 `_get_visible_course`/班级成员关系）出澄清卡让其选择；无可见课程则如实返回 `unavailable`，**不伪造**。

**R7 `FocusRef.revision` 与 `derived_from`**：三对象均无 revision 列。裁决：`revision` 为**派生值**——TutorSession 用 `(updated_at, current_step)`，QuizItem/ErrorRecord 用 `updated_at` 的 iso 摘要；`derived_from=P1@rev` 的谱系写入变式题卡 payload 与 `conversations.focus`，**v1 不加列**；若日后需可查询谱系再迁移。

**R8 `agent_engine` 全创建点写入并按角色门控**：会话也会在首条消息无 conv_id 时自动创建（`:743-747`），且 `create_conversation` 各角色共用（`:2952`）。裁决：两处都写 engine；仅当 `active_role=="student"` 且 `STUDENT_AGENT_ENABLED`/比例命中时写 `student_agent`，教师/科研会话恒 `legacy`。

**R9 工具与 socratic 的 DB session**：`ctx.db` 是请求级单会话（`skills/base.py:26`），`socratic_solver.run()` 在流内多次 `ctx.db.commit()`（`main.py:554,587,922,…`）。裁决：**读工具用 `ctx.db`；WRITE 工具用独立 `async_session_factory()` 会话，逐工具提交、不碰请求会话**；`tutor.continue` 委托 socratic 仍用**请求会话**（复现今日行为，不额外提交），或若 P0 证明可安全隔离则改用独立会话。断连/停止必须验证无半写。

---

## 4. 为什么"只改学生端"不会造成冗余，以及为什么不瘫痪

### 4.1 冗余的三个来源与消解

| 冗余来源 | 现状 | 本设计 |
|---|---|---|
| 上下文装配重复 | chat/qa_rag 用 ContextAssembler，socratic/smart_quiz 自组装 | 新引擎**只有一个** `AgentTurnContext`，统一走 `ContextAssembler` + 画像 + focus |
| 路由真相重复 | precheck/L0/L2/L2b/platform/chat_bridge 五处 | student_agent 会话**单一真相=模型**；legacy 冻结；不再新增词表 |
| 写入路径重复 | chat 内联 SQL、student_router、socratic 直写 | 全部收敛到**工具→现有 service**；`LearningEvent` 只走唯一 emit 入口 |
| 未来 PPT | 极易另起对话栈 | 作为 `lesson.deck.generate` 工具 + Task，不新增 UI 栈 |

**结论**：真正会冗余的做法是"在每个技能里各自加工具、各自加意图"。本设计把编排上提为一层，能力下沉为工具，才是去冗余。

### 4.2 不瘫痪证明（不变量 + 保护 + 测试）

| # | 不变量 | 如何保护 | 对应测试 |
|---|---|---|---|
| I1 | 单一 SSE/envelope/事件名 | orchestrator 只 yield 既有 `{type,data}`；`_reply_events` 仅加分支 | 契约测试 + 旧 `test_m2_chat_refactor.py` 全绿 |
| I2 | 停止语义 49901 / 部分落库 | 停止路径代码不动；orchestrator 生成器被 `aclose` 时中止 | stop/断连集成测试 |
| I3 | 写事务边界 | 工具写用独立 DB session；不共享请求 session；每工具 commit + 幂等键 | 断连/取消后无半写测试 |
| I4 | regenerate/edit 不重复副作用 | 执行前查 `ToolInvocation(idempotency_key)`，命中回放同一 receipt | regenerate/edit 二次写测试 |
| I5 | 不泄题/不泄思维链 | 新引擎不 yield thinking；guard 前移到最终流；披露策略在 tool 层 | 安全测试 + 注入用例 |
| I6 | 事件不静默丢 | 白名单加 `tool_*`，默认分支改为透传+日志 | 事件契约测试 |
| I7 | 路由真相唯一 | student_agent 会话跳过五层；legacy 不变 | 分流测试（同句在两会话引擎下的落点） |
| I8 | 旧前端不崩 | `meta.skill` 兼容 + 未知事件容忍 + 加法字段 | 前端单测 + 视觉回归 |

**关键结论**：真正的"改一处全链路瘫痪"点不是 HTTP 入口，而是 `_reply_events` 的 commit/终态顺序（现状：停止检查→commit→title→done，`agent_router.py:1744-1790`）与 regenerate/edit 的重跑路径。本设计**不改这两处顺序**，只在其前后加事件分支，因此不触及瘫痪面。

---

## 5. 最小改动清单（逐文件）

| 文件 | 改动 | 风险 |
|---|---|---|
| `services/api/app/agent/`（新增） | contracts/loop/orchestrator/tools | 低（独立包） |
| `services/api/app/skills/registry.py:84` | 注册 `StudentAgentExecutor` | 低 |
| `services/api/app/gateway/agent_router.py:537 起` | 路由前读 `agent_engine`，按引擎分流；params 组装 | **中**（需回归） |
| `services/api/app/gateway/agent_router.py:1504-1541` | 加 `tool_call/tool_result/plan/degraded` 分支 + default 透传 | 中 |
| `services/api/app/gateway/agent_router.py:1616-1624` | 输出 guard 前移到最终流；不改 commit 顺序 | 中 |
| `services/api/app/gateway/agent_router.py:2150,2458` | regenerate/edit 加引擎选择 + WRITE 禁用 | 中 |
| `services/api/app/providers/{base,deepseek,spark,router}.py` | 保留 `tool_call.id`、支持 `tool` 消息透传（R1） | 中 |
| `services/api/app/kernel/router.py:573-585` | L2 候选过滤 `routing=engine_only`（R5） | 中 |
| `services/api/app/models/conversation.py` + Alembic | `agent_engine`、`focus` 两列 | 低（加法迁移） |
| `services/api/app/gateway/agent_router.py:743-747,2946-2964` | 两处建会话都按角色+开关写 engine（R8） | 低 |
| `services/api/app/kernel/rag.py` | owner/uploader/allowlist 过滤（工具前置） | **高**（安全） |
| `frontend/src/components/chat/messageModel.js` | `tool_call/tool_result/plan` case | 低 |
| `frontend/src/components/chat/MessageBubble.vue` | 工具进度折叠面板；socratic 兼容判定放宽到 `student_agent`（R2） | 低 |
| `frontend/src/config/skills.js` | 仅当需要 UI 选择时加 `student_agent` | 低 |
| `services/api/app/config.py` | `student_agent_enabled` 等开关 | 低 |

**不改**：`socratic_solver/main.py` 内部逻辑（v1 委托）、`_reply_events` 的 commit/终态顺序、旧事件名、`messageModel` 旧归约分支。

---

## 6. 数据模型最小增量

- `conversations.agent_engine VARCHAR(32) NULL`（`legacy|student_agent`），新会话按开关写入，回填 NULL=legacy。
- `conversations.focus JSONB NULL`（`FocusRef` 快照；可空，缺失时从 `tutor_sessions/quiz/error` 推导）。
- **不新增** `branches`/`turn_plans` 表：轮次计划存 envelope `meta`；回执/幂等复用 `agent_run/agent_step/tool_invocation`。
- **新增迁移（R4）**：`tool_invocations` 加唯一约束 `(user_id, idempotency_key)`（无 `user_id` 列则 `idempotency_key` 全局唯一；NULL 不参与唯一），作为 WRITE 的 DB 级幂等底线。
- 可选（P1 安全项）：`messages` 补 partial unique index `(conversation_id, parent_id) WHERE superseded_at IS NULL`，修活动分支唯一性。
- `FocusRef.revision` / `derived_from` 为派生与 envelope/focus 存储，**v1 不加列**（R7）。
- 全部走 Alembic；禁止 `create_all`。

---

## 7. 迁移与灰度

1. 新会话（flag 开）→ `student_agent`；旧会话 → `legacy`，行为完全不变。
2. 回滚 = 关闭 `STUDENT_AGENT_ENABLED`（新会话回 legacy）+ 已有 `student_agent` 会话可按开关强制回放旧链路（只读）。
3. 同一回合不混写：一个会话的引擎在创建时固定。
4. 灰度按会话比例（配置 `STUDENT_AGENT_PERCENT`），先内部 5% → 20% → 100%，每次以测试门为准。

---

## 8. 系统测试方案（重点）

### 8.1 分层与命令

| 层 | 内容 | 命令 | 门 |
|---|---|---|---|
| L1 单元 | contracts、工具纯函数、写预算、幂等键、receipt | `cd services/api && uv run pytest tests/unit -q` | 全绿 |
| L2 契约 | SSE 事件 schema（旧+新）、envelope 落库/回放、工具 I/O | `uv run pytest tests/test_agent_contracts.py -q` | 全绿 |
| L3 集成 | 假 ModelRouter 脚本驱动完整轮次；DB 终态 | `uv run pytest tests/test_student_agent_integration.py -q` | 全绿 |
| L4 回归 | 旧协议/停止/重生成/前端归约 | `uv run pytest tests/test_m2_chat_refactor.py -q`；`cd frontend && pnpm test` | **必须原样全绿** |
| L5 真实模型 | ARK `deepseek-v4.1-flash` 跑 G01–G16 语义检查 | `uv run pytest tests/eval -q -k student_agent`（隔离 DB/namespace） | 硬门槛零违规 |
| L6 浏览器 E2E | 真实后端 + Playwright 全旅程 | `cd frontend && E2E_MOCK=0 E2E_BASE_URL=... pnpm exec playwright test e2e/student-agent-golden.spec.ts` | 全过 |
| L7 视觉验收 | 每状态截图逐张人工/子代理复核 | 见 §8.3 | 评分达标 |
| L8 安全 | 两用户隔离、注入、think 泄露、写确认越权 | `uv run pytest tests/security -q` | 零越权 |

### 8.2 Golden 场景集（G01–G16，含 Mathesis G01–G12 扩展）

| ID | 输入/学生行为 | 必须断言 |
|---|---|---|
| G01 | 三角题选"引导" | 模型自发提问有效数学问题，不强制圈画；不预先判错 |
| G02 | 提出合法替代法（先展开二倍角） | 接受，保留定义域义务；无错因不回溯 |
| G03 | 追问公式 | 走 `knowledge.retrieve`，引用真实；原题 focus 不变 |
| G04 | 继续原题 | 绑定 P1@rev，核验学生推导；参考解与学生已懂分离 |
| G05 | 学生出错 | 形成候选错因+补救，不自动归档；建议错题 |
| G06 | 同意保存错题 | `error.save` 一次成功回执；刷新/重试仅一条 |
| G07 | 要变式 | 先 `practice.preview_variant`（不写）；确认后写一次；`derived_from=P1@rev` |
| G08 | 同轮"讲解+出题" | 讲解完成，出题呈现"下一步待执行"（单轮一写预算） |
| G09 | 切到 P2 再恢复 P1 | focus 正确切换/恢复，不丢状态 |
| G10 | 明确"直接解答" | 不被引导吞掉，给出可理解推导；查看≠掌握 |
| G11 | 复杂多问 | 只披露已授权结论；模型已解≠学生完成 |
| G12 | RAG 无命中/超时 | 明确 degraded，不伪造引用与成功 |
| G13 | 断流/刷新/停止 | 部分回答落库；回执可查；可继续 |
| G14 | regenerate/edit | 不重复执行已提交写；新写需新授权 |
| G15 | 发起双师课堂 | 创建真实 Task，显示 pending；完成/失败真实；不伪造 PPTX |
| G16 | A 上传资料，B 检索 | B 检索不到 A 的资料（两用户隔离） |
| G17 | 模型返回非法工具参数/死循环 | 被 schema/预算拦截，诚实报错，不写脏数据 |
| G18 | provider 超时/不可用 | 明确降级，不误记为学生错误 |

### 8.3 视觉验收协议（硬性：全程真实浏览器 + 逐张视觉复核）

**原则：截图不能替代 DB 断言；DB 断言不能替代视觉。两者都过才算通过。**

1. **固定环境**：Chromium、1440×900（桌面）+ 390×844（移动）、固定字体、`E2E_MOCK=0` 连真实后端、隔离 DB（`math_arena_test`）与 Redis namespace。
2. **每场景截图四态**：① 初始态 ② 触发操作后 ③ 成功结果 ④ 异常/loading 态（适用时）。
3. **存档**：`frontend/e2e/visual_acceptance/<scenario>/<step>.png` + `manifest.json`（含 commit、flags、模型、时间、DB 快照 hash）。
4. **复核方式**：由我 + 独立子代理逐张打开原图（原始分辨率，必要时 200%–300%）对照 Golden/Visual Spec，按量表打分：
   - 布局与信息层级（1–5）
   - 卡片完整性与已用态（1–5）
   - 数学渲染（公式/图形）正确（1–5）
   - 状态清晰度（loading/streaming/pending/degraded/error）（1–5）
   - 无空白废卡/无溢出/无重叠（1–5）
   - **任一维度 <4 或出现"死卡/无反应按钮/假进度"→ 该场景 FAIL**。
5. **双向证据**：截图 + 该场景的 DB 终态（SQL 查询结果贴入报告）；浏览器 console/network 关键错误。
6. 复核结论写入 `docs/superpowers/specs/…/visual-acceptance-report.md`，含逐图批注。

### 8.4 断言矩阵（Acceptance Matrix 模板）

| Feature | Trigger | Backend | Persistence | Browser Evidence | Visual | Artifact | Status |
|---|---|---|---|---|---|---|---|
| 引导起步 | 上传题点"引导" | tutor.start | TutorSession 一条 active | 初始/触发/结果 | ≥4 | N/A | |
| 知识引用 | 追问公式 | knowledge.retrieve | 无写 | 引用卡 | ≥4 | 引用 chunk 真实 | |
| 错题保存 | 同意保存 | error.save | ErrorRecord 一条 | 回执+刷新 | ≥4 | N/A | |
| 变式 | 要变式→确认 | practice.* | QuizSet 一条，derived_from | 预览→生成 | ≥4 | 题卡可答 | |
| 课堂 | 发起双师 | classroom.create | Task 一条 pending | 任务卡 | ≥4 | 真实终态 | |

任一列 FAIL → 该功能不得标 PASS。

### 8.5 基线与 diff

- P0 先冻结并捕获 `baseline_manifest.json`：commit、依赖锁、模型、关键 flag、当前题/路由/卡片/学情快照、旧功能截图。
- 每次改造后对旧链路跑同一批 E2E，做"改造前 vs 改造后"截图对比；旧链路任何退化即回滚。
- 影子运行严格只读、隔离模型费用与日志；**不得** shadow 双写。

### 8.6 失败判据（硬门槛）

零越权 / 零错对象写 / 零重复副作用 / 零未授权泄题 / 零假完成；旧协议回归必须全绿；视觉任一硬伤即 FAIL。未跑某层只能标 `NOT VERIFIED / PARTIAL`，不得写 FINAL COMPLETE。

---

## 9. 分阶段实施与退出门

- **P0 基线与能力验证**：起服务、连测试 DB、验证 ARK function calling 与时延、两用户 ACL 实测、socratic `run()` 事务边界、旧测试全绿、截图基线。**门**：任何安全/ACL 失败阻断。
- **P1 接缝**：contracts + `StudentAgentExecutor`（flag 关）+ 事件分支 + 前端容忍 + 测试骨架 + Alembic 两列。**门**：旧链路零回归。
- **P2 引导切片**：`tutor.start/continue` 委托 + `problem.inspect`；新会话灰度 5%；G01–G06、G10–G13。**门**：引导质量与不泄题。
- **P3 最小组合**：`knowledge.retrieve`（含 ACL）、`practice.preview_variant`、`error.save`（确认）、`learning.record_evidence`；G03/G05–G09/G16。**门**：写幂等与两用户隔离。
- **P4 长任务**：`classroom.create` 走 Task + 进度；G15；`lesson.deck.generate` 仅占位契约。
- **P5 清退**：新会话不再走 precheck/active-tutor 抢占；旧会话保留；删除临时适配器需有退出条件；文档更新。**禁止**保留第三套引擎。

---

## 10. 待源码/实测验证的决策门（P0 必答）

1. ARK `deepseek-v4.1-flash` 在 `api/coding/v3` 的 function calling 是否稳定？多工具参数正确率？时延？
2. 非流式"每步规划"的感知延迟是否可接受（首字节/首教学内容 p95）？不可接受则改"规划非流式 + 最终流式"或结构化 JSON 动作（同一执行器）。
3. `socratic_solver.run()` 能否被安全委托（只返回事件、不自发 SSE/envelope）？其流内 commit 的域边界。
4. 前端 `meta.skill` 驱动的 socratic UI 精确依赖点（`MessageBubble.vue:43,399` 等），确认"兼容叶子 id"方案。
5. 写确认 UX 是否可复用 `SocraticConfirmCard` 的 `actions` 契约（注意后端 `buttons` vs 前端 `actions` 字段漂移）。

---

## 11. 风险登记

| 风险 | 等级 | 缓解 |
|---|---|---|
| 非流式规划导致首内容慢 | 高 | 工具阶段 status 心跳 + 最终流式；P0 实测阈值 |
| socratic 委托触发双写/双发 | 高 | P0 验事务边界；包裹层禁止 envelope/SSE |
| 工具写用错 session → PendingRollback | 高 | 独立 session + 幂等键 + 断连测试 |
| regenerate/edit 重放写 | 高 | DB 幂等 + receipt 回放 |
| RAG 跨用户泄露 | 严重 | 工具前置 owner/allowlist + 两用户实测门 |
| 前端双视图动作漂移 | 中 | meta.skill 兼容 + 契约测试 + 后续补 DualView |
| 模型乱调工具/死循环 | 中 | schema 校验 + 步数/工具数/超时预算 + 诚实失败 |

---

## 12. 参考（外部调研，2026-11）

- Anthropic, *Building effective agents*（工作流 vs Agent；Augmented LLM；五模式；simplicity first）：https://www.anthropic.com/engineering/building-effective-agents
- Anthropic（2025-10）, *When to fold subagents into your main agent loop*（单循环常快约 2 倍；把子智能体折为 tools/skills；plan 由同一模型维护；校验/审批门下沉到工具）：https://claude.com/resources/articles/building-agents-when-to-fold-subagents-into-your-main-agent-loop
- OpenAI Agents SDK（agent loop / handoffs / agents-as-tools / sessions / guardrails / streaming）：https://openai.github.io/openai-agents-python/
- PydanticAI（`DeferredToolRequests` 审批、`requires_approval`、retries、timeout、deferred tool loading）：https://ai.pydantic.dev/
- 生产统计（单 Agent vs 多 Agent 成本/质量；70% 可还原为单 Agent+好工具）：Tencent Cloud 技术文章、Princeton NLP 引述（见搜索结果）
- AIED 2025, Chudziak & Kostka, *AI-Powered Math Tutoring*（LangGraph 单一 Tutor Agent 编排 + 双记忆 + GraphRAG + 出题）：https://doi.org/10.1007/978-3-031-98465-5_58
- Reference impl: evidence-first-learning-agent（LangGraph + 证据引用 + 写确认 + 检查点）：https://github.com/a142269/evidence-first-learning-agent

---

## 13. 附录：关键文件索引

- 入口/协议：`services/api/app/gateway/agent_router.py`、`services/api/app/main.py`、`services/api/app/skills/base.py`
- 路由：`services/api/app/kernel/precheck.py`、`services/api/app/kernel/router.py`
- 技能：`services/api/app/skills/{chat,qa_rag,smart_quiz,socratic_solver}/main.py`、`skills/registry.py`
- 网关/上下文：`services/api/app/providers/router.py`、`kernel/context.py`、`kernel/memory.py`、`kernel/rag.py`、`kernel/guard.py`
- 工具内核：`services/api/app/butler/{registry,policy,executor,runtime,contracts}.py`、`models/agent_run.py`
- 持久化：`services/api/app/models/{message,conversation,tutor_session,learning_event,coursework}.py`、`alembic/versions/m2_009*`、`m2_018*`
- 前端：`frontend/src/composables/useChat.js`、`components/chat/messageModel.js`、`MessageBubble.vue`、`pages/student/{DialogView,DualView}.vue`、`api/sse.js`
- 相邻：`services/api/app/services/task_runner.py`、`domains/classroom/stage_router.py`、`services/teacher-platform/app/ppt_v2/`
- 测试：`services/api/tests/test_m2_chat_refactor.py`、`frontend/test/messageModel.test.ts`、`frontend/test/student/useChat-stop.test.ts`、`frontend/e2e/`
