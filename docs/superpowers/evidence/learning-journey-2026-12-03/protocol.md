# 完整学习旅程 · 真实浏览器盲测协议

日期：2026-12-03；执行者：Claude Code（自主模式）；环境：本机隔离栈。

## 1. 环境与主体

| 项 | 值 |
|---|---|
| 前端 | `http://127.0.0.1:5176`（Vite，真实后端，`VITE_USE_MOCK` 未开） |
| API | `http://127.0.0.1:8000`（uvicorn，`DATABASE_URL` 指向 `math_arena_journey`） |
| 数据库 | PostgreSQL `127.0.0.1:54329/math_arena_journey`（独立库，未触碰 `math_arena`） |
| 模型 | DeepSeek `deepseek-flash`（`https://api.deepseek.com`），无 golden 注入 |
| 存储 | 本机 MinIO `127.0.0.1:9000`，bucket `math-arena` |
| 学生 A | `13800001001`（小林），owner |
| 学生 B | `13800001011`（小周），越权对照 |
| 浏览器 | Google Chrome（Playwright 驱动），1440×900，DPR 1，zh-CN |
| 开关 | `TEACHING_AGENT_ENABLED=1`、`GUIDED_ENGINE_V4=0`、`LEARNING_JOURNEY_ENABLED=1` |
| golden 证明 | 运行进程环境不含 `TA_GOLDEN_SOLUTION_FILE`；求解回执由真实模型产生 |

## 2. 盲题规则

- 盲题在运行时选定，不写入仓库、prompt、fixture 或测试脚本；证据 JSON 只在测试结束后记录题面与 ID。
- 不使用开发期用过的 `2x+3=7` 等题；至少覆盖一个文字题；图片题在存储可用时单独执行。
- 测试者根据当前 AI 输出自然作答：可以答错、追问、指出 AI 错误、看答案、暂停；不按固定选项索引或固定轮次。
- 实现者不得看到盲题答案；数学正确性在测试后独立复核（本会话由同一执行者以独立解题步骤复核，并在报告中注明角色合并）。

## 3. 单题金标步骤（对应 02 V01–V12）

| 步 | 操作 | 截图 | 必检 |
|---|---|---|---|
| A 开始 | `/dialog`，开“完整学习旅程”，提交盲题 | V01/V02/V03 | 开关默认关→开；guided 呈受控选中；题目完整进入；journey_id 生成 |
| B 引导 | 根据 AI 输出自然作答/追问/故意算错一次 | V04 | 不泄题；多解可接受；journey 卡存在；错误被真实处理 |
| C 知识 | 观察 knowledge 卡/citation（如触发） | V04b | 引用来自真实教材切片；无来源不伪造 |
| D 完成引导 | 真实完成 TA 会话 | V05 | 旅程卡 milestone=guided_completed，出现“准备课堂” |
| E 课堂生成 | 点“准备课堂”，继续在对话里发言 | V05/V06 | 不阻塞聊天；状态卡显示 generating；失败有真实原因 |
| F 课堂就绪 | 等待金标门通过 | V07 | 仅无失败页/页数齐/overall!=failed 才 ready |
| G 课堂学习 | 进入 `/dual/{sid}?journey_id=...&return=...`，逐页阅读/播放/互动 | V08 | 页面/讲稿/图形可读；来源可见；返回/完成按钮存在 |
| H 完成课堂 | 点“完成本课” | V09 | 服务端时间回执；回到原对话；里程碑 classroom_completed |
| I 变式 | 点“生成变式” | V10 | 题干/选项完整；network/SSE/前端状态无 answer/analysis |
| J 作答（错） | 选择一个真实错误答案提交 | V11 | 服务端判错；解析仅在提交后出现；错题本新增 |
| K 作答（对） | 重新生成/再次提交正确（如允许）或记录首次真实错误 | V11 | 不重复事件；正确不造错题 |
| L 报告 | 点“查看报告” | V12 | 阶段/证据/作答/ caveats 真实；退出/暂停不写完成 |
| M 恢复 | 刷新页面、重新打开 `/dialog/{cid}` | V09b | journey 卡恢复；状态一致 |
| N 隔离 | 学生 B 调 A 的 journey/classroom/attempt ID | 证据 JSON | 一律 404；不返回 A 数据 |
| O 回归 | 关闭旅程开关，发一道普通题 | V01b | 不创建 journey；原引导正常 |

## 4. 逐图视觉审查字段（06 册）

每张截图记录：图 ID、时间、阶段、URL、对象 ID、视口；前后操作与系统输出；数学（公式/图形/文字一致）；知识（citation 与显示句一致）；产品/交互（按钮、状态、错误恢复）；视觉（布局、字号、间距、截断、遮挡、响应式）；证据关联（network/SSE/console/trace）；判断 PASS/FAIL/BLOCKED + 缺陷 ID。

## 5. 失败与防挑样

- 所有 run 保留，包括失败/退出/超时；不删除失败样本。
- 产品失败（数学错误、假引用、状态丢失、课堂失败）不得用重试掩盖。
- P0 定义沿用 06 册 §8；P0 未清零不得宣称完成。
- 视觉审查逐张打开原始 PNG；不得用 DOM 断言或 diff 代替。
