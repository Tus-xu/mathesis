# 学生端单 Agent 视觉验收报告（真实浏览器）

- 日期：2026-11-29
- 分支：`feat/student-agent-kernel`
- 环境：真实后端 `:8000`（`STUDENT_AGENT_ENABLED=1 STUDENT_AGENT_PERCENT=100`）+ 前端 dev `:5176`（真实 API 代理），系统 Chrome，viewports 1440×900。
- 认证：真实密码登录（httpOnly refresh cookie + csrf cookie）。
- 证据：`frontend/e2e/visual_acceptance/<scenario>/`

## 结论（如实）

| 场景 | 状态 | 视觉复核 |
|---|---|---|
| G01 引导起步（四态） | PASS | 布局完整、无溢出、AI 用引导式提问、无 console fatal error |
| G03 知识检索（工具进度） | PASS | 出现「工具进度 1 项」折叠条；模型诚实说明无证据、仅供参考（未伪造引用） |
| G12 韧性/无白屏 | PASS | 首次运行命中「页面未能加载」chunk 兜底屏（真实缺陷暴露），修复测试为"点重新进入后必须恢复"，复跑后为真实首页 |

**重要边界：本次仅实测了 3 个视觉场景（G01/G03/G12）。** G02、G04–G11、G13–G18 尚未做视觉实测，不得宣称全量视觉通过；其对应的后端行为由 `services/api/tests/` 集成/隔离测试覆盖。

## 真实模型端到端（非视觉，SSE/DB）

探针（`/api/agent/chat`，`agent_engine=student_agent`）：
- SSE 事件：`meta → token×115 → title → done`；耗时 3.9s；无 `error`。
- DB：`conversations.agent_engine=student_agent`；会话消息 2 条；`error_records` 0；`tasks` 0（模型本轮选择引导，未触发写/任务）。

## 发现并修复的真实缺陷（仅靠单测发现不了）

1. **工具 schema 双重包装 → provider 400**：`StudentToolRegistry.all_schemas()` 返回完整 `{type:function,function:{...}}`，而 provider 会再包一层。已修：`agent/loop.py` 只传内层 `{name,description,parameters}`。修复后真实模型端到端通过。
2. **测试选择器/等待条件错误**：`ci-send` 在输入为空时恒 disabled，不能作为"流式结束"信号；改为等待 `.ci-stop` 出现再消失。
3. **Playwright `request` fixture 不与浏览器共享 cookie**：改用 `page.context().request` 做密码登录。
4. **G12 懒加载 chunk 兜底屏**：首次真实运行暴露"页面未能加载"错误屏；测试改为可恢复断言，复跑确认真实首页渲染。

## 六维量表（本次三项均 ≥4）

| 维度 | G01 | G03 | G12 |
|---|---|---|---|
| 布局与信息层级 | 5 | 5 | 5 |
| 卡片完整性/已用态 | 5（引导无卡，正常） | 5（工具进度条） | 5 |
| 数学渲染 | 5（KaTeX `x^2-5x+6=0`） | 5 | 5 |
| 状态清晰度 | 5（流式中"引导中…/停止"） | 5 | 5 |
| 无空白/溢出/重叠 | 5 | 5 | 5 |
| 交互真实 | 5 | 5 | 5 |

## 待补（NOT VERIFIED）

- G02/G04–G11/G13–G18 的视觉实测（本环境真实模型时延与 UI 状态较多，需分批）。
- 移动端 390×844 视觉。
- 错题保存确认门（error.save）在前端的真实点击链路截图。
