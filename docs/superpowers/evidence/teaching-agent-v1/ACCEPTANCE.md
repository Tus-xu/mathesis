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
5. **生产默认开关**：`TEACHING_AGENT_ENABLED` 默认 False（灰度），验收环境显式开启；正式发布前需产品决定是否默认开启。

## 6. 结论

`PARTIAL`：核心三角题在真实浏览器完成“首轮自然提问 → 定义域 → 化简 → 周期 → 第二问区间 → 完成卡”的全链路，证据、动态图、AI 知识卡、完成卡均可见且通过；但生产模型订阅、后台求解正确性、G03/G07/G09/G12 与刷新恢复仍未验证。未达到仓库 `FINAL COMPLETE` 的全部条件，不宣称最终完成。