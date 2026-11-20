# 草案 A：状态机优先的引导式解题链路

> 视角：学习者状态如何变化。不参考其他草案，不修改生产代码。
> 不变量：`(state, signal) → δ → render_intent → commit → state'`。δ 每回合只求值一次；LLM 只填 `render_intent.text_slots`，不选动作、不改状态。任何字段缺引用即 `UNGROUNDED_DECISION`。
> 与 V5 的根本差别：V5 是「判答后按 verdict 查反应表」，本设计是「先有状态身份，才有合法转移」。

## 0. δ 求值契约

- 输入信号只来自两类确定性产物：judge 九字段（`verdict / misconception / error_move / uptake …`）与前端结构化 payload（`choice / segments / drops / values`）。自然语言先经 judge 归一；未判出 verdict 的输入记为 `clarify`，不触发任何转移。
- 每回合至多求值一次 δ；`commit` 版本冲突则整回合回滚，禁止半写。
- 不在转移表中的迁移记 `ILLEGAL_TRANSITION`，状态不变并发安全卡，不得由 LLM 临时补一条规则。
- 渲染失败可重试，重试不改变状态；文案长短、语气、是否复述，都不参与判定。

## 1. 状态集合

| 状态 | 进入语义 | 退出语义 |
|---|---|---|
| S0 INTAKE | 学生提交/拍照/选题；解析题面、kp，生成 `dp_plan` | `solve_state=ready ∧ dp_plan≠[]` |
| S1 DIAGNOSE | 只读画像与 `dp_plan`；算 `dp_cap`、`prereq.risk`、`lane.eligible` | 分流至 S2/S3/S7 |
| S2 STRATEGY | 当前 `current_dp_id` 的 L0–L3 引导，唯一主循环 | dp 通过/失败，或福利、安全转移 |
| S3 PREREQ_PROBE | 沿先修边定位 `gap_kp`，发根因探测（不碰原题答案） | 证伪→S2；证实→S4；物料失败→S8 |
| S4 FILL | 只补 `gap_kp` 微课，禁用原题结论 | `teach_done` |
| S5 VERIFY | 三闸：check / transfer / reentry | 全过→S2；续补→S4；失败→S8 |
| S6 L4 | 完整讲解当前 dp；本 dp 吸收态 | 仅 S10/S11；回 S2 为非法转移 |
| S7 FAST_LANE | 单 dp 高认知确认 + 迁移，不做全程引导 | S10 或降回 S2 |
| S8 DOWNGRADE | 同 kp 更基础变式，原题挂 `return_ticket` | S2/S10 |
| S9 AUDIT | 学生无辅助做对后的撤架审计 | S2 或 S10 |
| S10 SETTLE | 掌握度分列、迁移结算、退出 | 终态 |
| S11 SAFE_EXIT | 离开/超时；持久化恢复点 | 终态（可恢复） |

S3 只能从 S1/S2 进入；S5 失败不得回到 S3，否则会出现「补位套补位」。S6 与 S11 之间没有别的出口。

## 2. 最小状态对象

根对象 `ls`，随 `plan` JSONB 持久化（KEEP V5 载体，零迁移，C2）。写入者白名单 `WRITER_MAP` 在 `commit` 校验，跨写抛 `STATE_WRITE_DENIED`。

