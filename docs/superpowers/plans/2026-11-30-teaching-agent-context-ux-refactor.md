# Teaching Agent v1 上下文·思考开关·知识卡视觉整改 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复 Teaching Agent 同窗口上下文丢失、思考开关无效、知识卡退化与回答排版机械的问题，并用真实浏览器学生人物化盲测交付证据。

**Architecture:** 在现有 `plan["engine"] == teaching_agent_v1` 会话内增量改造：从 `messages` 表装载真实多轮历史并按字符预算裁剪；将前端 `thinking` 偏好透传到 Teaching Agent 回合；知识卡保留 `layers/kg_path` 并内嵌 `trig_unit_circle` 动态图；前端统一导师讲解纸面与知识回溯卡视觉。V3/V4 旧会话路径不动。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy async / pytest；Vue 3 / Vitest / Playwright；DeepSeek OpenAI-compatible API。

**Spec:** `docs/superpowers/specs/2026-11-30-teaching-agent-context-ux-refactor.md`

## Global Constraints

- 只改 `teaching_agent_v1` 路径；不删除/重构 V3/V4 旧引擎。
- 不伪造教材引用；无命中必须显示 `AI 概念解释（未匹配教材出处）`。
- 所有密钥只从 `.env`/环境变量读取，不打印、不提交。
- 上下文预算默认 `max_chars=18000`、`max_messages=32`、`min_user_messages=8`。
- Teaching Agent thinking 预算：普通 1200 tokens，thinking 2400 tokens。
- 真实浏览器验收 1440×900，每步截图，consoleErrors 必须为 0。

## Review Focus

- 同一窗口长对话：第 9 条以后学生原话必须仍出现在最近历史中；预算裁剪不得把当前学生消息删掉。测试：`tests/test_teaching_agent_context_budget.py::test_fit_history_keeps_recent_user_messages_and_order`。
- 思考开关：`thinking=True` 必须进入 Teaching Agent 的 `executor._chat`，且 thinking 空正文自动回退普通模式。测试：`tests/test_teaching_agent_engine.py::test_enter_guided_passes_thinking_preference_and_larger_budget`。
- 知识卡：三角知识卡必须保留分层与内嵌 figure，且不重复发独立 figure。测试：`tests/test_teaching_agent_knowledge_card.py::test_textbook_layers_keep_citations`。
- 知识卡无引用：必须显示 AI 来源，不能出现“教材引用”假徽标。测试：`frontend/test/agentKnowledgeCard.test.ts`。
- 视觉：TA 正文/知识卡不得溢出 1440×900；长公式可滚动；移动端知识链堆叠。验证：真实浏览器截图与 `pnpm build`。

---

### Task 1: 上下文历史装载与预算

**Files:**
- Create: `services/api/app/skills/socratic_solver/teaching_agent/context_budget.py`
- Modify: `services/api/app/skills/socratic_solver/teaching_agent/context.py`
- Test: `services/api/tests/test_teaching_agent_context_budget.py`

**Interfaces:**
- Produces: `load_conversation_history(ctx, *, load_limit=40, max_chars=18000, max_messages=32, min_user_messages=8) -> tuple[list[dict], dict]`
- Produces: `fit_history(history, *, max_chars, max_messages, min_user_messages, per_message_chars) -> tuple[list[dict], dict]`
- `build_messages(..., history: list[dict] | None = None, history_meta: dict | None = None)` 生成 system + 真实 user/assistant 历史 + 当前 user。

- [x] 写预算/历史测试（最近 8 条学生消息、顺序、单条裁剪、无 conversation 安全）
- [x] 实现 `context_budget.py` 与 `build_messages` 多轮角色
- [x] 运行 `pytest tests/test_teaching_agent_context_budget.py tests/test_teaching_agent_context.py -q`

### Task 2: 思考开关透传

**Files:**
- Modify: `services/api/app/skills/socratic_solver/main.py`
- Modify: `services/api/app/skills/socratic_solver/teaching_agent/engine.py`
- Modify: `services/api/app/skills/socratic_solver/teaching_agent/prompts.py`
- Modify: `frontend/src/components/chat/ChatInput.vue`
- Test: `services/api/tests/test_teaching_agent_engine.py`

