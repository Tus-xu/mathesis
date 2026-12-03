# AI 对话学习全链路（单题完整学习旅程）重构设计

版本：1.0；日期：2026-12-03；状态：已获用户授权自主实施（用户明确要求全程自主、无需逐轮放行）。
上游依据：`docs/superpowers/plans/AI对话学习全链路设计开发/` 七册工程书；`AGENTS.md`；`docs/architecture/KNOWLEDGE-FOUNDATION.md`。

## 1. 意图与问题

学生现在可以在对话里得到引导式解题，但没有一条**可持久、可恢复、可追溯**的路径把「一道题」串成完整学习闭环：

`识题 → 真实引导 → 个性化课堂 → 返回原题 → 针对性变式 → 真实作答/判答 → 错题与学情 → 学习报告`

现状缺口（CODE 证据见 01 册与本次复核）：

- 对话内没有“完整学习旅程”开关，也没有 journey 对象；课堂、变式、作答、学情之间只靠零散 ID 和前端约定连接。
- 课堂可从题目创建，但不携带 conversation/tutor session/journey 绑定；`description` 被接收后丢弃；`DualView.goBack` 回到 `/overview` 而不是原对话。
- 课堂 `ready` 容忍部分页失败，不能直接代表金标可交付；完成时间由客户端上报，不是服务端完成回执。
- 变式链与原题只共享 400 字截断文本，不带课堂、缺口、证据；题卡在作答前下发 `answer`。
- `/learning-events` 接受客户端 `correct`，无事件幂等键；课堂练习只累加统计，不回流学情。
- 任务幂等键全局唯一且创建复用路径不校验用户；课堂 handler 不校验课程/会话归属。
- 教材切片 `meta` 缺 `shared/scope`，学生 scope 检索实际看不到 793 个教材切片；检索接口没有主体维度，私有上传文档可被同 scope 其他学生命中。
- 前端没有课堂状态卡组件，课堂卡/生成卡内联在 3097 行的 `DualView.vue`。

## 2. 目标 / 非目标 / 反目标

### 目标（v1 必须真实可跑）

1. 对话输入区新增“完整学习旅程”开关，默认关闭、单题生效；关闭时现有引导/问答/出题/课堂行为不变。
2. 开启后，首道数学题创建/绑定唯一 journey，复用现有 `teaching_agent_v1` 引导，不改写其求解、提示词、图形、圈画、知识卡。
3. journey 状态持久化，刷新/换页/断线后按 ID 恢复；聊天流中出现可操作的旅程状态卡。
4. 学生可从旅程卡发起个性化课堂：复用现有课堂生成内核与真实 RAG 证据，后台异步、不阻塞聊天；就绪判定使用独立金标门，不用旧 `ready` 冒充。
5. 课堂页提供“返回原对话”和“完成本课”；完成是服务端回执 + 幂等学习事件，不是客户端时间。
6. 课堂完成后生成一道针对性变式（复用 smart_quiz 生成与质量闸），作答前答案不下发；服务端判答，真实错误才入错题，事件幂等。
7. 学习报告只展示真实发生的事件、证据与状态，明确“课堂完成 ≠ 掌握”。
8. 旅程路径内的安全修复：任务幂等键按用户隔离、课堂归属校验、检索主体 ACL、kb_router 角色 scope 收紧。
9. 真实浏览器全链路盲测 + 逐图视觉验收，证据入库。

### 非目标（v1 不做）

- 不新建第二套 RAG/图谱/消息表/SSE/Agent runtime/模型 provider/任务框架。
- 不重写 teaching_agent 的完成判定、工具循环、提示词；不删除 guided_v4 兼容代码。
- 不实现完整的 M1–M5 全量安全工程（多 worker lease/fencing、全量 ACL 逐调用方迁移、跨设备实时同步、SLO 压测）。这些保留为后续工作，v1 只覆盖旅程直接路径上的 P0。
- 不做课堂每页逐页证据检索（v1 沿用整课一次检索并逐页落 citations）。
- 不做教师端/科研端改造。

### 反目标（出现即失败）

- 用 mock/固定答案/预录截图冒充真实链路。
- 把退出、看答案、课堂浏览、直接点完成写成“掌握”或“已完成”。
- 在作答前把答案/解析放进 SSE、消息库、浏览器状态。
- 破坏未开启旅程的现有行为与历史会话。

## 3. 约束（来自仓库规则与现状）

