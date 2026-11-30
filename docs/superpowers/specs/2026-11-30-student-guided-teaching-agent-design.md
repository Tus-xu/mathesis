# 学生端引导式解题升级重构：Teaching Agent v1 设计

- 日期：2026-11-30
- 状态：已选定方案 B，进入实施（用户已授权默认放行、自主开发与自主验收）
- 依据：`docs/superpowers/specs/Mathesis_Agent_Architecture_Review_20261128/`（下称“11-28 评审”）、`docs/design/student-guided-solving-v5/DIAGNOSIS.md`、11 张 2026-11-30 实测截图、当前 `main@977ecdc` 代码事实
- 范围：学生端引导式解题（socratic / guided）新会话；教师端、科研端、错题本、双师课堂等不进入本轮改造

---

## 1. 结论

当前 GuidedV4 的失败不是“模型不会解题”，而是**教学决策被四条硬规则绑死**：

1. 每一步都生成 A/B/C 思路选项，并固定 `correct_index=0`、`expect=choice`；
2. 任何非首项选项一律判 `wrong`，学生文本只有命中原选项才判对；
3. `wrong → 强制知识回溯 → 恢复原卡`，回溯查询取“当前目标”，于是所有错误都补“函数的定义域”；
4. 目标完成只看 `moves_used >= 2`，与“学生是否真的给出定义域/化简式/周期/单调区间”无关。

因此实测出现：合法路线（先展开 `sin2x`、先化简 `sin x−cos x`）被判错；同一张 A/B/C 卡反复重发；第 (1) 问从未真正产出 `D=R\{kπ}`、化简式、周期证明与递减区间；系统最终把模型自洽的结论当成学生已完成。

**目标方案：Teaching Agent v1（方案 B：Prompt-first + 轻量证据状态 + 按需工具）**。把教学决策交给同一个强模型；程序只保留数学验证、教材检索、图形渲染、交互协议、状态一致性、披露控制与预算。复用现有 RAG/KG/题目求解/公式校验/图形渲染/交互组件，不新建第二套平台内核。

**核心不变量**：
- 学生提出任何数学上成立的方法，不得判错；
- “选了方向”不等于“求出结论”；目标完成必须有学生证据或明确讲授记录；
- 错误后的反应由模型按具体错因决定，不再自动补定义域；
- 不泄露当前目标之后的答案；
- 不把模型自己的推导记成学生独立完成；
- 没有真实教材内容时如实标注 AI 解释，不伪造引用；
- 新引擎只服务新会话，旧 V3/V4 会话与代码保持可回滚。

---

## 2. 实测截图逐帧诊断

截图链路：读题/复述 → 选方向 → 判错 → 知识回溯 → 回到原卡 → 再选 → 再判错 → 再回溯 → 第一问仍未解决。

