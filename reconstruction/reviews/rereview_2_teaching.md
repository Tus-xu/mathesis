# R3 复审 · 教学（rls-1.1）

> 只读复审；未改规格、未改生产代码。逐条重查 `criterion_spec`、A00/T05/T06/T08b/T21、`mastery_ledger`、TransferSpec，不采信 §R2.12 修复表。

## 0. 复审结论

**FAIL。仍 BLOCKING 4 条：B-TEACH-03（C-b 残余）、B-TEACH-06（迁移自证）、B-TEACH-R01（区间端点通配）、B-TEACH-R02（`point` 也做向量缩放）。**

rls-1.1 修掉了"对的判错"三例，补位、租约、按 KC 记账的结构缺口也基本闭合。但两处修复各走过头：把不该等价的判成等价（解集端点、坐标缩放），把必须外部验证的交给自填（迁移标签）。判分能跑、能回原题、能按 KC 记账，仍不足以进 R4。

## 1. B-TEACH-01…06 修复验证

| ID | 判定 | 证据（字段/规则） | 残余 |
|---|---|---|---|
| 01 判据等价 | **FIXED** | R2.7.1 `accept/equiv/decimal_tol=1e-6/vector_scale`；R2.7.4 单调区间开闭等价、法向量倍数、√6/6·1/√6·0.408248；A12 开票前跑等价类；R2.1.1 `criterion_spec` 必含 `truth/accept/equiv` | 通配过头 → R01/R02 |
| 02 dp_cap | **PARTIAL** | A00 按 `guidance_granularity` 合并并裁剪 `len≤dp_cap`；R2.5.1 精确取值（>0.85→1、0.5–0.85→3、0.2–0.5→4）；T15+A17 `replan≤1` 重写 3 DP；T13 改读 `p_prior[dp]` | T02 仍 `p_prior≥0.85 ∧ difficulty_prior≥0.85` 合取（§5.1 只看"该生首过率"）；R2.5.2"确认必须覆盖核心判断"无字段、T14 不校验；A00 为 P7、T02 为 P5，快速通道首轮读到的是未合并计划 |
| 03 补位入口 | **PARTIAL** | `ci_hi` 降为审计（C-b）；`depth=0` 走 `same_kc_representation` 不需边；n=1 探针错置 `P=1` 使 n=2（T06）；V1 同签名；`excluded_kps` 入字段 | C-b 仍要 `evidence_n≥2`；`p_known=null` 只给 0.30、`evidence_n=0`，唯一豁免是 placement（每会话 1 次、仅首 DP）。R2.4.8 fixture 仅 1 节点 1 边，边的 `from`（MIDCHORD）不在 `nodes` 中，方向也与数学相反 |
| 04 三闸/租约 | **PARTIAL** | `entry+8`（最小 6 步）；R2.4.4 改"该闸首次"、速度只审计、换形式重置；T08b 支架返回（只回提问、不给答案）；T09 不返回；到期不回 S2 | T10b 到期即 S10，`exit_reason=prereq_expired` **整题结算**，剩余 DP 不再出现；T22 `idle_rounds≥2` 仍把"想两回合"判离场；T10b/A07 未清 `active/return_frame` |
| 05 按 KC 账本 | **PARTIAL** | `mastery_ledger` 改 `dict[kp_code→四账]`；T21 加 `reentry_count==0 ∧ 无降档 ∧ 无 reveal`；R2.9.2-C7 加 reentry 检查 | R2.6.1 的 unaided 七条件**不含** `reentry_count[target_kp]==0`：A12 仍可对补位 KC 的兄弟 DP 写 unaided，事后被 C7 报 violation（写已落库）；同题两 DP 同 KC 各计一次，`evidence_n` 对 VIETA +2 |
| 06 迁移 | **PARTIAL** | 枚举 `{number_only,context,representation,inverse,parameter}`；缺失或 number_only → `transfer_pass=false`+`evidence_gap`；T14 要求非 number_only | `transfer_spec` 由 intake 写，`surface_change_type/structure_tag/verified_by` 全自填；无规则读 `verified_by`、无结构校验。"换系数+新 `criterion_id`+标 context" 仍过 T14/T21 |

## 2. 四条链路关键回合

**A 函数 f(x)=x³−3x。** 减区间写 [−1,1] 判对（端点开闭等价，R2.7.4），不再触发 A02——正确。快速通道：合并成 1 DP 后确认卡仍是 sequence+理由，判号只能藏在理由选项；R2.5.2 只有文字要求，T14 只读 `confirm_verdict/reason_correct/transfer_pass`，流程型卡仍能过。失败：T15→A17 重拆 3 DP（求导 assemble / 判号 numline / 区间 cloze），判号首次成为计分步骤，回题成立；但 replan 只 1 次，再失败回单 DP 撞 L4。另：cap=1 时求导、判号、区间被并成一个 DP，`subgoal` 已非"单一子目标"，`criterion_kind` 只能留一个；若留 interval_set，求导是否正确全程无判据。

**B 中点弦。** I 由 `same_wrong_signature≥2` 可得，A05 写 `attribution=prerequisite`，探针错置 P 使 n=2，depth=0 无需边——三把锁开了两把。**但 C-b 把"从未评估过的韦达（null→0.30、evidence_n=0）"挡在门外**，这正是最该补位的学生；I=0 且不点"前置"的沉默生仍直达 L4。若进入：6 步≤8，T08b 可带支架回原题（k=−1/2 在后）；但第 9 回合到期→T10b→整题结束，dpB5 永不出现。depth=0 的 check 是"同 gap_kp、新数字"，学生换一组系数复述 x₁+x₂=−b/a 即可通过，"为什么是 −b/a"从不被检查——这不是前置补位，是同 KC 换题，C5 的图谱约束只剩标签。