- Brownfield-first：先映射现有实现；默认 `KEEP > ADAPT > REPLACE > REMOVE`。
- 新引导会话唯一默认 `teaching_agent_v1`；`guided_v4` 只做兼容；共享模块不得按目录名删除。
- 知识只走 `RAGPipeline.retrieve()`、`kp_graph`、`curriculum_topics`、`curriculum_topic_linker`；不新建索引。
- 知识/状态/工具/提示词版本可追踪；学生私有数据必须按 principal 隔离。
- 数据库迁移 additive；不得 reset/降级生产；本次只操作隔离库 `math_arena_journey`。
- 每次改动前读取完整文件与调用者；提交原子路径；不提交密钥。
- 真实证据标准：命令输出、浏览器截图、network/SSE、DB 前后快照；没有证据不得写 PASS。

## 4. 方案对比

| 方案 | 内容 | 代价/风险 | 结论 |
|---|---|---|---|
| A 完整 M1–M5 | 按工程书五模块全量实施：统一知识契约、全量 ACL、任务 lease/fencing、逐页课堂门、独立测试组织 | 数月级；需要大量迁移与跨端回归；本会话无法完成，且会扩大风险面 | 不选 |
| B 垂直切片（推荐） | 复用现有 chat/teaching_agent/classroom/smart_quiz/学情，新增轻量 journey 领域与状态卡；只补旅程路径上的安全洞；真实盲测 | 范围受控；需严格守卫非旅程行为；部分安全项留待后续 | **采用** |
| C 纯前端原型 | mock 状态与假课堂 | 违反 UI Reality Contract 与用户明确要求 | 拒绝 |

选 B 的理由：与工程书 ADR-01（现有路由 + 轻量旅程协调 + 已有领域接口）一致；能在真实模型、真实 DB、真实浏览器上闭环；不引入新的平行内核；失败可回滚（开关关闭即回到现状）。

## 5. 目标架构

```text
ChatInput(旅程开关) → DialogView/useChat
   → POST /api/agent/chat (context.journey_mode / journey_id)
   → agent_router 既有路由/SSE/落库（不改协议）
   → socratic_solver 既有入口 → teaching_agent_v1（原样）
        └─ _new_problem：创建/绑定 LearningJourney，写 plan["journey"]，发 journey_status 卡
   → JourneyService（新，仅状态/协调/领域交接，不包模型循环）
        ├─ 课堂：POST /api/classroom/sessions {journey_id} → 既有 stage_router 生成
        ├─ 完成：POST /api/classroom/sessions/{id}/complete → 服务端回执
        ├─ 变式：复用 SmartQuizSkill._gen_one_variant + 质量闸，答案只存库
        ├─ 判答：复用 _match_choice / check_equivalence；错题/学情复用现有服务
        └─ 报告：聚合真实事件/证据/状态
   → 前端 JourneyStatusCard（轮询/刷新）→ 课堂 /dual/{sid}?journey_id=..&return=..
   → DualView 返回原对话 / 完成本课
```

### 5.1 数据模型（additive migration `jrn_001_learning_journey`）

`learning_journeys`：

| 列 | 类型 | 说明 |
|---|---|---|
| id | UUID PK | |
| user_id | UUID FK users, index | 服务端认证主体 |
| conversation_id | UUID FK conversations, index | 原对话 |
| tutor_session_id | UUID FK tutor_sessions nullable | 引导会话 |
| title | varchar(200) | 题目摘要 |
| problem_text | text | 完整原题（不截断） |
| problem_image_ref | JSONB | 原图 file_id/hash（可为空） |
| status | varchar(24) | active/paused/exited/completed/needs_review |
| milestone | varchar(32) | guiding/guided_completed/classroom_pending/classroom_ready/in_classroom/classroom_completed/practicing/completed |
| evidence | JSONB | 诊断/检索 citations/缺口快照 |
| classroom_session_id | UUID nullable | 绑定课堂 |
| classroom_completed_at | timestamptz nullable | 服务端完成回执时间 |
| variant | JSONB nullable | 题目、选项、answer（仅服务端）、analysis、verified、source |
| attempt | JSONB nullable | 作答、verdict、方法、解释 |
| report | JSONB nullable | 报告快照 |
| version | int not null default 1 | compare-and-swap |
| idempotency_key | varchar(160) | unique(user_id, idempotency_key) |
| created_at/updated_at/deleted_at | timestamptz | |

`journey_attempts`：id、journey_id、user_id、client_attempt_id、answer_text、verdict、score、method、created_at；unique(journey_id, client_attempt_id)。用于作答幂等与审计。

索引：`(user_id, status, updated_at)`；`(conversation_id, status)` 部分唯一（active 旅程每会话一条）。

