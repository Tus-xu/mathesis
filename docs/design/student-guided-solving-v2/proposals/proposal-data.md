# 竞稿方案 C（数据智能视角）：「学情罗盘」链路 —— Perception → Decision → Interaction 飞轮

> 竞稿人：方案设计师·数据智能。独特主张：**这条链路的每一次提问、每一种形式、每一段补课路径，都是学生自己过去的学习数据挣来的**。学生看到的不是"AI 在出题"，而是"AI 越来越懂我"——掌握度分层驱动规则切换、知识图谱规划补课路径、结构化作答反哺学情精度，构成一个可观测、可测试、可解释的数据飞轮。
>
> 现状基线：本方案对工作树未提交的 V2 代码（`services/api/app/skills/socratic_solver/`）做 ADAPT 级重构，不建平行内核。所有引用均为本轮亲读：policy.py 全文、kp_graph.py 全文、bkt.py/fsrs.py 全文、main.py 关键段（run/_new_problem/_emit_opening_guide/_followup/_on_attempt/_on_correct/_teaching_context/record_step_outcome/_propagate_prereq_credit/_sediment_session）、prompts.py 模板族（GUIDE_OPENING/GUIDE_NEXT_STEP/HINT 三档/WRONG_FEEDBACK/JUDGE_SYSTEM/JUDGE_USER/CONVERGE_INVITE/STEP_CHOICES）、kernel/router.py:370-464、messageModel.js:60-188、useChat.js:325-403、SocraticDetourCard.vue、SuggestionsGrid.vue:40-129、DialogView.vue:670-698。

---

## 0. 设计宣言：为什么"数据智能"是这个产品的胜负手

用户五条不满里，最难解的是第 5 条（"还是老样子、没有惊艳到任何人"）。换皮交互形式（新卡片、新动画）三天就腻；**真正可持续的惊艳感只有一个来源：学生明确感知到"系统在变着法地配合我"**——上题还手把手，这题突然放手；卡住时精准补三年前的洞；画错一条辅助线立刻知道我混淆了哪两个概念。

这要求链路有一个**决策核**，而不是一组写死的分支。现状的根本缺陷（审计已证实）：交互形式在代码里按分支硬编码（main.py:513-530 开场必发选项、:1664 wrong 后必不发选项），policy.py 的策略维度只有 scaffold_pos/phase/round/hypothesis/gap（policy.py:1-16 模块自述），学情消费停留在"起步档 + prompt 软注入"（policy.py:167-185、main.py:2107-2160）——**数据没有参与决策，只参与了措辞**。

本方案把链路重构成一个显式飞轮：

```
        ┌──────────────────────────────────────────────────┐
        │  ③ 学情信号总线（按需取指标，VirtualME θ(Q,P) 思想） │
        ▼                                                  │
① 学生作答（结构化，免打字）                        ② 决策核
   token树/排序/圈点/找错  ──确定性判定+证据加权──▶  ├─ move 选择器（本步教学动作）
        │                                         ├─ 形式选择器（用什么交互回收）
        │                                         ├─ 分层引擎（Tier 0-3 规则查表）
        │                                         └─ 补课规划器（kp_graph 路径）
        ▼                                                  │
⑤ 学情回写（BKT加权更新/FSRS排期/图谱点亮/误概念归因）◀──┘
        │
        └──▶ 下一次 ③ 的输入更准（越用越懂你）
```

四条设计铁律（全部可验收）：
1. **形式是决策不是常量**：任何交互形式的下发必须经过 `policy.select_interaction()`，代码里不允许出现"此处固定发选项卡"。
2. **分层可观测**：学生处于哪个掌握层、为何升降级，前端可见、LearningEvent 可查。
3. **判定确定性优先**：结构化作答先走确定性判定（sympy/DAG/命中区域/编码匹配），LLM judge 只兜底——证据质量是飞轮的燃料。
4. **图谱空转即缺陷**：detour 触发率、补课路径命中率进观测，A15 编码对齐进启动检查（修复上一轮遗留的"生产库 detour 永不触发"）。

---

## 1. 五阶段苏格拉底状态机（硬性要求 1）

### 1.1 阶段定义与现有 phase 的映射（Brownfield：ADAPT，不推翻）

现有六阶段 `opening → guiding ⇄ detour → converging → wrapped`（policy.py:24-31）。本方案扩展为五阶段主线 + 两个横切态，全部落在既有 plan JSONB（`policy.ensure_state` 幂等初始化已保证旧会话零迁移，policy.py:103-130）：

| 新阶段 | phase 值 | 映射 | 苏格拉底本质（move 主导） | 学生产出 |
|---|---|---|---|---|
| S1 读题理解 | `reading` | **新增**（取代 opening 的第一步职责；`opening` 保留为兼容别名） | 引导注意（mark critical features，Wood-Bruner-Ross）+ 澄清 | 圈画条件、复述题意、判题型 |
| S2 拆解建模 | `decompose` | **新增**（reading 首答通过后进入） | 假设承诺（押注路线）+ 案例区分 | 思路地图（步骤排序）、路线押注 |
| S3 逐步推导 | `guiding` | **KEEP**（现有主体不动，detour 横切不变） | 提示阶梯 + 探因 + 反例冲突 | 表达式拼装/填空/找错/自由文本 |
| S4 复盘反思 | `reflect` | **ADAPT**（现有 `converging` 自我解释轮扩展为轨迹回放） | 确认理解 + 元认知提问 | 自我解释、轨迹确认 |
| S5 迁移衔接 | `transfer` | **ADAPT**（现有 wrapped + 完成卡四出口升级为出题反转） | 支架撤除 + 出题反转 | 改条件出题、批改 AI |
| 横切：前置补课 | `detour` | **KEEP**（现有 detour 全套：合成步隔离判答/退层/强制档3，main.py:2654-2850） | 先行组织者 | 检验题作答 |
| 横切：冷启动前测 | `placement` | **KEEP**（plan.placement 子状态，main.py:1846-2105） | 快速诊断 | 微评估作答 |

**旧会话兼容**：`ensure_state` 缺省 `guiding` 不变（policy.py:31,108）；`opening` 值在读取侧归一为 `reading`（`policy.get_phase` 加一行别名归一），写侧一律写新值。100 项既有测试中引用 `PHASE_OPENING` 的部分改引用别名常量，行为不变。

### 1.2 每阶段的 move × 形式 × prompt 落点（苏格拉底动作分类学落码）

