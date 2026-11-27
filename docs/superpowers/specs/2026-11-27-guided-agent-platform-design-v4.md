# Mathesis 学生端引导式解题 · 异步智能体教学平台 v4

日期 2026-11-27。本文件是 v3 契约的增量重设计，取代 v3 中与本文冲突的条款；v3 未被本文修改的边界继续有效。配套实施与视觉验收见 `2026-11-27-guided-execution-visual-acceptance-v2.md`。产品事实以学生端现有 Contract / Golden / 真实运行行为为准。

## 0. 本轮范围与事实基线

本轮只改学生端现役 `socratic_solver` 引导式解题与其真实链路验收，不新建学生端第二套产品、不改教师端/科研端。

已核验的现场事实（2026-11-27）：

| 事实 | 证据 |
|---|---|
| 入口唯一：`SocraticSolverExecutor.run(params, ctx)`，网关 `/api/agent/chat` 经 `RouteDecision(skill_id="socratic_solver")` 进入 | `services/api/app/skills/socratic_solver/main.py:191,219`；`gateway/agent_router.py:953-1044` |
| 会话状态载体 `TutorSession.plan` JSONB；另有 `current_step/hint_level/attempts_on_step/answer_requests` 旧列 | `services/api/app/models/tutor_session.py:25-64` |
| 现有引擎仍是「求解后按 `plan.steps` 索引推进」；`policy.py` 的 `STEP_CAP_BY_DIFFICULTY` / `is_oversplit` 只记录不治理 | v3 §2 表；本轮后端勘查（见 §11 差异表） |
| 前端已有 14 种交互形式、判答器、教材回溯卡、conic 动态图、圈画 Canvas | `SocraticInteractionCard.vue`、`ix_judge*.py`、`SocraticBacktrackCard.vue`、`FigureConicInteractive.vue`、`AnnotateCanvas.vue` |
| 前端无等待/暂停/恢复/上下段桥接 UI；thinking 已采集但未渲染；流式期间禁止发送 | 本轮前端勘查：`MessageBubble.vue:47-58,109-111`；`useChat.js:440` |
| 圈画 lasso 坐标相对显示容器，不是原图内容坐标；上行不带 file_id/宽高/原图 bbox | `AnnotateCanvas.vue:193-255`；`DialogView.vue:505-516` |
| 回溯卡在历史/刷新时自动弹出且可叠加 Teleport | `SocraticBacktrackCard.vue:223-224` |
| conic 动态图只有拖动点/焦半径，无切线/过原点垂线/距离/最大值 | `FigureConicInteractive.vue`；`MathFigure.vue:110-114` |
| 8000 API、5176 前端、PG 54329、Redis 6379 已运行；`.env` 已有 ARK/VISION 键 | 本轮端口与配置探测 |
| 模型实测：`deepseek-v4.1-flash` 文本可用但思考会吃满 `max_tokens`（200 token 全用于 reasoning，`finish_reason=length`、正文空）；`doubao-seed-2.0-mini` 视觉可用（图片被真实编码，能读题） | 本轮 Ark 端点探针；见 §7 |

### 0.2 后端现网关键缺口（本轮勘查）

- 读题先出已存在：`_new_problem` 先发 start/reading（`main.py:529,1032`），再由 `_launch_background_solve` 用 `asyncio.create_task` 跑 `_solve_verified`（`main.py:559-605,630`）。缺口是首个 guiding/planning 卡在 `_await_solve_ready` 最多等 150s（`main.py:853,1306`），等待发生在 SSE 内，无可见状态/恢复。
- 教学主路径仍是一次性预生成 `plan.steps` 后按 `current_step` 索引（`main.py:8194,4224,7444`）；`policy.STEP_CAP_BY_DIFFICULTY` 只用于标 `plan.oversplit`（`main.py:8216`），`is_oversplit` 无生产调用者。
- RAG：开场底稿一次（`main.py:7789`）；每步首次发卡按 assertion+reason 取 top2 并缓存（`main.py:5097-5151`），未传 `kp_codes`；引用可空 fail-open（`main.py:5151`），且从未 `set_citations`，SSE 无 citation/badge。
- 分类：`_judge` 六类无置信度（`main.py:8601`），超时/坏 JSON 落 partial；clarification 会答疑+nudge，off_topic 才拉回；错选判分确定但回溯非确定（需 stall≥2 等，`routing.py:297`）。
- 异步：无 job_generation/lease/原子认领；仅进程内 `_bg_solve_tasks`（`main.py:444,565`），重启丢 `solve_pending`；`task_runner` 有 stale 扫描但无租约；`socratic.autosolve` 是独立整课任务，不能直接复用。
- 长输出：`_solve_once` 有续写 3 次/思考闩锁/契约重试（`main.py:8287-8390`）；但 `thinking=True` 时 raw reasoning 可进 SSE/历史（`main.py:8165,8302`；`agent_router.py:1503,1688`）；DeepSeek 无正文时 reasoning 会变正文（`providers/deepseek.py:305`）。Ark 端点当前强制 `thinking=False`（`providers/router.py:431`）。
- 图形：conic 只有椭圆/双曲/抛物线+焦点/渐近线/准线/焦半径（`figure_renderer.py:1084,1544,2178`），无切线/法线/垂足/距离。

