# R3 · 教学审核（R2 运行时链路规格 rls-1.0）

> 审核对象：`reconstruction/runtime_link_spec.md`。参照：`constitution.md`、V5 总档案、调研方案 §5.1/5.2/5.4/5.5/5.7、V5 `interaction_spec.md`（只取题面与决策点素材）。
> 只读审核，未改规格或生产代码。四题按 R2 字段与规则 ID 走查；R2 未定义的词按 R2.0-8 处理（规则不执行）并记录。
> 结构层缺陷已由 `review_1_constitution.md` 取证（B-CON-01…07）；本篇只回答"照这样教，数学课会变成什么样"。

## 0. 审核结论

**FAIL。BLOCKING 6 条（B-TEACH-01…06），MAJOR 7 条，MINOR 3 条。**

四条链路都"能跑"，但有四处接缝没闭合：判据不认等价解（对的判错）、决策点上限不约束 `dp_plan`（过度分解照旧）、前置补位在数学上几乎不可达（detour 仍≈0）、结算账本没有知识点维度（补位后的正确记成无辅助）。这不是补文案能解决的，R2 需要重写这四处才可进 R4。

## 1. 四条链路走查

### A. 函数与导数：f(x)=x³−3x，求单调区间

标准解：f′(x)=3(x−1)(x+1)，根 ±1；符号 + − +；增区间 (−∞,−1)、(1,+∞)，减区间 (−1,1)，端点开闭均可。

| dp_id | subgoal | criterion_kind | expected_form | target_kp |
|---|---|---|---|---|
| dpA1 | 求导并因式分解 | expression | assemble(T1) | 导数计算 |
| dpA2 | 判三段符号 | interval_set | numline(sign)(T0) | 导数符号与单调性 |
| dpA3 | 写出增/减区间 | interval_set | numline(sign)(T0) | 同上 |

`dp_plan` 由 intake 给出上表 3 项；`diagnoser` 判 `dp_cap=1` 时没有任何规则把它合并——这是 B-TEACH-02 的第一个后果。快速通道分支（`dp_cap=1`、`p_prior=0.88`、`difficulty_prior=0.86`）：

| 回合 | 下发 form·tax_tier | 学生信号 | 判定 | 字段变化/规则 | 下一动作 |
|---|---|---|---|---|---|
| t1 | sequence 4 卡 + 1 干扰卡 + 理由 selfex（T0） | 排序正确，理由选「f′ 符号定单调」 | confirm_verdict=pass | T02 S1→S7；fastpath.armed=true | 发迁移 |
| t2 | 迁移题（须标 surface_change_type=context） | 正确 | transfer_pass=true | T14 S7→S10 | 结算 |
| t3 | — | — | — | A09；unaided_pass+1；标 FASTPATH_UNVERIFIED | 退出 |

关键回合：确认卡只考"求导→令零→判号→写区间"的顺序加一句理由，**f′(x) 在 (−1,1) 为负这一核心判断从未被要求**。排除干扰卡"由 f′(0)=−3<0 得 f 在 R 上递减"靠语感即可，因此一个只会背流程、不会判号的学生能整题通过并记 unaided。确认失败走 T15 回 S2，但 `dp_plan` 唯一 writer 是 intake、`dp_cap` 仍为 1，**没有重规划规则**，学生在"写单调区间"这唯一 DP 上直接升到 L4。同一学生若 diagnoser 取 `dp_cap=2`（R2.5.1 允许 1–2，无取值规则），T02 不触发，改走 3 DP 标准路径——同一题两套教案。

标准路径（`dp_cap=3`）：t1 dpA1 assemble 正确→A11；t2 dpA2 numline 标 +−+ 正确→A11；t3 dpA3 标 (−∞,−1)∪(1,+∞)。若 `criterion_spec` 存开区间，学生把减区间写成 [−1,1] 即判 `wrong`（SymPy 段集合区分开闭），A02 升层，再错触发 T16 降档——**全对的学生被送去更简单的变式**。结算：dpA1/2 unaided，dpA3 aided（B-TEACH-01）。

