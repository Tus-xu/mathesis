# 草案 C：形式优先的引导链路（Interaction-Form-First）

> 独立设计草案，不参考其他草案。视角：不问"这个知识点该配什么交互"，而问"**这种交互能产出什么可判定的状态信号，值不值得为它付输入税**"。只写设计与契约，不改生产代码。所有形式选择必须引用状态字段，无字段者标 `UNGROUNDED_DECISION`；无迁移证据的教学效果标 `DESIGN_HYPOTHESIS`。

## 0. 机制与三个被拒绝的方案

形式 = **信号换能器**。一次提交同时产出三类信号：判定（criterion 是否达成）、过程（怎么达成）、形式健康度（这次提交本身可不可信）。三者解耦：

- `形式选择 = f(状态字段)`（§3），不由题目类型决定；
- `输入档 = 形式的静态声明`（§1），不是先选档再选形式；
- `支架/任务升降 = 失败诊断的结论`（§4），不是失败次数。

**被认真考虑后拒绝**（发散纪律 4）：

| 方案 | 拒绝理由 |
|---|---|
| 题目类型 → 形式 映射表（"导数=滑杆、立体几何=三维"） | 同一模块内形式需求方差大于模块间（同一道导数题可含读题/构造/判号/论证四种动作）；且类型硬映射让"形式失败"无法与"知识失败"区分 |
| 先算档位（T0/T1/T2）再选形式 | 预算变成自我实现预言；V5 的 free_text 正是从"R21 默认"漏进 T2 的。档位应是**可行性约束**，不是选择输入 |
| 用交互轨迹（拖拽路径/滑杆中间值）当学习证据 | Ponce 2021：拖拽 vs 纸笔准确率无差异；轨迹是操作不是认知。轨迹只保留两种用途：形式故障、数学定位精度 |

## 1. 形式清单与信号 schema

通用信封 `fsr`（`form_signal_record`，单一写入者 C2）：

| 字段 | 含义 | 写入者 |
|---|---|---|
| `turn_id` / `dp_id` / `criterion_id` | 回合、决策点、判据三元组（CX 复测的前提） | 编排器 |
| `form` / `form_instance_id` | 形式与实例（同一 DP 可多实例） | 编排器 |
| `payload` | 学生提交原样 | 前端 |
| `verdict` / `verdict_source` | correct/partial/wrong/skipped/no_score/clarification；deterministic/llm/none | 判定网关 |
| `spent_ms` / `first_action_ms` | **服务端**计时（禁客户端自报） | 服务端 |
| `edit_count` / `edit_unit` | 修改次数与"一次修改"定义（§2 归一） | 前端+归一器 |
| `switch_count` / `trial_count` / `moved` | 选项切换、试探、是否真的操作过 | 前端 |
| `form_failure` / `failure_kind` | empty/unparsed/not_moved/ambiguous/ui_blocked | 判定网关 |
| `wrong_value_signature` | 错答的**规范化签名**（跨形式可比） | 判定器 |
| `icap_claim` | none/active/constructive | 编排器（不由形式自封） |

`wrong_value_signature` 是 CX 的前提：数轴把 (−1,1) 标成"+"，与二元选"正"，都归一到 `sign(-1,1)=pos`。没有它，"同错"无法跨形式识别，换形式就是换皮。

