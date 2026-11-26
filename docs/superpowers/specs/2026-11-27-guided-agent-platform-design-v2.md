# 智能体教学平台：引导式解题的底层重设计（v2）

日期：2026-11-27
状态：待批准（批准后才进入实现）
取代：`2026-11-27-guided-scaling-design.md`（v1 的 PartPlan + 预生成步骤仍是离线脚本思路）

## 0. 彻底反思：v1 错在哪

你说得对，v1 的核心仍然是“离线教学脚本”：

- `PartPlan` 先给每题生成 parts、每段 step_budget、每段 question_text；
- 求解器再一次性生成 `plan.steps`；
- 引导时按 `current_step` 把预生成的步骤一张张发出去；
- 步数超了就合并/截断这份脚本；
- 学生提问被当成异常分支，强行拉回脚本。

这套东西只对少量题有效。面对成百上千道题，它的问题不是“调优”，而是方向错误：

1. **每题生成一份脚本**：成本高、慢、不可复用；题目一变，脚本就废。
2. **脚本是死的**：学生的真实思路、卡点、提问、情绪都不在脚本里；只能“按剧本走”。
3. **步数治理是修剪脚本**：不是教学决策；合并/截断会破坏教学顺序。
4. **异步只是把脚本生成挪到后台**：学生仍然在等同一份脚本，不是真正的智能体。
5. **RAG/KG 是外挂**：开场检索一次、步骤卡贴引用，不能支撑每一步的推理与回溯。
6. **提问是异常**：学生问“离心率怎么求”时，系统只想着回到脚本，智能度极差。
7. **不可扩展**：每加一类题、一种问法、一个知识缺口，就要改脚本/加分支；这不是平台。

**平台的最小单位不是“一份解题脚本”，而是“一个有状态、会用工具、会做下一步教学决策的智能体”。**

这版设计把内核换掉：不预生成学生要走的脚本；只维护状态、目标、证据和工具；
每一步教什么、问什么、要不要回溯、要不要画图，由教学智能体在线决定。

## 1. 目标与非目标

### 目标

- 任意高中数学题（文字/图片、简单/中难/多小问）走同一套智能体教学引擎；
- 不预生成、不存储、不重放“每题教学脚本”；
- 每一步都有真实教材检索（RAG）与知识图谱（KG）依据；
- 学生中途提问优先处理，可暂停/恢复，不强行拉回；
- 知识缺口可按需触发回溯卡（3 层以上），选错选项的回溯仍然强制；
- 总教学动作有硬预算（简单 4~6，普通 ≤10，难题 10~15），但不是截断脚本；
- 解题/讲解/图形生成可异步，先给读题；未就绪有真实状态与可执行出口；
- 动态图（切线/垂线/距离/极值）可视化正确，可被多模态复核；
- 可用 100+ 题回归，不靠题目专用代码/提示/脚本。

### 非目标

- 不追求“一次生成完整教案再照着念”；
- 不追求把所有题都做成固定模板；
- 不把原始思维链展示给学生；
- 不为某一道题写专用分支；
- 不把测试自动化脚本混进产品逻辑。

## 2. 核心对象：状态、目标、证据、工具

### 2.1 TeachingSession（会话状态）

```json
{
  "problem": {
    "text": "清洗后的题干",
    "source": "text|image_ocr|image_vision",
    "sub_questions": ["(1)...", "(2)..."],
    "image_file_ids": []
  },
  "solution_belief": {
    "status": "pending|partial|ready|failed",
    "claims": [{"id","statement","depends_on","verified","evidence"}],
    "final_answer": "...",
    "version": 3
  },
  "learner_state": {
    "mastery": {"kp_code": 0.42},
    "misconceptions": [],
    "help_signals": 2,
    "recent_attempts": []
  },
  "agenda": {
    "goals": [
      {"id":"g1","kind":"establish|derive|verify|reflect","text":"建立切点条件",
       "status":"pending|active|done|blocked","evidence":[],"budget":3}
    ],
    "current_goal": "g1",
    "phase": "part1|part2"
  },
  "dialogue": {
    "state": "guiding|paused_for_question|answering|resume_offer|waiting_for_belief",
    "paused_goal": null,
    "resume_target": null,
    "pending_input": null
  },
  "budgets": {"moves_used": 3, "moves_limit": 12, "goal_moves": 1, "goal_limit": 4},
  "evidence": {"retrieval_trace": [], "figures": [], "citations": []}
}
```

关键区别：