### 0.1 三个新诉求的结论

1. **异步解题**：首屏读题卡先出，后台 belief job 同步求解；学生完成第一步而证据未齐时进入**有界阻塞等待**（UI 等待态 + 真实阶段 + 可插问/可留言），不悬挂 HTTP 连接；就绪后由学生显式继续。见 §3。
2. **学生提问优先**：任何真实提问/知识缺口把主线置为 `paused_for_question`，先回答（必要时调用 `knowledge_backtrack` 工具生成回溯卡），回答完给 `socratic_resume` 按钮，不自动拉回。选错结构化选项的强制回溯不变。见 §4。
3. **步数与分段**：简单 2–4（硬上限 6）、普通 5–8（10）、难题 10–15（15）；多小问大题固定上/下两段，每段 ≤10，上段预留 ≥3 个后段动作（含收束），桥接卡携带已验证事实与依赖指纹。见 §5。

## 1. 方案取舍

| 方案 | 做法 | 取舍 | 结论 |
|---|---|---|---|
| A 只收紧现有 `plan.steps` 提示词与截断 | 小改 `policy.py`/prompts | 改动小；但无法解决“预生成脚本→强行拉回→步数失控”的根因，学生提问仍是异常分支 | 否决为主路径 |
| B 完全重写教学内核 | 新写一套 move 引擎替换 main.py | 架构干净；但 main.py 458K、14 种交互/判答/物料/学情全在里面，重写风险与回归面过大 | 否决 |
| **C 增量 move 引擎 + 复用现有内核（采用）** | 新增 `guided_v4` 编排层；保留现有交互、判答、物料、回溯、图形、学情；v4 会话走新编排，旧会话走旧引擎 | 满足 v3 的“单回合决策”边界，同时复用已验证能力；灰度可回滚 | **采用** |

采用 C 的关键纪律：

- 新编排层**完全不读 `plan.steps`，也不生成、不存储、不重放任何教学步骤序列**。后台只产出 `solution_belief` 的 claim/derivation 证据；学生可见动作全部由当轮学生输入、当前目标与可用证据在线决定。v4 代码路径出现 `current_step` 驱动发卡、预写学生话术或按题号分支，直接判退。
- 现有 `ix_materials` / `ix_judge` / `backtrack` / `figure_renderer` 作为能力库复用，不复制实现。
- 灰度：新会话 `plan.engine="guided_v4"`；旧会话无此键，继续旧引擎。关闭开关只停止新会话进入 v4。

## 2. 状态模型

所有 v4 状态写入 `TutorSession.plan` 的顶层 `g4_*` 键（`g4_problem/g4_belief/g4_agenda/g4_dialogue/g4_budget/g4_job/g4_evidence/g4_moves`），`plan.engine` 标记引擎。采用顶层键而非嵌套 `v4` 对象，是为了利用 PostgreSQL JSONB 的浅合并：前台只写 dialogue/budget/agenda/evidence/moves，后台求解只写 belief/job，互不覆盖。`guided_v4.state.ensure_state` 兼容读取两种布局。

```jsonc
{
  "engine": "guided_v4",
  "v4": {
    "problem": {
      "revision": 1,
      "text": "清洗后的题干",
      "source": "text|image_ocr|image_vision",
      "sub_questions": [{"id": "q1", "label": "第(1)问", "text": "...", "anchor": "..."}],
      "image": {"file_id": "...", "width": 848, "height": 222, "sha256": "..."},
      "locked": true
    },
    "solution_belief": {
      "status": "pending|partial|ready|failed",
      "version": 3,
      "claims": [
        {"id": "c1", "sub_question_id": "q1", "statement": "...",
         "depends_on": [], "verified": true, "verification": "self_consistency|sympy|substitution|sample|unresolved",
         "source_spans": ["..."], "domain": "..."}
      ],
      "goals": [
        {"id": "g1", "segment_id": "seg1", "kind": "establish|derive|verify|reflect",
         "text": "建立切点条件", "required_claim_ids": ["c1"], "status": "pending|active|done|blocked",
         "moves_used": 0, "max_moves": 4, "evidence": []}
      ]
    },
    "agenda": {
      "segments": [
        {"id": "seg1", "label": "第(1)问", "goal_ids": ["g1"], "status": "active|done",
         "reserved_for_next": 3},
        {"id": "seg2", "label": "第(2)问", "goal_ids": ["g2"], "status": "pending"}
      ],
      "current_segment_id": "seg1",
      "current_goal_id": "g1"
    },
    "dialogue": {
      "state": "reading|guiding|waiting_for_belief|paused_for_question|resume_offer|terminal",
      "checkpoint": null,
      "resume_ticket": null,
      "pending_input": null,
      "questions": []
    },
    "budget": {
      "difficulty": "easy|medium|hard",
      "moves_used": 0,
      "moves_limit": 15,
      "goal_moves": {},
      "segment_moves": {"seg1": 0},
      "last_move_id": null
    },
    "job": {
      "id": "...", "generation": 1, "status_seq": 7,
      "status": "queued|retrieving|solving|verifying|ready|failed|stale",
      "stage_text": "正在核对第(1)问的切线条件",
      "started_at": "...", "deadline_at": "...",
      "error_code": null, "truncated": false
    },
    "evidence": {
      "retrieval_trace": [
        {"move_id": "m3", "query": "...", "chunk_ids": ["..."], "kg_edges": ["..."],
         "coverage": 0.72, "cache_hit": false, "degraded": null}
      ],
      "citations": [{"chunk_id": "...", "doc_title": "...", "quote": "..."}],
      "figure_refs": []
    },
    "committed_moves": [
      {"id": "m1", "goal_id": "g1", "kind": "elicit", "public_body": "...",
       "interaction_id": "...", "correct_option": 0, "budget_cost": 1, "turn_revision": 4}
    ]
  }
}
```