| 形式 | 提交载荷 | 真值来源 | 可诊断信号 | 禁止推断 | 税档 / ICAP 上限 |
|---|---|---|---|---|---|
| `choice` 单选 | `{choice}` | 选项 id 表；错误项 `maps_to.misconception` | 命中的误解；`switch_count` | 答对=会（strict 只算一行，C7） | T0 / active |
| `multi_select` 多选（新） | `{selected:[id]}` | 集合相等；对称差给 partial | 漏选 vs 多选（漏解/过度包含） | 少选=保守、全选=谨慎 | T0 / active |
| `binary` 二元/三元 | `{choice}` | `_correct` + 干扰项 `maps_to` | 单点符号/真假；误解定位 | 快=确定；答对=理解 | T0 / active |
| `numline` 数轴 | sign:`{segments:[{from,to,sign}]}`；drag:`{drops,moved}` | SymPy 段集合 / 目标点容差 | 段集合差、定位误差、`moved` | 拖动轨迹=思考 | T0 / active |
| `figure_probe` 点选 | `{picked:[{x,y}]}` | `_targets` 容差 + 多余落点罚 | 命中/漏点/乱点、点位精度 | 点到交点=懂交点含义 | T0 / active |
| `figure_slider` 参数实验室 | `{values,trials}` + `prediction` | `_answer` 数值容差 | 试探次数、最终值、**预测-验证一致性** | 拖到位=掌握参数作用 | T0 / active（配 prediction 才到 constructive-lite，`DESIGN_HYPOTHESIS`） |
| `sequence` 排序 | `{order,excluded}` | 拓扑序 + 干扰卡集合 | 最长正确前缀、弯路卡入链 | 排对=懂理由（须追问） | T0 / active |
| `assemble` 拼装 | `{slot:{tokens,latex}}` | SymPy 等价 | 结构性错（缺因子/符号/结构） | 点得多=想得多 | T1 / constructive |
| `cloze` 填空 | `{blanks:{id:val}}` | 空位等价（数值/符号） | 哪个空错=哪步断 | 填对=整步会 | T1 / constructive |
| `restate_check` 复述挑错 | `{all_correct}` / `{bad_sentence}` | `_flaw_index` | 读题误读（自身同款偏差）、误报 | 挑错=读懂全题 | T0 / active |
| `selfex` 解释性选择 | `{chosen,evidence}` | 选项真值 + 理由-结论一致性 | **结论对/理由错**可分离；理由缺失 | 选对理由=能自述 | T0 / constructive-lite |
| `free_text` 自由文本 | `{text}` | LLM rubric（不作 strict 主证） | 开放论证的表达完整性 | 字数=思考深度 | T2 / constructive |

**硬规则**：`icap_claim` 是上限不是默认。任何形式答对后仍须通过一次 `commit_reason`（selfex / binary 理由 / 排序追问）才记 `absorbed`；否则记 `active_only`，只进 exposure 不进掌握度——"点一下/拖一下"永远不是 Constructive 证据。

## 2. 诊断信号与噪声排除

| 信号 | 可作证据？ | 阈值 / 条件 | 理由 |
|---|---|---|---|
| `spent_ms` | 仅 fragile 与 guess | `>2×FORM_BASE_MS[form]` → fragile；choice/selfex `<2s` → guess | 无个体基线；慢可能来自阅读/分心，快可能是熟 |
| `edit_count` | 仅 fragile，须归一 | `edit_count/edit_unit`（assemble 点 3 个符号=1 单位）≥2 | 不同形式 edit 粒度差 3–5 倍，原始计数不可比 |
| `switch_count` | 不记误解 | ≥3 次切换 ∧ 终答错 → `uncertainty=1`；1 次=0 | 单次切换是复核，普遍且有益 |
| `trial_count`（滑杆/探针） | 仅在配 `prediction` 时 | `trial≥2` ∧ 有先预测 | 无预测的拖拽=无假设的试错，探索/困惑不可分 |
| 拖拽轨迹 / 滑杆中间路径 | 排除学习证据 | 仅 `misfire`（落点越界）与定位精度 | 拖拽≈纸笔准确率（Ponce 2021） |
| `moved=false` | 仅形式故障 | 转 clarification，不判 | 防"不动即对" |
| 多余落点 | 可作证据 | `extra>0` → partial | 乱点判对是假阳性 |
| `first_action_ms>90s` | 仅退出风险 | 计 idle，不记 stall | 不是认知信号 |

**探索 vs 困惑**（三项指标，≥2 项成立才下结论）：

