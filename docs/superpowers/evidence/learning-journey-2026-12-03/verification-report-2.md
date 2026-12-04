# 学习旅程第二轮修复验证记录（2026-12-03）

范围：只验证 `review-findings-2.md` 所列 P1（后端 1–6、前端 7–8）修复是否真实生效；
本轮不修改业务代码、不执行 git commit、未启动或占用 8000/5176。
分支：`feat/ai-learning-journey`（工作区已有实现与回归测试改动，未提交）。
环境：Windows 11；Python `services/api/.venv/Scripts/python.exe`（3.12.13）；pytest 9.1.1；
pytest 由 `tests/conftest.py` 固定使用 `test_math_arena`（76/76 张表、301/301 知识点）。
Ruff 0.17.6。

## 1. 后端测试

命令（在 `services/api`）：

```bash
.venv/Scripts/python.exe -m pytest \
  tests/test_journey_lifecycle_fixes.py tests/test_journey_practice.py \
  tests/test_journey_security.py tests/test_journey_classroom.py \
  tests/test_journey_chat_binding.py tests/test_learning_journey_service.py \
  tests/test_teaching_agent_entry.py tests/test_task_center.py -q
```

结果：

```text
[conftest] 测试库表结构已重建（干净起点）：76/76 张表
[conftest] 已复制 301/301 个知识点到测试库
107 passed in 19.82s
EXIT=0
```

Ruff（本轮改动的全部 Python 文件，含新增测试与迁移）：

```bash
.venv/Scripts/python.exe -m ruff check \
  app/domains/classroom/stage_router.py \
  app/gateway/journey_practice_router.py app/gateway/journey_router.py \
  app/gateway/task_router.py app/models/task.py \
  app/services/learning_journey.py app/services/task_runner.py \
  app/skills/socratic_solver/main.py \
  tests/test_journey_practice.py tests/test_journey_security.py \
  tests/test_learning_ledger_migration.py tests/test_m3_teacher_profile.py \
  tests/test_teacher_grading_v2_workspace.py tests/test_journey_lifecycle_fixes.py \
  alembic/versions/jrn_003_task_idempotency_per_user.py
```

```text
All checks passed!
```

## 2. 定向复现

命令（在 `services/api`）：

```bash
.venv/Scripts/python.exe -m pytest \
  "tests/test_journey_lifecycle_fixes.py::test_mark_ready_true_keeps_in_classroom_milestone" \
  "tests/test_journey_lifecycle_fixes.py::test_mark_ready_true_keeps_classroom_ready_milestone" \
  "tests/test_journey_lifecycle_fixes.py::test_can_retry_classroom_requires_failed_or_gate_failed" \
  "tests/test_journey_lifecycle_fixes.py::test_retry_endpoint_rejects_generating_classroom" \
  "tests/test_journey_lifecycle_fixes.py::test_set_status_rejects_stale_pause_after_concurrent_completion" \
  "tests/test_journey_lifecycle_fixes.py::test_set_status_is_idempotent_and_locks_out_terminal" \
  "tests/test_journey_lifecycle_fixes.py::test_pause_endpoint_returns_409_after_concurrent_completion" \
  "tests/test_journey_practice.py::test_attempt_commit_survives_event_bus_failure" \
  "tests/test_journey_practice.py::test_variant_concurrent_generation_claim_returns_409" \
  "tests/test_journey_practice.py::test_variant_claim_within_extended_ttl_still_blocks" \
  "tests/test_journey_practice.py::test_variant_stale_claim_is_reclaimed" \
  "tests/test_journey_lifecycle_fixes.py::test_jrn_003_downgrade_aborts_before_ddl_when_cross_user_duplicates" \
  "tests/test_journey_lifecycle_fixes.py::test_jrn_003_downgrade_restores_global_unique_without_duplicates" \
  -v
```

```text
13 passed in 5.31s
EXIT=0
```

### 2.1 mark_classroom_ready after enter 不回退（复核-2 #1）

