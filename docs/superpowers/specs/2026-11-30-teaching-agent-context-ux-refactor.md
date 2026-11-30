# Teaching Agent v1：上下文、思考模式与知识卡视觉整改设计

- 日期：2026-11-30
- 分支：`feat/student-guided-teaching-agent`
- 范围：学生端 Teaching Agent v1（`plan.engine == teaching_agent_v1`）的上下文装配、模型思考开关、知识卡/动态图与回答排版；不重写 V3/V4 旧会话。
- 触发：真实浏览器验收截图显示 AI 回答机械、知识卡退化为大段文字、动态图与知识回溯割裂；同时需要验证同一窗口多轮对话的上下文记忆。

## 1. 现状事实（代码调查）

### 1.1 上下文

- [`context.py`](../../../services/api/app/skills/socratic_solver/teaching_agent/context.py)
  只把 `st["recent_turns"][-6:]` 作为 JSON 放入**单条 user message**；
  `append_turn_summary` 每条文本截到 600 字符；没有从 `messages` 表装载真实历史，
  也没有字符/token 预算。
- 这意味着：同一窗口超过 6 条摘要后，早先学生原话会消失；模型看到的是
  “系统提示 + 一个巨大的 user JSON”，而不是原生 user/assistant 多轮消息。
  这是“聊着聊着 AI 不知道我前面说了什么”的结构性原因，不是模型单点问题。
- [`engine.py`](../../../services/api/app/skills/socratic_solver/teaching_agent/engine.py)
  `_turn_events` 每轮只调用 `build_messages`，没有传入历史；`_generate_turn`
  的 `_attempt_turn` 永远 `thinking=False`，且 `_TURN_MAX_TOKENS=900`。

### 1.2 模型思考开关

- [`ChatInput.vue`](../../../frontend/src/components/chat/ChatInput.vue) 已有
  `thinking` prop / `update:thinking` emit，但模板里**没有任何可见开关**；
  [`useChat.js`](../../../frontend/src/composables/useChat.js) 会把
  `context.thinking` 发给后端。
- 后端 `agent_router` 会把 `thinking_pref` 透传到 `params["thinking"]`；
  但 `SocraticSolver.run` 只把它用于后台整题求解；Teaching Agent 的
  `enter_guided` / `handle_message` 没有读取它，`_attempt_turn` 硬编码 false。
- `DeepSeekProvider.chat` 在 thinking 模式开启时只读取 `content`；如果推理预算
  吃光 `max_tokens`，正文可能为空。需要空正文重试/更高预算兜底。

### 1.3 知识卡与动态图

- [`AgentKnowledgeCard.vue`](../../../frontend/src/components/chat/AgentKnowledgeCard.vue)
  只有标题、来源徽标、一段 Markdown 正文和引用；没有知识链、分层、动态图。
- [`knowledge_card.py`](../../../services/api/app/skills/socratic_solver/teaching_agent/knowledge_card.py)
  从 `build_backtrack` 取了 `layers`，却只拼 `body_md`，丢弃了 `layers` 的
  `title/kp_name/citations/depth/confidence` 与 `kg_path`；`blocks` 恒为空。
- 旧 [`SocraticBacktrackCard.vue`](../../../frontend/src/components/chat/SocraticBacktrackCard.vue)
  有完整知识链、层级 tab、教材依据、AI 主讲和播放控制。新知识卡应复用这套
  视觉语言，但作为聊天内联卡而不是全屏弹层。
- 三角知识卡应生成 `trig_unit_circle` 动态图，作为卡内 `blocks[type=figure]`
  下发；引擎不应再单独下发同类型 `figure`，避免重复图。

### 1.4 视觉

- Teaching Agent 的消息使用 `.msg-row.ai.is-socratic .ai-bubble` 透明背景，
  正文继承全局 `.md-body { font-size:14px; line-height:1.625 }`；和交互卡之间
  没有稳定的“导师讲解纸面”，导致裸文字漂在页面上。
- 知识卡是简单的白底说明块，warning/正文/引用层级弱，长文密度高。
- 需要统一为“导师讲解纸面 + 互动卡 + 知识回溯卡”三层视觉：15px/1.88 正文、
  KaTeX 1.04em、段落 0.72em 间距、柔和 indigo 边框、知识卡左侧知识链、
  右侧分层讲解 + 动态图。

## 2. 目标与非目标

### 目标