| 指标 | 探索 | 困惑 | 阈值 |
|---|---|---|---|
| 收敛性 | partial 的 prefix/missing 指标改善 ≥1 次 | ≥3 次 trial 无改善 | 回合序列 |
| 时间形态 | 后一次 trial ≤ 前一次 ×1.2 | 递增或超时 | `spent_ms` 序列 |
| 可解释性 | 结束前 `commit_reason` 正确 | 无理由或理由与操作矛盾 | selfex/binary-reason |

**单次切换不能作误解证据**。最小证据条数 = **2 条，且来自不同证据族**：(E1) 同判据异形式同 `wrong_value_signature`；(E2) 跨题同 misconception 复现；(E3) 提示后仍同错；(E4) 干扰项 `maps_to` 命中。仅 1 条 → 记 `hypothesis_unconfirmed`，只影响形式选择（换表征），不进掌握度、不写错题本。

## 3. T0/T1/T2 的状态驱动

新增字段（`*`）：`dp.criterion_kind*`∈point|interval_set|expression|order|explanation|model_choice；`dp.answer_openness*`∈closed|semi_open|open；`dp.expected_form*`；`dp.t2_cap*`；`input_budget*`{t0,t1,t2}；`form_failure_count*`；`cx_result*`∈none|pass|same_wrong|diff_wrong；`accessibility_mode*`；`choice_serial_count*`；复用 `tier`/`scaffold_level`/`stall_count`/`same_form_fail_streak`/`fragile`/`representation_pref`。

形式选择（顺序匹配，首条命中；确定性，C1/C3）：

| 序 | 条件 | 动作 | 理由码 |
|---|---|---|---|
| P0 | `accessibility_mode=keyboard_only` ∧ 候选 pointer_only | 换等价键盘形式（税档不变） | `fr_a11y` |
| P1 | `form_failure_count(dp)≥1 ∧ cx_result=none` | 同 `criterion_id` 异形式复测（CX），不限档 | `fr_cx` |
| P2 | `dp.criterion_kind=interval_set` | `numline(sign)` 或 `figure_probe`；禁 binary 单独代替全表 | `fr_criterion` |
| P3 | `dp.answer_openness=open` | cloze/assemble 优先；free_text 仅当无结构可填 | `fr_open` |
| P4 | `input_budget.t2 ≥ Σ dp.t2_cap` | 禁全部 T2 形式（含 expr_input） | `fr_budget` |
| P5 | `representation_pref=visual` ∧ criterion∈{point,interval_set} | figure 族优先（仅等价位次，不越安全规则） | `fr_pref` |
| P6 | `tier=3 ∧ last_verdict=correct ∧ ¬form_failure` | 撤面板：assemble→cloze→expr_input / free_text | `fr_withdraw` |
| P7 | 无匹配 | 按 criterion_kind 族内最窄 T0 形式 | `fr_default` |

P1 优先于 P2：**收不了料的形式没有信号，任何偏好规则都得出局**。同一 DP 不同学生落点：

| 学生状态 | 同一 DP（判 f′ 在 (−1,1) 符号） |
|---|---|
| tier=2, pref=verbal, 无故障 | `binary`（T0），1 回合 |
| tier=1, pref=visual, 有图 | `numline(sign)` 三段染色（T0） |
| keyboard_only | `binary` 三分支（T0，替代 numline drag） |
| `form_failure_count=1`（未拖动/解析失败） | P1 → `binary` 同 criterion（CX）；通过即判表征问题 |
| `input_budget.t2` 已满 ∧ 仅文本可用 | 降任务：先判单点 `f′(0)`（binary），**不升到 free_text** |

**会话级口径**：分母 = 有判定的回合（`verdict∈{correct,partial,wrong,skipped}` ∧ `verdict_source≠none` ∧ `form≠route_commit`）；`t0_ratio = |T0 回合| / 分母`。目标 T0≥0.55、T1≈0.30、T2≤0.15。另设 DP 级口径 `t2_dp_ratio`（含 T2 的 DP 数 / 总 DP 数 ≤0.20），防"一题一次大作文"绕过回合比例。告警：连续 2 个 T2 回合；单 DP `t2_used > t2_cap`。

