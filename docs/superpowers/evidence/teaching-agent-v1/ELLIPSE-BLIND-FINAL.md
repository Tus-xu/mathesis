# 2014 浙江理·椭圆题 · Teaching Agent v1 盲测与深度修复报告

日期：2026-12-01
题目：椭圆 `x²/a² + y²/b² = 1 (a>b>0)`，动直线 `l` 与椭圆只有一个公共点 `P`，`P` 在第一象限；
(1) 用 `a,b,k` 表示 `P`；(2) 过 `O` 作 `l` 的垂线 `l1`，证明 `P` 到 `l1` 的距离最大值为 `a-b`。

## 结论

**PRODUCT PARTIAL PASS / BLIND TEST NOT COMPLETE。**

- 数学链路：AI 多次独立走到第 (2) 问的 `d(t)`、平方作差、`(at²−b)²`、等号条件与最终证明入口；数学正确。
- 知识库/知识图谱：真实教材引用、课程图谱、知识链、动态图均出现；图形与教材“P 取短轴端点”一致。
- 但**没有跑出最终完成卡**。最近的 run16/20/23/25 分别走到 turn 31/24/39/18；最后一段被**测试夹具的固定答案路由**卡住（不是模型 402，也不是数学错误）：夹具对“把 y0 写成含 x0,k 的式子”“分子相减”“用 k 和 y0 表示 x0”等微步骤反复提交上一步答案，AI 虽然不断拆小步骤并纠正，但 40–45 回合预算耗尽。
- 因此不能标记 FINAL COMPLETE。

## 运行证据

| 运行 | 结果 | 说明 |
|---|---|---|
| run13 | 18 步，completed=false | 首次完整到第 (2) 问 d；末尾 DeepSeek 402 |
| run16 | 31 步，completed=false | 到达最终证明卡：展开、完全平方、等号条件；当时 `\boxed{\vphantom{\frac{b}{a}}}` 未被前端识别 |
| run20 | 24 步，completed=false | 到第 (2) 问 d(t)/平方不等式，测试夹具开始循环 |
| run23 | 39 步，completed=false | 第 (1) 问收尾卡出现裸 `□` 空位；已修 |
| run25 | 18 步，completed=false | 修复后重跑；夹具仍在 y0 微步骤循环 |
| run21 | 5 步，429 | 测试请求触发限流 |
| run22 | 登录失败 | demo 短信验证码未收到 |
| run14 | 登录失败 | 手机号不在演示白名单 |

最新可用截图目录：
`docs/superpowers/evidence/teaching-agent-v1/ellipse-blind-2026-11-30-rerun25/`
`.../ellipse-blind-2026-11-30-rerun23/`
`.../ellipse-blind-2026-11-30-rerun16/`

## 深度修复（本轮）

1. **cloze 嵌套 `\vphantom` 空位（P0）**
   - `\boxed{\vphantom{\frac{b}{a}}}` 旧正则只认单层，留下不可点源码；现在用平衡花括号解析器处理任意嵌套，识别 `\boxed{}`/`\boxed{\phantom{...}}`/`\boxed{\vphantom{...}}`，保留真实 `\boxed{x+1}`。
   - 文件：`frontend/src/components/chat/interaction/ClozeFill.vue`
   - 回归：`interactionMathRender.test.ts` 嵌套 vphantom 用例。

2. **cloze 裸 `□` 空位（P0）**
   - 模型有时下发没有 `_1` 编号的 `□`，旧逻辑不生成 chip；现在按出现顺序补 `□_N`，与 blanks 对齐。
   - 回归：裸 `□` 5 空位用例。

3. **cloze `\square_1}` 括号被吞（P0）**
   - `\square_1}` 的 `}` 属于外层分母，旧归一化把它吃掉，KaTeX 报错；已拆分 `\square{1}` 与 `\square_1` 两种写法。
   - 回归：外层分母用例。

4. **自动滚动 / 卡片遮挡（P1）**
   - `DialogView.vue` 改为 `stickBottom` 流式跟随；卡片事件滚到**卡头**，不再盲目滚到底；长回复最后一行与卡片保持可见。
   - 现有长会话静态验证：`atBottom=true`、最后气泡与建议条 `overlap=0`。

5. **引导开关不同步（P1）**
   - 改为监听真实 socratic 消息/卡片，出现才置开；打开 run13 会话验证 `aria-checked=true`、`isOn=true`。

6. **卡片与当前步骤错位（P1，prompt + 服务端 guard）**
   - 交互设计器收到上一张卡摘要，并被硬性要求“导师宣布进入下一问时不得再发上一问收尾卡”。
   - `last_interaction` 已纳入 state 白名单与持久化；新增 `_stale_part1_card` 服务端 guard，拒绝“第(2)问已开始却发第(1)问卡”。

7. **知识卡引用徽标（P2，已修）**
   - 不再显示 36 位 chunk UUID；只显示可读册次 + 序号，完整书名/UUID/知识点放 tooltip。
   - `SocraticCitations.vue` + 测试。

