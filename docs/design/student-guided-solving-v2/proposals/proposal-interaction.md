# 竞稿三 · 「搭积木学堂」——交互形态驱动的苏格拉底引导链路

> 设计师：方案设计师·交互形态（三稿竞标之一）
> 日期：2026-10-26
> 状态：设计完稿，待融合评审
> 基线：工作树未提交的 socratic_solver V2（`services/api/app/skills/socratic_solver/main.py` 等，均为本轮亲读）

---

## 0. 设计立场与一句话方案

**一句话**：把「学生回答数学问题」从「打字或选 ABC」改造成「搭积木」——老师每个苏格拉底动作都对应一种可拼搭、可判定、可计分的结构化交互形态；**用哪个形态不是写死的，是每一步由规则引擎（交互形式选择器）根据「阶段 × 掌握度 × 题目特征 × 本步教学意图 × 上一步表现」算出来的**。

**三条设计立场**（对应本轮用户不满）：

1. **免打字是升级不是妥协**。结构化输入让学生的每一步作答都携带证据（哪个积木放错了、放进了哪个槽、犹豫了多久），这是打字永远给不了的诊断信号——bettermarks 的核心理念「交互输入即测评」[前沿调研 2]。数学符号打不出字的问题被「积木化」直接消解。
2. **形式即策略**。ICAP 框架（Chi & Wylie 2014）证明参与层级（Interactive > Constructive > Active > Passive）决定学习增益；选项流水线永远停在 Active（识别），证据粒度 1–2 bit，区分不了「会」与「猜对」。本方案让每一步的 ICAP 层级成为**可观测、可测试的策略输出**。
3. **规则引擎而非黑盒**。VirtualME 的铁律「transparent and verifiable」（画像构建如此，应答策略也应如此）：交互形式选择器是纯函数、确定性、单测覆盖（挂载层与 `policy.py` 同构——它本身就是零 IO 纯函数层，`policy.py:14-15`）。LLM 生成内容，代码决定形式。

**本稿可让渡与不可让渡**（供融合评审）：

- 可让渡：五阶段命名、卡片视觉、tier 阈值数值、wow moments 的取舍与优先级。
- 不可让渡：① 交互形式选择器作为 policy 纯函数层（含决策表与观测字段）；② 统一结构化作答信封（interaction envelope）数据协议——所有新形态共用一个协议、一个判定入口、一条学情回写路径；③ 开场 = 读题理解的结构化交互（圈画/分拣），绝非选择题；④ 无题门禁三层闸门。

---

## 1. 现状锚点（全部本轮亲读）

| 锚点 | 位置 | 现状事实 |
|---|---|---|
| 策略纯函数层 | `services/api/app/skills/socratic_solver/policy.py:1-472` | 六阶段 opening/guiding/detour/converging/wrapped（:24-28）、五档脚手架（:35-48）、8 轮预算（:55）、错因假设队列（:250-316）、gap 门控三触发器（:322-371）、bypass 检测（:380-397）、`build_meta_socratic` 遥测（:448-471）。**零交互形式概念**——全文件无 form/interaction 字样 |
| 开场硬编码选项 | `main.py:475-532` `_emit_opening_guide` | GUIDE_OPENING 文本流 + figure 构图帧（:511-512）+ `socratic_step_choice` 选项卡单发（:513-530），`kind:"opener"` 固定 |
| 每步新题硬编码选项 | `main.py:1430-1446` `_on_correct` 尾部 | 答对进下一步后固定发选项卡（`choice_issued` 纪律仍在） |
| 判答器 | `main.py:3852-4000` `_judge` | sympy 快速通道 + LLM JSON 九字段，输入预设是**自由文本**（`extract_math_expr` 从打字文本里抠式子） |
| 学情回写 | `main.py:2162-2248` `record_step_outcome` | 软权重表（独立 1.0/档2 辅助 0.7/档3 示范 0.5/partial 0.5…）→ `student_router._update_mastery`（BKT-lite），已真实接线 |
| 掌握度/学情服务 | `bkt.py:49-84`、`fsrs.py:28-87`、`learning_profile.py`、`kp_graph.py:52-207` | BKT 四参数预留未启用（`should_use_bkt` 零调用方）；FSRS 不进引导决策；画像只软注入 prompt；前置链有 `locate_gap`/`prereq_chain` |
| 图形底座 | `figure_renderer.py:1646,1852`、`main.py:3302` | `figure_params` → 确定性 SVG，`derive_figure_frames` 渐进帧；上传原题图有多模态描述 `_describe_original_figure`。**全部只读，无点选交互** |
| 卡内结构化作答样板 | `frontend/src/components/chat/SocraticDetourCard.vue:23-42,80-88` | input+提交 → `emit('check')` → attempt 文本协议；按钮 → tutorAction。证明「卡内作答走既有 attempt 通道」架构可行 |
| 选项承接 | `frontend/src/pages/student/DialogView.vue:411-423` `onSocraticChoice` | 点选把选项原文当 attempt 发送（`tutorAction:'attempt'`） |
| SSE 归约 | `frontend/src/components/chat/messageModel.js:89-188` | card→`mergeCardInto`、未知事件静默忽略铁律（:185-186）、`markChoiceUsed`/`markHistoryUsedChoices` 已用态、五档/阶段中文名映射（:367-397） |
| 无题也引导缺陷 | `main.py:215-241`、`kernel/router.py:439-464`、`SuggestionsGrid.vue:61,74`、`DialogView.vue:682-686` | 出题请求「引导我解一道二次函数题」含「函数」即过 `USER_QUESTION_DETECT_RE`（`smart_quiz/main.py:115`）被当题目求解；无正向闸门 |
| sympy 等价判定 | `providers/sandbox.py:188` `check_equivalence` | 已被 `_judge` 快速通道使用——表达式拼装判定可直接复用 |

---

## 2. 总体架构：一核两翼

```
                       ┌────────────────────────────────┐
                       │   交互形式选择器 choose_form()   │  ← 核（policy 纯函数层新模块 forms.py）
                       │  阶段×tier×题目特征×move×上步表现 │
                       └──────┬─────────────────────────┘
                              │ (form, params)
            ┌─────────────────┼──────────────────┐
            ▼                 ▼                  ▼
   ┌────────────────┐ ┌───────────────┐ ┌────────────────┐
   │ 免打字形态库×6   │ │ 五阶段状态机   │ │ 掌握度分层引擎   │  ← 两翼
   │ (统一信封协议)  │ │ (policy 扩展)  │ │ tier×4 可观测   │
   └────────────────┘ └───────────────┘ └────────────────┘
            │                 │                  │
            └────────切片挂载到 main.py 既有分流点（_on_attempt/_on_correct/_on_wrong/hint）──────┘
                              │
                    每轮 meta.socratic.form/tier 遥测（build_meta_socratic 扩展）
```

- **一核**：`forms.py::choose_form()`——每一步选形态的规则引擎（§4）。
- **两翼**：形态库（§5，6 种免打字形态 + 受限选择题）与分层引擎（§6，tier 规则卡）。
- **挂载原则**：不动 `main.py` 的分流骨架（detour>converging>placement>judge 的优先级 `_on_attempt:939-975` 保留），只在「生成下一轮引导」的出口处（`_emit_opening_guide`、`_on_correct` 尾部、`_on_wrong`/`_on_partial` 追问、`_on_hint` 升档）把「固定发文本+选项」替换为「问 choose_form 再按形态发交互卡」。

---

## 3. 五阶段苏格拉底状态机（policy 扩展，Brownfield ADAPT）

### 3.1 阶段模型