动作分类学（14 moves，来自链路第一性原理分析，Collins & Stevens 探究分类学 + WBR 支架六功能 + AutoTutor 对话分析的合成）：

```
M1 elicit       征答（先让学生产出）      M8  counter_example 反例与冲突
M2 clarify      澄清（逼出可判定陈述）    M9  hint_ladder   提示阶梯（降自由度）
M3 mark         引导注意（标记关键条件）  M10 demonstrate  示范（worked example）
M4 probe_cause  探因（暴露推理链）        M11 self_explain 确认理解/自我解释
M5 commit       假设承诺（下注）          M12 metacog      元认知提问
M6 discriminate 案例区分（题型边界）      M13 fade         支架撤除宣告
M7 predict      预测/假设检验             M14 encode       复盘编码（图谱点亮+FSRS）
```

| 阶段 | move 序列（动态，非固定） | 形式池（见 §3） | prompt 模板族（prompts.py 落点） |
|---|---|---|---|
| S1 reading | M3 mark → M1 elicit（复述）→ M6 discriminate（判题型） | F1 图上/题面圈点、F6 找错（复述批改反转）、F7 自我解释选择、F0 自由文本 | 新增 `READING_MARK` / `READING_RESTATE`（AI 题意画像生成）/ `READING_TYPE_JUDGE` |
| S2 decompose | M1 elicit（预测思路）→ M5 commit（押注）→ M2 clarify | F3 步骤排序（思路地图）、F8 押注二选一（预测-验证情境的选择，恰当用法）、F0 | 新增 `DECOMPOSE_PLAN`（物料：步骤卡+干扰卡）/ `COMMIT_ROUTE` |
| S3 guiding | M9 hint_ladder 为主轴，M4 probe_cause（wrong 后）、M8 counter_example（概念混淆时）、M10 demonstrate（档3） | F4 表达式拼装、F5 填空模板、F6 找错（教师卡壳）、F9 思路选项（非默认）、F0 | **KEEP** 五档模板族（GUIDE_OPENING 改造为 GUIDE_DERIVE、HINT_POINT/HINT_TEACH/HINT_BOTTOM/WRONG_FEEDBACK/PARTIAL_FOLLOWUP 保留）；新增 `EXPR_PANEL_SPEC`（符号面板裁剪）、`ERROR_SPOT_MATERIAL`（含误概念解题过程生成）、`TEACHER_STUCK`（沿错路演算） |
| S4 reflect | M11 self_explain → M12 metacog → M14 encode | F7 自我解释选择、F0、轨迹回放卡（展示型） | **ADAPT** `CONVERGE_INVITE`（保留）+ 新增 `REFLECTION_REPLAY`（代码侧组装轨迹数据，LLM 只做串联措辞，禁止套话） |
| S5 transfer | M13 fade → M7 predict（改条件预测）→ 出题反转 | F0/F6（批改 AI 解答） | **ADAPT** 完成卡出口 + 新增 `TRANSFER_INVERT`（改条件出题引导）、`AI_SOLVE_FOR_GRADING`（AI 按学生改的条件解题，供学生批改） |

**move 序列不预设**：每轮由「学生当前信念状态与目标信念的差值」决定。实现上，决策核每轮产出 `next_move` 存入 `plan.steps[i].last_move`，prompt 模板按 move 参数化（同一模板族不同注入块），而非每 move 一套独立大模板。

### 1.3 会话内状态迁移图（含降级与横切）

```
题目门禁(G0) ──题干过审──▶ S1 reading ──圈画+复述达标──▶ S2 decompose ──思路图/押注完成──▶ S3 guiding
    │ 未过审                    │ placement(冷启动横切)         │                        ⇅ detour(横切)
    └─▶ 门禁卡(上传/贴题/选题/转出题)  └─▶ 回 S1                    └─ 最后一步答对 ──▶ S4 reflect ──▶ S5 transfer ──▶ wrapped
                                                                                          │ 任何回应放行（KEEP 语义）
任何阶段：
  gap 门控三触发器命中（KEEP，policy.frustration_gate_hit/help_gate_hit/开场前置）→ detour
  bypass/预算耗尽（KEEP，policy.bypass_detected/round_exhausted）→ 学生确认制出口
  new_problem 硬闸（KEEP，main.py:1012-1043）→ 弃旧会话回 G0
```

---

## 2. 开场：读题理解的真实交互（硬性要求 2）——「圈画-复述反转」

**红线 a 的落地方案**。开场三连（全部非选择题），且**零等待**：

### 2.1 三步读题交互

**Step R1「你来圈题」（F1 题面圈点标注）**：题目卡直接呈现题干（有原题图则并排显示，复用 `problem_source_sha256` 图题绑定，main.py:360-363），学生用手指/鼠标在题面上**圈画**：圈"已知条件"、框"要求的量"、点"关键词"（如"恒成立""至少存在"）。三种笔型即三个引导注意 move（M3）——圈画本身就是苏格拉底式引导注意的物理化。
- 协议：学生圈出 N 个 span（文本区间）或图上 N 个区域；不需要参考解——**判定只需 LLM 对照题干判断圈画是否覆盖关键条件**（15s 内，与现有 judge 同级延迟），或纯前端先做"圈了至少 X 处"的结构校验。

**Step R2「我来复述，你来挑错」（F6 复述-批改反转，本方案的开场招牌）**：AI 把学生圈画结果组装成「我读到的题意画像」——刻意混入 1 处**典型误读**（如把"对任意 x"读成"存在 x"、漏掉定义域限制，从误概念库选取与本题题型匹配者）。学生任务：找出 AI 复述里不对的地方并点选错因。
- 认知机制：检查理解（comprehension monitoring）天然变成找错任务——学生从"被检查者"翻转为"检查者"，ICAP 从 Active 升到 Constructive；误读点同时是**第一次学情采样**：学生没找出的那处误读，直接作为 reading 阶段的 misconception 证据写入 judge 兼容结构。

**Step R3「这是什么题」（F7 自我解释选择——概念辨析情境，选择题的恰当用法之一）**：给出本题题型判断的 2-3 个候选（如"函数与方程/不等式恒成立/数列递推"），学生选择后**必须继续点选"判断依据是你圈出的哪个条件"**（二次点击把选择升级为证据链，杜绝纯猜）。
- 判定：题型编码与求解器 plan 的 KC 标注对齐后可确定性比对；依据 span 与关键条件库匹配。

### 2.2 零等待开场（延迟惊艳点）

