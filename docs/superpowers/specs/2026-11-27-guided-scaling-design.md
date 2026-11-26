# 引导式解题：步数上限、大题分段、长输出治理与动态图形验收设计

> **已被取代**：本版仍以“预生成 PartPlan / plan.steps”为主链路，属于离线教学脚本思路。
> 新的底层设计见 `2026-11-27-guided-agent-platform-design-v2.md`（TeachingAgent move 循环，
> 不预生成学生脚本，solution_belief 仅作内部工具）。

日期：2026-11-27
状态：已废弃（仅保留作反思记录）
范围：学生端 `socratic_solver`、读题/图形物料、前端引导卡片与图形组件、浏览器视觉验收

## 1. 意图

这轮不是再加几个卡片，而是把引导式解题从“能走通”推到“可教、可控、可验收”：

1. 纯文字题（不上传图片）与图片题都要真实测试；
2. 题目引导步数必须可控：简单题更少，普通题 10 步以内，难题总量 10~15 步；
3. 多小问大题（示例：2014 浙江卷椭圆切线题）把引导链路拆成上下两段，
   上段结果要被下段继承，不能重新问、不能丢上下文；
4. 模型思考/输出过长时，速度与可读性不能崩：有预算、有续写、有精简、有可观察状态；
5. 动态图形不是装饰：切线、垂线、距离、极值要画对，并且能被多模态模型复核；
6. 验收必须走真实浏览器 + 截图，最后用大难题压测速度、分段引导和图形准确性；
7. 测试用 Workflow + 子代理并行审查，尽量缩短总时长。

## 2. 现状与证据

- `policy.py` 已有 `STEP_CAP_BY_DIFFICULTY = {easy:4, medium:6, hard:9}` 和
  `is_oversplit()`，但 `main.py` 只在 plan 里记录 `oversplit` / `oversplit_steps`，
  没有合并、重写或阻断；所以真实会话仍可能出现十几步。
- `prompts.py` 的 SOLVER 契约已写“简单 2~4、中档 3~6、难题 5~9”，但只是提示词，
  没有运行时兜底。
- 每步有 `ROUND_BUDGET_LIMIT = 8`（含提示/点选），但这是“单步轮次”，不是“总步数”。
- 无论文题/图题，目前没有“小问 part”模型；整道题一次性生成 steps。
- 求解预算：思考开 6000 / 思考关 4000，`finish_reason=length` 时最多续写 3 次
  （有效正文约 16k），没有总时长/总输出硬上限，也没有“过长时 UI 怎么退”的设计。
- 图形：`figure_renderer` 的 `conic` 支持曲线、焦点、焦半径、可拖动点；
  `FigureConicInteractive` 支持拖动点看定义式，但没有切线 l、过原点垂线 l1、
  点到 l1 的距离、距离最大值 a-b 的可视化。
- 读题：图片题已走 lasso 原图圈画，文字题已改为 LLM 分词 + quote 定位；
  这部分作为本轮基线，不推倒重来。

## 2.5 调研结论（DeepSeek 搜索）

这轮用 DeepSeek 搜索查了异步辅导、混合主动式对话、数学 GraphRAG/逐步 KG 检索三类资料，能直接支撑下面的设计：

1. **异步“规划者/对话者”分工**：Ello 的实时辅导架构把“教学规划”放在后台 planner，
   前台 converser 先接住学生；动作在模型还在生成时就流式执行，并对预测答案预生成分支
   （daily.dev《Teaching a child in <1000 ms》）。对应本设计：读题卡先发、解题计划后台跑、
   学生先做读题时 plan 可以继续生成。
2. **思考与回复可以并发**：AsyncReasoning（arXiv 2512.10931）让 thinking 流与 response 流
   共享 KV cache 并行的“双视角”，并在思考落后时暂停回复等待。对应本设计：状态事件只展示
   阶段/进度，不展示原始思维链；计划未就绪时，读题卡可以继续，但下一步必须等 plan_ready。
