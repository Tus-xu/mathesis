# Teaching Agent v1 验收记录

- 日期：2026-11-30
- 分支：`feat/student-guided-teaching-agent`
- 运行环境：Windows 11 / Chrome headless（1440×900）/ API 8000 / 前端 5176
- 开关：`TEACHING_AGENT_ENABLED=1`，`TEACHING_AGENT_TWO_CALL=1`，`GUIDED_ENGINE_V4=0`
- 验收模型：讯飞 MaaS `spark-x2.5-4b`（通过 `EMBEDDING_API_KEY` 的可用通道）
- 参考解：`golden_trig_solution.json`（教师核对过的三角函数题标准步骤；因当前 Ark/DeepSeek 订阅过期，验收用该 golden 参考解替代不稳定的后台求解）
- 真实题目：`f(x)=((sin x-cos x)sin2x)/sin x`，求定义域、最小正周期、单调递减区间

## 1. 最终浏览器链路（run13）

| 项 | 结果 |
|---|---|
| 首轮 | 直接进入数学，无复述、无圈画；出现 `expr_input` 式输入卡 |
| 定义域 | 学生写出 `x≠kπ` 后，m1（定义域）证据为 valid |
| 化简 | m2（化简式）证据为 valid |
| 周期 | m3（`f(x+π)=f(x)`、T=π）证据为 valid |
| 第二问 | m4（`[3π/8+kπ, 7π/8+kπ]`）证据为 valid |
| 完成 | `plan["ta"].status=complete`；完成卡 4/4；最终答案可见；`results.json` `completed: true` |
| 图形 | 单位圆动态图（θ、sin/cos 投影、零点、单调区间） |
| 知识卡 | 中途问“为什么先保证分母不为零”触发；AI 概念解释、可展开、来源徽标为“AI 概念解释（未匹配教材出处）” |
| 中断 | 第 3 回合插问后继续原题，无强制恢复卡、无状态丢失 |
| Console | `consoleErrors: 0` |

关键截图：
- `final/first-turn.png` — 首轮自然提问 + 式子输入
- `final/figure-unit-circle.png` — 单位圆动态图
- `final/expr-input-card.png` — 结构化式子输入卡
- `final/knowledge-card.png` — AI 知识卡
- `final/complete-card.png` — 完成卡（最终答案 + 4/4 目标）
- `final/final-complete.png` — 完成态整页
- `final/results.json` — 第 1–5 回合 DOM/结果记录

## 2. G01–G12 场景矩阵

| ID | 场景 | 结果 | 证据/说明 |
|---|---|---|---|
| G01 | 先展开 sin2x | PASS | run13 第 1–2 回合接受路线并推进化简 |
| G02 | 只说先看分母 | PASS | 只有写出 `x≠kπ` 后 m1 才 done |
| G03 | sin2x 周期=整体周期 | NOT VERIFIED | 需专门误导输入盲测 |
| G04 | 第二问相位法/求导 | PASS（相位法） | m4 由 `2x−π/4` 相位区间证据完成；求导未测 |
| G05 | 桥接第二问不泄题 | PASS（本次） | 第 (1) 问完成前未见递减区间；最终答案只在完成卡展示 |
| G06 | 清晰题直接开始 | PASS | 首轮直接提问，无复述/圈画 |
| G07 | 原图圈画 | NOT VERIFIED | 本轮未跑图片题 |
| G08 | 不知道 sinx=0 | PASS | 知识卡生成后回到题目并完成 |
| G09 | 明确直接解答 | NOT VERIFIED | 未跑直接解答/查看答案链路 |
| G10 | 中途插话/刷新 | PASS（插话） | 插问后继续；刷新恢复未测 |
| G11 | 难题多问/换解法 | PARTIAL | 两问顺序完成；换解法未测 |
| G12 | 工具/RAG 失败 | NOT VERIFIED | 未注入检索/工具故障 |

## 3. 视觉验收

| 项 | 结果 | 证据 |
|---|---|---|
| 首屏 | PASS：无强制复述/圈画，直接数学问题 | `final/first-turn.png` |
| 公式 | PASS：KaTeX 正常，无裸 `\[...\]` | 完成卡、卡片截图 |
| 交互样式 | PARTIAL：`expr_input` + 知识卡 + 动态图 + 完成卡；choice/binary 未在真实链路出现 | `final/expr-input-card.png` |
| 动态图 | PASS：单位圆数学正确、帧播放/重播、θ 标注 | `final/figure-unit-circle.png` |
| 知识卡 | PASS：AI 生成、可展开、动态 Markdown/LaTeX、来源徽标、无伪造引用 | `final/knowledge-card.png` |
| 中途插话 | PASS：回答后继续原题 | run13 results |
| 完成态 | PASS：最终答案 + 4/4 目标 + 已完成 | `final/complete-card.png` |
| 布局 | PASS：1440×900 无明显溢出/空白/重复；字号/卡片层级与现有聊天一致 | `final/final-complete.png` |