三条互不覆盖的版本线：前台 `turn_revision`（学生可见动作/检查点）、后台 `job_generation/job_status_seq`、证据 `belief_version`。后台写不得覆盖前台运行键；前台提交在写入时复核实际使用的证据版本。

## 3. 异步解题：先读题，后台算，需要时等

### 3.1 时间线

```mermaid
sequenceDiagram
    participant S as 学生
    participant E as 教学引擎
    participant J as belief job
    participant UI as 浏览器
    S->>E: 提交题目（文字/图片）
    E->>E: 锁题干、建 TutorSession、登记 job（同事务）
    E-->>UI: 读题卡立即出现（圈词/圈画 + 说思路）
    J->>J: 检索→求解→核对（真实阶段）
    UI-->>S: “AI 正在后台解题…”（阶段+耗时）
    S->>E: 提交读题
    alt 当前目标证据已就绪
        E-->>S: 下一教学动作
    else 证据未齐
        E-->>S: 等待卡（真实阶段/已等秒数/先说说思路/问个问题）
        J-->>E: belief 就绪（版本+1）
        UI-->>S: 等待卡变为“可以继续了”
        S->>E: 点“继续引导”
        E-->>S: 下一教学动作
    end
```

### 3.2 首卡不依赖整题求解

首卡只用题面锚点与原文条件，生成读题任务：

- 文字题：词块标注（关键条件）+ 可选“说说你打算怎么入手”。
- 图片题：原图 + lasso/框选 + OCR 草稿确认；公式歧义先确认。
- 首卡展示与后台 job 登记在**同一 DB 事务**；事务提交后 job 才可被认领。
- 题干锁版前不判分、不触发依赖题意的求解；原图修订且坐标不兼容时要求重新标注。

### 3.3 有界等待，不是挂起连接

学生提交读题而当前目标证据未就绪时：

1. 保存读题提交（幂等收据），返回 `socratic_wait` 卡，结束本轮 SSE。
2. 卡片显示：真实阶段（检索/求解/核对）、已等待秒数、三个出口：
   - `wait_continue`：继续等（默认，前端每 1–2s 轮询快照，就绪后按钮变“继续引导”）；
   - `share_thought`：先写自己的思路（持久化为 `pending_input`，不判分）；
   - `ask_question`：问概念（走 §4 的提问优先）。
3. UI 主动等待上限 45s；达到后给“先按你的思路试一步 / 重试求解 / 换一道”，但**后台 job 不取消**，保留已登记任务与输入。
4. 后台绝对期限：普通题 75s、难题 105s（含排队与一次有界修复）；超时标 `failed/timeout`，保留已核对 claim，提供同题重试。

“阻塞等待”的产品语义是**等待态 + 明确出口 + 可恢复**，不是让 HTTP 请求悬挂；断线只断订阅，刷新按快照恢复。

### 3.4 job 生命周期与持久化

- 一个 session 一个 belief job（`job_generation` 唯一）；重复开题返回同一会话/job。
- 状态单调：`queued → retrieving → solving → verifying → ready|failed`；`partial` 表示至少一个子问已可推进。
- 后台用独立 DB session（`app.models.database.async_session_factory`）写 `plan["v4"].solution_belief` 与 `job`，按 `job_generation + lease_token` 复核；旧代际/租约过期不得写入。
- 前台请求不持有 DB 行锁等待模型；后台阶段心跳不覆盖整份 plan。
- 失败保留已验证 claim；同题重试生成新代际，复用仍有效事实与读题 checkpoint。
- 状态查询：新增 `GET /api/agent/tutor/sessions/{id}/state`，返回白名单字段（见 §8）。前端等待态轮询；拿到 `ready` 不自动推进，只更新按钮。

### 3.5 学生可见的“模型在思考”

- 只显示真实阶段与耗时，不显示原始思维链、置信度、JSON、模型路由。
- 不发布假百分比；有真实子问进度时显示“第(1)问已核对 / 第(2)问求解中”。
- `reasoning_content` 只允许在当次服务端调用内临时存在；不得进入 SSE、消息历史、快照、日志、审计、错误载荷。

## 4. 学生提问优先与知识回溯工具

### 4.1 回合解释

除协议动作（`tutor_action`、交互卡提交、恢复票、桥接票）外，纯文本先由受限分类器输出：