3. **长任务与连接解耦**：异步任务/流式执行文章（CSDN 2026）与 DeepTutor 的 Solve WebSocket
   都把任务建模为带 `task_id/status/progress/result` 的有序事件流，断线只断订阅、不取消后台任务，
   支持 Last-Event-ID 续传。对应本设计：`solve_job` + `solve-status`/SSE + 可恢复状态，不用
   “一直挂着一个 HTTP 连接”。
4. **混合主动式辅导**：CIRCSIM-Tutor/AutoTutor 一系的研究把学生主动提问视为 initiative，
    Tutor 可以选择“回答后回到原计划”“改计划”“先记入议程”；Collagen 用分段交互历史与
   焦点栈支持“回到之前某一步”。对应本设计：学生提问优先、引导暂停、回答后给“回到第 n 步”
   选项，而不是强行拉回。
5. **数学 RAG + 图谱要逐步检索**：KG-RAR（arXiv 2503.01642）在每一步推理前做层次化 KG
   子图检索，并有 post-retrieval 过滤/评分；Dual-index RAG（Discover Computing 2026）把
   语义检索与结构（图谱）检索融合后再做相关性过滤与教学对齐。对应本设计：每一步、每一段、
   每一次学生提问都必须走同一套 `KnowledgeContext`，不能只在开场检索一次。
6. **用户在工作期间插话的产品化**：Claude Code 的消息队列把用户新消息按优先级入队，
   用 QueryGuard 状态机避免并发冲突，并把“用户在你工作时发来的消息”原样交给模型判断。
   对应本设计：学生提问不是异常分支，而是引导状态机里的正常 `paused_for_question` 状态。

## 3. 备选方案

### 方案 A：只收紧提示词与步数锚点

把“简单 2~4、中档 3~6、难题 5~9、总步数 ≤15”写得更硬，让模型自己遵守。

- 优点：改动最小、没有新状态。
- 缺点：模型仍可能超；大题仍是一口气生成，分段与上下文继承没有落点；
  无法给 UI 一个可靠的“已超限/已精简”状态。**不作为主方案。**

### 方案 B：只在运行时裁剪/合并

求解完再按 `step_cap_for` 合并相邻步骤，超过 15 步就截断。

- 优点：一定有上限，实现直接。
- 缺点：合并可能破坏教学顺序；大题的第二问会被截掉或失去第一问结果；
  截断对学生是“突然没了”，不是教学设计。**只作为兜底，不作为主方案。**

### 方案 C（推荐）：LLM 教学分段计划 + 运行时硬治理

先让 LLM 做一次“教学分段计划”，输出 parts、每段目标、步数预算、要带走的上下文；
求解按 part 逐段生成；运行时再用硬上限/合并/衔接卡兜底。

- 优点：大题天然按小问分段；每段步数可控；上下文有明确载体；
  提示词与运行时各司其职，出问题能定位是“计划错”还是“生成超”。
- 代价：多一次轻量 LLM 调用（约 1~2s），多一个 part 状态与衔接卡。

**采用 C；A 的提示词约束保留，B 作为最后一道保险。**

## 4. 设计

### 4.1 教学分段计划（PartPlan）

新增一次受限 LLM 调用（scene=`socratic_part_plan`），输入：清洗后的题干、难度、
是否有小问、图片 OCR（若有）。输出严格 JSON：

```json
{
  "is_multi_part": true,
  "total_budget": 12,
  "split_reason": "按题面(1)(2)两个小问分段",
  "parts": [
    {
      "part_no": 1,
      "label": "第(1)问",
      "question_text": "已知直线 l 的斜率为 k，用 a,b,k 表示点 P 的坐标",
      "goal": "用判别式/切线条件把 P 的坐标写成 a,b,k 的函数",
      "step_budget": 5,
      "carry_context": ["P 的坐标表达式", "切线与椭圆相切的条件"]
    },
    {
      "part_no": 2,
      "label": "第(2)问",
      "question_text": "过原点 O 作 l 的垂线 l1，证明 P 到 l1 的距离最大值为 a-b",
      "goal": "用第(1)问的 P 坐标表示距离，并求最大值",
      "step_budget": 6,
      "carry_context": ["P 的坐标表达式", "l 的斜率与 l1 的斜率关系"]
    }
  ]
}
```