现状六阶段（`policy.py:24-28`）KEEP 不动（phase 值、CONTRACT 兼容、旧会话缺省 guiding 的零迁移策略 `policy.py:31` 保留），在其上做两个**子阶段扩展**（落 `plan.stage` 键，phase 语义不变，旧代码不读 stage 即无感知）：

```
phase=opening   stage=reading    读题理解：圈画条件 / 条件分拣 / 题意画像挑错 / 题型判断
phase=opening   stage=planning   拆解建模：思路地图（步骤排序）/ 路线押注 / 低档 worked example 导览
phase=guiding   (无 stage)       逐步推导：现状主循环，提问-应答-诊断-追问，每步形态由选择器定
phase=guiding   stage=reflecting 复盘反思：最后一步答对后 converging 之前
phase=converging (现状保留)      收敛确认：自我解释轮（现有 _on_soft_confirm）
phase=wrapped   stage=transfer   迁移衔接：出题反转 → 举一反三（现有 variant 链无缝衔接）
phase=detour    (现状保留)       前置补课：检验题形态跟随主题步形态
```

> 映射说明：reading/planning 是 `opening` 的细化（现状 opening 只有一轮诊断问答就进 guiding，`main.py:992-994`）；reflecting 用 `guiding` phase + stage 键表达，避免动 converging 的既有契约（`_on_soft_confirm` 放行语义）；transfer 挂在 wrapped 之后，复用完成卡四出口（`SocraticCompleteCard.vue:63-69`）的 variant 出口进入。

### 3.2 每阶段的苏格拉底 move 集（落到 prompts 与 policy）

依据 Collins & Stevens 探究教学分类学与 WBR 支架六功能（第一性原理分析的 move taxonomy 精选），每阶段限定合法 move 与合法 form（选择器在此集合内决策，**形式自由度本身受阶段约束**）：

| 阶段 | 合法 move（教学意图） | 合法 form（选择器只能从这里选） | prompt 模板（prompts.py 新增） |
|---|---|---|---|
| reading | 引导注意（mark critical features）、澄清、复述核查 | figure_mark / condition_triage / portrait_review / concept_choice（题型辨析，受限） | `READING_GUIDE_*`、`PORTRAIT_*` |
| planning | 假设承诺（押路线）、案例区分、思路外化 | sequence（含/不含干扰卡）、route_commit、worked_example 导览+self_explain | `PLAN_PROBE_*`、`ROUTE_COMMIT_*` |
| guiding | 征答、探因、提示阶梯、示范、反例冲突（entanglement）、确认理解 | expression_build / template_fill / figure_mark / error_annotate / concept_choice / free_text | 现状五档模板族 ADAPT + `ENTANGLEMENT_*` |
| reflecting | 元认知提问、复盘编码 | trajectory_replay（只读+确认）、self_explain | `REFLECT_*` |
| transfer | 预测/假设检验、出题反转 | variant_editor（条件改写点选）→ 现有 variant 链 | `TRANSFER_*` |

**policy 落码**（`policy.py` 新增，全部纯函数）：

```python
STAGE_READING = "reading"; STAGE_PLANNING = "planning"
STAGE_REFLECTING = "reflecting"; STAGE_TRANSFER = "transfer"
LEGAL_FORMS_BY_STAGE: dict[str, frozenset[str]]  # 上表的权利表达
def get_stage(plan) -> str          # 缺省 ""（guiding 中段无 stage）
def set_stage(plan, stage) -> None
def advance_reading_stage(plan, quality: str) -> str  # reading→planning 的推进规则（见 §3.3）
```

### 3.3 开场读题理解流（红线 a 的落地——绝非选择题）

`_emit_opening_guide`（`main.py:475-532`）整体重写为 reading 两幕 + planning 一幕（三幕全部免打字）：

**第一幕「把题读进眼睛」**（move=引导注意）：
- 有图题（结构化 figure 或上传原题图）：发 **figure_mark** 卡——学生在图上圈点「题目告诉你了什么」（点选坐标系对象 / 在原题照片上椭圆圈画已知条件）。判定见 §5.1。
- 纯文字题：发 **condition_triage** 卡——题干被切成短语卡（程序化切分：按标点+数学表达式边界），学生把每张卡分进「已知 / 要求 / 与本题无关（干扰）」三栏。干扰卡由出题方埋 1–2 张（题干冗余信息或仅表面相似的量）。
- 掌握度低（tier≤T1，§6）：三栏中「已知」栏已预放 1 张正确卡做示范（fading 首段），学生只需完成其余。
- **绝不出现选项卡**。

**第二幕「我读到的题意，你来当老师」**（move=澄清+复述核查；wow W1）：
- 学生完成圈画/分拣后，AI 基于学生标注 + 题解（隐藏参考解在 plan.steps）生成「题意画像」：**我读到：已知 __、要求 __、我猜你可能想先动 __**——其中按 30% 概率（或掌握度高时确定性）故意掺一处**轻度误读**（漏一个条件 / 把要求看错 / 把干扰量当已知）。
- 学生发 **portrait_review**：点选画像中「说错了的地方」或点「全部正确」。挑错成功 → move 到 planning；学生没挑出来 → AI 自我修正并解释为什么那处容易看错（防挫败：不计 wrong，只走 clarification 轮）。
- 这就是「复述-批改反转」：检查学生是否真读懂了题，形式却是学生在批改 AI——ICAP Constructive 层，证据是「漏了哪个条件」这种可定位信号。

**第三幕「先想通再动笔」**（move=思路外化/假设承诺；planning）：
- tier≤T1：**worked_example 导览**——展示同构小例（detour 物料管线 `KpResource` 已有生成能力可复用），每屏一步，嵌 self_explain 选择（「这步为什么成立？」三选一，选项对应误概念——**这是选择题的合法用法之一**：自我解释选择，非答案选择）。看完回到本题 planning 排序。
- T1<T2：**sequence 思路地图**——把本题 plan.steps 切成步骤卡 + 1–2 张干扰卡打乱，学生拖成推理链（§5.4）。
- ≥T2：**route_commit 押注**——AI 给两条路线（参考解路线 + 一条似是而非的路线），学生押哪条走得通并**必追问一句为什么**（选完弹一个理由点选）。押注后按被押路线实走，AI 在实走中验证（预测-验证，productive failure 的安全版）。

**推进规则** `advance_reading_stage`（确定性，policy）：
```
mark_quality ∈ {complete, partial, miss}   # 第一幕判定结果
miss   → 第二幕画像的「故意误读」取消，改为诚实复述+引导补标（不惩罚，重来一轮第一幕）
partial→ 第二幕正常发，但画像误读点选在学生漏标处（针对性）
complete→ 第二幕正常发
第二幕挑错成功 或 连续 2 轮未挑出（兜底）→ planning
planning 完成或跳过（学生点「直接开始做」）→ phase=guiding，进第 1 步
```

**延迟并行（顺带修不满 5 的「等后选」）**：reading 第一幕不依赖题解完成——题目进来先发 start 卡 + reading 卡（题干切分是程序化的，毫秒级），`_solve_verified` 在后台跑完再落 plan.steps 供 planning/判答用。开场首帧从「等 95~108s」（审计 A14 基线）压到题干解析完成的秒级。实施上：`_new_problem` 里把 `_solve_verified`（`main.py:3432` 起）改为 `asyncio.create_task`，reading 交互完成时 `await` 该 task；若学生飞速做完 reading 而题解未就绪，发 planning 卡前补 status「老师正在准备思路地图…」并等待（有界，超时走 degraded 既有降级）。

### 3.4 逐步推导（guiding）——现状主循环的形态化改造

`_on_correct` 尾部（`main.py:1430-1446`）与 `_on_wrong`/`_on_partial` 追问出口、`_on_hint` 升档出口，统一改为：

