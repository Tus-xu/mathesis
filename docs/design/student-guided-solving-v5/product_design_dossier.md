# P8 学生端引导式解题：产品设计总档案（V5）

> 日期：2026-10-28。
> 范围：高中数学学生端「引导式解题」的研究、设计、实现与审核。
> 证据链：`product_research/P1-*.md` → `docs/design/student-guided-solving-v5/DIAGNOSIS.md` → `design_logs/divergence_*.md` → `interaction_spec.md` → `input_channels.md` → `validation_plan.md` → 三份 `review_*.md` + 复审。
> 诚实声明：本轮不是「有效性已证明」的交付；它是一个**有证据分级、有代码修复、有明确未交付清单**的 V5 起点。未通过 P7 实验前，任何「促进理解/提高成绩」的说法都不成立。

---

## 0. 一页纸结论

1. **方向没有错，错在形态**：对话式引导有正证据（Gemini Guided Learning +0.258 SD，1,763 人/12 校/8 周；Khanmigo ITT +1.3 百分位/学期，18 校/2 年），但真实会话把引导做成了 21 步文本追问、14 张错因卡、27/8 轮耗在同一步。
2. **五个结构性错位**：输入税回流、形式单调、前置补救未闭环、复杂度—难度错配、画像不进策略（详见 §1）。
3. **本轮交付的核心是「先修判定与分发，再谈形式」**：numline 数值规范化、route_commit 不判分、figure_probe 分发、求助/熟手撤架解耦、复述卡语义、skip 独立动作、A1 多段符号表真值、开场误溯源防护、快速通道/超分解标记/表征偏好。
4. **不能宣称的**：A1/S2 全面交付、figure_probe 认知有效、前置溯源闭环、迁移进入验收、手写/语音/3D/作图已支持、多源引导已落地。每一条都有审核证据与未完成条件。
5. **下一步不是加更多形式，而是**：真实会话命中证据 → 5 人可用性 Gate → P7 的迁移/延迟测 → 再决定是否扩展。

---

## 1. 当前平台的五个结构性错位（P2）

| # | 错位 | 行为证据 | 代码/数据证据 |
|---|---|---|---|
| 1 | **输入税回流** | 「不知道怎么写」拿到「自由作答」卡，理由却是「你已经连续独立做对几步」；复述卡不会写时也只能打字 | `policy.HELP_REQUEST_RE` 未收录该措辞；R13/R21 仅凭 tier/档位发 free_text（interactions.py:286-295/378-379）；`v4-runtime-log.json` 最终卡为 free_text |
| 2 | **形式单调** | 17 张交互卡只命中 5 种形式，binary/numline/figure_* 为 0；14 张错因卡 | 真实会话 `formsSeen`；`choose_form` 从不产出 figure_probe（Critic §1.2） |
| 3 | **前置补救未闭环** | 14 张错因卡、27 轮、detour=0、citations=0、check/transfer/bridge 全无 | `v4-runtime-log.json`；`kb-coverage.md` kp 定向 0/4；本轮又发现开场把「集合」当导数前置 |
| 4 | **复杂度—难度错配** | 一道集合题「第 1 步/共 21 步」；同一步 27/8 轮；easy 题也要走读题两幕+planning | 新截图；`round_budget` 27；无 fast path/步数上限 |
| 5 | **画像不进策略** | 只有 tier 影响形式/脚手架；表征偏好/挫折阈值/独立倾向无参数 | `learning_profile.py` 快照字段；`policy.tier_of`；choose_form |

**交付层缺陷**（本轮已修）：`\[...\]` 公式裸奔、last_resort 占位符重复、复述卡把第一步猜测混入可挑错句、无错复述仍说「藏了错误」、双选不互斥、进度显示 27/8、开场无关前置探测。

---

## 2. 交互形式 × 认知动作 × 知识点 × 证据强度（P1）

完整矩阵见 `product_research/P1-INTERACTION-MATRIX.md`。关键结论：

| 结论 | 证据 |
|---|---|
| 对话式引导整体有正证据，但效应不大且依赖使用率 | Gemini +0.258 SD（1,763 人）；Khanmigo ITT +1.3 百分位/学期，但中位学生仅 17% 错误环节求助 |
| 动态几何/图形交互主要是**近迁移** | DMS 107 研究/10,507 人 d=0.632；GeoGebra g=0.653；远迁移弱 |
| 动画本身效应很小 | g=0.226（61 研究/7,036 人） |
| 步骤级输入/反馈优于答案级 | VanLehn 2011：d=0.76 vs 0.31；细到 substep 反而 0.40 |
| 拖拽只买到效率，不自动买到学习 | 拖拽 vs 纸笔准确率无差异（Ponce 2021）；DragonBox 纸笔迁移低于 ITS（Long & Aleven N=190） |
| 手写主要降低输入成本，不自动提高学习 | Anthony 2012；Mathpix 挑战集可接受转录率 55% |
| 语音/3D/自由作图缺乏学习证据 | P1-C/P1-E；标 E4/DH |