规则：
- 单问简单题：`is_multi_part=false`，一个 part，`total_budget` 按难度 2~6；
- 多小问：默认按题面小问分段；若小问超过 2 个，合并为“上/下”两段，
  每段 4~8 步；`total_budget` 硬上限 15；
- 没有小问但步骤天然很长（证明题）：`is_multi_part=true`，按“建模/推导”和
  “结论/验证”分两段，`split_reason` 说明是步骤分段；
- 校验：part 数 1~2；每段 `step_budget` 1~10；总和 ≤15；`question_text` 必须
  能在原题中找到依据（同现有 quote grounding 思路）；不合法重试一次，仍失败
  则单段 + 运行时硬上限。

### 4.2 求解与硬治理

- `_solve_verified` 按 part 调用：一次只解当前 part 的 `question_text` + 原题背景，
  不再一次性生成全题。
- 计划写入 `plan.parts[]`、`plan.current_part`、`plan.part_context`；
  `plan.steps` 仍是全局顺序，带 `part_no`。
- 硬上限：
  - `MAX_TOTAL_STEPS = 15`；
  - `MAX_PART_STEPS = 10`；
  - `STEP_CAP_BY_DIFFICULTY` 继续作为提示词锚点；运行时以 part 预算为准。
- 超限处理顺序：
  1. 一次 LLM `coalesce_steps`：只合并“同一推理动作被拆成多步”的相邻步骤，
     保留每步断言；不得合并跨 part；
  2. 仍超：按 part 预算保留关键断言，合并纯计算/重复结论；
  3. 最后才截断，并写 `plan.steps_truncated=true`，UI 明确显示“已精简”，
     不静默丢步骤。
- `is_oversplit` 从“记录”改为“触发治理”；治理后写 `oversplit_before/after` 观测。

### 4.3 上下段衔接

- 第 1 段最后一步完成后，不发下一段第一步，先发 `socratic_part_bridge` 卡：
  - 上段目标是否达成；
  - 带走的结论/公式/图形（来自 `carry_context` 与真实 step assertions）；
  - “继续第(2)问”按钮；
  - 不泄露第 2 问答案。
- 点击后进入第 2 段，首条 AI 文本先做 2~3 句“上段回顾 + 本段目标”，
  再把 `part_context` 注入求解/引导 prompt：
  - 原题全文；
  - 上段 question_text、关键 assertion、最终结果；
  - 上段图形/坐标约定；
  - 上段未解决/需要验证的点。
- 第 2 段不得重新问“已知什么/要求什么”；读题复述只在第 1 段做一次。
- 上下文落 `plan.parts[i].result` 与 `plan.part_context`，幂等合并，刷新可恢复。

### 4.4 长思考/长输出治理

- 默认快速模式：socratic 求解 `thinking=false`；难题可在输入区显式开“深度思考”。
- 预算：
  - 思考开：思考 3000 + 正文 4000；
  - 思考关：正文 4000；
  - 每 part 最多续写 2 次（约 12k 有效正文），总时长 90s/part；
  - 超过预算：保留已生成且可解析的步骤，标记 `truncated`，UI 给“继续生成/精简重排”，
    不显示半截公式。
- 提示词“简洁契约”：
  - 每步 1 个推理动作、断言 ≤1 行、原因 ≤1 句；
  - 不重复前面已得结论；
  - 引导卡一次只问一个问题，≤2 句；
  - 复杂计算走 TIR，不展开几十行代数。
- 后处理：
  - 去重最终结论；
  - 合并纯计算微步；
  - 超长 reason 截到句子边界；
  - 失败/截断走 `socratic_degraded` 或“精简版 + 重试”，不白屏。
- 观测：`plan.solve_meta = {finish_reason, continuations, output_chars, elapsed_ms,
  truncated, part_no}`；日志与完成卡可回放。

### 4.5 动态图形：椭圆切线/垂线/距离