### B. 圆锥曲线：x²/4+y²=1 的弦中点

题：直线 l 交椭圆于 A、B，AB 中点 M(1,1/2)，求 l 斜率。标准解：M 在椭圆内（1/4+1/4<1），l 不垂直于 x 轴（x=1 时中点为 (1,0)）；设 y=k(x−1)+1/2，联立得 (1+4k²)x²+(4k−8k²)x+(4k²−4k−3)=0，Δ>0；由 x₁+x₂=(8k²−4k)/(1+4k²)=2 得 k=−1/2，此时 Δ=16>0；点差法同解（x_M/2+2ky_M=0）。

| dp_id | subgoal | criterion_kind | expected_form | target_kp |
|---|---|---|---|---|
| dpB1 | 中点条件译成 x₁+x₂=2、y₁+y₂=1 | expression | cloze 2 空（T1） | MATH-CONIC-MIDCHORD |
| dpB2 | 联立消元得二次方程 | expression | assemble（T1） | MATH-CONIC-SUBST |
| dpB3 | 完备性：联立→Δ>0→韦达→代中点 | order | sequence（T0） | 判别式（KG 无节点） |
| dpB4 | 用韦达写 x₁+x₂(k) | expression | assemble（T1） | MATH-QE-VIETA |
| dpB5 | 解 k 并作答 | point | cloze（T1） | 同 dpB4 |

| 回合 | 下发 form·tax_tier | 学生信号 | 判定 | 字段变化/规则 | 下一动作 |
|---|---|---|---|---|---|
| t1 | cloze（4，1） | 正确 | correct，independent 票 | A11→dpB2 | — |
| t2 | assemble | 常数项符号错 | wrong（calculation，V1 slip：I=0） | invalid_streak=1；A02 L1 | 重发 |
| t3 | assemble | 同错 | wrong | invalid=2、valid_fail=2，n=0 | 不补位，L2 |
| t4 | assemble 韦达 | 写成 (4k−8k²)/(1+4k²) | wrong（MIS-VIETA-SIGN） | I=1；K=0（p_known .40、n=3、ci_hi .65） | n=1，只发 1 题 probe |
| t5 | probe：2x²−5x+1=0 求 x₁+x₂ | 错 | wrong | invalid=3→T16 | 降档变式 |

关键回合：**补位进不去**。n≥2 需 K=1；p_known=0.40 时 ci_hi=0.40+0.5/√(n+1)，n=3 得 0.65 直接否决，n=0（未知）得 0.80，越没证据越"不是缺口"。沉默学生永远停在 n=1，而 n=1 的 probe 在 R2.2.2 里没有对应转移 ID。若学生自述"韦达不熟"（S=1）凑到 n=2，T05 仍被 C-a 卡死：dpB4 的 `target_kp` 就是 VIETA，自己不是自己的祖先；改从 dpB1 触发，则唯一一条边 MATH-CONIC-MIDCHORD→MATH-QE-VIETA 无 `verified_at`，按 R2.4.8 权重降为 0.4<0.5，C-a 不成立。即便强行进入，回合账是归因 1 + 探测 1 + 补讲 1 + check + transfer + reentry = 6，租约恰为入口+6，**零容错**；check 又要求 `attempt_no=1 ∧ spent_ms≤1.5× ∧ edit_count<2`，一次不过即 T09→A07 过期→L3+backlog。退出只能靠 L4：dpB4 `reveals_downstream=true`→T12a→S10，dpB5 未做整题终止，且不经 T21 迁移。结算 dpB2=aided、dpB4=post_reveal。

### C. 立体几何（向量法）