- `test_mark_ready_true_keeps_in_classroom_milestone`：真实 DB 旅程先 `classroom_ready` →
  `enter_classroom` 进入 `in_classroom`，再次 `mark_classroom_ready(ready=True)` 后 milestone
  仍为 `in_classroom`，version +1（gate evidence 仍更新），`classroom_gate.ready=True`。
- `test_mark_ready_true_keeps_classroom_ready_milestone`：已在 `classroom_ready` 时重复 ready
  回执保持 milestone，仅刷新 `classroom_gate.citations`。
- 代码事实：`mark_classroom_ready` 只在 milestone 不属于
  `{classroom_ready, in_classroom}` 时升级，`in_classroom` 不会被写回。

### 2.2 generating 时 can_retry=false 且 retry 409（复核-2 #2）

- `test_can_retry_classroom_requires_failed_or_gate_failed`：`public_snapshot` 在
  `classroom_status="generating"` 与 `None` 时 `can_retry_classroom=false`；仅
  `failed` 或 `ready` 且 `classroom_gate.ready is False` 时为 true；`ready` 但无失败
  gate 证据时仍为 false。
- `test_retry_endpoint_rejects_generating_classroom`：真实 ASGI 请求
  `POST /api/journeys/{id}/classroom/retry` 在课堂 `generating` 时返回 **409**
  （message 含 `generating`），旅程仍绑定该课堂、milestone 保持 `classroom_pending`；
  课堂改为 `failed` 后同一端点返回 code 0 并解绑。
- 代码事实：`retry_classroom` 行锁内加载 `ClassroomSession.status`，`generating` 抛
  `JourneyConflict`。

### 2.3 emit 异常返回 200 且作答已落库（复核-2 #3）

- `test_attempt_commit_survives_event_bus_failure`：真实 ASGI + 真实 test DB。事件总线在
  `emit` 内先开启一个真实事务，再用独立会话观察：`journey_attempts` 恰 1 行、
  旅程 status=completed、milestone=completed（证明 emit 前已 commit），随后抛
  `RuntimeError`。端点仍返回 `code=0`（HTTP 200）、`verdict=correct`；旅程最终
  completed 且 attempt verdict 保留。
- 代码事实：emit 前缓存 `journey_pk/attempt_pk/user_pk/kp_code` 标量，先 `commit`
  作答/错题/状态，再 best-effort emit；异常仅 `rollback` 事件事务，不再访问过期 ORM
  对象（消除 MissingGreenlet/500）。
- 课堂侧 `_apply_journey_classroom_gate` 同样在 rollback 前缓存 `session_id`，由
  `test_journey_gate_exception_after_rollback_does_not_raise` 覆盖。

### 2.4 completed 后 pause/exit 409（复核-2 #4）

- `test_set_status_rejects_stale_pause_after_concurrent_completion`：A 持有旧 version，
  B 先并发完成；A 的 `set_status(paused, expected_version=旧)` 抛 `JourneyConflict`，
  终态仍为 completed。
- `test_set_status_is_idempotent_and_locks_out_terminal`：重复 pause 幂等（version 不变）；
  completed 后 `set_status(paused)` 抛 `JourneyConflict`。`_TERMINAL_STATUSES` 同时
  覆盖 completed 与 exited。
- `test_pause_endpoint_returns_409_after_concurrent_completion`：真实 HTTP `POST /pause`
  在并发完成后返回 **409 / JOURNEY_CONFLICT**，DB 仍为 completed。
- 任务要求的 `exit` 场景：`exit_journey` 与 `pause_journey` 共用 `_set_status`，持久测试
  仅显式覆盖 pause 端点；本轮另用临时 ASGI 定向测试（运行后删除，不写入仓库）验证：
  completed 后 `POST /api/journeys/{id}/exit` 返回 **409 / JOURNEY_CONFLICT**，
  DB status 仍为 completed。`1 passed in 2.50s`。

