# 学生端单 Agent 视觉验收（设计 §8.3）

原则：**截图不能替代 DB 断言，DB 断言不能替代视觉；两者都过才 PASS。**

## 环境
- Chromium、1440×900（桌面）+ 390×844（移动）、固定字体
- `E2E_MOCK=0`，真实后端 `:8000`，前端 dev `:5176`
- 隔离测试库（可选 `math_arena_e2e`）与 Redis namespace

## 每场景四态
`01-initial.png`（初始） → `02-typed.png`（触发操作） → `03-streaming.png`（流式/loading） → `04-result.png`（成功结果）；异常态 `05-error.png`（适用时）。

## 六维量表（每项 1–5）
1. 布局与信息层级
2. 卡片完整性与已用态
3. 数学渲染（公式/图形）正确
4. 状态清晰度（loading/streaming/pending/degraded/error）
5. 无空白废卡 / 无溢出 / 无重叠
6. 交互真实（无死卡、无假进度、按钮有反应）

**任一维度 <4，或出现死卡/无反应按钮/假进度 → 该场景 FAIL。**

## 证据
- 截图目录：`e2e/visual_acceptance/<scenario>/`
- console 错误：`console-errors.json`
- DB 终态：由 `services/api/tests/test_student_agent_integration.py` 与 `docs/superpowers/plans` 探针输出，贴入验收报告
- 逐图批注：`docs/superpowers/specs/student-agent-visual-acceptance-report.md`