题：四棱锥 P-ABCD，底面正方形边长 2，PA⊥底面，PA=2，E 为 PB 中点，求 CE 与平面 PAD 所成角的正弦。解：A(0,0,0)、B(2,0,0)、C(2,2,0)、D(0,2,0)、P(0,0,2)、E(1,0,1)；平面 PAD 法向量 n=(1,0,0)（任意倍数）；CE=(−1,−2,1)，|CE|=√6，sinθ=1/√6=√6/6。

| dp_id | subgoal | criterion_kind | expected_form | target_kp |
|---|---|---|---|---|
| dpC1 | 选原点与三条轴并给理由 | model_choice | selfex（T0） | 空间直角坐标系（KG 无） |
| dpC2 | 写 E、C 坐标 | point | cloze 3 空（T1） | 空间点坐标 |
| dpC3 | 求平面 PAD 法向量 | expression | assemble（T1） | 法向量 |
| dpC4 | 算 sinθ | expression | assemble（T1） | 线面角 |

| 回合 | 下发 form·tax_tier | 学生信号 | 判定 | 字段变化/规则 | 下一动作 |
|---|---|---|---|---|---|
| t1 | selfex | 以 C 为原点（x=CB，y=CD，z=CP） | wrong（垂直关系误判） | invalid=1；A02 | L1 |
| t2 | selfex | 同错 | wrong | invalid=2；A05 归因探测 | 问前置/本步/看错 |
| t3 | A05 | 选"前置不熟" | attribution=prerequisite | T05：ancestors(建系)=线面垂直，KG 无节点→`kg_edge_missing` | 只发误解辨析卡 |
| t4 | selfex | 选 A 为原点，理由正确 | correct，commit_reason 开票 | A11→dpC2 | — |
| t5 | cloze（1,0,1）（2,2,0） | 正确 | correct | A11→dpC3 | — |
| t6 | assemble n=(2,0,0) | 数学正确 | **wrong**（(2,0,0)≠(1,0,0)） | invalid=1；A02 | 学生被教成"法向量唯一" |

关键回合：`interaction_spec` 的 S-1 主形式是 `route_commit`，R2 判其 `no_score`，R2.7 的 `model_choice` 又不含 route_commit，于是建系只能退化成选项加理由；全链路唯一动手的两步（法向量、线面角）都落在 `expression` 上，而 `expression` 没有比例等价，学生在 t6 学到的是错的数学。

### D. 概率统计：模型选择 + 条件概率

题：甲、乙独立破译，P(甲)=0.6、P(乙)=0.5。(1) 密码被破译的概率；(2) 已知被破译，求甲参与破译的概率。解：1−0.4×0.5=0.8；0.6/0.8=0.75。

| dp_id | subgoal | criterion_kind | expected_form | target_kp |
|---|---|---|---|---|
| dpD1 | 判"独立/互斥" | model_choice | triage（T0） | 事件独立性 |
| dpD2 | P(破译)=1−P(非甲)P(非乙) | expression | cloze（T1） | 对立事件 |
| dpD3 | P(甲∣破译)=P(甲)/P(破译) | expression | cloze（T1） | 条件概率 |
| dpD4 | 作答 0.75 | point | cloze（T1） | 同上 |

| 回合 | 下发 form·tax_tier | 学生信号 | 判定 | 字段变化/规则 | 下一动作 |
|---|---|---|---|---|---|
| t1 | triage | 选"独立" | correct 但无票（choice/binary/selfex 需理由） | A13 | 追理由 |
| t2 | selfex"两人互不影响" | 正确 | 票据 verified | A11→dpD2 | — |
| t3 | cloze 0.8 | 正确 | correct | A11→dpD3 | — |
| t4 | cloze | 写 0.6（忽略条件） | wrong（concept） | invalid=1；A02 | L1 |
| t5 | cloze | 仍 0.6 | wrong | I=1；K=1（.35、n=4、ci_hi .574）→n=2 | A05 |
| t6 | A05 三选一 | "看懂了但不知用哪个公式" | 只能记 current_step（`format` 无写入路径） | RL-6 不补位 | 升语言支架 |
| t7 | cloze | 仍 0.6 | wrong | invalid=3→T16 | 降档变式（不放回摸球） |