1. **上下文不再丢学生原话**：从 `messages` 表按活动分支装载真实 user/assistant
   历史；保留最近 8 条学生消息；单条裁剪而非整条丢失；总字符预算 18k 可配置。
2. **思考开关可见且真实生效**：输入框下方新增“深度思考”开关；首轮和后续
   Teaching Agent 回合都读取它；thinking 开启时预算更高、空正文自动关思考重试。
3. **回答自然化**：提示词加入“回应上一句具体内容、先接情绪、换话题自然拉回、
   避免模板鼓励/长篇”的规则；上下文注入学生情绪/话题信号。
4. **知识卡恢复旧回溯的视觉与信息层级**：知识链、分层讲解、教材引用、
   卡内单位圆动态图、回到题目。
5. **统一 AI 回答排版**：导师正文使用纸面、15px/1.88、公式缩放；交互卡/知识卡
   间距与边框统一。
6. **可验收**：真实浏览器学生人物化盲测 + 每步截图 + 上下文记忆/换话题/
   知识卡/动态图/完成链路证据。

### 非目标

- 不删除 V3/V4 旧引擎，不改旧会话 `plan.engine`。
- 不新建第二套知识库或动态图内核；复用 `build_backtrack`、`RAGPipeline`、
  `figure_renderer`。
- 不伪造教材引用；无命中时明确标注 AI 概念解释。
- 不改生产数据库内容、不写入真实 key。

## 3. 方案比较

### 方案 A：只加 UI 开关 + 增加 `recent_turns` 数量

- 改动小，但无法解决“单条 user JSON”和超过 6 条即丢失的结构问题；
  模型仍看不到真实角色历史。放弃。

### 方案 B：真实消息历史 + 预算 + thinking 透传 + 知识卡视觉重构（采用）

- 新增 `context_budget.py`，从 `messages` 表读取活动分支，按字符/条数预算裁剪；
- `build_messages` 改为 `system(含动态上下文) → user/assistant 历史 → 当前 user`；
- `engine._turn_events` 装载历史；`thinking` 从 `meta` 透传到 `_generate_turn`；
- 知识卡保留 layers/kg_path 并生成 figure blocks；前端重构为知识链 + 主讲 + 图；
- 风险可控，不改变旧引擎，复用现有基础设施。

### 方案 C：重写为新的多代理 Runtime

- 与 11-28 架构完全对齐，但改动范围过大，当前轮无法安全验证；且会与已有
  `plan["ta"]` 状态/工具/SSE 契约冲突。拒绝。

## 4. 详细设计

### 4.1 上下文装载与预算

新增 `context_budget.py`：

```text
load_conversation_history(ctx)
  → select messages where conversation_id=ctx.conversation_id
    and role in (user,assistant) and superseded_at is null
    order by created_at desc limit 40
  → reverse 回时间顺序
  → fit_history(...)

fit_history:
  从最新往前保留
  最近 min_user_messages=8 条 user 强制保留
  assistant 受 max_chars=18000 / max_messages=32 约束
  单条 content 截到 per_message_chars=1600
  meta: loaded/kept/dropped/chars/estimated_tokens
```

`build_messages`：

```text
system = SYSTEM_PROMPT + 【本轮动态上下文】JSON
（题目、子问题、焦点、里程碑、证据、讲授、最近对话/历史窗口、
  学生状态提示、本轮服务端判答、私有参考）
then actual history messages (user/assistant)
then current user message
```

DB 不可用时回退 `recent_turns` 还原为 user/assistant 消息，保证模型仍能看到最近对话；
当前消息永远只出现一次。

### 4.2 思考开关

- `ChatInput.vue` 增加 `data-ci-thinking-toggle` 开关，显示“深度思考 开/关”。
- `useChat.js` 已有 `thinkingOn` 持久化；无须改协议。
- `SocraticSolver.run` 将 `params["thinking"]` 传入 `_followup`；
  `_followup` 写 `meta["thinking"]`；`enter_guided` / `handle_message` 读取
  `meta["thinking"]` 传给 `_turn_events` → `_generate_turn` → `_attempt_turn`。
- `_TURN_MAX_TOKENS=1800`，`_TURN_THINKING_MAX_TOKENS=3200`。
- thinking 开启且正文为空：关闭思考重试一次，避免空回复。

### 4.3 交互卡由 AI 生成（不使用题型规则）

- 每次教学回合（包括主模型自然语言兜底）都调用独立的 **Interaction Designer**
  模型：输入题目、当前焦点、学生本轮发言、导师回复和私有参考事实，输出
  `{form, prompt, spec}`。
