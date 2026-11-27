# Mathesis 学生端引导式解题 · 黑箱视觉验收工作流 v2

日期 2026-11-27。依赖[架构与产品契约 v4](2026-11-27-guided-agent-platform-design-v4.md)。本文替代 v1 验收工作流中与 v4 冲突的条款。**所有验收一律黑箱**：真实浏览器 → 公开 API → 真实模型 → 真实数据库；不调用内部 eval 接口、不直接写 DB 注入答案、不用 mock 证明链路、不复用上一次 run 的会话/缓存。

## 1. 红线

1. **禁止离线教学脚本**：生产代码不得按题号/题干/题型分支，不得预置学生话术、预置步骤、预置答案。引擎对没见过的题必须工作。
2. **禁止题目白名单**：三个文字题和一道大题只是抽样。G2 必须跑批量回归；最终大题只作为“最后一道没见过的题”。
3. **禁止注入**：测试脚本不得在开场写 `solution_belief`、不得调用 `_solve_verified`、不得把题面/答案直接写入 session；只能像学生一样输入/上传、点选、提问、拖动。
4. **禁止假证据**：截图必须是真实运行；不得复用旧截图、不得字节重复、不得用 mock 截图冒充 live。
5. **改代码者不得独自批准**：功能、视觉、数学/知识分别由独立子代理评审；主代理只做最终决策。

## 2. 角色与编排

- **Lead**：固定 Git 现场、构建、测试数据、Gate 汇总与返工决策。
- **Backend Builder**：`guided_v4` 编排/状态/job/RAG 适配/图形扩展。
- **Frontend Builder**：等待/插问/恢复/桥接卡、thinking 状态、圈画坐标、conic 交互。
- **Functional QA**：真实浏览器逐状态操作，产出截图链、trace、快照/DB 证据。
- **Visual QA**：逐张开图，对照既有学生端视觉基线；检查间距、层级、公式换行、焦点、移动端触控。
- **Math/Knowledge QA**：按当前「模型自洽」口径核对——不要求 SymPy/交叉验证；核对教材引用、KG 路径、泄题边界，并记录模型数学准确率 caveat（不作为阻塞门禁）。
- **Artifact QA**：核对截图/快照/请求/DB 是否同一 run；拒绝复用证据。

并行 lane 使用独立 `BrowserContext`、独立测试账号/会话、独立 run namespace。故障/性能 lane 与实模 lane 隔离，避免拖慢延迟测量。

## 3. Gate

| Gate | 工作 | 完成凭证 |
|---|---|---|
| G0 现场、契约、基线 | 清点目标文件/消费者/测试；固定端口与进程；登记 fixture；验证模型/视觉能力；跑基线单测与旧页面截图 | 基线清单、端口/版本/命令、旧版截图、fixture SHA、模型能力矩阵、基线测试结果 |
| G1 内核与接口 | 实现 v4 状态机、异步 job、预算、插问、回溯工具、圈画、图形；单测/集成；浏览器最小纵切 | 首卡/等待/插问/恢复/桥接/完成可在当前构建操作；真实 API/DB 证据 |
| G2 并行视觉、故障、批量 | 文本 lane、图片 lane、插问 lane、长输出 lane、故障 lane、批量回归并行；每场景截图链 | 每场景初始/操作/结果/恢复截图 + trace + 快照/DB 查询 + 批量报告 |
| G3 最终大题 | **最后跑**。冻结构建；新隔离账号/会话；上传用户原图；普通学生路径完成两问；拖动动态图 | 原图 SHA、两段链路、跨段消费证据、真实延迟、视觉/数学/知识检查 |
| G4 汇总与独立验收 | 功能/视觉/数学分别签结论；修复后重跑受影响 Gate；改渲染器/主链后用新构建重跑 G3 | 验收矩阵、变更范围、命令、证据索引、已知限制 |

## 4. 实际运行方法

### 4.1 环境

当前已核验：8000 API、5176 前端、PG 54329、Redis 6379 运行；8100/8200/8300 未起（本轮不需要）。前端默认 live（`VITE_USE_MOCK` 未开）。

模型：

- 前台决策/后台求解：`deepseek-v4.1-flash`（Ark OpenAI 兼容端点）。
- 视觉 OCR/圈画判定/图形复核：`doubao-seed-2.0-mini`（已实测图片被真实编码）。
- 端点与密钥只放本地未跟踪环境变量；不得写入源码、文档、日志、截图。

后端测试使用 `services/api/.venv/Scripts/python.exe`（本机 `uv` 不在 PATH；记录该偏差）。API 启动：