现状串行：`_retrieve_draft(2.5s) → _solve_verified(95-108s) → 开场`（main.py:274-279、287-295；A14 基线）。新链路：**题目门禁过审（结构化判定 ≤1s）后立即下发 R1 圈画卡，求解在后台继续**。R1→R2→R3 三步交互平均耗时 60-120s，恰好覆盖求解延迟——学生在做题面理解时，`_solve_verified` 在后台完成，进入 S2 时 plan 已就绪。若 R3 完成时 plan 未就绪（hard 题），显式 status"老师还在验算这道题的后半程，先把思路图搭起来"（诚实等待，非假进度，符合 AGENTS.md §19）。

实现：`_new_problem` 拆为两段——`_gate_and_open`（门禁+R1 卡立即下发，TutorSession 以 `status=active, plan={"solve_pending": true}` 先建并 commit，复用现有断流保护点 main.py:418-424）与 `_solve_then_continue`（后台求解完成时回填 plan 并发 status 事件）。**求解失败降级路径 KEEP**（main.py:297-345 degraded 会话）：R 阶段后 plan 仍未就绪 → 诚实降级卡不变。

---

## 3. 交互形式选择器（硬性要求 3）——决策表与规则引擎

### 3.1 形式池定义（9 种，其中 6 种免打字）

| 形式 | 名称 | 免打字 | 证据粒度 | ICAP 层 |
|---|---|---|---|---|
| F0 | chat_free 自由文本 | ✗（保留为退化形态） | 低-中 | Constructive |
| F1 | mark_annotate 题面/图上圈点标注 | ✓ | 高（span/区域级） | Active |
| F2 | restate_check 复述-批改反转（R2 专用） | ✓ | 高（误读定位） | Constructive |
| F3 | step_ordering 步骤排序（思路地图） | ✓ | 高（偏序路径） | Active |
| F4 | expr_building 表达式拼装+符号面板 | ✓ | 极高（token 树） | Constructive |
| F5 | fill_blank 填空模板（faded example） | ✓ | 高（逐空） | Active |
| F6 | error_spotting 找错批注 | ✓ | 高（位置+误概念双判定） | Constructive |
| F7 | self_explain_choice 自我解释选择 | ✓（点选） | 中（心智模型） | Active |
| F8 | route_commit 押注路线（预测-验证） | ✓（二选一押注） | 中（预判模型） | Active |
| F9 | idea_choice 思路选项（现状 STEP_CHOICES） | ✓ | 低（1-2 bit） | Active |

### 3.2 决策维度与算法（policy.py 纯函数，零 IO 可单测）

```python
# policy.py 新增 —— 交互形式选择器（决策核成员，VirtualME「按需取画像指标」的决策端对应物）
@dataclass(frozen=True)
class FormContext:            # 决策输入：五维（对应任务书「阶段×掌握度×题目特征×教学意图×上一步表现」）
    phase: str                # D1 阶段
    move: str                 # D2 本步教学意图（move taxonomy）
    tier: int                 # D3 掌握层（§4 分层引擎输出，0-3）
    topic: str                # D4 题目特征（geometry/algebra/function/text/…，来自 KC 标注+题面结构）
    last_form: str | None     # D5a 上一步形式
    last_verdict: str | None  # D5b 上一步判定（correct/partial/wrong/clarification/…）
    streak_form: int          # D5c 同形式连用次数（防疲劳）
    scaffold_pos: int         # D5d 当前脚手架档（0-4，KEEP 现有五档）
    has_figure: bool          # D4b 有无可用图形（figure planner 已规划）

def select_interaction(fc: FormContext) -> str:   # 规则引擎：有序规则表逐条匹配，命中即返回
    ...  # §3.3 决策表；无命中 → 按阶段查默认表；结果连同命中规则号写入 plan（可解释、可观测）
```

**有序规则表**（决策表本体，每条 = 谓词 → 形式；规则号进 `plan.steps[i].form_rule` 与 meta，评审/测试可逐条断言）：

| # | 谓词（D1×D2×D3×D4×D5） | 形式 | 教育依据 |
|---|---|---|---|
| R1 | phase=reading ∧ move=mark | F1 | WBR marking critical features；圈画物理化 |
| R2 | phase=reading ∧ move=self_explain ∧ 首次 | F2 | 复述-批改反转；comprehension monitoring |
| R3 | phase=reading ∧ move=discriminate | F7+依据二次点击 | 概念辨析是选择式的恰当情境 |
| R4 | phase=decompose | F3 | 思路先于计算；中高掌握最受益（Card Sort 实证） |
| R5 | phase=decompose ∧ move=commit | F8 | 预测承诺（predict-commit）；押注后记忆更深 |
| R6 | phase=guiding ∧ move=elicit ∧ tier≥2 | F0 | 熟练者优先生成式（expertise reversal：支架即噪声） |
| R7 | phase=guiding ∧ move=elicit ∧ tier≤1 ∧ topic∈{algebra,function} | F4 | 免打字+结构证据；低掌握面板收窄（面板规模=脚手架旋钮） |
| R8 | phase=guiding ∧ move=hint_ladder ∧ scaffold_pos=2 | F5 | 档2补全（KEEP 现有 completion 档语义的交互化） |
| R9 | phase=guiding ∧ move=hint_ladder ∧ scaffold_pos≥3 ∧ tier≤1 | worked_example 展示卡（KEEP 档3 语义，非作答形式） | Renkl fading：例题→完型→独立 |
| R10 | phase=guiding ∧ move=probe_cause ∧ last_verdict=wrong | F6 或 F7 | wrong 后优先找错/自我解释（暴露误概念），**不是再发思路选项** |
| R11 | phase=guiding ∧ move=counter_example ∧ topic=concept_confusion | F6 教师卡壳 | entanglement：沿学生错路演算请学生喊停 |
| R12 | phase=guiding ∧ move=demonstrate ∧ tier≥2 | 不发（直接 F0 追问） | 熟练者看例题无益（expertise reversal） |
| R13 | phase=reflect ∧ move=self_explain | F7（低层）/ F0（高层） | Chi 1989：提示解释即有效；高层自由解释 |
| R14 | phase=transfer | F0+F6 | 出题反转：学生生成+批改 |
| R15 | 任意 ∧ streak_form≥2 | 强制换族（F4↔F5↔F0 轮换） | 防形式疲劳（用户不满 1b：选项流水线同病） |
| R16 | 任意 ∧ topic=geometry ∧ has_figure ∧ move∈{mark,predict} | F1 图上点选 | 形式-内容匹配（几何用图不用文字选择） |
| R17 | 任意 ∧ last_verdict=clarification | F0 | 学生主动问问题时，先回答，不塞结构化卡 |
| R18 | F1-F8 物料生成失败（fail-open） | 降级 F0/F9 | 诚实降级链：结构化失败→文本追问，绝不硬塞 |

