# R4 闭环审计 · 宪法（rls-1.2）

> 只读审计 `runtime_link_spec.md`（rls-1.2），对照 `constitution.md` C1–C10 与 `rereview_1_constitution.md` 的 6 条 BLOCKING。判定只看字段、规则与转移是否闭合，不采信 §R2.14 修复表，也不因"新增了字段名"记为闭合。

## 结论

**FAIL。仍 BLOCKING 4 条：B-CON-01、B-CON-04（两条均为残留）+ NB-01、NB-02（本轮修复面新增）。** rls-1.2 的进步是真实的：推进、票据、掌握、DP 状态已收进一个 `ADVANCE`，泄题封锁已收进一个 `L4_CLOSE`；6 条中 3 条闭合，3 条部分闭合且各只剩一处断点。但两条出口链仍由无人写入的字段把守：S9 自查链进不去，S7 快速通道出不来。更严重的是，本轮为补 `hint_this_turn`/`dp_hint_count` 新增的 patch 违反 WRITER_MAP，按 R2.3.3 越权即整回合回滚，结果是升支架与判分计数永久失效。这已不是措辞问题，而是可执行性问题，故判 FAIL 而非 CONDITIONAL PASS。

## 六条逐项

| ID | 判定 | 证据 |
|---|---|---|
| B-CON-01 | PARTIAL | R2.2.5 `ADVANCE` 在一个 RuleResult 内合成票据（verified/consumed）+`dp_status=passed`+`current_dp_id=next`+`open_dp_count-1`+掌握+`level=0`+计数；R2.2.5 尾注明确 A11a/A11/A12「不得单独执行」，T20/T20b 复用其 patches，跨组写已有唯一入口。但 T08（`verify` 归零、`level=max(0,return_level-1)`、`invalid_streak=0`、`post_bridge_attempts=0`、`return_mode/frame` 清栈）与 T17（aided 记账、`level=1`、`invalid_streak=0`、frame 消费）仍是四角色写、无 patches 清单；「未列出者为单组写入」表达不了这种写入，落地时仍要人肉排序。 |
| B-CON-04 | PARTIAL | `l4_postcheck` FIXED：`L4_CLOSE` 写 "closed"，T12a 前置可满足。`fastpath.armed` FIXED：`FASTPATH_ARM` 写 armed 与 `state=confirming`；T13 也引用该规则，而表内只写 T02，属登记不一致。`self_solve_audit` PARTIAL：`S9_AUDIT` 有写者，但触发条件「S9 完成」没有对应判定动作，且 T19 前置的 `turn_level==0` 中 `turn_level` 全文无一条 patch 写入——按 R2.0-8，T19 恒拒动，S9 不可达，`S9_AUDIT` 随之空转。`teach_done` PARTIAL：A06b 会写，但「S4 讲解卡完成」没有确定性字段触发，仍是 UNGROUNDED。`variant_id` UNFIXED：唯一写者 `DOWNGRADE_SET` 触发于 T10/T16，而两者前置都要求 `variant_id≠null`，没有任何规则先选变式。另 T14 要 `claim_ticket.verified`，但 S7 无开票规则（A15 以 T14 为触发，`ADVANCE` 目标是下一 DP 而非 S10），于是只剩 RL-4 反复发确认，形成活锁。 |
| B-CON-06 | FIXED | `prerequisite.check_spec` 已入 R2.1.4，T07 已改读 `prerequisite.check_spec`；`fragile_flag`、`independent_streak`、`hint_this_turn`、`origin_dp_detour_count`、`accessibility_mode`、`dwell_ratio/baseline_calibrated` 均入表，并分别由 FRAGILE_GUESS、TURN_COUNTER、DETOUR_OPEN、P0、R2.2.1 读写，指定范围闭合。残差见 NB-04。 |
| B-CON-R01 | FIXED | ADVANCE 以字面量写 `dp_id=current`、`kp=target_kp`、`consumed=false→true`，作用域由构造保证，不再依赖前置校验；A11a/A11 不可单独执行；R2.6.1 已校验 dp/kp 与 kind。A12 前置与写入的自冲突被降级为构造约束，方向可接受。残差见 NB-03。 |
| B-CON-R02 | PARTIAL | R2.6.1 已加 `reentry_count==0`、`kp_flags` 全 false、`¬evidence_gap`、kind 白名单；T21 同这四项；C7 审计对 reentry、kp_flags、`kind=aided` 判 violation，方向一致。但 kind 白名单不一致：strict 允 `{independent,fastpath_verified}`，T21 允 `{independent,verified,fastpath_verified}`，而 R2.6.4 猜型"理由+迁移"开出的票正是 `verified`——同一张票在 DP 级只能记 aided，在 KC 级却可记 unaided；`fastpath_verified` 则无生产者；C7 审计只查 aided，捕不到这种分裂。 |
| B-CON-R03 | FIXED | A08/`L4_CLOSE` 一次写 `reveal_flag`、`l4_postcheck`、`level=4`、`dp_status=closed_revealed`、`open_dp_count-1`、`kp_flags.revealed`；T12a 前置可满足；T12b 的"原 DP 未关闭"由 A08 解锁，自锁已解；T21 的 `{passed,closed_revealed}` 可达。残差见 NB-02。 |

