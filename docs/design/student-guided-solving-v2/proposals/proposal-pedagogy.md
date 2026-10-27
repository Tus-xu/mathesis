# 提案 C（教学法驱动）：《先动笔，后选项》—— Move-first 苏格拉底引导链路

> 设计师视角：**教学法纯正性**。每一次追问都有明确的教学意图（move），交互形式服务于 move 而非替代它；**误概念驱动的诊断分支**是本方案的杀手锏——学生每一个错误答案不是「错了一次」，而是打开一条专属的教学分支剧本。
>
> 竞稿定位：与「工程驱动」「体验驱动」两案平行。本方案不追求组件最炫，追求的是：**打开录屏逐帧看，每一步师生交互都能说出「老师此刻为什么这样问」**——这是苏格拉底教学法的可审计形态。

---

## 0. 为什么上一轮（V2）没有惊艳到任何人——教学法三宗罪

基于现状代码亲读（证据均为工作树 V2 版）：

**罪一：move 坍缩。** V2 的每步引导虽然脚手架分了五档（`policy.py:35-51`），但学生侧的「认知动作」只有一个——**从老师给的 3 条思路里认出一条**（`socratic_step_choice`，`main.py:513-530` 单发纪律、`prompts.py:869-893` 生成契约）。按 ICAP 框架（Chi & Wylie 2014），这是 Active 层（识别），永远够不到 Constructive 层（生成、批改、自我解释）。学生全程在「玩大家来找茬」，没在解题。

**罪二：诊断不分支。** V2 已经攒出了很好的诊断数据——错因假设队列（`policy.py:250-316`：misconception × error_move 去重入队、top-1 轮转、stuck 升档），但这些假设只被用来「换一个追问角度」（probe 文本），**不同误概念的学生走的是同一条链**：都是文本追问→错因卡→再试。概念不清的学生和计算抄错数的学生，需要的教学动作完全不同（前者要反例冲突，后者要重算执行），V2 给他们的却几乎是同一句话的变体。

**罪三：教学不消费学情的「形态」。** 起步档（`policy.py:167-185`）和 teaching 上下文块（`main.py:2107-2160`）确实吃掌握度，但掌握度只改变了**文本提示的粒度**，从未改变**交互形式、worked example 的取舍、是否先补前置**这些结构性决策。审计已证实：「掌握度变化不改变交互形式」「BKT 预留未启用（`bkt.py:1-16`）、FSRS 不进任何引导决策」。

本方案的对症药：**Move-first（先定教学动作，再选形式）+ 误概念分支剧本库（诊断决定链路形态）+ 掌握度剧本分档（学情决定密度与粒度）**。

---

## 1. 学生视角走查（一条链的解剖）

以一道真实题目走一遍新链路（高中数学，二次函数含参最值，学生掌握度 0.55 = developing 档）：

```
学生：拍了一张题目照片上传（或粘贴题干）
  ↓ 3~5 秒（不等求解！）
🧑‍🏫 [annotate.problem] "题我收到了。先别急着算——把题目里的『已知条件』划出来，
    再点一下题目最终要你求的东西。"（题干 token 划选 / 原图上圈画）
学生划选了 5 段 token，漏了「对称轴在区间内」这个关键条件
  ↓
🧑‍🏫 [annotate.restatement] "我来复述一遍题意，你听听我读得对不对——
    『已知二次函数在闭区间 [1,3] 上有最大值 4，恰好……』"
    （AI 复述中**故意**把「恰好」保留而把「恒成立」改成「存在」——学生需划出错句）
学生划出了错误片段 ✓
  ↓（后台求解此刻已完成）
🧑‍🏫 [sequence] "你自己来搭解题的骨架。这 5 张卡片（含 1 张干扰卡），
    按你认为的推理顺序排一排。"（卡片由参考解自动切片）
学生排序：对称轴讨论 → 开口方向 → ★区间端点代入（错位）→ 干扰卡「直接套顶点公式」未选 ✓
  ↓
🧑‍🏫 [choice.commit + selfex] "骨架不错。现在有两条路都能讨论最值：
    A 先画草图看对称轴位置；B 直接分三类代端点与顶点。**你押哪条能走通？**"
学生押 A，并从理由面板点选「因为对称轴位置决定最值在端点还是顶点取得」
  ↓
🧑‍🏫 "好，就按你押的 A 走。第 1 步：开口方向由什么决定？把这一步的表达式拼出来。"
    [assemble] 槽位 + 符号面板（面板 = 本步所需符号 ± 2 个干扰符号）
学生拼出 a>0 时开口向上 ✓
  ↓ ……（逐步推导，每步形式由选择器决定）
某步学生答错，judge 判 misconception=formula（公式用错）
  ↓
🧑‍🏫 [errorhunt] "我按你的想法把后面两步做出来了——**你检查一下，我从哪一步开始错了？**
    找到错误再从错因面板选一个。"（误概念分支剧本：formula → 找错批注）
学生定位到错误步骤并选对错因 ✓ → 修正重做该步
  ↓ 最后一步答对
🧑‍🏫 [reflecting] "整道题拿下。回放一下你的作战轨迹：第 2 步你卡了 2 轮，
    是『区间讨论漏了边界』救回来的；第 4 步你一次拼对。你自己纠正了自己 2 次。"
    [selfex] "这道题的关键一步是哪步？为什么？"
  ↓
🧑‍🏫 [transfer] "换个玩法：这道题你改一个条件，让它变成一道**你不会做的题**，
    我来做，你来当老师批改我。"（条件点选 → AI 真实重解 → 学生 errorhunt 批改）
  ↓ 完成卡（掌握度增量 / 轨迹摘要 / 举一反三变式链衔接）
```

注意三个贯穿性事实：
1. **开场零选项**：前两个交互都是「划选/圈画」（annotate 家族），学生在读题理解阶段做的是 Constructive 层的标注与核对，不是选思路；
2. **形式在流动**：annotate → sequence → choice(押注) → selfex → assemble → errorhunt → selfex，同形式从不连用超过 2 次；
3. **每个错误都开了一条新分支**：formula 错误触发的是「找错批注」剧本，而不是「换句话再问一遍」。

---

## 2. 六阶段苏格拉底状态机（ADAPT `policy.py` 阶段常量）

### 2.1 阶段定义与迁移

```python
# policy.py 现有（policy.py:24-31）扩展为七阶段；opening/converging 保留为兼容旧值
PHASE_READING    = "reading"     # 读题理解（原 opening 的教学职责正式化 + 扩容）
PHASE_PLANNING   = "planning"    # 拆解建模（新增：思路骨架先行）
PHASE_GUIDING    = "guiding"     # 逐步推导（KEEP，语义不变）
PHASE_DETOUR     = "detour"      # 前置补课（KEEP，检验题形式升级）
PHASE_REFLECTING = "reflecting"  # 复盘反思（原 converging 的自我解释 + 轨迹回放）
PHASE_TRANSFER   = "transfer"    # 迁移衔接（新增：出题反转 + 举一反三变式链）
PHASE_WRAPPED    = "wrapped"     # 终态（KEEP）
# 兼容映射（ensure_state 幂等改写，plan JSONB 内完成，零迁移脚本）：
#   opening → reading；converging → reflecting；其余不变；DEFAULT_PHASE=guiding 不变
```

流转图（→ 为正常推进，⇢ 为降级放行）：

```
[门禁 pass] → reading ⇢(2轮未过:老师示范放行) planning ⇢(同理) guiding ⇄ detour
                       reading →(F1≥0.6 且复述挑错定位✓) planning
                       planning →(sequence 通过 + 押注完成) guiding
                       guiding(最后一步对) → reflecting →(任何回应，KEEP _on_soft_confirm 语义
                                                  main.py:881-913) → transfer → wrapped
```

**关键编排改动——求解与读题并行**（治「先等后选」）：

现状 `_new_problem` 是「求解成稿（95~108s，DESIGN §11 A14 基线）→ 才发开场」。新编排：