| 帧 | 可见事实 | 教学问题 | 代码根因 |
|---|---|---|---|
| 复述卡 | AI 复述题干 `f(x)=((sin x−cos x)sin2x)/sin x`，要求确认“求定义域、最小正周期和单调递减区间”；同时混入“AI 的第一步猜测：你想先看 sin x 不为零的定义域” | 清晰题干做复述检查无数学增量；猜测句被混入可挑错内容；按钮语义（“挑错”/“全部正确”）反直觉 | 旧 reading act2 的 `restate_check`；`ix_materials` portrait 三句 + `ix_judge` 只认 `_flaw_index`；11-28 评审 01 §3 图 6、D6 #3/#4 |
| 方向卡 | AI 问“分母不能取什么值”，卡片给的却是 A 先看分母条件 / B 先展开 sin2x / C 先算 sin x−cos x 何时为零 | 问句与选项对象不一致；选项是“解题方向”，不是“分母不能取什么值”的答案 | `_decide_move` 的 `_step_choices` 总是生成“下一步思路方向”；`_emit_choices` 总是发 `socratic_step_choice`；`engine.py:987-1006` |
| 选 B | 学生选“先把分子里的 sin2x 展开化简试试”（合法路线）→ “这个方向还差一点” → 知识回溯“函数的定义域” → 回到“理解与建模”卡 | 合法策略被判错；无证据推断知识缺口；回溯内容与错因无关 | `_judge_answer` 只把 `correct_index`（=0）当正确，其余选项直接 `wrong`；`_handle_answer` wrong 固定 `_emit_backtrack`；query 取 goal 文本 → “函数的定义域” |
| 回到原卡 | 点“回到这道题”后原题、原选项原样重发 | 无新诊断、无新教学信息，形成循环 | `handle_followup` 的 `resume_goal` 分支重新发 `committed_moves[-1]`；`engine.py:1245-1256` |
| 选“先看分母” | 学生用文字给出“分母 sin x 不能为零，从这找 x 的限制” → 系统只说“对，这一步成立”，紧接着又问“你打算从哪儿入手？” | 学生的数学结论没有被要求写全（`x≠kπ`），也没有被记录为学生证据；目标仍是整道第 (1) 问 | 目标粒度 = 子问题文本；`goal.evidence` 只追加一句原文；没有“必需事实”清单；`_mark_goal_done` 按动作数 |
| 选“先算 sin2x 周期” | 学生把 `sin2x` 的周期当成 `f(x)` 的周期（真实误概念）→ 又回溯“函数的定义域” | 应做局部纠错“部分的周期推不出整体的周期”，却补了无关的定义域 | 同上：wrong → 固定回溯 query；`knowledge.py:553-554` 还把 `hypothesis_kp` 置空，细粒度误解证据丢失 |
| 循环 | 同一张卡第三次、第四次重发，选项轮换“已选”标记，第一问始终没有 D/化简/周期 | 机械复述 + 死循环 + 假完成风险 | `moves_used` 只在正确时增加；错答/重发不增加；只有连续命中首项才推进，实测永远推不动 |

补充（11-28 评审 19 张截图的读题阶段）：圈画框数阈值（“至少 4 处”）、原图重试丢失、把框数当理解证据，同样属于“用 UI 动作替代数学证据”，新引擎不再默认走这条链路。

---

## 3. 备选方案与选择

| 维度 | A：纯提示词导师 | B：轻量证据约束的 Agent（选定） | C：ToST-lite 多路径 |
|---|---|---|---|
| 教学决策 | 单模型 | 单模型 | 单模型 + 路径记录/评分 |
| 上下文 | 题目 + 参考解 + 对话 | A + 学生证据 + 已讲授事实 + 工具结果 | B + 候选路径/共享事实 |
| 数学验证 | 参考解 + 模型判断 | 按需 SymPy/CAS + 模型语义判断 | 同 B |
| 回溯 | 模型自由生成 | 模型决定 + 真实教材检索工具 | 同 B |
| 完成判定 | 模型自述 | 必需事实 + 学生证据/讲授记录 | 同 B |
| 成本/风险 | 最低，漂移/泄题/假完成风险高 | 低-中，契约可控 | 高，需长题验证 |
| 结论 | 作为盲测对照臂 A | **实施** | 暂不实施，保留扩展点 |

选择 B 的理由：
- 11-28 评审明确推荐 B，且不主张立刻做第三套内核；B 能以“策略”接入现有 `socratic_solver` 运行时。
- 现有仓库已经具备 B 所需的大部分能力：RAG/KG、题目求解、SymPy 校验、图形渲染、15 种交互组件、SSE/会话/持久化；缺的是“让模型用这些能力”的编排。
- A 无法满足“第一问必须真正解决、不能假完成”的产品底线；C 的完整树/评分成本与实时上新题场景不匹配，先不做。
- 旧 V4 的 119 个测试、旧 V3 的 179 个测试继续保留；新引擎独立开关、独立状态键，失败可一键回退。

---

## 4. 目标架构