## 4. 形式失败与升级

| `failure_kind` | 处理 | 是否计入学生 |
|---|---|---|
| `not_moved` | 重发同实例 + 操作提示，不发判定 | 否 |
| `unparsed` / `ambiguous` | 计 `form_failure_count`，换异形式 | 否（记 `form_defect`） |
| `empty`（90s 无交互） | 计 idle，发"卡在哪"点选（T0） | 否 |
| `ui_blocked` | 阻断式缺陷上报 | 否 |

**三轴升级，一次只动一轴**：①换形式（CX，同 criterion、同或更低税档）→ ②降任务（同族更基础 criterion，如全表→单点）→ ③升支架（L1 线索→L2 拆步→L3 范例留空）→ ④溯源（前置 DP）→ ⑤出口（L4/放弃，C8）。

| 模式 | 字段组合 | 结论 | 动作 |
|---|---|---|---|
| A | `cx_result=pass` | 表征/输入失败 | 不记误解；换表征族；`scaffold_level` 不变 |
| B | `cx_result=same_wrong`（签名相同） | 知识缺口 | 记 misconception（须满足 §2 证据条数）→ 升支架/溯源 |
| C | `cx_result=diff_wrong` | 不稳定/猜测 | 不提误解；降任务 + `probe_cause` |
| D | `form_failure_count≥2` ∧ 无有效判定 | 形式不匹配（物料缺陷） | 换形式，不动教学状态 |
| E | 升支架后同 criterion 通过 | 支架不足而非知识缺失 | 不记 misconception；撤架再验 |

**两条禁令**：同一形式再来一次不算复测（换皮≠CX）；换数字不算换表征（criterion 变了，测的就不是同一件事）。这正是 V5 把"表征困难"误判为"知识缺失"的结构原因。

## 5. 形式 × 认知动作匹配

| 模块 / 决策点 | 认知动作 | 首选形式 | 为什么（判据） | 禁止 |
|---|---|---|---|---|
| 导数·单调区间 | 判区间符号结构 | `numline(sign)` | criterion=段集合，SymPy 可判 | `choice`（只给结论） |
| 导数·极值/驻点 | 定位 + 左右变号 | `numline(drag)`→`binary` | 位置容差 + 变号判据 | `free_text` |
| 导数·含参分类 | 参数扫描 + 先承诺 | `figure_slider`+`prediction` | 参数连续，唯一低成本表达 | 无 prediction 的滑杆（只产操作知识，`DESIGN_HYPOTHESIS`） |
| 圆锥曲线·条件翻译 | 模型归类 + 理由 | `selfex(evidence)` | 真值是离散模型集 | 用 `triage` 当解题（它只是读题） |
| 圆锥曲线·设点设线 | 构造表达式 | `assemble` | SymPy 等价 | `choice` 选"设 x=my+t"（无构造证据） |
| 圆锥曲线·完备性 | 流程完备（斜率不存在/Δ） | `sequence`（干扰卡=漏解） | 拓扑序 + 弯路卡 | 只在解析里提一句 |
| 立体几何·建系 | 选择 + 理由 + 坐标自洽 | `selfex`→`assemble`（点坐标） | 建系无唯一真值，靠后续坐标自洽校验 | 单判"建系对不对"（`UNGROUNDED_DECISION`） |
| 立体几何·点坐标/法向量 | 构造数值 | `cloze`（数值/根式）/`assemble` | 容差 + 等价类（可差常数倍） | `binary` |
| 立体几何·辅助线/面 | 目前无可靠判据 | `selfex`（选面+理由），不判分 | 无多解等价类 | 硬判对错；只标 `DESIGN_HYPOTHESIS` |
| 概率·模型选择 | 归类 + 理由 | `selfex`（4 模型 + `maps_to`） | 离散模型集 | `binary`（二选一即猜） |
| 概率·条件概率 | 分子分母分别构造 | `cloze`（2 空） | 分数等价 | `binary` |
| 概率·样本空间枚举 | 完备枚举 | `multi_select` | 集合相等 + 对称差 | 单选 |
| 概率·结论解释 | 开放论证 | `free_text`（rubric，T2，每 DP ≤1） | 无结构可填 | 把 T2 用到 closed criterion |