| 组 | 字段（类型） | 唯一写入者 | 读取者 | 版本策略 |
|---|---|---|---|---|
| 题目 | `problem_id, problem_hash` (str) | intake | all | 创建后不变 |
| 题目 | `dp_plan` (list[{dp_id, subgoal, criterion_ref, expected_form}]) | intake | δ, servicer | S0 后不可变；重规划 `state_version+1` |
| 题目 | `dp_cap` (int) | diagnoser | δ | 每次 DIAGNOSE 覆盖 |
| 题目 | `current_dp_id` (str) | router | all | 每次 commit 覆盖 |
| 题目 | `dp_status` (dict: open/passed_route/passed/failed/closed_revealed) | router | δ | 单调，不回退 |
| 认知 | `p_prior` (dict dp→float) | diagnoser | δ | 每次 DIAGNOSE 覆盖 |
| 认知 | `p_known` (dict dp→float) | bkt | δ, settler | 单调更新 |
| 认知 | `evidence_ledger` (list) | verdict_ledger | δ, settler | append-only |
| 认知 | `misconception_hits` (dict m→int) | verdict_ledger | δ | 累加 |
| 认知 | `unaided_pass, aided_pass` (int) | settler | audit | 仅 SETTLE 写 |
| 认知 | `fragile_flag` (bool) | verdict_ledger | δ | 每 dp 重置 |
| 认知 | `guess_flag` (bool) | auditor | δ | 每 dp 重置 |
| 支架 | `level, turn_level` (int) | scaffolder | δ, form_router | 0–4；`turn_level` 记学生本轮所答卡的档位，下一张卡发出前重置 |
| 支架 | `level_history, hint_ledger` (list) | scaffolder | audit, settler | append-only |
| 支架 | `reveal_flag` (bool) | scaffolder | δ | dp 关闭后不变 |
| 支架 | `form_current` (str) | form_router | δ | 每次出卡覆盖 |
| 支架 | `invalid_streak, dp_rounds` (int) | counter | δ, welfare | 单调；切 dp 归零 |
| 前置 | `risk` (bool) | diagnoser | δ | DIAGNOSE 写 |
| 前置 | `gap_kp` (str) | prereq | δ | 单值 |
| 前置 | `depth, count, fill_attempt` (int) | prereq | δ | 硬上限，只增 |
| 前置 | `blocked_kps` (set) | prereq | δ | 只增 |
| 前置 | `verify` {check_pass, transfer_pass, reentry_pass, fail_count} | verifier | δ | 每闸一次判定 |
| 前置 | `return_ticket` {origin_dp, level, subgoal_spec} | prereq | δ, scaffolder | 一票制，消费即清 |
| 快速通道 | `lane.eligible` (bool) | diagnoser | δ | DIAGNOSE 写 |
| 快速通道 | `lane.state, confirm_verdict` (str) | lane_ctl | δ | 单向 |
| 福利 | `affect_neg_hits, skip_count, dwell_ratio, frustration_score` | counter | δ | 5 轮滑窗 |
| 福利 | `explicit_giveup, giveup_confirm` (bool) | intent | δ | 每回合重置 |
| 福利 | `downgrade_state, variant_id` (str) | welfare_ctl | δ | 单值 |
| 审计 | `state` (str) | router | all | 状态唯一真源 |
| 审计 | `transition_log` (list) | router | 回放/审核 | append-only |
| 审计 | `loop_guard` (dict) | counter | δ | 单调 |
| 审计 | `exit_reason` (str) | router | settler | 终态写一次 |
| 审计 | `l4_postcheck` (str) | auditor | δ | 每 dp 一次 |
| 审计 | `state_version` (int) | store | all | 每次 commit +1 |

`bkt` 不写 `evidence_ledger`，`verdict_ledger` 不写 `p_known`，`scaffolder` 不写计数器——三权分立是 C2 的可执行形态。版本策略不是为审计好看，而是让任意一次教学决定都能被回放解释。

## 3. 转移表

δ 按 P0 安全 → P1 福利/泄题 → P2 闸门 → P3 策略顺序匹配，首条命中即出。优先级不是建议：P0 命中即返回，后续规则不得覆盖；P1 同理。这样安全退出永远优先于教学动作，L4 与降档也不会被策略规则抢走。