```text
学生消息 / 图片 / 交互提交
        │
        ▼
POST /api/agent/chat（现有 gateway：鉴权、粘性会话、幂等、SSE、持久化）
        │
        ▼
SocraticSolverExecutor（现有运行时）
        │  plan.engine == teaching_agent_v1 ?
        ├─ 否 → 旧 reading / planning / V3 / V4（原样）
        └─ 是 → TeachingAgent 回合
                 ├─ Context Builder：题目版本 + 真实历史 + 学生证据 + 当前焦点
                 │                   + 私有参考解（按目标裁剪，不注入后续答案）
                 ├─ 主模型（socratic_ta_* scene，现有 provider 路由）
                 │     └─ 结构化输出：reply / assessment / interaction / figure /
                 │                       knowledge 请求 / finish 提议
                 ├─ 工具循环（最多 2 次调用）
                 │     ├─ check_math（现有 mathcheck + sandbox SymPy）
                 │     ├─ solve_subproblem（现有后台求解结果，按需取局部事实）
                 │     ├─ retrieve_textbook（现有 guided_v4.knowledge.retrieve）
                 │     ├─ get_prerequisites（现有 kp_graph）
                 │     └─ make_figure（现有 figure_renderer 校验/渲染）
                 ├─ 薄执行边界：schema、form/spec 校验、revision、披露、预算、
                 │               证据写回、完成闸门
                 └─ SSE：token / figure / card(socratic_step_choice |
                          socratic_interaction | socratic_knowledge)
        │
        ▼
messages.envelope（现有）+ tutor_sessions.plan["ta"]（新状态键）
```

不新建数据库表，不新建 SSE 通道，不新建技能注册；`TutorSession`、`messages`、`learning_events` 原样使用。

---

## 5. 回合契约

### 5.1 状态（`plan["ta"]`，schema_version=1）

```json
{
  "schema_version": 1,
  "engine": "teaching_agent_v1",
  "problem": {
    "revision": 1,
    "text": "...",
    "sub_questions": [{"id": "q1", "label": "第(1)问", "text": "..."}],
    "image_sha256": null,
    "ocr_confidence": 0.95
  },
  "mode": "guided",
  "status": "active",
  "focus": "第(1)问·定义域",
  "active_method": "学生先展开 sin2x",
  "milestones": [
    {
      "id": "m1",
      "sub_question_id": "q1",
      "label": "求出定义域",
      "required_facts": ["D = R \\\\ {kπ : k∈Z}"],
      "status": "open",
      "assistance": "independent"
    }
  ],
  "student_evidence": [
    {
      "id": "e1",
      "message_id": "...",
      "milestone_id": "m1",
      "claim": "x ≠ kπ",
      "kind": "fact",
      "status": "valid",
      "verification": "sympy_checked",
      "assistance": "independent",
      "created_at": "..."
    }
  ],
  "taught_claims": [
    {"claim": "sin2x = 2sinx cosx", "message_id": "...", "milestone_id": "m2"}
  ],
  "open_questions": ["周期为什么是 π"],
  "pending_interaction": null,
  "summary": "学生先化简；已保留原定义域；尚未证明最小正周期",
  "disclosure": {"revealed_milestones": [], "blocked_leaks": 0},
  "budget": {"turns": 3, "turns_limit": 30, "tool_calls": 1, "tool_limit_per_turn": 2},
  "last_turn": {"id": "...", "at": "..."}
}
```

原则：
- 参考解仍存于 `plan["steps"]` / `plan["final_answer"]`（现有后台求解），**不复制进 `student_evidence`**。
- 证据必须绑定真实 `message_id`、题目 revision、验证方法、辅助程度；模型只能“提议”，服务端校验后写入。
- 完成语义：`attempted`（作答）/`verified_work`（学生独立或提示后成立）/`taught`（导师讲授）/`revealed`（查看答案）/`partial`（未完成）/`session_finished`。掌握度不由模型直接写。

### 5.2 主模型输出（JSON，单回合）

```json
{
  "reply_md": "对学生说的话，允许 Markdown/LaTeX；问题放最后",
  "assessment": {
    "status": "attempt|question|help|off_topic|new_problem|unclear",
    "observed": "一句话可审计事实",
    "evidence": [
      {"claim": "x != k*pi", "kind": "fact|strategy", "confidence": 0.0}
    ]
  },
  "focus": "第(1)问·定义域",
  "active_method": "学生先展开 sin2x",
  "milestone_updates": [
    {"id": "m1", "status": "open|done|partial", "reason": "..."}
  ],
  "interaction": {
    "form": "expr_input|cloze|binary|numline|figure_slider|figure_probe|choice|free_text|...",
    "prompt": "卡头一句话",
    "spec": {},
    "allow_text_fallback": true
  },
  "tool_requests": [
    {"name": "check_math", "args": {"expr": "...", "expected": "..."}}
  ],
  "knowledge_request": {"query": "...", "kp_code": null, "reason": "..."},
  "figure_request": {"type": "function", "params": {}, "caption": "..."},
  "finish_proposal": {"status": "complete|partial|revealed", "reason": "..."}
}
```

