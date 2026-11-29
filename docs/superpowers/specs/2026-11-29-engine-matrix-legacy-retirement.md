# 双引擎矩阵与旧"对话编排层"清退分析

- 日期：2026-11-29
- 实验场：worktree `D:\mathesis-legacy-retire`，分支 `spike/legacy-orchestration-retirement`
- 基线：`main@8f79bc5`（PR #1 已合并）

## 1. 先分清三层（这决定"能删什么"）

| 层 | 内容 | 归属 | 可否退休 |
|---|---|---|---|
| **A. 对话编排层（旧）** | `kernel/precheck.py`（288 行）、`kernel/router.py` 的 `IntentRouter`/L0/L2/L2b/L3/shadow（约 700 行）、`agent_router.py` 的 legacy 分支（chat 1007–1259 / regenerate 2415–2485 / edit 2710–2760） | 仅旧引擎 | **可退休（P5）**；但必须先处理历史会话与旧测试 |
| **B. 领域内核（共享）** | `socratic_solver`（9989 行状态机）、`smart_quiz`、`guided_v4.knowledge`、`kernel/rag.py`、`services/kp_graph.py`、`learning/error/classroom` 服务 | 新旧共用 | **绝不能删**：新引擎的 `tutor.*`/`practice.*`/`knowledge.*` 就是调它们 |
| **C. 投影/协议层（共享）** | `_reply_events`、SSE 事件、envelope、前端 messageModel/MessageBubble、停止/幂等 | 新旧共用 | **不能删**：删了新旧一起死 |

> 一句话：**能退休的只有 A 层；B 层是"旧引擎的身体、新引擎的工具"，不是旧引擎本身。**

## 2. 旧编排层删除面（精确）

### 2.1 直接删除候选
- `services/api/app/kernel/precheck.py`（整文件，288 行）——情绪/考试/页面/错题本/变式的确定性预检。
- `services/api/app/kernel/router.py` 的 `IntentRouter` 类（172–859）、`SLASH_COMMANDS`（24–32）、`CONFIDENCE_*`（35–36）、L0/L2/L2b/L3 辅助与 `_shadow_eval_task`（~893+）、`get_intent_router`（869）。
- `agent_router.py` legacy 分支：chat 的 active-tutor 粘连 + precheck + `intent_router.route`（1007–1259）；regenerate 的 precheck+route（2469–2480）；edit 的 precheck+route（2740–2755）；顶部 `_variant_route_decision` 兼容别名（48–50）。
- 退休后 `chat` / `qa_rag` 作为"旧对话入口"的注册可评估下架（但 `socratic_solver`/`smart_quiz` **必须保留注册**，新引擎工具从 registry 取）。

### 2.2 必须保留
- `kernel/router.py` 的 `RouteDecision`（161–169）——新引擎 `_student_agent_decision` 仍返回它；建议退休时把它移到 `app/agent/contracts.py` 或 `kernel/contracts.py`。
- `kernel/precheck.py` 中被别处引用的两个函数：`detect_emotion`（`router.py:756`）、`count_emotion_streak`（`chat/main.py:382`）；`EMOTION_LABELS`（`router.py:153`）。要么迁移到 chat 域，要么随旧入口一起下架。

### 2.3 当前直接消费者（删除前必须处理）
| 消费者 | 引用 |
|---|---|
| `gateway/agent_router.py` | 3 处 `run_precheck` + 3 处 `get_intent_router().route`（chat/regenerate/edit） |
| `kernel/router.py` | `precheck.EMOTION_LABELS`、`precheck.detect_emotion` |
| `skills/chat/main.py` | `precheck.count_emotion_streak`、`router._PLATFORM_QUERY_RE` |
| 测试 | 12 个文件（`test_iter15_b7_precheck.py`、`test_iter19_l0_platform_query_guard.py`、`test_kernel.py`、`test_routing_demo_regressions.py`、`test_api_integration.py`、`test_error_book_intent.py`、`test_m1_fixes.py`、`test_m20_*` 等） |

`app/agent/**` 对旧编排层依赖 = **0 处 import**（只有 orchestrator 注释提到 `kernel/router.py`），新引擎边界干净。

## 3. "清除测试"方案（在 worktree 执行，不动 main）

### 阶段 R0（本 worktree 已做）
- 创建隔离 worktree；盘点依赖；加架构边界测试：
  - `app/agent/**` 禁止 import `app.kernel.precheck` / `IntentRouter` / `get_intent_router`；
  - `knowledge.retrieve` 禁止直接 import `app.kernel.rag`（必须走既有 guided_v4 工具箱）。
- 跑 `pytest tests/test_agent_architecture_boundary.py`：绿 = 新 Agent 不依赖旧编排层。

### 阶段 R1：行为级"断供测试"（不改生产代码）
- 在测试中 monkeypatch `run_precheck`、`IntentRouter.route` 为 `raise`，用 `student_agent` 会话跑一轮 chat；断言仍成功——证明新引擎路径不触碰旧编排。
- 用 `STUDENT_AGENT_ENABLED=1 PERCENT=100` 跑全量后端测试，统计 legacy 依赖测试失败清单（预期：12 个文件中与路由/预检相关的 case）。

### 阶段 R2：分支删除 spike（只在 worktree）
1. 把 `RouteDecision` 抽到独立模块；
2. 删除 `precheck.py` 与 `IntentRouter`；
3. 删除 `agent_router` 三处 legacy 分支；
4. 删除/改写 12 个旧路由测试；
5. 跑 `tests/test_agent_*`、`tests/security/`、`test_m2_chat_refactor`、guided_v4/knowledge 测试 → 必须全绿；
6. 起服务跑 8 个真实浏览器场景 → 必须全绿；
7. 记录失败 = 真正的"删除阻力清单"。

### 阶段 R3：生产清退条件（P5，非本 worktree）
- 新会话 100% `student_agent` 且稳定 ≥ 一个观察周期；
- 无活跃 legacy 会话（老会话自然结束/关闭/迁移）；
- 旧路由测试全部改写为新引擎契约测试；
- 回滚开关保留 ≥ 一个版本；
- 才允许合并删除 A 层。**B/C 层永远保留。**

## 4. 结论

- 现在**不能直接删**：历史会话仍绑定 legacy，且 12 个测试文件仍验证旧路由；直接删会让老会话打不开、CI 红。
- 但删除路径清晰、边界干净（`app/agent` 零依赖旧编排）。
- worktree 里可安全做 R1/R2；生产删除按 R3 条件执行。
- 最大隐性耦合是：新引擎的 `tutor.*` 仍委托 socratic（B 层），所以 B 层的模型通道问题会传导——这属于"共享内核"治理，不属于旧编排层删除范围。