**证据使用规则**：E1 只支持研究覆盖的场景与迁移类型；E2 只证明可做；E3/E4 不得进入设计动机核心论证。

---

## 3. 发散与收敛（P3）

- Explorer 12 个候选（四板块各 3 个）+ Branch Keeper 4 个高价值难形式。
- Critic 的攻击改变了收敛顺序：先修判定/分发（numline 永假、route_commit 恒对、figure_* 从不产出、s1-only sympy、无 artifact），再谈新形式。
- 收敛 MVP：**P0 修复 + A1 符号表（缩范围）+ S2 坐标表（缩范围）**；A3 条件第 4 位；其余待验证/搁置。
- 本轮实际交付：P0 修复 + A1 的 SymPy/陈述解析真值与路由；S2 未实现（只写规格）；A3/S1/C1/C3/P3 未实现。
- 详见 `design_logs/divergence_round.md`。

---

## 4. 决策表规格（P4）

完整决策表见 `docs/design/student-guided-solving-v5/interaction_spec.md`，覆盖：

- 函数（F-1 符号表、F-2 单调区间、F-3 含参判断、F-4 参数实验室、F-5 快速通道）
- 圆锥曲线（C-1 条件翻译、C-2 完备性、C-3 焦点定义、C-4 联立参数）
- 立体几何（S-1 建系决策、S-2 坐标表、S-3 法向量、S-4 几何法）
- 概率统计（P-1 模型选择、P-2 条件概率、P-3 模拟、P-4 解释）
- 集合与不等式（I-1 数轴解集、I-2 定义域、I-3 整数点）

每个条目含：触发、形式、认知动作、正确判据、错误分支、前置溯源、返回条件、快速通道、输入档、迁移义务。

**覆盖诚实性**：未覆盖清单见规格 §9.2；本轮只对 A1 的导数符号表做了可执行真值；其余多为设计语言，不得读成「已实现」。

---

## 5. 输入通道（P5）

- 印刷体 OCR：单样本关键符号召回约 13/16，丢失 `A∩B` 的交集、`log₂`、上下标 → 只能做「拍照录题 + 学生确认」，不能识别即判题。
- 手写：生成手写样本上 RapidOCR 只出 5 行，`log₂`→`lg2`、`∩` 消失、选项错乱 → 通用 OCR 不能冒充手写识别；需专用 ink 引擎。
- 语音：现有 `speech_router` 是 ASR token + 口语转 LaTeX，不是「说思路」判定；中文数学口语歧义多；只宜作输入/解释通道，不作公式主输入。
- 图形滑杆/数轴/点选：当前最可靠的低门槛通道；判据是坐标/数值/段集合，确定性可测。
- **节点推荐通道表**见 `input_channels.md` §4；T0/T1/T2 预算：T0≥55%、T1≈30%、T2≤15%，但尚未实测。

---

## 6. 交叉审核（P6）与修复状态

三份审核：`review_e1_teaching.md`（9 BLOCKING）、`review_e2_curriculum.md`（4 BLOCKING）、`review_e3_usability.md`（6 BLOCKING）；复审见 `review_rereview.md`。

### 6.1 已修（有代码/测试/截图）

| 问题 | 修复 | 证据 |
|---|---|---|
| 无错复述仍说「藏错误」/双选不互斥 | 按 `flawed` 分支文案；句子与全对互斥；前缀去重 | `main.py` / `RestateCheck.vue`；真实截图 `evidence/v5-restate-first-move.png` |
| 数轴真值与前端不同 tick / 全轴单段 | SymPy 从 `f'(x)=…` 求根并按同 tick 采样；支持「当…时 f'(x)>0」陈述；解析失败不发卡 | `ix_materials.py`；`test_sgv5_judge_fixes.py::TestSignTableFromDerivative/TestSignStatementParser` |
| 数轴零键/无选中态/只标一段可提交 | 移除整段 0；加选中态；全段标完才可提交 | `NumLineMark.vue` |
| numline drag 不动即对 | 答案移入 `_targets`；未拖动不判 | `ix_materials.py` / `ix_judge_v4.py` / `NumLineMark.vue` |
| figure_probe 目标可见/泄露/乱点判对 | targets 移入 `_targets`；渲染图去 points；多余落点判 partial | `ix_materials.py` / `ix_judge_v4.py`；`TestFigureProbeWiring`/`TestFigureProbeExtraPicks` |
| route_commit 恒判对 | 改 `no_score`，不涨掌握/不清 stall/不推进 | `ix_judge.py`；`TestRouteNoScore` |
| 跳过被当作答/求解未就绪误报走完 | 独立 `skip` 动作；solve pending 显示等待态 | `DialogView.vue` / `main.py`；真实会话已验证 skip→restate |
| 开场把「集合」当导数前置 | 已有学情学生不在开场自动 detour；只保留 stall/求助触发；新用户 placement 保留 | `main.py::_opening_gate_detour`；placement 测试 8 项通过 |
| 21 步/27 轮无标记 | 超分解标记 + 学生友好提示；快速通道 | `policy.py` / `MessageBubble.vue`；真实会话机制 |
| 画像只进 tier | 表征偏好（近 90 天 form×verdict）只调等价候选顺序 | `learning_profile.py` / `interactions.py`；`test_sgv5_strategy.py` |