```
_new_problem（改造后）：
  ① 门禁 _problem_gate（§7）不过 → 发 socratic_need_problem 卡，return（不建会话）
  ② 建 TutorSession（plan={"solve_pending":True}）→ 立即 commit（复用断流三 commit 点纪律
     main.py:418-424 的既有模式）
  ③ 生成读题圈画任务（annotate.problem，见 §4.1——targets 生成只依赖题面，轻量）→ 下发
  ④ _solve_verified 启动为 asyncio.Task，挂 ctx（不阻塞 SSE return）
_followup（reading 应答到达）：
  ⑤ reading 判答 → 复述挑错（annotate.restatement）→ 题型预测（selfex，band≥developing 才有）
  ⑥ 通过 → set_phase(planning) → 此刻 await 求解 task（未完成则发 status
     "老师也在做自己的解法，你先把思路骨架排出来" + sequence 卡可以先发：
     sequence 卡物料来自 plan.steps 切片，若求解未完则先发题干侧的「粗粒度阶段卡」——
     见 §4.2 双层设计的降级路径）
  ⑦ KC 标注 / 起步档 / 开场门控 detour（main.py:367-417、:456-468）全部挪到 ⑥ 的 await 点
```

首交互延迟从 95~108s → **3~5s**（圈画 targets 的生成是轻量 LLM 调用 5s 超时，超时用确定性 token 划选模式——题干 token 化是纯程序化的，零 LLM 也能玩）。这是 wow#1 的工程基础。

### 2.2 每阶段的苏格拉底动作（move）集与 gates

| 阶段 | 教学目标 | 可用 move（Collins & Stevens 分类学裁剪） | 出口 gate | 卡住降级 |
|---|---|---|---|---|
| reading | 建立题目心理模型；暴露审题误读 | mark（引导注意·圈画）/ clarify（复述核对）/ case_classify（题型判断）/ predict（预测思路） | 圈画 F1≥0.6 且复述挑错定位正确 | 2 轮未过：老师示范圈画（model），直接放行——**读题不设门槛惩罚** |
| planning | 推理骨架先行；路线承诺 | sequence（排思路）/ commit（押注路线）/ probe（质询排序中的一条边） | sequence 正确（或 partial 2 轮内）+ 押注完成 | 干扰卡误选 → 针对该弯路 1 问后放行 |
| guiding | 逐步执行 + 即时诊断 | elicit（征答本步）/ hint_ladder（提示阶梯）/ model（worked example）/ challenge（教师卡壳）/ confirm（确认理解） | 每步 correct（KEEP 现有 _judge 分流 main.py:915-1314） | KEEP：受挫门控/显式求助/8 轮预算/退层（policy.py:319-423）全部继承 |
| detour | 补前置缺口 | model（微 worked example）+ check（检验） | KEEP：检验通过 weight=0.3 回原步（main.py:2654-2850） | KEEP：退层≤2 / 跳过强制档 3 |
| reflecting | 编码与元认知 | self_explain（自我解释）/ replay（轨迹回放·程序化）/ encode（图谱点亮+FSRS 排期） | 任何回应（KEEP _on_soft_confirm 放行语义） | 无回应/「不知道」→ 老师给示范解释，进 transfer |
| transfer | 迁移与出题反转 | problem_pose（改条件）/ critique（批改 AI 解）/ vary（变式链衔接） | 完成一次反转或点选变式出口 | 跳过 → 直接 wrapped（变式能力不回退） |

**move 先于形式的铁律**：`select_interaction()` 的第一输入是 move，第二才是 phase（§3）。move 由「学生当前信念状态与目标信念的差值」决定——同一个 guiding 阶段，学生从未开口 → elicit；开口但含糊 → clarify；开口且错了 → 先 challenge/probe 再 hint_ladder。

### 2.3 prompts 落点（新增模板，全部挂 `prompts.py` 现有资产旁）

每个模板都带 **move 显式指令段**（这是教学法可审计性的落码形态）：

```python
# prompts.py 新增（沿现有命名族 GUIDE_*，见 prompts.py:523-559 的既有结构）
READING_MARK_TASK    # move=mark：生成圈画任务引导语 + targets（已知/未知/关键限定词三类）
READING_RESTATE      # move=clarify：AI 复述题意 + 程序化掺错（错型从 RESTATE_ERROR_KINDS 抽取）
PLANNING_SLICE       # move=sequence：把 plan.steps 切成卡片文本（含干扰卡生成规则）
PLANNING_COMMIT      # move=commit：两条可走路线 + 押注引导语
GUIDE_STEP_MOVE      # move=elicit：每步征答（改造 GUIDE_NEXT_STEP，注入本轮 InteractionSpec）
CHALLENGE_STUCK      # move=challenge：教师卡壳剧本（沿学生错路走两步，引用学生原式）
ERRORHUNT_BUILD      # move=critique：按学生误概念生成含错解答（错误必须埋在学生的误概念处）
REFLECT_REPLAY       # move=replay：轨迹回放文案（输入是程序化轨迹数据，禁止编造）
TRANSFER_POSE        # move=problem_pose：改条件任务 + 可改条件点清单
SELFEX_ASK           # move=self_explain：理由选择生成（选项映射心智模型，Eedi 模式）
```

判答侧：`JUDGE_USER`（prompts.py:493-507）增加 `{interaction_block}` 占位——结构化作答的文本化描述（如「学生划选 token[12..18]=『恰好』；圈画命中：已知条件×3、未知量×1、漏：对称轴限定」），使 LLM 判答理解非文本证据。`JUDGE_SYSTEM`（prompts.py:430-491）的选项作答纪律段同步扩展为「结构化作答纪律」。

### 2.4 policy 落点

- `ensure_state()`（policy.py:103-130）幂等扩展：新增键 `band`、`band_history[]`、`interaction_history[]`（本会话已用形式的时间序列，防同形式连用）、`wager`（押注记录）、`replay`（轨迹回放的程序化快照）；旧 phase 值兼容映射（§2.1）；
- 新增 `gate_reading_passed(plan)` / `gate_planning_passed(plan)` 纯函数——阶段 gate 的唯一判定源，可单测；
- `build_meta_socratic()`（policy.py:448-471）扩展输出 `band` / `interaction`（form+move+决策理由）——**选择器决策可观测**是本方案的验收支柱。

---

## 3. 交互形式选择器：规则引擎一等公民

### 3.1 架构与签名（新增纯函数模块 `socratic_solver/interaction.py`，与 policy.py 同层、同纪律：零 IO 可单测）

```python
@dataclass(frozen=True)
class InteractionSpec:
    form: str          # annotate|sequence|assemble|cloze|selfex|errorhunt|choice|free_text
    move: str          # 本步教学动作（mark/clarify/commit/elicit/challenge/critique/...）
    judge_mode: str    # deterministic:annotate|deterministic:order|deterministic:sympy
                       # |deterministic:hit|hybrid|llm
    icap: str          # Constructive|Active（证据粒度声明，同等证据需求取更高层级）
    payload_hint: dict # 物料生成参数（面板规模/空位数/干扰卡数——band 的旋钮作用点）
    reason: str        # 决策理由（如 "guiding×formula-error×novice→cloze"），进 meta.socratic

def select_interaction(
    *,
    phase: str,                    # D1 阶段
    move: str,                     # D2 目标教学动作（第一输入）
    band: str,                     # D3 掌握度档（novice/developing/proficient/advanced）
    problem_feature: dict,         # D5 题目特征 {domain, has_figure, is_symbol_heavy, steps_count}
    last_outcome: dict | None,     # D6 上一步 {verdict, uptake, elapsed_ms, hint_used}
    interaction_history: list[str],# D6b 本会话形式时间序列（同形式连用≤2 硬闸）
    hypothesis: dict | None,       # 当前 top-1 错因假设（误概念分支的输入）
) -> InteractionSpec
```

选择器是**规则表顺序匹配，先中先得**（VirtualME 的「transparent and verifiable」铁律：规则引擎而非黑盒）。决策理由 `reason` 强制写进每条卡片的 `interaction_reason` 字段与 `meta.socratic.interaction`——验收官可以直接核对每一步「为什么是这个形式」。