**C 立体几何。** n=(2,0,0) 判对（`vector_scale`），sinθ 三形式收齐。建系仍只是 model_choice/selfex 选项+理由，R2.7.4 明写"建系本身不单独判对错"，坐标真值固定 A 原点：学生选合法的 x=AD、y=AB 时 B=(0,2,0) 会被 `point` 判错，又是一次"对的判错"；且 `point` 也带 `vector_scale=true`，E(2,0,2) 会被当成 E(1,0,1)（R02）。更矛盾的是"建系不判"与 R2.7.3"每 DP 至少一个 construct"的组合：建系这个最有教学价值的动作只记 exposure，法向量与线面角两个纯算步骤反而占满 construct。

**D 破译概率。** A05 已能写 `attribution=format`（M-TEACH-03 的写者补上），但 RL-6 只给"升层/换形式"，A03 的等价形式是 cloze↔assemble，仍是符号填空。`tree_build` 在 R2.4.3/FORM_FAMILY 里有，R2.7.1 六种 kind 无一允许它 → form_router 永不到达；R2.7.4 又注"原型不实现"。写 0.6 的学生仍被升语言支架或降档摸球，"画个树就懂"没有出口。D 题真正的表征动作是把"已知被破译"落到样本空间上（0.6 为何作分子），R2.7.1 无判据承载：`explanation` 只有选项表，`order` 只排步骤。

## 3. 新教学问题

- **B-TEACH-R01（BLOCKING）端点通配。** `interval_set` 全局 `endpoint_closure_equiv=true`。单调区间需要，解集不需要：x²<1 写 [−1,1]、x²−3x+2≤0 写 (1,2) 都会判对。修法：默认 false，按 DP 显式开启，仅 `cognitive_type∈{monotonicity,extremum}`；解集/定义域永久 false。
- **B-TEACH-R02（BLOCKING）坐标缩放。** R2.7.1 `point` 行也给 `vector_scale=true`。坐标是位置向量：E(−1,0,−1)、E(2,0,2) 都等价于 (1,0,1)；若线面角落 `point`，−√6/6 也会判对。修法：加 `object_kind∈{coordinate,direction,scalar}`，缩放只对 direction 且先归一化；scalar 禁符号翻转。
- **B-TEACH-R03（MAJOR）合并吞判据。** A00 只说"同 merge_group/纯计算并入上游"，未规定合并后 `criterion_kind/criterion_spec` 如何保留。B题 p_prior≈0.6→cap=3，5 个 DP 必并：dpB2（联立）作为纯计算并入 dpB1（中点条件 cloze）后，消元无判据；dpB4+dpB5 同 KC 合并后只剩一个点值。学生可不会联立而通过 dp1，再在韦达处撞墙。且 A00/A17 重写 `dp_plan` 不同步 `transfer_spec`（按 dp_id 键），新 DP 无迁移规格 → T02 前置不成立、T21 只能 aided。
- **B-TEACH-R04（MAJOR）tree_build 无判据。** R2.6.4 给它开票资格，R2.7.1 无 kind 承载；树/标注/条件概率如何确定性比对未定义。
- **B-TEACH-R05（MAJOR）合法异系被判错。** 建系不判 + 坐标单套真值，违反 C（见上）。修法：`accept[]` 按 dpC1 选项 id 分支给真值。
- **B-TEACH-R06（MAJOR）兄弟 DP 重复记账。** 同题两个 DP 同 KC 时 `unaided_pass`/`evidence_n` 各 +1；R2.6.1 缺 `reentry_count` 门，与 R2.9.2-C7 自相矛盾，实现无法同时满足。
- **B-TEACH-R07（MAJOR）construct 下限与输入税互锁。** 每 DP 至少 1 个 construct，而 `expression/order` 在 R2.7.1 无 T0 允许形式，低 tier 学生面对"联立""韦达"只能拼装或填空；T2 又被 `t2_cap` 锁死。结果是 2 次失败→A02→L2/L3，C4 的 T0≥55% 与该下限同时不可达。
- **B-TEACH-R08（MINOR）T08b 与 T10 同回合竞争。** check∧transfer 过、reentry 二次未过时，T10（P3）先于 T08b（P4）匹配，R2.4.6 表第 3 行"reentry 未过→支架返回"实际只在第一次可用，第二次直接降档，与支架返回的教学意图不完全一致。

## 4. 仍 BLOCKING 清单

以下四条都只需字段级改动、不动状态机；03 与 06 优先，因为它们决定学生能否被允许补位、能否被允许宣称"会了"。

| ID | 必须改 |
|---|---|
| B-TEACH-03 | C-b 对 `p_known=null` 或 `evidence_n<2` 且失败 DP 的 `target_kp==gap_kp` 时，以 I 为证据放行；补全 R2.4.8 三条链并纠正中点弦→韦达的边方向 |
| B-TEACH-06 | `structure_tag/verified_by` 由题库静态标注、规则校验 `verified_by≠null`；迁移 item 不得与原题同 item_id/同参数结构；T21 结算前校验 item 出处 |
| B-TEACH-R01 | 端点等价改为按 DP 显式开启，默认 false |
| B-TEACH-R02 | `vector_scale` 仅对方向向量，坐标与标量禁用 |

## 5. 一句话

**不具备。** rls-1.1 已能"判得对、回得来、记得清"，但还会把 [−1,1] 当 x²<1 的解、把 (2,0,2) 当 (1,0,1)，并允许换个数就宣称迁移——这三处不改，进 R4 等于把错误的数学判分固化进产品。