```powershell
$env:ARK_BASE_URL='https://ark.cn-beijing.volces.com/api/coding/v3/chat/completions'
$env:ARK_MODEL='deepseek-v4.1-flash'
$env:ARK_MODEL_MINI='doubao-seed-2.0-mini'
$env:VISION_BASE_URL=$env:ARK_BASE_URL
$env:VISION_MODEL='doubao-seed-2.0-mini'
# ARK_API_KEY / VISION_API_KEY 从本地未跟踪文件注入，不在此展示
services\api\.venv\Scripts\python.exe services\api\run_server.py
```

前端：

```powershell
pnpm -C frontend dev
pnpm -C frontend typecheck
pnpm -C frontend test
pnpm -C frontend build
```

后端：

```powershell
services\api\.venv\Scripts\python.exe -m pytest -q services\api\tests\test_socratic_solver.py
services\api\.venv\Scripts\python.exe -m ruff check services\api\app\skills\socratic_solver
```

### 4.2 浏览器

- Chromium（Playwright 1.48.2），1500×980、DPR 1、浅色主题、固定时区/字体。
- 真实登录：UI 走演示学生 `13800001001` + 本地 DEV_SMS_CODE（从 `.env` 读取，不打印）。
- 每个 case 新建 conversation/tutor session；不复用历史登录态。
- 等待渲染用语义定位/状态断言，禁止固定 `sleep` 假造速度；trace 只对关键场景定向开启。

### 4.3 证据目录

`docs/superpowers/evidence/guided-v4/runs/<run_id>/`：

```
<case_id>/
  01-initial.png
  02-action.png
  03-result.png
  04-recovery.png      # 适用时
  trace.zip            # 关键场景
  state.json           # 脱敏快照/请求/DB 查询摘要
  notes.md             # 实际延迟、失败、降级
manifest.json          # case/build/browser/session/event sequence/fixture SHA
```

截图必须带 `run_id/case_id` 标注；同一 run 的截图、trace、快照、DB 查询相互对应。旧 v2/v4/v5 证据不得复用；已知字节重复的证据不得再作为独立证据。

## 5. Lane 与场景

| Lane | 操作 | 必须看到 |
|---|---|---|
| A 纯文字简单 | 输入无附件短题，完成读题/作答/完成 | 2–4 动作；无图片；词块标注可用；引用/学情正确 |
| B 纯文字中档 | 输入中档题，故意选错一次，再问一个概念 | 选错必回溯；提问先答后恢复；不消耗步数；刷新恢复 |
| C 纯文字难题 | 输入难题，观察步数与收束 | 10–15 动作（或更少且有证据）；不超 15；收束不假装完成 |
| D 图片/圈画 | 上传印刷题图，圈对/圈错/圈空白，删除重选 | 原图坐标正确；正负对照判定不同；刷新恢复草稿 |
| E 异步等待 | 慢题：读题先出；学生完成读题时 belief 未齐 | 真实阶段/耗时；可插问/留言；就绪后按钮；不假进度 |
| F 插问/知识缺口 | 引导中问“离心率怎么求”；连续两问 | `paused_for_question`；回答带引用；回溯卡 3 层；按钮恢复；不自动拉回 |
| G 长输出/截断 | 注入慢/截断/空 JSON/限流；难题开思考 | 不白屏；无原始 reasoning；有一次有界修复；诚实降级 |
| H 上下段大题 | 两小问题：完成上段→桥接→下段 | 桥接携带 claim/定义域/图状态；下段不重复读题；总步数 ≤15 |
| I 批量回归 | ≥12 道不同题（目标 ≥20） | 同一引擎；无题目专用分支；知识动作有 citations；预算不超限 |
| J 最终大题 | 2014 浙江理 21 原图，最后跑 | 两段、动态图切线/垂线/距离、真实延迟、动态图数学真值；模型结论按自洽口径记录准确率 caveat |

### 5.1 最终大题执行

1. 冻结构建；新隔离账号；新 conversation；冷缓存/新 run namespace。
2. 通过 UI 上传 `docs/superpowers/evidence/guided-v4/fixtures/2014-zhejiang-q21.png`（848×222，SHA-256 `553736a7…`）。不得预注入题面/答案。
3. 观察读题卡与后台阶段；完成第一问读题；在自然位置主动问一个概念，检查回答/回溯/恢复。
4. 完成第(1)问引导；桥接；第(2)问；检查跨段消费的 claim/定义域/图状态。
5. 拖动动态图：切线 l、过 O 垂线 l1、垂足、距离读数、最大值 a−b；对照数学真值（a=5,b=3 → t≈37.7612°, d=2）。
6. 记录总动作数（≤15）、总时长、可见等待、每步截图、快照/DB；模型结论按「模型自洽」口径核对并记录准确率 caveat（SymPy/交叉验证留待后续，不作为本轮门禁）。