```json
{"kind": "answer|question|knowledge_gap|help|off_topic|new_problem",
 "has_attempt": false, "question_focus": "离心率", "kp_hint": "离心率",
 "confidence": 0.86, "ambiguity": null, "reason": "一句话"}
```

- 只有高可信单纯作答才判分/推进；阈值初始 0.80，用独立标注样本校准。
- 混合消息（“我猜是……为什么……”）先答疑，保留答题候选，学生确认后才判。
- `question/knowledge_gap/help/off_topic` 不消耗 move 预算、不写错因、不推进目标。
- 低置信/分类异常给“这是我的答案 / 我想问一下”澄清按钮，或给不泄题的短提示。

### 4.2 暂停/回答/恢复状态机

```
reading|guiding|waiting_for_belief
        │ 学生提问
        ▼
paused_for_question ──回答完成──▶ resume_offer
        ▲                            │
        │ 继续提问                    │ 点“回到这道题”
        └────────────────────────────┘
                                     ▼
                          原状态 + 原目标 + 原卡
```

- 暂停时保存 checkpoint：`{state, goal_id, interaction_id, card_ref, pending_input, generation}`；原卡保留可见，不销毁、不置灰，新回答卡追加在下方。
- 每次提问独立收据与序号；可连续提问；同一暂停代际下后问不使早问失效；最新有效恢复票在问题清空后可用。
- 回答模板取学生问法、已知事实与知识证据；若回答会泄露当前待证断言，改类比/概念公式/分层提示。
- 回答完成发 `socratic_resume`：“我们回到刚才的目标：<目标提示>” + “回到这道题”按钮；不自动推进。
- 后台 ready 与回答同时到达时：只更新状态，不夺焦点、不自动恢复。
- 切题/放弃/编辑题干：旧 job 不可发布；旧题迟到结果不得写到新题。

### 4.3 知识回溯是模型可按需调用的工具

工具：`knowledge_backtrack(kp_code_or_query, goal_ref, reason_code)`。

- 模型在以下情形**推荐高优先级**调用：学生明确说“这个知识点不会/没学过/忘了”；问题指向一个可教前置概念（如“离心率怎么求”）；错误答案暴露同一前置缺口。
- 服务端复用 `backtrack.build_backtrack_plan`：目标概念 + 至少两个连续 approved 前置关系（至少 3 个可教学节点）；输入脱离 `plan.steps` 与 `last_error_move`。
- 输出 `socratic_backtrack` 卡：目标概念、分层讲解、教材引用、可展开；关闭只影响界面；点“回到这道题”才提交恢复。
- 材料不足时如实降级：“当前教材/知识图谱缺少这一段”，给出可证部分、改问或重试；不得凭空补边/补引用。
- **选错结构化引导选项仍走确定性回溯**：判答为 wrong 后直接调用同一构建器，不依赖模型是否选择调用。
- 回溯卡历史行为修复：刷新/回看历史不自动弹层；同一时刻只允许一个回溯弹层；关闭后可按需“再看一次”。

### 4.4 与异步 job 的交互

- job 未 ready 时也能回答概念问题（RAG/KG 不依赖 belief）。
- 回答后：belief ready → `resume_offer`；未 ready → 回 `waiting_for_belief`（保留问题收据）。
- 学生在等待中写的思路：就绪后回显“你之前写过……”，由学生决定是否作为作答提交。

## 5. 预算、上下段与收束

### 5.1 计费单位与上限

**计费单位是“已提交且学生可操作的新主线教学动作”。** 初始读题、独立引导题/提示、要求学生操作的图、桥接、收束各计 1；对原卡的简短判定、可选展开、同卡更新、等待/连接状态、学生主动提问与恢复不另计。

| 难度 | 常规动作目标 | 全题硬上限 | 分段规则 |
|---|---:|---:|---|
| 简单 | 2–4 | 6 | 一段 |
| 普通 | 5–8 | 10 | 一段 |
| 难题 | 10–15 | 15 | 多小问必须上/下两段，每段 ≤10；上段预留 ≥3 个后段动作（含收束） |

- 初始读题计 1 个动作（进入 v4 引导时记入账本；不占目标 4 动作额度）。
- 同一目标最多 4 个计费动作；达到 4 仍未达成 → 归因、换更短方法或收束；禁止拆子目标重置计数。
- 多小问一律按 hard 预算（10–15，不受 solver 自报难度影响），并把每个小问拆成「理解与建模 / 推导与结论」两个目标（只拆目标，不在线预写内容）；每个目标至少 2 个正确动作后才允许完成，最多 4 个。简单题 1 个动作即可完成。普通/难题单问目标至少 2 个动作。
- 最后一个预算位供收束；预算不足时主动给“已证结论、卡点、下一动作”，可保存进度或由学生确认看局部讲解。
- 未证小问必须标“待完成”，不得截掉后续推导伪装成功。
- 服务端预算账本校验每个提交；提示词约束只是第一层，超限提交直接拒绝并返回可恢复冲突。

### 5.2 题面分段与上下段桥接

