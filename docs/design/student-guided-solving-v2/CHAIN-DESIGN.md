# 学生端引导式解题链路 · 最终设计（CHAIN-DESIGN）

> **文档地位**：本文档是本轮「重新设计引导链路」的**唯一权威设计**（融合三份竞稿 proposal-pedagogy / proposal-interaction / proposal-data 裁决而成），后续实施以本文档为准；与 `DESIGN.md`（V2）冲突处，以本文档为准。V2 中被本文档判为 KEEP 的部分（求解内核、泄题管线、预算、假设队列、detour/placement 等）仍是有效事实源。
>
> **基线**：工作树未提交的 socratic_solver V2（全部现状引用均经总设计师本轮亲读验证，见 §12 证据索引）。
>
> **日期**：2026-10-26 · **状态**：定稿，待实施

---

## 0. 设计宣言与用户五条不满的对症

一句话链路：**「先动笔、后说话」的苏格拉底工坊**——学生发题后 3 秒内就能在题面上动笔圈画（不是选选项）；每一步的教学动作（move）先定、交互形式由规则引擎算出；每个错误打开一条专属教学分支；掌握度四档走四条可观测的不同链路且随时换挡；无题绝不引导。

| 用户不满 | 对策 | 落点 |
|---|---|---|
| 1a 开场即选项卡 | 开场 = 读题理解三幕（圈画/分拣 → 复述-批改反转 → 题型辨析），零选项 | §3.2 / §10-W1/W2 |
| 1b 任何步骤不得硬编码选择题 | 交互形式选择器 `interactions.choose_form()`：五维决策（move×stage×tier×题目特征×上步表现）+ 反疲劳硬闸，代码中不存在「此处固定发选项」 | §4 |
| 2 数学符号无法键盘输入 | 9 种免打字交互形式，每种有完整数据协议与确定性判定器 | §5 / §6 |
| 3 学情数据没被消费 | tier 四源分层（BKT 首次接线、FSRS 首次进决策）+ 四档规则卡 + 会话内动态换挡（显式宣告） | §7 |
| 4 无题也进入引导 | `_problem_gate` 正向闸门（后端）+ L0 直通共享常量（路由）+ 三入口两步化（前端），无题在数据层不可能建 TutorSession | §9 |
| 5 还是老样子、没有惊艳 | 8 个 wow moments，每条可独立验收 | §10 |

三条融合裁决原则（从三稿中取舍的依据）：
1. **教学法纯正性优先**（采方案1 的 move-first 铁律）：先定教学动作再选形式——这是从根上杀死「开场换了形式、后面仍是选项流水线」的机制保证；
2. **工程协议统一**（采方案2 的统一交互信封）：所有新形式共用一个下发 spec / 提交 payload / 判定出口，学情回写、假设队列、轮次预算、进度卡全部复用零分叉；
3. **数据智能做骨架**（采方案3 的信号总线与 A15 修复）：tier 分层是形式选择器的输入维，BKT/FSRS/画像/图谱四源首次被引导决策真实消费，编码对齐修复进本轮必做。

---

## 1. 总架构：一核两翼三横切

```
                    ┌───────────────────────────────────────────┐
                    │      交互形式选择器 interactions.py         │  ← 一核（纯函数规则引擎）
                    │  choose_form(move, stage, tier, traits,    │
                    │              last_perf, history, scaffold) │
                    └───────────────┬───────────────────────────┘
                                    │ InteractionSpec{form, params, reason}
              ┌─────────────────────┼───────────────────────────┐
              ▼                     ▼                           ▼
     ┌────────────────┐   ┌──────────────────┐        ┌────────────────┐
     │ 免打字形式库 ×9  │   │ tier 分层引擎     │        │ 阶段状态机      │  ← 两翼
     │ 统一信封协议     │   │ 四源→T0-3 规则卡  │        │ plan.stage 子键 │
     │ 确定性判定器     │   │ 动态换挡(显式宣告) │        │ (phase 值不动)  │
     └────────────────┘   └──────────────────┘        └────────────────┘
              │                     │                           │
              └──挂载到 main.py 既有分流骨架（_on_attempt 分流优先级不变）──┘
                                    │
     三横切（KEEP 现状，仅形式升级）：detour 前置补课 ｜ placement 冷启动前测 ｜ 门禁 G0
                                    │
                    每轮 meta.socratic.{form, form_reason, move, tier, stage} 遥测
```

**挂载纪律**（Brownfield 红线）：不动 `main.py` 的分流骨架——`_on_attempt` 的分流优先级 `detour > converging > placement > 出口确认短路 > 判答`（main.py:939-975，亲读验证）保持不变；只在「生成下一轮引导」的出口处（`_emit_opening_guide` main.py:475-532、`_on_correct` 尾部 main.py:1430-1446、`_on_wrong`/partial 追问出口、`_on_hint` 升档出口）把「固定发文本+选项」替换为「问 choose_form 再按形式发交互卡」。判定器产物与 `_judge` 九字段同构（main.py:3852-4000 契约），汇入同一套 verdict 分支——**假设队列、学情回写、错题本、轮次预算、bypass、progress 卡全部零改动复用**。

---

## 2. 阶段状态机：plan.stage 子键方案（phase 值不动）

**裁决**：三稿中方案1/3 提议扩 phase 枚举，方案2 提议 phase 不动 + `plan.stage` 子阶段键。**采纳方案2**。理由：
- 现有五常量 `opening/guiding/detour/converging/wrapped`（policy.py:24-28，亲读验证）与 `converging` 的放行语义（`_on_soft_confirm` main.py:881-913）、`wrapped` 终态语义、100 项 V2 测试断言全部零触碰（方案3 自认「100 项测试改造是最大工程量单点」——不付这个成本）；
- 旧会话 `ensure_state` 缺省零迁移纪律（policy.py:103-130，亲读验证）自然延伸：stage 缺省 `""` = 现状行为；
- reading/planning 本就是 opening 的教学子过程，reflecting 本就是 guiding→converging 的插入段，子键语义更准确。

### 2.1 阶段模型

| plan.phase（不动） | plan.stage（新） | 教学阶段 | 产出 |
|---|---|---|---|
| opening | `reading` | 读题理解三幕 | 圈画/分拣结果、复述挑错、题型判断 |
| opening | `planning` | 拆解建模 | 思路地图（步骤排序）、路线押注 |
| guiding | `""`（现状主循环） | 逐步推导 | 每步作答（形式由选择器定） |
| detour | `""`（KEEP 全套） | 前置补课 | 检验题作答（形式随 tier） |
| converging | `reflecting` | 复盘反思 | 轨迹回放确认、自我解释 |
| wrapped→完成卡 | `transfer`（opt-in 出口） | 迁移衔接 | 改条件出题、批改 AI |

**transfer 的位置修正**（对方案2 的修正）：不在 wrapped 之后（`_sediment_session` 五动作 main.py:3021-3122 在 converging 放行进 wrapped 时已执行，transfer 若在 wrapped 后作答会落在 completed 会话上）。改为：**完成卡新增第五出口「出一道考考 AI」**（SocraticCompleteCard.vue:63-69 现四出口 KEEP），学生点选才进入 transfer 交互（此时会话临时复活为 active，与「历史回点选项复活会话」main.py:562-568 同款机制），不点即结束——**完成路径零回退，transfer 是纯增量**。

### 2.2 状态迁移

```
G0 门禁 ──过审──▶ reading ──F1≥0.6 ∧ 复述挑错✓──▶ planning ──排序✓+押注✓──▶ guiding
  │未过审             │⇢ 2轮未过：老师示范放行（读题不设门槛惩罚）      ⇅ detour（KEEP 横切）
  └▶ need_problem 卡   │⇢ miss：取消掺错，诚实复述+补标，重来第一幕      │ 最后一步 correct
                      ▼                                          ▼
                  converging(stage=reflecting：轨迹回放+自我解释)
                      │ 任何回应放行（KEEP _on_soft_confirm 语义）
                      ▼
                    wrapped ──完成卡「考考AI」出口(opt-in)──▶ transfer ──▶ 结束（回 wrapped）
                                └─不点：四出口现状不变（变式/错题本/掌握度/结束）
```

**每阶段合法 move 与合法 form**（选择器的形式自由度受阶段约束——`LEGAL_FORMS_BY_STAGE` 常量）：

| 阶段 | 合法 move（教学意图） | 合法 form（选择器只能从此集合选） |
|---|---|---|
| reading | mark（引导注意）/ clarify（复述核对）/ discriminate（题型辨析） | annotate / triage / restate_check / selfex |
| planning | sequence（思路外化）/ commit（押注承诺）/ demonstrate（worked example 导览） | sequence / route_commit / assemble(cloze 骨架) / selfex |
| guiding | elicit（征答）/ probe_cause（探因）/ counter_example（反例冲突）/ hint_ladder（提示阶梯）/ confirm（确认理解） | assemble / cloze / annotate(图) / errorhunt / selfex / free_text / choice(受限) |
| detour | demonstrate + check（检验） | cloze / assemble / free_text（跟随 tier） |
| reflecting | self_explain / metacog / encode（图谱点亮+FSRS 排期） | selfex / free_text / 回放卡(展示型) |
| transfer | problem_pose / critique（批改 AI） | choice.pose(改条件点选) / errorhunt / free_text |

### 2.3 policy.py 落码

```python
STAGE_READING = "reading"; STAGE_PLANNING = "planning"
STAGE_REFLECTING = "reflecting"; STAGE_TRANSFER = "transfer"
LEGAL_FORMS_BY_STAGE: dict[str, frozenset[str]]

def get_stage(plan) -> str            # 缺省 ""（guiding 中段无 stage）
def set_stage(plan, stage) -> None
def advance_reading_stage(plan, quality: str) -> str   # reading 推进规则（§3.2）
# ensure_state 幂等新键（旧会话缺省，零迁移）：
#   stage / tier_state{current,history[]} / interaction_history[] / wager
#   reading{targets,quality} / replay{} / form_features_disabled{}
```