### 3.2 决策表（阶段 × band 主矩阵）

| phase \ band | novice（<0.4/薄弱） | developing（0.4–0.7） | proficient（0.7–0.85） | advanced（≥0.85） |
|---|---|---|---|---|
| **reading** | annotate.problem（3 目标）+ 老师陪划 → annotate.restatement（错 1 处） | annotate.problem（5 目标）→ annotate.restatement（错 1 处）→ selfex.题型 | 同 developing，restatement 错 2 处 | 直接 annotate.restatement（错 2 处）+ selfex.思路预测（免圈画，尊重熟练者时间） |
| **planning** | **先看 worked example**（同构例 1 道，selfex 边看边解释）→ cloze.骨架（阶段卡填空） | sequence（4 真 + 1 扰）→ choice.commit 押注 + selfex.理由 | sequence（4 真 + 2 扰）→ commit | 直接 commit + 口头路线（free_text 短答或跳过） |
| **guiding 每步** | cloze（1 空 + 面板 6 符号）或 assemble（面板 5） | assemble（面板 8）或 cloze（2 空） | assemble（面板全量） | free_text / assemble 无提示面板（面板本身即脚手架，撤） |
| **guiding 错误分支** | 按误概念剧本（§6），novice 默认 model（示范）→ cloze 重做 | 按剧本，默认 challenge（教师卡壳） | 按剧本，默认 errorhunt | errorhunt / 反例对比 |
| **detour 检验** | cloze（检验题挖空） | assemble 或 cloze | assemble | free_text |
| **reflecting** | selfex（理由选择，2 选项）+ 轨迹回放 | selfex（3 选项）+ 回放 | selfex（4 选项）+ 回放 + 「你来当老师讲一遍」（free） | 回放 + 出题预告 |
| **transfer** | 变式链直接衔接（choice 三出口，KEEP） | 条件点选（choice.pose）→ AI 解 → errorhunt 批改 | 同 developing + 二次反转 | 学生自由改条件（free/assemble）→ AI 解 → errorhunt |

### 3.3 规则清单（R1–R16，规则引擎的真身）

```
R1  phase=reading ∧ move=mark ∧ has_figure      → annotate(problem, 图模式)      [W1]
R2  phase=reading ∧ move=mark ∧ ¬has_figure     → annotate(problem, 题干 token 划选模式)
R3  phase=reading ∧ move=clarify                → annotate(restatement)（AI 复述掺错，学生划错句）[W2]
R4  phase=reading ∧ move=case_classify ∧ band≥developing → selfex(题型心智模型选择)
R5  phase=planning ∧ band=novice ∧ 首见题型（kp 无 mastery 记录或 weak_hit）
    → 先 worked example（model）+ selfex(边看边解释)，再 cloze(骨架)
R6  phase=planning ∧ move=sequence              → sequence（干扰卡数 = 1 + (band 越高 +1)）
R7  phase=planning ∧ move=commit                → choice(押注，2 路线) + 强制 selfex(理由) 跟进
    ——choice 的合法使用场景①：低代价承诺 + 必追问理由 [W3]
R8  phase=guiding ∧ move=elicit ∧ is_symbol_heavy(代数变形步)
    → assemble（面板规模 = f(band)：novice 5 / developing 8 / proficient 全量 / advanced 无面板）
R9  phase=guiding ∧ move=elicit ∧ domain=geometry/函数图像 → annotate(图上点选对象)
R10 phase=guiding ∧ move=confirm（某步刚对）→ selfex(为什么这步成立)——答对必追问理由，
    防「猜对即通过」（反模式 11）
R11 wrong ∧ hypothesis_stuck（同一假设 2 轮未排除，policy.py:246-247 阈值已有）
    → 按误概念剧本换形式（§6 剧本表），禁止继续同形式文本追问
R12 wrong ∧ hypothesis.misconception=calculation → challenge(教师卡壳：沿学生错路演两步) [W4]
R13 hint 连续 ≥3 次未 take-up（gaming 信号，Baker 系列研究）
    → 强制换形式为 cloze/assemble（结构化再表达），停发文本提示
R14 同形式连用 =2 ∧ 下一候选仍是该形式 → 取决策表同档位的次优形式（形式疲劳硬闸）
R15 elapsed_ms < 2000 ∧ form∈{choice,selfex} → 判 uptake=unclear（快速连点=猜疑标记），
    下一轮强制升级为生成式形式（assemble/cloze）
R16 phase=transfer ∧ move=problem_pose → choice(可改条件点选，2-3 项) → AI 真实重解
    → errorhunt(学生批改 AI) [W7]；band=advanced 免点选直接自由改
```

### 3.4 选择题的恰当边界（正面回答硬性要求 3 的尾问）

**恰当**（choice 只在这四种语境出现，且全部不是「选思路」）：
1. **押注承诺**（R7）：两条路都可行，学生下注后才实走——预测承诺提升投入与记忆，且**必追问理由**；
2. **概念辨析**：两个易混概念（「对称轴」vs「顶点横坐标」）的区分诊断；
3. **误概念快筛**（Eedi 模式）：每个错项对应一个已知误概念，10 秒可答，错选直接入假设队列；
4. **低代价出口**：transfer 的改条件点选、完成卡出口（KEEP 现状四出口）。

**永不恰当**：开场（红线 a）；连续步骤的作答（反模式 1）；作为默认形式；答对即放行不追问（必须挂 R10）。

**本方案对现状选择题（socratic_step_choice）的处置**：保留卡组件与协议（前端 KEEP），但其下发权收编进选择器——只在 R7 押注、误概念快筛两种 move 下发，「每步 opener 单发」（main.py:513-530、:1430-1446）的硬编码路径删除。历史兼容：旧会话回放不受影响（卡片渲染读 plan.steps[].choices，保留字段）。

### 3.5 可观测性

- 每张 `soc_interaction` 卡携带 `interaction_reason`（规则号 + 维度快照）；
- `meta.socratic.interaction = {form, move, reason, icap}`（policy.build_meta_socratic 扩展）；
- 观测断言（进测试）：同会话 interaction_history 中任意连续 3 项不含相同 form（R14 硬闸）；开场首卡 form ∈ {annotate}（红线 a 的机器验证）。

---

## 4. 免打字交互协议（6 种，超出硬性要求 4 种）

### 4.0 统一信封（前后端契约，走既有通道零传输层改动）

**下发**（SSE `event: card`，messageModel.js:116-121 mergeCardInto 通用入列，零归约改动）：

```json
{
  "card_type": "soc_interaction",
  "session_id": "…", "step_no": 2,
  "interaction_id": "ix_01J8…",          // 幂等键（学情事件防重）
  "form": "assemble", "move": "elicit",
  "prompt_lead": "把这一步的变形拼出来",   // 一句话引导语（卡片头部）
  "spec": { /* 各形式私有协议，见下 */ },
  "allow_text_fallback": true,            // 永远允许打字回退（可及性，SocraticDetourCard.vue:23-35 已示范）
  "interaction_reason": "guiding×symbol_heavy×developing→assemble[R8]"
}
```

**回传**（前端 → 后端，`useChat.js` doSend 的 context 组装处 useChat.js:369-387 加一个透传字段——与 tutor_action 同构）：

```json
{ "tutor_action": "interact",
  "tutor_interaction": {
    "interaction_id": "ix_01J8…", "form": "assemble",
    "payload": { /* 各形式私有回传 */ },
    "elapsed_ms": 41200
  },
  "message": "[拼装] 2x²−4x+1=0（面板点选）"   // 文本化摘要：历史回显 + LLM 判答兜底双用途
}
```

`agent_router.py` 两处动作白名单（:765-772 与 :780-787）各加 `"interact"` 一个值；回传进入 `_on_attempt` 前先过**判定网关**（§4.7），产出与现有 `_judge` 同构的 verdict dict——**下游（假设队列、学情写、错题本、预算、bypass）零改动**（Brownfield 关键决策）。