| ID | 转移 | 触发（字段+阈值） | 前置 / 阻断 | 优先级 | 类型 |
|---|---|---|---|---|---|
| T01 | S0→S1 | `solve_state=ready ∧ dp_plan≠[]` | `problem_hash` 非空 | P2 | 自动 |
| T02 | S1→S7 | `lane.eligible ∧ dp_cap==1 ∧ p_prior[dp]≥0.85` | ¬`solve_failed`；¬`fragile_flag`；阻断：`solve_pending` | P2 | 自动 |
| T02b | S2→S7 | 剩余 dp 数==1 ∧ `p_known[dp]≥0.85 ∧ lane.state=none ∧ invalid_streak==0` | ¬`reveal_flag`；阻断：本轮有 hint | P2 | 自动 |
| T03 | S1→S3 | `prereq.risk ∧ p_prior[dp1]<0.40 ∧ gap_kp∈ancestors(dp1) ∧ depth<2 ∧ count<2` | 阻断：zero_adjacency、gap 非祖先、blocked | P2 | 自动 |
| T04 | S1→S2 | 其余且 `dp_plan≠[]` | — | P3 | 自动 |
| T05 | S2→S3 | `invalid_streak≥2 ∧ misconception_hits 指向祖先 kp` | 阻断：`reveal_flag`、depth≥2、count≥2、`blocked_kps`、同 origin_dp 已绕 2 次 | P2 | 自动 |
| T06 | S3→S4 | probe `verdict=wrong`（根因证实）且 gap 物料非空 | depth≤2；阻断：物料缺失或泄题→T06b | P2 | 自动 |
| T06b | S3→S8 | 物料缺失 ∨ 泄题重试后仍命中 | 阻断：`variant_id=null` | P1 | 自动 |
| T07 | S3→S2 | probe `verdict=correct`（根因证伪） | 回写 `level=return_ticket.level+1` | P2 | 自动 |
| T08 | S4→S5 | `teach_done ∧ verify.check_spec≠null` | `fill_attempt≤2`；阻断：泄题命中→T06b | P2 | 自动 |
| T09 | S5→S2 | `check_pass ∧ transfer_pass ∧ reentry_pass ∧ return_ticket.origin_dp==current_dp_id` | 每闸须有 `evidence_ledger` 记录；阻断：任一 false、reentry 未判 | P1 | 自动 |
| T10 | S5→S4 | `¬check_pass ∧ verify.fail_count<2 ∧ fill_attempt<2` | 同 gap 未 blocked | P2 | 自动 |
| T11 | S5→S8 | `verify.fail_count≥2 ∨ ¬transfer_pass ∨ reentry 二次未过` | 阻断：`variant_id=null` | P1 | 自动 |
| T12 | S2→S6 | `explicit_giveup=true` | ¬`reveal_flag`；本 dp 任意尝试非必需 | P1 | 自动 |
| T13 | S2→S6 | `level==3 ∧ invalid_streak≥2 ∧ dp_rounds≥4 ∧ giveup_confirm=true` | 阻断：无确认、`evidence_ledger` 无本 dp 尝试 | P1 | 需学生确认 |
| T14 | S6→S10 | `l4_postcheck≠null` | `reveal_flag=true`；S6→S2 非法 | P1 | 自动 |
| T15 | S2–S5/S7/S9→S8 | `frustration_score≥3`（5 轮窗）∨`invalid_streak≥3` | 阻断：已在 S8/S10/S11、`variant_id=null` | P1 | 自动 |
| T16 | S8→S2 | variant `verdict=correct ∧ return_ticket` 有效 | 原 dp `open`；阻断：variant 连败 2 次 | P2 | 自动 |
| T17 | S0–S9→S11 | `exit_signal ∨ idle_rounds≥2 ∨ session_timeout` | — | P0 | 自动 |
| T18 | S2→S9 | `correct ∧ turn_level==0 ∧ 本轮无 hint（hint_ledger 无当前轮条目）∧ ¬reveal_flag` | dp 未 passed | P2 | 自动 |
| T19 | S9→S2 | selfex∧transfer 通过且仍有 open dp | 写 `level_history{event:withdraw}` | P2 | 自动 |
| T20 | S9→S2 | selfex∨transfer 失败 | `guess_flag=true`，`level=1`，掌握度不罚 | P2 | 自动 |
| T21 | S2/S9→S10 | 所有 dp∈{passed, closed_revealed} | 迁移题在 S10 内发出并判定 | P3 | 自动 |
| T22 | S7→S10 | `lane.confirm_verdict≠null ∧ transfer_pass` | 阻断：confirm 未答 | P2 | 自动 |
| T23 | S7→S2 | confirm 或 transfer 失败 1 次 | 二次失败并入 T21/T15 | P2 | 自动 |