### 2.5 variant claim TTL=240s（复核-2 #5）

- `test_variant_claim_within_extended_ttl_still_blocks`：claim 为 180s 前时仍返回
  409「生成中」，出题内核调用次数 0（覆盖前端 180s 生成超时窗口）。
- `test_variant_stale_claim_is_reclaimed`：断言
  `_VARIANT_CLAIM_TTL_SECONDS == 240`；超过 240s 的 claim 可重新生成并清掉旧 claim。
- `test_variant_concurrent_generation_claim_returns_409`：真实并发请求下第二次 409，
  生成内核只调用 1 次；成功后 evidence 中 `variant_generating_at` 已释放。

### 2.6 jrn_003 downgrade 重复键明确失败（复核-2 #6）

- `test_jrn_003_downgrade_aborts_before_ddl_when_cross_user_duplicates`：加载真实迁移
  模块，注入返回 `["dup-key"]` 的 bind；`downgrade()` 抛
  `RuntimeError(match="cross-user duplicates")`，且 **DDL 列表为空**（检测先于任何
  drop/create），首条 SQL 为 `GROUP BY idempotency_key`。
- `test_jrn_003_downgrade_restores_global_unique_without_duplicates`：无重复时正常
  drop `uq_tasks_user_idempotency`、create `uq_tasks_idempotency_key (idempotency_key)`。

## 3. 前端验证

### 3.1 定向 journey 测试

命令（在 `frontend`）：

```bash
pnpm vitest run test/journeyCard.test.ts test/journeyDialogSend.test.ts \
  test/journeyDualView.test.ts test/journeyPayload.test.ts
```

```text
Test Files  4 passed (4)
Tests       53 passed (53)
Duration    5.04s
```

覆盖复核-2 #7（DialogView 恢复卡）：`journeyDialogSend.test.ts` 328–421 行按
`journey_id` 比对、paused/completed 可恢复、exited 不恢复、其它 journey 旧卡不压制
最新旅程、消息流出现该 journey 的卡后恢复卡退场；覆盖复核-2 #8（registry 重新认领）：
`journeyCard.test.ts` 367–444 行“最新卡卸载后旧卡重新认领 registry，恢复可操作与轮询”、
“卸载非最新卡不影响最新卡”。

### 3.2 全量前端门禁

命令（在 `frontend`）：

```bash
pnpm test
pnpm typecheck
pnpm build
```

```text
pnpm test:       Test Files 126 passed (126)
                 Tests      1286 passed (1286)
                 Duration   59.01s
pnpm typecheck:  EXIT=0（vue-tsc --noEmit 无输出）
pnpm build:      ✓ built in 50.75s
                 EXIT=0
```

## 4. 结论

| 验证项 | 结果 |
|---|---|
| 后端 8 个测试文件 | PASS（107 passed） |
| Ruff 改动文件（含新增测试/迁移） | PASS（All checks passed） |
| 定向复现 13 用例 | PASS（13 passed） |
| completed 后 exit 409（临时 HTTP 定向复现） | PASS（1 passed，临时文件已删除） |
| 前端定向 journey 4 文件 | PASS（53 passed） |
| 前端 pnpm test | PASS（126 files / 1286 tests） |
| 前端 pnpm typecheck | PASS |
| 前端 pnpm build | PASS（50.75s） |

复核-2 后端 1–6、前端 7–8 均有对应回归测试并通过；未发现阻塞失败。
说明：

- 本轮只做验证并新增本记录，未修改业务代码、未 git commit、未重启/占用 8000/5176。
- 复核-2 #4 的持久回归测试显式覆盖 pause 端点；exit 与 pause 共用 `_set_status`，
  本轮用临时 ASGI 测试补证后删除，仓库无临时文件残留。
- `jrn_003 downgrade` 复核使用迁移模块级单测（注入重复键 bind），断言“先检测、
  后 DDL”，未在共享数据库上实际执行 downgrade。