```
ctx_form = forms.choose_form(plan, step, tier, question_traits, last_perf, move)
# move 来自现状逻辑：答对进下一步→征答/引导注意；wrong→探因（top_hypothesis 靶点）；
# hint→提示阶梯（档位即 move 深度）；bypass/预算出口→give_step（现状保留）
yield 交互卡(ctx_form) + 一句衔接文本（_stream_student_text 泄题审查管道照走）
```

- 现状「wrong 后明确不再发选项」（`main.py:1664`）升级为「wrong 后选择器禁止 concept_choice（形式选择器规则 R10），改发 error_annotate / expression_build / 追问+批注卡」。
- 档位（scaffold_pos）与形态的映射关系进决策表（§4.2）：档 0-1 偏生成式形态，档 2=补全（template_fill 天然对应，现状 SCAFFOLD_LABELS[2] 就叫 completion——**五档与形态本就同构，这是现状埋好的接口**），档 3=worked example 导览+template_fill，档 4=give_step 揭示（现状保留）。
- **教师卡壳剧场（entanglement，wow W5）**：wrong 且 top_hypothesis 置信高（count≥2）时，AI 不直接纠错，而是「照学生的错法往下算两步」发 error_annotate 卡：「我按你的想法算下去了：…，看起来好像没问题？你帮我看看哪一步开始不对」——学生定位错误步骤才通过。判定=错误步 id 命中（确定性）。这是把错因假设的「轮转-反驳」机制（`policy.py:277-292`）从纯文本升级为结构化任务。

### 3.5 复盘反思（reflecting）与迁移衔接（transfer）

**reflecting（wow W6 消费真实会话数据）**：最后一步 correct 后、进 converging 之前（`_on_correct:1358-1382` 的 converging 分支前插一段），发 **trajectory_replay** 卡：
- 数据全部来自 plan 的真实记录（禁止生成式套话）：`steps[].scaffold_pos` 变化史、`hypotheses` 队列（你曾卡在什么错因上）、`uptakes`、`rounds_total`、提示使用次数、自我纠正次数（wrong→correct 的步）、reading 阶段漏标条件。
- 呈现为时间线：「第 2 步你先用错了判别式方向（这是很多同学都踩的坑），提示 1 之后你自己改对了——这次改对是真懂了吗？」→ 衔接 converging 自我解释（现状 `_on_soft_confirm` 保留）。
- 同屏：图谱点亮（本题 kp 及其前置的掌握度变化）+ FSRS 复习排期（`fsrs.days_until`）——**FSRS 首次进引导链路的用户可见消费**。

**transfer（wow W7）**：converging 完成进 wrapped 后，完成卡（`SocraticCompleteCard.vue` 现状四出口）之上叠 **variant_editor**：学生在原题条件上做受限改写（点选要改的条件槽 + 从候选值面板选新值，如把「二倍」改成「三倍」、把「锐角」改成「钝角」），AI 验证改写使原解法失效（跑一遍 `_solve_verified`，解法结构变化即生效），然后二选一：
- AI 解新题、学生用 error_annotate 批改 AI 的解（AI 偶尔埋一处不致命小瑕疵，学生挑出加分）；
- 或直接进现有举一反三 variant 链（`QuizSetCard` chain='variant'，`messageModel.js:279-287` 已有合并逻辑）——**保护既有能力，transfer 是它的前置增强不是替代**。

---

## 4. 交互形式选择器（红线 b 的落地——规则引擎一等公民）

### 4.1 模块与签名

新文件 `services/api/app/skills/socratic_solver/forms.py`（与 policy 同层，零 IO 纯函数，可无 DB 单测）：

```python
@dataclass(frozen=True)
class FormDecision:
    form: str            # 形态 id（§5 枚举）
    move: str            # 本步教学意图（征答/探因/示范/...）
    reason: str          # 决策依据人话（进 meta 遥测与日志，可审计）
    params: dict         # 形态参数（面板规模/干扰卡数/空位数/圈画目标数…）

def choose_form(
    *,
    phase: str, stage: str,                 # D1 阶段
    move: str,                              # D2 本步教学意图（由主循环策略先定）
    tier: int,                              # D3 掌握度分层（§6，0-3）
    question_traits: dict,                  # D5 题目特征 {has_figure, is_algebraic, is_geometric, is_wordy, steps_count}
    last_perf: dict,                        # D6 上一步表现 {verdict, uptake, latency_ms, form_used, consecutive_same_form}
    scaffold_pos: int = 0,                  # 现状档位（D3 的会话内分量）
    history: list[str] | None = None,       # 本会话已用形态序列（防疲劳用）
) -> FormDecision
```

**决策顺序（每步必经，写在函数 docstring 并单测锁定）**：先按 (phase, stage) 收缩合法集 `LEGAL_FORMS_BY_STAGE` → 再按 move 收缩（elicit 类偏生成式、commit 类可选用）→ 再按 question_traits 过滤（几何无图不发 figure_mark、代数步优先 expression_build）→ 再按 tier 定参数（面板规模/空位数/是否带 worked example）→ 最后反疲劳（`consecutive_same_form >= 2` 强制换邻档形态；`concept_choice` 永不连续两轮、永不在 opening 出现——硬编码断言）。

### 4.2 决策表（≥10 条示例规则，规则 id 进 FormDecision.reason 与遥测）

| # | 条件（阶段∧tier∧特征∧move∧上步表现） | → form | 理由（ICAP/教学依据） |
|---|---|---|---|
| R1 | stage=reading ∧ 有图（figure 或原题照片） | `figure_mark`（圈已知） | 空间证据优先于语言证据；mark critical features |
| R2 | stage=reading ∧ 纯文字 ∧ is_wordy | `condition_triage` | 分拣强迫逐条件注意，干扰卡暴露 reading 型误概念 |
| R3 | stage=reading ∧ 第二幕 | `portrait_review` | 复述-批改反转：Constructive 层的检查理解 |
| R4 | stage=reading ∧ 题型易混（KC 标注命中易混对，如椭圆/双曲线）∧ 完成 R1/R2 | `concept_choice`（**选择题合法用法：概念辨析**，且下一轮必非 choice） | 辨析是识别性任务，选择恰如其分；Eedi 诊断题模式 |
| R5 | stage=planning ∧ tier≤T1 | worked_example 导览 + `self_explain`（嵌选择） | 新手 example-first（worked example 效应）；self-explanation 促进深加工 |
| R6 | stage=planning ∧ T1<tier<T2 | `sequence`（含 1-2 干扰卡） | 思路骨架先于计算；排序暴露计划性缺陷 |
| R7 | stage=planning ∧ tier≥T2 ∧ 多解法题 | `route_commit` + 追问理由 | 假设承诺加倍投入；预测-验证（productive failure 安全版） |
| R8 | guiding ∧ 代数变形步 ∧ tier<T3 | `expression_build`（面板符号数：T0=6 → T2=12） | 免打字的算式推进；面板规模=脚手架旋钮 |
| R9 | guiding ∧ 几何/函数步 ∧ 有 figure | `figure_mark`（点关键对象：交点/顶点/对称轴） | 与解题步骤一致的图上交互（学生端规则 15.4） |
| R10 | guiding ∧ wrong ∧ hypothesis.count≥2 | `error_annotate`（教师卡壳剧场） | entanglement：用自己的错路推出冲突，瓦解误概念 |
| R11 | guiding ∧ wrong ∧ misconception=formula ∧ tier≤T1 | `template_fill`（挖掉公式关键空位） | 公式级缺口用完型补，重打公式不如填关键字 |
| R12 | guiding ∧ 刚展示 worked example（档 3） | `template_fill`（同构题空位数 = 6−2×tier） | fading：例题→完型→独立（Renkl；空位随掌握度增） |
| R13 | guiding ∧ tier=T3 ∧ 连续 2 步 correct∧absorbed∧未用提示 | `free_text`（或语音 LaTeX 回填） | expertise reversal：撤结构化支架，保留自由度 |
| R14 | hint 动作 ∧ 本步已发过 2 次 hint | form 降格为 `template_fill`（把「再要提示」变成「填出来」） | gaming 防御：改变交互形式而非无限供提示（Baker hint abuse 结论） |
| R15 | reflecting | `trajectory_replay`（+图谱点亮+FSRS 排期） | 复盘必须消费会话实证，禁止生成式套话 |
| R16 | transfer | `variant_editor` → 既有 variant 链 | 出题反转=最高阶参与；护住举一反三 |
| R17 | 任意 ∧ `consecutive_same_form ≥ 2` | 换同 move 邻档形态 | 防形态疲劳 |
| R18 | 任意 ∧ 上轮已是 `concept_choice` | 禁止 `concept_choice` | 选择题永不连续 |

