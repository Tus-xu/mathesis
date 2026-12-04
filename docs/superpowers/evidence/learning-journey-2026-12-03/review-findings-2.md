# 学习旅程第二轮对抗复核缺陷（2026-12-03）

修复对象为第一轮修复引入的问题。每条必须补回归测试。

## P1 后端

1. **in_classroom 被回退**：`mark_classroom_ready(ready=True)` 会把 `in_classroom` 写成 `classroom_ready`（课堂页“重新生成本页”成功后触发）。ready=True 时只允许从 `guided_completed/classroom_pending` 升级到 `classroom_ready`；`classroom_ready/in_classroom` 保持原 milestone，只更新 gate evidence/version。
2. **生成中可 retry**：`can_retry_classroom` 只看 milestone，不看课堂状态，课堂还在 `generating` 时就能解绑并重复生成。`public_snapshot` 的 `can_retry_classroom` 必须要求 `classroom_status` 为真实失败（`failed`）或 `ready` 但 gate 未通过；`generating`/`None` 不允许。`retry_classroom` 端点同样加载 ClassroomSession，拒绝 `generating`。
3. **emit 异常后 MissingGreenlet**：`submit_journey_attempt` 的 except 中 `db.rollback()` 后访问 `journey.id`，对象过期触发 500。进入 try 前缓存 `journey_id/attempt_id/user_id` 等标量；同样修复 `_apply_journey_classroom_gate` except 中 `session.id` 的写法（先缓存 session_id/journey_id）。
4. **pause/exit 可回退 completed**：`_set_status` 在锁外判断终态且 transition 未带 expected_version，可能把刚完成的旅程写成 paused/exited。`_set_status` 传入 `expected_version=journey.version`；JourneyConflict 时重新读取并返回 409 或最新快照；completed/exited 的终态判断在锁内复核。
5. **变式 claim TTL**：120s 短于前端 180s 生成超时。TTL 改为 240s，并保留生成完成/失败即释放。
6. **jrn_003 downgrade**：跨用户同键数据存在时恢复全局唯一会 UniqueViolation。downgrade 前检测重复 `idempotency_key`，存在则抛出明确 RuntimeError（提示先清理），不静默失败。

## P1 前端

7. **恢复卡判定**：`DialogView.restoreJourneyCard` 只认 status=active，且只要任何 journey 卡存在就放弃（不与 journey_id 比对），导致 paused/completed 旅程刷新后不可达、或旧卡压制最新旅程。改为：按 journey_id 比对；消息窗口没有该 journey 的最新卡时才渲染恢复卡；允许 active/paused（继续旅程）与 completed（查看报告）恢复。
8. **registry 卸载后死锁**：同一 journey 的最新卡卸载后，剩余旧卡永久 readOnly、停止轮询。registry 必须可重新认领：卸载时把 latest 交给仍挂载的实例；没有实例时清空；`isLatest` 需响应 registry 变化。补测试：两张卡→卸载最新→旧卡恢复可操作与轮询。

## 验证

- 后端相关 pytest 全绿，ruff 通过；新增测试覆盖 1–6。
- 前端 `pnpm test`、`pnpm typecheck`、`pnpm build` 全绿；新增测试覆盖 7–8。
