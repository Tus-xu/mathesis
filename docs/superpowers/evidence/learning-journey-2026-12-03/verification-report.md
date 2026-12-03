# 学习旅程修复验证记录（2026-12-03）

范围：只验证 `review-findings.md` 所列 P1 修复是否真实生效；本轮不修改业务代码。
分支：`feat/ai-learning-journey`（工作区已有实现改动，未提交）。
环境：Windows 11；Python `services/api/.venv/Scripts/python.exe`（3.12.13）；Node 22.23.2；pnpm 9.0.0。
数据库：迁移验证库 `math_arena_journey`；pytest 由 `tests/conftest.py` 固定使用 `test_math_arena`。
未启动或占用 8000/5176。

## 1. 后端测试

命令（在 `services/api`）：

```bash
.venv/Scripts/python.exe -m pytest \
  tests/test_journey_lifecycle_fixes.py tests/test_journey_practice.py \
  tests/test_journey_security.py tests/test_journey_classroom.py \
  tests/test_journey_chat_binding.py tests/test_learning_journey_service.py \
  tests/test_teaching_agent_entry.py tests/test_teaching_agent_engine.py \
  tests/test_m3_teacher_profile.py tests/test_teacher_grading_v2_workspace.py \
  tests/test_learning_ledger_migration.py tests/test_task_center.py -q
```

结果：

```text
[conftest] 测试库表结构已重建（干净起点）：76/76 张表
[conftest] 已复制 301/301 个知识点到测试库
143 passed, 2 warnings in 22.45s
EXIT=0
```

警告仅为 FastAPI 对 `research_gateway` 重复 Operation ID 的既有提示，与本轮旅程修复无关。

Ruff：

```bash
.venv/Scripts/python.exe -m ruff check \
  app/gateway/journey_router.py app/gateway/journey_practice_router.py \
  app/gateway/task_router.py app/services/learning_journey.py \
  app/services/task_runner.py app/models/task.py \
  app/skills/socratic_solver/main.py app/domains/classroom/stage_router.py \
  alembic/versions/jrn_003_task_idempotency_per_user.py \
  tests/test_journey_lifecycle_fixes.py tests/test_journey_practice.py \
  tests/test_journey_security.py tests/test_learning_ledger_migration.py \
  tests/test_m3_teacher_profile.py tests/test_teacher_grading_v2_workspace.py
```

```text
All checks passed!
```

门禁测试（`test_m3_teacher_profile.py`、`test_teacher_grading_v2_workspace.py`、
`test_learning_ledger_migration.py`）已包含在上述 143 passed 中，说明迁移头不再钉在旧 revision。

## 2. 迁移与数据库约束

命令（在 `services/api`）：

```bash
DATABASE_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:54329/math_arena_journey \
  .venv/Scripts/python.exe -m alembic upgrade head
```

输出与状态：

```text
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
jrn_003_task_idem_per_user (head)
```

说明：验证库在本轮开始前已处于 `jrn_003_task_idem_per_user`，因此 `upgrade head` 为幂等 no-op；
随后用 psql 直接核对数据库事实。主机无 `psql` 可执行文件，使用已运行的 `zxsy-postgres` 容器内 psql：

```bash
docker exec zxsy-postgres psql -U postgres -d math_arena_journey \
  -c "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint \
      WHERE conrelid='tasks'::regclass AND contype='u' ORDER BY conname;" \
  -c "SELECT to_regclass('public.learning_journeys'), to_regclass('public.journey_attempts');" \
  -c "SELECT column_name, data_type FROM information_schema.columns \
      WHERE table_name='learning_journeys' ORDER BY ordinal_position;"
```

真实输出摘要：

```text
          conname          |                def
---------------------------+-----------------------------------
 uq_tasks_user_idempotency | UNIQUE (user_id, idempotency_key)
(1 row)

 learning_journeys | journey_attempts
-------------------+------------------
 learning_journeys | journey_attempts

-- learning_journeys 共 20 列，包含 problem_image_ref/evidence/variant/attempt/report/version 等
```

结论：

- 全局唯一约束 `uq_tasks_idempotency_key` 已不存在；
- 复合唯一约束 `uq_tasks_user_idempotency (user_id, idempotency_key)` 已生效；
- `learning_journeys`、`journey_attempts` 均存在；
- Alembic 单一 head：`jrn_003_task_idem_per_user`。

## 3. 前端验证

命令（在 `frontend`）：

```bash
pnpm test
pnpm typecheck
pnpm build
```

结果：

```text
pnpm test:       Test Files 126 passed (126)
                 Tests 1280 passed (1280)
                 TEST_EXIT=0
pnpm typecheck:  TYPECHECK_EXIT=0
pnpm build:      ✓ built in 19.01s
                 BUILD_EXIT=0
```

本轮新增/扩展的前端回归覆盖 review-findings #15–#23：

- `frontend/test/journeyDialogSend.test.ts`：建议卡/澄清卡统一 journey>guided>skillStore 解析；
  关闭旅程后 guided 按现有 socratic 消息恢复；停止/重新生成后按会话恢复 active 旅程。