**选择题的恰当与不恰当（成文进 forms.py docstring 与测试）**：
- 恰当：① 概念辨析/易混区分（R4）；② 自我解释选择嵌在 worked example 中（R5）；③ 低代价假设承诺且随后必追问理由（R7）。共同点：判定对象是「概念/理由/承诺」，不是「答案」，且永不连续。
- 永不恰当：开场（红线 a）；连续步骤推进（选项流水线）；作为 default（无规则命中时回落 `free_text`+追问，不回落 choice）。

### 4.3 挂载点（main.py 改动定位）

| 挂载点 | 现状行为 | 改为 |
|---|---|---|
| `_emit_opening_guide` :475-532 | 文本+选项卡 | reading 三幕（§3.3），第一幕后台并题解 |
| `_on_correct` :1430-1446 | 下一步固定选项卡 | `choose_form`（R6-R9/R12 按步特征） |
| `_on_correct` converging 分支 :1358-1382 | 直接进自我解释 | 先 reflecting（trajectory_replay）再 converging |
| `_on_wrong`（wrong 后追问出口） | 纯文本追问（:1664 不再发选项） | `choose_form`（R10/R11） |
| `_on_hint` :774-852 | 档位+1 文本 | 档位+1 且 form 随档重选（R14 等） |
| detour 检验（`SocraticDetourCard` 内 input） | 打字 input | 检验题形态跟主题步形态（卡内渲染对应交互组件） |
| `_sediment_session`/complete 卡 | 四出口 | 叠 transfer 入口（variant_editor） |

**观测**：`policy.build_meta_socratic`（:448-471）扩展 `form`、`form_reason`、`tier`、`stage` 四字段——「不同掌握度走可观测的不同链路」的验收即从该遥测聚合（§11）。

---

## 5. 免打字交互形态库（≥4 种；本稿 6 种 + 受限 choice + free_text）

### 5.0 统一数据协议：交互信封（interaction envelope）

**下发**（SSE `card` 事件，`messageModel.js` 既有归约路径零改动兼容）：

```json
{
  "type": "card",
  "data": {
    "card_type": "socratic_interaction",
    "session_id": "…", "step_no": 3, "interaction_id": "ix_9f2…",
    "form": "expression_build",
    "move": "elicit",
    "prompt": "把这一步的等式拼出来",
    "spec": { /* per-form 物料，见下 */ },
    "allow_skip": false, "skip_label": "不知道怎么拼"
  }
}
```

**提交**（复用 attempt 通道，前端零新增传输层——`useChat.doSend` 的 context 透传即可，`useChat.js:369-387`）：

```json
{
  "text": "[交互作答] expression_build",
  "context": {
    "tutor_action": "attempt",
    "tutor_session_id": "…", "tutor_step_no": 3,
    "interaction": {
      "interaction_id": "ix_9f2…", "form": "expression_build",
      "payload": { /* per-form 应答，见下 */ },
      "spent_ms": 18400
    }
  }
}
```

后端 `main.py:run`/`_followup` 从 params 取 `interaction` 字段分流到 `_on_interaction`（与 `_on_attempt` 并列的新入口，进 `_on_attempt` 之前的 reading/planning 阶段与 guiding 的形态作答都走它；无 interaction 字段照旧走文本判答——**自由文本通道永久保留，向后兼容**）。`agent_router.py` 的 context 白名单加 `interaction` 一个键（:765-772 两处同步的纪律不变）。

**判定出口统一**：每种 form 的判定器返回与 `_judge` 同构的九字段 verdict（`main.py:3852-4000` 契约），后续 `record_step_outcome`/假设队列/预算/progress 卡全部复用——**学情回写路径零分叉**。

---

### 5.1 F1 `figure_mark` 图上圈点标注

**用途**：reading 圈已知、函数/几何步点关键对象、原题照片圈条件。
**spec**：
```json
{
  "mode": "tap_targets | lasso_regions",
  "figure": { "event 载荷或 figure_params 快照" },
  "targets": [ {"id":"T1","label":"对称轴","hint":"想想图形的骨架"}, … ],   // tap 模式（结构化图）
  "regions": [ {"id":"R1","desc":"题干给出的已知长度"} ],                    // lasso 模式（原题照片）
  "min_picks": 2, "allow_extra": true
}
```
**payload**：`{"picked": ["T2","T3"], "lasso": [{"id":"L1","bbox":[x,y,w,h],"points":[…] }], "extra_notes": []}`。
**判定**：tap 模式=目标 id 集合比对（确定性，毫秒级；命中区域由 `figure_params` 关键点坐标派生，后端在 spec 里就下发可命中半径）；lasso 模式=圈选区域截图 + 题干条件清单走多模态 LLM 判定（`_describe_original_figure` 的通道复用，15s 超时同 `_JUDGE_TIMEOUT_S`，超时回落 clarification「老师没看清你圈的是哪里，用文字告诉我」）。部分对=漏标项进 teaching 上下文做针对性追问。
**证据粒度**：picked 集合 → 诊断「漏了哪类条件」（数值/关系/约束），误概念编码 reading；weight=1.0（生成式证据）。
**防泄题**：targets 的 label 禁含答案对象（构图帧同现状 frame_limit 纪律，`main.py:511-512`）。

### 5.2 F2 `condition_triage` 条件分拣

**用途**：reading 文字题三栏分拣。
**spec**：`{"cards": [{"id":"c1","text":"AB ⊥ AD","truth":"given|goal|distractor"}…打乱], "bins": ["已知","要求","无关"], "pre_sorted": ["c1"]}`（pre_sorted=tier 低时示范位）。
**payload**：`{"assignment": {"c1":"given","c2":"goal",…}}`。
**判定**：逐卡比对（确定性）。全对→complete；goal 放错→「要求看错」重误概念（直接进 portrait_review 靶点）；distractor 误入已知→「把无关量当条件」（记录进 hypotheses）。weight=0.9。
**切分实现**：题干按标点+`$...$`/数字边界程序切分（无 LLM 也可运行；truth 标注由题解步骤断言对齐，LLM 仅辅助标注、失败时三栏降级为两栏去掉无关栏）。

### 5.3 F3 `expression_build` 表达式拼装（符号面板+结构槽）