1. 题面锁版时从已确认文本/图片锚点提取小问；恰好两个小问 → 第(1)问上段、第(2)问下段；三问及以上按先决关系分两段，两段必须覆盖所有原问。
2. 上段目标全部完成（或有证据证明可桥接）→ 生成 `socratic_bridge` 卡：
   - 上段已成立结论（claim_id + version + statement）；
   - 符号/定义域/单位；
   - 可见图资产/视图状态；
   - 下段目标与依赖状态；
   - “继续第(2)问”按钮。
3. 点击消费一次性桥接票；下段首轮必须消费携带事实 ID/版本，不得重新读题或复述已知条件。
4. 桥接前校验：下段必需依赖均属同题且在上段已成立结论中可查；缺失/颠倒/失效 → 阻断桥接，给“补证/重试/回上段”，不得悄悄把两问缩成一问。
5. 下段可后台预解，但在桥接点击前不展示、不写入学生可见动作。

### 5.3 收束

- 所有目标完成：`socratic_complete` 卡，列出已证小问、关键方法、未证/待完成项、学情增量。
- 预算耗尽：收束卡 + “保存进度 / 看局部讲解 / 换一道”出口；不显示半截公式。

## 6. 长思考与长输出治理

### 6.1 事实：思考会吃满预算

本轮 Ark 探针实测：`deepseek-v4.1-flash` 在 `max_tokens=200` 下把 200 token 全部用于 `reasoning_content`，`finish_reason=length`，`content` 为空。任何“思考 + 正文共用一个 max_tokens”的调用都必须给足预算并检查结束原因。

### 6.2 分层预算

| 场景 | 预算与期限 | 失败处理 |
|---|---|---|
| 前台动作决策 | 单次 deadline 10s；输出 500–800 tokens；默认 thinking 关 | 空/截断/解析失败 → 一次更短 schema 重试；仍失败 → 模板化提示，不白屏 |
| 前台短答/选项 | 240–400 tokens；thinking 关 | 不足 2 项 → 确定性兜底方向 |
| 后台整题求解 | 整题 75s、难题 105s；正文 6000–10000 tokens；思考开 | 截断续写最多 1–2 次；仍截断 → `truncated`，保留已解析/已核对 claim，其余标 unresolved |
| 后台续写 | 每次 4000 tokens，同一 deadline | 超时/取消即停；不得用旧代结果补新代 |

- `finish_reason in {length, max_tokens}` 且结构化输出不完整 → **按拒绝处理**，不得机械补 JSON 当成功；一次有界修复后仍失败就诚实降级。
- 供应商差异按协议映射；只有供应商确实支持分开设置时才分别传 thinking/正文预算。
- 前台公开内容长度：`elicit/hint` ≤2 句 + 1 个问题/动作；`explain` ≤4 句并可折叠展开；超长截到句子边界并记 `trimmed=true`。
- 一次性只问一个主要问题；复杂概念卡分层展示，不把整段讲解塞进一张卡。
- 观测：`move_meta`（tokens/延迟/finish_reason/trimmed）、`belief_meta`（续写次数/截断/耗时/错误类型）。

### 6.3 不允许进入学生可见面的内容

原始 `reasoning_content`、内部置信度、计划 JSON、模型路由、供应商错误栈、半截公式、未验证断言。公开快照/历史/任务接口/审计各自白名单；序列化拒绝未知字段的反向测试为 P0。

## 7. RAG 与知识图谱：同一套引擎，逐步取证

- **同一入口**：文字、图片、简单、难题、多小问全部走同一 `KnowledgeContext` 构造与同一引擎；禁止按题型走“简化引擎”或跳过检索。
- 每次需要数学意义的动作（求解、推导/讲解、判答、回溯、图形教学）都构造：

```json
{"query": "题意+当前目标+学生这句话+必要跨段事实",
 "chunks": [{"chunk_id","doc_title","kp_code","quote","score","content_type"}],
 "kg_path": [{"kp_code","kp_name","depth","confidence","edge_status"}],
 "coverage": 0.0, "trace_id": "..."}
```

- 实时检索最多 6 条教材候选、12 条局部 approved 边；一次有效决策一般一次混合查询，低覆盖允许一次改写；同目标/同权限/同语料/同版本可复用，新目标/新知识意图/依赖变更强制重评。
- 前台初始知识等待预算 2s；后台按任务预算取更完整证据；超时分类降级。
- `explain/backtrack` 的 citations 不得为空；validator 拒绝无依据讲解；引用只能来自检索返回的真实切片，并验证可访问性与原文锚定。
- 数学断言核验口径（2026-11-27 产品决策）：**本轮不接入 SymPy / 交叉验证**。单路 solver 的「成稿 + 自洽检查」记为 `verification=self_consistency`，用于内部证据与卡片标注；`verified=true` 只表示该 claim 是可用的成立证据，不等于 SymPy 已核验；卡片显示「模型自洽」，不显示「已核实」。不把 SymPy 作为验收门禁，也不在讲解前阻塞等待符号验证。
- 验证扩展点：`guided_v4/verification.py` 提供 `VERIFICATION_MODE` 与 no-op 的 `verify_claims()`；后续接入 SymPy/交叉验证时只替换该模块，并按需把 claim 标为 `sympy|substitution|sample`，协议与前端标签已预留。
- 回溯至少 3 个可教学节点（目标 + 至少两条连续 approved 前置关系）；低覆盖如实降级。
- 缓存键覆盖 ACL/语料版本/图版本/embedding 配置/题目版本/目标概念/跨段依赖指纹；日志记录 `trace_id/cache_hit/selected_chunks/selected_edges/coverage/degraded_reason`。
- 教师 768 维索引与通用 1024 维索引不得交叉写入；只使用已授权教材切片。
- 进度与权限：学生 A 不得读取 B 的会话/证据/文件；AI 工具不得越过当前用户/项目边界。

