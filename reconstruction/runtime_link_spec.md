# R2 · 引导式解题运行时链路规格（rls-1.2）

> 状态：R2 修订版（R3 审核后）。日期：2026-10-28。
> 上游：`constitution.md`（冻结）、`reconciliation_matrix.md`（R0）、`fusion_architecture.md`（R1）、`reviews/review_1_constitution.md`、`review_2_teaching.md`、`review_3_adversarial.md`。
> 本版修复 R3 的 20 条 BLOCKING；修复映射见 §R2.12。标记：`DESIGN_HYPOTHESIS`／`UNGROUNDED_DECISION`／`FASTPATH_UNVERIFIED`。

---

## R2.0 运行时总不变量

1. **确定性编排**：`δ(state, signal) → RuleResult{action, patches[]}` 是纯函数；同输入同输出；不调用 LLM。LLM 只出现在 `renderer` 与语义标签提取；不得输出 action/form/state/mastery。
2. **原子补丁提交**：规则产出 `FieldPatch{role, path, value}` 列表；`commit` 逐 patch 校验 `WRITER_MAP`，作为**一个原子事务**应用；任一 patch 越权则整回合回滚。`state_version` 每个 RuleResult 只 +1。
3. **单一写入者**：每个字段在 `WRITER_MAP`（R2.3.1）中有唯一 writer 角色；规则必须声明 `writes`，且每个 patch 带 role。
4. **推进需票据**：`advance` 的必要条件是当前 DP 存在 `verified=true` 的 `claim_ticket`；`correct` 只是票据候选证据（C3）。
5. **LLM 判分不推进**：`verdict_source=llm` 的回合一律 `no_score`；不得开票、推进、更新掌握、进入 S9；只能作 `pending_evidence` 或触发澄清。
6. **绕行需归因**：进入 `PREREQ_PROBE` 前必须有 `prerequisite.attribution.kind=prerequisite`；无归因 → 先发归因探测（A05），不得直接追溯（C3/C5）。
7. **泄题隔离**：`reveal_flag=true` 后，该 DP 不再接受任何掌握证据；`evidence_tainted=true` 的后置 DP 不更新掌握（C8）。
8. **缺失字段即拒动**：规则读取的字段缺失时，不执行该规则；写 `audit.ungrounded_decisions`，回落到最保守动作（不发卡、不推进、不改掌握）。禁止用默认值把"没有证据"读成"证据为零"。
9. **可回放**：`audit.signal_log` 保存每回合原始信号与判分输出；`transition_log` 保存规则、输入原值、补丁、writer、spec/kg 版本；可由 `(initial_state, signal_log)` 重放。

---

## R2.1 状态对象定义

根对象 `LinkState`（JSON 可序列化）。标记 `[A]` 的字段为审计/展示用（有 reader=audit/settler），不得作为教学转移的唯一判据。

### R2.1.1 题目组 `problem`

writer：intake（身份/计划/迁移规格）、diagnoser（`dp_cap`）、orchestrator（`current_dp_id/dp_status`）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `problem_id` / `problem_hash` | str | 题目标识与内容哈希 |
| `source` | enum `textbook/upload/manual` | 题源；`upload` 需学生确认 |
| `solve_state` | enum `pending/ready/failed` | 标准解骨架状态 |
| `placement_required` | bool | 冷启动是否需要 1 次 placement |
| `difficulty_prior` | float 0–1 | 难度先验；缺失时 0.5 + `UNGROUNDED_DECISION` |
| `dp_plan` | list[DpSpec] | 决策点列表；长度 ≤ `dp_cap` |
| `dp_cap` | int 1/3/4 | 决策点上限（R2.5.1 精确取值） |
| `current_dp_id` | str | 当前 DP |
| `open_dp_count` | int | 仍为 open 的 DP 数；T13 读取 |
| `dp_status` | dict[dp_id → `open/passed/failed/closed_revealed`] | DP 状态 |
| `transfer_spec` | dict[dp_id → TransferSpec] | 每题/每 DP 的平行迁移题规格；缺失则该 DP 不得记无辅助 |

`DpSpec`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `dp_id` | str | 唯一 |
| `subgoal` | str | 单一子目标 |
| `target_kp` | str | 对应 KC |
| `criterion_kind` | enum `point/interval_set/expression/order/explanation/model_choice` | 判据类型 |
| `criterion_spec` | dict | 真值 + 等价类 + 容差（R2.7） |
| `expected_form` | enum | 建议形式，不硬绑定 |
| `error_space` | list[str] | 可能的 misconception id |
| `t2_cap` | int 0/1 | 该 DP 的 T2 上限 |
| `reveals_downstream` | bool | 该 DP 的 L4 是否泄露后续 |
| `merge_group` | str | 确定性合并组（同 KC/纯计算并入上游） |

`TransferSpec`：`{item_id, criterion_id, structure_tag, surface_tag, surface_change_type, verified_by}`。`surface_change_type ∈ {number_only, context, representation, inverse, parameter}`；`verified_by ∈ {curriculum, expert}`，必须由题库静态标注，**intake 不得自填**。`item_id≠problem_id`；`criterion_id` 必须不同；`structure_tag` 相同、`surface_tag` 不同。缺失/`number_only`/`verified_by` 非 expert/curriculum → `transfer_pass=false`，`audit.transfer_unverified=true`，`audit.evidence_gap_by_dp[dp]=true`，该 DP 不记无辅助。

### R2.1.2 认知组 `cognitive`

writer：diagnoser（`p_prior/prereq_risk`）、judge_gateway（`placement_verdict`）、mastery_updater（`p_known/ci/evidence_n`）、evidence_ledger（`misconception_*/guess_flag`）、orchestrator（`evidence_tainted`）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `p_prior` | dict[dp_id → float] | DP 先验 |
| `prereq_risk` | bool | 开局前置风险（仅 audit/T03 辅助，不单独触发） |
| `placement_verdict` | enum `none/correct/wrong` | 冷启动 placement |
| `p_known` | dict[kp_code → float] | KC 掌握概率 |
| `p_known_ci_hi` | dict[kp_code → float] | 后验上界；仅审计/展示，不作硬门 |
| `evidence_n` | dict[kp_code → int] | 独立证据条数 |
| `fragile_flag` | bool | 慢而对/不稳定，禁快速通道 |
| `guess_flag` | bool | 猜对嫌疑；S9 失败或极短作答置位 |
| `misconception_hits` | dict[mis_id → int] | 命中次数 |
| `misconception_hypotheses` | list[{mis_id, count, sources}] | <2 条证据不得写错题本 |
| `evidence_tainted` | dict[dp_id → bool] | L4 污染后置 DP |

### R2.1.3 支架组 `scaffold`

writer：scaffolder（层/提示/形式健康）、counter（计数）、form_router（当前形式）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `level` / `turn_level` | int 0–4 | 当前/本轮卡发出时的支架层 |
| `hint_ledger` | list[{turn_id, level, before_attempt}] | 提示历史 |
| `hint_count_total` `[A]` | int | 总提示数 |
| `dp_hint_count` | int | 当前 DP 提示数（strict 用） |
| `invalid_streak` | int | 连续无效（wrong/partial/skipped） |
| `valid_fail_streak` | int | 连续有效尝试失败；有效尝试＝结构化载荷且非 skip/noop/judge_failed |
| `valid_attempt_count` | int | 当前 DP 有效尝试总数（C8 门控） |
| `same_wrong_signature_streak` | int | 连续相同错误签名次数（V1 替代证据） |
| `independent_streak` | int | 连续无提示正确次数（A04 撤架） |
| `hint_this_turn` | bool | 本回合是否发过提示（T19 用） |
| `dp_rounds` `[A]` | int | 当前 DP 回合数 |
| `dp_attempt_no` | int | 当前 DP 提交序号（skip/help 不计） |
| `reveal_flag` | bool | 当前 DP 已 L4 |
| `l4_postcheck` | str/null | L4 后收尾检查记录 |
| `form_current` | str | 当前 form |
| `form_failure_count` | dict[dp_id → int] | 形式故障次数 |
| `form_fail_streak` | int | 连续形式故障；只用于换形式 |
| `cx_result` | enum `none/pass/same_wrong/diff_wrong` | 跨形式复测 |
| `select_streak` | int | 连续 select/tap 回合；只在 construct 回合清零 |
| `tap_turns` | int | 连续 tap 回合 |
| `constructive_turns` | int | 当前 DP 的 construct 回合数 |
| `last_verdict` `[A]` | enum | 上一回合判定 |

### R2.1.4 前置补位组 `prerequisite`

writer：prereq（除 `verify`）、verifier（`verify`）、counter（`post_bridge_attempts` 计数）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `active` | bool | 是否处于补位 |
| `attribution` | {kind, source, evidence_turn} | `kind ∈ prerequisite/current_step/format/fatigue/unknown`；`source ∈ system/student/placement` |
| `gap_signal` | {I,K,S,P,n,vetoed_by} | 三源融合；P=根因探针已证实（0/1） |
| `gap_kp` | str | 选中缺口（depth=0 可为当前 DP 的 `target_kp`） |
| `repair_kind` | enum `prerequisite/same_kc_representation` | 深度 0 的同 KC 换表征 |
| `gap_edge_type` | enum `conceptual/procedural/curricular/unknown` | `curricular` 一律不补位 |
| `depth` | int 0–2 | 回溯深度 |
| `fill_attempt` | int | 同缺口补位次数（≤2） |
| `blocked_kps` | set[str] | 本会话禁回溯 |
| `excluded_kps` | set[str] | 已排除候选（C-d 就绪用） |
| `material_available` | bool | 教材片段可教 |
| `verify_template_exists` | bool | 可判定验证物料 |
| `teach_done` | bool | 微课完成（A06b 写） |
| `check_spec` | dict/null | 补位检验题的真值规格；T07 读取 |
| `check_form` | enum | 补位检验形式；T2 一律 fail-closed |
| `origin_dp_detour_count` | dict[dp_id → int] | 同一原 DP 的补位次数；T05 上限 2 |
| `verify` | {check_pass, transfer_pass, reentry_pass, failed_gates, check_attempt_no, transfer_attempt_no, reentry_attempt_no, verify_pass} | 三闸结果；attempt_no 为**该闸**的首次/第 n 次 |
| `return_frame` | list[{origin_dp_id, origin_step_no, anchor_text, level, subgoal_spec}] | LIFO 栈，深度≤2 |
| `return_mode` | enum `none/clean/scaffolded` | clean=三闸；scaffolded=check∧transfer 但 reentry 未过 |
| `detour_lease` | {entry_turn, expires_turn, origin_dp, status} | `status ∈ {none,probing,filling,verifying,passed,failed,expired,blocked,aborted}`；初始 `none`；T05 创建 `expires=entry+8` |
| `reentry_count` | dict[kp_code → int] | 同 KC 补位次数（passed 也 +1） |
| `post_bridge_attempts` | int | 返回后原 DP 的独立尝试数 |
| `input_cost` | {chars, taps, turns} | 补位输入成本 |
| `prereq_unclosed` | bool | 补位未闭环标记 |
| `form_mismatch` / `unlearned` | bool | CX 判别结果 |