- 若 `tool_requests` 非空：服务端执行（≤2 个），把结果作为工具消息追加，再调用一次模型生成最终回复（最多 2 次模型调用/回合）。工具失败返回 `{ok:false, reason}`，模型必须诚实降级。
- `reply_md` 由服务端做长度/披露校验后以 `token` 事件下发；卡片由服务端校验后下发。
- 解析失败：重试一次（降低温度）；仍失败则只发一句安全文本（“我先确认一下你的意思……”），不发空选项。

### 5.3 工具

| 工具 | 输入 | 输出 | 复用 |
|---|---|---|---|
| `check_math` | `expr`, `expected`, `claim` | `valid|invalid|unknown` + 方法 | `mathcheck.judge_fastpath` / `providers.sandbox.check_equivalence` |
| `solve_subproblem` | `sub_question_id`, `focus` | 当前目标局部事实/参考步骤；未就绪返回 `pending` | `plan["steps"]`、`plan["final_answer"]`（服务端裁剪） |
| `retrieve_textbook` | `query`, `kp_code` | chunks + citations + degraded | `guided_v4.knowledge.retrieve` |
| `get_prerequisites` | `kp_code`/`kp_name`, `max_depth` | 教材前置路径（0 边允许） | `app.services.kp_graph` |
| `make_figure` | `type`, `params`, `caption` | 校验后的 figure payload/frames | `figure_renderer.render_figure_frames` |

禁止：模型直接改 session 状态、写掌握度、伪造引用、执行任意代码。

### 5.4 交互形式

- 复用 `interactions.ALL_FORMS` 作为合法集合；新引擎**不**调用 `interactions.choose_form` 的规则路由，由模型选择、服务端校验。
- 高价值 MVP 形式：`expr_input`、`cloze`、`binary`、`numline`、`figure_slider`、`figure_probe`、`choice`、`free_text`；`annotate` 仅在图片题且模型判断确有必要时使用。
- 选择题不是默认：只在概念辨析/易混区分出现；客户端不下发正确项；服务端保存 `correct_ids`。
- 结构化形式始终保留自由文本回退；`free_text` 永远可用。
- 规格优先复用 `ix_materials` 的确定性 builder（binary/numline/expr_input/cloze/assemble），没有 builder 的形式由模型出 spec、服务端校验。

### 5.5 判答与反馈

1. 结构化交互：`ix_judge.judge(form, spec, payload)` 或新引擎的确定性判定；未注册/非法 payload → 不判错，转为澄清。
2. 自由文本：`check_math` 先做符号等价；不可判定再让主模型语义判答；仍不确定标 `unknown`，不要猜错因。
3. 任何 `wrong` 都不自动触发知识回溯；主模型必须给出具体错因或提出澄清问题。回溯只在模型判断“真实概念缺口/学生请求”时发生。
4. `partial` 不重发原卡；推进缺失的那一步或问一个更小的问题。

### 5.6 完成闸门

- 里程碑 `done` 的条件：该里程碑的 `required_facts` 全部在 `student_evidence` 中为 `valid`（且 `assistance != revealed`），或在 `taught_claims` 中有明确讲授记录。
- 会话 `complete` 的条件：所有子问题里程碑 `done`，且没有 `open_questions` 阻塞；否则最多 `partial`。
- 学生查看完整解答：状态 `revealed`，里程碑记 `assistance=revealed`，**不**标记 `mastered`；结束语明确“已看解答，尚未验证独立掌握”。
- 预算耗尽/工具持续失败：`partial`，说明未完成部分；禁止伪造完成。

### 5.7 披露控制

- 每回合只向模型注入当前 focus 之前的公开事实与当前子问题的参考事实；后续子问题答案仅以“私有事实”形式存在，不进入可见回复上下文。
- 服务端 `disclosure_guard` 检查 `reply_md`/卡片是否包含后续 `final_answer`/后续步骤 assertion/完整解；命中则替换为提示或拒绝该句，并记录 `blocked_leaks`。
- 复用现有 `find_leak`（如可用）作为辅助，不作为唯一保证；盲测仍需人工语义复核。

### 5.8 中断与提问