### 4.1 `annotate` 圈点标注（两种子模式）

**spec（下发）**：
```json
{ "mode": "problem" | "restatement",
  "canvas": {
    "type": "tokens",                       // 题干/AI 复述分词结果（后端程序化分词）
    "text": "已知二次函数 f(x)=x²−2ax+3 在 [1,3] 上…",
    "tokens": ["已知","二次函数","f(x)=x²−2ax+3","在","[1,3]","上", …]
  } | { "type": "figure",                   // 复用 F13 figure 渲染底座（figures.py + figure_renderer.py）
        "figure_params": { /* 既有图形帧参数 */ },
        "hit_regions": [ {"id":"r1","kind":"point","x":2,"y":1,"radius":0.35} ]
      },
  "targets_hint": ["已知条件","要求的量","关键限定词"],   // 任务说明（不下发答案位置）
  "n_expected": 5
}
```
targets（标准答案位置）**不下发前端**，留在 plan（`plan.reading.targets`）供判定——与 V2 「选项第 1 项正确但不下发」同款防作弊纪律（prompts.py:868 注释）。

**payload（回传）**：`{"selected_tokens": [[12,18],[31,35]], "hit_regions": ["r2"], "elapsed_ms": …}`

**判定 `judge_annotate`（deterministic:annotate）**：
```
命中集 S = 学生选中区间 ∪ 命中区域；标准集 T = targets
precision = |S∩T|/|S|；recall = |S∩T|/|T|；F1 = 2PR/(P+R)
F1 ≥ 0.9 → correct；0.5 ≤ F1 < 0.9 → partial（追问漏掉的那类：漏「限定词」→ 指向性 mark）
F1 < 0.5 → wrong + misconception=reading（审题误读直接入假设队列）
restatement 模式：定位到预埋错误句 → correct；定位到正确句 → wrong +
  misconception=reading（学生没听出错误=自己的理解同款偏差，这是复述反转的诊断价值）
```

### 4.2 `sequence` 步骤排序

**spec**：
```json
{ "cards": [ {"id":"c1","latex":"讨论对称轴 $x=a$ 与区间 $[1,3]$ 的位置关系"},
             {"id":"c2","latex":"按位置分三类求最值"} , …
             {"id":"d1","latex":"直接套顶点公式（不讨论位置）"} ],   // d* = 干扰卡（is_distractor 不下发）
  "slots": 4, "note": "有 1 张卡是弯路，不需要放进去" }
```
卡片由 `PLANNING_SLICE` 从 plan.steps 程序化切片（assertion+reason 压缩成 12-26 字），干扰卡由 LLM 按「本步常见弯路」生成（沿 STEP_CHOICES 的弯路纪律 prompts.py:882-884，但产物从「选项」变「卡片」）。

**payload**：`{"order": ["c3","c1","c2","c4"], "distractors_used": []}`

**判定 `judge_sequence`（deterministic:order）**：
```
一题多解：plan.planning.dag 预生成偏序（各步间的先后约束）；合法全序数 >1 时按 DAG 判
位置全对（含干扰卡不选）       → correct
最长正确前缀 k<n ∧ 干扰未选     → partial（对第 k+1 张卡发 probe：质询其前驱边）
误选干扰卡                     → partial + 该干扰卡绑定 misconception（弯路→误概念映射表）
全错                           → wrong + misconception=logic
```

### 4.3 `assemble` 表达式拼装

**spec**：
```json
{ "template_latex": "\\frac{□}{□} = □",          // 结构框架（分式/根号/指数层级可视化槽位）
  "slots": [ {"id":"s1","accepts":"expr"}, {"id":"s2","accepts":"expr"}, {"id":"s3","accepts":"expr"} ],
  "palette": [ {"t":"2a","latex":"2a"}, {"t":"a^2","latex":"a^2"}, …
               {"t":"\\sqrt{a}","latex":"\\sqrt{a}"} ],   // 本步所需符号 ± 干扰符号（数量=band 旋钮）
  "palette_note": "点选拼装，也可以改用键盘" }
```
**payload**：`{"slots": {"s1":["2","a"], "s2":["1"], "s3":["a","^","2"]}}` → 前端负责拼成 LaTeX 串回传 `{"expr_latex":"\\frac{2a}{1}=a^2"}`（双发防前端拼装歧义）。

**判定 `judge_assemble`（deterministic:sympy → hybrid 兜底）**：
```
复用现有 sympy 快速通道：把 main.py:3861-3883 的 extract_math_expr + 等价比较逻辑
抽为公共函数 app/skills/socratic_solver/mathcheck.py（ KEEP 语义、函数级搬移，judge 与 assemble 共用）
sympy 等价 → correct；不等价 → 组装串喂 LLM 判（hybrid，15s 硬超时沿 main.py:3917-3957 纪律）
超时/解析失败 → 按 message 文本走既有 LLM 判答（文本化摘要这时派上用场）
```

### 4.4 `cloze` 填空模板（faded worked example）

**spec**：
```json
{ "body_latex": "开口方向由 $a$ 的符号决定：$a$ $□_1$ 0 时开口向 $□_2$",
  "blanks": [ {"id":"b1","answer_kind":"relation"},      // > < ≥ =
              {"id":"b2","answer_kind":"word"} ],        // 上 下
  "palette_by_blank": {"b1":[">","<","≥","≤","="], "b2":["上","下"]} }
```
由 worked example 自动挖空生成；**空位数随 band 递增**（novice 1 空 → developing 2 空 → …），这是认知负载 fading 的直接实现（调研 §二.3）。

**payload**：`{"blanks": {"b1":">", "b2":"上"}}`

**判定 `judge_cloze`（deterministic:sympy/精确）**：逐空判定；全对 correct；部分对 partial 且**空级诊断直接入假设队列**（`record_hypothesis` 的 misconception 用空位绑定的错因类型）——填空是天然的逐诊断点作答形式。

### 4.5 `selfex` 自我解释选择

**spec**：
```json
{ "stem": "为什么这一步要先讨论对称轴与区间的位置关系？",
  "options": [ {"text":"最值取在端点还是顶点，取决于对称轴在不在区间内",
                "correct": true},
               {"text":"因为顶点公式比端点代入简单",
                "maps_to": {"misconception":"concept","note":"把程序简便当因果"}}, … ],
  "require_followup": true }   // R10：choice 类必追问
```
correct / maps_to 字段**不下发前端**（判定在服务端）。选项生成沿 Eedi 纪律：每个错项对应一种已知误概念（调研 §一.7）。

**payload**：`{"chosen": 1}`

**判定 `judge_selfex`（deterministic:lookup）**：选项 → 查表：correct → verdict=correct ∧ uptake=absorbed（自我解释正确是最强吸收证据）；错选 → verdict=wrong 但**不入 wrong 惩罚路径**（自我解释轮不计分——沿 CONVERGE_INVITE「不计分」语义 prompts.py:517-519），错选的 maps_to 直接 `record_hypothesis`（证据粒度：选择式，BKT-lite 权重按 V2 软权重表对应档位）。

### 4.6 `errorhunt` 找错批注

**spec**：
```json
{ "solution_steps": [ {"id":"k1","latex":"由 $a>0$，开口向上"},
                      {"id":"k2","latex":"对称轴 $x=a$，故最大值在 $x=a$ 处（★预埋错误：未讨论区间）"}, … ],
  "ask": "我从哪一步开始走错了？选出来，再选错因",
  "cause_options": [ {"text":"漏了对称轴是否在区间内的讨论","misconception":"logic"},
                     {"text":"开口方向判断错了","misconception":"concept"}, … ] }
```
错误由 `ERRORHUNT_BUILD` 沿学生 top-1 假设预埋（**误概念驱动的个性化出错**——每个学生看到的错解不同，这是杀手锏 §6 的交互出口）；泄题检查沿 detour 物料管线同款程序化检查（main.py:2510-2522 模式）。

**payload**：`{"error_step": "k2", "cause_choice": 0}`