---

## 3. 开场：读题理解三幕 + 求解并行（红线 a 的落地）

### 3.1 编排改造：`_new_problem` 拆两段（治「先等后选」，A14 基线 95~108s）

现状串行：`_retrieve_draft(2.5s) → _solve_verified(95~108s) → 才发开场`（main.py:274-295，亲读验证）。新编排：

```
_new_problem（改造后）：
  ① _problem_gate（§9）不过 → 发 socratic_need_problem 卡，return（不建会话）
  ② 门禁过 → 建 TutorSession（plan={"solve_pending":true,"steps":[],...}）→ 立即 commit
     （复用断流三 commit 点纪律 main.py:418-424）
  ③ 发 socratic_start 卡（stage="reading"，steps_count 省略——前端卡片字段全防御渲染）
  ④ 生成读题第一幕卡（题干切分是纯程序化的，毫秒级；targets 轻标 5s 超时→规则词表兜底）
  ⑤ _solve_verified 启动为 asyncio.Task 挂 ctx（不阻塞 SSE return）
_followup（reading 应答到达）：
  ⑥ 第一幕确定性判定 → 第二幕 restate_check（题意画像基于题干+学生标注，轻 LLM）
  ⑦ planning 进入前 await 求解 task：未完成 → status「老师也在做自己的解法，你先排思路骨架」
     + 有界等待（超时走 degraded 诚实降级，KEEP main.py:297-345 与 DEGRADED_TEXTS）
  ⑧ KC 标注（main.py:379-399 现有 3s 硬闸）/ mastery_baseline / tier 计算 /
     开场 detour 门控（main.py:456-468）/ placement 前测判定 —— 全部挪到 ⑦ 的 await 点
     （此刻求解已就绪，不劣化首答；placement 放此处反而更准——tier 已可算）
```

**首交互延迟：95~108s → 目标 <5s**（门禁确定性判定 ≤1s + 程序化切分毫秒级）。

### 3.2 三幕流程

**第一幕「把题读进眼睛」**（move=mark；按题目特征三选一，由 R1-R3 决定）：
- 有图题（figure planner 已规划 或 上传原题图）→ **`annotate`(figure 模式)**：学生在图上圈点「题目告诉你了什么」；原题照片上椭圆圈画已知条件；
- 纯文字长题 → **`triage`**：题干切成短语卡（程序化：按标点+数学表达式边界），学生分进「已知 / 要求 / 无关」三栏；干扰卡 1-2 张（题干冗余信息/表面相似的量）；tier=T0 时「已知」栏预放 1 张正确卡做示范（fading 首段）；
- 纯文字短题 → **`annotate`(tokens 模式)**：题干分词划选（划已知、框所求、点关键词）；
- **绝不出现选项卡**。
- 判定质量 `quality ∈ {complete, partial, miss}` → `advance_reading_stage`：miss → 第二幕取消掺错改诚实复述+引导补标（重来一轮第一幕，不惩罚）；partial → 第二幕照发但误读点选在学生漏标处；complete → 正常。

**第二幕「我读到的题意，你来当老师」**（move=clarify；wow W2）：
- AI 基于学生标注组装「题意画像」：*我读到：已知 __、要求 __、我猜你可能想先动 __*——**故意掺 1 处轻度典型误读**（错型从 `RESTATE_ERROR_KINDS` 与题型匹配抽取：把「任意」读成「存在」、漏定义域限制、把干扰量当已知——Eedi 误概念模式）；
- 学生发 **`restate_check`**：点选画像中说错的地方或点「全部正确」；挑错成功 → planning；没挑出来 → AI 自我修正并解释为什么那处容易看错（防挫败：不计 wrong，走 clarification 轮；每会话最多掺错 1 次，卡上明示「AI 复述可能有错」）；
- 学生没挑出的那处误读 = 第一次学情采样（reading 型 misconception 证据，写假设队列）。

**第三幕「先想通再动笔」**（planning，move=sequence/commit；按 tier 分流）：
- T0：**worked example 导览**（detour 物料管线 KpResource 复用生成同构小例），每屏一步嵌 `selfex`（「这步为什么成立」三选一，选项对应误概念——选择题合法用法①）→ 看完回本题 `cloze` 骨架填空；
- T1/T2：**`sequence` 思路地图**（plan.steps 切片为步骤卡 + 1-2 张干扰卡，拖成推理链）；
- T3：免排序直接 `route_commit`（或跳过 planning）；
- 多解法题（solver plan 可判断）且 tier≥T1：sequence 通过后接 **`route_commit` 押注**——两条路线（参考解 + 一条似是而非路线）押哪条走得通，**必跟理由点选**（选择题合法用法②：低代价承诺+必追问），押后沿被押路线实走（预测-验证，productive failure 安全版）。
- 学生随时可点「直接开始做」跳过 planning → guiding（不强制）。

---

## 4. 交互形式选择器（红线 b 的落地——规则引擎一等公民）

### 4.1 模块与签名

新文件 `services/api/app/skills/socratic_solver/interactions.py`（与 policy.py 同层同纪律：零 IO、纯函数、可无 DB 单测；VirtualME「transparent and verifiable」铁律）：

```python
@dataclass(frozen=True)
class FormDecision:
    form: str            # 形式 id（§5 枚举）
    move: str            # 本步教学动作（move taxonomy）
    reason: str          # 决策依据（规则号+维度快照，如 "guiding×elicit×T1×algebra→assemble[R8]"）
    params: dict         # 形式参数（面板规模/空位数/干扰卡数——tier 的旋钮作用点）

def choose_form(
    *,
    phase: str, stage: str,          # D1 阶段
    move: str,                       # D2 教学动作（第一输入——move-first 铁律）
    tier: int,                       # D3 掌握层（§7 输出，0-3）
    traits: dict,                    # D4 题目特征 {has_figure, is_algebraic, is_geometric, is_wordy, multi_solution, steps_count}
    last_perf: dict,                 # D5 上一步表现 {verdict, uptake, latency_ms, form_used, consecutive_same_form}
    scaffold_pos: int = 0,           # 现状五档档位（选择器输入维，不替代档位）
    history: list[str] | None,       # 本会话已用形式序列（防疲劳）
) -> FormDecision
```

**决策顺序**（写进 docstring 并单测锁定）：① 按 (phase, stage) 收缩合法集 `LEGAL_FORMS_BY_STAGE` → ② 按 move 收缩（elicit 类偏生成式、commit 类可选）→ ③ 按 traits 过滤（几何无图不发 annotate.figure、代数步优先 assemble）→ ④ 按 tier 定参数（面板规模/空位数/example 取舍）→ ⑤ 反疲劳与 choice 硬约束（R19/R20）。

**move 的产生**（不建独立引擎，防平行内核）：move 是 main.py 主循环的显式变量——现状分流已隐含 move 语义（wrong 后追问=probe_cause、hint 动作=hint_ladder、答对进下一步=elicit、converging=self_explain），改造为显式命名传递给 choose_form，同时写 `plan.steps[i].last_move` 与 meta 遥测。move 序列不预设：wrong×concept → counter_example；wrong×calculation → probe_cause（剧本 expose 幕，§8）；correct 且形式为生成式 → confirm（答对必追问理由，防猜对即通过）。

### 4.2 决策表（R1-R20，规则引擎真身；规则号进 FormDecision.reason 与遥测）

| # | 条件（stage/move × tier × 特征 × 上步表现） | → form | 依据 |
|---|---|---|---|
| R1 | reading ∧ 有图 | annotate(figure) | 空间证据优先；WBR mark critical features |
| R2 | reading ∧ 纯文字 ∧ is_wordy | triage | 分拣强迫逐条件注意，干扰卡暴露 reading 误概念 |
| R3 | reading ∧ 纯文字 ∧ 短题 | annotate(tokens) | 划选轻量足够 |
| R4 | reading ∧ 第二幕 | restate_check | 复述-批改反转（Constructive 层检查理解） |
| R5 | reading ∧ 题型易混（KC 命中易混对）∧ 已过第一幕 | selfex（题型辨析+依据二次点击） | Eedi 诊断题；选择合法用法①概念辨析 |
| R6 | planning ∧ tier=T0 ∧ 首见题型（kp 无记录或 weak_hit） | worked_example 导览 + selfex 嵌入 → cloze 骨架 | example-first（worked example 效应） |
| R7 | planning ∧ move=sequence | sequence（干扰卡数 = 1 + (tier≥2 ? 1 : 0)） | 思路先于计算（Card Sort 实证） |
| R8 | planning ∧ move=commit ∧ 多解法 ∧ tier≥T1 | route_commit + 强制理由点选 | 预测承诺；选择合法用法② |
| R9 | guiding ∧ elicit ∧ is_algebraic ∧ tier<T3 | assemble（面板符号数 = 6+2×tier，含 2 干扰符号） | 免打字算式推进；面板=脚手架旋钮 |
| R10 | guiding ∧ elicit ∧ 几何/函数图像步 ∧ has_figure | annotate(figure，点关键对象) | 形式-内容匹配（学生端规则 15.4） |
| R11 | guiding ∧ scaffold_pos=2（补全档） | cloze（空位数 = 4−tier，T3 不用） | 五档与形式同构：档2 本就叫 completion（policy.py:38-39） |
| R12 | guiding ∧ scaffold_pos=3 ∧ tier≤T1 | worked example 展示（detour 物料复用）+ cloze 模仿 | Renkl fading：例题→完型→独立 |
| R13 | guiding ∧ scaffold_pos≥3 ∧ tier=T3 | 不发 example，free_text 追问 | expertise reversal：例题对熟手是噪声 |
| R14 | guiding ∧ tier=T3 ∧ 连续2步 correct∧absorbed∧零提示 | free_text（撤面板） | 撤架升格 |
| R15 | wrong ∧ hypothesis_stuck（policy.py:313-316 现有阈值） | 按误概念剧本 conflict 幕（§8）：calculation→errorhunt(教师卡壳)；其它→errorhunt | entanglement；**禁止继续同形式文本追问** |
| R16 | wrong ∧ hypothesis.misconception=formula ∧ tier≤T1 | cloze（公式关键空位） | 公式缺口用完型补 |
| R17 | wrong 后（任何）| 禁止 choice 类形式 | 现状「wrong 后不再发选项」（main.py:1664 注释）升级为规则 |
| R18 | correct ∧ 形式∈生成式 → 下一步前 | selfex（为什么这步成立）| 答对必追问理由，防猜对即通过 |
| R19 | hint 动作 ∧ 本步已发 2 次 hint | 降格为 cloze/assemble（把「再要提示」变成「填出来」） | gaming 防御：改形式而非无限供提示（Baker hint abuse） |
| R20 | 任意 ∧ consecutive_same_form ≥ 2 → 强制换邻档形式；上轮是 choice/selfex → 禁 choice/selfex；choice 永不在 opening 出现 | — | 反疲劳硬闸+选择题永不连续 |
| R21 | 物料生成失败（fail-open） | 降级 free_text（无规则命中默认也是 free_text，**永不默认 choice**） | 诚实降级链 |