## 8. 前后端接口

### 8.1 卡片类型

保留现有：`socratic_start`、`socratic_step_choice`、`socratic_interaction`、`socratic_backtrack`、`socratic_complete`、`socratic_confirm`、`socratic_nudge`、`socratic_detour`。

新增：

| 卡片 | 字段 | 行为 |
|---|---|---|
| `socratic_wait` | `stage, stage_text, elapsed_ms, can_continue, pending_input_saved, session_id` | 等待态；轮询快照；就绪后按钮变“继续引导”；提供“先说说思路/问个问题” |
| `socratic_qa` | `question, answer, citations, backtrack_card_ref, resume_ticket` | 插问回答；可展开引用；不自动推进 |
| `socratic_resume` | `goal_label, goal_hint, resume_ticket` | “回到这道题”按钮；一次性票 |
| `socratic_bridge` | `segment_from, segment_to, claims[], domains, figure_state, remaining_goals[], bridge_ticket` | 上下段桥接；点击消费一次 |

### 8.2 上行

沿用 `tutor_action/tutor_interaction`。v4 增量：

- `session_id`、`problem_revision`、`expected_turn_revision`；
- 普通卡带 `interaction_id`；恢复/桥接带 `ticket`；
- 新动作：`wait_continue`、`share_thought`、`resume_goal`、`enter_next_segment`、`retry_belief`、`abandon_problem`；
- 缺鉴权返回不可访问；过期动作返回可恢复冲突；不得自动寻址到其他会话。

### 8.3 快照

`GET /api/agent/tutor/sessions/{id}/state` 白名单：

```
session_id, problem_revision, turn_revision, job_generation, job_status_seq,
belief_version, stage, status_text, readiness, current_segment,
active_goal_public, active_card_ref, can_actions, safe_error_code
```

- 只读、归属校验；不含 claim 原文、原始推理、模型路由、内部置信度。
- 前端按题目版本/前台游标/任务代际/证据版本各自归约，丢弃迟到数据。
- 轮询有界退避：首轮约 1s，后续 2–5s，离开/终态停止。
- 若后续采用 SSE 续传，必须建设持久游标/事件 ID/重放与快照回退；现有 HTTP token 流不得冒充可重放任务流。

### 8.4 持久化

- 会话与 job 登记同库事务；job 唯一键 `(session_id, problem_revision)`。
- 前台状态、计数、已校验动作投影与结果收据同事务保存；学习/错题事件同事务或可审计幂等投递。
- 合法同键重试从收据恢复；同键异负载拒绝；双击靠一次性票与卡身份只生效一次。
- 后台写复核 `job_generation/lease_token/belief_version`；前台写复核 `turn_revision`；不持锁等模型。

## 9. 原图圈画、文字圈词与动态图形

### 9.1 圈画（多模态大胆设计）

- 坐标契约：归一化矩形 `[x,y,w,h]` 相对**纠正方向后的原图实际内容**，不是显示容器；上行必须带 `file_id、image_version、image_width、image_height、bbox_norm`。
- 提交内容：原图 + 标注 overlay + 裁剪区域 + 归一化 bbox + OCR 文本候选；服务端验证图像版本、坐标边界、非零面积。
- 视觉模型判断：选区是否覆盖题目条件、是否漏关键条件、是否圈到无关区域；返回结构化 `{selected_conditions, missing_conditions, wrong_region, confidence, feedback}`。
- 正负对照：同图同框数、不同位置必须给出不同判断；圈空白/无关处不得判对。
- 无视觉能力时提供原题可编辑确认或文字读题出口，并显式标 `vision_degraded`。
- 文字题：词块标注（tokens）沿用现有协议；同一引擎，不因无图跳过读题。

### 9.2 动态图形

- 复用现有 `conic` spec，新增可选参数：
  - `tangent: {enabled, label:"l"}`：动点 P 处切线；
  - `normal_through_origin: {enabled, label:"l1"}`：过 O 且垂直于 l 的直线；
  - `distance: {enabled, label:"d", show_readout:true, show_max:true}`：P 到 l1 的垂足/距离；
  - `max_distance: "a-b"`：由后端按 a,b 计算校验，不由 LLM 写死。
- 前端 `FigureConicInteractive` 拖动 P 时切线、垂线、垂足、距离、读数实时联动；所有坐标由 a,b,t 推导，不手写屏幕坐标。
- 数学验证：切线方程、垂线方向、距离公式、t=30/45/60°、极值 a-b、a=5,b=3 数值样本；多模态 QA 只检查元素/关系/标签/遮挡，不批准数学结论。
- 图形 QA 失败一次修复；仍失败降级为“可信静态图/文字说明”，动态图 PASS 不成立。