### R2.1.5 快速通道组 `fastpath`

writer：diagnoser（`eligible`）、fastlane_ctl（其余）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `eligible` | bool | 是否满足条件 |
| `state` | enum `none/eligible/confirming/passed/failed` | 状态 |
| `armed` | bool | 已进入且票据未结（RL-4） |
| `confirm_verdict` | enum `pass/fail/none` | 确认结果 |
| `reason_correct` | bool | 理由选项正确 |
| `transfer_pass` | bool | 迁移结果 |
| `skipped` | list[str] | 只允许 `reading_act2/planning` |
| `fallback_count` | int | 失败回退次数 |
| `audit` | dict | 判定输入、确认题、迁移题、结果、`FASTPATH_UNVERIFIED` |

### R2.1.6 福利组 `welfare`

writer：counter（计数）、judge_gateway（`self_report`）、welfare_ctl（其余）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `affect_neg_hits` / `skip_count` / `frustration_score` | int | 5 轮窗；计分见 R2.2.1 |
| `dwell_ratio` | float | 本轮耗时/基线中位；默认只审计 |
| `baseline_calibrated` | bool | false 时 dwell 不计挫折分 |
| `self_report` | {matched, kp_anchor, text_hash} | 学生自述；regex `HELP_REQUEST_RE`，确定性 |
| `exit_signal` / `exit_confirm` / `exit_offer` | bool | 退出/确认/出口提议 |
| `explicit_giveup` / `giveup_confirm` | bool | 显式放弃/自动 L4 确认 |
| `downgrade_state` | enum `none/active/passed/failed` | 降档状态 |
| `variant_id` | str | 降档变式 ID |

### R2.1.7 策略参数 `strategy_params`

writer：profile_adapter。每个参数必须被至少一条规则读取（C10）。

| 参数 | 范围 | 读取规则 |
|---|---|---|
| `guidance_granularity` | 0–1 | diagnoser 的 `dp_cap`/DP 合并（≥0.7 合并同 `merge_group`；≤0.3 不合并） |
| `representation_weight` | dict[form_family → 0–1] | form_router P5 等价位次排序 |
| `hint_withdraw_threshold` | 1–3 | A04 撤架 |
| `prereq_depth` | 1–2 | C-a 深度上限 |
| `frustration_threshold` | 2–4 | T16 |
| `accessibility_mode` | `pointer/keyboard_only` | form_router P0 |

### R2.1.8 输入预算 `input_budget`

writer：form_router。

| 字段 | 说明 |
|---|---|
| `t0_turns/t1_turns/t2_turns` | 会话级回合计数 |
| `t2_dp_used` | 每 DP 的 T2 用量 |
| `session_t2_ratio` | `t2_turns / max(1,t0_turns+t1_turns+t2_turns)`；RL-10 读取 |
| `target` | `{t0≥0.55,t1≈0.30,t2≤0.15}`；RL-10 读取 |

### R2.1.9 形式信号 `form`

writer：judge_gateway。字段：`turn_id/dp_id/criterion_id/form/form_family/tax_tier/icap_claim/verdict/verdict_source/form_failure/spent_ms/edit_count/switch_count/trial_count/moved/reason_option_id/reason_correct/student_ack/wrong_value_signature/misconception_id/leak_check`。

- `verdict ∈ {correct,partial,wrong,skipped,no_score,clarification,judge_failed}`；`verdict_source ∈ {deterministic,llm,none}`。
- `reason_option_id`：主动型/猜型形式的理由选项；`reason_correct` 必须由确定性选项表判定。**自由文本不构成理由**。
- `student_ack`：教学卡/说明卡的"继续"确认；不产学习证据。
- `leak_check ∈ {pass,leak,none}`。

### R2.1.10 证据 `evidence`

writer：evidence_ledger（票据/审计）、mastery_updater（掌握）。

| 字段 | 说明 |
|---|---|
| `claim_tickets` | list[{ticket_id, dp_id, kp_code, kind, evidence_kind, surface_change_type, verified, consumed, tainted, reason_correct, turn_id}]；唯一 writer=evidence_ledger |
| `self_solve_audit` | {selfex_pass, transfer_pass, fail_count, verdict}；唯一 writer=evidence_ledger |
| `mastery_ledger` | **dict[kp_code → {unaided_pass, aided_pass, post_reveal, independent_after_support}]**；唯一 writer=mastery_updater |
| `kp_flags` | dict[kp_code → {detoured, downgraded, revealed, transfer_failed}]；writer=mastery_updater（由 prereq/welfare 的只读状态结算） |
| `mastery_write_log` | list[{kp, before, after, source, hint_level, attempt_no, independent_evidence_n, tainted, fast_path, state_version}] |
| `pending_evidence` | list[{evidence_id, dp_id, kind, usable_after}] |
| `transfer_pass_by_dp` | dict[dp_id → bool] | 普通 DP 的迁移结果；T19/A12/T21 读取；初值 `{}`，缺 key=false |

### R2.1.11 审计 `audit`

writer：orchestrator（版本/日志/信号/循环/污染）、counter（fault/noop）、settler（exit/backlog）。

| 字段 | 说明 |
|---|---|
| `state_version` | 每 RuleResult +1 |
| `turn_index` | 会话回合序号 |
| `idle_rounds` | 连续无交互回合；T22 用 |
| `session_timeout` | bool | 会话超时；T22 用 |
| `evidence_gap_by_dp` | dict[dp_id → bool] | 物料/判定不可得；初值 `{}`，缺 key=false；strict/T21 读取 |
| `signal_log` | list[{turn_id, raw_digest, payload, judge_output, form, verdict, verdict_source}] |
| `transition_log` | list[TransitionEvent]（R2.9） |
| `rule_log` | list[{rule_id, inputs(原值), matched, action, patches}] |
| `loop_guard` | {state_repeat, detour_reentries, l4_returns, fastpath_fallbacks} |
| `judge_fault_count` / `noop_streak` | int |
| `exit_reason` | `completed/giveup/safe_exit/timeout/downgrade_failed/prereq_expired` |
| `backlog_debt` | int |
| `false_gap_count` | int；误诊观测 |
| `leak_events` | list[{turn_id, source, action}] |
| `replan_count` | int；≤1 |
| `choice_serial_risk` | bool | DP 计划缺少 construct 机会 |
| `exposure_only` | bool | 某 DP 无 construct 回合，只记 exposure |
| `transfer_unverified` | bool | TransferSpec 缺 `verified_by` 或结构标签 |
| `ungrounded_decisions` | list[str] |

---

## R2.2 转移与动作

### R2.2.1 优先级、tie-break 与挫折计分

数值优先级：`P0=0 安全`、`P1=10 完整性`、`P2=20 红线/空转`、`P3=30 福利`、`P4=40 返回`、`P5=50 快速`、`P6=60 追溯`、`P7=70 策略`。同一回合只执行最高优先级的一条；同优先级按 `GUARD < TRANSITION < ACTION`，再按表序。未执行规则写 `pending_block`，次回合重新求值。

**挫折计分**（5 轮窗，T16 读取）：`affect_neg_hits +1/次`；`skip_count +1/次`；`invalid_streak≥3 → +2`；`dwell_ratio≥2.5 → +1` 仅在 `baseline_calibrated=true`（默认 false，`UNGROUNDED_DECISION`）。阈值=`strategy_params.frustration_threshold`。`FORM_BASE_MS[form]` 为分形式基线常量（默认 20s；未校准，标 `UNGROUNDED_DECISION`）。

### R2.2.2 状态转移

