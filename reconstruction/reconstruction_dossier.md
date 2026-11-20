# 引导式解题链路重构 · 总档案（R6）

> 日期：2026-10-28。版本：rls-1.2。范围：学生端高中数学引导式解题的运行时链路，从两份设计档案到可执行原型。
> 结论口径：**链路重构档案完成；产品未完成；有效性未证明。** 不输出 `FINAL COMPLETE`（AGENTS §31）。
> 证据链：`constitution.md` → `reconciliation_matrix.md` → `drafts/` + `fusion_architecture.md` → `runtime_link_spec.md` → `reviews/` → `prototype/` + `prototype_walkthrough.md` → `validation_plan.md`。

---

## 0. 一页纸结论

1. **核心转移变了**：从“LLM 判答后查反应表”改为“状态身份 → 证据票据 → 确定性转移 → LLM 仅渲染”。V5 的 21 步、detour=0、快速通道无确认、partial 计正分，在规格层被逐一替换。
2. **两条闭环真实跑通**：圆锥曲线题完成“同签名错误→归因→三源缺口→最小可教缺口→探针→补位→check/transfer/reentry→返回原题→aided 结算”；函数题完成“快速通道确认+迁移→SETTLE→unaided 结算”。6 条原型测试全绿。
3. **失败注入有效**：猜对但无理由/无迁移只开 aided 票，不记无辅助；快速通道迁移失败回 S2、taint、不记无辅助；reentry 失败走支架返回，不冒充无辅助。
4. **但没有一条教学有效性证据**：所有“促进理解/提高迁移”的主张仍是 `DESIGN_HYPOTHESIS`；快速通道是 `FASTPATH_UNVERIFIED`；没有真实学生、没有延迟后测、没有生产接线。
5. **R3 审核是真实的**：三路首轮 7/6/7 条 BLOCKING，两轮复审与闭环后收敛；最后三处角色笔误由自查修复，未再启动第四轮独立审核——这是流程残余风险，已记录。
6. **下一步不是加形式**：先补 KG 覆盖与迁移题库，再跑 5 人可用性 Gate，再做前置追溯/快速通道的小样本 A/B，最后才谈生产。

---

## 1. 工程宪法与落地位置

| 条款 | 落地位置（rls-1.2） | R4 原型证据 | 状态 |
|---|---|---|---|
| C1 决策/措辞分离 | R2.0-1、R2.3.3 δ、`renderer` 契约；LLM verdict 一律 no_score | `ForbiddenRenderer`；所有 intent 仅为 `issue_form/settle` | 规格+原型 |
| C2 集中式版本化单写者 | R2.1 状态对象、R2.3.1 WRITER_MAP、R2.3.3 原子 FieldPatch、`state_version`、`signal_log` | `StateStore` 越权抛 `StateWriteDenied`；`to_json()` 可序列化 | 规格+原型 |
| C3 前置条件验证 | `claim_ticket`、`ADVANCE` 复合规则、T05/T06/T08 门控 | 圆锥曲线三闸返回；票据作用域/kind | 规格+原型 |
| C4 零输入税 | R2.1.8 输入预算、R2.3.4 形式路由 P0–P7、RL-10、T2 仅开放论证 | 原型用 T0/T1；未做 T0 占比统计 | 规格；生产未接 |
| C5 前置追溯门控 | R2.4 三源信号、C-a…C-e、三闸、return_frame、租约、T10b | 圆锥曲线闭环；`return_mode=clean/scaffolded` | 规格+原型 |
| C6 简单题快速通道 | R2.5 判定、确认（排序+理由）、迁移、`FASTPATH_UNVERIFIED` | 函数题闭环；迁移失败阻断 | 规格+原型；非劣效未测 |
| C7 strict 掌握度 | R2.6 按 KC 双账、票据 kind、两条独立证据、taint/detour/downgrade/reveal 禁 unaided | 补位后的 VIETA 只记 aided；猜对无理由只记 aided | 规格+原型 |
| C8 泄题红线 | T11/F4/RL-8、A08 L4_CLOSE、T12a/b、`reveal_flag`、输出泄题 RL-11 | L4 路径未在原型实现 | 规格；原型未覆盖 |
| C9 验证独立性 | `TransferSpec`（verified_by/structure_tag/surface_tag）、T21、R5 延迟后测 | 迁移题仅 fixture；无延迟测 | 规格；实验未跑 |
| C10 画像进策略 | `strategy_params` 五参数（粒度/表征/撤退/前置深度/挫折阈值） | 原型用默认值，未做画像分叉 | 规格；效果未测 |