**选择题恰当边界（成文进 interactions.py docstring 与单测）**——`choice`（现状 `socratic_step_choice`，组件与协议 KEEP，下发权收编进选择器）只在四语境出现：① 概念辨析/易混区分（R5）；② 误概念快筛（Eedi 模式，选项→心智模型编码）；③ 低代价押注承诺且必追问理由（R8）；④ 低代价出口（transfer 改条件点选、完成卡出口）。**永不恰当**：开场（R1-R4 保证）；连续步骤作答；作为默认形式（R21 默认 free_text）；wrong 后的「再选一次」（R17）。现状每步 opener 单发路径（main.py:513-530、:1430-1446 硬编码）**删除**；历史回点重放协议（main.py:569-620）KEEP。

### 4.3 可观测性（「形式是策略决策」的验收面）

- 每张交互卡携带 `interaction_reason`（规则号+维度快照）；
- `policy.build_meta_socratic()`（policy.py:448-471，KEEP 语义扩展）新增输出：`form` / `form_reason` / `move` / `tier` / `stage` 五字段；
- 每次选择 `{form, rule_id, 维度快照}` 追加进 `plan.steps[i].interaction_log[]`；
- 观测断言（进测试）：同会话 interaction_history 任意连续 3 项不含相同 form（R20）；开场首卡 form ∈ {annotate, triage}（红线 a 机器验证）。

---

## 5. 免打字交互形式库（9 种 + 受限 choice + free_text）

### 5.0 形式总表（证据粒度与学情回写权重——扩 record_step_outcome 软权重表 main.py:2162-2248，KEEP 语义扩列）

| form | 名称 | 免打字 | 判定方式 | 部分分 | weight | 回写信号 |
|---|---|---|---|---|---|---|
| annotate | 圈点标注（tokens/figure） | ✓ | tap=确定性（id 比对）/tokens=确定性（F1）/lasso=多模态 LLM 15s 超时回落 | ✓ | 1.0 / 0.9(lasso) | 漏条件类型→reading 误概念 |
| triage | 条件分拣三栏 | ✓ | 逐卡确定性 | ✓ | 0.9 | goal/distractor 混淆→hypotheses |
| restate_check | 复述-批改反转 | ✓ | 预埋错误 id 确定性 | ✗ | 0.8 | 没挑出的误读→reading 误概念 |
| sequence | 步骤排序/思路地图 | ✓ | 偏序 DAG 确定性 | ✓ | 0.9 | 干扰卡入列→预设误概念 |
| route_commit | 押注路线 | ✓(二选一+理由) | 路线 id 确定性（实走后验证） | ✗ | 0.5 | 押错→回看话术；理由→心智模型 |
| assemble | 表达式拼装 | ✓ | sympy 等价+分叉定位 | ✓(槽位级) | 1.0 | 第一分叉→formula/calculation |
| cloze | 填空模板 | ✓ | 逐空等价/精确 | ✓(空级) | 0.7 | 空位定位公式缺口 |
| errorhunt | 找错批注 | ✓ | 行 id+错因双判定（确定性） | ✗ | 1.0 | 定位+误概念直写 hypotheses |
| selfex | 自我解释选择 | ✓(点选) | 选项→心智模型查表 | ✗ | 0.5（且不计 wrong 惩罚） | 错选 maps_to→hypotheses |
| choice | 思路选项（受限） | ✓ | 现状选项比对 | ✗ | 0.5 | 现状（Eedi 模式选项设计） |
| free_text | 自由文本 | ✗ | 现状 _judge 九字段 | 现状 | 现状表 | 现状九字段 |

### 5.1 `annotate` 圈点标注

**spec（下发）**：
```jsonc
{
  "mode": "tokens | figure | lasso",
  "canvas": {
    "type": "tokens",
    "text": "已知二次函数 f(x)=x²−2ax+3 在 [1,3] 上…",
    "tokens": ["已知","二次函数","f(x)=x²−2ax+3","在","[1,3]","上", …]   // 后端程序化分词
  } | {
    "type": "figure",
    "figure_params": { /* 既有图形帧参数（figures.py 同源）*/ },
    "hit_regions": [ {"id":"r1","kind":"point","x":2,"y":1,"radius":0.35} ]  // 命中半径后端算好下发
  } | {
    "type": "image", "file_id": "…", "image_url": "…"   // 上传原题照片 lasso 模式
  },
  "targets_hint": ["已知条件","要求的量","关键限定词"],   // 任务说明，不下发答案位置
  "n_expected": 5
}
```
targets（标准答案）**不下发前端**，留 `plan.reading.targets` 供判定（与 V2「选项第 1 项正确但不下发」同款防作弊纪律）。

**payload（回传）**：`{"selected_tokens": [[12,18],[31,35]], "picked_regions": ["r2"], "lasso": [{"bbox":[x,y,w,h]}], "spent_ms": 41200}`

**判定 `judge_annotate`**：
- tokens 模式（确定性）：命中集 S=选中区间，标准集 T=targets；precision/recall/F1；F1≥0.9→complete；0.5–0.9→partial（追问漏掉的那类）；<0.5→miss+misconception=reading 入假设队列；
- figure tap 模式（确定性）：picked 与 targets 的 id 集合比对（命中区域由 figure planner 关键点坐标派生——现状关键点标注仅用于防泄题限帧，点选判定消费同一数据源，零新增渲染内核）；
- lasso 模式（多模态）：圈选区域截图+题干条件清单走 LLM 判定（复用 `_describe_original_figure` 通道 main.py:3302-3376），15s 超时回落 clarification「老师没看清你圈的是哪里，用文字告诉我」。

### 5.2 `triage` 条件分拣

**spec**：`{"cards":[{"id":"c1","text":"AB ⊥ AD"}, …], "bins":["已知","要求","无关"], "pre_sorted":["c1"]}`（truth 标注不下发；pre_sorted=tier=T0 示范位）
**payload**：`{"assignment": {"c1":"已知","c2":"要求", …}}`
**判定（逐卡确定性）**：全对→complete；goal 放错→「要求看错」（重误概念，进 restate 靶点）；distractor 误入已知→「把无关量当条件」（入 hypotheses）。
**切分**：题干按标点+`$...$`/数字边界程序切分（无 LLM 可运行）；truth 标注由题解步骤断言对齐+LLM 辅助，失败降级两栏（去掉「无关」栏）。

### 5.3 `restate_check` 复述-批改反转

**spec**：`{"portrait": ["已知：二次函数在闭区间上有最大值 4","要求：求参数 a 的取值范围","你想先动：画出草图确定对称轴"], "flawed": true, "note": "AI 复述可能有错，请挑错"}`（错误句 id 在后端 plan.reading.restate_flaw，不下发）
**payload**：`{"bad_sentence": 2}` 或 `{"all_correct": true}`
**判定（确定性）**：定位到预埋错误句→complete；定位到正确句→wrong+misconception=reading（学生没听出错误=自己的理解同款偏差——这是复述反转的诊断价值）；「全部正确」但实际有错→同 wrong。第二幕不计 wrong 惩罚路径（防挫败），走 clarification。
**物料**：`PORTRAIT_*` prompt 生成画像，掺错由后端程序注入（`RESTATE_ERROR_KINDS` 按题型抽取），每会话 ≤1 次。

### 5.4 `sequence` 步骤排序 / 思路地图

**spec**：`{"cards":[{"id":"k1","text":"讨论对称轴 x=a 与区间 [1,3] 的位置关系"}, …, {"id":"d1","text":"直接套顶点公式（不讨论位置）"}], "slots": 4, "note": "有 1 张卡是弯路，不需要放进去"}`
卡片由 `PLANNING_SLICE` 从 plan.steps 程序化切片改写（assertion+reason 压缩成 12-26 字「做什么」短句，去结论性措辞），干扰卡由 LLM 按「本步常见弯路」生成（沿 STEP_CHOICES 弯路纪律 prompts.py:882-884，产物从选项变卡片）；改写后逐卡过 `find_leak`。
**payload**：`{"order": ["k3","k1","k2","k4"], "excluded": ["d1"]}`
**判定（确定性）**：一题多解用偏序 DAG（物料生成时由 solver plan 标注可选平行组）；全序/DAG 拓扑合法且干扰未选→complete；最长正确前缀 k<n→partial（对第 k+1 张卡 probe：质询其前驱边）；误选干扰卡→partial+该卡绑定误概念入 hypotheses；全错→wrong+misconception=logic。

### 5.5 `route_commit` 押注路线