| ID | 转移 | 触发（字段+阈值） | 确定性前置 | 阻断 | 优先级 | 类型 |
|---|---|---|---|---|---|---|
| T01 | S0→S1 | `problem.dp_plan≠[] ∧ solve_state=ready` | `1≤len(dp_plan)≤6`；每 DP 有 `criterion_spec` | 解析失败/歧义 | P7 | 自动 |
| A00 | S1 计划收敛 | 进入 S1 | diagnoser 算 `p_prior/dp_cap`；intake 按 `guidance_granularity` 合并同 `merge_group`，裁剪到 `len(dp_plan)≤dp_cap`；至少保留 1 个 construct 机会 | 合并后仍无 construct 机会 → `choice_serial_risk` + 补一个 | P7 | 自动 |
| T02 | S1→S7 | `fastpath.eligible ∧ len(dp_plan)==1 ∧ dp_cap==1 ∧ p_prior[dp]≥0.85 ∧ difficulty_prior≥0.85 ∧ ¬fragile ∧ ¬guess ∧ fastpath.state==none ∧ loop_guard.fastpath_fallbacks==0` | 确认题（sequence+reason）与迁移 `TransferSpec` 可判定；`skipped⊆{reading_act2,planning}` | `solve_state=failed`；已有失败回退；`fastpath.armed=true` 未结 | P5 | 自动 |
| T03 | S1→S3 | `placement_required ∧ placement_verdict=wrong ∧ attribution.kind=prerequisite ∧ attribution.source=placement ∧ gap_signal.n≥1` | placement 已完成；有可教候选 | 非 placement；无归因；`n<1` | P6 | 自动 |
| T04 | S1→S2 | 其余且 `dp_plan≠[]` | — | — | P7 | 自动 |
| T05 | S2→S3 | `invalid_streak≥2 ∧ attribution.kind=prerequisite ∧ gap_signal.n≥1 ∧ gap_kp≠null` | 归因已完成（A05）；候选满足 R2.4.2；`detour_lease.status∈{none,expired,passed,failed}`；`origin_dp_detour_count[current]<2`；执行 `DETOUR_OPEN` | `reveal_flag`；`depth>prereq_depth`；`reentry_count[gap_kp]≥2`；`return_mode∈{clean,scaffolded} ∧ post_bridge_attempts<1`；`gap_edge_type∈{curricular,unknown}` | P6 | 自动 |
| T06 | S3→S4 | 缺口探针 `verdict=wrong` ∧ `gap_signal.n≥2` ∧ `material_available ∧ verify_template_exists` | 探针 T0/T1、确定性判分；未泄题；`check_form≠T2`；探针证实置 `P=1` 后 `n=I+K+S+P` | `n<2`（先 probe 升级）；物料缺失 → T06b | P6 | 自动 |
| T06b | S3→S2 | 探针 `correct`（根因证伪）或物料缺失 | 证伪：`attribution.kind=current_step`，`level=min(3,level+1)`；物料缺失：`prereq_unclosed=true`，回 S2 升层 | — | P6 | 自动 |
| T07 | S4→S5 | `teach_done ∧ fill_attempt≤2 ∧ prerequisite.check_spec≠null` | 补位只含 `gap_kp`，不含原题结论；`check_form` 非 T2 | 泄题检查命中 → T10；T2 → fail-closed | P6 | 自动 |
| T08 | S5→S2 | `verify.check_pass ∧ verify.transfer_pass ∧ verify.reentry_pass ∧ return_frame[-1].origin_dp_id==current_dp_id` | 执行 `RETURN_CLEAN`；三闸各有 `evidence_ledger` 记录；`return_mode=clean`；`return_frame` 匹配；`post_bridge_attempts` 清零 | 任一 false（见 T08b/T10） | P4 | 自动 |
| T08b | S5→S2 | `verify.check_pass ∧ verify.transfer_pass ∧ ¬verify.reentry_pass` | 执行 `RETURN_SCAFFOLDED`：`level=origin_level+1`；`prereq_unclosed=true`；**不给答案**；该 DP 的 mastery 不记无辅助；表序在 T10 前 | 无 check/transfer；`reentry_attempt_no≥2` → T10 | P3 | 自动 |
| T09 | S5→S4 | `¬check_pass ∧ verify.failed_gates<2 ∧ fill_attempt<2` | 换形式（CX）或换讲解表征；同形不连发；租约未到期 | 同 gap blocked；租约到期 → T10b | P6 | 自动 |
| T10 | S5→S8 | `verify.failed_gates≥2 ∨ (¬verify.transfer_pass ∧ 已换形式两次) ∨ reentry 二次未过` | 执行 `DOWNGRADE_SET`（选择变式并写 `variant_id`）；无候选 → T10b | — | P3 | 自动 |
| T10b | S3/S4/S5→S8（无变式→S10） | 租约到期 ∨ 无变式可降档 | 执行 `DETOUR_EXPIRE`（同一 RuleResult 内完成）：`detour_lease.status=expired/aborted`、`prereq_unclosed=true`、`backlog_debt+1`、`active=false`、`return_frame=[]`；有变式→`downgrade_state=active`、`variant_id`、`kp_flags.downgraded=true`、`state=DOWNGRADE`；无变式→`state=SETTLE`、`exit_reason=prereq_expired`；**不回 S2** | — | P3 | 自动 |
| T11 | S2→S6 | `explicit_giveup=true` ∨（`valid_fail_streak≥2 ∧ level==3 ∧ giveup_confirm=true`） | 显式放弃无需尝试；自动 L4 必须有 ≥2 次**有效尝试**失败；`valid_attempt_count≥1` | `reveal_flag`；无有效尝试且非放弃（RL-8） | P2 | 自动/需确认 |
| T12a | S6→S10 | `reveal_flag=true ∧ (dp.reveals_downstream ∨ exit_confirm)` | `l4_postcheck` 已记录；不再接受该 DP 证据 | — | P2 | 自动 |
| T12b | S6→S2 | `reveal_flag=true ∧ ¬dp.reveals_downstream ∧ ¬exit_confirm` | `L4_NEXT`：`reveal_flag=false`、`l4_postcheck=null`、`level=0`；`current_dp_id=next_open_dp`；后置 DP `evidence_tainted=true`；禁止对原 DP 发 L0 | 原 DP 未关闭（A08 应先置 `closed_revealed`） | P2 | 自动 |
| T13 | S2→S7 | `open_dp_count==1 ∧ p_prior[dp]≥0.85 ∧ invalid_streak==0 ∧ dp_hint_count==0 ∧ ¬reveal ∧ ¬fragile ∧ fastpath.state==none ∧ loop_guard.fastpath_fallbacks==0` | 同 T02 的确认/迁移物料；`FASTPATH_ARM` | 本轮有 hint；快速通道已失败 | P5 | 自动 |
| T14 | S7→S10 | `confirm_verdict=pass ∧ reason_correct ∧ fastpath.transfer_pass` | 确认=排序+理由选项；迁移 `TransferSpec` 非 number_only；执行 `ADVANCE`（`kind=fastpath_verified`，不要求预先存在票据） | 任一未过 | P5 | 自动 |
| T15 | S7→S2 | `confirm_verdict=fail ∨ ¬reason_correct ∨ ¬fastpath.transfer_pass` | `FASTPATH_FAIL`：`state=failed`、`armed=false`、`fallback_count+1`、`evidence_tainted[current]=true`、`level=0`；不记掌握；`replan` 允许一次 | — | P5 | 自动 |
| T16 | any→S8 | `frustration_score≥threshold ∨ invalid_streak≥3` | 不在 S8/S10/S11；若在补位，先 `detour_lease.status=aborted`、清 `return_frame`、`active=false`；执行 `DOWNGRADE_SET`（选择变式并写 `variant_id`）；无候选 → T18/T10b | 已在降档 | P3 | 自动 |
| T17 | S8→S2 | 变式 `verdict=correct ∧ reentry_pass` | 执行 `DOWNGRADE_RETURN`：变式学分记 `aided`；`level=1`；`invalid_streak=0`；frame 消费；`downgrade_state=passed` | 变式连败 2 次 → T18；无 reentry → T18 | P3 | 自动 |
| T18 | S8→S10 | 变式连败 2 次或无变式/无 reentry | `exit_reason=downgrade_failed`；只结算已有证据 | — | P3 | 自动 |
| T19 | S2→S9 | `verdict=correct ∧ verdict_source=deterministic ∧ turn_level==0 ∧ ¬reveal ∧ dp_status≠passed ∧`（`form∈ACTIVE_ONLY_FORMS ∧ (reason_correct=false ∨ (form∈GUESS_FORMS ∧ evidence.transfer_pass_by_dp[dp]=false))` ∨（`dp_hint_count>0 ∧ hint_this_turn=false`）） | 当前 DP 未通过；主动型无正确理由/猜型无迁移，或撤架后首次独立正确 | construct 且无先前提示 → A12/A11；active 且理由+（猜型迁移）双过 → A12 verified | P4 | 自动 |
| T20 | S9→S2 | `self_solve_audit.selfex_pass ∧ self_solve_audit.transfer_pass` | 双过 → 撤架、`level=0`、A12 开 `verified` 票；失败 → T20b | 物料缺失 → `evidence_gap_by_dp[dp]` | P4 | 自动 |
| T20b | S9→S2 | `¬self_solve_audit.selfex_pass ∨ ¬self_solve_audit.transfer_pass` | `level=1`；`guess_flag=true`；`fail_count+1`；不扣掌握；A12 开 `aided` 票（可推进，**不记无辅助**，见 R2.6.4 例外）；同一 DP 的 S9 ≤2 次 | fail_count≥2 → `guess_flag` 保持、直接 aided | P4 | 自动 |
| T21 | S2/S9→S10 | 所有 DP ∈ {passed, closed_revealed} ∨ `exit_reason∈{downgrade_failed,giveup,safe_exit,prereq_expired}` | 结算前发平行迁移（A09）；迁移通过且该 KC `reentry_count==0 ∧ kp_flags[kp] 全 false ∧ ¬evidence_gap_by_dp[dp] ∧ 票据 kind∈{independent,verified,fastpath_verified}` 才记无辅助；否则 aided/post_reveal | 迁移未判定 | P7 | 自动 |
| T22 | any→S11 | `welfare.exit_signal ∨ audit.idle_rounds≥2 ∨ session_timeout` | 持久化恢复点；`exit_reason=safe_exit/timeout` | — | P0 | 自动 |

### R2.2.3 状态内动作

| ID | 动作 | 触发 | 前置 | 写入（role:path） |
|---|---|---|---|---|
| A01 | 发 L0 提问 | S2，无更高优先级规则 | form_router 选 form；`level=0` | form_router:form_current；scaffolder:turn_level=0；counter:dp_rounds+1 |
| A02 | 升支架 | `invalid_streak≥1 ∧ level<3` | 非形式故障；非 CX pass | scaffolder:level,hint_ledger,turn_level；counter:dp_hint_count+1,hint_this_turn=true |
| A03 | 换形式（CX） | `form_failure_count≥1 ∧ cx_result==none` | 同 criterion 有等价形式；**只改 check 候选，不返回** | form_router:form_current；scaffolder:cx_result |
| A04 | 撤架 | `level>0 ∧ independent_streak≥hint_withdraw_threshold` | 非 S9 审计；非 reveal | scaffolder:level=max(0,level-1),turn_level=level；counter:independent_streak=0 |
| A05 | 归因探测 | 请求 detour 但 `attribution` 为空 | 选项：前置/本步/格式/疲劳/看错 | prereq:attribution；judge_gateway:form.* |
| A06 | 补位换形式 | `verify.failed_gates==1 ∧ 未用过 FORM_EQUIV` | 同判据等价形式 | prereq:check_form,fill_attempt；form_router:form_current |
| A06b | 补位讲解完成 | S4 ∧ `form.form=teach_card ∧ form.student_ack=true` | `teach_done=true`；生成 `check_spec/check_form` | `TEACH_DONE` |
| A07 | 补位到期 | `turn_index>lease.expires_turn` | — | 路由到 T10b（S10），不回 S2 |
| A08 | 泄题后封锁 | 进入 S6（T11 后） | 当前 DP | `L4_CLOSE`：scaffolder:reveal_flag=true,l4_postcheck,level=4；orchestrator:dp_status=closed_revealed,open_dp_count-1；mastery_updater:kp_flags.revealed=true |
| A09 | 结算迁移 | S10 | `TransferSpec` 非 number_only | evidence_ledger:claim_tickets；mastery_updater:mastery_* |
| A10 | 渲染失败重试 | renderer 异常 | 重试≤2 | 无状态；失败发静态安全卡 |
| A11a | DP 通过结算 | `claim_ticket.verified=true` | 票据 `consumed=false`；DP 未 reveal | orchestrator:dp_status=passed；evidence_ledger:claim_tickets[].consumed=true |
| A11 | 推进到下一 DP | `dp_status[current]=passed` | 有下一 open DP；否则 T21 | orchestrator:current_dp_id；counter 计数归零；scaffolder:level=0 |
| A12 | ADVANCE 复合规则 | `verdict=correct ∧ verdict_source=deterministic` | 票据策略（R2.6.4）；票据 `dp_id=current ∧ kp_code=target_kp ∧ verified=true ∧ consumed=false`；`kind` 决定 unaided/aided；猜型无迁移→aided；`evidence_gap_by_dp[dp]/tainted` 时不开独立票；`ADVANCE` 原子执行 | 见 R2.2.5 `ADVANCE` |
| A13 | 猜型答对无理由 | `verdict=correct ∧ form∈GUESS_FORMS ∧ reason_correct=false` | 非 fastpath；非 tainted | 路由 T19；无票据 |
| A14 | 发 S9 审计卡 | 进入 S9 | 一张 selfex（理由）+ 一道同结构迁移 | `S9_ISSUE`；form_router:form_current；counter:dp_rounds+1 |
| A14b | 记录 S9 审计 | selfex/迁移结果均 deterministic | — | `S9_AUDIT`；evidence_ledger:self_solve_audit |
| A15 | 记录迁移结果 | A09/T14/T17 | — | evidence_ledger:claim_tickets；fastlane_ctl:transfer_pass |
| A16 | 返回后独立尝试 | 返回原 DP 后的每次提交 | `return_mode∈{clean,scaffolded}` | counter:post_bridge_attempts+1 |
| A17 | 快速通道失败重规划 | T15 且 `replan_count<1` 且标准解可重拆 | intake 重写 `dp_plan` 为 3 DP 标准路径；`replan_count+1`；重新 A00 | intake:dp_plan；orchestrator:audit.replan_count |
| A18 | 冷启动 placement | S1 且 `placement_required ∧ placement_verdict=none` | 1 道 T0/T1 前置探测；答错写 placement attribution；每会话 1 次 | judge_gateway:form.*,cognitive.placement_verdict；prereq:attribution |