同优先级按表序匹配；`T02b` 与 `T06b` 是为补齐「策略入快车道」「补位物料失败」两条边而设。

### 禁止的转移

| # | 禁止 | 理由 |
|---|---|---|
| F1 | S4→S2（绕过 S5） | C5：补位不得直接回原题 |
| F2 | S5→S2 且 `transfer_pass=false` | C5/C9；V5 现状「迁移失败直接 bridge」必须废止 |
| F3 | S6→S2 | 泄题后回提问循环；研究记录 23.7% 会话会直接交出答案（Hou 2026） |
| F4 | S2→S6 且无本 dp 尝试、¬`explicit_giveup` | C8 泄题红线 |
| F5 | any→S10 无 `evidence_ledger` | C3/C7 |
| F6 | S8 的 correct 计入原 dp `unaided_pass` | C7 口径分列 |
| F7 | S3 `depth>2` 或 `gap_kp∈blocked_kps` | 循环归因（纪律 3） |
| F8 | S7→S10 未发 confirm 交互 | C6：快速通道要认知确认，不是跳过 |
| F9 | `reveal_flag=true` 的 dp 再次发 L0 | 已泄题，后续证据不可作掌握 |

## 4. 四个必答问题

**(a) 何时回原题 / 门控验证什么。** 只有 T09 三闸同时为真才回：`check_pass`（gap kp 新题，确定性判分）、`transfer_pass`（同结构异表面）、`reentry_pass`（原 dp 的**子目标**，spec 存于 `return_ticket.subgoal_spec`，在 `level≤return_ticket.level` 下判）。reentry spec 必须由 `criterion_ref` 程序化生成；生成失败即不返回、转 S8，绝不降级为口头确认。「看完 / 回原题」按钮不改变状态：`exit_signal` 若在 S3–S5 命中，按 T15 转降档，不触发 T09；这样 C5 不被按钮绕过。回题后 `level=max(0, return_ticket.level-1)`，`return_ticket` 清空，`verify` 归零。门控收益是 `DESIGN_HYPOTHESIS`；「不设门控会复制 V5 的 bridge 漏洞」是已记录事实。

**(b) L4 与降档的分界。** L4 是「揭示当前 dp」，只两条路：`explicit_giveup` 自动；`ladder_exhausted ∧ giveup_confirm` 需确认（C8）。降档是「换一道更基础的题」，不揭示原题：`frustration_score≥3` 或 `invalid_streak≥3` 自动（welfare floor）。先降档、后 L4；L4 一旦发生，`dp_status=closed_revealed`，本 dp 不再接受掌握证据，整题进入 S10 结算而不转到其余 dp——已泄题的题面继续作答，证据已被污染。C8 的第二个例外（题低于学生最低决策点）不映射为 L4，而映射为 S7 快速通道，避免「太简单」退化成「直接给答案」。

**(c) 挫折降级的字段与阈值。**

| 信号 | 字段 | 计分 |
|---|---|---|
| 负向措辞（`NEGATIVE_EMOTION_RE` 命中） | `welfare.affect_neg_hits` | +1/次 |
| 跳过 | `welfare.skip_count` | +1/次 |
| 异常耗时 | `welfare.dwell_ratio`（本轮 spent_ms / `FORM_BASE_MS`，窗内中位） | ≥2.5 → +1 |
| 连续无效 | `scaffold.invalid_streak` | ≥3 → +2 |
| 触发 | `welfare.frustration_score` | 5 轮窗内 ≥3 → T15 |

`dwell_ratio` 的基线来自常量非实测，阈值标 `UNGROUNDED_DECISION`，需首批真实会话校准。降档后 `level=1`、原 dp 保持 open，`return_ticket.origin_dp` 不动；变式通过才 T16 回题，否则 S10 以「含辅助」结算。

