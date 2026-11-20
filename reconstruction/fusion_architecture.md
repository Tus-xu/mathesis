# R1 · 融合架构（机制收敛，不是草案投票）

> 输入：`drafts/draft_A_state_machine.md`、`draft_B_knowledge_graph.md`、`draft_C_interaction.md`、`draft_D_failure_first.md`。
> 收敛原则：不选"最好的草案"，只保留能互相组合、且每条都能回答"读哪个字段→验证什么→写哪个字段→留什么审计"的机制。拒绝项必须引用宪法条款或失败链路；有潜在价值但本轮不用的进 `deferred_mechanisms.md`。
> 结论先行：融合架构**不是 V5 同构**。V5 的控制流是"verdict→反应表"；融合架构是"状态身份→证据票据→转移合法性"，两者在状态、门控、审计三处结构不同（§5）。

---

## 1. 融合后的运行时骨架

```
学生提交（结构化 form payload / 文本）
        ↓
判分网关（确定性引擎优先；LLM 只产语义标签，verdict 不可信→no_score）
        ↓
信号归一（form_signal_record：verdict/过程/形式健康度三分离）
        ↓
确定性编排器 δ（状态身份 + 转移表 + 前置条件 + 优先级）
        ↓
动作：发交互 / 升支架 / 追溯 / 补位 / 验证 / 快速通道 / L4 / 降档 / 退出
        ↓
LLM renderer（只把已选动作渲染成自然语言；不改动作、不改状态）
        ↓
commit（单写者、版本+1、审计追加；失败整回合回滚）
```

四条不变量：

1. **动作不由 LLM 选**（C1）。renderer 的输入是 `render_intent{action, tone, slots}`，输出只有文本；form 由 `form_router` 确定性选出。
2. **推进不由 verdict 直接决定**（C3）。`advance` 的必要条件是当前 DP 存在 `verified=true` 的 `claim_ticket`；`correct` 只是票据的候选证据。
3. **绕行不由失败次数直接决定**（C3/C5）。必须先写 `stall_attribution`，再经三源缺口融合与"可教学的最小缺口"选择，才允许进入补位。
4. **状态只有一个写者**（C2）。每个字段在 `WRITER_MAP` 中有唯一 writer；`commit` 校验，跨写拒绝并审计。

---

## 2. 逐草案机制取舍

### 2.1 来自 A（状态机优先）：骨架与门控

| 机制 | 决策 | 融合方式 | 理由 |
|---|---|---|---|
| 12 状态身份（S0–S11） | **ADOPT** | 作为 R2 状态集合 | 只有先有状态身份，才能表达"禁止 S4→S2"这类转移；V5 的 phase 不承载闸门 |
| 转移优先级 P0 安全→P1 福利/泄题→P2 闸门→P3 策略 | **ADOPT** | R2 转移表首列 | 保证安全退出/L4/降档不被策略规则抢走 |
| 单写者 `WRITER_MAP` + `state_version` + `transition_log` | **ADOPT** | R2.1/R2.3 | C2 的可执行形态；回放与宪法审计的前提 |
| `REENTRY_GATE` 三闸（check/transfer/reentry） | **ADOPT（核心）** | R2.4 返回门控 | 修 V5"transfer 失败直接 bridge"；C5 要求返回必须有验证 |
| `SELF_SOLVE_AUDIT`（独立做对后的撤架审计） | **ADOPT** | S9 | 修"答对即通过/撤架无证据"；C3 |
| `dp_cap` 由 `p_prior` 推导 | **ADOPT** | R2.5 快速通道与问题解析 | 修 21 步与固定预算；C6 |
| 挫折 `frustration_score`（5 轮窗） | **ADOPT（信号）** | S8 触发 | C10 要求挫折阈值可配置；但 `dwell_ratio` 基线未校准，默认不参与判定（见 §3） |
| L4 后整题结算 | **MODIFY** | 见 §3-M1 | 过度终止：晚段 DP 被 L4 不应污染整题；C8 只要求"不回提问循环" |
| `route_commit` 作为一个 DP | **REJECT** | 见 §3-M2 | 不产证据、占回合；C 的"移出 guiding"更符合 C6 |
| `dwell_ratio` 作为挫折计分项 | **MODIFY** | 仅在 `baseline_calibrated=true` 时启用 | 基线是常量不是实测，属 `UNGROUNDED_DECISION` |

### 2.2 来自 B（知识图谱优先）：缺口与返回

