# 草案 D：故障优先链路（Fail-First Chain）

> 独立设计代理 D。对抗视角：不从"怎么引导"出发，而从"这条链路最可能在哪里崩溃"出发。
> 只读运行时（`policy.py` / `routing.py` / `interactions.py` / `main.py` / `ix_judge.py`），不改生产代码。
> 标记约定：`UNDETECTABLE` 无法可靠检测；`UNGROUNDED_DECISION` 无状态字段支撑；`DESIGN_HYPOTHESIS` 无迁移证据的教学主张。

## 0. 主张

V5 的主循环判据是"答对了就前进"。**只要 correct 是推进的充分条件，链路就同时在奖励猜测、惩罚诚实、把循环伪装成教学。** 本草案把主循环改为三个原语：

- **证据票据 `claim_ticket`**：推进（advance）不再是 verdict 的函数，而是"该决策点存在一张已验证票据"的函数（C3）。
- **归因前置 `stall_attribution`**：任何绕行、升阶、降阶前必须先落一次归因，没有归因的转移一律非法（C3/C5）。
- **租约 `lease`**：所有补救模块都有回合到期时间，不是"失败次数够了才停"。

默认动作也反转：**证据不足时缩小回路，而不是再问一次。** 再问一次是当前 27/8 轮的成因。

六条链路的"机制"段一律先归因于状态机缺陷，而非学生行为异常（纪律 3）；只有当机制无法解释时，才允许怀疑输入或学生状态。

## 1. 六条失败链路

### FD-1 伪装理解（交互做对、迁移失败）

- **证据**：V5 §6.2「迁移进入验收——未实现；detour transfer 失败直接 bridge；无 per-form transfer 测试」；「fast path 未验证——跳过了 R18 selfex」。运行时 `interactions.py` R18 的守卫是 `not perf.get("fast_path")`，快速通道把反猜检整体关掉。调研 F10「无迁移检验」。
- **机制**：`route_turn` T1/T2/T3 全部以 `verdict==correct` 为推进充分条件；`binary` 的 `FORM_BKT_GUESS=0.35`，猜对与理解走同一条边；`fragile` 只改 tier，不改推进。状态机里**没有"理解"这个状态**，只有"correct 计数器"。
- **信号**：`step.claim_tickets` 中该 `dp_id` 无 `verified=true` 记录 ∧（`form ∈ {binary, choice, selfex}` ∨ `fast_path_armed` ∨ `scaffold_pos ≥ 2`）。
- **阻断**：`advance → verify`。必须下发 `surface_change_type ≠ number_only` 的平行题；通过则写 `unaided=true`；失败则本 dp 回 guided，mastery 写 `no_score`（C7 禁止 face_value）。
- **误报**：诚实但慢的学生。二次确认：`spent_ms` 只做加权不做主判；迁移失败 1 次只换表征，连续 2 次才降阶。

### FD-2 反复触发前置补位无法返回

- **证据**：V5 §5「detour=0、kb 覆盖 0/4、check/transfer/bridge 全无」证明链路从未跑通；同一会话又出现「同一步 27/8 轮」，即 `round_budget.limit=8` 被击穿。运行时并存四套计数：`round_budget.used`（按 step 重置）、`detour.check_rounds ≥ 3`、`attempt_no ≥ DETOUR_MAX_DEPTH(=2)`、`DETOUR_SESSION_LIMIT=2`；`detour.rounds` 独立于 `round_budget`；`detour_done` 按 `origin_step` 判定，不是按 `kp_code`。
- **机制**：没有任何"这个决策点必须在 N 回合内终结"的时钟，只有四组以"失败次数"为轴的计数器，因此**失败得快就绕得久**。绕行回合不借记 `round_budget`，学生感知长度无界。`detour_done` 按 `origin_step` 计，同一 kp 可在后续步骤再次获得绕行资格；`detour_blocked` 只收 failed/skipped，**passed 不计入**，于是"补过仍然不会"可反复购买同一缺口。`bridge` 不回写 `stall_count`，返回后触发条件仍热；T7 的换表征用 `% len` 轮转且无计数器，只要绕行名额耗尽就永久循环在三种便宜形式之间。
- **信号**：`detour.rounds ≥ 6`；同一 `kp_code` 出现在 ≥2 条 `origin_step` 不同的 detour 记录；`post_bridge_attempts == 0` 时出现新 detour；`turn_ledger` 中出现 `round_budget.used > limit`；`detour.reentry[kp] ≥ 2`。
- **阻断**：`detour_lease.expires_turn = entry_turn + 6` 硬到期 → `status=expired` → 原步强制 scaffold 3 示范 + `backlog_debt += 1`；`bridge` 改为结算回合，写 `post_bridge_attempts=0`，未发生 ≥1 次独立尝试前禁止新绕行；绕行回合一律 `bump_round`，并入同一时钟；`detour_reentry` 按 `kp_code` 计且 passed 也 +1。
- **误报**：确实需要补课的学生被截断。二次确认：到期动作是"示范 + 延后复测"，不是放弃；`backlog_debt` 跨会话保留并单独复测。

