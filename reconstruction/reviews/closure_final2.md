# 闭环终审二 · rls-1.2（4 条遗留 BLOCKING）

## 结论

**CONDITIONAL PASS。仍 BLOCKING 1 条。** 上轮 4 条中 3 条已 FIXED（NB-01、NB-02、B-ADV-R03），B-CON-01 为 PARTIAL。被点名的修复全部落地：`verify` 归 `verifier`、`DOWNGRADE_RETURN` 用 `welfare_ctl`、`dp_hint_count/form_fail_streak` 归 `counter`、T10b 的到期补丁角色齐全且 S8 入口合法。遗留阻断已从"四条出口全封"收敛为"两条返回出口未通"：`RETURN_CLEAN`/`RETURN_SCAFFOLDED` 把 `post_bridge_attempts=0` 挂在 `prereq`（L323/L324），而该字段唯一 writer 是 `counter`（L111、L375，A16 L310 亦为 counter），按 R2.0-2/C2 整回合回滚，T08/T08b 仍不可提交。另有 2 处角色名笔误，不改变字段归属，但精确匹配 commit 会失败。

## 四项

| ID | 判定 | 证据 |
|---|---|---|
| B-CON-01 | PARTIAL | `RETURN_CLEAN`/`RETURN_SCAFFOLDED` 已用 `verifier:verify`（L323/L324），`DOWNGRADE_RETURN` 已改 `welfare_ctl:downgrade_state`（L325），T08/T17 各引一条且单 RuleResult（L268/L280/L340），结构要求全达标。残留：同一 patch 集内 `prereq:post_bridge_attempts=0` 越权，干净/支架返回仍回滚。 |
| NB-01 | FIXED | A02（L293）= `scaffolder:level,hint_ledger,turn_level` + `counter:dp_hint_count+1,hint_this_turn`；`dp_hint_count` 与 `hint_this_turn` 均属 counter（L375），无越权，A02 可提交。 |
| NB-02 | FIXED | `L4_NEXT`（L329）十项复位全在 counter 白名单（含 `dp_hint_count`、`form_fail_streak`）；`scaffolder:reveal_flag/l4_postcheck/level/turn_level/cx_result`、`orchestrator:current_dp_id`、`prereq:active/return_frame` 均合法。 |
| B-ADV-R03 | FIXED | `DETOUR_EXPIRE`（L326）同一 RuleResult 内：`prereq:detour_lease.status=expired`、`settler:backlog_debt`、`settler:exit_reason=prereq_expired`、变式支 `welfare_ctl:downgrade_state/variant_id` + `mastery_updater:kp_flags.downgraded` + `orchestrator:state=DOWNGRADE`。`DOWNGRADE_SET`（L334）已补 `state=DOWNGRADE`，T10/T16/T10b 均可入 S8。 |

## 角色越权扫描

真实越权 1 处：`RETURN_CLEAN`/`RETURN_SCAFFOLDED` 的 `prereq:post_bridge_attempts`（L323/L324）→ 应为 `counter`。

角色名笔误 2 处（非所有权越权，建议同轮改）：`FASTPATH_ARM`/`FASTPATH_FAIL` 用 `fastlane:`（L332/L333），白名单角色名为 `fastlane_ctl`（L380，A15 L309 已用全名）；`PLACEMENT` 用 `cognitive:placement_verdict`（L335），应为 `judge_gateway:cognitive.placement_verdict`。

已消除：`welfare` 独立角色不再存在（L159/L325/L326/L381 均为 `welfare_ctl`，L214 的 "prereq/welfare" 指状态组非角色）；`detour.status` 全文已不存在，统一为 `detour_lease`（L134/L272/L322/L326）。`ADVANCE`/`TURN_COUNTER`/`DETOUR_OPEN`/`TEACH_DONE`/`L4_CLOSE`/`S9_ISSUE`/`S9_AUDIT`/`EVIDENCE_GAP`/`FRAGILE_GUESS`/`OUTPUT_LEAK` 逐条核对无越权。

## 能否进入 R4

**否（差 3 处单行修改）。** 先修 `post_bridge_attempts` 归属与 `fastlane`/`cognitive` 两个角色名，T08/T08b 即可落地，四条出口全通；修完无需重审结构。另记一条非本轮项：T16（L279）要求在 `DOWNGRADE_SET` 前写 `detour_lease.status=aborted` 等，仍是两段写入，宜并入复合规则保证原子性。