## 4. 回归与代码验证

| 命令 | 结果 |
|---|---|
| `pytest tests/test_teaching_agent_*.py tests/test_figure_renderer_unit_circle.py tests/test_guided_v4_engine.py -q` | **145 passed** |
| `pytest tests/test_socratic_solver.py tests/test_socratic_v2.py tests/test_socratic_completion.py -q` | **149 passed** |
| `pnpm vitest run test/agentKnowledgeCard.test.ts` | **11 passed** |
| `pnpm typecheck` | PASS（无输出错误） |
| `pnpm build` | PASS（15.15s） |

## 5. 已知限制与未验证

1. **生产模型通道阻塞**：`.env` 中的 Ark `deepseek-v4.1-flash` / 豆包订阅均返回 `InvalidSubscription`；验收改用可用的讯飞 MaaS `spark-x2.5-4b`。该模型可完成教学对话，但后台求解曾出现错误周期（2π），因此本轮验收使用教师核对过的 golden 参考解。生产环境的后台求解正确性仍必须用可用强模型复核。
2. **真实链路覆盖不完整**：G03/G07/G09/G12 未测；G11 换解法未测；刷新恢复未测。
3. **交互形式**：本轮真实链路主要命中 `expr_input` + 知识卡 + 动态图；choice/binary/numline 未在真实浏览器出现，组件层已有测试覆盖但未做产品链路验收。
4. **模型质量**：`spark-x2.5-4b` 的措辞与教学密度偶有重复/跳跃；两段式（自然回复+JSON 决策）是为小模型兜底的可选模式，默认关闭。
5. **生产默认开关**：2026-11-30 路由合并后 `TEACHING_AGENT_ENABLED` 默认 True（旧链路可设 0 回退）；`GUIDED_ENGINE_V4` 仅 LEGACY COMPAT，默认 0，禁止作为新产品路线。

## 6. 第二轮整改（2026-11-30 · DeepSeek + 上下文 + AI 交互设计器）

### 6.1 运行环境

- 模型：`deepseek-flash`（`https://api.deepseek.com/v1/chat/completions`），不再依赖已过期的 Ark/Spark 订阅。
- `TEACHING_AGENT_ENABLED=1`，`TEACHING_AGENT_TWO_CALL=0`，`GUIDED_ENGINE_V4=0`；后台求解 `SOLVER_THINKING=1`。
- 前端输入框新增 `data-ci-thinking-toggle`：`深度思考 开/关`，状态持久化到 `localStorage(ma_thinking)`；本轮默认关闭以保证首轮速度。

### 6.2 代码整改证据

| 项 | 结果 |
|---|---|
| 上下文 | 新增 `context_budget.py`：从 `messages` 表按活动分支装载真实 user/assistant 历史；默认 `max_chars=18000`、`max_messages=32`、最近 8 条学生消息强制保留；DB 不可用时回退 `recent_turns`。 |
| 上下文证据 | 真实浏览器日志：`teaching_agent.context_history kept=20/22/24/26/28/30`，`dropped=0`；memory probe 回合 AI 回答“记得，你一开始就想展开 sin2x”。 |
| 思考透传 | `SocraticSolver.run → _followup → meta["thinking"] → enter_guided/handle_message → _generate_turn → _attempt_turn`；thinking 空正文自动关闭思考重试。 |
| AI 交互 | 新增 `INTERACTION_DESIGNER_PROMPT` 和 `_design_interaction`：每回合由模型根据题目/焦点/学生发言/回复/私有参考生成 `choice / binary / expr_input / cloze` 卡；**不再用题型规则硬编码周期选项或 keypad**。真实链路已出现 `expr_input`、`choice`、`cloze` 三种形式。 |
| 知识卡 | `knowledge_card.build_card` 返回 `layers / kg_path / return_hint / blocks[figure]`；前端知识卡恢复旧回溯的“知识链 + 分层主讲 + 动态图”视觉；三角语境卡内生成 `trig_unit_circle`。 |
| 完成卡 | `SocraticCompleteCard` 清理 solver 的 `\begin{gathered}` / `$$` 包裹，避免最终答案原样显示 TeX 源码；新增 `frontend/test/socraticCompleteFinalAnswer.test.ts`。 |
| 回答排版 | TA 正文使用 `.ta-prose.is-socratic-prose`：15px/1.88、KaTeX 1.04em、柔和纸面卡片；知识卡 `sk-md` 限高滚动，避免长文把动态图挤出视口。 |