### 3.3 选择题（F9/F7/F8）何时恰当——显式契约

**恰当**（三条同时满足）：① move 属概念辨析/低代价承诺/预测-验证（discriminate/commit/predict）；② 选择后**必追问依据或随即验证**（F7 的二次点击、F8 押注后实走验证）；③ 该步证据需求允许 1-2 bit（粗筛而非精判）。
**永不恰当**：开场（R1-R3 保证）；连续步骤（R15 强制换族）；作为默认形式（无规则命中时的默认是 F0 文本追问，不是 F9）；wrong 后的"再选一次"（R10 规定 wrong 后走找错/自我解释）。
**现状 STEP_CHOICES 的去留**：F9 降级为规则池普通成员，仅当 topic=text（纯文字题无图无式）且 tier≤1 且 F4 物料失败时兜底使用；`choice_issued`/单发纪律/回点重放协议（main.py:513-530、569-620）全部 KEEP。

### 3.4 可解释与可观测

每次选择的 `{form, rule_id, FormContext 快照}` 写入 `plan.steps[i].interaction_log[]` 并随 `meta.socratic.interaction` 下发（扩展 policy.build_meta_socratic，policy.py:448-471）。评审验收方式：**任意一轮对话回放，都能说出"这一轮为什么是这个形式"**。

---

## 4. 免打字交互：6 种数据协议与判定逻辑（硬性要求 4）

统一上行协议（复用现有通道，前端传输层零改动）：作答消息 `message` 承载人读摘要（聊天记录可读），结构化 payload 走 `context.interaction`（useChat.js:369-387 已自由透传 context 字段；agent_router 同步透传）。下行物料走 `card` 事件 + 新 card_type（messageModel.js:116-121 card 通道 + 未知事件忽略铁律 messageModel.js:185-186，扩展点现成）。

```jsonc
// 上行统一信封（context.interaction）
{
  "kind": "expr_build | step_order | fill_blank | mark_annotate | error_spot | self_explain",
  "session_id": "…", "step_no": 3, "client_msg_id": "…",   // 幂等键沿用 socratic_step 口径
  "payload": { /* 各形式专属，见下 */ }
}
```

### 4.1 F4 表达式拼装（expr_build）——"写下一步"的主力

- **交互**：学生从**按题型裁剪的符号面板**点选 token（数字/字母/运算符/关系符/模板键如 分式/根号/指数/绝对值），在结构槽位树中组装表达式。面板 token 集 = 本步所需符号 ∪ 2-3 个干扰符号；**tier≤1 时面板收窄、tier=3 时面板放宽**（面板规模=脚手架旋钮）。
- **下行协议**：`{card_type:"soc_expr_build", step_no, slots:[{id:"lhs", placeholder:"…"}], palette:[{token:"\\frac{}{}", label:"分式", kind:"template"}…], palette_width:"narrow|normal|wide"}`
- **上行 payload**：`{tree:{type:"frac", children:[…]}, tokens_used:["x","2","="]}`（token 树，天然表达 LaTeX 层级）
- **判定**（确定性优先）：token 树 → LaTeX → **sympy 等价判定**（复用 judge 现有 sympy 快速通道思想，main.py:3861-3883 的 extract_math_expr/sympy 比对逻辑抽公共函数）；等价 → correct；结构近邻（符号等价但系数错）→ partial 并定位错槽；面板干扰 token 被用 → 直接映射误概念。**全程零 LLM**，判定 <100ms。
- **物料生成**：面板 spec 由后端规则生成（KC topic → 符号集模板）+ LLM 一次调用裁剪（≤3s 硬超时，失败用规则默认集——fail-open 同 KC 标注纪律）。

### 4.2 F3 步骤排序 / 思路地图（step_order）

- **交互**：S2 拆解阶段，给 5-7 张打乱的步骤卡（plan.steps 切片改写为"做什么"短句 + 1-2 张**干扰卡**：常见弯路或错误顺序步），学生拖拽成链。排序即思路预测的证据。
- **协议**：下行 `{card_type:"soc_step_order", cards:[{id, text, latex?}], distractors:["d1","d2"]}`；上行 `{order:["c3","c1","c5","c2"], excluded:["d2"]}`（干扰卡可主动剔除——剔除正确加分）。
- **判定**：与 plan.steps 偏序 DAG 匹配（一题多解合法：DAG 由 solver plan 生成，允许并行分支互换）；错误位置精确定位"第 k 张之后断了"；干扰卡未剔除且被排入 → 定位误概念。LLM 不参与判定。

### 4.3 F5 填空模板（fill_blank）

- **交互**：档2补全（对齐现有 completion 档语义，policy.py:38）的交互化：本步完整算式挖 2-4 个空（运算符/系数/中间量），学生点选填入。
- **协议**：下行 `{card_type:"soc_fill_blank", template:"x^2+{b1}x+{b2}=0", blanks:[{id:"b1", options:["−3","3","±3"]}, …]}`；上行 `{filled:{b1:"−3", b2:"2"}}`。
- **判定**：逐空精确匹配（选项由物料生成时即绑定判定值）；**空位数量随 tier 递减**（tier0 空 2 个→tier2 空 4 个→tier3 不用此形式）——Renkl fading 的旋钮化；错空 → 该空绑定的误概念直写 judge 兼容结构。

### 4.4 F1 题面/图上圈点标注（mark_annotate）

- **交互**：R1 开场圈画 + guiding 阶段几何/函数题的"图上点选"（点交点/顶点/对称轴；拖标注条件）。
- **协议**：下行 `{card_type:"soc_mark", target:{mode:"text_spans|figure_points", text:"题干…", figure_frame_id:"…" , hits:[{id:"vertex_A", label:"顶点A"}]}}`；上行 `{marks:[{span:[12,18], kind:"given"},{point:"vertex_A"}]}`。
- **判定**：文本 span 与题干关键条件库（LLM 预提取一次，随 plan 持久化）模糊匹配（字符重叠率阈值）；图上点选与 figure planner 的关键点坐标比对（命中区域半径阈值）——**复用现有图形链**：figure planner JSON 契约与确定性渲染帧（figures.py + figure_renderer.py）已有关键点标注（现状仅用于防泄题限帧），点选判定直接消费同一数据源，零新增渲染内核。