### FD-3 系统误判前置缺口

- **证据**：V5 §1「开场把『集合』当导数前置」；`_opening_gate_detour` 注释自承图谱边没有 conceptual/curricular 分型；`locate_gap` 取最低掌握度祖先，不带排除；调研 F6「零知识图谱溯源」。
- **机制**：绕行触发门是 `stall_count ≥ 2`，**与错因无关**；`misconception` 字段已存在却不参与前置判断；`gap` 上无 `edge_type`。于是"当前步的符号错误"被读成"祖先 kp 缺失"，状态机把一次 `wrong` 同时当成两种事实。
- **信号**：绕行建立时 `stall_attribution` 为空（应视为非法转移）；`misconception ∈ {calculation, reading, formula}`；`gap_edge_type ∈ {curricular, unknown}`；事后 `detour.probe_verdict == pass`（根因证伪）→ `false_gap_count += 1`。
- **阻断**：插入 1 回合归因探测（前置 / 本步 / 看错题三选一）。归 `current_step` → T8 升阶梯，不绕行；归 `format` → T7 换表征；归 `unknown` → **不绕行**并置 `evidence_gap=true`；只有 `prerequisite ∧ conceptual` 才开租约。
- **误报**：学生不会自我归因。二次确认：自报只算一票，另需 `misconception` 与 `gap.kp_code` 的映射命中；不一致则不绕行。

### FD-4 复杂题被链路简化成选择题串

- **证据**：V5 §1「17 张交互卡只命中 5 种形式，binary/numline/figure_* 为 0」；调研 §5.2「选择题只适合记忆/辨析」「Greving：选择题不产生测试效应」；运行时 `_switch_action_form` 的遍历序是 `judge → select → order → annotate → construct`。
- **机制**：该序是**成本升序**。每次失败取"下一个动作"，而第一个就是 judge（binary/numline）。失败越多 → 认知层级越低，恰好与支架语义相反。R20 只拦"同一形式连发"，拦不住三种便宜形式轮转。状态机把"降低难度"和"降低认知动作"混成了一个动作。
- **信号**：`choice_chain_len ≥ 3`（连续 tap 形式回合数）；`tap_turns` 连续 4 且 `constructive_turns == 0`；`max_scaffold_reached` 上升同时 `cognitive_action` 位次下降。
- **阻断**：`constructive_floor`——第 4 回合起强制生成式（assemble / cloze / restate），且必须含学生自产 token；物料不可得则置 `evidence_gap=true` 诚实降级，**不再发 binary**。
- **误报**：低 tier 学生确实写不出。二次确认：tier 0 允许 1 次 faded cloze，但不得回落到 binary；难度下调走"换更小的题"，不走"换更便宜的认知动作"。

### FD-5 简单题被快速通道跳过关键认知环节