| 机制 | 决策 | 融合方式 | 理由 |
|---|---|---|---|
| 三源缺口信号 `I/K/S` + 计数融合 | **ADOPT** | R2.4.1 | 单信号只探测、不回溯；防 V5 开场误诊 |
| AND-veto V1–V4（slip/chain/reveal/budget） | **ADOPT** | R2.4.1 否决表 | V2 直接防"集合→导数"重演；V3 防泄题后补课 |
| 冷启动 `K` 不计、须 `I∧S` | **ADOPT** | R2.4.1 | 防"未学=0"让整条祖先链变红 |
| 最小缺口五项 AND（C-a…C-e，含**可教性**） | **ADOPT（核心）** | R2.4.2 | 终止条件从"最弱"改为"可教+就绪+浅层"；kb 0/4 时不入选而非假装 |
| 认知类型→形式映射（含反例） | **ADOPT** | R2.4.3 | 形式匹配缺口类型，不按模块硬编码 |
| 同构异表验证 + strict 五条件 | **ADOPT** | R2.4.4 | C9 平行迁移口径；C7 strict |
| `FORM_EQUIV` 2×2 区分"没学会/形式不匹配" | **ADOPT** | R2.4.4 | 防把表征困难误判为知识缺失 |
| `return_frame` 栈 + 面包屑（深度≤2） | **ADOPT** | R2.4.5 | 防跨知识点返回迷失；一票制 |
| KG 降级码（kg_unavailable/zero_adjacency/ungrounded_teach…） | **ADOPT** | R2.4.7 | 图不可用不崩、不假装有图 |
| 纯加权阈值 `E≥0.6` 启动补位 | **REJECT_PERMANENT** | 见 §3-R1 | 权重不可校准；一次 slip 放大成 8 分钟绕行 |
| 开场 `_opening_gate_detour` | **REJECT** | 见 §3-R2 | 一次性开场误诊；改为逐 DP 触发 |
| `session_gap_budget=3` | **DEFER** | 默认沿用 2 | 需真实误诊率数据；`deferred_mechanisms.md` |
| 中粒度 KC 编码 | **ADOPT** | R2.4.2 | 与现有 `knowledge_points.code` 对齐是 R4 前置；不对齐则降级 |

### 2.3 来自 C（交互形式优先）：形式即信号

| 机制 | 决策 | 融合方式 | 理由 |
|---|---|---|---|
| 形式=信号换能器，判定/过程/形式健康度三分离 | **ADOPT** | `form_signal_record` | 让"做对"与"形式坏了"分开；C3 |
| `wrong_value_signature` 跨形式归一 | **ADOPT** | R2.4.4 CX | 没有它，换形式只是换皮 |
| CX 同判据异形式复测 | **ADOPT** | R2.4.4 | 区分表征失败与知识缺口 |
| T0/T1/T2 是形式的静态声明+可行性约束，不是选择输入 | **ADOPT** | R2.1 `input_budget` + R2.5 | 修 V5"先 tier 再漏 free_text" |
| 形式选择 P0–P7（criterion_kind 定族→故障→预算→偏好） | **ADOPT** | R2.3 `form_router` | C1/C3；`tier` 降为旋钮 |
| 选择串边界（`select_streak`、constructive floor） | **ADOPT** | R2.3/R2.9 | 复杂题不得退化成选择题串 |
| 信号噪声排除（单次切换不作误解证据；轨迹不作学习证据） | **ADOPT** | R2.1 `form` 组 | 防过度解读；C9 |
| `multi_select` | **DEFER（CREATE）** | 规格保留，原型不实现 | 需要 criterion=集合相等；非两条原型链路必需 |
| `figure_slider + prediction` | **DEFER** | 仅参数型 DP 启用 | 教学收益是 `DESIGN_HYPOTHESIS`；原型不实现 |
| 题目类型→形式硬映射 | **REJECT_PERMANENT** | 见 §3-R3 | 同模块内形式需求方差更大 |
| 先算档位再选形式 | **REJECT_PERMANENT** | 见 §3-R4 | 预算变成自我实现预言；V5 free_text 泄漏即此 |

### 2.4 来自 D（失败链路优先）：证据票据与熔断