### 6.3 外部知识图谱 `cn-math-taxonomy` 接入核查

仓库中**已有**完整的外部课标图谱接入代码（不是本轮从零新建）：

- `services/api/app/models/curriculum.py`：`curriculum_topics / curriculum_topic_links / curriculum_prerequisites / chunk_topic_links / problem_topic_tags`
- `services/api/scripts/import_curriculum_taxonomy.py`：导入 `cn-math-taxonomy` 的 `topics.json + dependencies.json`，只收 `cnm_` 数学节点，校验 DAG，保留 `CC-BY-NC-4.0`、source、version、manifest。
- `services/api/scripts/link_curriculum_chunks.py`、`app/services/curriculum_topics.py`：topic→KP、chunk→topic、先修路径。
- `app/services/curriculum_topic_linker.py`：题面 → embedding + alias 候选 → LLM 选 1–3 个 topic → `problem_topic_tags` 缓存。
- `guided_v4.knowledge.build_backtrack(..., topic_codes=...)` 与 `backtrack.build_backtrack_plan` 已支持走外部先修 DAG 和 `chunk_topic_links`；`CURRICULUM_TOPIC_LINKING` 是旧 V4 灰度开关（默认关闭）。

**本轮开始时**当前运行库确实为空：`curriculum_topics=0`、`curriculum_prerequisites=0`、`curriculum_topic_links=0`、`chunk_topic_links=0`、`problem_topic_tags=0`；`knowledge_points` 只有 4 个一元二次相关点。**但仓库旁边的完整教材切片数据是存在的**：`引导式解题研究和实验/教材切片数据/`，人教 A 版 2019 五册，792 条真实授权切片、790 条 1024 维向量。这个基础之前被我漏掉了。

本轮已实际执行：

```text
# 外部图谱 commit 5789080b0ddacddb28dd3f9ff43683ffec9ab075
topics: 883, edges: 1484, skipped: 3351
version: cn-math-taxonomy-2026-11-27
license: CC-BY-NC-4.0
manifest: docs/superpowers/evidence/teaching-agent-v1/taxonomy_manifest.json

# 五册人教A版教材切片
knowledge_docs: 6（含原有 1 条一元二次讲义）
chunks: 793（新增 792 条真实教材切片）
chunk_topic_links: 1136（approved）
curriculum_topics: 883
curriculum_prerequisites: 1484
```

并修改 `knowledge_card.build_card`：

- 先调用 `tag_problem(...)` 把当前题面映射到 `cnm_*` topic；
- 把 `topic_codes` 传入 `build_backtrack`；
- 知识卡 payload 增加 `curriculum_topics`，前端知识卡显示“课程图谱”概念 chips。
- 实测 `cnm_h067`（正弦函数的单调区间）先修路径返回 3 层，目标层带 4 条真实教材 citation；`build_backtrack_plan` 成功生成 3 层 knowledge plan。
- 三角题 topic 召回命中 `cnm_h066` / `cnm_h067` / `cnm_h068` 等。

现在教材引用链路已真实贯通：`knowledge_points` 305（301 条 MATH-PEP 知识点树 + 原有 4 条）、`knowledge_docs` 6、`chunks` 793、`chunk_topic_links` 1136 条 approved、`curriculum_topic_links` 408 条（49 approved + 359 candidate）、`curriculum_topics` 883、`curriculum_prerequisites` 1484。`cnm_h067` 有 4 条可引用切片；`build_backtrack_plan` 实测返回 `target=cnm_h067`、3 层先修链和 citation layers。

| 查询 | 结果 |
|---|---|
| `RAGPipeline.retrieve("一元二次方程的求根公式是什么")` | `answerable=True`，命中教材切片，说明 RAG 检索链路可用。 |
| `RAGPipeline.retrieve("sin x=0 的解为什么是 kπ")` | 导入五册教材后 **`answerable=True`，返回 4 条真实教材 chunk**（人教A版必修一·正弦函数图象/性质相关切片）；知识卡可按真实教材 citation 展示。 |
| `RAGPipeline.retrieve("三角函数的单调递减区间")` | **`answerable=True`，返回 4 条真实教材 chunk**。 |
| `recall_candidates` 三角题 | 命中 `cnm_h066` / `cnm_h067` 等课标 topic（embedding 1024 维）。 |
| `curriculum_prereq_paths("cnm_h067")` | 返回 3 层：正弦函数图象与性质 → 用诱导公式求值 → 诱导公式，均有 `has_material=True`。 |
| `build_backtrack_plan(topic_codes=["cnm_h067"])` | `target=cnm_h067 正弦函数的单调区间`，3 层，含真实教材 citations。 |
| `get_prerequisites` | `knowledge_points` 305（含 301 条 MATH-PEP 树）；外部 `curriculum_prerequisites` 1484 条已导入。 |