### 4.5 F6 找错批注（error_spot）

- **交互**：三个场景共用：① R2 复述挑错（开场）；② wrong 后"这段过程哪里错了"（含误概念的 3-4 步解题过程，点选错误步骤+错因）；③ 教师卡壳（AI 沿学生错路算到底，学生喊停在哪一步）。
- **协议**：下行 `{card_type:"soc_error_spot", lines:[{id:"L1", latex:"…"},…], error_reasons:["移项没变号","判别式用错",…]}`；上行 `{error_line:"L2", reason:"移项没变号", note?:"…"}`。
- **判定**：错误位置 id + 误概念编码**双判定**（Eedi 模式：每个 reason 对应一种已知误概念）；定位结果直接写 `judge.misconception` + `hypothesis_kp`（错因假设队列 policy.record_hypothesis 的输入从 LLM 猜测升级为确定性编码）。物料：错解过程由 LLM 按目标误概念定向生成 + 程序化泄题检查（KEEP detour 物料管线 main.py:2510-2522 的检查纪律）。

### 4.6 F7 自我解释选择（self_explain）

（F2 restate_check 复述-批改反转的协议与判定复用 4.5 error_spot 同构——lines 换为「题意画像」句列表、error_reasons 换为误读类型，不再单列小节。）

- **交互**：给某一步操作，从 3 个候选理由中选"为什么这步成立"（每个理由对应一种心智模型，含 1 个正确 + 2 个典型误模型）；或 R3 题型判断+依据二次点击。
- **协议**：下行 `{card_type:"soc_self_explain", stem:"为什么这里可以先平方？", options:[{id, text, model:"both_sides_positive"}]}`；上行 `{picked:"o2", evidence_span?:[40,52]}`。
- **判定**：选项 id → 心智模型编码确定性映射；错选直写 BKT（correct=False, weight=0.4——选择式证据权重低于生成式，见 §5.2）；evidence_span 与关键条件库匹配校验依据真实性（防"猜对选项"）。

**判定引擎统一挂载点**：新模块 `services/api/app/skills/socratic_solver/ix_judge.py`——`ix_judge(payload, step, plan) -> {verdict, misconception, error_move, evidence_weight, detail}`，产出与现有 judge 同构的九字段兼容结构，`_on_attempt` 开头分流：有 `context.interaction` → ix_judge 确定性判定；无 → 现有 LLM `_judge`（main.py:3852-4000 KEEP）。两条判定路径汇入同一套 verdict 分支（_on_correct/_on_wrong/partial 全部复用）。

---

## 5. 掌握度分层规则引擎（硬性要求 5）——数据智能的杀手锏

### 5.1 学情信号总线与四层分层

**信号总线**（新函数 `learner_snapshot(db, user_id, kp_codes) -> dict`，放 `app/services/learning_profile.py`——KEEP 既有聚合服务，加一个面向决策核的窄接口；VirtualME「按需取指标」思想：决策核声明需要哪些指标，总线只取这些）：

| 信号 | 来源（全部既有） | 决策用途 |
|---|---|---|
| mastery | MasteryRecord / load_mastery_by_code（kp_graph.py:102-107） | 主分层输入 |
| p(L) BKT | bkt.py（现状预留未启用，bkt.py:1-16）——**本方案正式接线**：单人累计作答 ≥20 题的 kp（`should_use_bkt`，bkt.py:49-54）用 BKT 后验替代简单 mastery | 主分层输入（数据达标者） |
| FSRS 稳定度 S / 可提取性 R | error_records 缓存列 + fsrs.py:28-44 | **遗忘惩罚**：R<0.6 时 tier 强制降 1（旧掌握≠当前掌握——这是 FSRS 首次进引导决策） |
| 前置链健康度 | kp_graph.locate_gap（kp_graph.py:110-207） | Tier0 判定与补课路径 |
| 行为信号 | judge.hypothesis_kp + 本会话 streak/uptake 序列（policy 已有数据） | 会话内动态升降 |

**分层函数**（policy.py 纯函数 `tier_of(snapshot) -> 0|1|2|3`，规则透明可单测——VirtualME Table 1"每指标公式+示例"纪律）：

```python
def tier_of(snap) -> int:
    # p = BKT 后验（数据达标）否则 mastery；R = FSRS 可提取性（无错题记录 → R=None 不惩罚）
    p = snap.bkt_posterior if snap.bkt_ready else snap.mastery        # 无记录 → 0.3 保守先验（bkt.py pL0 同口径）
    if snap.retrievability is not None and snap.retrievability < 0.6: p -= 0.15   # 遗忘惩罚
    if snap.prereq_gap:                                                # 前置链有 <0.4 缺口
        return 0
    if p < 0.4:  return 0   # Tier0 陌生
    if p < 0.7:  return 1   # Tier1 入门
    if p < 0.85: return 2   # Tier2 发展中
    return 3                 # Tier3 熟练
```

### 5.2 分层驱动的可观测差异链（每层一张规则表，全部查表可验收）

| 决策项 | Tier0 陌生 | Tier1 入门 | Tier2 发展中 | Tier3 熟练 |
|---|---|---|---|---|
| 开场前置补课 | **强制建议** detour（定位缺口→补课路径，学生可拒，拒绝记录进画像） | 建议（一次） | 不建议 | 不建议 |
| worked example 取舍 | example-first：先看 worked example（含自我解释点击）再动笔 | example–problem 对（看一例做同构一步） | problem-first，卡住才给填空（档2） | **无 example**（R12：给了即噪声）；转找错/变式任务 |
| 脚手架起步档 | 1（policy.starting_scaffold KEEP，policy.py:167-185） | 0-1 | 0 | 0，且 skip-probe（直接征答，M1 连发） |
| 提示阶梯深度上限 | 4 档（0-4 全开，bottom-out 保留） | 4 档 | 3 档（档4 只在预算出口） | 2 档 + 元认知质询优先（"你怎么验证自己？"） |
| 符号面板宽度 | narrow（8-12 token） | normal | normal-wide | 无面板（F0 直接写——但打字困难者可主动唤出） |
| 填空空位数 | 2（多给骨架） | 3 | 4 | 不使用 |
| 讲解粒度（fading 三段） | 类比降负：避开术语、锚定已会前置（"就像你会的 XX"） | 架桥：新知识锚定旧知识+定位到具体式子 | 常规讲解 | 撤架：引用一手定义、邀请批判（"你觉得这步严谨吗？"） |
| reading 阶段 | 三步全走 + 题型判断给提示 | 三步全走 | R1+R3（R2 复述反转跳过） | R1 快速圈画（30s）即入 S2 |
| 会话 move 密度 | 每步 2-3 轮确认理解 | 每两步一次确认 | 答对即走 | 链路压缩：连续步合并征答 |
| S5 迁移任务 | 同构变式（现有 variant 出口 KEEP） | 同构+一步变式 | 改条件出题反转 | 出题反转+批改 AI 解答 |

