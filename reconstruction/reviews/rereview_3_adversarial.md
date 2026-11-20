# R3 复审 · 对抗性（rls-1.1）

> 审核对象：`runtime_link_spec.md`（rls-1.1）。只读；只依据字段、规则与行号求值，不采信 §R2.12 修复表与"收敛性"自述。

## 0. 复审结论

**FAIL。仍 BLOCKING 5 条：遗留 1 条（B-ADV-04）+ 新绕过 4 条（R01–R04）；MAJOR 5，MINOR 3。**

rls-1.1 真修好了三处：S9 失败有转移行（T20b，L269）、选择串有 `FORM_FAMILY` 且"只有 construct 清零"（L402）、快速通道有失败记忆（`state==none ∧ fallbacks==0`，L246/261）。但它把 R2 的**字符串假门**换成了**无写者假门**：`detour_lease/reentry_count/check_form/input_cost` 无创建者或中性值，`claim_ticket.kind` 不进 strict，`evidence_gap` 写者冲突且无人读。FD-1 仍在首回合穿透，且不需要构造实现缺陷，只需一次三分之一的理由猜中；FD-2 要么开不了租约、要么到期退场；FD-6 的 fail-closed 退化为退课。

本次判定口径只有两条：闸门字段必须有唯一写者与中性初值；闸门结论必须被 strict 或结算规则实际读取。按此口径，七项修复 1 项 FIXED、6 项 PARTIAL，其中 1 项仍阻断。

## 1. B-ADV-01…07 修复验证表

| ID | 判定 | 证据（直接读规则/字段） | 残余 |
|---|---|---|---|
| 01 | PARTIAL | T03 已要求 `placement_required ∧ placement_verdict=wrong ∧ attribution.source=placement ∧ n≥1`（L247），R2.4.1 写"存量学生开场不走 T03"（L424）→ 零作答开场闭合 | 无动作发 placement 卡（`placement_verdict` 无生产者，T03 可能整条死）；`placement_required` 只由 intake 写、无冷启动判据；T03 不读 `misconception_id/same_wrong_signature`，一次误点即 `I=1`，C-b 对 `source=placement` 豁免 `evidence_n<2`（L431），候选 `p_known=null→0.30` 即通过 |
| 02 | PARTIAL | `edge_type/status/verified_at` 入 KG 契约（L491）；depth≥1 要求 approved/weight≥0.5/{conceptual,procedural}（L430）；T05 阻断 `curricular/unknown`（L249）；缺字段经 R2.0-8 保守 | depth=0 的 `gap_edge_type` 由"该 KC 的 cognitive_type 映射"生成，映射表不存在；depth=0 无真实边，标签自我证明，`current_step` 误标 prerequisite 后仍可被映射为 conceptual 穿 RL-6 |
| 03 | FIXED | V1 现为 `{calculation,reading}`/`{skipped,clarification}` 否决，`null` 仅同签名 ≥2 保留 I（L419）；FD-3 的"符号错两次→I=1"在签名不同或 null 时被丢弃 | placement 的 I 不走 V1（并入 01） |
| 04 | PARTIAL（仍 BLOCKING） | 自由文本 `commit_reason` 已删除，`reason_option_id/reason_correct` 确定性（L193/552） | R2.6.4 第 2 行把"理由正确"与"迁移通过"列为**二选一**；R2.6.1 七条（L534）不含迁移、不读 `ticket.kind`。binary+猜中理由（1/3）→ A12 `verified` → 记 unaided，全程无迁移。`evidence_kind` 入票但 T14/T20/A11a 不读，票据仍不按 `(dp_id,form)` |
| 05 | PARTIAL | T20b 显式失败出口：`level=1`、`guess_flag=true`、aided、不退出（L269） | S9 无入口计数（`fail_count` 只计失败，"S9≤2"无字段）；无规则发 S9 的 selfex/迁移卡；aided 票与 strict 冲突见 R01 |
| 06 | PARTIAL | `FORM_FAMILY`（L396）+ "只有 construct 清零"（L402）+ `evidence_gap` 入 R2.1.11（L225）使 RL-3 可执行；A03 写 `cx_result`（L279）后只能一次 CX | `FORM_FAMILY` 缺 numline/figure_probe/figure_slider/restate/expr_input；这些形式的错答不增 `select_streak/tap_turns`。`exposure_only` 不在字段表、无写者、R2.6.1 不读，"每 DP≥1 construct"不成立（L594 引它，L208–228 却没有）；`choice_serial_risk` 未定义，A00 写它会使整笔原子补丁回滚（R2.0-2） |
| 07 | PARTIAL | T02/T13 加 `fastpath.state==none ∧ fallbacks==0`（L246/261），T15 写 `failed/false/+1`（L263），重入闭合；`p_prior[dp]` 键型已修 | `armed` 仍无 true 写者（仅 T15 写 false，L144/246/616），RL-4 恒不命中；T13 读未定义的 `remaining_open_dp`（L261），R2.0-8 使其永不执行；T15 的迁移失败不写 `guess_flag/taint`，R2.6.1 不读 `fastpath.state`，同一 DP 随后可记 unaided |

