# 学生端单 Agent 能力与视觉验收报告（真实浏览器 + 真实模型）

- 日期：2026-11-29
- 分支：`feat/student-agent-kernel`
- 环境：真实后端 `:8000`（`STUDENT_AGENT_ENABLED=1 PERCENT=100`）+ 前端 dev `:5176`（真实 API），系统 Chrome，1440×900，真实密码登录（httpOnly cookie）。
- 模型：`deepseek-v4.1-flash` / `doubao-seed-2.0-mini`（火山方舟，原生 function calling）。
- 证据：`frontend/e2e/visual_acceptance/<scenario>/`（四态截图 + console-errors.json）。

## 结论：能力不只是“能跑”

| 场景 | 结果 | 证据/说明 |
|---|---|---|
| G01 引导起步 | PASS | 引导式提问、不直接泄答案、无 console 致命错误 |
| KB 真实检索 | **PASS** | 模型调用 `knowledge.retrieve`，回答含求根公式原文 + 出处《一元二次方程求根公式讲义》【N】；底层=既有 `guided_v4.knowledge` |
| 知识图谱前置查询 | **PASS** | 模型调用 `knowledge.prerequisites`（底层 `kp_graph`），返回「因式分解(置信度0.9)、实数运算(0.7)」，与种子图谱边一致 |
| 高强度多轮（连续 6 轮） | **PASS（修复后）** | 上下文连续（判别式→举例→总结→因式分解→变式），末轮真实出题；无“服务繁忙” |
| 变式出题 | **PASS** | `practice.generate_variant` 委托 `smart_quiz`，产出真实选择题（含选项、只给提示） |
| G03 工具进度面板 | PASS | “工具进度 1 项”折叠条正常；无证据时诚实说明 |
| G12 无白屏/韧性 | PASS | chunk 兜底可恢复，最终真实首页渲染 |
| 图谱页面 `/me?tab=graph` | PARTIAL | 页面正常渲染，但显示“暂无知识点数据”——该生无练习/掌握记录；agent 图谱工具本身已验证可用 |

## 旧引擎 vs 新引擎 同题对比（同一 prompt）

| 引擎 | 首轮回复（解方程 x²-5x+6=0 求提示） | 工具 |
|---|---|---|
| legacy socratic | 一张短卡 + 一句“想清楚可用哪种方法求解。” | 无 |
| student_agent | 结构化两步引导（求根公式/因式分解二选一，邀请说思路） | 按需 |

定性结论：新引擎首轮更贴近“引导思考”，并能在后续轮次跨能力调用（知识库/图谱/学情/出题）；旧引擎受固定状态机与规则链限制。

## 真实运行中发现并修复的缺陷（单测发现不了）

1. **tool schema 双重包装 → provider 400**：`all_schemas` 已含 `{type,function}`，provider 再包一层。修复：loop 传内层 `{name,description,parameters}`。
2. **工具结果含 `FocusRef` → `json.dumps` TypeError 断流**：6 轮对话中“出一题”触发了 socratic 委托，返回的 `FocusRef` 让 `_sse` 抛 `TypeError`，整条 SSE 断流、前端显示“服务繁忙”。修复：`_result_event` 统一 JSON-safe（Pydantic→model_dump）、`_sse` 加 `default=str` 兜底、tutor 返回 `focus.model_dump()`。**这是“高强度对话”真实稳定性的关键修复。**
3. **变式出题曾空回复**：此前未实现出题工具。修复：新增 `practice.generate_variant`，委托既有 `smart_quiz`，转交真实题卡。
4. **无证据的掌握度断言**：图谱回答曾出现“你已经掌握了…”。修复：系统提示加入证据纪律（无 `learner.get_profile` 数据不得声称已掌握、引用只来自真实切片）。

## 复用既有底层（未另造）

- 知识库/知识图谱工具集 = `app/skills/socratic_solver/guided_v4/knowledge.py`（RAG+图谱取证、RRF、覆盖度、degraded）。新增 Agent 工具只做适配，并给它补了 `uploader_allowlist` 跨用户隔离（此前无 owner 过滤）。
- 图谱 = `app/services/kp_graph.py`（与引导回溯同一套 approved 前置边）。
- 出题 = `smart_quiz` 执行器；引导 = `socratic_solver` 执行器（委托，不重写 9989 行）。

## 尚存 / NOT VERIFIED

- 图谱页面依赖真实练习/掌握数据，当前该生为空；agent 图谱工具已验证。
- 移动端 390×844 视觉未跑。
- 出题质量（唯一性/可解性/答案正确）未做程序化校验（依设计本期不复算）。
- 完整 G02/G04–G11/G13–G18 语义场景仍未逐条视觉化，仅覆盖上述 8 条。

## 回归

- 后端：Agent/工具/循环/隔离/guided_v4/m2 相关测试全绿（见提交记录）。
- 前端：Vitest 全绿；`pnpm typecheck` 通过（P3 时）。
- Alembic 单 head。
