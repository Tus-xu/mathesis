# 学习旅程垂直切片 · 最终报告（2026-12-03）

## STATUS

**VERTICAL SLICE COMPLETE（真实闭环）**，不是 M5 全量发布门通过。
文字题完整链 + 图片题识别/引导链已真实跑通；首轮 P0 课堂换题已修复；剩余 P2 排版项与未覆盖矩阵见下。

## SCOPE

- 分支：`feat/ai-learning-journey`（本地，未推送）。
- 模块：学生端对话入口、`teaching_agent_v1` 引导（复用）、journey 领域、课堂绑定/金标门/完成回执、变式/服务端判答/报告、任务幂等、RAG 主体 ACL、kb scope、学生端 UI。
- 未改：教师端/科研端、guided_v4 兼容代码、消息表/SSE/Agent runtime/模型 provider。

## CHANGED

- 新增：`learning_journeys`/`journey_attempts` 模型与 `jrn_001`；课堂题目一致性门；变式/判答/报告 API；journey 卡片与恢复卡；盲测驱动。
- 迁移：`jrn_001_learning_journey`、`jrn_002_textbook_shared_meta`、`jrn_003_task_idempotency_per_user`（均已在 `math_arena_journey` 应用，单 head）。
- 安全：任务幂等 `(user_id, idempotency_key)`；RAG viewer ACL + fallback 过滤；kb scope 交集；课堂/旅程 owner 校验；答案后置。
- 修复轮次：首轮 17 项复核 + 第二轮 6 项 + 盲测发现 5 项（D1–D5）均已修复或记录。

## VERIFIED

| 项 | 命令/证据 | 结果 |
|---|---|---|
| 后端旅程/课堂/安全/聊天/TA/任务/引导 | `pytest` 12 文件 | **224 passed** |
| 后端 lint | `ruff check` 改动文件 | All checks passed |
| 迁移 | `alembic upgrade head`（math_arena_journey） | head `jrn_003_task_idem_per_user`；`tasks` 复合唯一约束 |
| 前端全量 | `pnpm test` | **126 files / 1287 tests passed** |
| 前端类型/构建 | `pnpm typecheck` / `pnpm build` | 通过（16.51s） |
| 文字题盲测 | V00–V13 | 引导→课堂 8 页→完成→返回→变式→错答→错题→报告 |
| 图片题盲测 | V14–V18 | OCR 识别→journey→引导完成→暂停/恢复/退出；`problem_image_ref` 已落库 |
| 非旅程回归 | V19 | 无 journey 卡、无额外请求 |
| 跨用户隔离 | B 读 A journey/classroom/attempt | 404 / envelope 40400，无数据 |
| 答案保护 | variant API/前端/DB | 作答前无 answer/analysis；提交后才返回 |
| 幂等 | attempt/事件/课堂完成 | 键唯一；退出后 409；重复完成返回首次时间 |

## EVIDENCE

- 逐图：`final/V00`–`V19`（30 张 1440×900），`visual-review.md` 逐张记录。
- 原始运行：`run/`（未提交，含完整截图、DOM/console JSON、driver 状态）。
- 复核与修复：`review-findings.md`、`review-findings-2.md`、`verification-report.md`、`verification-report-2.md`。
- 验收矩阵：`acceptance-matrix.md`（PASS/PARTIAL/BLOCKED）。
- 设计/计划：`docs/superpowers/specs/2026-12-03-ai-learning-journey-design.md`、`docs/superpowers/plans/2026-12-03-ai-learning-journey.md`。

## FAILURES / 未覆盖

- 12 题多领域盲测矩阵、合法多解/看答案/换题/同题追问、移动端 390×844、键盘/读屏、TTS/互动逐项、多 worker/断线重连、性能 SLO 未执行 → PARTIAL/BLOCKED。
- 课堂密集页需页内滚动；教材标签重复；plot2d 图例原始表达式；图片会话标题泛化（P2）。
- 变式 `kp=custom` 不写 mastery，BKT/FSRS 未产生可验证变化（符合“无证据不造掌握”）。
- 多 worker lease/fencing 与全量 ACL 逐调用方不在本轮。

## NEXT INTERNAL ACTION

1. 用 12 道多领域未见题执行 M5 矩阵，补移动端/键盘/读屏与课堂 TTS/互动。
2. 按 P2 清单做紧凑排版、citation 去重、图例格式化、图片会话标题。
3. 在隔离多 worker 环境补 task lease/fencing 与断线重连。
4. 用户确认后推送分支并开 PR；本报告不宣称发布许可。