关键回合：**"表征困难"没有出口**。`representation` 类在 R2.4.3 只配 figure_probe/figure_slider/numline，都表达不了样本空间与事件关系；条件概率的判据只许 cloze/assemble，于是"画个树图就懂"的学生被当成"本步不会"，一路加语言支架，最后降档。`attribution.kind=format/fatigue` 有枚举值、无写入者。结算：dpD3 始终未通过，变式 correct 记 aided（T17），原题由 T18 结束（`exit_reason=downgrade_failed`），且 T18 绕过 T21"所有 DP passed"。

## 2. 八项检查结果

| # | 检查 | 判定 | 依据 |
|---|---|---|---|
| 1 | 决策点数量与 §5.1 上限 | FAIL（B-TEACH-02） | 无规则校验 `len(dp_plan)≤dp_cap`；intake 可给简单题 6 个 DP 且无人裁剪；V5 的 `oversplit` 标记在 R2.10 映射中丢失；cap 取 1 或 2 无规则；快速通道失败无重规划。B/C/D 的 5/4/4 个 DP 本身在表内 |
| 2 | 形式与核心认知动作匹配 | FAIL（M-TEACH-02） | `select_streak≥2` 只强制"下一回合"、A11 清零；"每题至少 1 个 construct"按题不按 DP，5 DP 题可出 9 次 select；`point` 允许 choice/binary，联立/韦达/条件概率可被声明为 point 而降级；`select-family`/`construct-family`/`tap` 三个词无枚举定义，RL-3 不可执行 |
| 3 | 前置链覆盖 | FAIL（B-TEACH-03） | 联立→Δ→韦达→中点弦：SUBST 零邻接、判别式无节点、唯一 VIETA 边权重 0.4；建系→坐标→法向量、样本空间→条件概率全无节点。且 DP 的 `target_kp` 即失败 KC，C-a 的严格祖先把它排除，最该补的那个永远补不到 |
| 4 | 简单题快速通道与确认 | FAIL（B-TEACH-02、M-TEACH-01） | T02 把 §5.1 的"该生首过率"拆成 `p_prior` 与 `difficulty_prior` 两个 ≥0.85 的合取，实为"简单题×强生"同时成立，中档生做基础题仍走多轮；确认只验流程顺序与一句理由，未验判号；失败后锁死在单 DP，直落 L4；`skipped` 只允许呈现类，跳过的判号 DP 在 audit 里不存在 |
| 5 | 复杂题是否被简化、三闸是否卡死 | FAIL（B-TEACH-04） | 三闸最小回合数=租约上限，零容错；check 的 `attempt_no=1` 与 `spent_ms` 组合实为"一次过"；F2 禁 bridge 使学生即使 check 通过也回不去；对照 L1/L2 直接提示（1–2 回合），补位路径 ≥7 回合且失败率更高，原题必然超时或被降档 |
| 6 | 掌握度结算分列 | FAIL（B-TEACH-05） | `mastery_ledger` 无 kp 键，只能按会话聚合；T21 迁移通过"记无辅助"未限定 KC，补位/降档过的那一 KC 会被迁移的 unaided 覆盖；R2.9.2 的 C7 审计只查 `hint_level/attempt_no`，查不出 |
| 7 | 平行迁移可执行性 | FAIL（B-TEACH-06） | `surface_change_type` 只有"≠number_only"一句，无枚举域、无标注者、无同构校验；R2.11 自认"迁移题同构度未解决、LLM 判定不可靠"；T14/A09/T21 都以它为迁移判定输入 |
| 8 | 数学正确性 | FAIL（B-TEACH-01、M-TEACH-03） | ①区间端点开闭→正确解判错；②法向量倍数→正确解判错（学生被教成法向量唯一）；③`expression` 无小数容差，0.408 与 √6/6 不等价；④`ci_hi=0.40+0.5/√(n+1)`：n=0 时 0.80，未知被当成高置信已掌握，p=0.45 要 n≥11 才够 <0.60；⑤T13 读 `p_known[dp]`（字段按 kp 编码）；⑥T10 与 R2.4.6 对同一情形给两种动作；⑦T18 绕过 T21 前置 |