### 5.2 状态机

```text
guiding → guided_completed → classroom_pending → classroom_ready
   → in_classroom → classroom_completed → practicing → completed
任意阶段：paused / exited / needs_review
```
- 正常结束引导：`guided_completed`（仅当 TA `session.status=completed`）。
- 课堂生成成功且过金标门：`classroom_ready`；否则停留 `classroom_pending` 并写 `needs_review` 原因。
- 进入课堂页：`in_classroom`（客户端上报进入仅作展示，不改完成事实）。
- 完成：服务端回执后 `classroom_completed`。
- 变式生成：`practicing`。提交作答：`completed`（无论对错，都是真实尝试；报告标明 verdict）。
- 暂停/退出/取消：终态可恢复，但绝不写 completed/mastered。

### 5.3 API

| 方法/路径 | 作用 |
|---|---|
| `GET /api/journeys/{id}` | 旅程快照（owner 校验） |
| `GET /api/journeys/by-conversation/{cid}` | 会话下最新旅程（前端恢复） |
| `POST /api/journeys/{id}/pause` / `exit` | 学生显式暂停/退出 |
| `POST /api/classroom/sessions` (+`journey_id`) | 既有创建端点扩展；校验归属、绑定旅程、description 进入生成 |
| `POST /api/classroom/sessions/{id}/complete` | 服务端完成回执；owner/status 校验；幂等事件 |
| `POST /api/journeys/{id}/variant` | 复用 smart_quiz 生成变式；答案只存库 |
| `POST /api/journeys/{id}/attempts` | 服务端判答；幂等；错题/学情回流 |
| `GET /api/journeys/{id}/report` | 真实报告 |

SSE 卡片：`journey_status`（type/card_type），字段 `journey_id,status,milestone,classroom_session_id,classroom_status,can_prepare,can_enter,can_complete,can_variant,can_report,reason,version`。前端以 `journey_id` 轮询快照，避免依赖单次 SSE 终态。

### 5.4 前端状态与视觉

- 开关：`ChatInput` 第三个 switch（旅程），`DialogView` 独立 `ma_learning_journey`；开启时 guided 开关呈受控选中，发送优先级 `journey > guided > skillStore`；关闭恢复原 guided 偏好。
- 旅程卡：沿用学生 token（#4f46e5/#06b6d4、12/16/22 半径），在消息流内展示阶段、进度、真实原因与操作按钮；未知/失败不伪装完成。
- 课堂页：`DualView` 读取 `journey_id`/`return`，显示“返回原对话”“完成本课”；保留原有返回按钮。
- 变式卡：题干/选项/图形；作答前无答案；提交后展示 verdict、解析、错题状态。
- 报告：旅程卡内展开或轻量抽屉；显示真实阶段、证据、课堂、作答与算法说明。
- 可访问性：`role=switch`、aria-checked、键盘可操作、状态文字、reduced-motion、窄屏不遮挡。

## 6. 安全与权限（v1 范围内）

1. **任务幂等**：`task_router` 对客户端 key 做 `u:{user_id}:{key}` 命名空间；`task_runner.create_task` 查询带 `user_id`；同键异 payload 返回冲突而不是他人任务。
2. **课堂归属**：`task_handlers_classroom` 校验 `course.user_id == task.user_id`、复用 `_session_id` 时 `session.user_id == task.user_id`。
3. **检索 ACL**：`RAGPipeline.retrieve` 新增可选 `viewer_id`（默认 None 保持旧行为）；三路 SQL 与 fallback 都追加 `uploader_id IS NULL OR uploader_id = viewer_id`；旅程/引导/课堂/变式调用透传当前用户。
4. **kb_router scope**：客户端 scope 与角色允许集取交集，学生不得显式放宽到 teacher/research。
5. **答案保护**：旅程变式的 answer/analysis 不进入任何 SSE/消息/前端响应；提交后才返回解析。
6. **幂等学习事件**：旅程作答事件键 `journey:{id}:attempt:{attempt_id}`；课堂完成键 `journey:{id}:classroom_completed`。
7. **教材可见性数据修复**：5 本授权教材切片 `meta.shared=true`（平台共享地基），同步更新 foundation 快照与 MANIFEST；不是新建索引。

## 7. 兼容与回滚