**宪法变更记录**：无。C1–C10 自 R0 冻结后未改。

---

## 2. R0 对账结果

完整矩阵见 `reconciliation_matrix.md`。

- 37 条可执行主张：V5 独有 8、调研独有 6、共有 14、冲突/张力 9。
- 进入 R1：24 条；搁置：7 条 `UNGROUNDED`；仅进入 R5：2 条。
- **UNGROUNDED**（不进入 R1）：长任务恢复、手写/语音/3D、全局教材出处、游戏化、教师看板、情绪识别；`step.ir/错因码` 作为 C1/C3 的实现前置吸收，不单列。
- **CONFLICT 裁决**（CF-01…09）：
  - LLM 选形式 vs C1 → C1 胜，形式由规则选。
  - “连续 2 次无效→L4” vs C8 → 定义 `valid_attempt`，无有效尝试不得 L4。
  - V5 快速通道 vs C6 → 必须补确认交互。
  - detour 预算 vs C5 → 预算是上限，不是放行条件。
  - 开场无条件图谱 vs 误诊证据 → 只允许 placement + 归因 + n≥1 的探针，存量学生不自动开场溯源。
  - 画像只调序 vs C10 → 改为五个策略参数。
  - V5 partial 计正分 vs C7 → strict；partial/skip 无正分。
  - 选择题地位 vs 复杂题 → MC 只用于记忆/判别；程序性/论证型必须 construct。
  - “最弱前置” vs “可教最小缺口” → 合并为可教性+就绪+浅层的全序。

**重构纲领**（原文见矩阵 §5）：核心状态转移是“证据驱动的决策点推进”，V5 保留交互信封/判定器/route_commit no_score/skip/复述/SymPy/泄题检查；改造 fast path/detour/画像；下线 partial 计正分、无门控 bridge、无确认快速通道、任意 mastery 记录免检。

---

## 3. R1 发散与融合

四份独立草案：`drafts/draft_A_state_machine.md`（状态机）、`draft_B_knowledge_graph.md`（图谱）、`draft_C_interaction.md`（形式）、`draft_D_failure_first.md`（失败优先）。

**保留的可组合机制**：
- A：状态身份、P0–P7 优先级、单写者状态、REENTRY_GATE 三闸、SELF_SOLVE_AUDIT、`dp_cap`。
- B：三源缺口 `I/K/S/P`、V1–V4 veto、C-a…C-e（含可教性）、认知类型→形式、形式等价 2×2、return_frame、KG 降级码。
- C：形式=信号换能器、`wrong_value_signature`、CX、T0/T1/T2 静态声明、P0–P7 形式路由、选择串边界、无障碍降级。
- D：`claim_ticket`、`stall_attribution`、`detour_lease`、`reentry_count` 按 kp、`post_bridge_attempts`、`noop` RAIL、`judge_fault` 不回落 LLM、constructive floor、input tax fail-closed。

**拒绝/修改**（完整见 `fusion_architecture.md` §3、`deferred_mechanisms.md`）：
- 拒绝 L4 后必然整题结算（改为 DP 级关闭 + 污染后置）。
- 拒绝 `route_commit` 作为引导 DP（移到 planning）。
- 拒绝纯加权缺口阈值 `E≥0.6`（权重不可校准）。
- 拒绝所有补救模块统一 6 回合租约（只用于 detour）。
- 拒绝 LLM 选形式、题型→形式硬映射、先算档位再选形式、交互轨迹作学习证据。
- 搁置：`multi_select`、`tree_build`、`figure_slider+prediction`、会话补位预算 3、开场自动溯源。