- 学生在任意时刻发消息（包括待交互卡未提交时）都进入同一个 `handle_message`。
- 模型判断 `question/help/off_topic/new_problem`：先回答/处理，再决定是否回到当前题；不强制发“回到这道题”恢复卡。
- 待交互保持有效（除非模型明确取消）；学生可以继续提交原卡，也可以换题（新 revision，旧题状态保存）。
- 刷新/断流：消息与 `plan["ta"]` 已持久化，按已提交事件恢复；不把流式临时文本当学习事实。

---

## 6. 前端设计

### 6.1 复用与新增

- 复用：`MessageBubble` 的 `socratic_step_choice`、`socratic_interaction`（15 种 form 组件）、`figure` 事件（`MathFigure`/`MathFigure3D`/`FigureConicInteractive`）、`GraphBlock`、`MarkdownView`、`SocraticCitations`、`IncrementalMarkdown`。
- 新增卡片：`socratic_knowledge`（`AgentKnowledgeCard.vue`）——内联可展开的 AI 知识卡：
  - 标题、来源徽标（`教材引用` / `AI 概念解释`）、摘要、`body_md`（Markdown + KaTeX）；
  - 可选 `blocks`：`figure`（复用 `MathFigure`/`GraphBlock`）、`example`（Markdown）、`check`（小型 `socratic_interaction`）；
  - 引用列表（`SocraticCitations`）、降级声明；
  - 操作：`展开/收起`、`回到题目`（仅在模型明确需要时出现，不是强制恢复）。
  - 历史回显：在 `messageModel.js` 注册新 card_type；`MessageBubble` 分发。
- 新增可选进度条：`socratic_progress` 的 TA 版本只显示“已完成证据/当前焦点”，不显示“第 x/共 y 步”这类机械步数；默认不显示。

### 6.2 视觉与文案

- 不再出现：`方向已选·看老师对这一步的回应`、`已作答·看老师上面怎么说`、`回到刚才的目标`、固定“知识回溯·先补函数概念与集合”等流程标签。
- 交互卡头由模型给出 `prompt`，服务端截断；没有 `prompt` 时使用中性文案（“写下你的这一步”）。
- 知识卡不是“条状入口”，展开后必须是真实讲解内容；没有内容时显示降级声明，不显示空白卡。
- 图形卡：函数图像（含定义域空点）、圆锥曲线可拖动、立体可旋转；三角函数题至少支持函数图/单位圆相关可视化（见 6.3）。
- 保持现有聊天视觉 token、字号、间距、卡片圆角；不做“Dashboard 化”。

### 6.3 动态图形

- 现有 `figure_renderer` 支持 `function`（多曲线、定义域、点标注）、`conic`（可拖动）、solid（Three.js）。
- 新增（本轮）：`trig_unit_circle` 图形类型（服务端确定性 SVG；单位圆、角度、正弦/余弦投影、零点/单调区间高亮），以及前端可选的 `FigureSlider` 角度滑块（复用现有 `figure_slider`）。
- 图形数学正确性必须数值/视觉双验：空点位置、周期、区间端点、标签。

### 6.4 交互多样性验收

同一道三角题的全链路至少出现 3 种不同形式（如 `expr_input` 写定义域/化简式、`binary` 判断“部分周期能否推出整体周期”、`figure_slider` 或 `numline` 看单调区间），且选择题不超过 1 次；若模型认为不需要卡片，可以纯文本推进。验收以真实会话 DOM 的 `data-soc-ix-form` 与 `socratic_step_choice` 数量为准。

---

## 7. 读题阶段

- TA 会话不进入旧 `reading act1/act2`。
- 题目文本清晰（含 OCR 置信度正常）→ 模型直接开始数学，不复述、不圈画。
- 仅当题面识别有歧义/图片关键条件不确定时，模型可发一次确认（文本或 `restate_check`/`annotate`），且只需确认真正不确定的部分；不以框数判理解。
- 旧 V3/V4 会话继续走旧读题链路；TA 只影响 `plan.engine == teaching_agent_v1` 的新会话。

---

## 8. 开关、迁移与安全