在现有 `conic` 类型上扩展（不新建平行图形内核）：

- 后端 `conic` params 新增可选：
  - `tangent`: `{enabled, label:"l"}`，在动点 P 处画椭圆切线；
  - `normal_through_origin`: `{enabled, label:"l1"}`，过 O 作切线垂线；
  - `distance`: `{enabled, label:"d", show_readout:true, show_max:true}`，
    画 P 到 l1 的垂足/距离段，读数 `d(P,l1)`；
  - `max_distance`: `a-b`（由后端按 a,b 计算校验，不由 LLM 写死）。
- 前端 `FigureConicInteractive`：
  - 拖动 P（参数 t）时，切线、垂线、垂足、距离实时联动；
  - 读数显示 `d`，并显示理论最大值 `a-b`；
  - P 接近极值点时高亮，可“播放”一圈观察距离变化；
  - 所有坐标由 a,b,t 推导，不允许手写屏幕坐标。
- 图形计划 prompt：给大题的图输出上述 params；校验 a>b>0、P 在椭圆上、
  切线与椭圆只有一个公共点（数值抽样校验）。
- 多模态图形 QA：
  1. 浏览器渲染截图；
  2. 视觉模型对照原题图，检查“椭圆/切线 l/P/垂线 l1/O/距离”是否齐全、
     关系是否正确、标签是否对应；
  3. 不一致 → 一次 spec 修复 → 再渲染；仍不一致则降级为“示意图 + 文字说明”，
     并记录 `figure_qa_failed`。
- 公式校验：切线方程 `x0*x/a² + y0*y/b² = 1`；l1 方向为切线法向；
  距离最大值 `a-b` 用 SymPy/数值抽样验证；单测覆盖 t=30°/45°/60° 与极值点。

### 4.6 RAG + 知识图谱：同一套引擎，逐步检索，不许遗漏

这是硬约束，不是“最好有”：

- **同一入口**：文字题、图片题、简单题、大题、多小问，都走同一条
  `ProblemResolution → PartPlan → SolvePart → GuideStep → Backtrack`；禁止按题型/学科走
  另一套“简化引擎”或跳过检索。
- **KnowledgeContext**：每一步求解/讲解/判答/回溯都构造同一结构的上下文：
  ```json
  {
    "query": "本题当前步骤的检索式",
    "chunks": [{"chunk_id","doc_title","kp_code","quote","score","content_type"}],
    "kg_path": [{"kp_code","kp_name","depth","confidence","evidence"}],
    "coverage": 0.0,
    "retrieval_trace_id": "..."
  }
  ```
  检索式 = 原题 + 当前 part 目标 + 当前 step assertion/reason + 学生问题（若有）；
  不是只拿原题检索一次就复用。
- **每步引用**：步骤卡的 LLM prompt 必须带 `KnowledgeContext`，产出的 step 必须有
  `citations`（至少 1 条教材切片）；validator 找不到引用就重试/降级，不静默通过。
- **大题分段**：每个 part 独立检索；part 2 的检索式包含 part 1 的结果/约定；`part_context`
  里同时带 part 1 的 `retrieval_trace`，避免“第二问重新猜”。
- **知识图谱**：回溯/学生知识缺口走同一 `prereq_paths`/`prereq_layers`；至少 3 层可教学
  节点，边必须 `approved`；不因题目难而降低层数要求。
- **可观察**：`plan.retrieval_trace[]` 保存每步 query/chunk ids/kg path/coverage；
  完成卡/回溯卡显示来源；测试断言每一步都有 citations。
- **测试**：三道验收题 + 大题 + 一个纯文字简单题，全部断言 `citations` 非空、
  `retrieval_trace` 覆盖所有 step、回溯 `kg_path` 深度 ≥3。

### 4.7 异步解题：先给读题，后台同步求解，未就绪时阻塞等待

目标：不让学生等“整题解完”才看到第一屏；同时不伪造进度、不丢用户输入。

**状态机**：