## 3. BLOCKING 清单

| ID | 问题 | R2 位置 | 教学后果 | 修复建议 |
|---|---|---|---|---|
| B-TEACH-01 | 判据无等价类与容差。`criterion_spec` 只有单一真值，interval_set 直接比 SymPy 段集合，expression 直接 SymPy equals，point 无数值容差 | R2.7、R2.1.1 `criterion_spec` | A 题写 [−1,1]、C 题写 n=(2,0,0) 或 0.408 全判错。学生被反复告知"你错了"，随后被升层、降档——教出的是"单调区间不能写闭""法向量只有一个" | `criterion_spec` 增 `accept[]` 与 `equiv`：`interval_endpoint_closure / vector_scale / radical / decimal_tol`；A12 开票前先跑等价类；每种 kind 给容差字段 |
| B-TEACH-02 | `dp_cap` 与 `dp_plan` 无联动：T01 不校验长度，orchestrator 无合并/裁剪动作，`dp_plan` 仅 intake 可写，无 re-intake 转移；cap 查表 1–2 无 tie-break；V5 `oversplit` 标记消失 | R2.1.1、R2.5.1、T01/T02/T13/T15、R2.10 | 简单题仍可被拆成 6 个 DP（21 步换皮）；快速通道失败后学生在 1 个 DP 上撞到 L4；同一学生同一题出现两套教案 | T01 增前置 `len(dp_plan)==dp_cap`；diagnoser 写 cap 后由确定性合并（同 target_kp 合并、纯计算 DP 并入上游）；1 与 2 的取值写死（按 `evidence_n`）；T15 增 `replan`，允许 intake 在新 `state_version` 重写 `dp_plan` |
| B-TEACH-03 | 补位入口三重锁：C-b 的 ci_hi 公式使 n=0 时 0.80、p=0.45 需 n≥11；冷启动 `evidence_n<2` 时 K 不计数，n≥2 实际只能靠 I∧S；C-a 要求严格祖先，而失败 DP 的 `target_kp` 就是缺口本身；KG 缺节点、缺边，唯一样例边无 `verified_at` | R2.4.1、R2.4.2 C-a/C-b/C-d、R2.4.8、T03/T05 | 沉默学生的真前置缺口永远不触发补位（detour≈0 复现 V5）；即使自述"不懂"，T05 也返回候选为空，最后走 L4 | ci_hi 只作"证据足够时"的否决，不作启动阈值；冷启动放开 K；C-a 允许 depth=0 的"同 KC 换表征"补位；fixture 补齐三条链并强制 `verified_at`；`excluded` 补为字段 |
| B-TEACH-04 | 租约=三闸最小回合。入口+6 恰好等于"探测+补讲+check+transfer+reentry"的最小值；check 的 `attempt_no=1 ∧ spent_ms≤1.5× ∧ edit_count<2` 等于要求一次过；T09 换形式立即吃满租约；F2 又禁止 transfer 未过时 bridge | R2.4.4、R2.4.5、R2.4.6、T08/T09/A07 | 真缺口学生被锁在补位里：原题 9–12 回合，超过"直接给 L1 提示"的 1–2 回合；到期只拿到 L3 范例+1 条 backlog，然后被降档。复杂题被链路简化成"放弃" | 租约按闸计（入口+2×3 闸）；先判后计时；`attempt_no==1` 改为"该闸首次"；T09 不占租约；允许 check+transfer 过、reentry 未过时带 `level+1` 返回（只回提问，不给答案） |
| B-TEACH-05 | 结算无 kp 维度。`mastery_ledger` 是四键会话级对象；T21 迁移"通过才记无辅助"不限定 KC；补位返回后 level 降 1，但 T21 仍可对同一 KC 写 unaided；C7 自动审计只查提示与 attempt | R2.1.10、R2.6.2、T21、R2.9.2-C7 | B 题 dpB4 经补位通过（aided），整题迁移一过就被记 unaided；面板显示"已掌握"，实际离开支架就回到 0.6，C7 的 strict 口径被架空 | `mastery_ledger` 改为 `dict[kp_code → {unaided,aided,post_reveal,independent_after_support}]`；T21 只对"该 KC 全程 level=0、无 detour、无降档"记 unaided；审计增 `reentry_count[kp]>0 → 该 kp 禁 unaided` |
| B-TEACH-06 | 迁移不可判定。`surface_change_type` 只有"≠number_only"，无枚举、无标注者、无结构校验；R2.11 自认未解决 | R2.5.3、A09、T14、T21、R2.11 | 迁移题可以是"换个系数"，背答案的学生由此拿到 unaided；若题库无此标签，`transfer_pass` 无法按 R2.5.3 判定，T14 不能成立，快速通道出不去（S7 死循环） | 定义 `surface_change_type ∈ {number_only, context, representation, inverse, parameter}` 与出题规则（迁移题 `criterion_id` 必须不同于原题、结构标注入库）；无标注一律 `transfer_pass=false` 并记 `evidence_gap`，不结算 unaided |