| 机制 | 决策 | 融合方式 | 理由 |
|---|---|---|---|
| `claim_ticket`：advance 是票据函数，不是 verdict 函数 | **ADOPT（核心）** | R2.6 `evidence` 组 + R2.2 T-advance | 直接治 FD-1 伪装理解；C3/C7 |
| `stall_attribution` 作为绕行/升阶的前置字段 | **ADOPT（核心）** | R2.4.1 | 防 FD-3 误判前置；无归因即非法转移 |
| `detour_lease`（回合时钟，6 回合） | **ADOPT** | R2.4.6 | 治 FD-2"失败得快就绕得久"；回合时钟替代失败次数轴 |
| `detour_reentry` 按 `kp_code`，passed 也计数 | **ADOPT** | R2.4.6 | 防同一缺口反复购买 |
| `post_bridge_attempts` | **ADOPT** | R2.4.5 | bridge 后至少一次独立尝试才可再绕 |
| `noop_streak` + 有限 RAIL | **ADOPT** | R2.9 RL-1 | 治"原地打转"；动作改变自身判据字段，保证收敛 |
| `judge_fault` 不得回落 LLM 文本判答 | **ADOPT** | R2.3 judge_gateway | C1/C3；V5 judge_error→clarification 是故障源 |
| `constructive_floor` | **ADOPT** | R2.9 RL-3 | 与 C 的选择串边界合并 |
| `input_cost` + detour fail-closed | **ADOPT** | R2.4.6/R2.9 | C4；`check_spec` 不可判定则不补位 |
| `action_ladder` 失败先换更贵形式再降题 | **MODIFY** | 融合 C 的 CX：先 CX，再换形式族，再升支架，最后降任务 | 直接"更贵形式"会越过"表征 vs 知识"判别；C 的 CX 更精确 |
| `backlog_debt` | **ADOPT（审计字段）** | R2.1 `audit.backlog_debt` | 到期补位不放弃，进延后复测队列；原型只记录 |
| 对 L4/降档也套 6 回合租约 | **REJECT** | 见 §3-R5 | 租约只适用于补位模块；L4 是终态，降档是替代任务 |

---

## 3. 被拒绝/修改的机制（逐条理由）

| ID | 机制 | 处置 | 理由 | 依据 |
|---|---|---|---|---|
| M1 | A：L4 后整题结算，不再转其余 DP | **MODIFY**：L4 关闭当前 DP；若 `dp.reveals_downstream=true` 或学生确认退出→S10；否则可转下一 DP，但后续 DP 全部标 `evidence_tainted=true`，不得记无辅助达标 | 晚段 DP 的 L4 不应污染整题；C8 只要求"该 DP 不回提问循环"，未要求整题终止 | C8；D FD-2 的过度终止风险 |
| M2 | A：`route_commit` 作为 DP1（no_score） | **REJECT**：移到 planning 幕，作为可选路线承诺，不占 DP；DP1 必须是可判定的构造/判定 | no_score 回合不产证据、拉长链路，违反 C6；C 的论证成立 | C6；C §7 |
| M3 | A：`dwell_ratio` 参与挫折计分 | **MODIFY**：仅 `baseline_calibrated=true` 时启用；默认只用负向措辞/跳过/连续无效 | 基线来自常量，未实测；误伤慢思考学生 | C10；A §9 自承 |
| M4 | B：纯加权 `E≥0.6` 启动补位 | **REJECT_PERMANENT**：改为计数+probe 转换 | 权重不可离线校准；一次 slip 会放大成绕行 | C6/C3；B §1.3 |
| M5 | B：`session_gap_budget=3` | **DEFER**：默认 2，观察误诊率后再调 | 无本地数据；先保守 | C6 |
| M6 | C：`multi_select` 作为新增形式 | **DEFER**：R2 保留契约，原型不实现 | 非两条原型链路必需；先验证核心门控 | C4 |
| M7 | C：`figure_slider+prediction` | **DEFER**：仅参数型 DP 启用 | 教学收益未验证；原型不实现 | C9 |
| M8 | D：所有补救模块 6 回合租约 | **REJECT**：租约只用于 detour；L4/降档用各自终态条件 | L4 是终态，降档是替代任务，套租约会产生"到期再讲"的怪路径 | C1/C3 |
| M9 | V5：快速通道单布尔闸 | **REPLACE**：S7 状态 + 确认交互 + 票据 + 迁移 | 原实现关掉验证环节，违反 C6 | C6；D FD-5 |
| M10 | V5：detour transfer 失败直接 bridge | **REPLACE**：三闸回题门控；失败→CX/更深缺口/出口 | 原实现让验证成为装饰，违反 C5 | C5；A §8 |
| M11 | V5：partial/跳过计正分 | **REPLACE**：strict 双账；partial/skip 仅记失败首答或无证据 | 违反 C7；跳过=未作答 | C7；D FD-1 |

---

## 4. 融合状态集合（摘要，细节见 R2.2）

| 状态 | 职责 | 关键出口 |
|---|---|---|
| S0 INTAKE | 解析题面、kp、DP 计划、难度先验 | dp_plan 非空 |
| S1 DIAGNOSE | 算 dp_cap、prereq.risk、lane.eligible、strategy_params | S2/S3/S7 |
| S2 STRATEGY | L0–L3 引导主循环 | DP 通过/失败、福利、安全 |
| S3 PREREQ_PROBE | 归因探测 + 最小缺口定位 | S4（证实）/S2（证伪）/S8（物料失败） |
| S4 FILL | 只补 gap_kp 微课，禁原题结论 | S5 |
| S5 VERIFY | 三闸 check/transfer/reentry | S2（全过）/S4（续补）/S8（失败） |
| S6 L4 | 当前 DP 完整讲解，终态 | S10（或污染后续 DP） |
| S7 FAST_LANE | 高认知确认 + 迁移 | S10 / S2 |
| S8 DOWNGRADE | 同 KC 更基础变式 | S2（通过回题）/S10 |
| S9 SELF_SOLVE_AUDIT | 独立做对后的撤架审计 | S2 / S10 |
| S10 SETTLE | 掌握度双账、迁移结算、退出 | 终态 |
| S11 SAFE_EXIT | 主动离开/超时；可恢复 | 终态（可恢复） |