**"选择题串"边界（5 条，全部可运行时校验）**：①`maps_to` 为空的选项不得下发（凑数选项=F5）；②同一 DP 不得连续 2 次 select-family（choice/selfex/multi_select）；③连续 3 个 DP 首形式属 select-family 且无 construct-family → `choice_serial` 置位，强制下一回合 construct；④每题至少 1 个 construct-family 回合，否则不计"已引导"（只记 exposure）；⑤choice 答对单独不构成掌握证据。

## 6. 走查：f(x)=x³−3x，求单调区间

学生 B：tier=2，pref=visual，pointer，全 closed criterion（`t2_cap=0`）。

| # | 下发 form + params | 提交信号 | 判定 | 状态变化 | 下一形式 |
|---|---|---|---|---|---|
| 1 | reading `annotate(mode=tokens)` T0 | 选中"单调区间"+题干式；edit=1；9s | correct | stage→planning | `sequence` |
| 2 | planning `sequence`：4 卡（求导/解 f′=0/判各段/写区间）+ 干扰卡"先画原函数图读单调性" T0 | 排除干扰卡，四卡成序 | correct | `consecutive_clean=2` → `fp_candidate=1`，剩余 DP=2 | DP1 |
| 3 | DP1 `assemble` 1 槽 8 符号 T1 | `3x^2-3`；edit=5，edit_unit=3→1.7 | correct | DP1 unaided pass | DP2 |
| 4 | DP2 `numline(drag)` 目标 ±1，tol .5，`require_moved` T0 | drops(−1, 0.9)，moved=true | correct | DP2 unaided pass | DP3 |
| 5 | DP3 `numline(sign)` ticks[−3,−1,1,3] T0 | `[+,+,+]` | wrong；签名 `sign(-1,1)=pos`；stall=1 | `wrong_sig=S1` | T5 换动作形式→CX |
| 6 | `binary`「(−1,1) 上 f′ 取正/负/零」T0 | 选"正" | wrong，同签名 → `cx_result=same_wrong` | 知识缺口候选（证据 1 条）、stall=2、scaffold 不变 | T6 溯源 `probe` |
| 7 | `binary`「x²−1 在 x=0 处符号」T0 | 选"正" | wrong → 前置缺口确认 | detour：teach 范例 + `cloze` 检验 + numline 单段迁移 | bridge |
| 8 | 回 DP3：`numline(sign)` 重发，scaffold=2，零点预标 T0 | 三段全对 | correct；再 `selfex` 选理由「−1<x<1 时 x²<1」 | DP3 **含辅助** pass；`consecutive_clean=0`，`fp_candidate` 保留 | 快速通道确认 |
| 9 | `fp_confirm`：`fp_candidate=1 ∧ remaining_dp=1 ∧ ¬fragile` → 合并为 `sequence`（4 结论句，含因果错干扰卡）+ 必选 `selfex` 理由 | 干扰卡入链，最长前缀 2/4 | partial → L1 线索 → 重试 correct | DP4 含辅助 pass | 结算 |
| 10 | 结算 + 迁移变式（x³−3x²）`numline(sign)` | 独立全对 | correct | 无辅助 3/5、含辅助 2/5 **并列**（C7）；fragile=false | 退出 |

快速通道触发靠状态而非题型：`tier≥2 ∧ consecutive_clean≥2` 时置 `fp_candidate=1`，此后满足 `remaining_dp≤1 ∧ ¬fragile` 才发 `fp_confirm`。确认交互是**排序 + 解释性选择**（高认知层级），不是"是否继续"；确认失败则回落到被合并的 DP，不重开整题（C6 + C8）。