## 4. MAJOR / MINOR

**MAJOR**

- M-TEACH-01 T13 读 `p_known[dp]`，而字段按 kp_code 索引，规则恒不执行；中档题最后一步的快速通道失效（T02 只管整题入口）。改为 `p_known[target_kp]`。
- M-TEACH-02 选择串防线词汇未定义：`select-family`、`construct-family`、`tap`、`form∈scored` 均无枚举；R2.7"只记 exposure"无字段、无 writer；`select_streak` 在 A11 清零使计数按 DP 重置。补三张枚举表，并把"每题 1 个 construct"改为"每 DP 1 个 construct"，落地 `exposure_only` 标记。
- M-TEACH-03 `attribution.kind=format/fatigue` 有值无写者；A05 三选一（前置/本步/看错题）不含"看懂了但不会写"；R2.4.4 的换形式判别只作用于补位。主链表征困难只能记 current_step → 升语言支架，方向相反。
- M-TEACH-04 T10（S5→S8 降档）与 R2.4.6（连续 2 次补位失败→回原题升层、发 `exit_offer`）对同一情形给两种动作；T18 从 S8 直达 S10，绕过 T21"所有 DP ∈ passed/closed_revealed"，与 F5 冲突。
- M-TEACH-05 A07 到期只置 `detour.status=expired`、回 S2，未复位 `prerequisite.active` 与 `return_frame`；下一回合 T08 可能拿旧 `return_frame` 判返回。
- M-TEACH-06 函数板块"写单调区间"无 cloze 落点（R2.7 的 interval_set 只许 numline/figure_probe），学生产出的证据不是高考要求的区间记号；与 V5 F-2 的"numline+cloze"不一致。
- M-TEACH-07 条件概率的树图/维恩图表征无形式（`order` 只能排步骤，`sequence` 不表达事件关系），P-2 设计的树图在 R2.7 无映射。

**MINOR**

- m-01 C-d 的 `excluded` 集合在 R2.1 无字段，规则读未定义字段即不执行，就绪判断恒不通过。
- m-02 `point` 的"数值比较"未给容差；`cloze` 的"空级比对"在 V5 仍是字符串比对，根式/分数等价未修。
- m-03 T22 以 `idle_rounds≥2` 退出，学生停两回合想题即被判为离开，与"思考时间"冲突。

## 5. 一句话

这套规格最可能把"中档生做解析几何与立体几何"教坏：把必须动笔联立、写韦达、选法向量的题，压缩成"排个序、选个理由、涂个区间"；真正卡住的学生则被关在补位门外，直接看答案。