- `solution_belief` 是**内部正确性支撑**（类似老师的草稿/证明图），不是学生要走的脚本；
  它可以部分、可以失败、可以后台补全，学生看不到它的完整内容。
- `agenda` 是**目标**（建立条件、推导、验证、反思），不是“第 1 步说什么、第 2 步说什么”；
  目标可增删、可重排、可合并。
- `dialogue` 是真正的教学状态机；学生提问是一个正常状态，不是异常。

### 2.2 Move（教学动作）

教学的最小单位是 move，不是 script step：

```json
{
  "move": "orient|elicit|hint|explain|check|backtrack|figure|reflect|resume|close",
  "goal_id": "g1",
  "content": "面向学生的一句话/一张卡（在线生成）",
  "expect": {"kind":"text|choice|interaction|none","success_signal":"..."},
  "citations": [{"doc_title","chunk_id","quote"}],
  "figure": null,
  "budget_cost": 1
}
```

- `elicit`：把思考空间还给学生（问一个具体问题/发一个交互卡）；
- `hint`：分层提示，不直接给答案；
- `explain`：讲一个概念/关系，必须带教材引用；
- `check`：判答/验证；
- `backtrack`：知识回溯（3 层以上）；
- `figure`：动态图；
- `reflect`：复盘/自我解释；
- `resume`：从学生提问回到原目标；
- `close`：结束/换题。

每个 move 由 LLM 在线选择并生成内容；**没有 step_index 驱动的预生成脚本**。

## 3. 教学智能体循环（每一轮）

```
学生输入/交互
  ↓
① 观察：消息、交互 payload、附件、时间、当前状态
  ↓
② 解释：LLM 受限分类（answer / question / knowledge_gap / help / off_topic / new_problem）
  ↓
③ 检索：RAG + KG（原题 + 当前 goal + 学生这句话）
  ↓
④ 决策：LLM 输出 Move JSON（选 move / goal / content / expect / citations）
  ↓
⑤ 校验：泄题、引用、长度、数学正确性（verifier/SymPy）、图形参数
  ↓
⑥ 执行：token/card/figure/status；持久化状态
  ↓
⑦ 评价：下一轮根据学生回应更新 goal/evidence/learner_state
```

### 3.1 解释（turn interpretation）

不是关键词规则，LLM 带上下文输出：

```json
{"kind":"answer|question|knowledge_gap|help|off_topic|new_problem",
 "goal_hint":"g1","kp_hint":"离心率","confidence":0.86,"reason":"..."}
```

- 交互卡提交/选项点击/明确的 `tutor_action` 仍走协议，不重复分类；
- 附件/完整新题 → new_problem；
- 其余文本分类；`question/knowledge_gap/help` 不消耗 move 预算、不写错因。

### 3.2 决策（move selection）

LLM 输入：问题、agenda、当前 goal、learner_state、evidence、学生这句话；
输出上面的 Move JSON。约束：

- 一次只做一个 move；
- `elicit` 必须先给学生可操作的下一步，不能一上来讲完；
- `explain` 必须引用至少 1 条教材切片；
- `backtrack` 必须来自 KG 的 approved 前置路径（至少 3 层可教学节点）；
- `figure` 必须来自结构化图形 spec，不能是模型自由 SVG；
- 不得给出 `solution_belief` 中当前 goal 的最终结论（防泄题）；
- 内容长度：≤2 句 + 1 个问题/动作；超长由 validator 截到句子边界并记 `trimmed`。

### 3.3 评价（goal progress）

- 学生回答后，`check` move 用 LLM + verifier 判定：
  - `goal_achieved`：更新 goal 状态与 learner_state；
  - `partial`：同 goal 换一种 elicit/hint；
  - `wrong`：错因分析 + 可选 backtrack（选错选项的回溯强制）；
  - `question`：暂停当前 goal，进入问答。
- **进度由证据决定，不由“脚本第几步”决定**；一个 goal 可能一次就过，也可能拆成两个子 goal。

## 4. RAG + KG：每一步都是同一套引擎

硬约束：

- 每次 move 决策前都调用 `knowledge.retrieve(query, filters)`：
  - query = 原题 + 当前 goal + 学生这句话 + 上一步证据；
  - 返回 chunks（doc/chunk/kp/quote/score）+ KG 子图 + coverage；