**用途**：guiding 代数步「写下一步」、detour 检验。
**spec**：
```json
{
  "slots": [ {"id":"s1","kind":"expr","accept":"latex","seed":"2x-3"} ],  // 常见：把上一步式子作为 seed，学生拼变换结果
  "palette": [ {"t":"num","v":"3"}, {"t":"var","v":"x"}, {"t":"op","v":"="}, {"t":"frac"}, {"t":"sqrt"}, {"t":"^"} ],
  "palette_size": 8, "structure_hint": "等式两边同时 +3"
}
```
**payload**：`{"s1": {"tokens": […], "latex": "x^2=3+3"} }`（前端拼装器输出线性化 latex + token 序列）。
**判定**：`check_equivalence`（`providers/sandbox.py:188`，_judge 快速通道同款）等价比对参考步表达式；不等价时再跑一次「差异定位」：sympy diff 结构比对找第一处分叉（系数/符号/项数），映射到误概念（formula/calculation）。部分分：槽位级（多槽题逐槽判）。weight=1.0。
**面板=脚手架**：palette_size 由 tier 决定（R8），且**含 2 个干扰符号**（本步用不到但相关章节常见）——干扰符号被使用本身就是诊断信号。
**上限**：拼装器不支持超长推导（>12 token 提示转 free_text），保证「积木感」不沦为「打字模拟器」。

### 5.4 F4 `sequence` 步骤排序 / 思路地图

**用途**：planning 思路骨架、复盘重排。
**spec**：`{"cards": [{"id":"k1","text":"设未知数并列出面积等式","is_step":true}, {"id":"d1","text":"对两边开平方（干扰：需非负前提）","is_step":false}…], "allow_cycles": false}`。
**payload**：`{"order": ["k1","k3","k2","d1"]}`。
**判定**：is_step 卡的相对次序 vs `plan.steps` 的参考次序（全序精确匹配；多解法题用偏序——每步只与其 KP 前置构成偏序，拓扑合法即过，引用解法由 LLM 在物料生成时标注可选平行组）。干扰卡被排入→按其预设误概念编码写 hypotheses（Eedi 模式）。weight=0.8。
**出料**：步骤卡文本从 plan.steps 的 assertion 程序化改写（去结论性措辞，防泄题：改写后逐卡过 `find_leak`）。

### 5.5 F5 `template_fill` 填空模板（faded worked example）

**用途**：档 2「补全」（现状 SCAFFOLD_LABELS[2] 语义的形态化）、档 3 示范后模仿、formula 型 wrong。
**spec**：`{"template_latex": "$x = \\dfrac{-b \\pm \\sqrt{b^2 - ⬜}}{2⬜}$", "blanks": [{"id":"b1","answer_kind":"expr","candidates":[…点选候选]}], "blank_count": 2}`。
**payload**：`{"b1": "4ac", "b2": "a"}`（候选点选或小面板拼装，不要求打字）。
**判定**：逐空 `check_equivalence`/精确匹配；空级诊断直接映射误概念（求根公式挖空位=formula 缺口定位到具体位置）。weight=0.7（对应现状档 2 软权重 0.7，天然对齐）。
**空位生成**：worked example 物料（detour 管线 `KpResource` 缓存）上程序化挖空（运算符/系数/中间量三类空位优先级），blank_count 由 tier 定（R12）。

### 5.6 F6 `error_annotate` 找错批注（含教师卡壳剧场）

**用途**：wrong 后探因、高掌握度批判任务、复盘错题、transfer 批改 AI。
**spec**：`{"lines": [{"id":"L1","latex":"$\\Delta = b^2+4ac$","annotable": true}, …], "question": "哪一行开始不对？为什么？", "reason_palette": [{"id":"r1","text":"判别式符号记错"},…]}`。
**payload**：`{"bad_line": "L1", "reason": "r1"}`。
**判定**：bad_line 精确比对（教师卡壳剧场中错误步 id 由生成时注入，确定性）+ reason 选项映射误概念（双判定）。weight=1.0（批判>识别，且定位信息直接写 hypotheses 与 BKT）。**专业反转效应**：tier=T3 时主动用（看例题已无益，批判任务有益）。
**物料**：教师卡壳的「沿错路计算」由 LLM 生成（`ENTANGLEMENT_*` prompt：拿学生原式按其错误继续推 2-3 行），生成后程序化校验——错误行必须真实包含学生的错误模式（从 hypotheses 的 error_move 校验子串），防「假错路」。

### 5.7 F9 `concept_choice` 受限选择题 + F0 `free_text`

- `concept_choice`：协议即现状 `socratic_step_choice`（`main.py:520-530`/`DialogView.vue:411-423`）复用，仅限 R4/R5/R7 三种语境（§4.2），且 R18 硬约束连续性。选项作答纪律 prompt（`prompts.py:453-461`）沿用。
- `free_text`：主输入框现状通道保留；高掌握度升格（R13）与一切兜底。语音转 LaTeX 回填（`DialogView.vue:171-174` latex_rendered）作为 free_text 的免打字补充通道在此提示可用。

### 5.8 形态×判定一览（证据粒度与学情回写权重）

| form | 判定方式 | 部分分 | weight（对齐现状软权重表） | 回写信号 |
|---|---|---|---|---|
| figure_mark(tap) | id 集合确定性比对 | ✓（漏标清单） | 1.0 | 漏条件类型→reading 误概念 |
| figure_mark(lasso) | 多模态 LLM（15s 超时回落） | ✓ | 0.9 | 同上 |
| condition_triage | 逐卡确定性 | ✓ | 0.9 | goal/distractor 混淆→hypotheses |
| expression_build | check_equivalence+分叉定位 | ✓（槽位级） | 1.0 | 第一分叉→formula/calculation |
| sequence | 偏序拓扑确定性 | ✓ | 0.8 | 干扰卡入列→预设误概念 |
| template_fill | 逐空等价/精确 | ✓（空级） | 0.7 | 空位定位 formula 缺口 |
| error_annotate | 行 id+理由双判定 | ✗（定位即对错） | 1.0 | 定位+误概念直写 hypotheses/BKT |
| concept_choice | 选项比对（现状） | ✗ | 0.5（现状档 2 口径） | 选项→误概念（Eedi 模式） |
| free_text | 现状 _judge | 现状 | 现状表 | 现状九字段 |

---

## 6. 掌握度分层规则引擎（不满 3 的落地——数据已有，让它真正做决策）

### 6.1 tier 推导（新服务 `app/services/learner_tier.py`）

聚合**四源已有数据**（不新建表、不平行内核）：

```python
def derive_tier(*, kp_codes, mastery_map, bkt_enabled, p_known, fsrs_r, weak_top3, prereq_min, session_signals) -> int
```

- **源 1 掌握度**：`student_router._update_mastery` 的 BKT-lite 现值（`mastery_map`）；当 `bkt.should_use_bkt(user_answer_count)`（`bkt.py:49`）为真时切换 `bkt_update` 增量 p(L)——**BKT 预留接口首次被引导链消费**。
- **源 2 FSRS 遗忘**：`fsrs.retrievability(days_since, estimate_stability(...))`（`fsrs.py:28-40`）——本题相关 kp 的 r<0.5 视为「学过但正在遗忘」，tier 封顶 T1 并在 reading 阶段给微回顾提示。**FSRS 首次进引导决策**。
- **源 3 画像**：`learning_profile` 的 weak_top3 命中本题 kp → 降一档。
- **源 4 前置链**：`kp_graph.prereq_chain` 上最低掌握度 <0.4 → 触发现有 detour 门控（现状 `_opening_gate_detour`，`main.py:460-468`），detour 完成前 tier 按 T0 对待。
- **会话内信号**（动态分量）：连续 correct∧absorbed∧未用提示 ≥2 步 → +1；同步 2 错/gap 门控命中 → −1（并可能触发 detour）。

**分层**：T0 cold（p<0.4 或前置缺口）/ T1 emerging（0.4–0.6 或遗忘中）/ T2 developing（0.6–0.85）/ T3 proficient（≥0.85）。

### 6.2 四档规则卡（可观测的不同链路——每档一张，全部进 `policy.py` 常量表 `TIER_RULES`）