```
received → reading_ready → solving_background → plan_ready → guiding
                │                    │
                │                    └─ failed/timeout → degrade/retry
                └─ student_finished_reading → waiting_for_plan (阻塞/排队)
```

- `POST /api/agent/chat` 立即：创建 session、发 `socratic_start` + 读题卡（标注/lasso）、
  启动后台 `solve_job`；**不等待**求解完成。
- 后台 job：`ProblemResolution` → `PartPlan` → 逐 part 求解 → 校验 → 写
  `plan.plan_status='ready'`；全过程写 `solve_status`（stage/elapsed/part）。
- 前端在读题阶段显示“AI 正在后台解题…”（真实阶段：检索/分段/求解/校验），
  不展示原始思维链，不显示假百分比。
- 学生做完读题卡：
  - `plan_status=ready` → 正常进下一步；
  - `plan_status=pending` → 进入 `socratic_plan_wait` 卡：显示真实阶段 + 已等待秒数，
    提供“先说说你的思路”（free_text，存入 `pending_reading_input`）与“再等等”；
    后台 ready 后自动继续，把 pending 输入按阅读作答/尝试处理；
  - 超过 `PLAN_WAIT_TIMEOUT`（建议 60s）→ 给“先按你的思路试一步 / 换一道 / 重试”出口，
    绝不空转。
- **连接与恢复**：后台 job 与 SSE 解耦。前端用
  `GET /api/agent/tutor/sessions/{id}/solve-status`（1s 轮询，或 SSE `Last-Event-ID`）
  获取状态；断线/刷新后恢复；job 不因断线取消。
- **幂等/取消**：一个 session 只允许一个 solve job（Redis/DB 锁 + `solve_id`）；
  用户停止/换题 → 标记 cancel，后台任务检查取消点后退出；已完成结果缓存，重发不重解。
- **多段大题**：part 1 ready 后即可开始引导；part 2 可在后台预解（prefetch），
  但**不提前展示**，桥接卡点击后再 reveal；part 2 的上下文由 part 1 结果构造。
- **调研依据**：Ello 的 async planner/converser、AsyncReasoning 的 thinking/response
  并发、DeepTutor/异步任务文章的 task_id/status/Last-Event-ID 模式。

### 4.8 学生中途提问：暂停引导、优先回答、知识缺口自动回溯、回答后给“回到第 n 步”

当前“所有消息都当作答、强行拉回”的智能度问题必须改掉。

**回合分类**（LLM 受限分类，非规则关键词）：

```json
{
  "kind": "answer | question | knowledge_gap | help | off_topic | new_problem",
  "kp_hint": "离心率",
  "confidence": 0.0,
  "reason": "一句话"
}
```

- 明确 `tutor_action`、交互卡提交、选项点击 → 仍走原协议，不分类；
- 附件/完整新题 → 走 new_problem；
- 其余文本先分类；`answer` 才进入判答/推进；
- `question / knowledge_gap / help / off_topic` 不消耗 step、不写错因、不增加 wrong_count。

**暂停/恢复状态机**：

```
guiding ──student_question──▶ paused_for_question
   ▲                                  │
   │                                  ├─ answer (RAG/KG, citations)
   │                                  ├─ knowledge_gap → backtrack tool → socratic_backtrack
   │                                  ▼
   └──────── resume_offer ◀── 回答完成 ──┘
                │
                └─ 学生点“回到第 n 步” → guiding（原 step 原样恢复）
```

- 暂停时保存 `paused_step`、`paused_interaction_id`、`pending_resume=true`；
  原步骤卡不销毁、不置灰，只是被新回答卡推到下方。
- 回答卡（`socratic_qa`）带教材引用；若分类为 `knowledge_gap` 或 LLM 判断“这个疑问
  需要前置知识”，自动调用 `knowledge_backtrack` 工具，生成现有回溯卡（按需、可取消）。
- 回答完成后发 `socratic_resume` 卡：
  “我们回到第 n 步：<原步骤提示>” + “回到这一步”按钮；可附“继续问这个知识点”。