**判定 `judge_errorhunt`（deterministic:hit+lookup）**：位置对∧错因对 → correct；位置对∧错因错 → partial（追问错因）；位置错 → wrong（+probe：再读那两步）。

### 4.7 判定网关 `judge_interaction`（main.py `_on_attempt` 的前置）

```
tutor_action == "interact" 时：
  spec = plan 里按 interaction_id 取回（防伪造：spec 未登记 → 按普通文本走 LLM 判答）
  verdict_dict = JUDGE_FNS[form](spec, payload)        # §4.1-4.6 的确定性判定器
  → 统一产出 {verdict, misconception, error_move, uptake, confidence, evidence_text}
  → 与现有 _judge 产物同构，直接进 _on_attempt 既有分流（main.py:915-1314）：
    detour > converging > placement > 出口短路 > 判答 —— 分流优先级不变
LLM 判答兜底线：确定性判定器异常（解析失败等）→ 退 message 文本走 _judge（永不白屏）
```

**学情证据加权**：结构化作答的证据粒度 > 裸文本——`record_step_outcome`（main.py:2162-2248）的软权重表加一列：Constructive 形式（annotate/assemble/cloze/errorhunt）correct 权重 1.0、Active 形式（choice/selfex）0.8；错答一律 1.0。BKT-lite 更新式（student_router.py:2867-2933）不改，只在调用处传 weight。

---

## 5. 掌握度分层规则引擎（学情真正被消费）

### 5.1 `learning_band()` 四源合成（policy.py 新增纯函数）

```python
def learning_band(*, mastery, fsrs_retrievability, fsrs_stability,
                  weak_hit, prereq_gap, streak_independent_session) -> str:
    # 证据优先级（VirtualME「按需取指标」的三步机制改造）：
    # ① 会话内证据最强（streak：连续独立答对且 absorbed ≥2 → 至少 proficient）
    # ② kp 掌握度（BKT 启用时用 bkt_update 后验——bkt.py:57-81 接口已备；
    #    未达 20 题门槛（bkt.py:49-54）用 BKT-lite 现值 student_router.py:2867-2933）
    # ③ FSRS 记忆态：该 kp 关联错题 retrievability < 0.5 且 stability < 1 天
    #    （fsrs.py:40-44）→ 「曾经会过、现在忘了」→ band 降半档
    # ④ 画像 weak_top3 命中（learning_profile.py）或 kp_graph 前置缺口（kp_graph.locate_gap）
    #    → novice 倾向 + detour 提议资格
    # 合成规则表：
    #   mastery ≥0.85 ∧ streak≥2          → advanced
    #   mastery ≥0.70 ∧ 无 FSRS 衰减        → proficient
    #   0.40 ≤ mastery <0.70               → developing
    #   mastery <0.40 ∨ weak_hit ∨ FSRS 衰减命中 → novice
    #   mastery is None（冷启动）           → developing（G8 placement 前测负责校准，KEEP）
```

**BKT/FSRS 首次进引导决策**：BKT 按预留接口在 band 合成处消费（数据达标即自动生效，切换点就是这里，其余零改动——兑现 bkt.py:6-9 的设计承诺）；FSRS retrievability 作为「降半档」信号源——这是两条沉睡数据第一次被链路消费，审计不满 3 的直接回应。

### 5.2 GUIDE_PROFILES 四档剧本（每档一个可观测的不同链路）

| 参数 | novice | developing | proficient | advanced |
|---|---|---|---|---|
| 脚手架起步档 | 1（KEEP policy.starting_scaffold） | 0-1 | 0 | 0 且撤面板 |
| 提示阶梯深度 | 5 级（probe→…→bottom-out） | 4 级 | 3 级 | 2 级（几乎不启用） |
| worked example | **先看后做**（R5：example→selfex→cloze） | example–problem 对 | problem-first，卡住才给 completion | **不给**（expertise reversal：例题对熟练者是噪声） |
| 前置补课（detour） | 开场即提议（KEEP _opening_gate_detour main.py:456-468）+ 受挫门控 | 受挫门控触发（KEEP policy.py:322-338） | 仅显式求助触发 | 不提议 |
| 讲解粒度 | 每步 reason 全展开 + 类比降负 | 架桥式（新旧知识锚定） | 结论+一句依据 | 结论先行，受邀才展开 |
| planning 形式 | cloze 骨架填空 | sequence 4+1 | sequence 4+2 | 免排直接押注 |
| reflecting | selfex 2 选项 | selfex 3 选项 | selfex 4 选项 + 角色反转讲题 | 回放 + 出题预告 |
| transfer | 变式链直衔 | 一次出题反转 | 反转 + 二次反转 | 自由改条件 |

**「可观测」的验收含义**：两档学生的同一题录屏并排对比，脚本参数差异逐项可见（起步档/阶梯深度/example 有无/讲解粒度）——测试断言 `meta.socratic.band` 与下发物料的参数一致性（如 novice 的 assemble 面板符号数 = 5）。

### 5.3 会话中动态升降级（显式换挡，wow#5）

```python
# policy.py 新增（沿 adjust_scaffold 的纯函数纪律 policy.py:191-205）
def band_shift(plan, *, verdict, uptake, hint_used, elapsed_ms) -> str | None:
    # 升档（up）：连续 2 次 correct ∧ absorbed ∧ 未用提示 ∧ 形式为 Constructive
    #            或 streak_independent ≥2（沿现有计数 policy.py:113）
    # 降档（down）：同卡点 2 错（KEEP wrong_count 语义）∨ hypothesis_stuck
    #            ∨ help_gate strong（policy.py:341-351）
    # 特殊：correct ∧ selfex 空洞（错选 maps_to 项）→ 程序会概念不会：
    #       band 不变但插反例题（errorhunt 反例剧本）——防「假熟练」
    # 返回 "up"/"down"/None；写 plan.band_history[{from,to,at_round,trigger}]
```

**换挡必须可见**：band 变化 → 下发 `socratic_band_shift` 卡：「你已经连对 2 步，接下来我把提示收起来，这一步你全权决定」/「这里比想象中难，我陪你放慢一点」——让学生**看到自己赢得的自主权**（动机设计），同时 `meta.socratic.band` 遥测可验收。降档信号同时喂 §6 误概念剧本选择。

---

## 6. 误概念分支剧本库（本方案杀手锏）

### 6.1 设计：从「追问靶点」到「分支选择器」

V2 的假设队列（policy.py:250-316）只把 misconception 用作 probe 文本的靶点。本方案给每个误概念类挂**完整教学剧本**——错因第一次出现时选形式，卡住时按剧本序列推进：

```python
# prompts.py 常量表（零 DB、零新表——防套表；剧本可迭代，走 LearningEvent 观测回捞）
MISCONCEPTION_PLAYS = {
  "concept":     Play(                       # 概念不清：先暴露心智模型，再反例冲突
      expose="selfex",      # ① 自我解释选择：让他说出「为什么」→ 错选即暴露心智模型
      conflict="errorhunt", # ② 找错批注：AI 按他的误概念生成错解，他来抓（entanglement：用他自己的逻辑制造冲突）
      transfer="annotate",  # ③ 图上找该概念对应物（几何/函数场景）
      note="概念冲突必须用学生自己的话推出矛盾，禁止直接宣讲定义"),
  "formula":     Play(expose="cloze",     conflict="errorhunt", transfer="assemble",
                      note="公式错先重写（填空模板逐项重建），再在应用中验证"),
  "calculation": Play(expose="assemble",  conflict="challenge", transfer="assemble",
                      note="计算错不问为什么，直接重算执行；challenge=教师卡壳剧本 [W4]"),
  "logic":       Play(expose="sequence",  conflict="errorhunt", transfer="sequence",
                      note="逻辑错让他重排推理链；错解找错定位推理断点"),
  "reading":     Play(expose="annotate",  conflict="annotate.restatement", transfer="annotate",
                      note="审题错回题干重圈；复述反转再核对一遍"),
}
```

