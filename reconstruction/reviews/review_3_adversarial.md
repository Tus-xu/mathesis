# R3 · 对抗性审核（草案 D 六条失败链路 × R2 运行时规格）

> 审核对象：`runtime_link_spec.md`（rls-1.0）。参照：`constitution.md` C1/C3/C5/C7/C8、`draft_D_failure_first.md`、`reconciliation_matrix.md`、`fusion_architecture.md`。
> 方法：只读。每条链路用 R2 字段与规则 ID 构造 3–8 回合会话，只采信"读哪个字段→规则是否命中→动作写哪个字段"，不采信规格的收敛性自述。
> 与 `review_1_constitution.md` 的交叉：B-ADV-02/06/07 与 B-CON-06/04 有同源字段，但本文给出的是失败链路复现路径，不是字段清单。

## 0. 审核结论

**FAIL。BLOCKING 7 条（B-ADV-01…07），MAJOR 9 条，MINOR 6 条。**

R2 有三处是真实可执行的：`detour_lease` 抢占 T09/T10（P2>P6）、`reentry_count` 以 kp 而非 origin_step 计、快速通道"确认+迁移"双闸。FD-2/FD-5/FD-6 的记录缺陷已被结构性地改掉。但 FD-1、FD-3、FD-4 的主门均在不同位置被"字段存在但无判据"绕过：开票条件落在一个自由字符串上；归因门在开场被 T03 整条跳过；形式族是三个未定义的集合名；S9 的失败分支没有转移行。R2.12 的"不存在只读不改的固定点"只对 RL 规则成立，对 T13/T15 不成立。建议退回修改；修复面是定点的（补 4 个字段契约 + 3 条转移），不需要重画架构。

## 1. 六条失败链路攻击-检测-阻断矩阵

| 失败链路 | 攻击路径摘要（关键字段） | 检测字段/规则 | 检测回合 | 阻断动作 | 收敛 | 判定 |
|---|---|---|---|---|---|---|
| FD-1 伪装理解 | DP1 `criterion_kind=point`，form=`binary`，`verdict=correct`、`verdict_source=deterministic`、`commit_reason="因为"`、`turn_level=0`、`dp_attempt_no=1`。A12 按 R2.6.4 直接开 `verified` 票；T19 因 reason 非空不触发；A11 推进；R2.6.1 五条 strict 全满足 → 记 `unaided`。全程无迁移 | `claim_tickets` 有票，RL-2 不命中；唯一门是 `commit_reason`，类型 `str/null`，无判据 | 0（首回合穿透） | 无。票据按 `dp_id` 发，不按 form；`evidence_kind`/`surface_change_type` 写入 ticket 但无规则读 | 否（已写无辅助） | BLOCKING |
| FD-2 detour 循环 | T1/T2 wrong → `invalid_streak=2`、`valid_fail_streak=2` → I=1；自述 → S=1，n=2；A05 归因后 T05 入 S3，`detour_lease[3,9]`；T7 三闸过 → T08 回 S2；T8/T9 再错 → `reentry_count[kp]=1<2` → 第二次 T05，再 6 回合 | `reentry_count`（dict[kp]）、`expires_turn`（RL-5/A07）可读；`post_bridge_attempts` 无写者且 T05 不读 | 第 9–10 回合 | 租约到期 + `reentry_count≥2` 挡第三次；`dp_rounds` 无规则读，单 DP 无时钟 | 收敛（→A02→T16→S8→S10），但单 DP 达 18–20 回合 | MAJOR |
| FD-3 误判前置 | A：S1 时 `p_known[K0]=0.30`、`ci_hi=0.55`、`evidence_n=3` → T03（P6）直接 S1→S3，`attribution` 为空，学生零作答。B：符号计算错两次，`misconception_id=null`（Distractor↔Misconception 未建，RC-17），V1 不触发；`valid_fail_streak=2` 已使 I=1；自述 anchor=null → S=1；A05 探测学生选"前置" | `attribution` 只在 A05/T05 读；`gap_edge_type` 只在 RL-6 读，KG 契约无 edge_type；V1 依赖不可得的 label | 0（A）/ 3（B） | T03 无归因前置；`gap_edge_type` 缺失 → R2.0-8 使 RL-6 不执行（放行），默认 `unknown` 则全禁 | 否：T06 把"gap 探测错"当"根因证实" | BLOCKING |
| FD-4 简化成选择题串 | T1 binary wrong（`select_streak=1`）；T2 A03 因 `cx_result=none`（初值恒真）换 numline，wrong（streak=0）；T3 换回 binary，wrong（`invalid_streak=3`）→ T16 送 S8 更基础变式。另一路：intake 产出 5 个 `criterion_kind=point` 的 DP，无规则读 DP 的 criterion 分布 | `select_streak`/`tap_turns`/`constructive_turns` 存在，但 select/tap/construct-family 无枚举，换形式后的重置未定义 | RL-3 全路径不命中 | RL-3 的 fail-closed 写 `evidence_gap`，该字段不在 R2.1 → 按 R2.0-8 规则不执行 → 回 binary | 否 | BLOCKING |
| FD-5 快速通道跳环节 | T1 `dp_cap==1` ∧ `difficulty_prior=0.9` ∧ `p_prior=0.9` → T02 入 S7；T2 确认 pass；T3 迁移 fail → T15 回 S2（正确）。但 T15 只写 `fastpath.state=failed`，无规则读；T13 重入条件不含失败记忆 | `fastpath.armed` 无写者 → RL-4 永不命中；`state`/`loop_guard.fastpath_fallbacks` 无读者 | 第 3 回合起可重入 | T15 回 S2 成立，无"一次失败降级为普通路径"规则 | 否：S2↔S7 固定点（或 T13 因 `p_known[dp]` 键型错误永不执行） | BLOCKING |
| FD-6 补位输入税 | T3–T6 入 S4；`cognitive_type` 若不在 R2.4.3 五类（如 `modeling`），`check_form` 无规定 → free_text；T07 只查 `check_spec≠∅` 照发卡；学生输 60 字（`input_cost.chars=60`）；T8 RL-7 命中 →"不补位"，但未指定目标状态，该回合作废，租约继续到 A07 | `check_form`/`input_cost` 只能事后读出 | 发卡后一回合（第 8 回合） | 发卡前无门；T07 的 `check_spec` 前置已关闭 V5 的"缺 spec→free_text" | 收敛到 A07，但税已付 | MAJOR |