## 7. 与 V5 的关系

| 对象 | 决策 | 理由（宪法） |
|---|---|---|
| `binary` / `numline` / `figure_probe` / `assemble` / `cloze` / `sequence` / `errorhunt` | KEEP | 真值可确定性判定，且各自产出不同诊断维度（C3） |
| `figure_slider` | ADAPT | 必须绑定 `prediction` 回合，否则只产操作性知识（C9：无迁移证据） |
| `figure_probe` / `numline` | ADAPT | 保留 `_targets` 剥离、多余落点罚、`require_moved`；补键盘等价形式（C4） |
| `restate_check` / `triage` | KEEP | 唯一产"读题误解"信号的 T0 形式；仅限 reading 幕（C4） |
| `annotate` | ADAPT | 保留 tokens 模式；figure 模式由 `figure_probe` 取代（图形圈画无独立真值） |
| `selfex` / `choice` | ADAPT | `require_evidence` 强制；choice 退出 guiding，仅留误解快筛与 transfer pose（C7/ICAP） |
| `route_commit` | DROP（出引导链） | `no_score` 不产判定信号，占一回合不产证据；保留为 planning 幕的可选采集，不占回合 |
| `free_text` / `expr_input` | ADAPT | 仅 open_argument / 最终答案 / last_resort 四语境（C4/C8） |
| `multi_select` | CREATE（唯一新增） | 样本空间/充要条件枚举缺一个 criterion=集合相等的形式 |
| `choose_form()` | REPLACE | 现"五维顺序匹配 + R21 兜底"把形式当 move/tier 的函数，且默认路径会漏出 free_text；改为 `select_form(dp, state)`：先按 `criterion_kind` 定族，再由故障/预算/偏好过滤（C1/C3） |
| `tier`（`tier_of`） | KEEP 作旋钮，REPLACE 作选择输入 | mastery 只该调面板规模/空位数/范例取舍，不该决定形式；低 tier 学生在视觉形式上未必更弱（C10：画像进策略层，不进推荐层） |

## 8. 可访问性与输入税红线

| 形式 | 键盘 | 移动端 | 降级（criterion 不变） |
|---|---|---|---|
| binary/selfex/multi_select | 1/2/3 + 空格 | 可用 | 无需 |
| `numline` | Tab 选段 + 数字选符号 + 方向键 | 可用（段高 ≥44px） | 每段一个 `binary`（分段判，不降判据） |
| `figure_probe` | 指针依赖，不可用 | 容差 ×1.5（真值不变） | 目标点**文本清单多选**（不带坐标）或数轴定位 |
| `sequence` | ↑↓ + 空格 | 可用 | 相邻两两比较 `binary`×(n−1)（保拓扑序） |
| `assemble`/`cloze` | 符号面板可 Tab/Enter，禁裸 LaTeX | 可用 | `cloze` ↔ `assemble` 互降 |
| `figure_slider` | 方向键 ±step | 可用 | 数值 `cloze`（保 prediction） |
| `free_text` | 必须键盘 | IME 可用 | 不作唯一通道 |

**四条红线**：①任何 DP 不得以"必须打字"为唯一通道——`tax_tier=T2` 的形式若无 T0/T1 等价物，物料判不合格、不发卡（C4）。②连续 2 个 T2 回合即阻断并记 `input_tax_violation`，计时用服务端（C4 验收口径）。③T2 不得用于 closed criterion（C4 + C8 泄题面）。④符号用 "+/−" 字符而非仅颜色编码，禁 hover-only，触控目标 ≥44px——色盲与键盘用户不能因形式选择被降级为"看答案"。

**未落地即标注**：`multi_select`、`cx_result`、`wrong_value_signature`、DP 级 `t2_dp_ratio` 均为新增契约，需先做 `step.ir`/`criterion_id` 的物料改造；`figure_slider + prediction` 的教学收益为 `DESIGN_HYPOTHESIS`，须走 C9 的平行迁移 + 延迟后测。