**非同构检查**：融合后 `route_commit` 不再是 DP、L4 不必然整题终止、快速通道从布尔改为状态机；V5 的控制流是 verdict→反应表，融合是状态身份→票据→转移。发散轮有至少 5 个机制被认真拒绝/修改，不是“照 V5 重画”。

---

## 4. R2 运行时规格

完整规格：`runtime_link_spec.md`（rls-1.2）。

核心结构：
- **状态**：S0 INTAKE、S1 DIAGNOSE、S2 STRATEGY、S3 PREREQ_PROBE、S4 FILL、S5 VERIFY、S6 L4、S7 FAST_LANE、S8 DOWNGRADE、S9 SELF_SOLVE_AUDIT、S10 SETTLE、S11 SAFE_EXIT。
- **状态对象**：problem/cognitive/scaffold/prerequisite/fastpath/welfare/strategy_params/input_budget/form/evidence/audit 十一组；每字段唯一 writer；`state_version`/`signal_log`/`transition_log` 可回放。
- **转移**：T01–T22 + 复合动作 `ADVANCE/TURN_COUNTER/DETOUR_OPEN/RETURN_CLEAN/RETURN_SCAFFOLDED/DOWNGRADE_RETURN/DETOUR_EXPIRE/DOWNGRADE_SET/S9_ISSUE/S9_AUDIT/FASTPATH_ARM/FASTPATH_FAIL/L4_CLOSE/L4_NEXT/EVIDENCE_GAP/FRAGILE_GUESS/OUTPUT_LEAK/PLACEMENT`。
- **禁止转移** F1–F14：无票推进、绕过三闸、L4 回提问循环、CX 直接返回、LLM 写状态等。
- **KG**：三源 `I/K/S/P`、V1–V4、C-a…C-e、可教性、同 KC 修复、三闸、return_frame、租约 8 回合、降级码。
- **快速通道**：`dp_cap==1 ∧ p_prior≥0.85 ∧ difficulty≥0.85`；确认=排序+理由；迁移非 number_only；失败 T15+taint；`FASTPATH_UNVERIFIED`。
- **掌握度**：strict；按 KC 双账；`claim_ticket.kind` 决定 unaided/aided；两条独立证据；taint/detour/downgrade/reveal 禁 unaided。
- **判据**：`criterion_spec` 带 accept/equiv；区间端点等价默认 false（仅单调性显式开启）；坐标禁缩放，仅方向向量允许 scale；根式/小数容差。
- **失败规则**：RL-0…RL-11；优先级 P0–P7；同优先级 GUARD<TRANSITION<ACTION。

R4 回流 6 项已写入 §R2.15（字段边界、快速通道计数、T14/T21 去重、value_digest、到期去 S8、cloze 区间等价）。

---

## 5. R3 审核与修复记录

### 5.1 首轮（rls-1.0）
- `review_1_constitution.md`：FAIL，7 BLOCKING（B-CON-01…07）。
- `review_2_teaching.md`：FAIL，6 BLOCKING（B-TEACH-01…06）。
- `review_3_adversarial.md`：FAIL，7 BLOCKING（B-ADV-01…07）。

### 5.2 复审（rls-1.1）
- `rereview_1_constitution.md`：FAIL，6（3 遗留 + 3 新）。
- `rereview_2_teaching.md`：FAIL，4。
- `rereview_3_adversarial.md`：FAIL，5（1 遗留 + 4 新）。

### 5.3 闭环（rls-1.2）
- `closure_constitution.md`：FAIL，4（B-CON-01/04、NB-01/02）。
- `closure_teaching.md`：CONDITIONAL PASS，0 BLOCKING。
- `closure_adversarial.md`：FAIL，2（R03、N-01）。
- `closure_final.md`：FAIL，4（角色越权/生产者）。
- `closure_final2.md`：CONDITIONAL PASS，1 BLOCKING（三处角色笔误）。
- 最后三处（`post_bridge_attempts` 角色、`fastlane`/`cognitive` 笔误）已按报告逐行修复，并用 `grep` 自查无残留；**未再启动第四轮独立审核**。这是流程残余风险，不隐藏。

