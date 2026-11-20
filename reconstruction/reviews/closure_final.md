# 闭环终审 · rls-1.2（6 条 BLOCKING）

## 结论

**FAIL。仍 BLOCKING 4 条。** 6 条中 2 条 FIXED（B-CON-04、N-01），4 条 PARTIAL（B-CON-01、NB-01、NB-02、B-ADV-R03）。当前正文 mtime 12:15 晚于两份审计（12:12/12:13），以下按当前行号复核。根因单一：本轮新补的复合规则再次把 patch 挂到非 WRITER_MAP 角色，按 R2.0-2/R2.3.3 任一 patch 越权即整条回滚。后果不是措辞问题：T08 干净返回、A02 升支架、T12b 的 L4 复位、T10b 的到期退场四条出口全部不可提交，S9 仅剩首答一条入口，降档仍只有名义入口。修复方向大体正确，但字段归属没有同步，属于"规则写了、状态落不了地"。

## 六项

| ID | 判定 | 证据 |
|---|---|---|
| B-CON-01 | PARTIAL | L323/L325 已各有 `RETURN_CLEAN`/`DOWNGRADE_RETURN`，T08/T17 各引用一条（L268/L280），L340 尾注确认单 RuleResult，结构达标。但 `RETURN_CLEAN` 把 `verify` 归零挂在 `prereq`（L323），而 `prerequisite.verify.*` 只归 `verifier`（L377）→ 越权回滚，干净返回仍不可提交；`DOWNGRADE_RETURN` 用未定义角色 `welfare`。即只解决了"有没有复合补丁"，没有解决"补丁能不能提交"。 |
| B-CON-04 | FIXED | `turn_level` 由 A01/A02 写（L292/L293）；T19 触发含 `turn_level==0`（L282）→A14 发卡（L307）→A14b 写 `self_solve_audit`（L308）→T20/T20b 出 S9，链路可达。`variant_id` 改由 T10/T16 的 `DOWNGRADE_SET` 在转移内选择写入（L271/L279/L334），前置不再要求非空，自锁解除。T14 明示"不要求预先存在票据"并以 `ADVANCE` 开 `fastpath_verified`（L277）。 |
| NB-01 | PARTIAL | A02 已改 `scaffolder:level,hint_ledger,turn_level` + `counter:hint_this_turn`（L293），TURN_COUNTER 只写 counter（L321），方向正确。但 `dp_hint_count` 归 `scaffolder`（L374），counter 白名单无此字段（L375）；A02 的 `counter:dp_hint_count+1` 仍越权，整条回滚，level/hint_ledger 依旧失效，升支架与判分计数仍一起归零。 |
| NB-02 | PARTIAL | `L4_NEXT`（L329）已复位 invalid/valid_fail/valid_attempt/same_wrong/dp_attempt_no/dp_hint/select/tap/constructive/form_fail 十项，清单本身满足要求。但 `dp_hint_count`、`form_fail_streak` 归 scaffolder（L102/L374），却由 counter 写 → L4_NEXT 回滚，T12b 复位（含 reveal_flag）不落地，下一 DP 的 strict 前置仍被旧计数卡住。 |
| B-ADV-R03 | PARTIAL | T10b 已执行 `DETOUR_EXPIRE` 且显式写 `detour_lease.status=expired`（L272/L326），有变式→`state=DOWNGRADE`、无变式→SETTLE+`prereq_expired`；S8 入口由 `DOWNGRADE_SET` 选变式，不再自锁。即"到期谁写"已补上，"写完能否落地"未补。断点：`orchestrator:exit_reason` 越权（L326 对 L383 只归 settler）致整条回滚；变式分支用未定义角色 `welfare` 且漏写 `kp_flags.downgraded`（L334）；`DOWNGRADE_SET` 无 `state` 补丁，T10/T16 的 S8 无写入。 |
| N-01 | FIXED | R2.6.4 第 2 行（L612）numline/figure_probe/sequence/restate/selfex 改为 active-only：答对不可直接开票，`reason_correct=true` 才 verified，否则 T19/S9；`ACTIVE_ONLY_FORMS` 覆盖（L449）；strict 只认 `kind∈{independent,verified,fastpath_verified}`（L592）。 |

## 新问题

1. **角色越权（BLOCKING，同一根因）。** A02 `counter:dp_hint_count+1`（L293）、L4_NEXT `counter:dp_hint_count=0/form_fail_streak=0`（L329）、RETURN_CLEAN `prereq:verify`（L323）、DETOUR_EXPIRE `orchestrator:exit_reason`（L326）均与 WRITER_MAP 冲突；`welfare`（L325/L326）非合法角色。四处整回合回滚，直接封死 T08/T12b/T10b。
2. **降档不可见（MAJOR）。** T10b 变式路径不写 `kp_flags.downgraded`，strict/T21 读不到降档，存在 aided→unaided 缺口。
3. **T19 第二分支死锁（MAJOR）。** A02 写 `turn_level=level≥1`，而 `turn_level` 只有 A01（要求 level==0）能归零，A04 撤架又要求 turn_level==0 → 提示后恒≥1，`dp_hint_count>0 ∧ hint_this_turn=false` 永不成立，"撤架后首次独立正确"不可达。
4. **命名/执行冲突。** T10b 写 `detour.status`（L272）而非 `detour_lease.status`，触 F10；"有变式→DOWNGRADE_SET+S8"要求同回合两条规则，与 L251/L316 冲突。

## 能否进入 R4

**否。** 这 4 条都是规则层可执行性问题，进入 R4 只会把回滚与死锁原样实现进原型，掩盖真实链路。先统一 WRITER_MAP 与复合规则角色（`dp_hint_count/form_fail_streak` 归 counter 或改回 scaffolder、`verify`→verifier、`exit_reason`→settler、`welfare`→welfare_ctl），补 `kp_flags.downgraded`/`state`，解除 T19 分支死锁并统一 `detour_lease` 命名，再复审。