## 10. 实施切分与文件所有权

| 层 | 新增/改动 | 所有权 |
|---|---|---|
| 编排 | `services/api/app/skills/socratic_solver/guided_v4/`（state/prompts/engine/jobs/knowledge/budget/long_output） | 后端 A |
| 入口 | `main.py` 顶部按 `plan.engine`/开关委派；`agent_router.py` 快照端点与动作白名单 | 后端 A |
| 知识 | 复用 `kernel/rag.py`、`backtrack.py`、`kp_graph.py`；新增薄适配 `guided_v4/knowledge.py` | 后端 B |
| 图形 | `figure_renderer.py` conic 扩展；`FigureConicInteractive.vue` | 后端 B + 前端 B |
| 前端卡片 | `MessageBubble.vue` + 新组件 Wait/Qa/Resume/Bridge/Thinking | 前端 A |
| 前端交互 | `DialogView.vue`/`useChat.js` 等待轮询、暂停恢复、流中插问 | 前端 A |
| 圈画 | `AnnotateCanvas.vue` 原图坐标/宽高/file_id；后端校验 | 前端 B + 后端 B |
| 回溯 | `SocraticBacktrackCard.vue` 不自动弹、单例、恢复回调 | 前端 B |
| 验收 | `frontend/e2e/guided-v4-*.mjs`、`docs/superpowers/evidence/guided-v4/` | QA |

## 11. 与 v3/现有代码的差异与修正

| 项 | v3/现状 | v4 修正 |
|---|---|---|
| 首卡 | 现网读题卡已在求解前发（`main.py:529,1032`），但首个 guiding/planning 卡在 `_enter_planning/_await_solve_ready` 最多等 150s，且无可见 job 状态 | 读题卡与 job 同事务登记；guiding 不再整题阻塞，按当前目标 claim 就绪推进；未齐进等待卡 |
| 等待 | 有 `waiting_for_belief` 概念但无 UI/快照 | 新增 `socratic_wait` + 快照端点 + 45s 有界出口 |
| 插问 | 现网把自由文本尽量当作答推进；无暂停/恢复 | 明确 `paused_for_question → resume_offer`；不消耗预算、不写错因；不自动拉回 |
| 回溯 | 错选强制回溯可用；概念提问无统一工具 | 新增 `knowledge_backtrack` 工具；错选仍确定性触发 |
| 步数 | `policy.py` 只记录 oversplit | 服务端预算账本 + 4 动作/目标 + 硬上限；超限拒绝 |
| 分段 | 无真实两段状态 | `socratic_bridge` + 跨段 claim/版本/依赖指纹 |
| 长输出 | 续写 3 次、截断处理分散 | 统一截断=拒绝、分层预算、`move_meta/belief_meta` |
| RAG | 开场/回溯部分检索，步骤卡引用可空 | 每知识动作检索收据；explain/backtrack 引用非空；低覆盖降级 |
| 圈画 | 相对容器 bbox，无原图宽高 | 原图归一化 bbox + 原图/overlay/crop 三件套 |
| 图形 | 无切线/垂线/距离 | conic 可选扩展 + 数值真值 + 视觉 QA |

## 12. 验收与完成条件

- 纯文字简单/中档/难题、图片题、多小问大题全部走同一引擎。
- 关键场景必须有真实浏览器截图、请求/快照/DB 证据、教材引用、数学真值。
- 最终大题（2014 浙江理 21，fixture `docs/superpowers/evidence/guided-v4/fixtures/2014-zhejiang-q21.png`，SHA-256 `553736a7…`）最后跑，使用未预注入的原图与独立 run namespace。
- 通过 Workflow 编排并行 lane，至少两名子代理；功能、视觉、数学/知识分别独立评审；改代码者不得独自批准。
- 任一关键项 FAIL/BLOCKED → 不得写 FINAL COMPLETE；修复后重跑受影响 Gate。

## 13. 调研依据