### 5.4 主要修复（按宪法）
- C1/C3/C7：LLM verdict 一律 no_score；票据只由 `ADVANCE` 开；`kind` 决定口径；自由文本理由改为选项+`reason_correct`。
- C2：原子 FieldPatch；`ADVANCE` 一次提交票据/DP/掌握/推进；`L4_CLOSE/L4_NEXT` 补生产者；单写者角色边界。
- C5：三闸返回；CX 不返回；A07/RL-5 不回 S2；到期 T10b→S8/S10；支架返回只回提问不给答案。
- C6：快速通道确认+理由+迁移；失败记忆；`FASTPATH_UNVERIFIED`。
- C7：按 KC 账本；`reentry/kp_flags/evidence_gap` 禁 unaided；aided ticket 不冒充。
- C8：L4 前有效尝试；`reveal_flag` 复位；输出泄题 RL-11。
- C9/C10：TransferSpec 静态标注；五策略参数各有读取规则；形式路由 P0–P7。
- 教学：区间端点等价默认 false；坐标/方向/标量区分；迁移无 verified_by 不记无辅助；C-b 允许同 KC 以 I 证据补位；fixture 4 节点 2 边、方向 from=依赖方。

**共识规则执行**：被至少两路标记 BLOCKING 的条目（如票据、三闸、strict 口径、租约、证据 gap）均修改并复审；分歧用最小原型裁决（R4 的 6 条测试）。

---

## 6. R4 原型走查

完整记录：`prototype_walkthrough.md`。代码：`prototype/`。

### 6.1 运行证据
```text
python -m pytest reconstruction/prototype/tests -q
......                                                                   [100%]
6 passed
```
测试：圆锥曲线前置补位闭环、函数快速通道、快速通道迁移失败、FD-1 猜对无理由/无迁移、支架返回不记无辅助、单写者越权拒绝。

### 6.2 圆锥曲线闭环（真实 trace）
`dp1 联立` unaided → `dp2 韦达` 同签名错 ×2 → 归因“前置”+自述 → `gap_signal n=3` → 缺口探针（SUBST）错 → 讲解 → check/transfer/reentry 全过 → `return_mode=clean`、`level=0` → dp2 重答正确（`ticket.kind=aided`）→ dp3 正确 → 最终迁移 → `exit_reason=completed`。
结算：SUBST unaided=1、VIETA aided=1/unaided=0、PERP unaided=1；`audit_constitution=[]`。

### 6.3 函数快速通道
确认（排序+理由 r1）→ 迁移 `x³−3x²` 区间正确 → `ADVANCE(kind=fastpath_verified)` → SETTLE；MONO unaided=1；`fastpath.state=passed`；`FASTPATH_UNVERIFIED=true`。
迁移失败注入：T15 回 S2、`evidence_tainted`、`fastpath.state=failed`；后续作答只记 aided。

### 6.4 FD-1 注入
binary 选对 + 理由错 → S9 → selfex 错 + 迁移错 → T20b aided 票 → `guess_flag=true`、unaided=0、aided=1。没有“猜对即掌握”。

### 6.5 原型暴露的规格缺陷（已回流 R2）
R4-1 字段前缀边界；R4-2 快速通道计数；R4-3 T14/T21 去重；R4-4 value_digest；R4-5 到期去 S8；R4-6 cloze 区间等价。未覆盖：L4、S8 完整降档、numline/figure DOM、真实 LLM、生产 KG、教师面板。

---

## 7. R5 验证方案与当前状态

完整方案：`validation_plan.md`。