### 6.2 未修 / 必须保持撤回宣称

| 项 | 状态 | 为什么不能宣称 |
|---|---|---|
| A1 全面交付 | **PARTIAL**：仅导数符号表（SymPy/陈述）可执行；无真实多段 numline 会话 DOM；无偶重根变式物料 | E1 B3/B9；真实会话仍未走到多段步骤 |
| S2 坐标表 | 未实现 | 无 table cloze builder/组件/数值-根式判定 |
| figure_probe 认知有效 | 仅「可达」 | 未做真实命中；多余落点仍不罚；目标与步骤语义未绑定 |
| 前置溯源闭环 | 未证实/有误诊风险 | detour=0、kb 0/4；本轮修了开场误插，但真实补课链仍未跑通 |
| 迁移进入验收 | 未实现 | 只有文档；detour transfer 失败直接 bridge；无 per-form transfer 测试 |
| fast path 不牺牲理解 | 未验证 | 无非劣效实验；跳过了 R18 selfex |
| 手写/语音/3D/作图 | 未交付 | 无专用引擎/rubric；P5 单样本已证通用 OCR 失败 |
| 求解等待/失败恢复 | 未修 | 150s×2、无重试按钮、提交即置灰无回滚 |
| judge_error / 打字回退绕过 | 未修 | 判定异常仍当 clarification；结构化卡文本回退仍走 attempt |
| 21 步自动合并 | 未做 | 只标记+快速通道，不重写求解链 |
| 移动端/键盘/44px | 未做 | E3-25/26/28 |

---

## 7. 验证方案（P7）

完整见 `validation_plan.md`。核心判据：

- 学习增益：延迟后测（≥7 天，无 AI）与迁移题为主终点；即时测/满意度只能算偏好。
- 伪理解：每个形式配「表面不同、结构相同」的变式；交互组迁移通过率显著高于文本组才支持理解。
- 输入税：服务端事件计时（不是客户端 spent_ms 自报）；时间 ≤60% 且放弃率不升。
- 前置溯源：detour vs 直接提示；回原步首次独立通过率 +10pp，时长 ≤1.5×。
- 快速通道：easy 题 fast vs 标准，延迟后测非劣 −5pp + 时间 ≤60%。
- 掌握度：strict 口径（有提示/重试=失败首答），「无辅助达标/含辅助达标」并列。
- 当前状态：**未运行任何学生实验**；所有效果主张仍为 `DESIGN_HYPOTHESIS`。

---

## 8. 与现有平台能力的差距表（KEEP/ADAPT/CREATE/REMOVE）

| 能力 | 决策 | 现状 | 下一步 |
|---|---|---|---|
| socratic 交互信封 | KEEP | 已用 | 保持 |
| 16 种形式组件/判定器 | KEEP/ADAPT | 组件在；numline/figure 分发本轮修 | 真实命中证据 |
| `step.ir`/`step.checks` | CREATE | 不存在 | 触发条件可执行化的前置，优先于新形式 |
| 每步目标推理要素/错因码 | CREATE | 不存在 | 语音/手写/作图判定的共同前置 |
| 多解等价类判定 | CREATE | 不存在 | 建系/作图/法向量需要 |
| artifact 产出/消费/失效 | ADAPT | 仅最小 `step.artifacts` 追加与 40 条交互缓存 | `produces/consumes`、跨步 frame |
| 迁移/延迟测 | CREATE | 仅 detour transfer，失败也 bridge | per-form transfer + 验收 |
| 教材出处/kb 覆盖 | ADAPT | 链路在；kp 定向 0/4 | 语料重导入 + kp_ids/scope 标注 |
| 教师审核/看板 | KEEP | 不在本轮 | 不新增 |
| 手写/语音/3D/草图 | 待验证 | 未接 | 先做 rubric 与可用性，不先接引擎 |
| 21 步求解链 | ADAPT | 仅标记超分解 | 合并/决策点化，不在本轮 |