- `frontend/test/journeyCard.test.ts`：resume、classroom retry、多卡仅最新实例轮询、
  404/403 显示“旅程不可用”、radiogroup/aria、中文 reason、报告缓存失效、非 active 不可作答。
- `frontend/test/journeyDualView.test.ts`：`journey_id/return` 随路由变化重读、无 journey 不显示
  返回/完成、进入课堂调用 `/enter`、goHome 清空回执、MessageBubble 传 conversationId。

## 4. 针对性复现

### 4.1 第二题不复用旧 journey

测试：`test_journey_lifecycle_fixes.py::test_second_problem_pauses_previous_journey_and_creates_new`

断言事实：同 `tutor_session` 重复调用返回同一 journey 且保持 active；不同 `tutor_session`
创建新 journey，旧 journey 变 `paused`，同会话 active 数 == 1，最新旅程为新题。

### 4.2 pause → resume

测试：`test_journey_lifecycle_fixes.py::test_resume_endpoint_paused_to_active`
（服务层另有 `test_resume_only_from_paused_and_snapshot_can_resume`、
`test_resume_switches_back_and_pauses_current_active_journey`）

断言事实：`POST /api/journeys/{id}/resume` 返回 code 0、status=active、`can_resume=false`；
paused→active 版本 +1；active 重复恢复幂等；exited 恢复返回 `JourneyConflict`；
恢复旧旅程会把同会话其它 active 旅程置 paused，保持每会话唯一 active。

### 4.3 exit 后 attempts 409

现有测试 `test_journey_practice.py::test_attempt_requires_active_and_practicing` 覆盖了
paused / 未进入 practicing 的 409。针对任务要求的 `exit` 场景，本轮用真实 ASGI + test_math_arena
做了一次独立复现（不写业务代码）：

```text
EXIT 200 {'code': 0, 'data': {'status': 'exited', 'milestone': 'practicing', ...}}
ATTEMPT_AFTER_EXIT 409 {'code': 40900, 'error_key': 'JOURNEY_CONFLICT',
                        'message': '旅程已 exited，不能作答'}
DB_STATUS exited practicing None
ATTEMPT_ROWS 0
```

结论：退出后不能作答，且没有写入 attempt 行。

### 4.4 并发 attempts 只允许一次成功

测试：`test_journey_practice.py::test_concurrent_attempts_with_different_ids_only_one_succeeds`

断言事实：两个不同 `client_attempt_id` 并发提交，判答函数只被调用 1 次；
响应 code 排序为 `[0, 40900]`；落库 `journey_attempts` 恰好 1 行；旅程最终 completed。

### 4.5 variant 并发 claim

测试：`test_journey_practice.py::test_variant_concurrent_generation_claim_returns_409`
（另含 stale claim 回收与 CAS 冲突返回已落库赢家）

断言事实：TTL 内第二个生成请求返回 409「变式正在生成中」，出题内核只调用 1 次；
超过 120s 的旧 claim 可重新生成；CAS 冲突时返回并发请求已落库的变式。

### 4.6 kill switch 关闭不建旅程

测试：`test_journey_lifecycle_fixes.py::test_journey_disabled_socratic_creates_no_journey_or_card`

断言事实：`LEARNING_JOURNEY_ENABLED=0` 时 socratic 即使收到 `journey_mode=true` 也不发
`journey_status` 卡、不创建 journey。同一文件还覆盖：不推进既有 journey、classroom
create 不绑定 journey、classroom complete 拒绝写完成事实。

### 4.7 报告 guided 未完成不写已完成

测试：`test_journey_practice.py::test_report_guided_stage_uses_tutor_session_completion`

断言事实：仅有 `tutor_session_id` 但 `TutorSession.status != completed` 时，报告
`stages.guided.done=false` 且 `at=null`；真正完成后 `done=true` 且时间取
`TutorSession.completed_at`。

### 4.8 针对性测试汇总

```text
7 passed in 2.68s
```

（上述 7 个代表性用例；exit 场景由 4.3 的真实链路复现单独证明。）

## 5. 结论

| 验证项 | 结果 |
|---|---|
| 后端 12 个测试文件 | PASS（143 passed） |
| Ruff 改动文件 | PASS（All checks passed） |
| `alembic upgrade head`（math_arena_journey） | PASS（head=jrn_003_task_idem_per_user） |
| tasks 复合唯一约束 | PASS：`(user_id, idempotency_key)` |
| learning_journeys / journey_attempts | PASS：均存在 |
| 前端 pnpm test | PASS（126 files / 1280 tests） |
| 前端 pnpm typecheck | PASS |
| 前端 pnpm build | PASS（19.01s） |
| 7 项针对性复现 | PASS |

未发现阻塞失败。已知说明：

- 迁移验证库在验证前已处于 head，`upgrade head` 为 no-op；约束与版本已用 psql 直接核对。
- 主机无 psql，使用运行中的 `zxsy-postgres` 容器内 psql，连接的是同一 54329 实例。
- 本轮只新增本验证记录，未修改业务代码、未执行 git commit、未启动/占用 8000/5176。