| 维度 | T0 cold | T1 emerging | T2 developing | T3 proficient |
|---|---|---|---|---|
| 起步档（对齐 `starting_scaffold` :167-185） | 1 | 1 | 0 | 0 |
| reading 示范 | 已知栏预放示范卡 | 无 | 无 | reading 可跳过（R13 类推） |
| planning 形态 | worked example 导览+self_explain | sequence（无干扰卡） | sequence（含干扰卡） | route_commit 押注 |
| 提示阶梯深度 | 5 级（概念→平行同构例→bottom-out） | 4 级 | 3 级 | 2 级（点一句即收） |
| worked example | **必须**（先看懂再动手） | 常给（example-problem 对） | 卡住才给（completion problem） | **禁止**（expertise reversal：对熟手是噪声） |
| expression_build 面板 | 6 符号 | 8 | 10 | 12+干扰 |
| template_fill 空位数 | 1–2 | 2–3 | 3–4 | —（不用） |
| 讲解粒度 | 半推理动作一句 | 一推理动作 | 一步 | 只点关键分叉 |
| 合法 form 集 | 全形态（偏结构化） | 全形态 | 全形态 | 偏 free_text/error_annotate/variant_editor |
| 换挡宣告 | 见 §6.3 | 同 | 同 | 同 |

**规则卡即验收物**：每轮 `meta.socratic.tier + form + scaffold_level` 落库（LearningEvent 既有通道），聚合查询即可证明「不同掌握度走了不同链路」（§11 A3）。

### 6.3 动态换挡（会话中升降级，且**让学生看见**——wow W4）

- 升挡：连续 2 步 `correct ∧ scaffold_pos≤1 ∧ 未用提示` → tier+1，进度卡上显式宣告：「这两步你都是独立做对的——下一步我只提示更少了，你自己来。」（同时 next_step_start_pos 按现状渐退 :208-210）。
- 降挡：`frustration_gate_hit`（`policy.py:322-338`）或同点 2 错 → tier−1（或触发 detour，现状门控保留），宣告：「这步有点难，我陪你拆小一点。」
- 换挡事件写 `plan.tier_history`（含时间与触发原因），reflecting 的轨迹回放消费它。
- tier 变化必须走 `policy.transition_tier()` 纯函数（夹逼 0..3 + 记录历史），禁止散落 ad-hoc 改动。

---

## 7. 题目门禁（不满 4 的落地——无题不得引导，三层闸门）

### 7.1 后端 skill 入口闸门（主闸）

`main.py:run`（:168-258）在进入 `_new_problem` 前新增 `_problem_gate(question, image_file_ids) -> GateResult`：

```python
class GateResult: ok: bool; kind: "pass|need_problem"; reason: str

# 判定（全部确定性，零 LLM）：
# ① 有 image_file_ids → pass（上传题图本身就是题，保护「上传题目并获得讲解」能力）
# ② 命中出题意图特征（出一道|出一题|来一道|给我找一道|出题|来个题|难度…的题）→ need_problem
# ③ 题干结构特征 ≥2 类共存 → pass：
#    A 数学对象（方程/函数/三角形/圆/数列/向量/…）
#    B 求解指令（求|解|证明|计算|判断|比较|…）
#    C 数据充分（≥2 个数字/代数式 或 完整命题句）
# ④ 现状 USER_QUESTION_DETECT_RE 兜底口径保留用于「指代回落」场景（:229-241），不作为放行依据
```

- `need_problem` 时发**出题引导卡**（复用 `socratic_interaction` 信封，form=`problem_intake`）三入口：
  1. **AI 出题**：点选「知识点 + 难度」chips → 内部转 `smart_quiz` 出题 → 出题卡上带「带我一步步解」按钮（`tutorAction:'attempt'` 语义衔接）→ 无缝进引导链。**「引导我解一道二次函数题」的场景被完整接住而不是被拒**。
  2. **拍照上传**：唤起现有上传（图片附件通道 `agent_router.py:860-871` 透传不变）。
  3. **题库选题**：跳练题中心（PATH_MAP 已有 `/practice`，`DialogView.vue:444`）。
- 会话粘连路径（active/动作）不受闸门影响——只有「无会话且无题干」的 `_new_problem` 路径过闸。

### 7.2 路由层闸门（辅助）

`kernel/router.py:439-464` L0 强意图分支加同款出题意图检测（共享一个正则常量，从 `smart_quiz` 或 `socratic_solver.parsing` 导入，两处不各自维护）：命中出题意图 → 改派 `smart_quiz`（出完题再进引导，走 7.1 的入口 1）。

### 7.3 前端入口闸门（体验层）

- `SuggestionsGrid.vue:61,74` 两条无题建议改为「出一道二次函数题，用引导式带我解」→ `skillKeys:['quiz']` 出题后进引导（与 7.1 入口 1 同链路）；「薄弱点」建议改为「测一测我的薄弱点再挑一道带我解」（placement 消费）。
- `DialogView.vue:682-686` kp 深链文案同改（发给出题意图而非解题技能）。
- 前端不做拦截判定（单一事实源在后端 gate），只改入口语义，避免双端规则漂移。

---

## 8. Wow Moments 清单（7 条，逐条可验收）

| # | Wow 点 | 学生感受 | 验收方法（验收官可逐条核查） |
|---|---|---|---|
| W1 | **圈画读题 + 题意画像挑错**：开场在题上圈点/分拣，AI 复述「我读到的题意」请你当老师挑错 | 「AI 让我改它的作业」 | 新会话首两轮事件流：① 无 `socratic_step_choice`（红线 a）② 存在 `socratic_interaction{form:figure_mark|condition_triage}` ③ 随后存在 `portrait_review` 且含学生挑错结果；e2e 断言开场两轮内 choice 卡零出现 |
| W2 | **思路地图 + 押注路线**：步骤卡排成推理链（有干扰卡）；高手先押哪条路线走得通再实走 | 「先赢一盘再开打」 | planning 阶段下发 `sequence`/`route_commit` 卡；押注后引导确实沿被押路线推进（meta.form_reason 含 route）；干扰卡入列产生 hypotheses 记录 |
| W3 | **表达式积木**：符号面板点选拼出下一步，sympy 等价判定，错了告诉你「第一个分叉在哪」 | 「数学不用打字了」 | `expression_build` 提交后：等价→correct；构造不等价样本→反馈含分叉定位（非字符串 diff）；面板符号数随 tier 变化（T0 会话 6 个 vs T3 会话 12 个，遥测可查） |
| W4 | **换挡看得见**：掌握度升降时进度卡显式宣告「你赢得了更少的提示」 | 「我在变强，它知道」 | `plan.tier_history` 非空且带触发原因；连对 2 步的会话中进度卡文案含升挡宣告语；meta.socratic.tier 随之变化 |
| W5 | **教师卡壳剧场**：AI 照你的错路算下去，请你喊停在哪行 | 「我抓住了老师的错」 | wrong×2 会话触发 `error_annotate`（剧场模式）；生成物料含学生原错误模式（程序校验）；学生定位行 id 判定确定性通过 |
| W6 | **思维轨迹回放**：复盘卡用会话真实数据回放「你在哪卡过、提示救过几次、自己纠正几次」+图谱点亮+FSRS 排期 | 「它真的记得我怎么学会的」 | reflecting 卡内容与 plan 实录逐项对得上（hypotheses/uptakes/rounds_total——测试断言回放数据源为 plan 记录而非 LLM 生成）；FSRS 排期日数与 `fsrs.days_until` 一致 |
| W7 | **出题反转**：你改一个条件让原解法失效，AI 重解、你来批改 | 「我给 AI 出题」 | transfer 卡改条件后后台重解且解法结构变化（对比 plan.steps 结构）；批改模式学生挑出 AI 埋的瑕疵有加分反馈；不改条件直接进 variant 链的旧路径仍可用（举一反三不回退） |

