# 引导式精学 UX 整改报告（2026-12-04）

## STATUS

六项反馈均已完成代码整改与真实浏览器复核；课堂生成链路仍受单页数学校验波动影响（本轮 r6 第 6 页被金标门拦下，页面提供重试课堂），不把该失败写成课堂通过。

## 根因与修复

| # | 反馈 | 根因 | 修复 |
|---|---|---|---|
| 1 | 公式乱码、`【式子】` 前缀 | 里程碑 label 被 `[:40]` 截断；`safeLabel` 按闭合 `$` 误删正文；ExprInput 裸文本显示 `\3`；`summarizeInteraction` 固定加前缀 | `display_milestone_label()` 清洗数学片段/截断残片并回退“第 N 步”；`safeLabel` 只处理奇数 `$` 并清尾部残渣；`normalizeCompactLatex` 统一修 `\3/sqrt3/\frac43/^circ`；expr_input 摘要只显示公式 |
| 2 | 点选后下一步没有引导卡 | 交互设计器 JSON 未做 LaTeX 转义修复（`\frac` 变换页符+rac）；`free_text`/非法 spec 残留；设计器失败只在 output=None 分支兜底；连续失败 3 次把卡清空 | `_parse_design_json` 复用 `contracts._repair_latex_json`；不可用 interaction 归一为 None；正常路径增加 `expr_input` 兜底；删除“3 次失败清空卡”；扩展祈使动作识别（判断/化简/证明/代入…）；恢复失败时旧 pending 卡 |
| 3 | 知识卡看不到/内容错 | 知识卡只依赖模型 `knowledge_request`；自动 query 用整题文本，双曲线题召回“抛物线的定义” | 首回合自动尝试一次真实知识卡，query 优先“双曲线/离心率 定义”；自动卡加主题相关性闸门（题目含双曲线则卡片必须命中双曲线/离心率）；自动卡默认折叠，避免把作答卡推出首屏 |
| 4 | “完整学习旅程”名称不好 | 名称描述抽象流程，没有说清“吃透一个知识点” | 统一改为 **知识点精学**，副标题“引导 · 课堂 · 变式 · 报告”；内部 `LearningJourney` 符号不变 |
| 5 | 准备课堂不明显 | 卡片只显示静态“正在准备”，未消费课堂 SSE | 新增 `[data-journey-prep]` 动画面板：规划结构 → 生成页面（真实 `completed/total` 页数）→ 生成练习/质量校验；SSE abort/卸载清理，失败显示真实原因 |
| 6 | 看不到学情追踪 | `learning_profile` 服务存在，但 TA 上下文与旅程卡从未使用 | TA 首回合注入真实学情画像（掌握度/错题/薄弱点）；旅程快照返回安全摘要，卡片显示“已结合学情 / 暂无历史学情”；报告新增“本题回顾”（题干/方法/关键步骤/最终答案/知识点） |
| 7 | 报告里公式仍是“乱码”（截图复核） | 报告的 `problem_text` 是自然语言混裸公式（`x^2/a^2...`），`final_answer` 是无 `$` 的 LaTeX（`\dfrac{4}{3}`），二者被当纯文本渲染 | 新增 `autoWrapInlineMath()` 按中英边界把裸公式包成行内 `$...$`（`∠`→`\angle`、`°`→`^\circ`），`wrapBareLatex(...)` 包最终答案；`test/latexCompact.test.ts` 覆盖 |
| 8 | 练题中心没有高考真题 | 901 道 student 真题 `kp_codes` 全为空，`practice/kp-catalog` 与 `question_supply` 按数组检索命中 0 | 新增 `scripts/backfill_question_bank_kp.py` 确定性回填：532/901 有章节标签、目录 36 个有题章节；双曲线专题实测 5 真题/0 AI。详见 `practice-bank-audit-2026-12-04.md` |

## 真实浏览器证据

- 首屏：`ux-audit-2026-12-04-r6/step-01.png` —— 知识点精学卡、已结合学情、折叠知识卡（标题+教材引用+展开）、可作答式子卡同屏。
- 连续引导：`step-02`–`step-14.png` —— 每一步均有式子/选择卡；用户气泡公式无 `【式子】` 前缀。
- 完成卡：`guided-final.png` —— 4/4 里程碑；本轮截图早于最后一轮 label 清洗，最终清洗规则由 `test_display_milestone_label_strips_truncated_tex` 覆盖。
- 准备课堂：`prep-early.png`、`prep-late.png` —— 动画 + “正在规划课堂结构/正在生成课堂页面 3/8” 等真实阶段。
- 报告：`report-completed.png` —— 精学报告、本题回顾、核心方法、关键步骤、最终答案、知识点 chips、课堂证据 4 条；该图为公式包裹修复后重拍，题干 `x²/a² − y²/b² = 1`、`|FA|=|FP|`、`∠FAP=30°` 与最终答案 4/3 均为 KaTeX 渲染。
- 练题中心：`practice-bank-2026-12-04/practice-kp-catalog.png` —— 章节下拉显示真实“真题 N”计数，console 0 error。
- 数据：`report.json`、`ux-audit-2026-12-04-r3/report.json`（知识卡命中“双曲线定义/离心率”，console 无业务错误）。

## 自动化验证

| 项 | 结果 |
|---|---|
| 后端 12 文件（journey/classroom/TA） | 170 passed |
| 前端定向（journey/knowledge/formula/ExprInput） | 68 passed |
| `pnpm typecheck` | passed |
| 前端全量 | 130 files / 1304 tests passed（含 `autoWrapInlineMath`） |
| `pnpm typecheck` / `pnpm build` | passed（build 1m 3s） |

## 已知限制

- 课堂页 6 本轮被 `临界点 x=0 不是 f'=0 的根` 拦下；说明金标门在真实工作，但课堂生成仍会偶发把其他函数带入单页，需继续强化页级约束/自动重试。
- 自动知识卡只尝试一次；若首次无相关教材命中，本轮不重复请求（避免每轮检索拖慢）。
- 学情画像依赖已有 mastery/error 数据；新用户显示“暂无历史学情 · 本次按零起点引导”。