- **证据**：V5 §6.2「fast path 不牺牲理解：未验证；无非劣效实验；跳过了 R18 selfex」；`should_fast_path` 判据为 `difficulty=="easy" ∧ tier ≥ 2`；V5 §1「easy 题也要走读题两幕 + planning」。
- **机制**：`fast_path` 是**单个布尔闸**，同时关掉"呈现环节"（读题二幕、planning）与"验证环节"（selfex）。状态机没有任何字段记录"跳过了什么"，因此无法只补偿被删掉的那一半。布尔闸与 C6「高认知层级确认性交互」直接冲突。
- **信号**：`fast_path_armed ∧ claim_tickets` 无票；`step.correct_count == 1` ∧ `FORM_BKT_GUESS[form] ≥ 0.2` ∧ `spent_ms < 0.6 × FORM_BASE_MS[form]`；`fast_path_skipped` 含 `selfex`。
- **阻断**：快速通道可跳 `reading_act2` / `planning`、可把步数压到 ≤2，但必须保留 **1 张验证票**（selfex+理由 或单步迁移）；无票 → `unverified_pass`，mastery `no_score`。
- **误报**：熟手被多问一题。二次确认：tier 3 且 `streak_independent ≥ 2` 时 selfex 即最便宜票，不强制迁移。

### FD-6 前置补位模块本身成为新的输入税

- **证据**：C4「T0 ≥55%、T2 ≤15%，T2 不得用于常规步骤」；运行时 `_reissue_detour_card` 在 `check_spec` 缺失时回落 `check_form = "free_text"`；`LEGAL_FORMS_BY_STAGE["detour"]` 含 free_text；V5 §1 输入税回流。
- **机制**：detour 物料由生成产生，`check_spec` 可能不可确定性构造；此时系统 **fail-open 到文本框**，把"补课"变成"再写一遍"。且 detour 追加一道学生没选的题，输入成本 = 原步 + 绕行，没有 `input_budget` 记账，于是补位永远"更贵"。
- **信号**：`detour.check_form == free_text`；`input_cost.chars` 单回合 > 40；`stage == "detour" ∧ form ∈ T2`；`detour.rounds ≥ 2 ∧ 无 correct`。
- **阻断**：建卡即定型——`check_spec` 不可确定性判定则**不提议 detour**（fail-closed），写 `detour_offer_blocked="no_deterministic_check"`，改走 T8；detour 回合 `input_budget` 不得超过原步。
- **误报**：少数开放题只能文本。二次确认：允许 T2 但必须标 `open_argument=true` 并单独计入分母，不混入常规 T2 占比。

## 2. 失败检测状态字段集

| 字段 | 类型 | 更新时机 | 阈值 / 用途 |
|---|---|---|---|
| `turn_ledger[]` | list[dict{turn_id, step_no, dp_id, form, verdict, judge_via, counted_as}] | 每回合结束，只追加 | `counted_as ∈ {advance, stall, noop, degrade}`；审计与回放 |
| `noop_streak` | int | 每回合 | ≥2 触发空转熔断；`noop` 定义：未推进 ∧ 未计 stall |
| `judge_fault_count` | int | 判定网关返回 `ix_error/ix_unknown` 或异常回落时 | ≥1 记 `judge_provenance=untrusted`；≥2 本步改文本并明示 |
| `claim_tickets[]` | list[{dp_id, claim_kind, evidence_kind, surface_change_type, verified}] | 每次 correct / 迁移判定后 | advance 需存在 `verified=true` 票 |
| `stall_attribution` | dict{kind, evidence_turn, confidence} | 升阶/绕行**之前**强制写 | `kind ∈ {prerequisite, current_step, format, fatigue, unknown}`；空则转移非法 |
| `detour_lease` | dict{entry_turn, expires_turn, must_return_step} | detour 开启时 | `expires = entry + 6`，硬到期 |
| `detour_reentry{}` | dict[kp_code, int] | detour 开启时（passed 也 +1） | ≥2 该 kp 本会话禁绕行，与 `origin_step` 无关 |
| `post_bridge_attempts` | int | bridge 结算置 0，原步每次作答 +1 | <1 禁止新 detour |
| `detour_input_cost` | dict{chars, taps, turns} | detour 每回合 | chars>40 或 turns>4 降级 |
| `choice_chain_len` / `tap_turns` / `constructive_turns` | int | 每回合按 form 归类 | `choice_chain_len ≥3`、`constructive_turns==0` 触发地板 |
| `fast_path_armed` / `fast_path_skipped[]` | bool / list[str] | 进入与退出快速通道时 | 跳过项白名单：呈现可跳，验证不可跳 |
| `false_gap_count` | int | detour `probe_verdict=pass` 时 | 校准误诊率，只观测不改路由 |
| `input_cost` | dict{chars, taps, turns} | 每回合 | 单回合 chars 上限 40（T2 例外需标 `open_argument`） |
| `mastery_write_log[]` | list[{kp, verdict, weight, unaided}] | 每次写掌握度 | strict：有提示/重试即 `unaided=false`（C7） |
| `evidence_gap` | bool | 物料/判定不可得时 | 诚实降级标记，禁止当作"已通过" |
| `audit_log[]` | list[{rule_id, inputs_digest, action}] | 每次阻断 | `inputs_digest` 保证同输入同输出 |