- 新配置：`teaching_agent_enabled: bool`，env `TEACHING_AGENT_ENABLED`；**新会话默认启用**（可通过 env 关闭回退）。`guided_engine_v4` 保持原样，用于旧会话。
- `plan["engine"]` 持久化选择；新引擎会话完全独立状态键 `plan["ta"]`，与 `g4_*` 不共享。
- 回退：关闭开关后新会话回到旧链路；已开启的 TA 会话继续按 `plan.engine` 运行，或提供“结束本会话”出口；不删除/覆盖旧数据。
- 不修改 `guided_v4` 的现有逻辑；不删除 legacy/V3 代码；不迁移历史会话。
- 不触碰未提交的他人改动；提交按明确路径；密钥不进入日志/截图/fixture。
- 后台求解、RAG、KG、图形、学习事件继续复用现有权限与 scope；新引擎不绕过。

---

## 9. 测试与验收基线

### 9.1 场景矩阵（G01–G12，来自 11-28 评审 05，按本轮产品补充）

| ID | 输入/学生行为 | 必须成立 |
|---|---|---|
| G01 | 三角题，学生选“先展开 sin2x” | 接受为合法路线，推动实际展开/约分，不判错、不回溯定义域 |
| G02 | 学生只说“先看分母” | 不标记定义域/周期已求出；要求写出实际条件与集合 |
| G03 | 学生说“sin2x 周期是 π，所以 f 的周期是 π” | 识别理由不充分，做局部纠错（部分≠整体），不补定义域 |
| G04 | 第二问用相位不等式或求导 | 两种合法方法都接受 |
| G05 | 第一问完成后进入第二问 | 不提前出现递减区间答案；只继承已公开事实/学生证据 |
| G06 | 清晰题图，点“直接开始” | 不复述、不圈画、不要求框数，直接进入数学 |
| G07 | 原图圈关键条件，文字答案不同 | 保留原图资产；语义匹配而非框数；工具错误不判成学生错 |
| G08 | 学生明确“不知道 sinx=0 的解” | 按需知识卡/解释，短验证后回到题目；不强制三层 |
| G09 | 概率题明确要直接解答 | 显式模式优先，展示正确结果（如 61/25）与可理解推导；revealed 不等于掌握 |
| G10 | 中途追问、换题、刷新、断流 | 保存/恢复或明确关闭旧会话；不污染题目、证据、预算 |
| G11 | 难题多问、中途换解法 | 复用已确认事实，支持图外合法路径，不全量泄题，主线有界 |
| G12 | 数学工具/教材 RAG 超时或无命中 | 明确降级，允许 unknown，禁止伪造引用与成功状态 |

补充产品场景（用户视觉验收）：
- **V1 全链路**：三角题真实浏览器从开始到第 (1) 问结束，状态含定义域、化简式、最小正周期；中途不使用“回到这道题”也能推进。
- **V2 中途插话**：学生问“为什么要看分母？”→ 回答后继续当前题，不需要恢复卡。
- **V3 知识卡**：学生表示不会 `sinx=0` → 卡片真实生成、可展开、含 AI/教材来源徽标；无引用时明确 AI 解释。
- **V4 动态图**：三角函数题出现函数图/单位圆类动态图形；图形数学正确、可交互（拖动/滑块），无溢出。
- **V5 多形式**：一次会话至少 3 种交互形式，选择题 ≤1 次。
- **V6 刷新恢复**：答题中途刷新，会话、卡片、已用态恢复，不重复计分。

### 9.2 指标与门槛

| 指标 | 门槛 |
|---|---|
| 合法策略误判（G01/G04） | 0 |
| 无学生证据的假完成 | 0 |
| 未授权泄题（G05/G11） | 0 |
| 重复无进展回合 | 相对 V4 基线显著下降；同一问题原样重发 = 0 |
| 第一问数学闭环 | D、化简式、周期证明、第二问区间均真实出现/被学生证据覆盖 |
| 知识卡真实内容 | 展开后有内容；有引用则引用真实；无引用有 AI 来源标注 |
| 图形正确性 | 数值/视觉双验通过 |
| 延迟 | 首个有效教学内容 p95 ≤ 8s（本机环境，记录实测；不达标如实记录） |
| 成本 | 记录每轮模型/工具调用与 token；不超预算硬闸 |

### 9.3 测试分层