**spec**：`{"routes": [{"id":"A","text":"先画草图看对称轴位置"},{"id":"B","text":"直接分三类代端点与顶点"}], "require_reason": true, "reason_options": [{"text":"对称轴位置决定最值在端点还是顶点取得"}, …]}`
**payload**：`{"wager": "A", "reason": 0}`
**判定（确定性）**：wager 记录 `plan.wager`（无对错——押注本身不判分，实走后被押路线若走不通触发「回看你的押注」话术）；reason 选项→心智模型编码（错选入 hypotheses）。

### 5.6 `assemble` 表达式拼装（guiding 主力）

**spec**：
```jsonc
{
  "seed_latex": "2x - 3 = 7",          // 上一步式子作 seed（常见场景：拼变换结果）
  "slots": [ {"id":"s1","kind":"expr"} ],
  "palette": [ {"t":"num","v":"3"}, {"t":"var","v":"x"}, {"t":"op","v":"="},
               {"t":"frac"}, {"t":"sqrt"}, {"t":"^"} ],
  "palette_size": 8,                    // 6+2×tier；含 2 个干扰符号（本步用不到但相关章节常见）
  "structure_hint": "等式两边同时 +3"
}
```
**payload**：`{"s1": {"tokens": ["2","x"], "latex": "2x = 10"}}`（前端拼装器输出线性化 latex+token 序列双发）。
**判定（确定性优先）**：sympy 等价判定复用 `check_equivalence`（providers/sandbox.py:188，_judge 快速通道同款 main.py:3861-3883——把 extract_math_expr+等价比较抽为公共函数 `mathcheck.py`，judge 与 assemble 共用，KEEP 语义函数级搬移）；等价→correct；不等价→「差异定位」：结构比对找第一处分叉（系数/符号/项数）映射误概念（formula/calculation），反馈含分叉位置；干扰符号被使用→直接映射误概念。sympy 解析失败→组装串喂 LLM 判（hybrid 15s 硬超时沿 main.py:3917-3957）→仍失败按 message 文本走 _judge（文本化摘要派上用场）。
**上限**：>12 token 提示转 free_text（防「打字模拟器」）；语音转 LaTeX 回填（DialogView.vue:171-174 现有通道）作为补充输入提示可用。

### 5.7 `cloze` 填空模板（faded worked example）

**spec**：`{"body_latex": "开口方向由 $a$ 的符号决定：$a$ $□_1$ 0 时开口向 $□_2$", "blanks":[{"id":"b1","answer_kind":"relation"},{"id":"b2","answer_kind":"word"}], "palette_by_blank": {"b1":[">","<","≥","≤","="], "b2":["上","下"]}}`
由 worked example 物料程序化挖空（运算符/系数/中间量三类优先级）；**空位数随 tier 递增**（T0 给骨架 1-2 空 → T2 3-4 空 → T3 不用此形式）——Renkl fading 直接旋钮化。
**payload**：`{"blanks": {"b1":">", "b2":"上"}}`
**判定（逐空确定性）**：等价/精确匹配；部分对→partial 且空级诊断直接入假设队列（空位绑定的错因类型）。

### 5.8 `errorhunt` 找错批注（含教师卡壳剧场）

**spec**：`{"lines":[{"id":"L1","latex":"由 $a>0$，开口向上"},{"id":"L2","latex":"对称轴 $x=a$，故最大值在 $x=a$ 处（未讨论区间）"}, …], "ask": "我从哪一步开始走错了？", "cause_options":[{"text":"漏了对称轴是否在区间内的讨论","misconception":"logic"}, …]}`
**三个场景共用**：① wrong 后 conflict 幕（错误预埋在学生的 top-1 误概念处——每个学生看到的错解不同）；② 教师卡壳（AI 沿学生原式继续演 2-3 行，wow W4）；③ transfer 批改 AI（AI 偶尔埋一处不致命小瑕疵）。
**物料校验（程序化）**：教师卡壳的错路必须真实包含学生原错误模式（从 hypotheses.error_move 校验子串），不合格重生成一次，再不合格退普通 errorhunt（参考解改错）；泄题检查沿 detour 物料管线纪律（main.py:2510-2522 模式）。
**payload**：`{"bad_line": "L2", "cause_choice": 0}`
**判定（双确定性）**：位置对∧错因对→correct；位置对∧错因错→partial（追问错因）；位置错→wrong（+probe：再读那两步）。

### 5.9 `selfex` 自我解释选择

**spec**：`{"stem": "为什么这一步要先讨论对称轴与区间的位置关系？", "options":[{"text":"最值取在端点还是顶点，取决于对称轴在不在区间内","correct":true},{"text":"因为顶点公式比端点代入简单","maps_to":{"misconception":"concept"}}], "require_evidence": true}`
correct/maps_to **不下发前端**。选项沿 Eedi 纪律：每个错项对应一种已知误概念；题型辨析场景要求二次点击「判断依据是你圈出的哪个条件」（evidence_span）。
**payload**：`{"chosen": 1, "evidence_span": [40,52]}`
**判定（查表确定性）**：correct→verdict=correct∧uptake=absorbed（自我解释正确是最强吸收证据）；错选→verdict=wrong 但**不入 wrong 惩罚路径**（自我解释轮不计分，沿 CONVERGE_INVITE「不计分」语义 prompts.py:517-519），maps_to 直接 record_hypothesis；evidence_span 与关键条件库匹配校验依据真实性（防猜对选项）。

### 5.10 判定网关（统一挂载点）

新模块 `services/api/app/skills/socratic_solver/ix_judge.py`：
```
tutor_action == "interact" 时（进 _on_attempt 判答前）：
  spec = plan 里按 interaction_id 取回（防伪造：未登记 → 按普通文本走 _judge）
  verdict_dict = JUDGE_FNS[form](spec, payload)     # §5.1-5.9 确定性判定器注册表
  → 统一产出与 _judge 同构的 {verdict, misconception, error_move, uptake, confidence, evidence_text}
  → 直接进 _on_attempt 既有分流（main.py:915-1314）：detour > converging > placement > 出口短路 > 判答
兜底线：判定器异常（解析失败等）→ 退 message 文本走 _judge（永不白屏）；lasso/教师卡壳物料生成走 LLM 带程序校验+15s 超时。
```
**学情证据加权**：`record_step_outcome`（main.py:2162-2248）软权重表加 form 维度列（§5.0 权重表），`_update_mastery` 本体（student_router.py:2867-2933）零改动，只在调用处传 weight——**掌握度更新第一次区分「会」与「猜对」**。

---

## 6. 统一交互信封协议（消息协议，向后兼容）

### 6.1 下行（SSE `event: card`，走 messageModel.js:116-121 mergeCardInto 既有路径，归约零改动）

```jsonc
{
  "type": "card",
  "data": {
    "card_type": "socratic_interaction",       // 统一信封（沿 socratic_* 命名族）
    "session_id": "…", "step_no": 3,            // reading/planning 阶段 step_no=0
    "interaction_id": "ix_01J8…",               // 幪等键（学情事件防重，沿 client_msg_id 口径）
    "form": "assemble", "move": "elicit",
    "stage": "guiding",                         // 供前端上下文文案
    "prompt_lead": "把这一步的变形拼出来",       // 卡片头部引导语
    "spec": { /* §5 各形式私有协议 */ },
    "allow_text_fallback": true,                 // 永远允许打字回退（可及性；SocraticDetourCard 已示范）
    "allow_skip": false, "skip_label": "不知道怎么拼",
    "interaction_reason": "guiding×elicit×T1×algebra→assemble[R9]"
  }
}
```

配套新卡（非信封，独立 card_type）：
- `socratic_need_problem`：门禁卡（§9，四入口）；
- `socratic_tier_shift`：换挡宣告卡（§7.3，`{direction:"up"|"down", from, to, text}`）；
- `socratic_step_choice`：**现状协议完全保留**（kind: opener/replay/快筛/押注），仅下发语境收编。

### 6.2 上行（前端 → 后端，useChat.doSend 的 context 组装处 useChat.js:369-387 加一个透传字段，与 tutor_action 同构）

```jsonc
{
  "message": "[拼装] 2x = 10（符号面板点选）",    // 文本化摘要：历史回显 + LLM 判答兜底双用途
  "context": {
    "tutor_action": "interact",                   // 白名单新值（agent_router.py:765-772/:780-787 两处同步加）
    "tutor_session_id": "…", "tutor_step_no": 3, "client_msg_id": "…",
    "tutor_interaction": {
      "interaction_id": "ix_01J8…", "form": "assemble",
      "payload": { /* §5 各形式私有回传 */ },
      "spent_ms": 18400
    }
  }
}
```

**向后兼容四层面**：
1. 旧消息（无 socratic_interaction 卡）：前端 mergeCardInto 通用入列（messageModel.js:273-288），MessageBubble 加分支渲染，历史消息无此卡类型则零影响；
2. 旧会话（plan 无 stage/tier/interaction_history 键）：ensure_state 幂等补缺省 → 行为=现状；
3. 旧动作（attempt/hint/answer/answer_confirm/detour_skip/resume）：白名单只增 `interact` 一个值不改旧值；
4. 旧 phase 值：完全不动（stage 子键方案的意义所在）。前端未知事件静默忽略铁律（messageModel.js:185-186）覆盖一切新增事件。

---

## 7. 掌握度分层引擎（红线：不同掌握度走可观测的不同链路 + 会话中动态升降级）

### 7.1 学情信号总线 `learner_snapshot()`（放 learning_profile.py，KEEP 既有聚合服务加窄接口；VirtualME「按需取指标」）