---

## 9. 开放问题（需要什么证据才能回答）

1. **A1 的真实收益**：多段符号表是否比 cloze/文本更能让学生在新函数上判符号？需要 n≈60 的迁移对照。
2. **快速通道是否牺牲理解**：easy+T2+ 跳过复述/planning 的延迟后测非劣性。
3. **figure_probe 是否只是点可见点**：去掉可见目标后，学生是否仍需理解交点/极值语义？需要真实命中与迁移。
4. **前置溯源何时真的有用**：需要 detour 触发原因落库（zero_adjacency/material/judge/student）与回原步通过率。
5. **表征偏好是否稳定**：90 天 form×verdict 是否受题目难度混杂；需要同一题、同一 tier 的随机对照。
6. **手写/语音的可用门槛**：专用引擎准确率、步骤切分 F1、修正成本；当前只有负结果。
7. **21 步如何合并**：是求解器重生成、还是决策点分组；需要真实题目集与教师标注。
8. **错误文案/掌握口径**：strict 与 face_value 并行展示是否会造成学生困惑；需要 5 人测试。

---

## 10. 本轮代码与证据索引

### 10.1 提交（main）

```
d9a900d fix(socratic): drag 上报 moved、通用跳过并入求助词表（P6 复审项）
c00dd62 fix(socratic): figure_probe 多余落点不再判对（P6 B6 复审项）
6b9e7d7 fix(socratic): A1 符号表真值改 SymPy/陈述解析，开场不再误插无关前置
e024642 fix(socratic): P6 审核可修项——复述互斥/无错文案、数轴真值与选中态、skip 接线
2c19eae feat(socratic): P0 判定/分发修复 + 简单题快速通道/超分解/表征偏好
a4e75fa test(socratic): 对齐 V3 决策表测试到熟手撤架新语义
4e44611 fix(student-chat): last_resort 输入框占位符不再重复理由标签
0b34c54 fix(socratic): 复述卡掺错改为可判定数学误读，第一步猜测独立展示
76e9289 fix(socratic): 求助不写错题本，熟手撤架需答对证据，预算耗尽先出口
df45ead fix(student-chat): 展示数学定界符归一，修复 \[...\] 与 latex 围栏裸奔
```

### 10.2 测试

- 后端：`tests/test_sgv5_judge_fixes.py`、`test_sgv5_help_routing.py`、`test_sgv5_restate_semantics.py`、`test_sgv5_strategy.py` + sgv3/sgv4 回归；最近一次 258 passed。
- 前端：`pnpm typecheck` 通过；`test/socraticV3Interaction.test.ts`、`sgv4-forms/protocol`、`chatCardContract`、`messageModel` 通过。
- 真实浏览器：登录 + 历史消息渲染（导数会话 20 处 KaTeX/0 代码块）、新会话 skip→restate 卡、first_move 独立展示、无错复述文案与提交路径（截图见 `evidence/`）。

### 10.3 证据文件

- `evidence/v5-new-2-restate.png`、`v5-restate-first-move.png`：真实复述卡。
- `evidence/v5-history-*.png`：历史渲染。
- `evidence/p5-printed-problem.png` / `p5-ocr-printed.json`、`p5-ocr-handwritten.json`：OCR 探针。
- `docs/design/student-guided-solving-v4/evidence/v4-runtime-log.json`、`kb-coverage.md`：P2 关键证据。
- 仓库内未提交分析稿 `docs/analysis/高中数学引导式解题_产品重构调研与方案_v1_2026-10-27.md`：只读参考，非本轮创建；本档案未修改它。

---

## 11. 最终状态

**STATUS: V5 PARTIAL — 有代码/测试/真实 UI 证据的 P0 修复与诊断；有效性未验证；A1/S2/溯源/迁移/多模态未交付。**

不能输出 `FINAL COMPLETE`。按 AGENTS §31，至少还缺：
- A1/S2 真实会话命中 + DOM 证据；
- 前置溯源真实闭环（detour/check/transfer/bridge）与 kb 覆盖；
- 每形式迁移与延迟测；
- 手写/语音/3D 的可用性 Gate；
- 移动端/键盘/失败恢复；
- P7 实验数据。

在这些完成前，正确的下一步是：先跑 5 名目标学生可用性 Gate（不出现「点对判错/点了没反应/跳过被当作答」），再跑小样本 A/B（快速通道、A1 迁移），再决定是否扩展形式。