**缺字段即拒动**：任何规则读取的字段若缺失，一律不执行该规则，写 `audit_log{rule_id, action:"UNGROUNDED_DECISION"}` 并回落到最保守动作（不发新卡、不推进、不改掌握度）。禁止用 `getattr` 式默认值把"没有证据"读成"证据为零"。

## 3. 确定性规则

```
优先级（同回合只执行最高一条；其余写入 pending_block 于次回合执行）
  RL-0 judge_fault      RL-1 noop       RL-2 unverified_advance
  RL-3 constructive_floor  RL-4 fastpath_ticket
  RL-5 detour_lease     RL-6 misattribution   RL-7 detour_input_tax

on_turn_end(t):
  ledger.append(t); noop_streak = 0 if counted_as(t) != "noop" else noop_streak + 1

  RL-0: if judge_via in {"ix_error","ix_unknown"} or (verdict=="clarify" and via=="ix:*"):
            judge_fault_count += 1
            if judge_fault_count >= 1: return NO_SCORE + REISSUE_SAME_SPEC
            if judge_fault_count >= 2: return DEGRADE("text_labeled")   # 禁止 LLM 文本判答

  RL-1: if noop_streak >= 2:
            return DEGRADE_RAIL[min(noop_streak, 3)]
            # RAIL = [reissue_same_form, change_to_constructive,
            #         worked_example_confirmed, exit_offer]  —— 有限，必收敛

  RL-2: if verdict == "correct" and not exists_verified_ticket(dp):
            advance_blocked = true; return VERIFY(other_surface_type)

  RL-3: if choice_chain_len >= 3 or (tap_turns >= 4 and constructive_turns == 0):
            return FORCE_CONSTRUCTIVE  # 无物料 → evidence_gap=true，禁止 binary

  RL-4: if fast_path_armed and not exists_verified_ticket(dp):
            return VERIFY(selfex_with_reason | one_step_transfer)

  RL-5: if detour.active and t > detour_lease.expires_turn:
            detour.status = "expired"; backlog_debt += 1
            return WORKED_EXAMPLE(step=must_return_step, scaffold=3)

  RL-6: if detour.requested and stall_attribution is empty:
            return ATTRIBUTION_PROBE(3 选 1)        # 不绕行
        if stall_attribution.kind != "prerequisite" or gap.edge_type != "conceptual":
            return LADDER_UP | RECARD                  # 当前步错，非前置缺

  RL-7: if detour.active and (detour.check_form == "free_text"
            or detour_input_cost.chars > 40 or detour.rounds > 4):
            detour.status = "skipped"; return LADDER_UP
```

**互斥**：RL-2 与 RL-4 是包含关系（快速通道只是无票推进的特例），RL-4 命中即抑制 RL-2。RL-5 与 RL-6 分处"绕行中"与"绕行前"，stage 不同，不可能同回合命中。RL-0 与 RL-1 可叠：先按 RL-0 改判分通道，次回合再判空转。