8. **binary 英文选项（P2，已修）**
   - `yes/no/true/false` 显示为 是/否/正确/错误，提交仍用原 id；新增单测。

9. **裸下标/上标（P2，已修）**
   - `LatexText` 将 `l_1`/`y_0^2` 转为 `l₁`/`y₀²`；新增单测。

10. **椭圆焦点标签碰撞（P2，已修）**
    - 焦点标签从轴下移到轴上方/右侧，避免与 `-4/4` 刻度叠成 `F₁4`；`test_figure_conic.py` 通过。

11. **知识卡公式断行（P2，已修）**
    - `.sk-md` 内 KaTeX `white-space: nowrap` + 横向滚动，避免等号后断行。

12. **provider 整体不可用时无卡（P0 可靠性，已修）**
    - `output is None` 分支补通用 `expr_input` 兜底卡；新增 `test_turn_unavailable_still_emits_fallback_card`。

## 验证

- 前端：`vitest` 60 passed；`pnpm typecheck` 通过。
- 后端：`pytest` 54 passed（engine/state/knowledge_card/figure_conic）；`ruff check` 通过。
- 浏览器：run25 真实 1440×900；知识卡、交互卡、开关均可见；无 402（DeepSeek 在 01:21 恢复可用）。
- 运行限制：后续多次重跑被 demo 短信/聊天 429 限流截断；这是测试基础设施，不是产品模型错误。

## 仍未完成

- **最终完成卡**：没有跑出来；需要把测试夹具的固定答案路由换成“按当前微步骤生成答案”的模型驱动学生，或人工走完最后 3–5 个微步骤。
- **混合 `$...$` 文本中的中文 KaTeX warning**：cloze 的空位分段还会把少量中文送进 math mode（视觉上不是源码，但控制台有 warning）；应继续拆分文本段。
- **自动滚动/卡头定位**：静态验证通过，但需要下一次真实新卡回合复测。
- **提交**：所有改动和证据均未 commit。


## 2026-12-01 追加：首回合求解等待 + 失败升级 + 题目知识候选

这一轮按“agent 优先、prompt 引导”的方式升级，不把教学判断写成题型规则。

### 首回合参考解

- `enter_guided()` 在 `plan.solve_pending=True` 时先发 `status(stage=solving)`，最多等待
  `TEACHING_AGENT_FIRST_TURN_SOLVE_WAIT_S`（默认 6s）；到点仍未就绪则如实继续，
  prompt 限制只做题意/方向，不做深层微分解。
- 不伪造 steps；后台求解失败仍走诚实降级。

### 同一教学焦点的失败升级

- `state.step_attempts` 记录 `{key, failures, streak, last_verdict}`：
  - `failures` 按当前 focus 聚合；模型把步骤改名不会重置；
  - `streak` 仅作跨微步骤遥测，不参与“同一微步骤”2/3 次阈值，避免学生正常进入
    新步骤各错一次被误升级；
  - 交互提交的判答在生成回复前先记账，保证第 2/3 次失败当轮就生效。
- prompt 硬规则：连续失败 2 次必须升级提示；3 次必须完整示范当前步骤或收口，
  不得再拆更小步骤、不得改变题目/焦点/解法路线。
- 服务端只在 3 次时抑制新微步骤卡（防止结构性循环），不替模型编造示范内容。

### 题目知识候选（KB + KG）

- `_retrieve_draft()` 返回 `(draft, knowledge_pack)`：复用首查 RAG 结果，构造
  `chunks`（top 3 教材切片）+ `kg_path`。图谱代码优先从 `chunk_topic_links`
  取 approved 课标 topic，并回退 `kp_ids → knowledge_points.code`；
  `cnm_*` 走 `curriculum_prereq_paths`，内部码走 `kp_graph.prereq_layers`。
  已用真实 DB 的 chunk_topic_links 验证能产生 `kg_path`。
- 候选只进入模型上下文“题目知识候选（内部，可选）”，不自动发知识卡，不改变焦点/
  解法路线；学生明确概念缺口时才由模型请求知识卡。这样避免之前的知识点偏移。
- 新增 prompt 规则：候选不得改变当前解法、不得每轮引用、不得把候选当答案。

### 新增验证

- 后端 `pytest`：97 passed（engine/state/context/judge/knowledge_card/scenarios/entry；
  figure_conic 74 passed 另行验证）。
- `ruff check`：通过。
- 单测覆盖：failure streak 跨步骤、2/3 次升级指令、首回合 solving 等待、知识候选注入。

## 最终判定

不是 FINAL COMPLETE。产品侧数学、知识卡、交互渲染和大部分布局已经通过；最后一公里被测试夹具与限流卡住。下一轮应先修测试学生，再跑一次 30 回合内的完整链路，目标是出现「完成卡」并复拍最终证据。