- 开关默认关；关闭时 `journey_mode` 不上送，所有现有路径零改动。
- 新增列/表 additive；旧代码不读不写。
- 既有 `PATCH /progress.completed_at` 保留，但不再作为旅程完成事实。
- 回滚：关闭前端开关 + 后端 journey 路由返回 503（配置开关 `LEARNING_JOURNEY_ENABLED`，默认开）即可回到现状；已生成 journey 数据保留可读，不删。
- 任务键命名空间只影响新建任务；旧任务仍可按原 key 读取（读取路径已有 owner 校验）。

## 8. 验证与证据

### 代码级
- 后端单测：journey 状态机/CAS、幂等、ACL、task key、课堂归属、答案不泄露、报告。
- 前端单测：开关优先级、journey 卡归约、payload 字段。
- `ruff`、`pytest`（相关子集）、`vue-tsc`/`vitest`、`vite build`。

### 真实链路（隔离库 + 真实 DeepSeek）
1. 学生 A 登录 → 开启旅程 → 提交一道未见题（文字，另测图片）→ 引导多轮真实作答 → 完成。
2. 旅程卡 → 准备课堂 → 生成 → 逐页检查 → 进入 → 完成 → 返回原对话。
3. 变式 → 作答（先错一次、再对一次）→ 判答 → 错题/学情 → 报告。
4. 学生 B 无法读取 A 的 journey/课堂/任务/作答；伪造 ID 被拒。
5. 刷新/新标签恢复；关闭旅程的旧引导回归。

### 浏览器与视觉
- Playwright 真实后端脚本（非 mock）：每阶段截图（V01–V12 对应），记录 console/network/SSE。
- 逐张打开原始截图，按 06 册字段记录 PASS/FAIL/BLOCKED；数学、知识、交互、视觉分别判定。
- 证据目录：`docs/superpowers/evidence/learning-journey-2026-12-03/`。

## 9. 已知限制与后续

- 课堂内容密集页（3/5/6）初始视口只显示表格首行，其余需页内滚动；后续做紧凑排版/自动缩放。
- 教材关联标签存在书名/册次重复展示；citation 真实可追溯，但需去重。
- plot2d 图例显示原始表达式（`x^3 - 3*x^2 + 2`）；图片题会话标题仍为“文件分析请求”。
- 课堂仍整课一次检索；逐页证据门为 v1 简化版。
- 多 worker lease/fencing、全量 ACL 逐调用方、跨设备实时同步、SLO 压测不在 v1。
- 不使用教师 PPTX 导出；学生课堂保持网页 slides。

## 9.1 实施与验证结果（2026-12-03 回填）

- 已实现：journey 领域/迁移/API、聊天绑定与状态卡、课堂绑定/金标门/完成回执、变式/服务端判答/报告、安全修复（任务幂等、RAG ACL、kb scope、归属校验）、前端开关/卡片/恢复/课堂返回/完成、图片题首题路由与 `problem_image_ref`。
- 真实盲测：未见文字题 `f(x)=x³−3x²+2` 完整走通引导→课堂（8 页）→完成→返回→变式→错答→错题→报告；图片题 `f(x)=x²−4x+3` 完成 OCR 识别、旅程创建与引导完成；暂停/恢复/退出、跨用户 404、非旅程回归均验证。
- 首轮复核发现的课堂换题 P0 已修复：每页强制“本课唯一题目”+ `problem_drift` 门禁；重生成后 8 页一致。
- 证据：`docs/superpowers/evidence/learning-journey-2026-12-03/`（`final/` 逐图、`visual-review.md`、`acceptance-matrix.md`、`verification-report*.md`）。
- 未完成：12 题多领域盲测矩阵、移动端/键盘/读屏、TTS/互动逐项、多 worker/性能/SLO、带 kp 的掌握度变化验证。因此当前状态是“垂直切片真实闭环”，不是 M5 全量发布门通过。

## 10. 决策记录（本设计内的自主决定）

| 决策 | 选择 | 理由 |
|---|---|---|
| 范围 | 垂直切片 B | 可真实闭环、可控风险、符合 ADR-01 |
| journey 存储 | 新表 + JSONB 快照 | 现有模型无跨活动旅程；TutorSession.plan 只承载单题引导 |
| 课堂触发 | 旅程卡显式“准备课堂” | 避免后台自动生成未经学生确认；仍异步不阻塞 |
| 完成回执 | 新端点 + 服务端时间 | 客户端 `completed_at` 不可信 |
| 变式复用 | `smart_quiz._gen_one_variant` | 禁止平行出题内核 |
| 判答复用 | `_match_choice` / `check_equivalence` | 与现有练习判答一致 |
| 知识数据 | 教材切片 `shared=true` | 平台共享地基；修正 scope 过滤下教材不可见 |