| 验证 | 主判据 | 状态 |
|---|---|---|
| 1 前置追溯因果效应 | 返回后首次独立通过 +10pp，时长 ≤1.5×；否则 `PREFERENCE_ONLY` | 未跑 |
| 2 快速通道非劣效 | 延迟迁移 ≥−5pp 且时间 ≤60%；否则 `FASTPATH_HARMFUL` | 未跑；`FASTPATH_UNVERIFIED` |
| 3 诊断准确性 | 5 类 macro-F1≥0.75，假前置率≤10% | 未跑 |
| 4 失败链路可检测性 | 6 条中 ≥5 条 ≤3 回合检测/阻断，0 误伤 | 部分（FD-1/FD-5/T08b 已跑；FD-2 守卫；FD-3/4/6 未注入） |
| 5 宪法自动审计 | ≥100 会话 0 violation | 部分（6 会话 0 violation） |

**当前能说的**：链路可运行、门控可检测、原型可复现。
**当前不能说的**：促进理解、提高成绩、快速通道不伤理解、诊断准确、前置补位有效、生产可用。

---

## 8. 与当前平台的差距表

| 能力 | 决策 | 现状 | 依赖宪法 | 验证义务 |
|---|---|---|---|---|
| socratic 交互信封 | KEEP | 已用 | C1/C4 | 保持；接新 form 字段 |
| 16 形式组件/判定器 | ADAPT | 组件在；真实命中少 | C3/C4 | 等价类/容差；真实命中证据 |
| `route_turn`/`policy.phase` | REPLACE | verdict→反应表 | C1/C2/C3 | δ 适配层；回归测试 |
| `plan.steps/current_step` | REPLACE | LLM 21 步 | C6 | DP 解析/合并；教师审核 |
| detour/kp_graph | ADAPT | 代码在；detour=0、kb 0/4 | C5 | KG 覆盖、可教性、验证物料 |
| 快速通道 | REPLACE | 布尔跳两幕 | C6 | 非劣效实验 |
| 掌握度 LearningEvent | REPLACE | partial 计正分 | C7 | strict 双账迁移；口径展示 |
| 画像/tier | ADAPT | 只调 tier/候选序 | C10 | 五参数；稳定性实验 |
| L4/泄题检查 | KEEP/ADAPT | `find_leak` 在；L4 路径未验证 | C8 | L4 路径与污染实验 |
| `step.ir`/`criterion_spec` | CREATE | 不存在 | C3/C9 | 题目标注；确定性判分 |
| 迁移题库/TransferSpec | CREATE | 只有文档 | C9 | 静态结构标注；专家核验 |
| KG 资源/教材片段 | ADAPT | kb 覆盖不足 | C5 | 语料重导入；kp_ids |
| 教师审核/看板 | KEEP/OUT | 不在本轮 | C9 | 过程证据导出 |
| `multi_select`/`tree_build`/`figure_slider` | DEFER | 规格保留 | C4/C9 | 物料与迁移证据 |
| 手写/语音/3D | DEFER | 无可用引擎 | — | 独立项目 |
| 长任务恢复 | DEFER | 150s 超时 | — | 可靠性专项 |

---

## 9. 开放问题

1. KG 中粒度 KC 与现有 `knowledge_points.code` 如何对齐？39 KC/年级是否适用于本地教材？
2. 迁移题“表面不同、结构相同”能否由题库静态标注稳定实现？跨题型同构度如何度量？
3. 快速通道的延迟非劣效是否成立？确认交互是否能覆盖核心判断而不是流程记忆？
4. 前置补位的因果效应是否 +10pp？三闸是否让补位比直接提示更慢？
5. 诊断的假前置率能否 ≤10%？同签名/V1 是否足够替代 Distractor↔Misconception 标注？
6. L4 后的污染范围：`reveals_downstream` 能否可靠标注？S8 完整降档是否能避免整题退场？
7. strict 双账对学生的可理解性：并列“无辅助/含辅助”是否造成困惑？
8. 真实 LLM renderer 的泄题率、事实错误率、语气稳定性；`find_leak` 是否足够？
9. 移动端/键盘/无障碍形式降级是否真的等价（numline→binary 是否降判据）？
10. 生产持久化/版本迁移：`plan` JSONB → `LinkState` 的迁移与回滚；旧会话如何重放？
11. 教师授权与数据合规：过程证据导出、脱敏、家长同意。
12. 长期保持：≥7 天延迟后测之外，是否需要 30 天保持测？