## 2. 六项强制检查

**① binary 猜对 + 无 reason + 快速通道 → 不会被开票。** 裸路径：T1 binary 无 reason，A12 拒票，T19 入 S9；T2 selfex+迁移双过，T20 写票。快速通道内根本不发 binary（S7 只发确认/迁移），故"binary+fastpath"只可能落在 S2，被 T19 接住。**该检查通过**，但两点失守：`commit_reason` 非空即满足（B-ADV-04）；T2' 迁移失败时 S9 只有"双过→S2"一行，失败分支只写在触发列里、没有转移行 → 无规则命中 → `safe_action` → `idle_rounds≥2` → T22 退场（B-ADV-05）。FD-1 的补救路径等于"迁移失败即退课"。

**② kp 轴正确，时钟有缺口。** `reentry_count: dict[kp_code]`、`fill_attempt` 按缺口、`blocked_kps` 按 kp，`同 origin_dp 已绕 2 次` 是额外 DP 级上限，按 kp 生效成立，FD-2 的 origin_step 缺陷已修。但 `post_bridge_attempts` 在 R2.1.4 有定义、在 T08 前置出现、在 R2.4.5 散文出现，**既无规则递增也无规则读取**（M-01）；"返回后至少 1 次独立尝试"不存在。RL-5 的 P2 抢占是真实有效的。另：T05 阻断条件"租约未过期"字面实现会挡掉所有首次补位，意图实现只挡活动租约——`detour_lease.status` 未参与判定（M-02）。

**③ 归因中途强制、开场不强制；veto 不可观测。** 中途 A05→T05 强制成立；**开场 T03 不含 attribution**，违背 R2.0-5（B-ADV-01）。V1 的 `misconception∈{calculation,reading}` 依赖未建成的选项—误解映射，`null` 时 `valid_fail_streak≥2` 单独即可 I=1（B-ADV-03）。`gap_edge_type` 无数据源：R2.4.8 只定义 `kind:"PREREQUISITE"`，`curricular`（正是集合→导数那一类）不可表达（B-ADV-02）。

**④ 到不了 4 连 binary，因为 RL-3 在第 2–3 回合就命中；但可用换形式绕过。** A03 触发条件含 `cx_result=none`（初值恒真），可合法每回合换形式，`select_streak`/`tap_turns` 分别停在 1；随后 T16 以"挫折"名义送 S8 更基础变式——复杂题仍然被降成便宜题，只是换了名字。物料缺失的 fail-closed 写 `evidence_gap`，字段不存在，按 R2.0-8 规则自禁（B-ADV-06）。**未通过**。

**⑤ 回 S2 成立，重入不受控。** T15 确实回 S2、不记掌握、不惩罚，满足"不是退出"。但 `fastpath.state=failed` 无读者、`armed` 无写者、`loop_guard` 无读者；T13 与 T15 之间无失败记忆，构成固定点（B-ADV-07）。

**⑥ 发卡前不阻断。** `check_form=free_text` 只有 RL-7 读，RL-7 与 T07/A06 同回合求值，T07 前置只查 `check_spec`；`chars>40`、`turns>4` 本质是事后计量。V5 的"`check_spec` 缺失→回落 free_text"已被 T07 关闭，这是真实改进。**部分通过**。

## 3. BLOCKING 清单