- `explain/backtrack` 的 citations 不得为空；validator 拒绝无依据讲解；
- `backtrack` 用同一 `prereq_paths`，approved 边，≥3 层；不因题目难而减少；
- 大题每个 goal/每段独立检索；part 2 的 query 带 part 1 的结果与证据；
- `solution_belief` 的每一步 claim 也带 citation/verifier 结果；
- 所有题目（文字/图片/简单/难/多问）同一套；没有按学科/题型绕过检索的分支；
- `plan.evidence.retrieval_trace` 记录每次 query、chunk ids、kg path、coverage；
- 测试断言：每个 explain/backtrack/step 都有 citations；回溯 kg_path ≥3；100 题抽样
  retrieval 覆盖率不低于阈值。

## 5. 异步：先读题，后台建 solution belief

### 5.1 为什么不预生成教学脚本

后台生成的是 `solution_belief`（claim/derivation graph + verifier），**不是**学生要走的
move 序列。学生看到的每一步仍由 agent 在线决定。

### 5.2 流程

```
POST /chat
  → 创建 session（state=reading）
  → 立即发读题 move（lasso/annotate，LLM 生成读题重点）
  → 启动 background job: resolve_problem → build_solution_belief
  → SSE/status: retrieving → solving → verifying → belief_ready
```

- 学生做读题时，belief 在后台继续；
- 读题提交：
  - belief ready → agent 正常决策下一步；
  - belief pending → 不硬等一份脚本：agent 可以先用 RAG/KG 评价读题、问一个具体问题，
    或进入 `waiting_for_belief`（真实阶段 + 可等待/先说说思路）；
  - 超过 `BELIEF_WAIT_TIMEOUT`（建议 45~60s）→ 给“先按你的思路试一步 / 换一道 / 重试”，
    不空转、不假进度。
- belief 是工具结果，不是教学脚本；即使 belief 失败，agent 仍可用 RAG/KG 进行
  概念讲解/读题/提问，或诚实降级。
- 多小问：belief 可按 sub-question 分段；part 2 可后台预取，但在 agenda 到达前不展示。
- 任务与连接解耦：`solve_job` 状态落 DB/Redis；前端轮询 `solve-status` 或 SSE
  `Last-Event-ID`；断线不取消任务；完成结果可恢复。
- 幂等：一个 session 一个 belief job（锁 + solve_id）；停止/换题取消；完成缓存。

## 6. 预算：move 预算，不是脚本步数

- `MAX_MOVES = 15`（难题）/ `10`（普通）/ `6`（简单）；
- `MAX_GOAL_MOVES = 4`；一个 goal 超过 4 个 move 仍未达成 → 拆小 goal 或 backtrack；
- 预算耗尽 → 必须 `reflect`/`close`/建议换题，不截断脚本；
- 大题按 sub-question 分成 phase（part1/part2），phase 是 agenda 的分组，不是预写脚本；
- 桥接：part 1 的 goals 完成后，agent 生成一个 `resume/orient` move：
  回顾已得结论 + 带走的证据 + “继续第(2)问”按钮；part 2 的 agenda 继承 part 1 的
  solution_belief 与 evidence。
- 步数观测：`moves_used`、`goal_moves`、`phase`、`budget_exhausted`；
  100 题测试断言不超过上限。

## 7. 学生中途提问：优先级与恢复

- 分类为 `question/knowledge_gap/help`：
  - `dialogue.state = paused_for_question`，保存 `paused_goal`、`resume_target`；
  - **不消耗 move 预算、不写错因、不推进 goal**；
  - 用 RAG/KG 回答；`explain` 必须带引用；
  - 若 `knowledge_gap`（如“离心率怎么求”）→ 调 `knowledge_backtrack` 工具，
    生成回溯卡（可取消）；这是按需触发，不是每题预置；
  - 回答后发 `resume` move：“回到刚才的目标：<goal 提示>” + 按钮；
  - 学生可以连续问；每次回答都不自动推进。
- 若回答会泄露当前 goal 的答案 → 改为 hint/backtrack，不直接给结论。
- 与异步 belief 交互：belief 未 ready 时也能用 RAG/KG 回答概念问题；回答后若 belief
  ready 则 resume，否则 `waiting_for_belief`。
- 选错选项触发的 backtrack 仍是强制直调（不是模型可选）。
- 持久化 `dialogue.state/paused_goal/resume_target/student_questions`；刷新恢复。

## 8. 动态图形：figure 是工具，不是预置资产