**Interfaces:**
- `SocraticSolver._followup(..., thinking: bool = False)` → `meta["thinking"]`
- `enter_guided/handle_message` 读取 `meta["thinking"]` → `_turn_events(thinking=...)` → `_generate_turn(thinking=...)` → `_attempt_turn(thinking=...)`
- `_attempt_turn` thinking 空正文时关闭思考重试一次；`max_tokens` 1200/2400。

- [x] 写 thinking 透传测试
- [x] 实现后端透传与空正文重试
- [x] 在 ChatInput 增加 `data-ci-thinking-toggle` 开关
- [x] 运行 `pytest tests/test_teaching_agent_engine.py -q`

### Task 3: 知识卡富内容与动态图

**Files:**
- Modify: `services/api/app/skills/socratic_solver/teaching_agent/knowledge_card.py`
- Modify: `services/api/app/skills/socratic_solver/teaching_agent/engine.py`
- Test: `services/api/tests/test_teaching_agent_knowledge_card.py`

**Interfaces:**
- `build_card` 返回 `layers/kg_path/return_hint/blocks`；三角语境 `blocks[0].figure` 为 `render_figure_frames` 载荷。
- `_turn_events` 先构建知识卡；若卡内 figure 类型与独立 figure 相同则跳过独立 figure。

- [x] 扩展知识卡 payload 测试
- [x] 实现 layers/kg_path/figure block
- [x] 调整引擎 figure 去重
- [x] 运行 `pytest tests/test_teaching_agent_knowledge_card.py -q`

### Task 4: 前端知识卡与回答排版

**Files:**
- Modify: `frontend/src/components/chat/AgentKnowledgeCard.vue`
- Modify: `frontend/src/components/chat/MessageBubble.vue`
- Test: `frontend/test/agentKnowledgeCard.test.ts`

**Interfaces:**
- 保留 `.soc-knowledge/.sk-title/.sk-summary/.sk-md/.sk-empty/.sk-warning/.sk-toggle/[data-soc-knowledge-action="dismiss"]` 选择器。
- 新增 `.sk-chain/.sk-node/.sk-visual`；figure block 复用 `MathFigure`。
- TA 正文 `.ta-prose.is-socratic-prose`：15px/1.88、KaTeX 1.04em、纸面边框/阴影。

- [x] 重构 AgentKnowledgeCard 模板与样式
- [x] 增加 MessageBubble TA 正文纸面
- [x] 运行 `pnpm vitest run test/agentKnowledgeCard.test.ts`
- [x] 运行 `pnpm typecheck`

### Task 5: 学生人物化盲测脚本与真实浏览器验收

**Files:**
- Create: `frontend/e2e/teaching-agent-blind-2026-11-30.mjs`
- Output: `docs/superpowers/evidence/teaching-agent-v1/context-ux-20261130/`

**Interfaces:**
- 场景：首轮 → 抱怨难 → 定义域 → 化简 → 周期 → 中途知识卡 → 情绪抱怨 → 换话题/拉回 → 上下文记忆探针 → 第二问 → 完成卡。
- 每步 `screenshot + DOM snapshot`；检查 `.soc-knowledge .sk-visual`、`.soc-complete`、`consoleErrors`。

- [ ] 编写脚本并本地运行
- [ ] 逐步读取截图做视觉分析，修复溢出/乱码/重复卡
- [ ] 更新 `ACCEPTANCE.md` 与 `results.json`

### Task 6: 回归与交付

- [x] `pytest tests/test_teaching_agent_*.py -q`
- [x] `pytest tests/test_socratic_solver.py tests/test_socratic_v2.py tests/test_socratic_completion.py -q`
- [x] `pnpm vitest run test/agentKnowledgeCard.test.ts`
- [x] `pnpm typecheck`
- [ ] `pnpm build`
- [ ] 真实浏览器盲测通过 + 截图证据齐备
- [ ] 更新验收结论（未全过则保持 PARTIAL，不得写 FINAL COMPLETE）
