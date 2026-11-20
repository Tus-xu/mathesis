# R3 复审 · 宪法（R2 规格 rls-1.1）

> 审核对象：`reconstruction/runtime_link_spec.md`（rls-1.1）。参照：`constitution.md` C1–C10、F1–F14、`review_1_constitution.md`。只读复审；未修改规格或生产代码。判定只看修订后的字段、规则与转移是否闭合，不采信 §R2.12 修复表。

## 0. 复审结论

**FAIL。仍 BLOCKING 6 条：B-CON-01、B-CON-04、B-CON-06 未闭合；新增 B-CON-R01（票据生命周期/作用域）、B-CON-R02（C7 口径冲突）、B-CON-R03（C8 泄题状态）。** B-CON-02/03/05/07 实质修复。rls-1.1 比 rls-1.0 明显进步，但尚未达到"每条转移可执行、每个前置字段有来源、三闸不可绕"的宪法门槛。

## 1. B-CON-01…07 修复验证

| ID | 声称修复位置 | 实际是否闭合 | 证据 | 判定 |
|---|---|---|---|---|
| B-CON-01 | R2.0-2/3、R2.3.1、R2.3.3 | 机制闭合，规则未闭合 | `commit(patches)` 逐 patch 校验 role，确可执行跨组写；但 R2.2.2 转移表仍无 `writes/patches` 列，T08/T17/T20/T20b 未列 role:path，R2.13 却勾选"每个转移有 patches"。T20 依赖 A12 开票、A11a 置 passed，均为独立 RuleResult，原子 commit 不跨动作。 | PARTIAL |
| B-CON-02 | R2.0-5、T19、A12、F13、RL-9 | 闭合 | LLM verdict 全局转 `no_score`，不得开票/推进/写掌握/进 S9；T19、A12 均要求 `verdict_source=deterministic`；A13 只路由 T19；T20 唯一入口 T19。 | FIXED |
| B-CON-03 | R2.4.4/5、T08b/T10b/A07/RL-5 | 旧旁路关闭 | CX 只改 check 候选；A07/RL-5 均路由 T10b，不再回 S2；T08b 仅 check∧transfer，但只回提问、升支架、禁 unaided，实质满足 C5"不回答案"；T06b 物料缺失 fail-closed。 | FIXED（T08b 应登记为 C5 解释例外；RL-5 "S10/S8" 与 T10b 仅 S10 不一致） |
| B-CON-04 | A11a/A11/A12/A14/A15、T02/T14/T20b | 部分 | A11a 写 `dp_status=passed`、`consumed=true` 成立。但 A14 触发" S9 审计完成"循环定义，`self_solve_audit` 无实际入口，T20/T20b 读缺失字段被 R2.0-8 拒动；`fastpath.armed=true` 无规则写入，`state=confirming` 无生产者；T14 要 verified 票，A15 却在 T14 后才写票。 | PARTIAL |
| B-CON-05 | R2.0-9、R2.1.11、R2.9.1 | 闭合 | `signal_log` 存 payload/judge_output/verdict/source；`transition_log` 存 inputs 原值、patches、writer_roles、spec/kg 版本；`rule_log` 存 inputs。可重放。 | FIXED（accessibility_mode 等外部输入未入 log，次要） |
| B-CON-06 | 全文命名统一 | 未闭合 | T07 读 `verify.check_spec`，R2.1.4 `verify` 无此字段 → T07 不可执行，S4 只剩 T10b/T16 失败出口；`fragile_flag` 在 R2.1.2 与 R2.3.1 均无 writer；A04 读"独立正确 streak"无字段；T19"本轮无 hint"、T05"同 origin_dp 已绕 2 次"、R2.2.1 `dwell_ratio/baseline_calibrated`、P0 `accessibility_mode` 均未定义。 | UNFIXED |
| B-CON-07 | R2.1.7、R2.3.4、R2.5.1 | 结构闭合 | 五参数均有读取；P0–P7 已落地；granularity 进入 A00 合并与 dp_cap。残留 P5"representation_weight 高"无阈值、无基础位次，不可确定性执行。 | FIXED（残余 P5） |

### 1.1 特别复核（对应任务七问）