### R2.2.5 复合规则与字段生产者（一次 RuleResult，多角色原子补丁）

以下复合规则解决"跨动作非原子"与"字段有名字无写者"；每条是一个 RuleResult，`patches` 列出所有写入。

| 规则 | 触发 | patches（role:path=value） | 读取者 |
|---|---|---|---|
| `ADVANCE` | `verdict=correct ∧ deterministic ∧`（constructive 形式 ∨ `reason_correct=true` ∨ 迁移通过 ∨ S9 完成） | evidence_ledger:`claim_tickets[ticket_id]`（`dp_id=current,kp=target_kp,verified=true,kind=independent/aided/verified/fastpath_verified,consumed=false`）；mastery_updater:`mastery_ledger[kp]`、`mastery_write_log[]`（若 `evidence_tainted` 或 `evidence_gap_by_dp[dp]` → 只写 tainted/aided，不写 unaided）；orchestrator:`dp_status[current]=passed`、`current_dp_id=next`（无 next → null、`state=SETTLE`）、`open_dp_count-1`；scaffolder:`level=0`、`turn_level=0`；counter:DP 级计数归零；evidence_ledger:该 `ticket_id` 的 `consumed=true`（不得通配） | T21/T14/A11 |
| `TURN_COUNTER` | 每次提交 | counter:`dp_attempt_no+1`、`valid_attempt_count+1`（若有效）、`invalid_streak±1`、`valid_fail_streak±1`、`same_wrong_signature_streak±1`、`independent_streak±1`、`hint_this_turn=false` | T05/T11/T19/A04/RL-8 |
| `DETOUR_OPEN` | T05 | prereq:`detour_lease={entry:turn_index,expires:turn_index+8,origin_dp:current,status:filling}`、`reentry_count[gap_kp]+1`、`origin_dp_detour_count[current]+1`、`return_frame.push({origin_dp_id,origin_step_no,anchor_text,level,subgoal_spec})`、`active=true`；mastery_updater:`kp_flags[target_kp].detoured=true` | T06/T08/RL-5/T21 |
| `RETURN_CLEAN` | T08 | 读取 `return_frame[-1].level` 后：verifier:`verify` 归零；prereq:`return_mode=clean`、`return_frame=[]`、`active=false`、`detour_lease.status=passed`；counter:`invalid_streak=0`、`valid_fail_streak=0`、`post_bridge_attempts=0`；scaffolder:`level=max(0,origin_level-1)`、`turn_level=level`；orchestrator:`state=STRATEGY` | 下一回合 |
| `RETURN_SCAFFOLDED` | T08b | 读取 `return_frame[-1].level` 后：verifier:`verify` 归零；prereq:`return_mode=scaffolded`、`prereq_unclosed=true`、`return_frame=[]`、`active=false`、`detour_lease.status=passed`；counter:`invalid_streak=0`、`post_bridge_attempts=0`；scaffolder:`level=origin_level+1`、`turn_level=level`；orchestrator:`state=STRATEGY` | 下一回合 |
| `DOWNGRADE_RETURN` | T17 | welfare_ctl:`downgrade_state=passed`；mastery_updater:`mastery_ledger[kp].aided_pass+1`；scaffolder:`level=1`、`turn_level=1`；counter:`invalid_streak=0`；prereq:`return_frame=[]`、`active=false`；orchestrator:`state=STRATEGY` | 下一回合 |
| `DETOUR_EXPIRE` | T10b/RL-5/A07 | prereq:`detour_lease.status=expired`、`active=false`、`return_frame=[]`、`prereq_unclosed=true`；settler:`backlog_debt+1`；有变式→welfare_ctl:`downgrade_state=active`、`variant_id=...`、mastery_updater:`kp_flags[kp].downgraded=true`、orchestrator:`state=DOWNGRADE`；无变式→orchestrator:`state=SETTLE`、settler:`exit_reason=prereq_expired` | 下一状态 |
| `TEACH_DONE` | A06b（补位讲解完成） | prereq:`teach_done=true`、`check_spec=...`、`check_form=...`、`fill_attempt+1` | T07 |
| `L4_CLOSE` | A08 | scaffolder:`reveal_flag=true`、`l4_postcheck="closed"`、`level=4`；orchestrator:`dp_status[current]=closed_revealed`、`open_dp_count-1`；mastery_updater:`kp_flags[target_kp].revealed=true` | T12a/T12b |
| `L4_NEXT` | T12b | scaffolder:`reveal_flag=false`、`l4_postcheck=null`、`level=0`、`turn_level=0`、`cx_result=none`；counter:`invalid_streak=0`、`valid_fail_streak=0`、`valid_attempt_count=0`、`same_wrong_signature_streak=0`、`dp_attempt_no=0`、`dp_hint_count=0`、`select_streak=0`、`tap_turns=0`、`constructive_turns=0`、`form_fail_streak=0`；orchestrator:`current_dp_id=next_open_dp`；prereq:`active=false`、`return_frame=[]` | 下一 DP |
| `S9_ISSUE` | T19 入 S9 | form_router:`form_current=selfex`（随后 `transfer`）；counter:`dp_rounds+1` | A14b |
| `S9_AUDIT` | S9 内 selfex/迁移结果均为 deterministic | evidence_ledger:`self_solve_audit={selfex_pass,transfer_pass,fail_count}`；`fail_count` 只增 | T20/T20b |
| `FASTPATH_ARM` | T02/T13 | fastlane_ctl:`armed=true`、`state=confirming`、`skipped={reading_act2,planning}` | RL-4/T14/T15 |
| `FASTPATH_FAIL` | T15 | fastlane_ctl:`state=failed`、`armed=false`、`fallback_count+1`；orchestrator:`loop_guard.fastpath_fallbacks+1`、`evidence_tainted[current]=true`；intake:可选 replan | T13/A12 |
| `DOWNGRADE_SET` | T10/T16 | welfare_ctl:`downgrade_state=active`、`variant_id=...`；mastery_updater:`kp_flags[target_kp].downgraded=true`；orchestrator:`state=DOWNGRADE` | T17/T18/T21 |
| `PLACEMENT` | A18 | judge_gateway:`form.*`、`cognitive.placement_verdict`；prereq:`attribution={kind:prerequisite,source:placement}`（仅答错） | T03 |
| `EVIDENCE_GAP` | RL-3/RL-0/迁移缺失/物料缺失 | orchestrator:`audit.evidence_gap_by_dp[dp]=true`；mastery_updater:该 KC 只记 aided/pending | A12/T21/strict |
| `FRAGILE_GUESS` | 正确但 `spent_ms>2×FORM_BASE_MS[form]` 或猜型极短作答；S9 失败 | evidence_ledger:`cognitive.fragile_flag=true`/`guess_flag=true` | T02/T13/T19 |
| `OUTPUT_LEAK` | RL-11 | orchestrator:`audit.leak_events+1`；renderer 重渲染；≥2 静态安全卡 | 输出 |

> 运行时约定：动作表中的 A11a/A11/A12 是 `ADVANCE` 的分解说明，**不得单独执行**；一次推进必须是一个 `ADVANCE` RuleResult。T14/T20/T20b 也以 `ADVANCE` 的 patches 完成票据+DP 状态+掌握+推进的原子写入。未在 R2.2.5 列出的转移为单组写入。

### R2.2.4 禁止的转移

| # | 禁止 | 理由 |
|---|---|---|
| F1 | S4→S2（绕过 S5） | C5 |
| F2 | S5→S2 且 `transfer_pass=false`（除 T08b 的 scaffolded 模式） | C5/C9；T08b 只回提问不给答案 |
| F3 | S6→S2 且 `current_dp_id` 仍为已泄题 DP | C8 |
| F4 | S2→S6 且 `valid_attempt_count==0` 且非显式放弃 | C8 |
| F5 | any→S10 无票据/证据（除 T10b/T18 的失败结算） | C3/C7 |
| F6 | S8 的正确计入原 DP `unaided` | C7 |
| F7 | S3 的 `depth>prereq_depth` 或 `gap_kp∈blocked_kps` | 循环归因 |
| F8 | S7→S10 未发确认/迁移 | C6 |
| F9 | `reveal_flag` 的 DP 再发 L0 | C8 |
| F10 | 读取未定义字段 | R2.0-8 |
| F11 | LLM 写 `state/form/verdict(确定性)/mastery` | C1/C2/C3 |
| F12 | 快速通道跳过确认或迁移 | C6 |
| F13 | `verdict_source=llm` 开票/推进/写掌握 | C1/C3/C7 |
| F14 | CX 通过直接返回原题 | C5；CX 只改 check 候选 |

---

## R2.3 代理接口契约

### R2.3.1 写入者白名单