**状态身份优先于 verdict**：`S5` 的验证失败不能回 `S3`（防补位套补位）；`S6` 不能回 `S2`（防泄题后追问）；`S8` 的正确不能记原 DP 无辅助达标（C7）。这三条是融合架构与 V5 的结构分界线。

---

## 5. 为什么不是 V5 同构

| 维度 | V5 | 融合架构 | 结构差异 |
|---|---|---|---|
| 控制流 | verdict→`route_turn` 反应表 | 状态身份→转移表→前置条件→动作 | V5 没有"当前处于哪个教学状态"的身份；融合有 |
| 推进条件 | `correct` 即推进 | 必须有 `verified claim_ticket` | V5 纠正的是"答对"；融合纠正的是"有没有证据" |
| 前置补位 | detour 五段，transfer 失败可 bridge | 归因→三源→最小可教缺口→三闸→返回栈 | 触发、定位、返回三处都换了 |
| 形式选择 | `choose_form` 以 tier/阶段/verdict 为主，R21 兜底 | `criterion_kind` 定族→故障→预算→偏好；tier 只调面板 | 选择输入不同，不是重排 |
| 快速通道 | 单布尔跳两幕 | S7 + 确认交互 + 迁移票据 + 审计 | 从"跳过"变成"另一种有证据的路径" |
| 掌握度 | partial/skip 计正分 | strict 双账 + 两条独立证据 | 口径不同 |
| 审计 | meta 统计 | 版本化 `transition_log` + `claim_tickets` + 回放 | 可审计性不同 |

**发散真实性检查**：四份草案中至少 5 个机制被认真考虑后拒绝/修改（M1–M11），且融合后 `route_commit` 不再是 DP、L4 不再必然整题终止、快速通道从布尔改为状态——这三点都与 V5 不同，说明不是"照 V5 重画一遍"。

---

## 6. 宪法逐条落地位置

| 条款 | 融合机制 | R2 落点 |
|---|---|---|
| C1 | δ 确定性编排；renderer 只渲染；judge fault 不回落 LLM 判答 | R2.0/R2.3 |
| C2 | 单写者 `WRITER_MAP`；`state_version`；`transition_log` | R2.1/R2.3 |
| C3 | `claim_ticket` 推进门控；`stall_attribution`；判分前置条件 | R2.2/R2.6 |
| C4 | 形式静态税档；T0/T1/T2 预算；constructive floor；无障碍降级 | R2.1/R2.3/R2.9 |
| C5 | 三源缺口；可教最小缺口；三闸返回；KG 降级码 | R2.4 |
| C6 | `dp_cap`；S7 确认交互；`FASTPATH_UNVERIFIED` | R2.5 |
| C7 | strict 双账；两条独立证据；partial/skip 无正分 | R2.6 |
| C8 | L4 前置条件；`reveal_flag`；S6 终态；泄题后证据污染 | R2.2/R2.6 |
| C9 | 迁移门控；延迟后测验证设计 | R2.4.4/R5 |
| C10 | `strategy_params` 五参数；画像每维映射一个参数 | R2.1/R2.3 |

---

## 7. 融合后的已知风险

1. **状态对象膨胀**：A 的字段表 + B 的图字段 + C 的信号字段 + D 的失败字段合起来过大。R2 必须做字段裁剪：原型只保留被转移表读取的字段；其余进 `extensions`，不得成为"写了没人读"的装饰。
2. **三闸回题成本**：check+transfer+reentry 可能让补位比直接提示更慢。这是 `DESIGN_HYPOTHESIS`（B/A 都标注），R5 验证 1 要用"返回后下一步独立操作"判据，不用满意度。
3. **严格门控误伤**：`claim_ticket` 会让强学生多花一回合。D 已给二次确认（tier 3 用 selfex 作最便宜票），R2 保留。
4. **KG 覆盖 0/4**：可教性条件会让补位在真实数据上直接 `ungrounded_teach`。这不是缺陷，是诚实降级；但会让 R4 圆锥曲线原型必须自带最小 KG fixture，不能假装生产图谱可用。
5. **原型与生产判分器差异**：原型用 Python 内置判定器模拟；结论只证明"链路可运行/门控可检测"，不证明生产判定器等价。R5 需列明。