1. **跨组转移**：R2.0-2 与 R2.3.3 的组合在"单次 RuleResult 内"确可执行 T08/T17/T20/T20b 的多角色写入；但 R2.2.2 没有为任何转移列出 patches。以 T08 为例，`verify` 归零需 verifier、`level` 需 scaffolder、`invalid_streak/post_bridge_attempts` 需 counter、`state` 需 orchestrator，规格未给这四类 patch 的路径、值与顺序，实现者仍要自行拼装；C2 只被机制满足，未被规则满足。
2. **LLM 判分**：T19/A12 的 deterministic 硬约束、R2.0-5 全局 `no_score`、RL-0、F13 四路均断，T19/T20/A12/RL-9 不再可达票据或掌握。唯一残留是 T20 读 `self_solve_audit` 布尔值而非 verdict，但 S9 只能由 T19 确定性 selfex 进入，故判 FIXED；须在 A14 显式写"只接受 deterministic 结果"，否则 free_text 路径可重开。
3. **T08b 与 C5**：T08b 只回提问、升支架、`prereq_unclosed=true`、禁 unaided，不给答案，满足 C5 的不泄答实质；但它是 2/3 闸返回，与 R2.4.4 "`verify_pass=check∧transfer∧reentry`"并置时语义冲突。建议写成"C5 允许的 scaffolded 例外"，而不是与 clean 返回共用 T08。T10b 与 RL-5 确不回 S2；但 RL-5 的 S8 目的地没有对应转移来源。
4. **字段生产者**：`dp_status=passed` 与 `consumed` 有 A11a；`self_solve_audit` 的 A14 触发" S9 审计完成"是循环定义，`fastpath.armed=true` 无规则写入。再查主链路，`teach_done`（T07）、`l4_postcheck`（T12a）、`variant_id`（T10/T16）也无规则写入，生产者缺口实际是七点，不止四点。
5. **审计重放**：`signal_log` 存 payload/judge_output，`transition_log` 存输入原值与 patches/writer/版本，`rule_log` 存规则输入，`(initial_state, signal_log)` 重放链基本成立；缺 `accessibility_mode`、profile 刷新时刻等外部输入，只能"同环境"重放。
6. **C10 五参数**：五者均有读取点，P0–P7 已落地，granularity 真正进入 A00 合并与 dp_cap。但 P5 的"高"无阈值、无默认位次，P0 的 `accessibility_mode` 无字段，故 C10 是"结构达标、执行待定"。
7. **C7**：按 KC 账本已建立，tainted 禁掌握（R2.6.1/6.4/6.5）成立；但 reentry/降档/reveal 的 unaided 禁令与 R2.6.1 条件不一致，且 T21 缺 per-KC 降档/reveal 字段，详见 R02。

## 2. 新矛盾扫描

- **B-CON-R01（BLOCKING，C2/C3）票据闭环破裂。** T20b 明文"A12 开 aided 票（可推进）"，但 A12 触发为 `verdict=correct ∧ deterministic`，S9 失败路径不满足；A12 又未定义 `verified=true` 的赋值规则。A11a 只校验 `verified=true ∧ consumed=false`，不校验 `ticket.dp_id==current_dp_id`、`kp==target_kp`，票据可跨 DP 冒用并置 passed。
- **B-CON-R02（BLOCKING，C7）unaided 口径自相矛盾。** R2.6.1 的 unaided 条件不含 `reentry_count` 与 `downgrade_state`；R2.9.2-C7 与 T21 又把 `reentry_count>0`、降档、reveal 的 KC 禁 unaided。depth=0 同 KC clean return 会使 `reentry_count[kp]+1`，按 R2.6.1 仍可记 unaided，必触 C7 violation。且 `downgrade_state` 为会话级、`reveal_flag` 为当前 DP 级，T21 要求"该 KC 无降档/无 reveal"无字段可判。
- **B-CON-R03（BLOCKING，C8）泄题状态不闭环。** A08 只写 `reveal_flag`；T12a 要求 `l4_postcheck` 已记录，但无规则写该字段；T12b 以"原 DP 未关闭"为阻断，而原 DP 无规则置 `closed_revealed`，转移自锁；T12b 改 `current_dp_id` 却不重置 `reveal_flag`，下一 DP 可继承 reveal=true，触 F9；T21 的"所有 DP∈{passed,closed_revealed}"不可达。
- **B-CON-R04（MAJOR，C4）预算仍形式化。** `t0/t1/t2_turns`、`t2_dp_used` 无规则写入，A01 只写 `dp_rounds/dp_attempt_no`；RL-10 只读 `session_t2_ratio`，`target.t0≥0.55` 无运行时判据，T0≥55% 不可执行。
- **B-CON-R05（MAJOR，C2/C7）计数器无生产者。** `counter` 是 R2.3.1 的 writer 角色，但 R2.3.2 无 counter 契约；A02 只写 `level/hint_ledger`，不写 `dp_hint_count/hint_count_total`；A01 不写 `invalid_streak/valid_attempt_count`。T19 与 R2.6.1 读的 `dp_hint_count` 恒 0，提示无法阻止 unaided；T05/T11/RL-8 的计数器无来源。
- **B-CON-R06（MINOR）**：RL-5 目的地 "S10/S8" 与 T10b 不一致；A11a 等 ACTION 无 priority 列，"同优先级按表序"无法排序；T05 入口字段 `detour_lease/gap_kp/return_frame` 与 T07 的 `teach_done` 无规则写入，补位链第一步即可能被 R2.0-8 拒动。

## 3. 仍 BLOCKING 清单

1. **B-CON-01**：跨组 FieldPatch 机制成立，但转移级 patch 清单缺失，T20/A12/A11a 跨动作非原子，C2 仍依赖实现者补写。
2. **B-CON-04**：`self_solve_audit`、`fastpath.armed/confirming` 无有效生产者，S9 与快速通道存在死路。
3. **B-CON-06**：`verify.check_spec` 等未定义读取仍在主链路，T07 不可执行，F10 未闭合。
4. **B-CON-R01**：T20b 票据与 A12 触发冲突，A11a 不校验票据作用域，存在跨 DP 推进。
5. **B-CON-R02**：R2.6.1、R2.9.2-C7、T21 三套 unaided 口径不一致，C7 无法同时满足。
6. **B-CON-R03**：L4 后 DP 关闭、`l4_postcheck`、`reveal_flag` 重置均无规则，C8/T21 不闭环。

## 4. 一句话

**rls-1.1 不具备进入 R4 的宪法资格**：原子补丁与 LLM 隔离已经真实落地，但票据、审计前置字段、C7 口径与 L4 状态仍有可执行性断点，须再修订一轮。