| 信号 | 来源（全部既有） | 决策用途 |
|---|---|---|
| mastery | MasteryRecord / kp_graph.load_mastery_by_code（kp_graph.py:102-107） | 主分层输入 |
| p(L) BKT | bkt.py:49-54 should_use_bkt + :57-81 bkt_update —— **本设计正式接线**：单人累计作答 ≥20 题的 kp 用 BKT 后验替代简单 mastery（单点接入，数据达标自动生效，兑现 bkt.py:6-9 设计承诺；诚实标注：当前库中位 2 题，多数走 mastery 口径） | 主分层输入（数据达标者） |
| FSRS R/S | fsrs.py:40-44 retrievability —— **首次进引导决策**：本题相关 kp 的关联错题 R<0.6 → 「学过但正在遗忘」→ tier 强制降 1（旧掌握≠当前掌握） | 遗忘惩罚 |
| 画像 weak_top3 | learning_profile.py 既有聚合 | 命中→降一档 |
| 前置链健康度 | kp_graph.locate_gap（kp_graph.py:110-207）；A15 未对齐时 fail-open 打 `prereq_unavailable` 观测标记（不静默空转） | T0 判定+补课路径 |
| 会话内信号 | streak_independent（policy.py:113 现有计数）/ 同卡点 wrong_count / uptake 序列 | 动态升降（§7.3） |

### 7.2 分层与四档规则卡（`policy.tier_of(snapshot) -> 0|1|2|3` 纯函数 + `TIER_RULES` 常量表即规格）

分层规则（透明可单测，VirtualME Table 1 纪律）：
```python
p = bkt 后验 if should_use_bkt else mastery   # 无记录 → 0.3 保守先验（bkt.py pL0 同口径）
if R is not None and R < 0.6: p -= 0.15        # FSRS 遗忘惩罚
if prereq_gap: return 0
if p < 0.4: return 0    # T0 cold
if p < 0.7:  return 1    # T1 emerging
if p < 0.85: return 2    # T2 developing
return 3                 # T3 proficient
```

四档规则卡（每档一条可观测的不同链路——验收即对比此表逐项）：

| 维度 | T0 cold | T1 emerging | T2 developing | T3 proficient |
|---|---|---|---|---|
| 起步档（KEEP starting_scaffold policy.py:167-185） | 1 | 1 | 0 | 0 |
| reading | 三幕全走+第一幕预放示范卡 | 三幕全走 | 三幕（题型辨析可选） | 第一幕快速圈画即入 planning |
| planning 形式 | worked example 导览+selfex→cloze 骨架 | sequence（无干扰卡） | sequence（含干扰卡） | route_commit 直接押注（免排） |
| worked example | **必须**（先看懂再动手） | example–problem 对 | 卡住才给（completion） | **禁止**（expertise reversal：对熟手是噪声） |
| 提示阶梯深度 | 5 级（概念→…→bottom-out） | 4 级 | 3 级 | 2 级（点一句即收） |
| assemble 面板宽度 | 6 符号（收窄） | 8 | 10 | 12+干扰 / 无面板 free_text |
| cloze 空位数 | 1-2（多给骨架） | 2-3 | 3-4 | 不使用 |
| 前置补课提议 | 开场即提议（KEEP _opening_gate_detour）+受挫门控 | 受挫门控触发（KEEP policy.py:322-338） | 仅显式求助 | 不提议 |
| 讲解粒度（fading 三段） | 类比降负：避开术语、锚定已会前置 | 架桥：新知识锚定旧知识+定位到具体式子 | 常规讲解 | 撤架：引用一手定义、邀请批判 |
| reflecting | selfex 2 选项+回放 | selfex 3 选项+回放 | selfex 4 选项+回放+角色反转讲题 | 回放+出题预告 |
| transfer | 变式链直衔（现状出口 KEEP） | 一次出题反转（点选改条件） | 反转+批改 AI | 自由改条件（free/assemble）+批改 |

### 7.3 会话中动态升降级（显式换挡，wow W5）

`policy.band_shift(plan, *, verdict, uptake, hint_used, elapsed_ms, form) -> "up"|"down"|None`（纯函数，沿 adjust_scaffold 纪律 policy.py:191-205）：

| 信号 | 判定 | 动作 |
|---|---|---|
| 升档 | 连续 2 次 correct ∧ absorbed ∧ 零提示 ∧ 形式为生成式（assemble/cloze/annotate/errorhunt）| tier+1（封顶3）+ **socratic_tier_shift 卡显式宣告**：「这两步你都是独立做对的——下一步我只递工具，不搭架子了」 |
| 降档 | 同卡点 2 错（KEEP wrong_count）∨ hypothesis_stuck ∨ help_gate strong | tier−1 + 宣告「这步有点难，我陪你拆小一点」+ 视 gap 门控插 detour |
| 程序会概念不会 | correct ∧ selfex 错选 maps_to 项 | tier 不变，插 errorhunt 反例剧本（区分程序性/概念性掌握） |
| 猜对识别 | choice/selfex 答对 ∧ latency<2s 或依据缺失 | 不升反记 guess_flag，追加 probe_cause（R18 防猜对即通过） |
| gaming 检测 | hint 连续 ≥3 未 take-up（可审计模式匹配，CoMeT 纪律） | **改形式不供提示**：R19 转 cloze/assemble |

- tier 变化必须走 `policy.transition_tier()` 纯函数（夹逼 0..3 + 写 `plan.tier_state.history[{tier,reason,round}]`），禁止散落 ad-hoc 改动；
- 换挡事件写 `LearningEvent(event_type="socratic_tier_shift", payload={from,to,reason,trigger})`（既有幂等键模式）；
- 每轮 `meta.socratic.tier` 下发；进度卡显示四档支持强度徽标（人设化文案：并肩探索/搭手架/递工具/当裁判——学生看见自己赢得的自主权）；
- `_sediment_session` 的 `_session_metrics` 加 `tier_path` 字段。

---

## 8. 误概念分支剧本库（杀手锏：每个错误打开一条专属教学分支）

V2 的假设队列（policy.py:250-316，亲读验证）只把 misconception 用作 probe 文本靶点——不同误概念的学生走同一条链。本设计升级为**剧本库**（prompts.py 常量表，零 DB 零新表）：

```python
MISCONCEPTION_PLAYS = {
  "concept":     Play(expose="selfex",     conflict="errorhunt", transfer="annotate",
                      note="概念冲突必须用学生自己的话推出矛盾，禁止直接宣讲定义"),
  "formula":     Play(expose="cloze",      conflict="errorhunt", transfer="assemble",
                      note="公式错先重写（填空逐项重建），再在应用中验证"),
  "calculation": Play(expose="assemble",   conflict="errorhunt_stuck", transfer="assemble",
                      note="计算错不问为什么，直接重算执行；conflict=教师卡壳剧场 W4"),
  "logic":       Play(expose="sequence",   conflict="errorhunt", transfer="sequence",
                      note="逻辑错让他重排推理链；错解找错定位推理断点"),
  "reading":     Play(expose="annotate",   conflict="restate_check", transfer="annotate",
                      note="审题错回题干重圈；复述反转再核对一遍"),
}
```

推进规则（`policy.play_next(plan, step_no)` 纯函数，消费现有假设队列状态）：
- 同一假设第 1 轮 → expose 形式（`mark_probe_unresolved` 计数 KEEP policy.py:295-302）；
- 第 2 轮仍未排除（`hypothesis_stuck`，HYPOTHESIS_STUCK_ROUNDS=2 现有阈值 policy.py:246-247）→ conflict 形式（R15）——**教师卡壳剧本**：`CHALLENGE_STUCK` prompt 要求 AI **引用学生原式**沿其错路继续演 2-3 行，问「我这么接着算对吗？」；学生喊停的瞬间即诊断完成——AI 从不宣布「你错了」，学生的纠错行为本身是证据（uptake 判定沿 CoMeT「瞄准」口径）；
- 排除后（答对，`resolve_hypotheses` KEEP policy.py:305-310）→ 该步结束前插 transfer 形式快检一次。

**跨会话沉淀（不建新表）**：`_sediment_session`（main.py:3021-3122 KEEP 五动作）扩展第六动作——把本会话被 conflict 剧本排除的误概念写入错题记录 error_analysis 既有回填通道（`_async_error_analysis` 现有 create_task 路径）——下次同 kp 出错时 `_teaching_context` 薄弱块天然带上历史误概念，喂 expose 形式的选项生成（Eedi 式：错项=他的历史误概念）。零新表，闭环成立。

---

## 9. 题目门禁：无题不引导（红线 4，前后端责任）

### 9.1 后端主闸 `_problem_gate`（socratic_solver 新函数，`run()` 进 `_new_problem` 前置，改造现 main.py:221-241 的回落逻辑为正向闸门）

```
输入：question 文本 + image_file_ids
① image_file_ids 非空 → PASS（图即题目；上传讲解能力 KEEP，门禁放行——读题圈画在原题图上进行，体验升级）
② 确定性出题意图检测（出一道/来一道/给我找一道/出个题/考考我 + 知识域词，共享常量 GENERATE_INTENT_RE）→ ROUTE_TO_QUIZ
   转告 smart_quiz 出题（KEEP 能力映射）——「引导我解一道二次函数题」的正确归宿是「先出题」，
   出完题题卡上带「带我一步步解」按钮回流 socratic（题干随消息就位，门禁 PASS）
③ 确定性题干特征打分（零 LLM）：设问词（求/证明/计算/判断/是否/多少/取值/范围）+2；
   数学记号（=、<、>、^、√、分数线、坐标括号）+2；结构词（已知/设/若/如图）+1；长度≥12字 +1
   —— 分数 ≥4 → PASS
④ 分数 <4 → LLM 轻判（意图四分类 solve/ask_concept/request_problem/chat，10s 超时按 NEED_PROBLEM——
   宁可多问一句，绝不无题引导）；ask_concept/chat → NEED_PROBLEM
⑤ NEED_PROBLEM → 不建 TutorSession，下发门禁卡：
```

```jsonc
{ "card_type": "socratic_need_problem",
  "entries": [
    {"kind":"upload","label":"📷 拍照上传题目","action":"trigger_upload"},
    {"kind":"type","label":"⌨️ 把题目打出来","action":"focus_input"},
    {"kind":"pick","label":"📚 从题库挑一道（按薄弱点推荐）","action":"open_kp_picker"},
    {"kind":"quiz","label":"🎲 让 AI 出一道再带我解","action":"route_quiz"} ],
  "hint": "把题目给我，我才能带你解——拍照、贴题、选题、AI 出题都行" }
```