| 角色 | 可写字段（路径前缀） |
|---|---|
| `intake` | `problem.problem_id/problem_hash/source/solve_state/placement_required/difficulty_prior/dp_plan/transfer_spec` |
| `profile_adapter` | `strategy_params.*` |
| `diagnoser` | `problem.dp_cap`、`cognitive.p_prior/prereq_risk`、`fastpath.eligible` |
| `judge_gateway` | `form.*`、`cognitive.placement_verdict`、`welfare.self_report` |
| `form_router` | `scaffold.form_current`、`input_budget.*` |
| `scaffolder` | `scaffold.level/turn_level/hint_ledger/hint_count_total/reveal_flag/l4_postcheck/form_failure_count/cx_result` |
| `counter` | `scaffold.invalid_streak/valid_fail_streak/valid_attempt_count/same_wrong_signature_streak/independent_streak/hint_this_turn/dp_rounds/dp_attempt_no/dp_hint_count/form_fail_streak/select_streak/tap_turns/constructive_turns/last_verdict`、`welfare.affect_neg_hits/skip_count/frustration_score/dwell_ratio/baseline_calibrated`、`prerequisite.post_bridge_attempts`、`audit.noop_streak/judge_fault_count` |
| `prereq` | `prerequisite.active/attribution/gap_signal/gap_kp/repair_kind/gap_edge_type/depth/fill_attempt/blocked_kps/excluded_kps/material_available/verify_template_exists/teach_done/check_spec/check_form/origin_dp_detour_count/return_frame/return_mode/detour_lease/reentry_count/input_cost/prereq_unclosed/form_mismatch/unlearned` |
| `verifier` | `prerequisite.verify.*` |
| `evidence_ledger` | `evidence.claim_tickets/self_solve_audit`、`cognitive.misconception_hits/misconception_hypotheses/fragile_flag/guess_flag` |
| `mastery_updater` | `cognitive.p_known/p_known_ci_hi/evidence_n`、`evidence.mastery_ledger/mastery_write_log/pending_evidence/kp_flags` |
| `fastlane_ctl` | `fastpath.state/armed/confirm_verdict/reason_correct/transfer_pass/skipped/fallback_count/audit` |
| `welfare_ctl` | `welfare.exit_signal/exit_confirm/exit_offer/explicit_giveup/giveup_confirm/downgrade_state/variant_id` |
| `orchestrator` | `state`、`audit.state_version/turn_index/idle_rounds/signal_log/transition_log/rule_log/loop_guard/leak_events/replan_count/choice_serial_risk/exposure_only/transfer_unverified/evidence_gap_by_dp/ungrounded_decisions`、`cognitive.evidence_tainted`、`problem.current_dp_id/dp_status/open_dp_count` |
| `settler` | `audit.exit_reason/backlog_debt/false_gap_count` |
| `renderer` | 无 |

> 路径匹配必须按字段边界，不做裸前缀匹配：`prerequisite.verify`（verifier 独占）与 `prerequisite.verify_template_exists`（prereq 独占）是两个字段。R4 原型曾因裸前缀把后者判成越权；这是规格必须写明的边界。

### R2.3.2 代理契约

| 代理 | 输入 | 输出 | 禁止 |
|---|---|---|---|
| `intake` | 题面/OCR/学生确认 | `problem`、`dp_plan`、`transfer_spec`；按 `dp_cap` 合并/裁剪 | 不判分、不选形式、不写掌握 |
| `profile_adapter` | 五层 learner profile | `strategy_params` | 不用于题目推荐 |
| `diagnoser` | `problem`、`p_known`、`strategy_params` | `dp_cap`、`p_prior`、`prereq_risk`、`fastpath.eligible` | 不输出动作；不选形式 |
| `judge_gateway` | payload、`criterion_spec` | `form`、`placement_verdict`、`self_report` | 确定性 form 不得用 LLM verdict；LLM verdict 一律 no_score |
| `form_router` | `criterion_kind`、`form_failure_count`、`input_budget`、`strategy_params` | `form_current`、预算 | 不读 tier 作为主输入；不默认 free_text；T2 需 RL-10 放行 |
| `scaffolder` | verdict、counters、`strategy_params` | `level`、hint、reveal、cx | 不直接改掌握；不按轮次升层 |
| `prereq` | 三源、KG、`prereq_depth` | 缺口、租约、返回栈、补位物料 | 不用 LLM 选缺口；无归因不追溯 |
| `verifier` | 三闸结果 | `verify.*` | 不以"看完"作通过；不以 LLM 判分；不以速度作通过 |
| `evidence_ledger` | `form`、票据策略、S9 | `claim_tickets`、`self_solve_audit`、误解 | 无 `reason_correct` 的猜型不开票；LLM verdict 不开票 |
| `mastery_updater` | 票据、strict 证据 | `p_known`、按 KC 双账、日志 | 不合并口径；partial/skip 正分；tainted 更新 |
| `fastlane_ctl` | eligibility、确认/迁移 | `fastpath.*` | 不跳确认/迁移；失败不静默重入 |
| `counter` | 每回合原始信号 | `scaffold.*` 计数、`welfare.*` 计数、`post_bridge_attempts` | 不改判定/掌握/动作 |
| `welfare_ctl` | 挫折分、放弃 | 降档/L4 字段 | 情绪文本不直接 L4 |
| `orchestrator` | 全部字段 | 转移/动作/审计 | 不调 LLM；不跳前置；不跳过原子提交 |
| `renderer` (LLM) | `render_intent{action,tone,slots}` + 素材 | 文本 | 不选动作/form；不新增事实；输出经 `find_leak` |
| `settler` | 证据 | `exit_reason`、双账结算、迁移 | face_value；tainted 记无辅助 |

### R2.3.3 编排器与提交

```
def step(state, raw):
    signal = judge_and_normalize(state, raw)          # 确定性优先；LLM verdict→no_score
    log_signal(signal)                                # audit.signal_log
    for rule in RULES_BY_PRIORITY:                    # P0→P7；同优先级 GUARD<TRANSITION<ACTION
        if not fields_present(rule, state, signal):   # R2.0-8
            log_ungrounded(rule); continue
        if rule.matches(state, signal):
            check = rule.verify_preconditions(state, signal)   # C3
            if not check.ok:
                log_blocked(rule, check); continue
            result = rule.apply(state, signal)        # RuleResult{action, patches[]}
            commit(result.patches)                    # 原子；逐 patch 校验 WRITER_MAP
            return result
    return safe_action("no_rule_matched")
```

`commit(patches)`：每个 patch 的 `role` 必须拥有该 `path`；应用全部 patch；`state_version+1`；写 `transition_log`（含 `inputs/patches/writer_roles/spec_version/kg_version`）；任一失败 → 回滚整回合。

### R2.3.4 形式路由（C10/C4 落地）

`form_router` 顺序匹配，首条命中；确定性：

| 序 | 条件 | 动作 | 理由码 |
|---|---|---|---|
| P0 | `accessibility_mode=keyboard_only ∧ 候选 pointer_only` | 等价键盘形式（税档不变） | `fr_a11y` |
| P1 | `form_failure_count[dp]≥1 ∧ cx_result=none` | 同 `criterion_id` 异形式 CX（不返回，只换 check） | `fr_cx` |
| P2 | `criterion_kind=interval_set` | `numline(sign)` 或 `cloze(interval_notation)`；禁 binary 代替全表 | `fr_criterion` |
| P3 | `criterion_kind=expression` | `assemble`/`cloze` 优先；T2 仅无结构可填 | `fr_expr` |
| P4 | `t2_dp_used[dp]≥t2_cap ∨ session_t2_ratio>0.15` | 禁全部 T2；降 T0/T1 或降任务 | `fr_budget` |
| P5 | `representation_weight[family]` 高且 `criterion` 匹配 | 在**等价族内**调位次；不越安全规则 | `fr_pref` |
| P6 | `level≥2 ∧ last_verdict=correct ∧ ¬form_failure` | 撤面板：assemble→cloze；numline→binary（同判据） | `fr_withdraw` |
| P7 | 无匹配 | criterion 族内最窄 T0 | `fr_default` |

`FORM_FAMILY`：
- `select`：choice, binary, triage, multi_select
- `tap`：choice, binary, triage, multi_select, numline, figure_probe, restate
- `construct`：assemble, cloze, sequence, selfex（带理由）
- `explain`：selfex, free_text（T2）

`GUESS_FORMS={binary,choice,triage,multi_select}`；`ACTIVE_ONLY_FORMS={binary,choice,triage,multi_select,numline,figure_probe,sequence,restate,selfex}`；`CONSTRUCTIVE_FORMS={assemble,cloze}`。`select_streak` 在 select/tap 回合 +1，**只在 construct 回合清零**；`tap_turns` 在 tap 回合 +1，construct 清零；`constructive_turns` 在 construct 回合 +1。RL-3 读取三者。所有 dict 初值 `{}`；缺 key 按 0/false 读取，这是显式默认，不是缺字段。

---

## R2.4 知识图谱运行时契约

### R2.4.1 缺口信号

| 源 | 量化 | 字段 |
|---|---|---|
| `I` | 连续无效 + 错误模式 | `invalid_streak≥2 ∧ (misconception∈{concept,formula,logic} ∨ same_wrong_signature_streak≥2)` |
| `K` | 掌握低 | `gap_kp∈ancestors ∧ p_known≤0.45 ∧ evidence_n≥2` |
| `S` | 自述 | `self_report.matched ∧ (anchor∈chain ∨ anchor=null)` |

`n=I+K+S+P`（`P=1` 表示根因探针已证实；探针答错后置位）：`0`→正常阶梯；`1`→只发 1 题 probe，不补位；`≥2`→最小缺口。`E=0.45I+0.30K+0.25S` 只用于多候选排序。

**Veto**：
- V1 slip：`misconception∈{calculation,reading}` 或 `verdict∈{skipped,clarification}`；`misconception=null` 时，只有 `same_wrong_signature_streak≥2` 才能保留 I（宁漏不误）。
- V2 chain：`kp∉approved 上游链`。
- V3 reveal：`reveal_flag`。
- V4 budget：`reentry_count[kp]≥2` 或会话补位≥2。

**冷启动**：`evidence_n<2` 时 K 不计数；必须 `I∧S` 或 placement；placement 每会话 1 次、仅首 DP。placement 答错记 `I=1`、`attribution.kind=prerequisite`、`attribution.source=placement`，作为 T03 的唯一合法入口；存量学生开场不走 T03。

### R2.4.2 最小缺口（C-a…C-e）