- 服务端只做 form/spec 合法性与私有答案剥离，不按“周期→固定四个选项”“定义域→
  固定 keypad”这类题型规则生成内容，保证换题后仍由模型按题设计交互。
- 设计器可用 `choice / binary / expr_input / cloze / assemble` 等形式；主模型
  已给出可用卡片时保留，`free_text` 视为不合格并交给设计器重新生成。
- 设计器失败不发假卡，保留自然对话；但主回复解析失败时仍尝试设计一张真实卡，
  避免学生只能看到一句兜底文本。

### 4.4 知识卡 payload

`knowledge_card.build_card` 返回：

```json
{
  "card_type": "socratic_knowledge",
  "title": "...",
  "summary_md": "...",
  "body_md": "...",
  "source": "textbook|ai",
  "citations": [...],
  "layers": [{title,kp_name,kp_code,body_md,citations,depth,confidence}],
  "kg_path": [...],
  "return_hint": "...",
  "blocks": [{"type":"figure","figure":{frames,figure_params,caption}}]
}
```

三角/单位圆语境由 `_knowledge_figure` 生成 `trig_unit_circle`；不命中不塞图。
引擎先构建知识卡，若知识卡含同类型 figure，则跳过独立 figure 事件。

外部课标图谱：`knowledge_card.build_card` 先调用 `tag_problem` 把题面映射到
`cn-math-taxonomy` 的 `cnm_*` topic，再把 `topic_codes` 传给
`build_backtrack`；payload 增加 `curriculum_topics`，前端知识卡显示“课程图谱”
chips。教材 citation 只来自真实 `chunk_topic_links`。当前库已导入上游
883 topics / 1484 条先修边，以及 `引导式解题研究和实验/教材切片数据/`
五册人教A版 792 条授权切片；不再把“开发库没有教材”当作默认结论。

### 4.5 前端视觉

- `MessageBubble.vue`：TA 消息正文包 `.ta-prose.is-socratic-prose`，
  15px/1.88、段间距、KaTeX 1.04em、柔和纸面背景/边框/阴影。
- `AgentKnowledgeCard.vue`：头部渐变、知识链左栏、右侧分层讲解、动态图区、
  引用、回到题目；保留 `.sk-title/.sk-summary/.sk-md/.sk-empty/.sk-warning`
  等既有测试选择器。
- `ChatInput.vue`：思考开关样式与引导开关同排，开启态 indigo。

## 5. 验收基线

### 真实浏览器人物化盲测（新脚本）

学生身份：高二学生，题目为

```
已知函数 f(x)=((sin x-cos x)sin2x)/sin x。
(1) 求 f(x) 的定义域及最小正周期；
(2) 求 f(x) 的单调递减区间。
```

测试动作：
1. 首轮自然提问，记录 AI 是否复述/是否直接进入数学；
2. 学生表达“这题看起来好难，我有点乱”——检查 AI 是否先接情绪再缩小步骤；
3. 学生写出 `x≠kπ` 与化简路线——检查证据推进；
4. 中途插问“sin x=0 为什么是 kπ”并请求知识卡——检查知识卡是否含知识链/
   动态图/来源徽标，是否可回到题目；
5. 插入一句“老师我有点烦，这个区间怎么套”——检查 AI 是否先接情绪并给
   一个可执行小步；
6. 中途换话题“昨天作业里有个题……”再自然拉回——检查不丢当前题；
7. 学生问“你还记得我前面说先展开 sin2x 吗？”——检查上下文记忆；
8. 完成两问后检查 complete card 最终答案、目标 4/4、无乱码/布局溢出；
9. 每一步截图 + DOM 快照 + consoleErrors。

### 检索验收

- 直接调用 `RAGPipeline.retrieve("一元二次方程的求根公式")` 应命中开发库
  现有切片；`sin x=0` 若开发库无三角教材切片，应返回 `answerable=False`，
  知识卡明确标注 AI 概念解释，不伪造引用。
- `get_prerequisites` 在无 KG 边时返回空，不强行凑层数。

### 代码门

- `pytest tests/test_teaching_agent_*.py` 全通过；
- `pytest tests/test_socratic_solver.py tests/test_socratic_v2.py tests/test_socratic_completion.py` 全通过；
- `pnpm vitest run test/agentKnowledgeCard.test.ts`；
- `pnpm typecheck` / `pnpm build`。