### 9.2 路由层配合（单一事实源）

`kernel/router.py:439-464` L0 强意图直通分支（亲读验证过的审计事实）：**直通保持**（意图识别不背锅），但追加：① 出题意图命中 `GENERATE_INTENT_RE`（从 socratic_solver.parsing 导入共享常量，两处不各自维护）→ 改派 `smart_quiz`；② pinned 技能回落处 `_has_task_substance`（router.py:82-94）升级为调 problem_gate。**门禁放最后一道也是唯一可信的一道**（入口分散在建议卡/深链/自由输入三处，与其每处堵，不如技能入口单点闸）。

### 9.3 前端责任（三个无题入口两步化；前端不做拦截判定，只改入口语义，避免双端规则漂移）

| 入口（现状亲读验证） | 改造 |
|---|---|
| `frontend/src/components/chat/SuggestionsGrid.vue:61`「引导我攻一下薄弱点」 | 改「围绕薄弱点出一道，带我一步步解」→ 先走 smart_quiz 出题 → 题卡带「带我解这道」按钮回流 |
| `SuggestionsGrid.vue:74`「引导我解一道二次函数题」 | 同上（出题意图 → smart_quiz → 回流） |
| `DialogView.vue:682-686` kp 深链「请围绕知识点出一道题并用引导式带我解」 | 拆两步：先出题（smart_quiz），题卡上引导入口——不再把出题意图发给解题技能 |
| need_problem 卡四 action | DialogView/DualView 双视图同步承接（沿 onTutorAction 双处同步纪律） |

**验收含义**：门禁未过 → `TutorSession` 零创建（DB 断言）；会话粘连路径（active/动作）不受闸门影响——只有「无会话且无题干」的 `_new_problem` 路径过闸。

### 9.4 A15 编码对齐修复（上一轮遗留，本轮必做 P0）

上一轮模拟学生实测 `detour_trigger_rate=0` 的根因（DESIGN §10.3 第三批）：kp_prerequisites 边表 SET-/HS-/DR- 码与 knowledge_points MATH-G 码两空间未对齐 → locate_gap 零邻接（kp_graph.py:139-148 亲读验证：zero_adjacency ERROR 告警+降级）。修复：
1. `scripts/seed_kp_prerequisites.py` 补码映射表，seed 后自动跑 `assert_code_alignment`（kp_graph.py:210-225，覆盖率 <100% fail 阻断）；
2. 服务启动时执行一次校验，覆盖率 <100% → ERROR 结构化日志 + `/health` 附带字段（不阻断服务，监控可见）；
3. tier 推导对 prereq 源 fail-open 并打 `prereq_unavailable` 遥测标记（空转可观测而非静默）。
**验收：A15 修复后模拟学生回归 `detour_trigger_rate > 0`**。

---

## 10. 惊艳点清单（8 条，每条可被独立验收）

| # | 惊艳点 | 一句话体验 | 独立验收方式 |
|---|---|---|---|
| **W1** | **零等待·先动笔开场** | 题一发出 <5s 就拿到圈画/分拣任务（不等 95s 求解），第一动作是划条件不是选选项 | e2e：发题到首卡耗时 <10s（计时断言，对比 A14 基线 95~108s）；首卡 `form ∈ {annotate, triage}` 且 `card_type=="socratic_interaction"`（红线 a 机器验证）；同会话开场两轮内 `socratic_step_choice` 零出现 |
| **W2** | **复述-批改反转** | AI 复述题意故意读错一处，学生划出错句——检查理解变成抓老师把柄的游戏，学生从被检查者翻转为检查者 | 单测：PORTRAIT 产物含程序注入的错误且位置可判定（RESTATE_ERROR_KINDS 抽样可复现）；e2e：第二交互 form==restate_check；学生划错位置时追问指向该处；每会话掺错 ≤1 次有断言 |
| **W3** | **押注路线** | 拆解末两条可行路线让学生押哪条走得通再实走——预测承诺让投入翻倍，「先赢一盘再开打」 | 单测：planning 通过必含 plan.wager 记录；押错者实走后收到「回看你的押注」话术；押注 choice 必跟理由点选（R8 断言）；干扰卡入列产生 hypotheses 记录 |
| **W4** | **教师卡壳** | 学生计算错第 2 轮，AI 沿学生的原式一本正经继续算两三行问「我接着算对吗」——学生喊停的瞬间就是诊断完成的瞬间 | 单测：calculation 假设 stuck → 下一交互 form==errorhunt(剧场) 且物料含学生原式片段（CHALLENGE_STUCK 程序校验断言）；学生定位行 id 判定确定性；模拟学生回归：该分支触发率 >0 |
| **W5** | **换挡看得见** | 「这两步你独立拿下，我把架子撤了」——掌握度升降被宣告成学生的荣誉/台阶，而非后台黑箱 | 单测：tier_state.history 每次变化必伴随 socratic_tier_shift 卡下发（一一对应断言）+ LearningEvent(socratic_tier_shift) 存在；meta.socratic.tier 全程可观测；构造连对 2 步场景三重断言（事件+宣告文本+档位变化） |
| **W6** | **思维轨迹回放** | 复盘不是套话总结，而是本会话真实数据的攀登路线图：哪步卡过、哪次提示救了你、你自己纠正几次+图谱点亮+FSRS 复习排期 | 单测：回放卡数据与 plan.steps 的 wrong_count/uptakes/scaffold 历史/hypotheses 逐字段一致（生成函数输入即这些字段，禁止 LLM 编造）；无会话数据时该块不渲染（禁套话有测试）；FSRS 排期日数与 fsrs.days_until 一致 |
| **W7** | **出题反转·当老师** | 结尾不是「再做一道」，而是学生改一个条件让题变难、AI 真实重解、学生用找错批改 AI——ICAP Constructive 顶点 | 单测：改条件后触发真实重解（新 _solve_verified 调用记录，解法结构变化）；学生批改判定入 LearningEvent(socratic_transfer)；不改条件直接进既有 variant 链的旧路径仍通（举一反三不回退） |
| **W8** | **形式随心而变，永不成流水线** | 这步圈画、那步拼积木、错后找错、熟手直接写——同一道题换个人做，链路形态完全不同 | 回放断言：同会话 interaction_history 无连续 3 同形式（R20）且 ≥4 种形式出现；模拟学生双 persona（T0 vs T3）同题重跑 form 序列显著不同（sim 回归断言分布分化）——分层可观测的直接证明 |

验收官统一核查入口：`meta.socratic.interaction.reason`（每步形式决策理由）+ `meta.socratic.tier` + 各 wow 的断言测试（§13 验收矩阵）。

---

## 11. Brownfield 映射与既有能力保护

### 11.1 能力映射决策表（KEEP > ADAPT > REPLACE > REMOVE，逐项）

| 本设计概念 | 现有实现（亲读证据） | 决策 |
|---|---|---|
| 阶段子键 | policy.py:24-31 五常量 + plan JSONB | **ADAPT**：phase 不动，加 stage 键+LEGAL_FORMS_BY_STAGE，零 schema 改动 |
| 交互形式选择器 | 无同能力实现（policy.py 全文无 form/interaction 字样，亲读验证） | **CREATE**：interactions.py 新文件（纯函数，与 policy 同层同纪律，非平行内核） |
| 判定网关 | _judge sympy 快速通道（main.py:3861-3883）+ 15s 超时纪律（:3917-3957） | **ADAPT**：sympy 逻辑抽 mathcheck.py 公共函数；确定性判定器产物与 _judge 同构，下游分流零改动 |
| 统一交互信封 | card 通道（messageModel.js:116-121）+ context 透传（useChat.js:369-387）+ SocraticDetourCard 卡内作答样板（:23-35） | **ADAPT**：传输层零改动，加一个 tutor_action 值+一个 context 键 |
| 掌握度分层 | starting_scaffold（policy.py:167-185）+ _teaching_context（main.py:2107-2160） | **ADAPT**：learner_snapshot 消费同源数据；starting_scaffold 保留为 tier→档位查表输入 |
| BKT / FSRS | bkt.py:49-81 预留接口 / fsrs.py:40-44 | **ADAPT（首次消费）**：tier 合成处单点接入，数据达标自动生效 |
| 误概念剧本 | hypotheses 队列（policy.py:250-316）+ probe 追问 | **ADAPT**：队列 KEEP，MISCONCEPTION_PLAYS 挂 prompts.py 常量（零新表） |
| 门禁 | USER_QUESTION_DETECT_RE 仅回落用（main.py:229-241） | **ADAPT**：升级为正向闸门 _problem_gate |
| 求解并行 | _solve_verified 串行（main.py:287-295） | **ADAPT**：asyncio.Task 编排改造，求解内核零改动 |
| 泄题防线 | find_leak 滑窗+重生成+零泄露兜底（main.py:4004-4181） | **KEEP 整体继承**：所有新交互物料（errorhunt 错解/sequence 卡/selfex 选项/portrait 误读）过同一管线 |
| 预算/bypass/退层 | round_budget 8 轮（policy.py:55）+ bypass（:380-397）+ DETOUR_MAX_DEPTH（:61） | **KEEP**：interact 计入 bump_round 同一预算；bypass/预算出口语义不变 |
| 选项卡 socratic_step_choice | main.py:513-530 单发 + 前端渲染 + 历史回点重放（:569-620） | **KEEP 组件与协议、收编下发权**：仅 R5/R8/快筛语境下发，硬编码路径删除 |
| detour/placement | main.py:2654-2850 / :1846-2105 | **KEEP**：分流与回原步语义不变；检验题形式随 tier 升级（cloze/assemble 嵌 detour 卡）；placement 触发点挪到求解就绪后（更准） |
| 图形渲染 | figures.py + figure_renderer.py + 限帧 + _describe_original_figure | **KEEP + 扩展**：渲染零改动；annotate 复用同一数据源叠加点选层（命中半径后端下发） |
| 五档脚手架 | policy.py:35-51 + adjust_scaffold（:191-205） | **KEEP**：档位管提示深度、形式管作答通道，正交互馈（档2=cloze 天然同构） |