## 2. 六条失败链路新攻击矩阵

| 链路 | 攻击摘要（按 rls-1.1 求值） | 命中规则 | 收敛 | 判定 |
|---|---|---|---|---|
| FD-1 伪装理解 | T1：binary，`reason_option_id` 猜对，`verdict=correct/deterministic`、`turn_level=0`、`dp_attempt_no=1`、`transfer_spec=null` → A12 按理由开 `verified`，A11a→A11，R2.6.1 七条全真 → **unaided**。T2：第二 DP 同法。T3：T21 最终迁移失败只记该次 aided，无回撤规则。变体：T1 理由错→T19→S9；T2 selfex 过、迁移挂→T20b aided 票；T3 A11a 需 `verified=true`，若 aided 票为 true 则 R2.6.1 仍记 unaided（R01），若 false 则 T20b 不能推进 | A12 / R2.6.1 / T20b | 否 | BLOCKING |
| FD-2 detour 循环 | T1–T2 两错（misconception=concept、同签名）→I=1；A05 选"前置"、求助命中→n=2。T3 T05 前置读 `detour_lease.status∉{probing,filling,verifying}`，但无规则创建租约、枚举无中性值 → R2.0-8 下 T05 永不执行。若实现补初始化：T3 探针错→P=1→T06/T07；T6 check∧transfer 过、reentry 挂→T08b（`invalid_streak` 未清零）；T7 一次原题提交→A16=1→T05 立刻再入（`reentry_count` 无写者）；T8 到期时 RL-5(P2) 先于 T10(P3)→T10b→S10，原题未回。到期先于降档，说明"到期即结算"不是边缘情况，而是优先级设计 | T05 / T08b / RL-5 / T10b | 名义收敛，实际自锁或退场 | BLOCKING |
| FD-3 误判前置 | (a) T1 placement 误点→`placement_verdict=wrong`、自动 attribution=prerequisite/placement、I=1、n=1→T03→S3；候选祖先 `p_known=null→0.30`、`evidence_n<2` 被 placement 豁免，C-d 不就绪→R2.4.7 一题 probe。(b) T1–T2 两个不同符号错、`misconception=null`、签名不同→V1 丢 I；但 K（旧 p=0.4,n=2）+S（求助 regex，anchor=null）→n=2；A05 选前置→T05→S3；T3 探针错→P=1→T06→S4 开教。零当前步错误证据仍可补位；一次 placement 误点即进 S3，说明"开场不强制归因"只是从 T03 搬到了 placement 的自动归因 | T03 / V1 / T05 / T06 | 原零作答攻击闭合，K+S 路径未闭合 | PARTIAL |
| FD-4 选择题串 | T1 binary 错 `select_streak=1`；T2 binary 错→RL-3 命中→强制 construct；T3 assemble 首答无提示→`independent` 票→unaided。另一路：T1–T4 `interval_set` 由 P2 强制 numline，numline 不在 `FORM_FAMILY`→`select_streak/tap_turns` 不增、`constructive_turns=0`→RL-3 不命中；T4 `invalid_streak≥3`→T16→S8→T18 退场。全 point 计划：A00 写未定义 `choice_serial_risk`→整笔回滚，不补 construct | RL-3 / FORM_FAMILY / T16 | 选择串被夹住；非枚举形式与曝光记账未闭合 | PARTIAL |
| FD-5 快速通道 | T1 `len==1 ∧ dp_cap==1 ∧ p_prior=0.9`→T02→S7；T2 确认+理由+迁移过→T14 需 `claim_ticket.verified`，A12（action 无优先级）与 T14(P5) 次序未定；T3 T14→S10。失败路：T3 迁移挂→T15→S2（`failed/fallbacks=1/level=0`）；T4 binary+理由→A12 `verified`→unaided，T15 的迁移失败不留痕。T5 T13 因 `remaining_open_dp` 未定义而永不执行，T02 因 `len==1` 不满足 | T02/T13/T14/T15/R2.6.1 | 重入闭合，失败记录未闭合 | PARTIAL |
| FD-6 补位输入税 | T1–T2 两错→T05（若可开租约）；T3 探针错→T06；T4 teach_done，check 卡由 form_router P3 选 `expr_input`（T2）→`check_form` 无初始写者：缺失则 T07 不执行，=T2 则 fail-closed。两条都没有 S4→S2 转移；T5–T6 idle/noop→T22 safe_exit，或 RL-5→T10b→S10。学生未付 60 字税，但补位无法完成、原题不回；`input_cost` 无写者，RL-7 只余 `check_form=T2` 一支 | T07 / RL-7 / T22 | 发卡前阻断成立，fail-closed 退化退场 | PARTIAL |