剧本推进规则（policy 纯函数 `play_next(plan, step_no)`）：
- 同一假设第 1 轮 → `expose` 形式；`mark_probe_unresolved` 计数 +1（KEEP policy.py:295-302）；
- 第 2 轮仍未排除（`hypothesis_stuck`，policy.py:313-316 阈值已有）→ `conflict` 形式；
- 排除后（答对，`resolve_hypotheses` KEEP policy.py:305-310）→ 在该步结束前插 `transfer` 形式快检一次；
- **教师卡壳剧本**（calculation 类第 2 轮触发，wow#4）：`CHALLENGE_STUCK` prompt 要求 AI **引用学生原式**沿其错路继续演两步，然后问「我这么接着算对吗？」——学生喊停=诊断完成，AI 从不宣布「你错了」，学生的纠错行为本身是证据（uptake 判定沿 CoMeT「瞄准」口径：回合是否指向该错点）。

### 6.2 跨会话沉淀（不建新表）

会话结束时 `_sediment_session`（main.py:3021-3122，KEEP 五动作）扩展第六动作：把本会话假设队列中**被 conflict 剧本排除的误概念**（=经过反例冲突后学生改正的）写入错题记录的 error_analysis 回填通道（`_async_error_analysis` 现有 create_task 路径，student_router 侧）——下次同 kp 出错时，`_teaching_context` 的薄弱块（main.py:2107-2160）天然带上「该生在此 kp 的历史误概念」，喂给 expose 形式的选项生成（Eedi 式：错项=他的历史误概念）。**零新表，闭环成立。**

---

## 7. 入口门禁：无题不引导（硬性要求 6）

### 7.1 后端 `_problem_gate`（main.py `run()` 入口前置，改造现 main.py:221-241 的回落逻辑为正向闸门）

```
输入：question 文本 + image_file_ids
① image_file_ids 非空 → PASS（图即题目；上传讲解能力 KEEP，图上圈画反而更强）
② 确定性快筛（零 LLM）——题干特征打分：
   设问词（求/证明/计算/判断/是否/多少/取值/范围）+2
   数学记号（=、<、>、^、√、分数线、坐标括号）+2
   结构词（已知/设/若/如图）+1；长度 ≥12 字 +1
   分数 ≥4 → PASS
③ 出题意图检测（出一道/来一道/给我找一道/随机来道/出个题）→ ROUTE_TO_QUIZ：
   转告 smart_quiz 出题能力（KEEP 能力映射——「引导我解一道二次函数题」正确归宿是
   「先出题」，出完题学生在题卡上点「带我解这道」进 socratic，题干随之就位）
④ 分数 <4 → LLM 轻判（意图四分类 solve/ask_concept/request_problem/chat，10s 超时按
   NEED_PROBLEM——宁可多问一句「把题发我」，绝不无题引导）
⑤ NEED_PROBLEM / ask_concept / chat → 不建 TutorSession，下发：
```

```json
{ "card_type": "socratic_need_problem",
  "entries": [
    {"kind":"upload","label":"📷 拍照上传题目","action":"trigger_upload"},
    {"kind":"pick","label":"📚 从题库挑一道（按你的薄弱点推荐）","action":"open_kp_picker"},
    {"kind":"type","label":"⌨️ 把题目打出来","action":"focus_input"} ],
  "hint": "把题目给我，我才能带你解——拍照、选题、手输都行" }
```

### 7.2 前端门禁联动

- `SuggestionsGrid.vue:61/:74` 两张无题引导卡：改为「引导我攻薄弱点」→ 先走 smart_quiz 出题 → 题卡上新增「带我解这道」按钮（该按钮带题干调用 socratic——题干随消息就位，门禁 PASS）；
- `DialogView.vue:682-686` kp 深链：构造消息从「请围绕知识点出题并用引导式带我解」拆为两步（出题 → 题卡「带我解」），不再把出题意图发给解题技能；
- `socratic_need_problem` 卡的三个 action 在 DialogView/DualView 双视图同步承接（沿 onTutorAction 双处同步纪律）。

### 7.3 router 侧配合

`kernel/router.py:439-464` 的 L0 强意图直通保持（意图识别不背锅），但 socratic_solver 侧门禁兜底——**门禁放最后一道也是唯一可信的一道**（入口分散在建议卡/深链/自由输入三处，与其每处堵，不如技能入口单点闸）。

---

## 8. 惊艳点清单（wow moments，7 条，每条可独立验收）

| # | 惊艳点 | 一句话体验 | 验收方式（验收官可逐条核查） |
|---|---|---|---|
| W1 | **三秒开场·先动笔** | 题一发出 3-5 秒就拿到圈画任务（不等求解）——第一动作是划条件不是选选项 | e2e：发题到首卡耗时 <10s（计时断言）；首卡 `form=="annotate"`（红线 a 机器验证）；同会话无「选思路」开场卡 |
| W2 | **复述-批改反转** | AI 复述题意故意读错，学生划出错句——检查理解变成了抓老师把柄的游戏 | 单测：`READING_RESTATE` 产物含程序化注入的错误且错位可判定（RESTATE_ERROR_KINDS 抽样可复现）；e2e：第二交互 form==annotate(restatement)；学生划错位置时追问指向该处 |
| W3 | **押注路线** | 拆解末两条路让学生押哪条走得通再实走——预测承诺让投入翻倍 | 单测：planning 通过必含 wager 记录（plan.wager）；押错的学生实走后收到「回看你的押注」话术；押注 choice 必跟 selfex 理由（R7 断言） |
| W4 | **教师卡壳** | 学生计算错第 2 轮，AI 沿学生的错式继续算两步问「我接着算对吗」——学生喊停的瞬间就是诊断完成的瞬间 | 单测：calculation 假设 stuck→ 下一交互 form==challenge 且 prompt 含学生原式片段（CHALLENGE_STUCK 断言）；模拟学生回归：该分支触发率 >0 |
| W5 | **换挡可见** | 「你已经连对 2 步，我把提示收起来了」——掌握度升降被宣告成学生的荣誉/台阶，而非后台黑箱 | 单测：band_history 每次变化必伴随 socratic_band_shift 卡下发（一一对应断言）；meta.socratic.band 全程可观测 |
| W6 | **思维轨迹回放** | 复盘不是套话总结，而是把会话真实轨迹（哪步卡过、哪次提示救了你、你自己纠正几次）程序化回放 | 单测：replay 卡数据与 plan.steps 的 wrong_count/uptakes/scaffold 历史逐字段一致（禁止 LLM 编造——生成函数输入即这些字段）；e2e：完成卡含轨迹摘要 |
| W7 | **出题反转·当老师** | 迁移阶段学生改一个条件让题变难，AI 真解，学生批改 AI——最高阶参与（ICAP Constructive 顶点） | 单测：改条件后触发真实重解（新求解调用记录）；学生批改判定入 LearningEvent（socratic_transfer 事件）；变式链出口仍在（举一反三不回退） |

验收官核查入口：`meta.socratic.interaction.reason`（每步形式决策理由）+ `meta.socratic.band` + 七条各自的断言测试（§11 验收矩阵）。

---

## 9. Brownfield 映射与既有能力保护

### 9.1 能力映射决策表（KEEP > ADAPT > REPLACE > REMOVE，逐项）