## 6. 验收矩阵

| Feature | Trigger | Backend | Persistence | Browser Evidence | Visual | Artifact | Status |
|---|---|---|---|---|---|---|---|
| 文字读题+首卡 | 输入无附件题 | 首卡只依赖题面；job 同事务 | 刷新恢复 | 首卡/提交/下一动作 | 词块/公式可读 | 请求+快照 | PENDING |
| 异步解题+等待 | 读题先完成、belief 未齐 | 真实阶段/期限/代际 | 等待输入/任务恢复 | 等待/插问/就绪/继续 | 无假进度/无原始推理 | stage trace+快照 | PENDING |
| 插问优先 | 引导中提问 | 暂停 checkpoint/回答/恢复票 | 连续问/刷新 | 问/答/回溯/回原卡 | 原卡不销毁/不自动弹 | 快照+计数 | PENDING |
| 知识回溯工具 | 问“离心率怎么求” | 同工具/approved KG/≥3 层/引用 | 关闭/再开/恢复 | 卡/展开/引用/回题 | 层级可读/无遮挡 | 真实引用+KG 路径 | PENDING |
| 错选强制回溯 | 结构化选项选错 | 判答后确定性触发 | 错因一次 | 错选/回溯/恢复 | 卡不叠加 | 判答+卡 ref | PENDING |
| 预算 10–15 | 难题完整旅程 | 账本/目标 4 动作/硬上限 | 刷新保留 | 逐动作截图 | 进度/剩余可理解 | 计数+拒绝越界 | PENDING |
| 上下段桥接 | 两小问题 | claim/版本/依赖指纹 | 桥接票一次 | 上段末/桥接/下段首 | 上下文连续 | 消费 ID/版本 | PENDING |
| 圈画正负对照 | 同图同框数不同位置 | 原图 bbox/视觉判定 | 草稿恢复 | 正/负两组 | 坐标/缩放一致 | 脱敏 bbox+overlay | PENDING |
| 动态图 | 大题第(2)问 | conic 扩展/数值校验 | 图状态恢复 | 拖动前后/极值 | 切线/垂线/标签 | 截图+真值 | PENDING |
| 长输出降级 | 截断/空 JSON/限流 | 截断=拒绝/一次修复 | 已核对 claim 保留 | 故障/等待/重试 | 无栈/无半截公式 | finish_reason+耗时 | PENDING |
| 批量回归 | ≥12 题 | 同一引擎/无分支 | 各会话隔离 | 抽样截图 | — | 批量报告+citations | PENDING |
| 最终大题 | 原图上传 | 黑箱两段 | 全链路 | 逐段截图 | 对齐题图/动态图 | 原图 SHA+真值 | PENDING |

任一关键项 FAIL/BLOCKED → 整体不得 FINAL COMPLETE。

## 7. Workflow 编排

使用 Workflow 工具按阶段运行；脚本遵守 `export const meta` 首语句、纯 JS、`pipeline()` 默认：

1. **Setup**：健康检查、登录、fixture SHA、构建指纹。
2. **Text lanes**：A/B/C 并行；每个 agent 独立浏览器上下文，截图+快照。
3. **Image/Interrupt lanes**：D/E/F 并行。
4. **Fault/Long lanes**：G 与批量 I 并行；故障注入只作用于隔离 lane。
5. **Big problem**：H/J 串行，最后跑；主代理或独立功能评审操作。
6. **Review**：视觉/数学/功能三个独立评审并行读证据；Lead 汇总返工。

每个 agent 返回：case_id、结论、截图路径、关键请求/快照、失败项、复现步骤。Lead 只接受带证据的 PASS。

## 8. 停止与返工

- 两次结构性尝试无进展 → 回到最后稳定构建，重析根因，换实现路径（Two-Failure Rollback）。
- 目标文件有非本轮未提交改动 → 停止该文件写入，保留现场。
- 缺真实模型/账号/原件 → 标 BLOCKED，继续其他 Gate；不得用 mock 冒充。
- 修复后重跑受影响 lane；改渲染器/主链必须重跑 G3。

## 9. 交付

- 验收矩阵全关键项 PASS。
- 证据索引 + 变更范围 + 测试/构建命令 + 实际延迟 + 已知限制。
- 未决问题为零或明确非阻塞。
- 只有满足仓库完成定义才输出 `FINAL COMPLETE`。