| 条件 | 判据 |
|---|---|
| C-a 在链/同 KC | `depth=0` 允许 `repair_kind=same_kc_representation`（gap=当前 `target_kp`，`gap_edge_type` 取该 KC 的 `cognitive_type` 映射）；`depth≥1` 需 `PREREQUISITE` 边、`status=approved`、`weight≥0.5`、`edge_type∈{conceptual,procedural}`、`verified_at` 存在 |
| C-b 真缺口 | `p_known≤0.45 ∧ evidence_n≥2`；`gap_kp==target_kp` 的同 KC 修复可用 `invalid_streak≥2 ∧ same_wrong_signature_streak≥2` 替代 `evidence_n`；`attribution.source=placement` 时允许 `evidence_n<2`（仅进入 S3 probe，不直接 FILL）；`ci_hi` 只作审计/展示，**不作硬门**；`null` 视为未知（先验 0.30） |
| C-c 可教 | `material_available ∧ verify_template_exists` |
| C-d 就绪 | 全部直接前置 `p_known≥0.60` 或 ∈`excluded_kps` |
| C-e 粒度 | `grain=kc`、`cognitive_type≠null` |

排序：`(depth, p_known, -weight, kp_code)`；全序；候选空 → `GapDecision(none)`，不补位。`gap_edge_type=curricular` 一律不补位（RL-6）。

### R2.4.3 认知类型 → 形式

| 类型 | 首选 | 配套 | 禁用 |
|---|---|---|---|
| `concept` | 正反例 binary + reason selfex | 反例边界 | 纯 figure_probe |
| `procedure` | assemble → cloze | 每空确定性判分 | free_text；整页动画 |
| `condition_judgment` | binary/triage | 覆盖性检查 | numline |
| `representation` | figure_probe/figure_slider/numline（`tree_build` 未定义判据，DEFERRED） | 先预测再操作 | 无 prediction 的滑杆 |
| `strategy` | sequence + 每步理由 | 拓扑序 + 干扰卡 | cloze 填策略 |

### R2.4.4 三闸验证

- **check**：同 `gap_kp`、新数字/情境；`verdict=correct ∧ verdict_source=deterministic ∧ check_attempt_no==1 ∧ dp_hint_count==0 ∧ hint_this_turn=false`。换形式后该闸 attempt_no 重置为 1；同形重试不重置。速度/修改次数只进审计，不作通过条件。
- **transfer**：`TransferSpec` 的 `structure_tag` 相同、`surface_tag` 不同、`surface_change_type≠number_only`、`criterion_id` 不同；`transfer_attempt_no==1`；确定性判分。
- **reentry**：原 DP 子目标 `return_frame[-1].subgoal_spec`；`reentry_attempt_no==1`；确定性判分。
- `verify_pass=check∧transfer∧reentry`。`failed_gates`＝各闸失败尝试的累计次数（每次失败 +1）。

**CX**：首 check 失败 → 同 `criterion_id` 换等价形式一次；通过 → `check_pass=true`、`form_mismatch=true`，但仍需 transfer/reentry；仍失败 → `unlearned=true`；判定器报错 → `judge_failed`，同形重发 1 次，不算学会/没学会。CX **不产生返回权**。

### R2.4.5 返回

- 干净返回 T08：三闸全过；`level=max(0,return_frame[-1].level-1)`；清 frame；`verify` 归零；`invalid_streak=0`；`post_bridge_attempts=0`；`return_mode=clean`。
- 支架返回 T08b：check∧transfer，reentry 未过；`level=return_frame[-1].level+1`；`prereq_unclosed=true`；**只回提问、不给答案**；该 DP 不记无辅助；`return_mode=scaffolded`。
- 租约到期：T10b → S10（或 S8），**不回 S2**；`prereq_unclosed=true`；`backlog_debt+1`。
- 返回后每次原 DP 提交：A16 `post_bridge_attempts+1`；T05 要求 `post_bridge_attempts≥1` 才能再次绕行。
- 面包屑只读，不提供任意跳转；栈深≤2。

### R2.4.6 失败降级与上限

| 情形 | 动作 | 上限 |
|---|---|---|
| check 失败、有等价形式 | A06 换形式（CX） | 同缺口 1 次 |
| check 失败、无等价形式 | T09 再讲/换表征 | fill_attempt≤2 |
| check+transfer 过、reentry 未过 | T08b 支架返回 | 1 次 |
| 三闸失败≥2 或 reentry 二次未过 | T10 降档（有变式）/T10b 结算 | — |
| 租约到期 | T10b → S8（有变式）或 S10（无变式）；`backlog_debt+1` | `entry+8` 回合 |
| 同 kp 补位≥2 | 本会话禁该 kp | — |
| 会话补位≥2 | 只允许 probe | — |
| `check_form=T2` 或 `input_cost.chars>40`/`turns>4` | fail-closed，不补位 | — |

### R2.4.7 图谱降级

| 情形 | 行为 | 记录 |
|---|---|---|
| 图服务异常 | 不补位，换形式/升层 | `kg_unavailable` |
| 零邻接 | 误解辨析卡，不声称定位 | `kg_edge_missing` |
| 无材料 | 下一候选；全无→L3 范例 | `ungrounded_teach` |
| 不就绪 | 最大深度候选做 1 题 probe | `gap_unready` |
| 冷启动 | 先验 0.30，须 `I∧S` | `prior_source=default` |
| 验证物料缺失 | 不补位（fail-closed） | `verify_material_missing` |

### R2.4.8 KG 契约

节点：`kp_code,name,grain,cognitive_type,difficulty_prior,misconceptions,teachability{material,verify_template}`。边：`from,to,kind=PREREQUISITE,status,weight,edge_type,expert_kappa,verified_at`。`edge_type ∈ {conceptual,procedural,curricular,unknown}`；`status=approved` 且 `verified_at` 缺失 → 权重 0.4、不可用于补位；`curricular` 一律不补位。`misconception` 为一等节点。

```json
{"kg_version":"kg-rls-1.2-fixture",
 "nodes":[
  {"kp_code":"MATH-CONIC-MIDCHORD","name":"中点弦","grain":"kc","cognitive_type":"strategy"},
  {"kp_code":"MATH-CONIC-SUBST","name":"直线与圆锥曲线联立","grain":"kc","cognitive_type":"procedure"},
  {"kp_code":"MATH-QE-VIETA","name":"根与系数关系","grain":"kc","cognitive_type":"procedure","difficulty_prior":0.40,"teachability":{"material":"kb:slice-0142","verify_template":"assemble:2blank"},"misconceptions":["MIS-VIETA-SIGN"]},
  {"kp_code":"MATH-QE-DISCRIM","name":"判别式","grain":"kc","cognitive_type":"condition_judgment","teachability":{"material":"kb:slice-0150","verify_template":"binary:1"}}
 ],
 "edges":[
  {"from":"MATH-CONIC-MIDCHORD","to":"MATH-QE-VIETA","kind":"PREREQUISITE","status":"approved","weight":0.85,"edge_type":"conceptual","verified_at":"2026-10-20"},
  {"from":"MATH-CONIC-MIDCHORD","to":"MATH-CONIC-SUBST","kind":"PREREQUISITE","status":"approved","weight":0.80,"edge_type":"procedural","verified_at":"2026-10-20"}
 ]}
```

边方向约定：`from`＝依赖方 KC，`to`＝被依赖的前置 KC；回溯沿 `from→to`。fixture 必须让每条边两端都有 node。
```

---

## R2.5 快速通道

### R2.5.1 判定

| 条件 | 值 |
|---|---|
| `len(dp_plan)` | =1 |
| `dp_cap` | =1 |
| `p_prior[dp]` | ≥0.85 |
| `difficulty_prior` | ≥0.85 |
| `fragile/guess` | false |
| `fastpath.state` | none |
| `loop_guard.fastpath_fallbacks` | 0 |

`dp_cap` 精确取值：`p_prior>0.85→1`；`0.5<p≤0.85→3`；`0.2<p≤0.5→4`；`p≤0.2→先补前置，补后 3`。`guidance_granularity≥0.7` 时合并同 `merge_group`，合并后仍须 ≤cap；≤0.3 不合并。

### R2.5.2 确认与迁移

- 确认：3–4 张步骤卡（含 1 张干扰卡）排序 + 1 个理由选项；必须覆盖该题核心判断（如判号），不得只考流程顺序。
- 通过：拓扑序正确 ∧ 干扰卡未入链 ∧ `reason_correct=true`。
- 确认与迁移**不计入** `dp_attempt_no/dp_hint_count`；strict 只统计 DP 作答。快速通道的迁移同时满足 T21 的平行迁移义务，T14→S10 后不得再发一次最终迁移。
- 迁移：`TransferSpec` 非 number_only；结构标签相同、表面标签不同、`criterion_id` 不同；确定性判分。
- 失败：T15 回 S2；`fastpath.state=failed`、`armed=false`、`fallback_count+1`、`loop_guard.fastpath_fallbacks+1`；允许一次 `replan`（intake 重写 dp_plan 为 3 DP 标准路径，`replan_count≤1`），否则在当前 DP 继续。

### R2.5.3 审计

`fastpath.audit`：eligibility 输入、确认题/结果、理由、迁移题/结果、`skipped⊆{reading_act2,planning}`、`FASTPATH_UNVERIFIED`。`mastery_write_log.fast_path=true`。R5 非劣效未过前，所有结算标 `FASTPATH_UNVERIFIED`。

---

## R2.6 掌握度

### R2.6.1 strict

`unaided` 需全部成立：`dp_attempt_no==1`；`dp_hint_count==0`；`¬reveal`；`¬evidence_tainted[dp]`；`verdict=correct`；`verdict_source=deterministic`；`claim_ticket.verified=true`；`claim_ticket.kind∈{independent,verified,fastpath_verified}`；`claim_ticket.dp_id==current_dp_id`；`claim_ticket.kp_code==target_kp`；`¬evidence_gap_by_dp[dp]`；`reentry_count[target_kp]==0`；`kp_flags[target_kp]` 的 `detoured/downgraded/revealed/transfer_failed` 全 false；`fastpath.state≠failed`（若该 DP 走过快速通道）。
否则：答对但有提示/重试/audit 失败→`aided`；`partial`→失败首答；`skipped/no_score/judge_failed`→无证据；L4→`post_reveal`；tainted/evidence_gap→不更新任何掌握。

### R2.6.2 双账（按 KC）

`mastery_ledger[kp] = {unaided_pass, aided_pass, post_reveal, independent_after_support}`。展示按 KC 并列"无辅助/含辅助"，禁止会话级合并。

### R2.6.3 更新

- BKT-lite：成功 `p'=p+(1-p)w`；失败 `p'=p(1-w)`；`w=0.2`（unaided）/`0.1`（aided）。
- `|p'-p|>0.15` 需 `independent_evidence_n≥2`；否则截断 ±0.15，写 `mastery_update_clamped`。
- `evidence_n` 只在独立证据（不同 item_id/criterion_id）时 +1。
- `ci_hi=min(1,p+0.5/sqrt(evidence_n+1))` 仅展示/审计，`UNGROUNDED_DECISION`。
- 每次写 `mastery_write_log`（含 kp、fast_path、tainted）。