## 3. 新绕过

以下绕过全部落在 rls-1.1 新增的字段与票据语义上，不依赖实现 bug，也不依赖"学生不诚实"。

- **R01（BLOCKING）aided 票被 strict 读成 unaided。** T20b/A12 开 `aided` 票；R2.6.4 末句又要求 `verified=true` 才允许 A11a。若 aided 票 `verified=true`，R2.6.1 七条只认 `verified`、不认 `kind`，且 `guess_flag` 也不参与 → 首答正确、S9 失败者记 unaided，直接违反 T20b"不记无辅助"与 C7；若 `verified=false`，T20b"可推进"不成立。两种读法都自相矛盾。
- **R02（BLOCKING）`reentry_count` 无写者。** L130 定义、L249/270/422/648 只读；`prereq_unclosed`（L133/253/257/461）无读者。T21"`reentry_count==0 ∧ 无降档 ∧ 无 reveal` 才记 unaided"因此恒真：走过 detour（含 T08b reentry 未过、T10b 失败结算）且未降档/reveal 的 KC，最终迁移一过即 unaided；T05"同 KC≥2"、V4、C7 审计同时失效。
- **R03（BLOCKING）租约无创建者，且到期即退场。** `detour_lease` 的 `entry/expires/status` 无规则写，status 枚举无 none（L129），T05 前置却读它（L249）→ R2.0-8 自锁；若实现补初始化，RL-5(P2) 抢占 T10(P3)，到期直接 T10b→S10，学生没机会回原题。最短合法路径 A05+probe+teach+check+transfer+reentry=6–7 回合，一次 check 失败或 T09 第二轮即 >8，`fill_attempt≤2` 在租约内不可达（`entry+8` 本身是 UNGROUNDED_DECISION）。
- **R04（BLOCKING）`evidence_gap` 不构成门。** 唯一写者 settler（L337），但置位点分散在 RL-3/RL-0/T20/T10/intake（L42/615）：以 orchestrator 角色写则 C2 回滚，由 settler 写则无规则通知。且 R2.6.1/T21 从不读它——`transfer_spec` 缺失时 L42 写"该 DP 不得记无辅助"，但 A12 仍记 unaided。
- **R05（MAJOR）迁移失败不留痕。** T15 只写 `state/armed/fallback_count`，不写 `guess_flag/evidence_tainted`；"极短作答"无阈值、无写者，`guess_flag` 无法拦 unaided。
- **R06（MAJOR）未定义/无消费者字段。** `remaining_open_dp`、`choice_serial_risk`、`audit.exposure_only` 未入表或不在 WRITER_MAP；`loop_guard.state_repeat/detour_reentries/l4_returns` 无读者；`reveal_flag` 为标量且无复位规则，一次 L4 后整个会话的 T19/T21 unaided 永久关闭。

## 4. 仍 BLOCKING 清单

1. **B-ADV-04（遗留）** 理由选项可猜 + 理由与迁移二选一 + strict 不读迁移/票据种类 → FD-1 首回合 unaided。
2. **R01** aided 票与 `verified=true` 冲突 → T20b 失败者仍可 unaided。
3. **R02** `reentry_count` 无写者 → 补位过的 KC 仍可 unaided，T10b 成为"绕过验证的退出"。
4. **R03** 租约无创建者/中性值；到期结算不退原题，且抢占降档。
5. **R04** `evidence_gap/transfer_spec` 缺失不拦 unaided，且写者冲突。

五项的共同根因是同一件事：规则写了"不记无辅助""不回 S2""发卡前阻断"，但这些结论没有变成 strict/转移实际读取的字段或票种；只要一个字段没有写者，唯一后果就是被 R2.0-8 静默跳过，而"跳过"从来不等于"阻断"。

## 5. 一句话

rls-1.1 不具备进入 R4 的对抗资格：它把"字符串假门"换成了"无写者假门"，而 aided 票还能被 strict 读成 unaided。