### 6.4 真实浏览器证据

- 学生人物化脚本：`frontend/e2e/teaching-agent-blind-2026-11-30.mjs`。
- 证据目录：`docs/superpowers/evidence/teaching-agent-v1/context-ux-20261130/`、`final-ai-cards/`、`final-ai-cards2/`。
- 已验证：
  - 首轮不再复述题目，直接进入数学；
  - 学生抱怨“有点乱/有点烦”后，AI 先接情绪再缩小到“先看分母”；
  - 第 3 回合知识卡请求生成 AI 知识卡；卡内有知识链、`sk-visual` 动态图、来源徽标、`回到题目`；
  - 学生换话题“二次函数作业”后，AI 简短回应并自然拉回当前三角函数题；
  - 上下文探针“还记得我最开始说先展开 sin2x 吗”回答“记得”；
  - 最新 AI 卡真实链路已出现 `expr_input` / `choice` / `cloze`，`consoleErrors=0`；
  - **`taxonomy-card-check/results.json`**：知识卡标题「从单位圆看正弦值为零」，`source=textbook`，3 层知识链，`hasFigure=true`，3 条真实教材 citation（《数学必修第一册（人教A版2019）·必修第一册》），`curriculum_topics` 命中「函数的定义域 / 正弦函数的图象与性质 / 正弦函数的单调区间」。
- 完整完成证据：`complete-natural/` 真实浏览器链路 `completed=true`、8 个回合、107s、`formsSeen=["expr_input"]`、`knowledgeCards=1`、`figures=1`、`consoleErrors=0`；完成卡截图 `complete-natural/final-complete.png` 已修复最终答案源码外露，目标 4/4 与最终答案均正常渲染。

### 6.5 回归结果

| 命令 | 结果 |
|---|---|
| `TEACHING_AGENT_ENABLED=0 SOLVER_THINKING=0 pytest tests/test_teaching_agent_*.py tests/test_guided_v4_engine.py tests/test_socratic_solver.py tests/test_socratic_v2.py tests/test_socratic_completion.py -q` | **277 passed** |
| `pytest tests/test_teaching_agent_*.py -q`（TA 专项） | **112 passed** |
| `pnpm vitest run test/agentKnowledgeCard.test.ts test/socraticCompleteFinalAnswer.test.ts test/guided-v4-cards.test.ts` | **28 passed** |
| `pnpm typecheck` | PASS |
| `pnpm build` | PASS（43.87s） |

### 6.6 未完成 / 风险

1. **AI 卡完整闭环仍未证明**：最新卡版链路在真实浏览器中已生成多种卡，但测试脚本对 `cloze` 的空位/选项填充和部分卡片回合的答案对齐仍会产生重复提问；不能宣称“每一步都已完成”。
2. **教材 chunk 与外部 topic 的链接覆盖**：已导入 792 条切片、1136 条 approved `chunk_topic_links`；`knowledge_points` 已恢复 305 条（含 301 条 MATH-PEP 树），`curriculum_topic_links` 408 条（49 approved + 359 candidate）。仍有 489 条 chunk 未匹配 topic（主要在非精选章节/4 条空 section），但 `cnm_h067` 等三角 topic 已有真实 citation。
3. **知识卡动态图生成仍有三角语境判断**：目前由 `knowledge_card._knowledge_figure` 按三角关键词生成单位圆，不是完全由模型自由选择图形；后续应改为 AI figure planner + 图形校验。
4. **G03/G07/G09/G12、刷新恢复、导图/数轴等卡种**仍未全部在真实浏览器覆盖。

## 7. 结论

`PARTIAL`：第二轮已修复同窗口上下文丢失、思考开关无效、知识卡退化和最终答案源码外露；真实浏览器已观察到 AI 生成的多形式交互卡与知识卡动态图；外部图谱和五册教材切片已导入，三角 RAG 已能返回真实教材 chunk。但 AI 交互卡的完整闭环、全部卡种与 G03/G07/G09/G12 仍未完成，未达到仓库 `FINAL COMPLETE` 全部条件，不宣称最终完成。