### R2.6.4 票据策略

| 形式族 | 答对即可开票 | 额外条件 | 票据 |
|---|---|---|---|
| assemble/cloze（constructive） | 是 | deterministic；无提示/重试 | independent/aided |
| numline/figure_probe/sequence/restate/selfex（active-only） | **否** | `reason_correct=true` → verified；理由错 → T19/S9 | verified 或 aided |
| binary/choice/triage/multi_select（guess） | **否** | `reason_correct=true ∧ evidence.transfer_pass_by_dp[dp]=true` → verified；仅理由 → aided；理由错 → T19/S9 | verified 或 aided |
| 任一 active/guess + S9 失败 | 可推进 | `self_solve_audit.fail_count≥1`；`guess_flag=true` | aided（**不记无辅助**，`kind=aided`） |
| free_text/expr_input | 否 | LLM 判分不得开票 | pending only |
| fastpath | 否 | 确认+理由正确+迁移通过 | verified + FASTPATH_UNVERIFIED |
| tainted | 可推进 | 票据 tainted；掌握不更新 | tainted |

开票唯一 writer=`evidence_ledger`；`verifier` 只写 `prerequisite.verify.*`。`verified=true` 才允许 A11a/A11。

### R2.6.5 污染与降档

- L4：`post_reveal`；该 DP 与 `evidence_tainted` 后置 DP 不更新掌握。
- 降档变式正确：`aided`；不记原 DP 无辅助；可记 `independent_after_support`（若变式首答无提示）。
- 最终迁移（T21）：仅当该 KC `reentry_count==0 ∧ 无降档 ∧ 无 reveal` 才记 unaided；否则 aided/post_reveal。

---

## R2.7 判据、等价类与形式

### R2.7.1 判据与容差

| kind | 真值 | 等价/容差 | 允许形式 |
|---|---|---|---|
| `point` | 数值/点集 | `abs_tol=1e-6`；`object_kind=coordinate` 时禁缩放/翻转；`object_kind=direction` 才允许 `vector_scale=true`（先归一化） | binary/choice/triage/cloze/figure_probe |
| `interval_set` | 段集合 | `endpoint_closure_equiv` **默认 false**；仅 `equiv_reason=monotonicity` 的 DP 显式开启；解集/定义域永久 false；段容差 0；接受区间记号 | numline(sign/drag)/figure_probe/cloze(interval_notation) |
| `expression` | 符号等价 | SymPy equals；`object_kind=direction` 才 `vector_scale`；根式/分数等价；`decimal_tol=1e-6`；`accept[]` 备选形式；`accept_by_choice` 用于建系分支 | assemble/cloze（T2 兜底 expr_input） |
| `order` | 拓扑序 | 接受所有合法拓扑序；干扰卡不入链 | sequence |
| `explanation` | 选项+理由 | 选项表；理由-结论一致性 | selfex |
| `model_choice` | 模型集 | 选项表；接受等价模型名 | selfex/choice/triage |

`criterion_spec` 必含 `truth/accept/equiv`。A12 开票前先跑等价类；不等价不判对。

### R2.7.2 形式静态属性

- T0：choice/binary/triage/numline/figure_probe/sequence/restate/selfex
- T1：assemble/cloze
- T2：free_text/expr_input
- 非计分卡：`teach_card`（教学确认，只写 `student_ack`，不产证据、不计税档）。
- ICAP：select/tap 最多 active；selfex 为 constructive-lite（必须带理由）；assemble/cloze/sequence 可 constructive。`absorbed` 需 `reason_correct` 或 construct 产物。

### R2.7.3 选择串边界

- `select_streak≥2` 或 `tap_turns≥4 ∧ constructive_turns==0` → RL-3 强制 construct；无物料 → `EVIDENCE_GAP` + L3 范例/出口，不回 binary。
- 每 DP 至少 1 个 construct 回合，否则该 DP 只记 exposure（`audit.exposure_only=true`）。
- `intake` 校验：`dp_plan` 至少 1 个 `criterion_kind∈{expression,order,explanation}`；否则合并/标记 `choice_serial_risk`。
- `choice` 答对单独不构成掌握。

### R2.7.4 数学表征补充

- 函数单调区间：接受 numline 或区间记号 cloze；端点开闭等价。
- 法向量：`vector_scale=true`；(2,0,0) 与 (1,0,0) 等价。
- 线面角：接受 `√6/6`、`1/√6`、`0.408248...`（容差 1e-6）。
- 概率：`tree_build` 为 T1 construct（本轮规格保留，原型不实现）；样本空间枚举可用 `multi_select`（DEFERRED）。
- 立体几何建系：`model_choice`/`selfex` 选择+理由；坐标自洽由后续 `point` 判据校验；建系本身不单独判对错（`DESIGN_HYPOTHESIS`）。

---

## R2.8 失败检测规则（RL）

| ID | 规则 | 触发 | 动作 | 优先级 |
|---|---|---|---|---|
| RL-0 | 判分不可信 | `verdict_source=llm` 或 `judge_fault_count≥1` | `no_score`；同 spec 重发；≥2 → `EVIDENCE_GAP` + L3 范例（不 L4） | P1 |
| RL-1 | 空转 | `noop_streak≥2` | RAIL：重发同形→强制 construct→范例确认→出口 | P2 |
| RL-2 | 无票推进 | `verdict=correct ∧ ¬verified_ticket(dp)` | 不发推进；发 selfex/迁移验证 | P1 |
| RL-3 | 选择串 | `select_streak≥2 ∨ (tap_turns≥4 ∧ constructive_turns==0)` | 强制 construct；无物料→`EVIDENCE_GAP`+L3/出口 | P2 |
| RL-4 | 快速通道无票 | `fastpath.armed ∧ ¬verified_ticket(dp)` | 发确认/迁移；不得退出 | P2 |
| RL-5 | 补位租约 | `audit.turn_index>lease.expires_turn` | 路由 T10b（S10/S8），不回 S2 | P2 |
| RL-6 | 误判前置 | `attribution.kind≠prerequisite ∨ gap_edge_type∉{conceptual,procedural}` | 不发 detour；升层/换形式 | P3 |
| RL-7 | 补位输入税 | `check_form=T2 ∨ input_cost.chars>40 ∨ turns>4` | fail-closed；不补位 | P3 |
| RL-8 | 泄题前 L4 | `¬explicit_giveup ∧ valid_attempt_count<1` | 阻断 L4；只允许 probe/升层 | P2（guard 先于 T11） |
| RL-9 | 掌握度污染 | partial/skip 计正分；tainted 记无辅助；llm verdict 写掌握 | 拒绝写入；`CONSTITUTIONAL_VIOLATION` | P1 |
| RL-10 | 输入税超限 | `t2_dp_used[dp]≥t2_cap ∨ session_t2_ratio>0.15` | 禁 T2；换 T0/T1 或降任务；无替代→`EVIDENCE_GAP` | P2 |
| RL-11 | 输出泄题 | `form.leak_check=leak` | 阻断输出；renderer 重渲染；≥2 → 静态安全卡 | P1 |

收敛性：每条动作改变自身读取字段（`noop_streak`、`detour_lease.status`、`select_streak`、`judge_fault_count`、`t2_dp_used`），无只读不改的固定点。

---

## R2.9 审计与宪法自动检查

### R2.9.1 TransitionEvent

```json
{"event_id":"evt-...","session_id":"...","turn_id":"...","state_version_before":12,"state_version_after":13,
 "rule_id":"T05","rule_type":"TRANSITION","state_from":"STRATEGY","state_to":"PREREQ_PROBE",
 "inputs":{"invalid_streak":2,"attribution.kind":"prerequisite","gap_signal.n":2},
 "preconditions":[{"name":"attribution_present","ok":true},{"name":"candidate_teachable","ok":true}],
 "action":"issue_attribution_probe",
 "patches":[{"role":"prereq","path":"prerequisite.gap_kp","value":"MATH-QE-VIETA","value_digest":"sha256:..."}],
 "writer_roles":["prereq"],"spec_version":"rls-1.2","kg_version":"kg-rls-1.2-fixture",
 "ts":"2026-10-28T10:00:00Z"}
```

### R2.9.2 宪法自动审计

- **C8**：`state=S6 ∧ valid_attempt_count==0 ∧ ¬explicit_giveup` → violation。
- **C3**：`state` 变化但 `preconditions` 非全 ok → violation。
- **C7**：`verdict∈{partial,skipped}` 却 `p_known` 上升；`unaided` 更新时 `dp_hint_count>0 ∨ dp_attempt_no>1 ∨ evidence_tainted ∨ evidence_gap_by_dp[dp]`；`reentry_count[kp]>0` 或 `kp_flags[kp]` 任一为 true 的 KC 记 unaided；`claim_ticket.kind=aided` 记 unaided → violation。
- **C1**：`rule_id` 由 LLM 产生；`renderer` 写 `form/state`；`verdict_source=llm` 开票/推进/写掌握 → violation。
- **C2**：patch 的 role 不拥有该 path → violation。
- **C5**：S4/VERIFY 直接到 STRATEGY 且 `return_mode=none` → violation。
- **C4**：T2 回合占比 >0.15 或单 DP T2 超 `t2_cap` 且无 `input_tax_violation` 记录 → violation（软告警）。

输出 `CONSTITUTIONAL_COMPLIANCE_REPORT`。

---

## R2.10 与 V5 字段映射

| V5 | R2 | 决策 |
|---|---|---|
| `plan.steps[]` / `current_step` | `dp_plan` / `current_dp_id` | REPLACE |
| `stall_count` | `invalid_streak` | ADAPT（+valid_fail/same_wrong） |
| `detours[]` / `detour_blocked_kps` | `prerequisite.*` / `blocked_kps` | ADAPT（+归因/租约/三闸） |
| `fast_path` | `fastpath.state/armed/audit` | REPLACE |
| `hint_level` | `scaffold.level` | KEEP 兼容（0–3；L4 仅 S6） |
| `LearningEvent` 权重 | `mastery_write_log` 按 KC 双账 | REPLACE |
| `form` 信封 | `form.*` | KEEP（+verdict_source/family/tax/reason） |
| `choose_form` | `form_router` P0–P7 | REPLACE |
| `route_turn` | δ 转移表 | REPLACE |
| `find_leak`/`was_revealed` | `form.leak_check`/`reveal_flag` | KEEP |
| `kp_graph.locate_gap` | 最小缺口算法 | REPLACE（可教/就绪/同 KC） |
| `oversplit` 标记 | `dp_cap` 合并/`replan` | REPLACE |