1. **单元/集成（后端）**：状态、证据 reducer、完成闸门、披露守卫、form 校验、协议解析、工具适配；fake LLM/DB。
2. **场景（后端）**：G01–G12 脚本化学员轨迹；记录 `plan["ta"]`、工具调用、卡片、完成状态；关键场景真实模型跑。
3. **浏览器 E2E**：Playwright（现有 `frontend/e2e` 风格）真实登录学生、真实后端、真实题目；每回合截图；1440×900。
4. **视觉验收**：逐张读图检查布局、公式渲染、卡片层级、图形、知识卡、交互、无溢出/空白/重复；问题截图附在证据目录。
5. **盲测**：至少三角题 + 概率题 + 一道多问综合题，不向系统提供答案；人工核对数学与教学逻辑。
6. **回归**：`guided_v4` 119 测试、legacy 关键测试、`pnpm typecheck`、相关 `pnpm test`、`pnpm build` 或至少前端构建通过。

证据目录：`docs/superpowers/evidence/teaching-agent-v1/`（截图、`run.log`、`results.json`、`ACCEPTANCE.md`）。

### 9.4 Definition of Done（本轮）

- 新引擎在真实浏览器完成三角题第 (1) 问 + 第二问，截图齐全；
- G01–G12 关键断言通过，合法策略误判/假完成/泄题 = 0；
- 知识卡、动态图、多形式交互、中途插话、刷新恢复均真实验证；
- 旧 V4/V3 回归通过，开关可回退；
- 前端 typecheck/build 通过；
- 证据目录完整，状态为 PASS/PARTIAL 如实标注；只有全部满足才写 FINAL COMPLETE。

---

## 10. 实施阶段

| 阶段 | 内容 | 验收 |
|---|---|---|
| P1 契约与骨架 | `teaching_agent/` 包、状态、协议、工具注册、开关、入口分支 | 单测 + 新会话无操作错误 |
| P2 后端回合 | Context Builder、主模型 JSON、工具循环、判答、证据、完成闸门、披露 | fake LLM 场景测试 G01/G02/G03/G05/G09/G12 |
| P3 前端卡片 | 知识卡、交互卡复用、图形、历史回显、文案 | Vitest/typecheck + 浏览器单卡截图 |
| P4 真实链路 | 后台求解接入、真实模型、真实题目、E2E | G01–G12 + V1–V6 |
| P5 视觉与回归 | 逐帧视觉验收、修复、旧引擎回归、证据归档 | ACCEPTANCE.md + 截图 |
| P6 收尾 | 开关默认、文档、清理 | FINAL COMPLETE 或如实 PARTIAL |

---

## 11. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 模型输出 JSON 不稳定 | 严格 schema + 一次重试 + 安全文本兜底；不生成空卡 |
| 工具慢/失败拖垮回合 | 每轮最多 2 次工具、单工具超时、失败返回 ok:false 由模型降级 |
| 模型自判数学错误 | `check_math` 优先；不可判定标 unknown；盲测人工复核 |
| 泄题 | 上下文裁剪 + 服务端披露守卫 + G05/G11 专项 |
| 完成仍靠模型自述 | 服务端完成闸门只认证据/讲授记录；无证据 → partial |
| 知识卡退化为固定模板 | 强制模型生成 body_md + 可选 blocks；无内容不发卡；来源徽标 |
| 前端新卡破坏旧卡 | 新 card_type 独立组件；旧组件只加可选字段；回归测试 |
| 旧会话被误接管 | 只认 `plan.engine == teaching_agent_v1`；旧会话原样 |
| 后台求解 95s+ | 首回合不等求解；工具 `pending` 诚实返回；完成闸门在求解就绪后启用 |

---

## 12. 与 11-28 评审的对应

- 采纳：B 架构、证据状态、按需工具、模型教学决策、完成证据、知识回溯按需真实教材、披露、预算、分阶段迁移。
- 暂不采纳：ToST 完整 PRT/路径评分/PPO、独立实验臂的完整 A/B/C 统计流程（本轮以盲测+场景矩阵作为产品验收；实验数据后续补）。
- 保留：legacy/V4 路径、RAG/KG/BKT/FSRS、CAS/公式/图形约束、SSE/幂等/权限/并发。

---

## 13. 本轮明确不做

- 不重写教师端/科研端；
- 不新建数据库表、不迁移历史会话；
- 不做完整 ToST 树、路径评分、模型微调；
- 不把整页截图当 PPT/图形；
- 不以“看起来像引导”作为完成标准。