**tier 进 plan**：`plan.tier_state = {current, entered_at, history:[{tier, reason, round}]}`；每轮 `meta.socratic.tier` 下发；进度卡显示"当前支持强度"徽标（四档人设化文案：并肩探索/搭手架/递工具/当裁判——**学生可见自己赢得的自主权**，动机设计）。

### 5.3 会话中动态升降级（证据加权 + 换挡信号）

**证据权重表**（扩展现有 record_step_outcome 软权重表，main.py:2183-2206——KEEP 语义，扩列）：

| 交互形式 | 证据权重（进 BKT/掌握度更新） | 理由 |
|---|---|---|
| F0 自由文本答对（低档） | 1.0（KEEP 现值） | 生成式最强证据 |
| F4 表达式拼装 | 0.9 | 生成式但免打字（结构完整） |
| F3 步骤排序全对 | 0.8 | 全序正确，非计算证据 |
| F5 填空全对 | 0.7（KEEP 档2 现值） | 部分生成 |
| F1 圈点/F6 找错/F7 自我解释 | 0.5-0.6 | 选择/识别式 |
| F8 押注/F9 选项 | 0.4 | 1-2 bit，高猜对率 |
| detour/placement 检验 | 0.3（KEEP 现值，main.py:2181） | 补课不作主证据 |

BKT 更新按证据粒度加权：`weight≠0 时 bkt_update 的 pT 按权重缩放`（bkt.py:57-81 加可选参数，接口预留已就绪）；**答对但 uptake=not_absorbed 不升 tier**（KEEP take-up 语义，policy.py:191-205）。

**换挡信号**（显式事件，非静默调整——"换挡可见"惊艳点）：

| 信号 | 判定（policy 纯函数） | 动作 |
|---|---|---|
| 升档 | 连续 2 次独立答对（scaffold_pos≤1）∧ 零提示 ∧ 自我解释非空洞 | tier+1（封顶 3）；老师显式宣告："这两步你完全独立拿下，后面这步我只递工具，不搭架子了" |
| 降档 | 同卡点 2 错 或 用尽阶梯 或 tier 与应答表现差 ≥2 轮 | tier−1；宣告+视 gap 门控插 detour |
| 程序会概念不会 | 答对但 R7/F7 自我解释错模型 | tier 不变，插反例任务（M8/F6 教师卡壳）——区分程序性/概念性掌握，BKT 只降概念关联 kp |
| 猜对识别 | F9/F8 答对但依据缺失/时长远短 | 不升反记"guess_flag"，追加探因（M4）——**杜绝"猜对即通过"**（反模式 11） |
| gaming 检测 | 快速连点提示到底部（hint 序列时序模式，policy 可审计模式匹配——CoMeT take-up 判定纪律） | **改形式不供提示**：把"再要提示"转成 F5 填空/F6 找错（Baker hint abuse 对策） |

**观测**：tier 转移写 `LearningEvent(event_type="socratic_tier_shift", payload={from,to,reason,round,trigger})`；`_sediment_session` 的 `_session_metrics`（main.py:3053）加 `tier_path` 字段。验收官可查事件流核对"不同掌握度确实走了不同链路"。

---

## 6. 知识图谱补课路径（数据智能的另一只手）

**全部 KEEP 并强化既有 kp_graph 消费，零新表零新服务**：

1. **开场前置 gate**（KEEP `_opening_gate_detour`，main.py:456-468）：Tier0 判定（§5.1 prereq_gap）直接消费 `locate_gap`（kp_graph.py:110-207）。
2. **补课路径地图**（强化 detour 卡）：`prereq_chain`（kp_graph.py:66-88）全链渲染进 detour 卡——"你的补课路径：一元二次方程(已会) → 判别式(缺) → 本题"，缺口高亮、已会节点打勾（消费 chain_detail 的 mastery 字段，kp_graph.py:183-185）。学生看到的是**路径**而非孤立知识点。
3. **退层重试**（KEEP）：检验失败沿链退层 ≤2（DETOUR_MAX_DEPTH，policy.py:61）+ exclude 集合（kp_graph.locate_gap 参数）。
4. **A15 修复（上一轮遗留，本轮必做）**：`assert_code_alignment`（kp_graph.py:210-225）接入两处——①`scripts/seed_kp_prerequisites.py` 补 SET-/HS-/DR- 码 ↔ MATH-G 码映射表（一次性数据修复，写进 seed 脚本）；②服务启动时执行一次，覆盖率 <100% → ERROR 结构化日志 + `/health` 附带字段（不阻断服务，但监控可见）。**验收：detour_trigger_rate > 0（模拟学生回归 test_socratic_sim_student.py 三 persona 断言从 ≠0）**。
5. **图谱点亮（S5 复盘编码）**：完成卡新增"知识图谱点亮"块——本会话涉及的 kp 链（本题 kp + 补课过的缺口）按 mastery_delta 前后着色，`_mastery_delta`（main.py:3030）已有 before/after 数据，零新增查询。
6. **行为信号优先**（KEEP G3）：judge.hypothesis_kp / ix_judge 误概念编码 → locate_gap(prefer_kp=…)（kp_graph.py:153-164）——结构化作答让行为信号从"LLM 自由文本猜测"升级为"确定性误概念编码"，缺口定位精度同步提升（飞轮效应）。

---

## 7. 题目门禁（硬性要求 6）：无题不得引导

### 7.1 后端闸门（`_new_problem` 前置）

新函数 `problem_gate(question, image_file_ids) -> GateResult`（放 socratic_solver，规则优先）：

```python
# 判定顺序（全部 ≤1s）：
# ① 有图片附件 → 过（上传题目讲解是既有能力，图片即题）
# ② 题干结构特征：设问词(求/证明/是否/多少/何值) ∧ (数学对象词 ∨ 数字表达式) ∧ 长度 ≥ 12 → 过
# ③ 出题意图识别（新增反向拦截）：「出一道/来一道/给我一道/帮我找一道/考考我」∧ 无题干 →
#     转介 smart_quiz（出题技能）而非 socratic_solver——「引导我解一道二次函数题」不再被当题目求解
# ④ 其余 → 不发门禁卡
```