---

## 10. 不能宣称的能力（诚实清单）

- ❌ “引导式解题已被证明有效”——没有学生实验。
- ❌ “快速通道不牺牲理解”——`FASTPATH_UNVERIFIED`。
- ❌ “前置追溯闭环已在生产跑通”——只有原型 fixture；真实 detour 仍可能 0。
- ❌ “诊断准确”——没有标注轨迹与混淆矩阵。
- ❌ “L4 安全/泄题红线已生产验证”——规格有门控，原型未覆盖 L4。
- ❌ “strict 掌握度已上线”——原型有双账；生产仍是 partial 计正分。
- ❌ “知识图谱覆盖高中数学”——fixture 4 节点 2 边；真实 kb 0/4。
- ❌ “多模态/手写/语音/3D 已支持”——全部搁置。
- ❌ “三端重构完成”——本档案只覆盖学生端引导式解题链路。

**STATUS: R6 DOSSIER COMPLETE — NOT PRODUCT COMPLETE.**
按 AGENTS §31，不输出 `FINAL COMPLETE`。要走到那一步，至少还缺：生产适配、KG/迁移题库、5 人可用性 Gate、P7 小样本 A/B 与延迟后测、宪法 0 violation 报告、真实 UI 截图与 artifact 证据。

---

## 11. 下一步（按依赖顺序）

1. **补流程**：对最后三处角色笔误做一次独立复审（或在下一次变更中一并复审），关闭 R3 流程残余风险。
2. **生产适配层**：把 `LinkState` 映射到现有 `plan` JSONB；接 `route_turn`/`choose_form`/`LearningEvent`；不重写交互组件。
3. **KG 与迁移题库**：先做 30–60 个高频 KC + 每 KC 1 个可教片段 + 1 个 check/transfer；`verified_at` 强制。
4. **可用性 Gate**：5 名目标学生，验证“点对判错/点了没反应/跳过被当作答/补位回不来”四类缺陷为 0。
5. **P7 小样本**：先跑前置追溯 A/B（n≈500/组）与快速通道非劣效（n≈1000/组）；预注册主终点。
6. **宪法审计**：≥100 会话 0 violation 后才允许生产灰度。
7. **再谈扩展**：`multi_select`、`tree_build`、手写/语音/3D 只有在核心链路通过延迟测后才进入。

---

## 12. 文件索引

| 文件 | 内容 |
|---|---|
| `constitution.md` | C1–C10 冻结条款 |
| `reconciliation_matrix.md` | R0 37 条对账、UNGROUNDED/CONFLICT、纲领 |
| `drafts/draft_A_state_machine.md` | 状态机优先草案 |
| `drafts/draft_B_knowledge_graph.md` | 图谱优先草案 |
| `drafts/draft_C_interaction.md` | 形式优先草案 |
| `drafts/draft_D_failure_first.md` | 失败优先草案 |
| `fusion_architecture.md` | R1 融合决策、非同构检查 |
| `deferred_mechanisms.md` | 搁置/永久拒绝机制登记 |
| `runtime_link_spec.md` | R2 rls-1.2 运行时规格 |
| `reviews/review_1_constitution.md` | R3 宪法首轮 |
| `reviews/review_2_teaching.md` | R3 教学首轮 |
| `reviews/review_3_adversarial.md` | R3 对抗首轮 |
| `reviews/rereview_*.md` | R3 复审 |
| `reviews/closure_*.md` | R3 闭环 |
| `prototype/runtime.py` | 原型状态机/编排器/判定器 |
| `prototype/scenarios.py` | 圆锥曲线/函数/猜对审计 fixture |
| `prototype/tests/test_runtime.py` | 6 条端到端测试 |
| `prototype_walkthrough.md` | R4 走查与回流 |
| `validation_plan.md` | R5 五项验证设计 |
| `reconstruction_dossier.md` | 本档案 |