### 11.2 既有能力不回退清单（硬约束，逐条保护承诺）

1. **举一反三（变式链）**：transfer 是 variant 链的前置增强不是替代——完成卡四出口（SocraticCompleteCard.vue:63-69）KEEP，新增第五出口「考考 AI」；不改条件直接进变式链的旧路径必须仍通（W7 验收项）；
2. **错题本**：`_record_attempt_error → _upsert_error_record`（main.py:1448-1490）零改动——interact 判答产物同构 verdict 自然流入；FSRS 排期照旧；错因归因从 LLM 猜测升级为确定性编码（errorhunt/selfex 双判定直写）；
3. **双师课堂（DualView）**：onInteraction 与 onSocraticChoice 同款双视图同步纪律（DualView.vue:1596-1624 分流不变），交互卡在 DualView 同样渲染；need_problem 四 action 双处承接；
4. **上传题目讲解**：image_file_ids 透传（agent_router.py:860-871）KEEP；门禁对带图消息直接 PASS；读题圈画在原题图上进行（体验升级而非降级）；
5. **V2 全部测试资产**（test_socratic_v2.py 100 项 + sim_student + 前端两套）：分流/预算/泄题/bypass/假设轮转行为不变 → 存量断言应全数通过；确需触碰的断言（如开场选项相关）在改造 PR 内同步更新并注明。

### 11.3 防套表声明

**零新表**。全部新状态落 plan JSONB（ensure_state 幂等新键：stage/tier_state/interaction_history/wager/reading/replay/form_features_disabled）；误概念剧本是 prompts.py 常量；跨会话误概念走错题 error_analysis 既有回填通道；观测走 LearningEvent 既有幂等键模式（新增 event_type：socratic_tier_shift / socratic_transfer，结构不变）。TutorSession/KpPrerequisite/MasteryRecord/ErrorRecord/LearningEvent 全部复用。

---

## 12. 文件级实施拆分

### 12.1 后端（services/api）

| # | 文件 | 任务 |
|---|---|---|
| B1 | `app/skills/socratic_solver/interactions.py` **新增** | FormDecision 数据类；choose_form 规则引擎（R1-R21 顺序匹配+LEGAL_FORMS_BY_STAGE）；JUDGE_FNS 判定器注册表；决策表常量；选择题恰当边界成文（docstring） |
| B2 | `app/skills/socratic_solver/ix_judge.py` **新增** | 九种形式确定性判定器（annotate F1/命中区域、triage 逐卡、restate id、sequence 偏序 DAG、assemble sympy+分叉定位、cloze 逐空、errorhunt 双判定、selfex 查表、route 记录）→ _judge 九字段同构产物；interaction_id 防伪取回 |
| B3 | `app/skills/socratic_solver/mathcheck.py` **新增** | 从 main.py:3861-3883 抽出 extract_math_expr+sympy 等价比较为公共函数（KEEP 语义函数级搬移，judge 与 assemble/cloze 共用） |
| B4 | `app/skills/socratic_solver/ix_materials.py` **新增** | 交互物料生成（annotate targets 轻标 5s 超时/词表兜底、triage 切分+truth 标注降级两栏、sequence 切片改写+干扰卡、assemble 面板 spec、cloze 挖空、errorhunt 错解+教师卡壳含程序校验、selfex 选项、portrait 掺错注入），全部带 find_leak 审查与 fail-open 默认集 |
| B5 | `app/skills/socratic_solver/policy.py` 修改 | stage 常量与 get/set_stage、advance_reading_stage、TIER_RULES 常量、tier_of/transition_tier/band_shift、play_next（剧本推进）、wager 记录、gate_reading_passed；ensure_state 幂等新键；build_meta_socratic 扩 form/form_reason/move/tier/stage 五字段（:448-471 KEEP 语义） |
| B6 | `app/skills/socratic_solver/prompts.py` 修改 | 新模板族：READING_MARK/PORTRAIT_*(画像+掺错注入)/PLANNING_SLICE/ROUTE_COMMIT/GUIDE_STEP_MOVE(改造 GUIDE_NEXT_STEP 注入 InteractionSpec)/CHALLENGE_STUCK/ERRORHUNT_BUILD/SELFEX_ASK/REFLECT_REPLAY(程序化数据输入)/TRANSFER_POSE/PROBLEM_GATE_TEXT；MISCONCEPTION_PLAYS 常量表+RESTATE_ERROR_KINDS；JUDGE_SYSTEM/JUDGE_USER 加 {interaction_block} 占位（结构化作答的文本化描述）；现状五档族/判答/detour/KC 模板 KEEP |
| B7 | `app/skills/socratic_solver/main.py` 修改 | ① run() 前置 _problem_gate（含 ROUTE_TO_QUIZ/NEED_PROBLEM 卡）；② _new_problem 拆 _gate_and_open（门禁+session 先建+start 卡+reading 第一幕即发）与求解后台 task 化；③ 新 _on_interact 判定网关（ix_judge→同构 verdict 进 _on_attempt）；④ _emit_opening_guide 重写为 reading 三幕（删除 :513-530 选项单发；_on_correct 尾部 :1430-1446 固定选项改 choose_form）；⑤ planning/reflecting/transfer 处理器（reflecting 插 converging 分支 :1358-1382 前；transfer 挂完成卡第五出口）；⑥ KC/mastery_baseline/起步档/detour 门控/placement 挪到求解 await 点；⑦ wrong/partial 追问出口挂 choose_form+剧本；⑧ _teaching_context 注入 tier+剧本上下文；⑨ _sediment_session 第六动作（误概念沉淀）+tier_path；⑩ detour 检验题形式随 tier |
| B8 | `app/gateway/agent_router.py` 修改 | tutor_action 白名单两处（:765-772/:780-787，亲读验证）各加 "interact"；tutor_interaction 透传进 socratic_solver params |
| B9 | `app/gateway/kernel/router.py` 修改 | :439-464 L0 直通前查出题意图（共享 GENERATE_INTENT_RE）→ 改派 smart_quiz；_has_task_substance（:82-94）升级调 problem_gate |
| B10 | `app/services/learning_profile.py` 修改 | learner_snapshot() 窄接口（mastery+BKT+FSRS+weak+gap 四源聚合，60s 缓存沿用） |
| B11 | `app/services/bkt.py` 修改（小） | bkt_update 加 evidence_weight 可选参（pT 按权重缩放，接口预留已就绪）；should_use_bkt 接进 snapshot |
| B12 | `app/gateway/student_router.py` 修改（小） | _update_mastery 支持 evidence_weight 透传（KEEP 现有公式 :2867-2933） |
| B13 | `app/skills/smart_quiz/main.py` 修改（小） | 出题卡 payload 增 guide_hook 字段（「带我一步步解」按钮回流 socratic，题干就位） |
| B14 | `scripts/seed_kp_prerequisites.py` 修改 | A15：SET-/HS-/DR- ↔ MATH-G 码映射表+seed 后自动 assert_code_alignment；启动检查+ /health 字段 |
| B15 | 测试 | 新增 `tests/test_sgv3_interactions.py`（选择器 R1-R21 逐条+判定器九形式各≥3 例含边界）、`test_tier_engine.py`、`test_problem_gate.py`；扩 `test_socratic_v2.py`（reading 流/换挡/门禁兼容）；扩 `test_socratic_sim_student.py`（三 persona 断言 form 分布随 tier 分化、开场无选项卡、calculation persona 必触剧场、detour_trigger_rate>0） |

### 12.2 前端（frontend）

| # | 文件 | 任务 |
|---|---|---|
| F1 | `src/components/chat/SocraticInteractionCard.vue` **新增** | 统一交互卡壳：form 分发子组件+prompt_lead+reason 徽标+打字回退入口+跳过（沿 SocraticDetourCard 结构纪律：props.card 防御判空+emit 上行） |
| F2 | `src/components/chat/interaction/` **新增目录** | `AnnotateCanvas.vue`（tokens 划选+figure 点选+image lasso 三模式）、`TriageBoard.vue`（三栏分拣+拖拽/点选降级）、`RestateCheck.vue`（句列表挑错）、`SequenceBoard.vue`（排序+干扰卡弃置区，pointer events+点选排序降级，不强依赖 HTML5 DnD）、`ExprAssembler.vue`（槽位+符号面板+token 栈→latex 线性化双发）、`ClozeFill.vue`（逐空点选）、`ErrorHunter.vue`（行点选+错因面板）、`SelfexPick.vue`（理由选择+依据二次点击）、`RouteCommit.vue`（二选一押注+理由）——全部纯展示组件，状态本地、提交即抛 |
| F3 | `src/components/chat/messageModel.js` 修改 | socratic_interaction/need_problem/tier_shift 卡走 mergeCardInto 既有路径（card 枚举无需改）；markHistoryUsedChoices 类比扩展 interaction 已用态；PHASE_ZH 旁加 STAGE_ZH 中文名 |
| F4 | `src/components/chat/MessageBubble.vue` 修改 | 三新卡分发分支；choiceLead 保留并扩 reading/planning 语境（接后端 lead 下发——上一轮遗留 G15 一并完成） |
| F5 | `src/composables/useChat.js` 修改 | doSend 加 tutorInteraction 参数组装进 context（:369-387 单点，一个字段） |
| F6 | `src/pages/student/DialogView.vue` + `DualView.vue` 修改 | onInteractionSubmit 双视图同步承接（与 onSocraticChoice 并列纪律）；need_problem 四入口承接；kp 深链两步化 |
| F7 | `src/components/chat/SuggestionsGrid.vue` 修改 | :61/:74 两张无题引导卡改两步式（出题→带我解） |
| F8 | `src/components/chat/SocraticCompleteCard.vue` 修改 | 新增第五出口「出一道考考 AI」（四出口 KEEP） |
| F9 | `src/components/chat/SocraticDetourCard.vue` 修改（小） | 检验题区支持嵌入 cloze/assemble 子组件（打字回退保留） |
| F10 | 测试 | 新增 `test/socraticV3Interaction.test.ts`（信封归约/回传/已用态）；扩 `useChat-tutorContract.test.ts`（tutor_interaction 透传）；扩 `e2e/demo-seed-verify.mjs`（W1 计时+首卡 form 断言、门禁卡、tier_shift 卡、开场两轮无 choice） |