| 规则 | 对治 | 判据全为状态字段 |
|---|---|---|
| RL-0 | 判定不可信 | `judge_via` |
| RL-1 | 状态机空转 | `noop_streak` |
| RL-2 | FD-1 伪装理解 | `claim_tickets` |
| RL-3 | FD-4 选择题串 | `choice_chain_len`、`tap_turns`、`constructive_turns` |
| RL-4 | FD-5 快速通道 | `fast_path_armed`、`claim_tickets` |
| RL-5 | FD-2 detour 循环 | `detour_lease`、`post_bridge_attempts` |
| RL-6 | FD-3 误判前置 | `stall_attribution`、`gap.edge_type` |
| RL-7 | FD-6 补位输入税 | `detour.check_form`、`detour_input_cost` |

同输入同输出：所有谓词只读上表字段与整数/浮点阈值，不含 LLM 调用；`inputs_digest` 为上表字段的排序哈希，可离线重放。

**收敛性**：每条规则的动作都改变它自己读取的字段——RL-5 写 `status=expired` 使 `active` 为假；RL-1 的 RAIL 以 `noop_streak` 为索引且封顶 3；RL-2 写 `advance_blocked`，下一回合只能是出票或 `evidence_gap`。**不存在只读不改的固定点。**

## 4. 对抗性走查

### 4.1 detour 循环（原步 4 符号错误，同一缺口在步 6 再次出现）

| 回合 | 事件 | 命中规则 | 动作 | 落地字段 |
|---|---|---|---|---|
| 1 | wrong，stall=2 | RL-6 | 不绕行，先归因探测（前置/本步/看错题） | `stall_attribution` |
| 2 | 归因=前置，边 conceptual | — | 开租约，`expires=8` | `detour_lease`、`detour_reentry[kp]=1` |
| 3–5 | 检验失败 1/2/3 | — | 换形式→升阶→`failed` | `check_rounds` |
| 6 | bridge 回原步 | RL-5 | 结算：`post_bridge_attempts=0`，绕行回合借记主时钟 | `turn_ledger` |
| 7 | 原步再 wrong，stall=3 | RL-5 | `detour_done` 已真 + `post_bridge_attempts=0` → 禁新绕行 | `stall_attribution` 重写 |
| 8 | 再 wrong | RL-3 | 强制生成式，不再 binary | `constructive_turns` |
| 9 | 仍 wrong，主时钟到期 | — | demo 确认 → 出口 | `exit_offer` |
| 12 | 步 6 同 kp 再次缺口 | RL-5 | `detour_reentry[kp]=2` → 不再购买同一缺口，走升阶 | `detour_reentry` |

**不会死循环**：租约与主时钟都以回合计，与"失败多快"解耦；`detour_reentry` 单调且 passed 也计数；bridge 后触发条件必须由新证据重新点亮；T7 的轮转被 RL-3 与主时钟双重夹住。**不误伤**：真正缺前置的学生在回合 2 拿到的是最短补课（≤6 回合），截断动作是示范而非放弃，缺口进 `backlog_debt` 延后复测。

### 4.2 伪装理解（binary 猜对 + 快速通道）

| 回合 | 事件 | 命中规则 | 动作 | 落地字段 |
|---|---|---|---|---|
| 1 | binary correct，3.2s，`fast_path_armed` | RL-4（含 RL-2） | 不推进，出迁移题 | `claim_tickets` 空 |
| 2 | 迁移 correct（改情境，非改数字） | — | 出票，advance，`unaided=true` | `ticket.verified=true`、`mastery_write_log` |
| 2' | 若迁移 wrong | RL-2 | `no_score`；按迁移的 distractor 记 misconception；换表征重教 | `evidence_kind` 保留 |

**不误伤**：强学生多花 1 回合；tier 3 可用 selfex 作最便宜票。**不会死循环**：迁移题每种 `surface_change_type` 每 dp 只用一次，用尽即 `evidence_gap` 收口。