## 新矛盾（只针对修复面）

- **NB-01（BLOCKING，C2）patch 越权致回滚。** A02 写 `counter:dp_hint_count+1`（WRITER_MAP 中该字段归 scaffolder）与 `scaffolder:hint_this_turn`（归 counter）；TURN_COUNTER 又同时写 `counter:hint_this_turn=false` 与 `scaffolder:hint_this_turn`。按 R2.3.3，任一 patch 越权即整回合回滚：A02 的 `level/hint_ledger` 永远写不进，T19/T13 的"本轮有提示"门槛失效，每次提交的计数也一起回滚。
- **NB-02（BLOCKING，C7）L4 状态泄漏。** `L4_NEXT` 只复位 `reveal_flag/l4_postcheck/level`，未复位 DP 级 `dp_hint_count/dp_attempt_no/valid_attempt_count/invalid_streak/cx_result/constructive_turns`，与 ADVANCE 的"计数归零"不对称。下一 DP 的 strict 因此恒不成立（`dp_attempt_no>1`、`dp_hint_count>0`），`invalid_streak` 残留还会在首个回合触发 A02，把无辅助账本整段清零。
- **NB-03（MAJOR）ADVANCE 写掌握缺守卫。** `ADVANCE` 不做 `¬evidence_tainted` 判断，FASTPATH_FAIL 置污染后仍会写 `mastery_ledger`，与 R2.0-7、R2.6.1 冲突；`claim_tickets[].consumed=true` 是通配写法，会把他 DP 的票据一并消费，审计上等于跨 DP 票据操作。
- **NB-04（MAJOR）未定义读取仍在。** R2.4.4 check 闸读 `hint_level`（仅 R2.10 作 V5 别名存在），T22 读 `session_timeout`，FRAGILE_GUESS 读 `base`，三者均无定义，仍触 F10；其中 check 闸直接决定 `check_pass`，风险最高。
- **NB-05（MINOR）**`turn_level`、`hint_count_total`、`dwell_ratio/baseline_calibrated` 有表无规则写者；后两者默认失效，副作用可接受，但不符合 R2.13 自检口径。

## 仍 BLOCKING

1. **B-CON-01（残留）**：T08/T17 无 patches 来源，跨组写仍靠实现者拼装，C2 未在规则层闭环。
2. **B-CON-04（残留）**：S9 不可达（`turn_level` 无写者 + "S9 完成"无判定）、`variant_id` 自锁、T14 票据活锁，两条出口链都断。
3. **NB-01**：A02/TURN_COUNTER 越权 patch，整回合回滚，升支架永久失效。
4. **NB-02**：`L4_NEXT` 未复位 DP 级计数器，L4 后无辅助达标不可达。

## 一句话

rls-1.2 把"推进"与"泄题封锁"真正做成了原子规则，6 条中 3 条闭合、3 条部分闭合；但 S9 与快速通道的出口仍由无人生产的字段把守，新增提示写入又违反 WRITER_MAP，会以回滚形式让升支架整体失效——尚不具备进入 R4 的宪法资格。