**门禁卡**（`soc_problem_gate`，四出口）：📤 拍照上传（唤起上传，复用既有 image_file_ids 链）/ ✍️ 贴题干（聚焦输入）/ 📚 从题库选（跳题库选择器）/ 🎲 让 AI 出题（转 smart_quiz，出题后自动回流 socratic——出题→讲解闭环，现有能力串联而非新造）。

**路由侧同步**：`kernel/router.py:439-464` 三段强意图直通**全部追加题干校验**——直通条件增加 `problem_gate passed`；「出题意图」命中 ③ 改派 `smart_quiz`。pinned 技能回落处 `_has_task_substance`（router.py:82-94）同样升级为调用 problem_gate。

### 7.2 前端入口改造（三个无题入口）

| 入口 | 现状 | 改造 |
|---|---|---|
| SuggestionsGrid.vue:61「引导我攻一下薄弱点」 | 无题干直发 socratic | 改文案「围绕薄弱点「X」练一道」+ 点击先弹题源选择（题库/出题），拿到题再进 socratic |
| SuggestionsGrid.vue:74「引导我解一道二次函数题」 | 同上 | 改为出题意图 → smart_quiz，出题卡片带「开始引导」按钮回流 |
| DialogView.vue:682-686 kp 深链 | 出题意图发给解题技能 | 同上：先 smart_quiz 出题，题目卡上带引导入口 |

**会话存在性**：TutorSession 建立的前提 = 门禁过审（`_gate_and_open` 内先判后建，§2.2）；未过审只发门禁卡不建会话——**「无题也进入引导」在数据层不再可能**。DualView（双师课堂）入口同步走同一闸门（两视图 onSocraticChoice/onTutorAction 双处同步纪律，KEEP）。

---

## 8. 惊艳点清单（硬性要求 8：9 条，每条可逐条核查）

| # | 惊艳点 | 一句话体验 | 验收方式（验收官可操作） |
|---|---|---|---|
| W1 | **开场圈画，不是选项** | 上来就能在题上动笔圈条件、看 AI 复述挑错 | 发一道题：首个交互必须是 soc_mark 圈画卡（非 socratic_step_choice）；截图 + SSE 事件序列断言 card_type |
| W2 | **零等待开场** | 发题 ≤3s 内见到读题任务（不等 95s 求解） | 埋点断言：`socratic_start` 前首个交互卡到达延迟 < 5s（对比 A14 基线 95-108s） |
| W3 | **形式随心而变，永不成流水线** | 这步拼表达式、那步排思路图、错后找错——无两次连续同形式 | 对同一题同一学生回放 interaction_log：`streak_form < 3` 且 ≥4 种形式出现；换一个 tier 不同的学生同题重跑，形式序列显著不同（分层的可观测证明） |
| W4 | **换挡看得见** | "这两步你独立拿下，我撤架子了"——支持强度实时升降有宣告 | 构造连续 2 次独立答对：断言 tier_shift 事件 + 消息文本含宣告 + 进度卡档位变化 |
| W5 | **教师卡壳（学生喊停）** | AI 沿学生的错路一本正经算下去，学生找错喊停 | 构造 wrong（概念混淆）：断言 soc_error_spot 下发且 L 序列含学生原错误步；错选定位直写误概念编码 |
| W6 | **思维轨迹回放** | 复盘卡是"你这道题的攀登路线图"：哪步卡过、哪次提示救了你、几次自我纠正——全是真实会话数据 | 完成卡字段断言与 LearningEvent(socratic_step) 逐条对得上；无会话数据时该块不渲染（禁止套话有测试） |
| W7 | **补课路径地图** | detour 卡显示"一元二次方程(✓) → 判别式(缺口→现在补) → 本题"图谱链 | 断言 detour 卡 chain 字段与 kp_graph.prereq_chain 输出一致；A15 修复后模拟学生 detour_trigger_rate > 0 |
| W8 | **出题反转** | 结尾不是"再做一道"，而是"你改一个条件难倒我，我来解，你来批" | 完成卡 transfer 出口 → 学生发改条件消息 → AI 出解答 + 学生批改界面（error_spot 反向）；判分写入学情 |
| W9 | **免打字符号面板** | 拼分式、根号、指数全程点选，数学符号零键盘 | 前端 e2e：用符号面板完成一步表达式拼装全程无键盘输入事件；sympy 等价判定日志 |

---

## 9. 文件级任务清单（硬性要求 9）

### 9.1 后端（services/api/）

**改造**
| 文件 | 任务 |
|---|---|
| `app/skills/socratic_solver/policy.py` | ① 新增 `PHASE_READING/PHASE_DECOMPOSE/PHASE_REFLECT/PHASE_TRANSFER` + `get_phase` 别名归一（opening→reading，converging→reflect 读写双向兼容）；② 新增 `FormContext`/`select_interaction()` 有序规则表 + `interaction_log` 记录；③ 新增 `tier_of()`/`tier_state` 管理 + 升降档信号判定函数（纯函数）；④ KEEP 全部现有函数（ensure_state/set_scaffold/adjust_scaffold/轮次预算/假设队列/gap 门控/bypass/detour 边界）——只增不改签名 |
| `app/skills/socratic_solver/main.py` | ① `_new_problem` 拆 `_gate_and_open`（门禁+R1 即发+session 先建）与 `_solve_then_continue`（后台求解回填）；② 删除 `_emit_opening_guide` 的选项卡固定下发（main.py:513-530），改为 reading 三步；③ `_on_attempt` 头部接 `context.interaction → ix_judge` 分流；④ `_on_correct` 下一步引导改为经 `select_interaction` 决定形式（替换 main.py:1430-1446 固定选项）；⑤ `_on_wrong` 追问按 move=probe_cause/counter_example 选 F6/F7；⑥ `record_step_outcome` weight 表扩证据权重列；⑦ tier 换挡宣告与事件；⑧ 完成卡加轨迹回放数据/图谱点亮/transfer 出口；⑨ 门禁函数与路由出口 |
| `app/skills/socratic_solver/prompts.py` | ① 新增 READING_*（mark/restate/type_judge）、DECOMPOSE_PLAN、COMMIT_ROUTE、EXPR_PANEL_SPEC、ERROR_SPOT_MATERIAL、TEACHER_STUCK、REFLECTION_REPLAY、TRANSFER_INVERT、AI_SOLVE_FOR_GRADING、PROBLEM_GATE_TEXT 模板族（沿用 LEAK_RULE/模板腔禁令/一次一问纪律）；② GUIDE_OPENING 改造为 GUIDE_DERIVE；③ KEEP 五档/判答/detour/KC 模板 |
| `app/gateway/agent_router.py` | tutor_action 白名单两处（:765-772/:780-787）加 `ix_submit`；`context.interaction` 透传进 socratic_solver params |
| `app/kernel/router.py` | :370-464 三段直通加 problem_gate 校验；出题意图改派 smart_quiz |
| `app/services/learning_profile.py` | 新增 `learner_snapshot()`（mastery+BKT+FSRS+gap 聚合窄接口，60s 缓存沿用） |
| `app/services/bkt.py` | `bkt_update` 加 `evidence_weight` 可选参（pT 缩放）；`should_use_bkt` 接进 snapshot |
| `app/gateway/student_router.py` | `_update_mastery` 支持 evidence_weight 透传（KEEP 现有公式，weight 语义扩展） |
| `scripts/seed_kp_prerequisites.py` | A15：SET-/HS-/DR- ↔ MATH-G 码映射表 + seed 后自动 assert_code_alignment |