## 5. 反向需求（架构层，不是提示词）

1. `claim_tickets` 一等公民 + advance 门控：把"推进"从 verdict 函数改成票据函数（C3）。
2. `stall_attribution` 做成**转移的前置字段**，无归因不得升阶/绕行（C3/C5）。
3. `detour_lease` 用回合时钟替换失败次数计数；`detour.rounds` 并入 `round_budget`，禁止双账本。
4. `bridge` 改为结算转移并引入 `stall_epoch`：旧 epoch 的 `stall_count` 不再触发新绕行，但历史保留。
5. `action_ladder` 方向反转：失败 → 更贵的形式直至上限，再降**题目难度**，不降认知动作层级。
6. `fast_path_skipped[]` 白/黑名单：呈现可跳、验证不可跳；布尔闸拆成两个开关。
7. 新增 `judge_provenance`：判定不可信一律 `no_score`，禁止回落 LLM 文本判答（C1）。
8. `input_cost` 预算 + `detour_offer_blocked` fail-closed：物料不可确定性判定则不提供补位（C4）。

## 6. 不可检测清单

| 失败 | 状态 | 原因 / 所需数据 |
|---|---|---|
| 保持与遗忘 | `UNDETECTABLE` | 需 ≥7 天无 AI 延迟后测（C9），会话内无信号 |
| 误解恰好指向正确选项（背答案） | `UNDETECTABLE` | 单题内与真懂同分布；需跨题同构错误模式 + 延迟测 |
| 疲劳 / 挫败 vs 概念缺口 | `UNDETECTABLE` | 仅有 `spent_ms` 与形式分布，缺中断、回退、生理数据 |
| 他人代做 | `UNDETECTABLE` | 无设备/身份证据；只能事后异常分布审计 |
| 迁移题同构度是否足够 | `UNDETECTABLE`（当前） | `surface_change_type` 无计算来源，需题目对结构标注；LLM 判定不可靠 |
| 前置缺口的真实因果 | `UNDETECTABLE`（会话内） | 需 detour vs 直接提示随机对照，V5 §7 已列为待测 |
| 题目本身歧义/超纲 | `UNDETECTABLE` | 缺 `step.ir` 与教师复核位，无法区分"学生错"与"题错" |

## 7. 与 V5 的关系

| 机制 | 定位 | 理由 | 宪法 |
|---|---|---|---|
| `stall_count` | 可复用（弱） | 能定义"无效轮"，但是失败次数轴，不能单独承担循环检测 | C2 |
| `skip` 独立动作 | 半故障源 | 语义正确（阶段推进非作答），但 guiding 内仍回落 attempt 并计 stall，诚实跳过被当失败 | C8 |
| `judge_error → clarification` | **故障源** | 判定异常进入 LLM 文本通道，等于让 LLM 决定下一步；只能作 `judge_fault_count` 计数源 | C1/C3 |
| `fast_path` 标记 | 半故障源 | 可作"低证据通道"标记，但单布尔闸把验证环节与呈现环节一起关掉 | C6 |
| `bridge` | 半故障源 | 是天然的返回门锚点，但迁移失败直接 bridge 且不结算 stall | C5 |
| `detour_blocked` / `DETOUR_SESSION_LIMIT` | 可复用（部分） | 熔断方向正确，阈值是次数不是时钟 | C5 |
| `fragile`（慢而对） | 可复用（信号） | 伪装理解的弱证据，但当前只改 tier、不阻断推进 | C7 |
| `bypass_detected` | 可复用 | 求助滥用与出口语义已合规，可直接进 `turn_ledger` | C8 |
| `route_commit → no_score` | 可复用（需补丁） | 不判分正确，但制造 `noop` 回合，必须由 RL-1 兜住 | C3 |

> 本草案的判定全部落在字段与阈值上，未出现"根据上下文判断"。所有"这样能促进理解"的表述均属 `DESIGN_HYPOTHESIS`，需 C9 的平行迁移与延迟后测方可宣称。
