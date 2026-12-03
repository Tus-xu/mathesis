# 学习旅程首轮独立复核缺陷（2026-12-03）

以下为独立复核确认的必修项。修复时必须补对应回归测试；不得只改 UI 掩盖服务端事实。

## P1 后端

1. **迁移头常量**：`jrn_002_textbook_shared_meta` 才是唯一 head，`test_m3_teacher_profile.py`、`test_teacher_grading_v2_workspace.py`、`test_learning_ledger_migration.py` 仍钉在 `jrn_001`，4 个门禁测试失败。改为从 `alembic ScriptDirectory.get_heads()` 派生或钉到当前 head；后续新增迁移同步。
2. **任务幂等全局唯一**：`tasks.idempotency_key` 迁移仍是全局 UNIQUE；`task_router` 的 `u:{user_id}:` 前缀破坏旧任务重试且截断 160。改为 additive 迁移 `jrn_003`：删除 `uq_tasks_idempotency_key`，建立 `uq_tasks_user_idempotency (user_id, idempotency_key)`；ORM `Task` 同步；`task_router` 使用原始 key；`create_task` 查询带 user_id，并在 IntegrityError 时回查同用户同键返回既有任务。butler 路径无需改 key。
3. **第二题复用旧 journey**：`create_journey` 只要同会话有 active 就复用。新题（tutor_session_id 不同且旧 journey 已绑定 tutor_session）必须把旧 active 旅程置 `paused`，再创建新旅程；同 tutor_session 重复调用仍幂等。
4. **暂停不可恢复**：新增 `POST /api/journeys/{id}/resume`（仅 paused→active），快照增加 `can_resume`；前端显示“继续旅程”。暂停后所有推进动作仍不可执行。
5. **进入课堂未记录**：新增 `POST /api/journeys/{id}/enter`（active + classroom_ready/in_classroom → in_classroom），前端进入课堂页时调用；报告可区分“已进入未完成”和“从未打开”。
6. **课堂失败卡死**：旅程绑定课堂后若金标门失败，`classroom_session_id` 永久占用且无法重试。新增 `POST /api/journeys/{id}/classroom/retry`：仅当 active、milestone=classroom_pending、未完成时解绑旧 session（`classroom_session_id=None`）并回到 `guided_completed`，快照增加 `can_retry_classroom`；前端显示“重试课堂”。课堂 `regenerate_slide` 成功后应重新评估金标门（至少对失败页恢复后能回到 ready）。
7. **apply_after_guided 竞争降级**：`advance_after_guided` 读 milestone 后再加锁，可能把课堂已 ready 的旅程降回 guided_completed。用 `expected_version` CAS；冲突时返回最新旅程，不降级。
8. **kill switch 不完整**：`LEARNING_JOURNEY_ENABLED=0` 时 socratic 不创建 journey/卡片、`create_session` 不绑定 journey、`complete` 不写完成。只关闭旅程，不影响原引导。
9. **原图未保存**：`_new_problem` 创建 journey 时传 `problem_image_ref={"file_ids": [...], "sha256": ...}`。
10. **evidence 为空**：课堂金标门回执时写入 `journey.evidence.classroom_gate`（ready/reason/citations/verification_overall）；报告 caveats 才能真实说明降级。

## P1 练习/判答

11. **退出后仍可作答**：attempts 必须要求 `status=active` 且 `milestone=practicing`；先 `SELECT ... FOR UPDATE` 锁行并复核，再判答/写错题/推进；并发不同 `client_attempt_id` 只允许一次成功，第二次 409。
12. **事件失败吞掉作答**：先 commit attempt/错题/journey 状态，再 emit 学习事件；emit 失败只记 warning，不回滚已完成作答。
13. **变式并发生成**：生成前用旅程行锁 + `evidence.variant_generating_at`（120s TTL）claim；已有 claim 返回 409「生成中」；生成完成后 CAS 落库；并发失败时返回已落库变式。
14. **报告引导阶段失真**：guided 阶段 done 必须基于真实 `TutorSession.status=completed`（查库），不能用 `tutor_session_id is not None`；时间用 `TutorSession.completed_at`，未知则 null。

## P1 前端

15. **建议卡/澄清绕过旅程**：`DialogView.onSuggest`、`sendText`（clarify）必须走与 `onSend` 相同的 journey>guided>skillStore 解析并携带 `journey_mode/journey_id`。
16. **关闭旅程后的 guided 状态**：关闭 journey 时若当前会话是 socratic/有 socratic 消息，guided 应恢复为开（或给出显式继续入口），不能静默断开进行中的引导；`hasSocraticMessage` watch 在 journey 关闭后重新评估。
17. **DualView 路由残留**：`journey_id/return` 必须随 `route.params.sessionId`/`route.query` 变化重读；无 journey_id 的课堂不得显示完成/返回按钮；进入带 journey 的课堂时调用 `POST /journeys/{id}/enter`；`goHome` 清空残留。
18. **多卡并发轮询**：同一 journey 的多张 `journey_status` 卡只允许最新一张轮询和可操作，旧卡折叠为只读摘要并停止轮询（模块级 registry，按 journey_id 记录最新实例；卸载时释放）。404/403 停止轮询并显示“旅程不可用”。
19. **报告缓存失效**：生成变式/提交作答/完成课堂/刷新快照后清空 `report` 缓存；重新打开必须重新请求。
20. **可访问性**：选项容器 `role=radiogroup`，选项 `role=radio` + `aria-checked`；自由作答 textarea 有 `aria-label`；reason/error/verdict 使用 `role=status`/`aria-live=polite`；答案与解析提交后才进入 DOM。
21. **reason 中文兜底**：`onPrepare` 等本地写入的中文 reason 直接显示，不再落到“状态更新中”；识别 `classroom_status=generating/failed` 与中文文本。
22. **卡片恢复**：对话加载/重新生成/停止后调用 `GET /journeys/by-conversation/{cid}`；若消息流没有 journey_status 卡但有 active journey，在输入区上方渲染一张恢复卡（同一组件，传 conversationId），避免旅程“消失”。
23. **DualView 消息卡会话 ID**：MessageBubble 使用处传入 `conversationId`，保证课堂内旅程卡“返回原对话”正确。

## 验证要求

- 后端：`pytest` 相关子集全绿；新增测试覆盖第 1–14 条；在 `math_arena_journey` 执行 `alembic upgrade head` 并验证复合唯一约束。
- 前端：`pnpm test`、`pnpm typecheck`、`pnpm build` 全绿；新增测试覆盖 15–23。
- 不得修改非旅程功能行为；不得提交密钥。