| 本方案概念 | 现有实现（亲读证据） | 决策 |
|---|---|---|
| 七阶段状态机 | policy.py:24-31 五阶段 + plan JSONB | **ADAPT**：扩枚举 + ensure_state 幂等迁移，零 schema 改动 |
| 交互形式选择器 | policy.py 纯函数层（模块自述 policy.py:14-15「零 IO 可单测」） | **ADAPT**：新模块 interaction.py 同纪律挂同目录，不是平行内核 |
| 6 种交互卡 | SocraticDetourCard.vue:23-35（卡内结构化作答唯一样板）+ card 通道（messageModel.js:116-121 通用入列） | **CREATE（组件）**：协议走既有 card 事件与 context 透传，传输层零改动（useChat.js:369-387 加一个字段） |
| 判定网关 | _judge sympy 快速通道（main.py:3861-3883）+ 15s 超时纪律（:3917-3957） | **ADAPT**：sympy 逻辑抽 mathcheck.py 公共函数；确定性判定器产物与 _judge 同构，下游分流（main.py:915-1314）零改动 |
| 掌握度分层 | starting_scaffold（policy.py:167-185）+ _teaching_context（main.py:2107-2160） | **ADAPT**：learning_band 消费同源数据；starting_scaffold 保留为 band→档位的查表输入 |
| BKT / FSRS | bkt.py:49-81 预留接口 / fsrs.py:28-44 | **ADAPT（首次消费）**：band 合成处接入，数据达标自动生效 |
| 误概念剧本 | hypotheses 队列（policy.py:250-316）+ probe 追问 | **ADAPT**：队列 KEEP，MISCONCEPTION_PLAYS 常量表挂 prompts.py（零新表） |
| 门禁 | USER_QUESTION_DETECT_RE 仅回落用（main.py:229-241） | **ADAPT**：升级为正向闸门 _problem_gate |
| 求解并行 | _solve_verified 串行（main.py:287-295） | **ADAPT**：asyncio.Task 编排改造，求解内核零改动 |
| 泄题防线 | find_leak 滑窗 + 重生成 + 兜底（main.py:4004-4181） | **KEEP 整体继承**：所有新交互物料（errorhunt 错解/sequence 卡/selfex 选项）过同一泄题管线 |
| 预算/bypass/退层 | round_budget 8 轮 + bypass（policy.py:213-239、:374-397） | **KEEP**：interact 计入 bump_round 同一预算 |
| 选项卡 socratic_step_choice | main.py:513-530 单发 + MessageBubble 渲染 | **KEEP 组件、收编下发权**：仅 R7/快筛语境下发，硬编码路径删除 |
| detour/placement | main.py:2654-2850 / :1846-2105 | **KEEP**：检验题形式升级（band 决定 cloze/assemble），分流与回原步语义不变 |
| 图形渲染 | figures.py + figure_renderer.py + 限帧 | **KEEP + 扩展**：annotate 图模式复用同一渲染底座，叠加交互层 |

### 9.2 既有能力不回退清单（逐条保护承诺）

1. **举一反三（变式链）**：transfer 阶段的变式出口 = 现 QuizSetCard 变式链（messageModel.js:278-288 mergeChain），出口卡 KEEP 四出口（SocraticCompleteCard.vue:63-69）+ 新增「出一道考考 AI」；
2. **错题本**：_record_attempt_error → _upsert_error_record 链路（main.py:1448-1490）零改动，interact 判答产物同构 verdict 自然流入；FSRS 排期照旧；
3. **双师课堂（DualView）**：onInteraction 与 onSocraticChoice 同款双视图同步纪律（DualView.vue:1596-1624 分流不变），交互卡在 DualView 同样渲染；
4. **上传题目讲解**：image_file_ids 透传（agent_router.py:860-871）KEEP；门禁对带图消息直接 PASS；读题圈画在原题图上进行（_describe_original_figure main.py:3302-3376 提供构图依据）——上传体验反而升级；
5. **V2 全部测试资产**（test_socratic_v2.py 100 项 + sim_student + 前端两套）：分流/预算/泄题/bypass/假设轮转行为不变 → 存量断言应全数通过（新增断言另列）。

### 9.3 防套表声明

**零新表**。全部新状态落 plan JSONB（ensure_state 幂等键）；误概念剧本是 prompts.py 常量；跨会话误概念走错题 error_analysis 既有回填通道；观测走 LearningEvent 既有幂等键模式（main.py:2215-2238）。KpPrerequisite/MasteryRecord/ErrorRecord/TutorSession 全部复用。

---

## 10. 文件级任务清单

### 10.1 后端（services/api）

| # | 文件 | 任务 |
|---|---|---|
| B1 | `app/skills/socratic_solver/policy.py` | 新常量：PHASE_READING/PLANNING/REFLECTING/TRANSFER + 旧值兼容映射（ensure_state）；新函数：gate_reading_passed / gate_planning_passed / learning_band / band_shift / play_next / wager 记录；ensure_state 新键 band/band_history/interaction_history/wager/replay；build_meta_socratic 扩展 band+interaction 输出 |
| B2 | `app/skills/socratic_solver/interaction.py`（新增，纯函数） | InteractionSpec 数据类；select_interaction 规则引擎（R1-R16 顺序匹配）；JUDGE_FNS 注册表（形式→判定器映射）；决策表常量 |
| B3 | `app/skills/socratic_solver/mathcheck.py`（新增，函数搬移） | 从 main.py:3861-3883 抽出 extract_math_expr + sympy 等价比较为公共函数（judge 与 assemble/cloze 判定共用；KEEP 语义） |
| B4 | `app/skills/socratic_solver/prompts.py` | 新模板族 §2.3 所列 10 个；MISCONCEPTION_PLAYS 常量表；RESTATE_ERROR_KINDS；JUDGE_SYSTEM/JUDGE_USER 的 interaction_block 扩展；STEP_CHOICES 保留但调用点收编 |
| B5 | `app/skills/socratic_solver/main.py` | ① run() 前置 _problem_gate（含 NEED_PROBLEM 卡 ROUTE_TO_QUIZ 分流）；② _new_problem 重排（门禁→先建会话→发 annotate.problem→求解 Task 化）；③ 新 _on_interact（判定网关 + 同构 verdict 进 _on_attempt）；④ _emit_opening_guide 改造为 _emit_reading_task（删除开场选项单发 main.py:513-530；_on_correct 内 choice 硬编码 main.py:1430-1446 改为 select_interaction 决定）；⑤ planning/reflecting/transfer 三阶段处理器；⑥ _teaching_context 注入 band+剧本上下文；⑦ _sediment_session 第六动作（误概念沉淀）；⑧ reflect 回放程序化生成 |
| B6 | `app/gateway/agent_router.py` | 两处 tutor_action 白名单（:765-772、:780-787）加 "interact"；interact 消息的 tutor_interaction 透传 params |
| B7 | `app/gateway/student_router.py` | record_step_outcome 调用点按证据粒度传 weight（Constructive 1.0 / Active 0.8）；_update_mastery 本体零改动 |
| B8 | `app/skills/smart_quiz/main.py` | 出题完成题卡支持「带我解这道」指令（题干回传 socratic 的通道参数；USER_QUESTION_DETECT_RE 不动） |
| B9 | `tests/test_socratic_v2.py`（扩展）+ 新 `tests/test_sgv3_interaction.py` | 选择器规则表单测（R1-R16 逐条）；判定器单测（六形式各≥3 例含边界）；band 升降级单测；门禁单测（出题意图/答疑句/短文本拒建会话）；wow 断言 W1-W7；存量 100 项不回归 |
| B10 | `tests/test_socratic_sim_student.py`（扩展） | 三 persona 各跑全链：断言 interaction_history 无 3 连同形式、novice/proficient 两 persona 物料参数差异可观测、calculation persona 必触 challenge 分支 |

### 10.2 前端（frontend）