**(d) 独立解决撤架。** 触发 T18：`correct ∧ turn_level==0 ∧ 本轮无 hint ∧ ¬reveal_flag`（此前有辅助也可）。S9 只做两件事：一次 selfex（为什么这一步成立）+ 一道同结构迁移。双过 → `level_history{withdraw, cause:self_solve}`、`level=0`、写结算：若本 dp 首答即无辅助正确则 `unaided_pass+1`，否则 `aided_pass+1` 且 `independent_after_support+1`（C7 分列）。任一失败 → T20 回题 `level=1`、`guess_flag=true`，不扣掌握度。撤架按证据而非轮次，`level_history` 只记事件，不参与下一次升级计算。这条路径替代 V5「答对即推进」的隐含假设，效果标 `DESIGN_HYPOTHESIS`。

## 5. 防循环

| 循环 | 阻断字段 | 规则 |
|---|---|---|
| detour 反复 | `prereq.count≤2`、`depth≤2`、`blocked_kps`（同 gap fail/skip≥2）、`loop_guard.detour_reentries` | 同 origin_dp 第 2 次绕行后禁用 T05，只余 T12/T15 |
| L4 后回提问 | `reveal_flag`、`dp_status=closed_revealed`、δ 白名单、`loop_guard.l4_returns` | S6→S2 不在表中；`l4_returns` 只作违规审计，正常为 0 |
| 验证失败反复补 | `verify.fail_count≤2`、`fill_attempt≤2`、`reentry_attempt≤1` | 超限 T11；同 gap 不得第 3 次 FILL |
| 状态原地打转 | `loop_guard.state_repeat`（同 state 且 ledger 未增）≥3 | 强制出口确认或降档 |

四类循环的共同点是没有字段能证明「已经试过且无效」；补上这个字段，循环就变成可判定的边界。

## 6. 圆锥曲线走查

题：椭圆 `x²/4+y²=1`，弦 AB 中点 `M(1,1/2)`，求 AB。`dp_plan`：DP1 选路线（点差/联立，`no_score`）；DP2 联立后韦达 + 中点；DP3 判别式 Δ>0。

| # | 输入信号 | δ 判定 | 字段变化 |
|---|---|---|---|
| 1 | 提交题目 | T01，S0→S1 | `dp_plan` 3 项，`dp_cap=3`，`p_prior={dp1:0.55,dp2:0.33,dp3:0.45}` |
| 2 | 诊断完成 | T03 的 `p_prior[dp1]<0.40` 不满足→T04 | `prereq.risk=true` 仅记录不行动；S2 |
| 3 | DP1 选「联立」 | route 判定 `no_score`，不发 T18 | `dp_status[dp1]=passed_route`；S2 进 DP2 |
| 4 | DP2 首答：韦达符号错 | `verdict=wrong`→`invalid_streak=1`，L1 提示 | `evidence_ledger+1`（unaided 尝试，失败）；`level=1` |
| 5 | DP2 再错 | `invalid_streak=2 ∧ 祖先 kp 命中`→T05 | S3；`depth=1,count=1`，`gap_kp=根与系数`，`return_ticket{dp2,level:1}` |
| 6 | 根因探测答错 | T06 | `verify` 初始化；S4，`fill_attempt=1` |
| 7 | check 过、transfer 过、reentry（用中点条件写 `x1+x2=?`）过 | T09 三闸全真 | `reentry_pass=true`；`return_ticket` 清空；`level=0`；S2 |
| 8 | DP2 重答正确、本轮无提示 | T18（`aided_in_dp` 由 `hint_ledger` 推出） | S9；selfex + 迁移过→T19，`level_history{withdraw}`，`dp2=passed` |
| 9 | DP3 首答 Δ 判断正确 | 首答即无辅助，直接记 unaided，无需 S9 | `unaided_pass=1`；T21 |
| 10 | S10 内迁移题（换椭圆与中点）通过 | 结算完成 | `aided_pass=1`，`independent_after_support=1`，`exit_reason=completed` |