- **B-ADV-01（FD-3 开场）** 攻击：S1 存量学生 `evidence_n=3`、`p_known[K0]=0.30`，零作答即由 T03 入 S3。缺口：T03 触发不含 `attribution`，直接违反 R2.0-5，并复活已 REJECTED 的 D-11 开场溯源；T06 的 gap 探针大概率再"证实"一次。修复：删 T03，或加 `attribution.kind=prerequisite ∧ gap_signal.n≥2`；开场只保留 placement 1 次。
- **B-ADV-02（FD-3 边分型）** 攻击：任何 detour 请求都撞上 `gap_edge_type`。缺口：R2.4.8 的 KG 契约无 edge_type，`curricular` 不可表达；RL-6 只有"字段缺失→不执行（放行）"与"默认 unknown→全禁"两个极端，无中间态。修复：edge 增 `edge_type/status`，规定缺省 `unknown` 且 `curricular` 一律不补位，并把该读入 T05 前置。
- **B-ADV-03（FD-3 slip veto）** 攻击：符号错两次、`misconception_id=null` → I=1 → n=2。缺口：V1 的唯一可靠否决依赖未实现的 Distractor↔Misconception（RC-17）。修复：`null` 时 I 不计（宁漏不误），或要求 `valid_fail_streak≥2 ∧ wrong_value_signature` 跨题同构；恢复 `false_gap_count` 只观测。
- **B-ADV-04（FD-1 理由门）** 攻击：`commit_reason="因为"` → 开 `verified` 票 → A11 → 记 `unaided`。缺口：字段类型 `str/null`、writer 为 judge_gateway、无判据，C1 又不允许 LLM 判理由，导致该门在结构上不可执行。修复：猜型理由改为**选项集**（`reason_option_id`）或迁移通过；票据按 `(dp_id, form)` 发，`evidence_kind` 进 T14/T20 判定。
- **B-ADV-05（FD-1 失败出口）** 攻击：T2' 迁移 fail，T20 不匹配，S9 无其他规则 → 无卡可发 → T22。缺口：FD-1 的失败分支没有转移行。修复：新增 T20b `S9→S2 | 任一闸 fail → level=1、guess_flag=true、no_score`，同 DP 的 S9 ≤2 次。
- **B-ADV-06（FD-4 形式族）** 攻击：A03 每回合换形，两计数器停在 1；或 intake 产出全 `point` 的 DP 链。缺口：select/tap/construct-family 三个集合无枚举；`evidence_gap` 不在 R2.1；`constructive_turns` 累加口径未定。修复：新增 `FORM_FAMILY` 表与 `audit.evidence_gap`，规定只有收到 construct-family 才清零 `select_streak`；intake 校验 DP 计划至少含 1 个 `expression/order/explanation`。
- **B-ADV-07（FD-5 重入）** 攻击：快速通道迁移 fail → T15 → S2 → T13 再入 S7。缺口：`fastpath.state=failed` 无读者，T13/T02 不校验；T13 读 `p_known[dp]` 而 `p_known` 以 `kp_code` 为键，字面实现恒缺字段 → T13 永不执行。修复：T02/T13 加 `fastpath.state≠failed`；键改为 `p_prior[dp]`/`p_known[target_kp]`；`fastpath_fallbacks≥1` 时禁 S7。

## 4. MAJOR / MINOR

**MAJOR**：M-01 `post_bridge_attempts`/`stall_epoch` 三处出现零处生效（R2.4.5 写 `stall_epoch+1`，R2.1 无此字段）。M-02 T05 阻断条件"租约未过期"语义反转；A07 用未定义 `turn_now`。M-03 规则读未定义字段：`return_ticket`、`gap_candidate`、`material_available`/`verify_template_exists`（T06）、`form_mismatch`/`unlearned`；R2.0-5 引用的 "R2.9 G-ATTR" 不存在。M-04 RL-2 未映射状态："发验证"未指定 S9，实现可在 S2 内自签发 selfex，绕开 T20 的迁移。M-05 `dp_cap==1` 与 `len(dp_plan)` 无一致性校验，T02 不读计划长度，多 DP 题可整题走快速通道。M-06 T16 可在租约活动期抢占，`return_frame` 残留使 T08 的 `origin_dp==current_dp` 永不匹配。M-07 `transfer_pass` 在 fastpath 与 `prerequisite.verify` 两组同名。M-08 `self_report.matched` 由 judge_gateway 产出，直接构成 S=1 并进 T05，无置信度门。M-09 `loop_guard.*` 三子字段无写者/读者。

**MINOR**：m-01 T19 与 A12 无优先级（动作表无 P）；m-02 A12 前置引用 "R2.6.5"，票据策略实为 R2.6.4；m-03 `attribution.kind` 前缀省略；m-04 T06/T06b 与 A05 共用 `attribution`，无法区分系统改判与学生自述；m-05 `dp_attempt_no` 在 S3–S5 是否递增未定，影响 strict；m-06 `fragile_flag` 有 writer 无判定来源。

## 5. 最容易被"规则存在但不可执行"欺骗的一条

`claim_ticket` 体系（A12+T19+S9+T20+RL-2）。五个规则、两个专属状态、一个 append-only 账本，"advance 是票据函数"读起来是 FD-1 最硬的答案；实际开票条件是 `commit_reason≠null`，一个字符串即可穿透，而真正的失败出口没有转移行。**规则越像机制，越没人追问它读的字段有没有判据。** 次席是 `post_bridge_attempts`：字段表、散文、T08 前置三处都在，唯一起作用的地方是不存在的那一处。