---

## 9. Brownfield 映射表（KEEP / ADAPT / CREATE，禁止平行内核与套表）

| 领域能力 | 决策 | 现状实现 | 本稿动作 |
|---|---|---|---|
| 六阶段状态机 | KEEP+ADAPT | `policy.py:24-31` | phase 值不动；加 `plan.stage` 子阶段键与 `LEGAL_FORMS_BY_STAGE` |
| 五档脚手架/权变/预算/假设队列/gap/bypass | **KEEP（整体继承）** | `policy.py:35-442` | 零改动（形态选择器消费档位，不替代档位） |
| 判答器 `_judge` | KEEP+ADAPT | `main.py:3852-4000` | 保留（free_text 通道）；新增 per-form 判定器输出同构九字段 |
| 学情回写 `record_step_outcome` | KEEP+ADAPT | `main.py:2162-2248` | weight 表扩 per-form 权重（§5.8），写路径不变 |
| 选项卡协议 | KEEP（降格为受限形态） | `main.py:513-530`、`DialogView.vue:411-423` | `concept_choice` 语境受限（R4/R5/R7），传输与渲染零改动 |
| 防泄题/复读/模板腔管线 | **KEEP（整体继承）** | `main.py:4004-4181`、`parsing.find_leak` | 交互卡物料文本同走审查（spec 生成后逐项 find_leak） |
| detour/placement 物料管线 | KEEP+ADAPT | `main.py:1813-2105,2510-2522` | worked example 物料复用（template_fill 挖空、导览）；检验题形态跟主题形态 |
| 图形渲染 | KEEP+ADAPT | `figure_renderer.py:1646,1852`、`figures.py` | 渲染零改动；新增前端点选层（命中半径由后端在 spec 下发） |
| BKT | ADAPT（启用预留） | `bkt.py:49-84` | `should_use_bkt` 首个真实调用方（learner_tier 聚合） |
| FSRS | ADAPT（进决策） | `fsrs.py:28-87` | retrievability 进 tier 封顶 + reflecting 排期展示 |
| 画像/图谱 | KEEP+ADAPT | `learning_profile.py`、`kp_graph.py` | weak_top3 进 tier；前置链进 detour 门控（现状已接，A15 对齐是前置任务 §12） |
| SSE 归约/卡片注册 | KEEP+ADAPT | `messageModel.js:89-188,446-452` | 新 card_type 走 mergeCardInto 既有路径；usedChoices 语义扩展到 interaction 卡 |
| 卡内作答通道 | KEEP | `SocraticDetourCard.vue:80-88` | 同构复用：interaction 提交也走 attempt 通道（context.interaction 扩展键） |
| 举一反三/错题本/双师课堂/上传讲解 | **KEEP（保护不回退）** | variant 链、error_book、DualView、image_file_ids | transfer 是 variant 链前置增强；门禁 ① 放行图片上传；DualView 的 socratic 承接（onAskSocraticChoice 同契约）同步扩 interaction |
| 交互形式选择器 | **CREATE**（新代码，无同能力实现——审计证实 grep 零命中） | — | `forms.py` 新文件 |
| 形态库组件 | CREATE（前端渲染器为新增；判定复用 sandbox/kp 等已有服务） | — | `SocraticInteractionCard.vue` + 子组件 |
| learner_tier 聚合 | CREATE（聚合层，无新表） | — | `app/services/learner_tier.py` 纯函数 |
| 数据库 | **零新表**（防套表） | — | 全部状态落 `plan` JSONB（stage/tier_history/interaction 历史）+ 既有 LearningEvent |

---

## 10. 文件级任务清单

### 10.1 后端（services/api）

| # | 文件 | 任务 | 要点 |
|---|---|---|---|
| B1 | `app/skills/socratic_solver/forms.py` **新增** | FormDecision/choose_form/LEGAL_FORMS_BY_STAGE/决策表 R1-R18/反疲劳与 choice 硬约束 | 纯函数；每条规则独立单测；reason 进遥测 |
| B2 | `app/skills/socratic_solver/interactions.py` **新增** | per-form 物料生成器（spec 组装+find_leak 审查）与判定器（§5 各形态），统一输出 _judge 九字段 | expression/sequence/triage/template 判定全确定性；lasso/教师卡壳物料生成走 LLM+程序校验 |
| B3 | `app/skills/socratic_solver/policy.py` 修改 | stage 常量与 get/set_stage、advance_reading_stage、TIER_RULES 常量表、transition_tier、build_meta_socratic 扩 form/form_reason/tier/stage 四字段（:448-471） | 全部向后兼容（新键旧会话缺省） |
| B4 | `app/skills/socratic_solver/prompts.py` 修改 | 新模板族：READING_GUIDE_*、PORTRAIT_*（画像生成+故意误读注入指令）、PLAN_PROBE_*、ROUTE_COMMIT_*、ENTANGLEMENT_*（沿错路推演+含学生错误模式的校验说明）、REFLECT_*、TRANSFER_*；现状五档族保留（ADAPT 少量占位符） | 模板与 move×form 对齐；每模板带泄题纪律段 |
| B5 | `app/skills/socratic_solver/main.py` 修改 | ① run() 加 `_problem_gate`（:246 前）与出题引导卡；② `_emit_opening_guide` 重写为 reading 三幕+题解后台并行；③ `_on_interaction` 新分流（_on_attempt 前置）；④ `_on_correct`/`_on_wrong`/`_on_hint` 挂 choose_form（:1430-1446 等四出口）；⑤ converging 前插 reflecting；⑥ wrapped 后 transfer 入口；⑦ detour 检验形态跟随 | 分流优先级骨架不动；断流三 commit 点纪律保持；`_sediment_session` 补 form/tier 观测 |
| B6 | `app/gateway/agent_router.py` 修改 | tutor_action 白名单与 context 透传加 `interaction` 键（:765-772/:780-787 两处同步纪律） | 无新认证/新 header |
| B7 | `app/gateway/kernel/router.py` 修改 | L0 强意图分支（:439-464）前查出题意图→改派 smart_quiz（正则与 B5 共享常量） | 单一事实源 |
| B8 | `app/services/learner_tier.py` **新增** | 四源聚合 derive_tier + fsrs/bkt 首次消费点 | 纯函数 + 缓存装饰可选 |
| B9 | `app/skills/smart_quiz/main.py` 修改（小） | 出题卡带「引导式带我解」衔接按钮字段（payload 增 guide_hook） | 出题能力 KEEP |
| B10 | 测试 | `tests/test_socratic_forms.py`（选择器决策表全规则）、`test_socratic_interactions.py`（各形态判定器+物料审查）、`test_socratic_v2.py` 扩（reading 流/门禁/换挡/reflecting 实证回放）、`test_socratic_sim_student.py` 扩三 persona 断言 form 分布随 tier 分化 | 模拟学生回归必跑 |

### 10.2 前端（frontend）