---

## R2.11 未决与假设

| 项 | 状态 | 需要什么 |
|---|---|---|
| `dwell_ratio` 基线 | `UNGROUNDED_DECISION` | 首批真实会话分形式基线 |
| 中粒度 KC 对齐 | 未验证 | `assert_code_alignment`；不对齐→`kg_unavailable` |
| 快速通道非劣效 | `FASTPATH_UNVERIFIED` | R5 验证 2 |
| 三闸回题收益 | `DESIGN_HYPOTHESIS` | R5 验证 1 |
| 迁移同构度 | 部分解决（TransferSpec） | 题库结构标注；无标注→`evidence_gap` |
| `representation_weight` 稳定性 | 未验证 | 同题同 tier 随机对照 |
| 租约 8 回合 | `UNGROUNDED_DECISION` | 首批会话校准 |
| `frustration_threshold=3` | `UNGROUNDED_DECISION` | 与退出率校准 |
| `ci_hi` 公式 | `UNGROUNDED_DECISION` | BKT 后验替换 |
| 立体几何建系判定 | `DESIGN_HYPOTHESIS` | 多解等价类 + 坐标自洽校验 |
| `tree_build` 概率表征 | 未实现 | 原型后专项 |

---

## R2.12 R3 BLOCKING 修复映射

| R3 ID | 修复位置 | 修复内容 |
|---|---|---|
| B-CON-01 | R2.0-2、R2.3.1、R2.3.3 | 原子 FieldPatch + role 校验；补 `guess_flag`、`dp_status` 生产者 |
| B-CON-02 | R2.0-5、R2.6.4、T19/T20、RL-0/F13 | LLM verdict 一律 no_score；票据只由 A12 开；`reason_option_id/reason_correct` 替代自由文本 |
| B-CON-03 | R2.4.4/5、T08b/T10b/A07/RL-5 | CX 不再返回；到期不回 S2；三闸旁路关闭 |
| B-CON-04 | A11a/A11/A12/A14/A15、T02/T14/T20b | 补 `dp_status`、票据、S9 审计、fastpath 开票与失败出口 |
| B-CON-05 | R2.0-9、R2.1.11、R2.9.1 | `signal_log`、原值、patches、writer/spec/kg 版本 |
| B-CON-06 | 全文命名统一 | `return_frame`、`attribution`、`evidence_gap`、`teach_done`、`l4_postcheck` 等入表或删除 |
| B-CON-07 | R2.1.7、R2.3.4、R2.5.1 | 五参数各有读取规则；P0–P7 形式路由；granularity 进 dp_cap/合并 |
| B-TEACH-01 | R2.7.1/7.4 | `accept/equiv`、区间开闭、向量倍数、根式/小数容差 |
| B-TEACH-02 | T01/T02/T15、R2.5.1 | `len(dp_plan)≤dp_cap`；精确 cap；合并；replan |
| B-TEACH-03 | R2.4.1/2、T05/T06 | ci_hi 不作硬门；depth=0 同 KC；n=1 probe→升级；V1 同签名 |
| B-TEACH-04 | R2.4.4/6、T08b/T09/T10b | 租约 8；gate_attempt_no；速度不作通过；支架返回；到期不回 S2 |
| B-TEACH-05 | R2.1.10、R2.6.2/6.5、T21 | 按 KC 账本；reentry/降档/reveal 的 KC 禁 unaided |
| B-TEACH-06 | R2.1.1 TransferSpec、R2.4.4、R2.5.2 | 迁移枚举/结构标签/无标注→evidence_gap |
| B-ADV-01 | T03 | 开场只允许 placement+归因+n≥1 进 S3 probe；FILL 仍需 T06 的 n≥2；删除存量开场溯源 |
| B-ADV-02 | R2.4.2/4.8、RL-6 | `edge_type` 入契约；curricular 禁补位；缺省不执行 |
| B-ADV-03 | R2.4.1 V1 | `misconception=null` 时需同签名；不再单靠失败次数 |
| B-ADV-04 | R2.6.4、A12 | 理由必须是选项且 `reason_correct`；自由文本无效 |
| B-ADV-05 | T20b | S9 失败有显式转移；aided 票据；不退出 |
| B-ADV-06 | R2.3.4、R2.7.3、RL-3 | `FORM_FAMILY` 枚举；`audit.evidence_gap`；intake 校验 construct 机会 |
| B-ADV-07 | T02/T13/T15、R2.5.2 | 失败记忆；`armed` 生产者；`p_prior[dp]`；fallback 禁重入；replan |

---

## R2.13 规格自检

- [x] 每个转移有触发、前置、阻断、优先级、类型、patches。
- [x] 每个字段有唯一 writer 与 reader；审计字段标 `[A]`。
- [x] F1–F14 禁止转移。
- [x] 三闸、租约、同 KC 补位、fail-closed、支架返回。
- [x] 快速通道确认+理由+迁移+失败重入控制。
- [x] strict 按 KC 双账；tainted/reentry/降档禁 unaided。
- [x] 判据等价类/容差；迁移 TransferSpec。
- [x] RL-0–RL-11；宪法审计判据。
- [ ] R3 复审通过（最终按机械修复后 CONDITIONAL PASS 收口）。
- [x] R4 原型走查回流：见 §R2.15。

---

## R2.15 R4 原型走查回流（rls-1.2 → 实现约束）

R4 原型 `reconstruction/prototype/` 用 6 条测试跑通了两条闭环与三条失败注入。走查暴露的规格问题如下，已回写本规格，**没有在原型里静默绕过**：

| # | 原型暴露的问题 | 回流到 R2 |
|---|---|---|
| R4-1 | 单写者前缀匹配把 `prerequisite.verify_template_exists` 误判为 verifier 的 `verify` 字段 | R2.3.1 增加"按字段边界匹配"约束 |
| R4-2 | 快速通道确认/迁移若计入 `dp_attempt_no`，strict 会把首答判成重试 | R2.5.2 明确确认/迁移不计入 DP 计数 |
| R4-3 | T14→S10 与 T21 最终迁移可能重复发卡 | R2.5.2 明确快速通道迁移已满足 T21，不二次发卡 |
| R4-4 | 转移事件只记 patch 路径，审计无法核对写入值 | R2.9.1 增加 `value_digest`（值本身按字段敏感性决定是否入日志） |
| R4-5 | 到期补位若直接回 S2 会绕过 C5 | 实现按 T10b→S8/S10；原型只覆盖"到期结算"，未覆盖 S8 完整降档（缺口保留） |
| R4-6 | 原型未实现 `numline` 前端组件，只用 cloze 承载区间 | R2.7 允许 `cloze(interval_notation)` 作为等价形式；不宣称 numline DOM 已跑通 |

原型未覆盖、仍属 `DESIGN_HYPOTHESIS` 或待实现的条目：L4 完整路径、S8 降档完整闭环、`figure_probe`/`numline` 前端、真实 LLM renderer、生产 KG 覆盖、教师端审计面板。

---

## R2.14 R3 第二轮复审修复映射（rls-1.2）

| 复审项 | 修复 |
|---|---|
| B-CON-01 跨动作非原子 | `ADVANCE` 复合规则（R2.2.5）：票据/DP 状态/掌握/推进一次提交；A11a/A11/A12 仅分解说明 |
| B-CON-04 self_solve_audit / armed 无生产者 | A14 显式写 `S9_AUDIT`；`FASTPATH_ARM` 由 T02/T13 写 `armed/state`；`TEACH_DONE`/`L4_CLOSE`/`DOWNGRADE_SET` 补生产者 |
| B-CON-06 未定义字段 | `prerequisite.check_spec`、`fragile_flag` writer、`independent_streak`、`hint_this_turn`、`origin_dp_detour_count`、`accessibility_mode`、`dwell_ratio/baseline_calibrated` 入表；T07/T19/T05 改用已定义字段 |
| B-CON-R01 票据生命周期/作用域 | `ADVANCE` 强制 `ticket.dp_id==current ∧ kp==target_kp ∧ consumed`；aided/verified kind 进 strict |
| B-CON-R02 unaided 口径 | R2.6.1 加 `reentry_count`、`kp_flags`、`evidence_gap`、`ticket.kind`；T21 同口径 |
| B-CON-R03 L4 闭环 | A08 `L4_CLOSE` 写 `reveal_flag/dp_status=closed_revealed/l4_postcheck/kp_flags`；T12b `L4_NEXT` 复位 |
| B-TEACH-03 未评估 KC 补位 | C-b 同 KC 可用 `invalid_streak≥2 ∧ same_wrong_signature≥2` 替代 `evidence_n`；fixture 3 节点 2 边、方向 from=依赖方 |
| B-TEACH-06 迁移自证 | `TransferSpec.verified_by` 必须 expert/curriculum；intake 不得自填；缺失→`transfer_unverified/evidence_gap`，禁 unaided |
| B-TEACH-R01 端点通配 | `endpoint_closure_equiv` 默认 false，仅 `equiv_reason=monotonicity` 开启 |
| B-TEACH-R02 坐标缩放 | `object_kind=coordinate` 禁缩放；仅 direction 允许 `vector_scale` |
| B-ADV-04 理由可猜 | 猜型 unaided 需 `reason_correct ∧ transfer_pass`；仅理由→aided；理由错→S9 |
| B-ADV-R01 aided 被读成 unaided | strict 检查 `ticket.kind∈{independent,verified,fastpath_verified}`；aided 不记 unaided |
| B-ADV-R02 reentry_count 无写者 | `DETOUR_OPEN` 写 `reentry_count[kp]+1`；T21/C7 读取 |
| B-ADV-R03 租约无创建者/到期退场 | T05 创建 `detour_lease`（含 `none` 初值）；到期 T10b→S8（有变式）/S10，不回 S2 |
| B-ADV-R04 evidence_gap 不拦 | `EVIDENCE_GAP` 由 orchestrator 写；strict/T21 读取，禁 unaided |
| B-ADV-R05 快速通道失败不留痕 | `FASTPATH_FAIL` 写 `evidence_tainted`；strict 读 |
| B-ADV-R06 未定义字段 | `open_dp_count`、`choice_serial_risk`、`exposure_only`、`transfer_unverified` 入表；`reveal_flag` 由 L4_NEXT 复位 |