- Ello 实时辅导：异步 planner/converser、流式动作解释器、按学生思考空档做慢推理；对应本设计“读题先出 + 后台 belief 并行”。[Teaching a child in <1000 ms](https://daily.dev/posts/teaching-a-child-in-1000-ms-the-architecture-behind-a-real-time-tutor-8t3zegwa2)
- CIRCSIM-Tutor / GUIDON：学生 initiative 可放到议程之上，回答后回原计划；进入子对话必须带回原上下文；对应 `paused_for_question → resume_offer`。[CIRCSIM mixed-initiative](http://cs.iit.edu/~circsim/documents/rfmis97.pdf) · [GUIDON](https://billclancey.name/Dialogue-Tutorials-Clancey-IJCAI1979.pdf)
- Goal-Oriented Dialogue Runtime：显式目标生命周期、暂停/恢复契约、跨目标失效；对应 checkpoint/resume ticket。[GODR](https://arxiv.org/html/2606.23797v1)
- 截断治理：结构化输出被 `finish_reason=length` 截断应按拒绝处理，不得机械补 JSON 当成功；对应 §6。[ADR-275](https://github.com/jgouviergmail/LIA-Assistant/blob/main/docs/architecture/ADR-275-Truncated-Structured-Output-Is-A-Refusal.md) · [LLM Runtime Engineering](https://github.com/wrongstack/wrongstack/blob/89ad6e45fad8e4942225fae52ed47b289ed40708/packages/core/skills/llm-runtime/SKILL.md)
- DeepSeek 思考模式：`reasoning_content` 与正文共用输出预算，`finish_reason=length` 表示截断；对应 §6 实测与预算。[DeepSeek Chat Completion](https://github.com/thevibeworks/deepseek-docs/blob/main/content/zh-cn/api/create-chat-completion.md) · [Web Tools](https://api-docs.deepseek.com/guides/web_tools/)
- 教育 GraphRAG：教材知识图谱/前置关系逐步检索；MathDial Tutor Prompt 显著优于 base prompt（更高 Success@N、更低 Telling@N）。对应 §7。[AI-Powered Math Tutoring](https://edtechdev.github.io/aied/articles/chudziak-ai-math-tutoring-platform/) · [GraphRAG Dual Knowledge Structure](https://ojs.aaai.org/index.php/AAAI/article/download/38479/42441)
- 多模态区域理解：区域裁剪 + 坐标 + 原图联合输入；视觉模型可做区域识别/推理/复核，但数学结论仍需独立验证。对应 §9。[VLM-R³](https://export.arxiv.org/pdf/2505.16192v1) · [v1 grounded reasoning](https://huggingface.co/datasets/kjunh/v1g/blob/e8e055ff7b9fa21843441e014c6896c795927709/README.md) · [Claude vision coordinates](https://platform.claude.com/docs/en/build-with-claude/vision-coordinates.md)
- 等待态 UX：真实阶段/耗时、可展开细节、明确完成信号、不阻塞其他操作；对应 §3/§6。[AI Loading UX](https://github.com/shipshitdev/skills/blob/366150f6ff4abf908164df8b94a6a49d65f46295/bundles/frontend/skills/ai-loading-ux/SKILL.md)
- 本轮 DeepSeek 搜索命中但仅作背景：Speculative/streaming TTC、SPORK 等 GPU 侧推测执行不直接适用于当前 HTTP 模型 API；本轮只采用应用层“先读题 + 后台算 + 有界等待”，不宣称 token 级推测解码。

## 14. 已定决策与遗留

已定：

1. 采用增量 move 引擎（§1 C），旧会话不迁移。
2. 等待是 UI 状态 + 快照轮询，不悬挂请求；45s 有界出口。
3. 提问优先、回答后按钮恢复；回溯工具可按需调用，错选强制触发。
4. 预算单位与上限按 §5.1；多小问两段 + 桥接。
5. 截断按拒绝处理；原始推理永不外泄。
6. RAG/KG 每知识动作取证；引用非空是硬门槛。
7. 圈画用原图归一化坐标；动态图扩展现有 conic。
8. 最终大题最后跑，原图 fixture 冻结。

遗留（不阻塞本轮，但需在 G0/G3 记录）：

- 现网 `plan.steps` 与 v4 belief 的共存细节需在 G0 按代码复核；v4 分支**完全不读取** `plan.steps`，旧字段仅保留给旧会话。
- 真实视觉模型对 848×222 小题图的 OCR 质量需实测；不足时走“可编辑原题确认”降级。
- 后台 job 的跨进程恢复：现网只有进程内 `_bg_solve_tasks`（`main.py:444,565`），本轮先加 `job_generation + lease_token + status_seq` 的 DB 状态与代际复核；跨进程重启恢复若无法在现有 Task 底座上安全落地，按 BLOCKED 记录，不用假租约冒充。

## 15. 反投机与黑箱验收（硬约束）

- 生产代码不得出现任何题目专用分支、题目 ID 白名单、预置答案/预置话术/预置教学步骤；测试 fixture 只存在于验收脚本与证据目录，不进入生产提示词或开场数据。
- 验收全部黑箱：真实 UI 上传/输入 → 公开 `/api/agent/chat` → 真实模型 → 真实 DB；禁止调用内部 eval 接口、禁止直接写 DB 注入答案、禁止用 mock 证明链路、禁止复用上一次 run 的会话/缓存。
- 同一套引擎必须覆盖未见过的新题；三个文字题和一道大题只是抽样，不是白名单。G2 增加批量回归（≥20 道，覆盖函数/数列/三角/解析几何/立体/概率；若真实模型成本/时长受限，至少 12 道并记录分母），断言：知识动作有 citations、预算不超限、无题目专用代码路径、会话隔离。
- 最终大题只作为“最后一道未见过的题”在黑箱中运行；测试脚本不得预注入题面/答案，不得在题目加载时写 belief；只能像普通学生一样上传原图、作答、提问、拖动图形。
- CI/评审增加静态检查：`guided_v4` 生产目录不得 import 验收 fixture、不得出现 fixture 文件名/SHA/答案字符串；发现即 FAIL。
- 规模目标：上传即建会话，不预生成教学脚本；后台 belief job 有并发上限（前台优先），失败可重试；新增题目不需要新增代码或提示词分支。