- `figure` 工具输入：问题、goal、当前 claim、原图（若有）；
- 输出结构化 spec（conic + tangent/normal/distance/glider），后端校验 + 前端渲染；
- 椭圆大题：切线 l、过 O 垂线 l1、P 到 l1 的距离、拖动 P 的实时读数、最大值 a-b；
- 图形 QA：渲染截图 → 多模态模型对照原题图（元素/关系/标签）→ 一次修复 → 复验；
  失败降级为“示意图 + 文字说明”，记录 `figure_qa_failed`；
- 数学单测：切线方程、垂线方向、距离公式、t=30/45/60°、极值 a-b。

## 9. 长输出与速度

- Move 内容：≤2 句 + 1 个问题/动作；`max_tokens` 小；超长截到句子边界并记 `trimmed`；
- solution_belief：默认 thinking 关；难题可显式开；预算/续写/总时长上限；
- 不展示原始思维链；只展示阶段（检索/求解/验证/画图）；
- belief 超时：先读题/概念问答继续，或 `waiting_for_belief` 有界等待；
- 观测：`belief_meta`（finish_reason, continuations, elapsed, truncated）、
  `move_meta`（tokens, latency, trimmed）。

## 10. 规模与平台化

- 一个引擎、一个 move schema、一套 prompt 策略；没有 per-question 代码/脚本；
- 题目特定内容全部在线生成；缓存只缓存检索/ belief，不缓存教学脚本；
- 并发：belief job 队列/信号量；每 session 一个 job；限流/超时/取消；
- 观测：每 move 的 retrieval/move/belief 追踪；失败率、平均 move 数、citation 覆盖率；
- 回归：100+ 题（覆盖函数/数列/三角/立体/解析几何/概率）走同一引擎；
  自动检查：无题目专用分支、citations 非空、move 数上限、belief 可恢复、图形参数合法；
- 浏览器验收抽 3 道文字题 + 1 道大题；其余用 API/DB 批量验证。

## 11. 验收矩阵

| 场景 | 触发 | 必须看到 | 证据 |
|---|---|---|---|
| 文字简单题 | 输入短题 | 4~6 moves、无图、LLM 分词、citations | 截图+请求+DB |
| 文字中档题 | 三题之一 | ≤10 moves、错因/回溯、citations | 截图+DB |
| 多小问大题 | 2014 浙江椭圆 | 两个 phase、桥接、上下文继承、≤15 moves | 分段截图+state |
| 学生提问 | 引导中问“离心率怎么求” | paused→回答→resume 按钮；不消耗 move | 截图+state |
| 知识缺口 | 提问触发 | 回溯卡 3 层+citations+恢复 | 截图+kg_path |
| 异步 | 读题未完成/完成 | 读题先出；belief 后台；waiting 有真实阶段/出口 | 截图+status |
| 长输出 | 难题+深度思考 | 预算/续写/trim/不白屏 | 日志+截图 |
| 动态图 | 椭圆大题 | 切线/垂线/距离/最大值正确 | 截图+vision QA+单测 |
| 100 题回归 | 批量 | 无专用分支、citations、move 上限 | 报告 |

测试编排：Workflow 分阶段；浏览器一个登录上下文多 page 并行跑文字题，大题最后；
子代理分别做功能/视觉/图形/上下文独立审查；主代理汇总返工。

## 12. 主要风险

- 在线决策不如脚本可控 → move schema + validator + 预算 + 回放；
- belief 慢/失败 → 先读题、RAG/KG 兜底、有界等待；
- RAG 噪声 → coverage/引用/过滤；关键讲解必须引用；
- 图形错误 → 结构化 spec + 数值单测 + 多模态 QA；
- 成本/并发 → 缓存/队列/预算/限流；
- 回滚 → move loop 与旧 script 引擎可开关切换（灰度），数据兼容。

## 13. 需要批准的决定

1. **移除预生成 `plan.steps` 作为教学主链路**，改为 TeachingAgent 的 move 循环；
2. `solution_belief` 仅作内部正确性工具，不向学生展示完整内容，不作为教学脚本；
3. 每步 RAG+KG 检索是硬约束；无引用不得 explain/backtrack；
4. 异步 belief + 读题先出 + 有界等待/先说说思路；
5. 学生提问优先、暂停/恢复 + 知识缺口按需回溯；
6. move 预算（简单 4~6，普通 ≤10，难 10~15）+ 多小问 phase；
7. 100+ 题回归 + 3 题/大题浏览器视觉验收。

批准后进入实现；实现阶段不再逐步询问，除非遇到不可逆数据/安全边界。