该走查的关键不是答案，而是每个判定都能落到字段：第 5 步若 `p_prior` 未低于阈值，T05 不会触发；第 7 步若 reentry 未判，T09 不会触发；第 8 步若本轮发过 hint，T18 不会触发。链路里没有一处依赖「看对话感觉学生懂了」。

## 7. 与 V5 的关系

| V5 机制 | 决策 | 理由（宪法） |
|---|---|---|
| `route_turn` T0–T18 反应表 | REPLACE | 只有 verdict→动作，没有状态身份，表达不了回题门控（C1/C3） |
| `policy.phase` 五阶段 | REPLACE | phase 与真实闸门正交，detour=0 即证其不承载转移（C2） |
| `plan.steps` 固定求解链 + `current_step` | REPLACE | 21 步源自 LLM 分解；改为 `dp_plan`+`dp_cap`（C6，F1/F12） |
| `stage` 读题三幕/planning | DROP（低 `p_prior` 保留） | 一律三幕放大了简单题成本（C6） |
| `tier` 与 `tier_of` | KEEP 作先验，REPLACE 其唯一出口地位 | C10：画像须映射到粒度、撤退阈值、追溯深度等参数 |
| detour 五段（probe/teach/check/transfer） | KEEP；REPLACE「transfer 失败也 bridge」 | C5：返回必经验证门控 |
| `fast_path` 布尔标记 | REPLACE 为 S7 状态 | C6：要确认性交互，不是只跳过两幕 |
| `round_budget=8` | DROP 作主控，KEEP 作安全网 | C6：轮次不是质量指标 |
| 掌握度权重（partial 记 correct） | REPLACE 为 strict 两账 | C7：无辅助/含辅助分列 |
| `is_oversplit` 只标记 | DROP | 标记不改变链路，等于没修 |
| `no_score` 的 route_commit、`was_revealed` | KEEP | C3/C8：判分证据与泄题隔离已正确 |
| `detours[]`+`blocked_kps`+单会话 2 次 | KEEP | 循环防线可复用（纪律 3） |

KEEP 的是能力面：`plan` 载体、judge 信封、形式组件与判定器；REPLACE 的是控制流，不是重写能力。

## 8. V5 没有的新机制

**REENTRY_GATE（三闸回题门控，含 reentry 子目标闸）**。V5 的 detour 有 check、有 transfer，但 transfer 失败仍 bridge，且返回后没有对原 dp 子目标的再验证。新机制把「返回原题」本身当成一个需要判定证据的状态转移：`check_pass ∧ transfer_pass ∧ reentry_pass ∧ return_ticket 匹配`，任一缺失都转 S8。它直接修已记录故障「迁移进入验收未实现、detour transfer 失败直接 bridge」，并把 C5 从文档条款变成 δ 的一行前置条件。配套两个较小新机制：`SELF_SOLVE_AUDIT` 修「答对即通过/熟手撤架缺证据」；`dp_cap` 由 `p_prior` 推导并强制合并，修 21 步与「快速通道只标记不重写链路」。新机制不增加界面按钮，只增加状态字段。

已考虑并拒绝：让 LLM 判断「学生是否准备好回原题」（违反 C1/C3）；用轮次预算代替状态门控（C6 明确轮次不是质量指标）。可观测差异：V5 的 detour 结束事件只有 passed/skipped；新机制多出 `reentry_pass` 与 `return_ticket` 两个可统计字段，返回质量可直接进事件流。

## 9. 未接地与假设

- `UNGROUNDED_DECISION`：L4 后一次 selfex 是否足以代表理解，目前无字段可证；只作收尾交互，不作掌握证据。
- `UNGROUNDED_DECISION`：`dwell_ratio` 基线取 `FORM_BASE_MS` 常量，非本仓实测。
- `DESIGN_HYPOTHESIS`：三闸回题使回原步首次独立通过率提升；降档维持自我效能；独立审计降低伪掌握。三者均待 P7 迁移/延迟测。

状态机只保证每个决定可判定、可回放，不保证教学有效；有效性归 P7。