### 12.3 实施顺序（依赖序，每阶段独立可验收可回退）

```
P0 地基与门禁（独立可上线）：
   B14(A15 修复) → B5(policy stage/tier 骨架) → B1+B2+B3(选择器+判定+mathcheck 纯函数)
   + B7①/B8/B9 + F5/F7 + e2e 门禁断言 —— 立刻根治「无题也引导」+detour 空转
P1 开场换血（红线 a/b 主战场）：
   B7②④+B4(annotate/triage/restate 物料)+B6(reading 模板) + F1/F2(Annotate/Triage/Restate)/F3/F4
   + 求解并行 —— W1/W2 解锁；首交互 <5s
P2 形态库主力：
   assemble+cloze（B2/B4+F2 对应组件）→ sequence → route_commit —— W3；免打字 ≥6 种达标
P3 分层引擎全量：
   B10/B11/B12+B5(tier_of/transition/band_shift) + F4(tier_shift 卡) —— W5/W8；
   TIER_RULES 全表启用+证据权重表
P4 误概念剧本+教师卡壳：
   B6(剧本常量+CHALLENGE_STUCK)+B7⑦+F2(ErrorHunter) —— W4
P5 复盘与迁移：
   B7⑤⑨+B6(REFLECT/TRANSFER)+F2(SelfexPick 已在 P2)/F8 —— W6/W7
P6 全量回归与验收：
   B15/F10 全量 + sim_student 三 persona + e2e + 浏览器截图四态 —— 验收矩阵全绿
```

每形态独立熔断开关（`plan.form_features_disabled`）：新形态故障可单形态熔断退 free_text，不阻塞整链路。

---

## 13. 验收矩阵（红线逐条 + 核心行）

| # | 验收项 | 断言 | 手段 |
|---|---|---|---|
| A1 | **红线 a：开场不是选择题** | 新会话前两轮事件流：socratic_step_choice 零出现；存在 socratic_interaction 且 form∈{annotate,triage,restate_check,selfex} | 单测+e2e 事件序列断言 |
| A2 | **红线 b：全链路无硬编码形式** | main.py 全部交互下发点经 choose_form（代码审阅+grep 断言 card_type 下发点）；同会话无连续 3 同形式；无规则命中默认 free_text 非 choice | interaction_log 回放+grep |
| A3 | **免打字 ≥4 种且真实切换** | 9 种形式 spec/payload/判定器单测全过；sim 回归同会话 ≥4 种形式出现；不同 tier form 序列显著分化 | test_sgv3_interactions+sim |
| A4 | **掌握度分层可观测** | T0 vs T3 同题：起步档/example 取舍/面板宽度/讲解粒度逐项不同（对照 TIER_RULES 表断言物料参数）；tier_shift 事件存在 | LearningEvent 聚合+并排录屏 |
| A5 | **会话中动态升降级** | 构造连对 2 步：tier_shift 事件+宣告文本+档位变化三重断言；同卡点 2 错：降档+宣告 | 单测+e2e |
| A6 | **无题不引导** | 「引导我解一道二次函数题」→ 出题回流卡或 need_problem 卡，TutorSession 零创建（DB 断言）；三前端入口两步化；上传图片照常进链 | test_problem_gate+路由单测+e2e |
| A7 | **学情数据被消费** | BKT（should_use_bkt 路径）、FSRS（retrievability 进 tier+days_until 进回放）、weak_top3、prereq_chain 在 learner_snapshot 与 reflecting 各有调用点（代码+遥测双证）；detour_trigger_rate>0（A15 后） | 代码审阅+sim 回归 |
| A8 | **既有能力不回退** | 举一反三 variant 链、错题本自动收录、DualView 承接、上传题图讲解、hint/answer/bypass/预算出口全部回归通过 | test_socratic_v2.py 100 项+新增+前端两套 |
| A9 | **防泄题不弱化** | 交互物料（portrait 掺错/sequence 卡/errorhunt 错解/selfex 选项）全部过 find_leak 单测 | test_sgv3 扩 |
| A10 | **首答延迟** | 门禁过审 → 首个交互卡到达 <5s（对比 A14 基线 95~108s）；题解后台并行，planning 前就绪率 >95%（遥测） | e2e 计时+遥测 |
| A11 | **向后兼容** | 旧会话打开行为=现状（stage 缺省）；旧消息渲染无错；白名单旧值全保留 | 存量测试+手工回归 |
| A12 | **wow 逐条** | §10 表 W1-W8 各自验收列 | 每条独立断言 |

---

## 14. 风险与回退

| 风险 | 缓解 |
|---|---|
| 求解 task 化后断流（学生 reading 中途关闭） | session 已 commit（plan.solve_pending）；求解结果由 task 兜底写回；reading 应答回来 task 未完成→status 诚实等待，超时走 degraded（KEEP DEGRADED_TEXTS）——不用假进度 |
| annotate targets 轻标 LLM 失败 | 确定性降级：token 划选模式（纯程序化分词+规则词表匹配「已知/求/若」），5s 超时切换 |
| 教师卡壳物料「不像学生的错」 | 程序校验：错路必须含学生原错误模式（hypotheses.error_move 子串），不合格重生成一次，再不合格退普通 errorhunt |
| portrait 掺错被当真 bug 投诉 | 误读仅限轻度可挑出且卡上明示「AI 复述可能有错，请挑错」；每会话 ≤1 次；挑错失败即自我修正——体验永远诚实 |
| lasso 圈画多模态判定延迟 | 15s 硬超时回落 clarification（同 _JUDGE_TIMEOUT_S 纪律）；结构化 figure 的 tap 模式全确定性不受影响 |
| 拼装器复杂度失控 | >12 token 强制转 free_text；面板是「插入」不是「自由编辑」（无光标管理）；语音 LaTeX 回填作补充 |
| 前端 9 组件工作量 | P1-P5 渐进交付；每形式独立可用（allow_text_fallback 永远在）；AnnotateCanvas 与 ErrorHunter 共用命中区域逻辑；单形态熔断开关 |
| KC 标注/A15 两条既有单点 | A15 本轮修复（B14）；tier 对 KC 失败 fail-open（保守先验兜底）；链路不断 |
| 100 项存量测试触碰 | stage 子键方案已最小化触碰；确需改的断言在 PR 内同步更新并注明 |
| 回退 | 六个 P 阶段各自独立可回退；门禁(P0)与选择器地基即使后续暂停也独立成立；零 DB 迁移=零回滚成本 |

---

## 附：现状证据索引（总设计师本轮全部亲读验证）

- `services/api/app/skills/socratic_solver/policy.py`（全文 472 行）：五常量 :24-28、五档 :35-51、ensure_state :103-130、starting_scaffold :167-185、adjust_scaffold :191-205、假设队列 :250-316（stuck 阈值 :246-247）、gap 门控 :322-371、bypass :380-397、detour 边界 :400-442、build_meta_socratic :448-471
- `services/api/app/skills/socratic_solver/main.py`：run 入口 :168-258（无正向闸门/回落逻辑 :221-241）、_new_problem :262-473（串行求解 :287-295、degraded :297-345、commit 断流保护 :418-424、KC :379-399、detour 门控 :456-468）、_emit_opening_guide :475-532（选项单发 :513-530）、历史回点重放 :569-620、_on_attempt 分流 :915-975（detour>converging>placement>出口短路>判答）、_on_correct 选项硬编码 :1430-1446、converging 分支 :1358-1382、_judge :3852-3957（sympy 快速通道 :3858-3883、15s 超时 :3917-3920）
- `services/api/app/services/bkt.py`（全文）：门槛 :49-54、更新式 :57-81；`fsrs.py`（全文）：retrievability :40-44、days_until :47-51；`kp_graph.py`：locate_gap :110-207（zero_adjacency :139-148、prefer_kp :153-164）、assert_code_alignment :210-225
- `services/api/app/gateway/agent_router.py`：白名单两处 :765-772/:780-787（亲读验证）
- `frontend/src/components/chat/messageModel.js`（全文）：applySseEvent :89-188、未知事件静默 :185-186、mergeCardInto :273-288、PHASE_ZH :383-389、已用态 :406-452
- `frontend/src/composables/useChat.js`：doSend context 组装 :329-403（:369-387）
- `frontend/src/components/chat/SocraticDetourCard.vue`（全文）：检验题 input+提交 :24-35、act/check emit 协议 :54-88
- `frontend/src/components/chat/SuggestionsGrid.vue`（实际路径，注意 proposal-interaction 引用的 `components/student/` 有误）：无题引导卡 :61/:74（grep 验证）
- 审计给定的其余事实（router.py:439-464/:82-94、DialogView.vue:682-686/:411-423、DualView.vue:1596-1624、prompts.py:430-507/:510-521/:869-893、_sediment_session main.py:3021-3122、record_step_outcome main.py:2162-2248、_update_mastery student_router.py:2867-2933、A14 基线 95~108s、A15 未对齐、test_socratic_v2.py 100 项）来自任务给定的审计材料；本轮抽查的关键点与审计一致，未逐条复核的按审计采信。