**新增**
| 文件 | 职责 |
|---|---|
| `app/skills/socratic_solver/ix_judge.py` | 六种结构化作答确定性判定引擎（sympy 等价/偏序 DAG/命中区域/误概念编码/心智模型映射）→ judge 九字段兼容结构 |
| `app/skills/socratic_solver/ix_materials.py` | 交互物料生成（符号面板 spec/步骤卡切片/填空空位/找错过程/干扰项），全部带泄题检查与 fail-open 默认集 |
| `services/api/tests/test_ix_forms.py`、`test_form_selector.py`、`test_tier_engine.py`、`test_problem_gate.py` | 新增单测（policy/ix_judge 纯函数零 IO）；扩 `test_socratic_v2.py` 兼容 phase 新值；`test_socratic_sim_student.py` 加断言：开场无选项卡、形式序列多样性、tier 分化、detour_trigger_rate>0 |

### 9.2 前端（frontend/src/）

**改造**
| 文件 | 任务 |
|---|---|
| `components/chat/messageModel.js` | msg 新增 `interaction` 字段（context 上行构造辅助）；card 分发注册新卡类型 |
| `components/chat/MessageBubble.vue` | 注册新卡组件分支；tutorAction 加 `ix_submit` 转发；choiceLead 保留 |
| `composables/useChat.js` | doSend 加 `interaction` 参数进 context（:369-387 处一行） |
| `components/chat/SuggestionsGrid.vue` | :61/:74 两个无题入口改题源选择/出题意图 |
| `pages/student/DialogView.vue` | :682-686 kp 深链改 smart_quiz 出题+回流；onSocraticChoice 同步新卡事件 |
| `pages/student/DualView.vue` | 同步纪律：新卡事件与 ix_submit 双视图对齐 |
| `test/socraticV2Chat.test.ts`、`useChat-tutorContract.test.ts` | 扩新协议断言；`e2e/demo-seed-verify.mjs` 加 W1/W3/W9 断言 |

**新增组件**（全部仿 SocraticDetourCard.vue 结构：props.card 防御判空 + emit 上行）
`SocraticMarkCard.vue`（题面/图圈点）、`SocraticRestateCard.vue`（复述挑错）、`SocraticOrderCard.vue`（拖拽排序）、`SocraticExprCard.vue`（符号面板+槽位拼装）、`SocraticFillBlankCard.vue`、`SocraticErrorSpotCard.vue`、`SocraticSelfExplainCard.vue`、`SocraticTierBadge.vue`（换挡宣告条）、`SocraticReplayCard.vue`（轨迹回放）、`SocraticGateCard.vue`（题目门禁）。

### 9.3 既有能力不回退清单（§15.1 逐项断言）

举一反三（variant 出口 KEEP 进 transfer 层级）、错题本（判错自动收录 KEEP，错因归因升级为确定性编码）、双师课堂（DualView 同步）、上传题目讲解（门禁 ① 直接过）、solver-then-guide 主链/泄题三闸/预算/断流三 commit/regenerate 快照/诚实降级——全部 KEEP；100 项 V2 测试改造后全绿是硬门槛。

---

## 10. 验收矩阵（摘要）

| 项 | 断言 | 手段 |
|---|---|---|
| 红线 a | 开场首个交互 = soc_mark，全程无 opener 选项 | 单测 + e2e 事件序列 |
| 红线 b | 全链路形式下发必经 select_interaction；同形式连用 <3；无硬编码分支 | grep 断言（card_type 下发点全部走 selector）+ interaction_log 回放 |
| 免打字 ≥4 | 6 种形式协议+判定单测全过；e2e 面板全程零键盘 | test_ix_forms.py + e2e |
| 分层可观测 | 同题两 tier 学生形式序列/起步档/example 取舍不同；tier_shift 事件存在 | 模拟学生双 persona 回归 |
| 无题不引导 | 三个旧入口+后端直通全部先过闸门；无 session 建立 | test_problem_gate.py + 路由单测 |
| 图谱消费 | detour_trigger_rate>0（A15 后）；补课路径与链一致 | 模拟学生回归 + seed 脚本对齐率 100% |
| 兼容 | 旧会话缺省 guiding 零迁移；100 项 V2 测试改造后全绿 | pytest 全量 + 前端测试 |

## 11. 风险与未决（如实）

1. **首答延迟**：R1 圈画判定虽轻，仍是一次 LLM 调用（15s 上限内）——已按"结构校验先行、LLM 判定异步"设计，最坏降级为纯结构校验（圈了≥N 处即过，判定延后到 R2 汇总）。
2. **物料生成失败率**：ix_materials 六类物料全设 fail-open 默认集 + 降级链（R18），但默认集质量需实测调优（首轮 e2e 关注）。
3. **BKT 接线的数据门槛**：仅作答 ≥20 题的 kp 启用 BKT 后验，当前库中位 2 题（bkt.py:3-9）→ 多数学生仍走 mastery 口径，BKT 优势需数据积累后才显现（诚实说明，不夸大）。
4. **100 项测试改造工作量**：phase 新值与"开场无选项"会触碰既有断言，改造是本方案最大的工程量单点。
5. **出题反转（W8）的判定**：学生改的条件是否真使原解法失效，需 solver 复解验证——复用 `_solve_verified`，但双倍求解成本，限 transfer 出口显式点击才触发。