| # | 文件 | 任务 | 要点 |
|---|---|---|---|
| F1 | `components/chat/SocraticInteractionCard.vue` **新增** | 统一交互卡壳（prompt/spec/跳过/已用态），按 form 分发子组件；提交走 doSend(text, {tutorAction:'attempt', interaction:{...}}) | 与 SocraticDetourCard 同构 |
| F2 | `components/chat/interaction/` **新增目录** | `ExpressionBuilder.vue`（槽位+面板+token 栈，输出 latex）、`SequenceBoard.vue`（拖拽排序+干扰卡）、`ConditionTriage.vue`（三栏分拣）、`FigureMarker.vue`（SVG 点选/圈画层，读 figure 事件载荷）、`TemplateFill.vue`（空位+候选点选）、`ErrorAnnotator.vue`(行选择+理由面板)、`VariantEditor.vue`（条件槽改写） | 全部纯展示组件，状态本地、提交即抛 |
| F3 | `components/chat/messageModel.js` 修改 | interaction 卡进 mergeCardInto 既有路径（无需改 card 枚举）；`markHistoryUsedChoices` 扩 interaction 已用判定；PHASE_ZH 扩 stage 中文名 | 未知事件静默铁律保持 |
| F4 | `components/chat/MessageBubble.vue` 修改 | 卡分支加 socratic_interaction；choiceLead 语境文案扩 reading/planning（后端 lead 下发的遗留项一并接上） | |
| F5 | `pages/student/DialogView.vue` + `DualView.vue` 修改 | onInteractionSubmit 承接（与 onSocraticChoice 并列，双视图同步纪律）；建议卡/深链改造（§7.3） | DualView 同契约 |
| F6 | `components/student/SuggestionsGrid.vue` 修改 | 无题引导建议改为出题+引导语义 | |
| F7 | 测试 | `test/socraticInteractionChat.test.ts`（信封归约/已用态/提交通道）、`useChat-tutorContract.test.ts` 扩 interaction 透传；`e2e/demo-seed-verify.mjs` 扩 W1 断言（开场两轮无 choice 卡+存在 interaction 卡） | |

---

## 11. 验收矩阵（关键行；验收官按此逐条核查）

| 项 | 验收方法 | 对应要求 |
|---|---|---|
| A1 开场非选择题 | 新会话事件流断言：reading 两轮内 `socratic_step_choice` 零出现、`socratic_interaction` 存在且 form≠choice | 红线 a / W1 |
| A2 全链路形态非硬编码 | 代码审阅：main.py 四出口均经 choose_form；同一阶段不同 tier/表现的会话（模拟学生三 persona）form 序列不同（sim 回归断言分布分化） | 红线 b |
| A3 掌握度可观测分层 | LearningEvent 聚合：T0 与 T3 会话的（form 分布、worked example 使用率、提示深度均值）四项指标显著不同；TIER_RULES 常量即规格 | 不满 3 |
| A4 免打字形态 ≥4 且协议完备 | forms 枚举 6 种免打字；每形态有 spec/payload/判定器单测；判定含部分分与误概念回写 | 不满 2 |
| A5 无题不引导 | 「引导我解一道二次函数题」→ 出题引导卡（三入口），TutorSession 零创建（DB 断言）；上传图片照常进链 | 不满 4 |
| A6 学情数据被消费 | BKT（should_use_bkt 路径）、FSRS（retrievability/days_until）、weak_top3、prereq_chain 在 learner_tier 与 reflecting 各有调用点（代码+遥测双证） | 不满 3 |
| A7 wow 逐条 | §8 表每条的验收列 | 不满 5 |
| A8 既有能力不回退 | 举一反三 variant 链、错题本收录（判错自动入本）、DualView 承接、上传题图讲解、hint/answer/bypass/预算出口全部回归通过（test_socratic_v2.py 100 项 + 新增） | 硬约束 7 |
| A9 防泄题不弱化 | 交互物料（含 portrait 误读注入、sequence 卡改写、entanglement 错路）全部过 find_leak 单测；新模板纳入泄题纪律审查 | 现状强项继承 |
| A10 延迟 | 开场首帧（start+reading 卡）≤ 题干解析时间+2s（不再等题解）；题解后台并行，planning 前就绪率 >95%（遥测） | 不满 5 附带 |

---

## 12. 风险与依赖

| 风险 | 对策 |
|---|---|
| A15 边表编码未对齐 → locate_gap 零邻接 → detour/tier 前置源空转 | 本稿不修复 A15（上一轮遗留，独立任务），但 tier 推导对 prereq 源 fail-open（缺数据=T2 中性档），并在 meta 遥测打 `prereq_unavailable` 标记——空转可观测而非静默 |
| KC 标注 3s 失败 → 无 kp_code → tier 退化为会话内信号 | 同现状降级路径（mastery_baseline 空）；reading/planning 不依赖 KC（题干特征程序化），仅 tier 精度降级，链路不断 |
| 教师卡壳物料生成错路「不像学生的错」 | 程序校验：错路必须含学生原错误模式（hypotheses.error_move 子串），不合格重生成一次，再不合格退普通 error_annotate（用参考解改错） |
| portrait 故意误读被当真 bug 投诉 | 误读注入仅限「轻度、可挑出」且卡上明示「AI 复述可能有错，请挑错」；每会话最多 1 次；挑错失败即自我修正——体验上永远诚实 |
| lasso 圈画多模态判定延迟 | 15s 硬超时回落 clarification（同 _JUDGE_TIMEOUT_S 纪律）；结构化 figure 的 tap 模式全确定性不受影响 |
| 拖拽排序在触屏的表现 | SequenceBoard 用 pointer events + 降级为点选排序（点卡→点位置），不强依赖 HTML5 DnD |
| 表达式拼装器复杂度失控 | 复用 latex 线性化；>12 token 强制转 free_text；面板符号是「插入」不是「自由编辑」（无光标管理） |

---

## 13. 实施顺序建议（供融合后排期）

1. **P0 地基**：B1 forms.py + B3 policy 扩展 + 统一信封协议 + F1/F3（壳与归约）——选择器先接现有文本流（form=free_text/concept_choice 起步），链路行为可回归验证。
2. **P0 门禁**：B5①/B6/B7 + F5/F6（无题不引导，独立可上线）。
3. **P1 开场换血**：reading 三幕（F2 的 Triage/FigureMarker + portrait）+ 题解后台并行——红线 a/b 的验收主战场。
4. **P1 形态库**：expression_build + template_fill（判答复用 check_equivalence）→ sequence → error_annotate 剧场。
5. **P2 分层引擎全量**：learner_tier 四源 + 换挡宣告 + TIER_RULES 全表启用。
6. **P2 复盘与迁移**：reflecting 轨迹回放 + transfer 出题反转。

每步都留「形态退化为 free_text」的降级开关（`plan.form_features_disabled`），任何新形态出问题可单形态熔断，不阻塞整链路。

---

## 附：本稿引用的现状代码索引（全部本轮亲读）

- `services/api/app/skills/socratic_solver/policy.py:24-31,35-48,55,103-130,152-210,250-316,322-371,380-397,403-442,448-471`
- `services/api/app/skills/socratic_solver/main.py:49,168-258,347-473,475-532,536-559,915-1114,1316-1446,2107,2162-2248,3302,3432,3852-4000,4363,4479`
- `services/api/app/skills/socratic_solver/prompts.py:200-253,293,314,403,524,545,783,869`
- `services/api/app/skills/socratic_solver/figures.py`（main.py:55-59 导入接口）
- `services/api/app/services/figure_renderer.py:1646,1852`
- `services/api/app/services/bkt.py:27,49,57,84`；`fsrs.py:28,40,47,64`；`kp_graph.py`（locate_gap/prereq_chain）
- `services/api/app/gateway/agent_router.py:723-800,860-871`；`kernel/router.py:82-94,439-464`
- `services/api/app/skills/smart_quiz/main.py:115`（USER_QUESTION_DETECT_RE）
- `frontend/src/components/chat/messageModel.js:89-188,279-287,367-397,406-452`
- `frontend/src/components/chat/SocraticDetourCard.vue:23-42,62-88`
- `frontend/src/pages/student/DialogView.vue:411-437,444,501-507`
- 外部依据：VirtualME 研读报告、前沿调研 [1-30]、第一性原理分析（ICAP/Collins & Stevens/WBR/BKT/expertise reversal/fading/productive failure），均见任务给定材料。
