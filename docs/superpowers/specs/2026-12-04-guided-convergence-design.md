# 引导式解题收敛与轻量参考答案设计（R1 + A'）

- 日期：2026-12-04
- 状态：已确认（用户选择 R1 + A'，直接实施）
- 范围：`services/api/app/skills/socratic_solver/teaching_agent/`、题库匹配、相关 prompt 与测试
- 不做：联网搜题、商业题库 API、SymPy 求解/全量复算、额外 LLM 复算调用

## 1. 背景与目标

实测天津卷双曲线题暴露两层问题：

1. 后台参考解本身算错（`final_answer=(1+√13)/3`，正确 4/3；x0 符号错），且 `verified=false/check_ran=false/oversplit=true` 仍被用于播种里程碑，完成门永远过不了；
2. 交互设计器每轮强塞卡片、`TURNS_LIMIT=30` 从未生效、失败计数随 focus 变化重置，导致 13 轮不收敛。

目标：**用模型自身数学能力 + 本地题库兜底 + 硬性收敛策略**，让每道题在有限回合内要么被学生解出，要么由导师示范并收口，不再无限循环。

## 2. 非目标

- 不接 Bocha/网页搜题，不接菁优网等商业题库（R2/R3 留到后续）。
- 不引入 SymPy 求解或逐步复算；不增加每题固定的第二次求解调用。
- 不重写 teaching_agent 架构；在现有状态机/回合引擎上做收敛与契约改造。

## 3. 方案（已选）

### 3.1 本地题库匹配（R1）

新增 `problem_lookup.py`：

- 题干归一化（去空白、`$`、指令词）后，用 `pg_trgm` 的 `word_similarity` 在 `question_bank`（`scope='student'`）检索 top 3；
- 阈值 `>= 0.55` 且 `answer` 非空才命中；
- 命中后：
  - 把 `analysis` 作为 solver 的「题库标准解析」底稿（复用现有 `draft` 注入），提升解题准确率；
  - 记录 `plan["kb_match"] = {answer, source, score}`，作为参考答案；
- 未命中：完全走现有 solver，不做额外验证。

### 3.2 回合契约（A'）

`TurnOutput` 新增：

```json
"teaching_action": "ask | hint | demonstrate | summarize | finish",
"expects_student_action": true,
"card_intent": "next_step | understanding_check | none"
```

规则：

- `ask` / `hint` → `next_step`：学生算/写/选，服务端配计算卡；
- `demonstrate` / `summarize` → `understanding_check`：只允许 binary/choice 的“懂了吗”卡（懂了继续 / 再讲一遍 / 我想自己试 / 直接练一道），禁止计算卡；
- `finish` → `none` 或模型显式要求的 `understanding_check`；
- 卡片必须随当前回复一起下发（粘性 pending），不能只挂在旧消息上；
- 理解检查卡的选择是控制信号，不进入数学判答；“再讲一遍”切示范，“我想自己试”切 next_step；
- “懂了，继续”会把当前里程碑记 `taught/done` 并强制 `advance`：下一轮只能进入下一个未完成里程碑或收口，禁止重复同一解释/同一检查卡；
- 只有回复里真的有数学内容时才配理解检查卡；纯拒绝/纯过渡回合不配卡。
- 模型未输出这些字段时，按动作推断（demonstrate/summarize → understanding_check；其余 → next_step）。

### 3.3 收敛预算

- 全局：`TURNS_LIMIT = 8`（学生动作数），到顶后本轮强制 `finish`，只做总结、不发卡；
- 每里程碑：最多 2 次学生尝试；第 2 次失败升级提示，第 3 次完整示范并记 `taught`，不再追问；
- 失败计数按「当前里程碑」聚合，而不是按 focus 聚合（避免模型换措辞重置计数）；
- 里程碑最多 4 个；`required_facts` 仍由现有校验生成，但不再允许无限增播。

### 3.4 求助动作

前端已有的 `tutor_action`：

- `hint` / `help`：本轮给提示，如有具体任务则配 `next_step` 卡；
- `answer` / `skip`：本轮切「示范模式」，完整讲解当前步，不再问同一步；示范后配一张 `understanding_check`（懂了吗/再讲/自己试/练一道）；
- 这些动作只改变教学模式，不作为数学证据记录；理解检查的选择也是控制信号，不记数学证据。
- 知识卡是独立通道：`knowledge_request` 触发逻辑不变，示范/检查回合仍可同时发知识卡。

### 3.5 中途提问与闲聊

- `assessment.status=question/help` 且消息含“什么是/为什么/不懂/忘了/解释…”时，服务端补一个真实 `knowledge_request`，知识卡独立下发（内容仍由教材链路决定，无命中就诚实降级）；
- `question/off_topic` 回合不强行配计算卡/理解检查卡；原来待作答的卡保留，学生可以回到原卡继续；
- 概念提问/闲聊不消耗 8 次引导预算，只有真实教学动作（attempt/help 中的做题）才计数；
- 知识卡预算仍是每会话最多 2 张，首回合自动知识卡逻辑不变。

### 3.6 证据纪律

- “跳过/直接算/我懂了/看答案/继续”等元请求不写入 `student_evidence`；
- 只记录模型评估中 `kind=fact/strategy` 且不含元请求的数学内容。

## 4. 关键文件

- `app/skills/socratic_solver/teaching_agent/contracts.py`：TurnOutput 字段
- `.../prompts.py`：SYSTEM / DECISION / INTERACTION_DESIGNER
- `.../engine.py`：卡片门控、预算、求助动作、里程碑尝试键
- `.../state.py`：TURNS_LIMIT、里程碑上限、证据过滤
- `app/skills/socratic_solver/problem_lookup.py`：题库匹配
- `app/skills/socratic_solver/main.py`：新题入口调用题库匹配并注入 draft

## 5. 验收

- 单元测试：
  - TurnOutput 解析新字段、非法值降级；
  - demonstrate/summarize 发 understanding_check，不发计算卡；hint 有任务时发 next_step；
  - 理解检查点选不进入数学证据；
  - 同一里程碑跨 focus 的失败计数不重置；
  - 元请求不进入证据；
  - 题库匹配阈值与归一化（mock DB）。
- 真实链路（用户实测）：天津卷不再 13 轮循环；学生说“直接算/跳过”后导师示范并推进；最多 8 个学生动作内收口。

## 6. 已知限制

- 题库只有 901 道 student 题，新真题（如 2026 天津卷）可能匹配不到；此时完全依赖模型数学能力 + 收敛策略，错误参考解仍可能带偏，但不会无限循环。
- 证明题/无坐标题没有轻量数值见证；不额外验证。
- 不解决“模型答案错误”本身，只解决“错误答案导致无限循环”。