- 学生可以连续提问；每次回答都回到 resume_offer，不自动推进。
- **优先级**：学生问题 > 脚本步骤；但如果回答会泄露当前 step 答案，改为分层提示/回溯，
  不直接给答案（沿用 leak 规则）。
- **工具化**：把 `build_backtrack_plan` 包装成 `knowledge_backtrack(kp_code|query, reason)`
  工具；学生提问时由 LLM 决定是否调用（高优先级推荐），选错选项触发的回溯仍是强制直调。
- **与异步求解交互**：plan 还在后台跑时提问 → 先答（RAG/KG 不依赖 step plan），
  回答后若 plan 已 ready 则给 resume；否则进 plan_wait。
- **持久化**：`plan.guiding_state`、`plan.paused_step`、`plan.student_questions[]`、
  `plan.resume_offer`；刷新后可恢复 resume 卡。
- **调研依据**：CIRCSIM/AutoTutor 的 mixed-initiative 响应分类、Collagen 的焦点栈/
  分段历史、Claude Code 的用户插话队列。

### 4.9 验收矩阵

| 场景 | 触发 | 必须看到 | 证据 |
|---|---|---|---|
| 纯文字简单题 | 输入短题，不上传图 | 2~5 步、无图片、LLM 分词、完成卡 | 浏览器截图 + 请求体 + plan.steps |
| 纯文字中档题 | 输入三题之一 | ≤8 步、错因/回溯仍可用 | 浏览器截图 + DB |
| 多小问大题 | 2014 浙江椭圆题 | 上/下两段、桥接卡、上下文继承、总步数 ≤15 | 分段截图 + plan.parts + 计时 |
| 长输出 | 难题 + 深度思考开 | 有预算/续写/精简提示，不白屏 | 日志 + UI 截图 + solve_meta |
| 动态图 | 大题第(1)(2)问 | 切线/垂线/距离/最大值正确联动 | 截图 + 视觉复核 + 单测 |
| 图形 QA | 渲染后 | 视觉模型对照原图通过 | QA 记录 |

测试编排：
- Phase 1（静态/单测）：part plan 校验、step 治理、预算、图形数学、prompt 契约。
- Phase 2（浏览器文字题，并行）：一个登录上下文开 3 个 page，分别跑三题；
  截图 + 请求 + DB 快照。
- Phase 3（大题，最后）：单独跑，逐段截图、计时、图形复核；用 Workflow
  子代理分别做功能/视觉/图形/上下文审查，主代理汇总返工。
- Phase 4（回归）：全量相关单测 + 前端 typecheck/build/test；更新验收文档。

### 4.7 风险与回滚

- 分段过碎：桥接卡与 `part_context` 保证连续；若 part 计划不合法，回落单段 +
  硬上限，不阻塞开场。
- 合并步骤损伤教学：只合并“同一动作的微步”，保留断言；合并前后写观测。
- 预算截断：保留可解析步骤 + 明确 UI 状态 + 重试，不显示半截公式。
- 图形扩展影响旧题：`tangent/normal/distance` 全部 optional，旧 conic 参数不变；
  新字段只在新题出现。
- 视觉 QA 误判：视觉模型只做“关系/标签/缺失”检查，最终以数值单测和浏览器
  截图为准；不允许模型改数学结论。

## 5. 交付顺序

1. PartPlan + 运行时步数治理（不改前端也能先测 plan/DB）；
2. 桥接卡与 part_context（前端 + 后端）；
3. 长输出预算/续写/精简与 UI 状态；
4. conic 切线/垂线/距离 + 图形 QA；
5. 文字题并行浏览器验收；
6. 大题最后压测 + 视觉/功能/图形独立审查；
7. 回归与验收文档。

## 6. 需要批准的决定

- 大题默认按小问分两段；无小问但步骤长时按“建模/结论”分两段。
- 单题总步数硬上限 15，单段 10；简单题 2~5。
- 默认快速模式（thinking 关），难题显式开深度思考。
- 图形扩展走现有 `conic`，不新建第二套图形内核。

批准后进入实现；实现阶段不再逐步询问，除非遇到会破坏数据/不可逆的边界。