| # | 文件 | 任务 |
|---|---|---|
| F1 | `src/components/chat/SocInteractionCard.vue`（新增） | 交互卡统一壳：form 分发 + prompt_lead + reason 徽标 + 打字回退入口（沿 SocraticDetourCard 结构） |
| F2 | `src/components/socratic/AnnotateCanvas.vue`（新增） | tokens 划选 + figure 叠加圈点/命中区域点选两模式（figure 渲染复用现图形组件，叠加交互层） |
| F3 | `src/components/socratic/SequenceBoard.vue`（新增） | 卡片拖拽排序 + 干扰卡弃置区 |
| F4 | `src/components/socratic/ExprAssembler.vue`（新增） | 槽位模板 + 符号面板点选 + 拼 LaTeX 回传（可评估引入 MathQuill 渲染，先自研轻量槽位） |
| F5 | `src/components/socratic/ClozeFill.vue`（新增） | 逐空点选填空 + 逐空状态 |
| F6 | `src/components/socratic/SelfexPick.vue`（新增） | 理由选择 + 置信度快捷键（复用选项卡视觉） |
| F7 | `src/components/socratic/ErrorHunt.vue`（新增） | 步骤流批注（点选定位）+ 错因面板 |
| F8 | `src/components/chat/MessageBubble.vue` | soc_interaction/socratic_need_problem/socratic_band_shift 三卡分发分支；choiceLead 逻辑保留 |
| F9 | `src/components/chat/messageModel.js` | PHASE_ZH 扩七阶段（messageModel.js:383-389）；interact 回传的 message 摘要约定；markHistoryUsedChoices 类比实现 interact 历史已用态 |
| F10 | `src/composables/useChat.js` | doSend 增加 tutorInteraction 参数并组装进 context（useChat.js:369-387 单点） |
| F11 | `src/pages/student/DialogView.vue` + `DualView.vue` | onInteraction 回传双视图同步；need_problem 三入口承接；kp 深链两步化改造 |
| F12 | `src/components/chat/SuggestionsGrid.vue` | 两张无题引导卡改两步式（先出题→带我解） |
| F13 | `test/socraticV3Interaction.test.ts`（新增）+ `e2e/demo-seed-verify.mjs`（扩展） | 归约/回传/已用态单测；e2e：门禁卡、首卡 form==annotate 计时、band_shift 卡、七 wow 断言 |

### 10.3 实施顺序建议（依赖序）

```
P1 门禁（B1 部分+B5①+B6+F8/F11/F12）——立刻根治「无题也引导」，独立可验收
P2 选择器+协议骨架（B2+B3+B5③④最小改造+F1/F9/F10）——先 annotate 一种形式跑通 reading
P3 求解并行编排（B5②）——W1 解锁
P4 planning/sequence + assemble/cloze（B4+B5⑤+F3/F4/F5）
P5 分层引擎+换挡（B1 learning_band/band_shift + F8 shift 卡）——W5
P6 误概念剧本+errorhunt+challenge（B4 剧本+B5⑥+F7）——W4/杀手锏
P7 reflecting 回放 + transfer 反转（B5⑦⑧+F6）——W6/W7
P8 测试与 sim 回归全量（B9/B10/F13）
```

---

## 11. 验收矩阵（核心行）

| Feature | Trigger | Backend | Persistence | Browser Evidence | 判定 |
|---|---|---|---|---|---|
| 无题不引导 | 「引导我解一道二次函数题」 | _problem_gate ROUTE_TO_QUIZ/NEED_PROBLEM | 不建 TutorSession | need_problem 卡三入口截图 | PASS 条件：无会话建立 |
| 三秒开场 | 发题（文本/图片） | 求解 Task 并行 | session 先建 plan.solve_pending | 首卡 <10s + form=annotate | 计时断言 |
| 开场零选项 | reading 全程 | 选择器 R1-R4 | interaction_history | 录屏逐帧 | 无 choice 首卡 |
| 形式流动 | 全会话 | R14 硬闸 | interaction_history | meta.socratic.interaction | 无 3 连同形式 |
| 分层可观测 | novice vs proficient 同题 | GUIDE_PROFILES | band_history | 并排录屏对比 | 物料参数差异逐项可见 |
| 换挡可见 | 连对 2 步 | band_shift | band_history+shift 卡 | 截图 | 一一对应 |
| 误概念分支 | calculation 错 2 轮 | challenge 剧本 | hypotheses | 引用学生原式截图 | 触发率>0（sim） |
| 轨迹回放 | 完成题 | 程序化 replay | plan.steps 真实字段 | 回放卡截图 | 字段一致性单测 |
| 出题反转 | transfer | 真实重解 | LearningEvent | 批改判定截图 | 新求解调用记录 |
| 存量不回归 | 全量测试 | test_socratic_v2 100 项 | — | sim_student 三 persona | 全绿 |

---

## 12. 风险与回退

| 风险 | 缓解 |
|---|---|
| 求解 Task 化后断流（学生 reading 中途关闭） | session 已 commit（plan.solve_pending）；求解结果落库由 task 兜底写回；reading 应答回来时 task 未完成→status 提示等待，超时走 degraded 诚实降级（KEEP DEGRADED_TEXTS） |
| annotate targets 生成的轻量 LLM 失败 | 确定性降级：token 划选模式（纯程序化分词，targets 由规则词表匹配「已知/求/若」等），5s 超时切换 |
| 前端 6 组件工作量 | P2-P7 渐进交付；每形式独立可用（allow_text_fallback 永远在）；AnnotateCanvas 与 ErrorHunt 可共用命中区域逻辑 |
| 判定器误判（sympy 解析失败等） | hybrid 分层：确定性失败→LLM 判答→文本走 _judge，三层兜底永不白屏 |
| KC 标注/A15 编码对齐两条既有单点（审计已列） | 本方案不新增依赖其上的新单点：band 合成对 KC 失败 fail-open（developing 兜底）；detour 沿用 zero_adjacency 降级（kp_graph.py:139-148）——已知风险不放大 |
| gaming（连点/selfex 速答） | R13/R15 强制换形式 + uptake=unclear 标记 |
| 回退方案 | 七个 P 阶段各自独立可回退；门禁(P1)与选择器(P2)即使后续阶段暂停也独立成立；无 DB 迁移=零回滚成本 |

---

## 13. 与用户五条不满的逐条对照

| 用户不满 | 本方案对策 | 落点 |
|---|---|---|
| 1a 开场即选择题 | reading 双 annotate 开场（圈画+复述划错），零选项 | §2.2/§4.1/W1/W2/R1-R4 |
| 1b 后面仍是选项流水线 | 选择器规则引擎 R1-R16，同形式连用≤2 硬闸，形式由五维决策 | §3 |
| 2 数学符号打不了字 | 6 种免打字形式+协议+判定器（要求 ≥4） | §4 |
| 3 学情没被消费 | learning_band 四源合成（含 BKT/FSRS 首次消费）+四档剧本+动态换挡可见 | §5/W5 |
| 4 无题也引导 | _problem_gate 正向闸门+三入口卡+前端两步化 | §7 |
| 5 没有惊艳到任何人 | 7 个 wow moments 逐条可验收 | §8 |

---

## 附：本方案引用的现状证据索引（全部本轮亲读）

- `services/api/app/skills/socratic_solver/policy.py`（全文 472 行）：五档脚手架 :35-51、起步档 :167-185、take-up 权变 :191-205、假设队列 :250-316、gap 门控 :319-371、bypass :374-397、meta :448-471
- `services/api/app/skills/socratic_solver/main.py`：入口分流 :168-258、_new_problem :262-473、开场选项单发 :475-532、_on_correct 选项硬编码 :1316-1446、判定 sympy 通道 :3852-4000（阅读 :3861-3883 段）
- `services/api/app/skills/socratic_solver/prompts.py`：判答契约 :430-507、CONVERGE_INVITE :510-521、GUIDE_COMPLETION :523-542、STEP_CHOICES :862-893
- `services/api/app/services/kp_graph.py`（全文）：locate_gap/zero_adjacency :110-207、assert_code_alignment :210-225
- `services/api/app/services/bkt.py`（全文）：门槛 :49-54、更新式 :57-81；`fsrs.py`：retrievability :40-44
- `frontend/src/components/chat/messageModel.js`（全文）：归约 :89-188、卡合并 :273-288、PHASE_ZH :383-389、已用态 :406-452
- `frontend/src/composables/useChat.js`：doSend context 组装 :329-403
- `frontend/src/components/chat/SocraticDetourCard.vue`（全文）：卡内结构化作答样板 :23-35
- 审计报告（任务给定）：前端无题入口 SuggestionsGrid.vue:61/:74、DialogView.vue:682-686；router 强意图 kernel/router.py:439-464；agent_router 白名单 :765-772/:780-787、图片透传 :860-871；A14 首答延迟基线 95~108s；A15 编码对齐未验证；V2 测试资产 100 项
