# R3 · 宪法审核（R2 规格 rls-1.0）

> 审核对象：`reconstruction/runtime_link_spec.md`（R2）。参照：`constitution.md` C1–C10、`reconciliation_matrix.md`、`fusion_architecture.md`、四份草案。
> 只读审核；未修改规格或生产代码。判定口径：条款是否落到**可执行字段/规则**、能否被运行时审计、是否存在反例路径。

## 0. 审核结论

**FAIL。BLOCKING 7 条（B-CON-01…07）。**

规格大量吸收了草案名词（票据、三闸、租约、双账、单写者），但在四个关键处只保留了名词：LLM 判分仍可达票据与推进（T19/T20）；单写者 `commit(role)` 无法执行任何多字段组转移；三闸返回有三条旁路（CX、A07、RL-5）；`dp_status=passed`、`self_solve_audit`、`fastpath.armed` 等前置字段没有生产者。按宪法"违反任一条款标记 CONSTITUTIONAL_VIOLATION、不得进入编码队列"，当前版本不具备进入 R4 的资格。R2.12 自检"每个字段有唯一 writer 与明确 reader"与 R2.1 实际内容不符（见 §4/§2-9）。

## 1. C1–C10 逐条

| 条款 | 落地位置（R2 字段/规则） | 可验证性 | 反例路径（2–3 步） | 判定 |
|---|---|---|---|---|
| C1 | R2.0-1、R2.3.2 judge_gateway/renderer、F11、RL-0、R2.9.2-C1 | 否：只校验 rule_id 与 form 写入者，不校验 verdict_source 传播 | hint 后 free_text → LLM 判 correct → T19 第二分支（无 form/来源约束）→ T20 写票据 | FAIL |
| C2 | R2.3.1 WRITER_MAP、R2.3.3 commit、`state_version`、`transition_log` | 否：commit 单角色无法执行多组写入；guess_flag 不在 evidence_ledger 白名单；无 signal_log | T08 一回合写 verify/return_frame/invalid_streak/level/post_bridge_attempts 五组 | FAIL |
| C3 | A11（票据前置）、A12、RL-0/RL-2/RL-8 | 否：`dp_status=passed` 无写入规则，A11 前置自引用 | 某实现把 correct 直接置 passed → A11 放行 → T21 结算 | FAIL |
| C4 | R2.1.8 `input_budget`、R2.7 静态税档、R2.9 | 部分：只存计数，`target` 无规则读取，`t2_cap` 无规则读取 | 全题 T2 只要不触发其他规则即可结算，无 T0≥55% 的运行时判据 | PARTIAL |
| C5 | T08、F1/F2、R2.4.4/5/6 | 否：三闸有旁路 | S5 check 失败 → 同题换形式通过 → R2.4.4"允许返回原题"（未过 transfer/reentry） | FAIL |
| C6 | T02/T13/T14/T15、R2.5.4 `fastpath.audit` | 部分：审计字段齐，但 producer 缺失、失败可重入 | T15 置 state=failed → T13 不校验 state=none → 再次 S1/S2→S7 | PARTIAL |
| C7 | R2.6.1–6.5、RL-9、R2.9.2-C7 | 部分：strict 条件可审计；`mastery_ledger` 无 kp 键；tainted 仍可记 aided | L4 → T12b 标 tainted → 后置 DP 答对记 aided → `p_known` 上移 | PARTIAL |
| C8 | T11/F4/RL-8、T12a/b、F3 | 部分：状态级隔离成立；无输出级泄题规则；优先级无 tie-break | RL-8 与 T11 同为 P2，顺序未定；渲染器在 L2 直接说出结论不可检测 | PARTIAL |
| C9 | T08 transfer 闸、R2.4.4、R2.11 | 否：`surface_change_type` 无计算来源，闸门依赖人工标签 | 实现给迁移题打 `structure` 即过，无结构校验 | PARTIAL |
| C10 | R2.1.7 `strategy_params` 五参数 | 否：`guidance_granularity`、`representation_weight` 无任何规则读取；无 DP 合并规则 | dp_cap 仅由 `p_prior/difficulty_prior` 决定（R2.5.1），粒度参数不参与 | FAIL |

## 2. 强制检查清单

1. **FAIL（B-CON-02）**。`verdict_source=llm` 可经 T19 第二分支 → S9 → T20 开票；RL-0 的 `form∈scored` 未定义枚举；A13 只约束 binary/choice/selfex。
2. **FAIL（B-CON-01）**。R2.1 与 R2.3.1 逐项核对：`guess_flag`（R2.1.2 writer=evidence_ledger）不在 R2.3.1 白名单；`placement_verdict`（judge_gateway）与组头 writer 不一致；T20/T08/T17 均跨 3–5 个 writer。
3. **FAIL**。A11/A12/RL-2 未闭合：`dp_status=passed` 无生产者；T19/T20 绕过 A12 的 `verdict_source=deterministic`；fastpath 票据无规则生成。
4. **FAIL（B-CON-03）**。T08 与 F1/F2 正确，但 R2.4.4 CX 分支、A07"回 S2"、RL-5"回 S2" 均未过三闸；T10→S8→T17 回原题只需变式 correct。
5. **FAIL**。T14/T15/RL-4 文本闭合，但 `fastpath.armed` 无人写 → RL-4 永不命中；`fastpath.skipped` 无"呈现类"白名单（草案 D 有）；`mastery_write_log` 无 `fast_path` 标记，非劣效义务不可事后剔除样本。
6. **FAIL**。partial/skip 不计正分成立；但 tainted 的 aided 更新未被禁止（R2.6.5 只禁无辅助）；T17 变式"记 aided"未绑定提示证据；`mastery_ledger` 无法按 KC 并列展示。
7. **PASS（有条件）**。T11 + RL-8 闭合 F4；残留风险是 P2 并列无 tie-break，以及 `valid_fail_streak` 与 `valid_attempt_count` 无不变式（两计数器可漂移）。
8. **FAIL（B-CON-05）**。无 `signal_log`，`trigger_fields` 只示例 3 项，无 writer/spec/kg 版本；`state_version` 在多组写入下语义不明。
9. **FAIL**。装饰字段：`hint_count_total`、`dp_rounds`、`form_fail_streak`、`last_verdict`、`input_budget.target/t0/t1/t2`、`t2_cap`、`dp.error_space/expected_form`、`audit.loop_guard`（无规则读也无规则写）、`evidence.pending_evidence`、`form.switch_count/trial_count/moved/tax_tier/icap_claim`、`placement_required/placement_verdict`、`fastpath.skipped`；`audit.fastpath_audit` 与 `fastpath.audit` 重复。
10. **FAIL**。未标而应标：`guidance_granularity`/`representation_weight`（R2.1.7 宣称作用点，实无规则）；`frustration_score` 计分公式（T16 阈值不可复算）；`spent_ms≤1.5×` 与 `edit_count<2` 作为 strict 门槛（速度代理）；`self_report.matched` 与 `difficulty_prior` 的产出方式（regex/LLM 未定义，却进入 T03/T02）。

## 3. BLOCKING 清单

| ID | 问题与证据 | 修复建议 | 为何阻断 |
|---|---|---|---|
| B-CON-01 | 单写者不可执行。R2.3.3 `commit(new_state, role=rule.writer)`；T20 写 scaffold.level（scaffolder）+ claim_tickets（evidence_ledger）+ guess_flag；T08 写 5 组；R2.3.1 未给 rule→writer 映射；guess_flag 白名单缺项 | 规则产出 `FieldPatch{role,path,value}` 列表，commit 逐 patch 校验并作为原子事务；补齐 guess_flag；声明 rule 与 writer 的绑定表 | C2 是冻结条款。按现文，要么 commit 拒绝绝大多数转移，要么实现方绕过校验；single-writer 沦为文档声明 |
| B-CON-02 | LLM 判分可达票据。T19 第二分支无 form/`verdict_source` 约束；RL-0 `form∈scored` 未定义；T20 写票据无 deterministic 要求；A12 的票据策略被绕过 | 所有转移统一加 `form.verdict_source=deterministic`；票据只允许 A12 产生，T20 只写 audit；定义 scored 集合 | C1/C3/C7 被穿透：一次 LLM 判分即可换票、推进、写掌握 |
| B-CON-03 | 返回门控三旁路。R2.4.4"换形式通过…允许返回原题"；A07"回 S2"；RL-5"回 S2"；均不校验 transfer/reentry，且 A07/RL-5 是动作，R2.9.2-C5 只审计转移，看不见 | 删除 CX 的返回语义（只改 check 候选）；A07/RL-5 改道 S8/S10；把动作引起的目的状态变更纳入审计 | C5 明文"返回原题必须经过该验证门控"，现文允许绕过，且与 T08/F2 自相矛盾 |
| B-CON-04 | 关键前置字段无生产者：A11 需 `dp_status=passed` 但无规则写；T20 读 `self_solve_audit` 但无规则写；T14 需 verified 票据但 fastpath 无开票规则；`fastpath.armed` 无人置位 | 为每个前置字段写明"哪条规则、哪一回合、哪个 writer 写入"；补 A11a（结算 passed+消费票据）、fastlane 开票规则、T02 置 armed | C3 的可执行形态是前置条件可验证；无来源即恒假或由实现者临时补写，等于回到"correct 即 passed" |
| B-CON-05 | 审计不可回放。R2.0-3 声称 `(initial_state, signal_log)` 重放，但 R2.1.11 无 signal_log；TransitionEvent 无 writer/版本/原始信号；`rule_log.inputs_digest` 无原值 | 增 signal_log（payload+judge 输出+digest）；trigger_fields 改为规则读取全集；event 加 writer_role/spec_version/kg_version | C2 要求审计轨迹；R2 自定验收标准要求"留什么审计"，当前无法回答 |
| B-CON-06 | 规则读未定义字段，违反 F10：`return_ticket`（T08/A11）、`stall_attribution`（R2.0-5 与 R2.1.4 `attribution` 不一致）、`stall_epoch`、`l4_postcheck`、`gap_candidate`、`teach_done`、`evidence_gap`、`prereq_unclosed`、`exit_offer`、T19"本轮无 hint" | 统一命名并入 R2.1 字段表，或删除对应分支 | R2.0-8 规定缺字段不执行；按现文 T05/T08/T12a/T19 四条主转移均不可执行，门控链断裂 |
| B-CON-07 | C10 形式主义映射。`guidance_granularity` 宣称作用于"DP 合并阈值"，但全篇无合并规则；`representation_weight` 宣称作用于形式族排序，但 R2 无 form 选择规则表（草案 C 的 P0–P7 未吸收） | 补 form 选择规则表与 DP 合并规则（granularity 进入 dp_cap），或降级并声明 C10 仅部分满足 | C10 要求画像维度对应"链路参数"；认知维度唯一参数不可执行，等于未进策略层，而 R2.1.7 明写"C10 强制" |

## 4. MAJOR / MINOR

- **MAJOR** T13 允许快速通道失败后重入 S7（未校验 `fastpath.state=none`），`loop_guard` 无规则读取。
- **MAJOR** 优先级无 tie-break：RL-8 与 T11 同为 P2；A01–A13 无 priority 列，A12 与 T19 同回合次序未定，δ 的"同输入同输出"不可证。
- **MAJOR** `mastery_ledger` 无 kp 维度，C7 的"无辅助/含辅助并列"只能按会话聚合，无法按知识点展示。
- **MAJOR** tainted 证据可经 aided 更新 `p_known`（R2.6.5、RL-9 只拦无辅助）。
- **MAJOR** 无输出级泄题规则：R2.3.2 仅在 renderer 禁止项写"输出经泄题检查"，无字段、无规则；`find_leak` 在 R2.10 标 KEEP，但 R2.1 无对应结果字段。
- **MAJOR** 三闸的 check/transfer/reentry 没有票据类型（R2.6.4 表缺三行），T08 要求"每闸有 evidence_ledger 记录"却无开票规则。
- **MAJOR** `frustration_score` 无计分公式（草案 A 的表未吸收），T16 不可复算。
- **MINOR** `self_report`/`difficulty_prior` 来源未定义，却分别进入 T03/T02 的"确定性"判据。
- **MINOR** `evidence_n` 与 `independent_evidence_n` 命名不一致；`evidence_tainted` 是 dict，R2.6.1 按 bool 读。
- **MINOR** `form_failure_count` writer 为 scaffolder 而非 judge_gateway，形式故障归因链断裂。
- **MINOR** 草案的可执行件在 R2 丢失：草案 C 的 P0–P7 形式选择、草案 D 的 `fast_path_skipped` 白名单、草案 A 的"回原题按钮→T15"规则。名词保留、规则丢失，正是"吸收机制"与"抄名词"的分界。

## 5. 最容易被形式主义欺骗的一处

**R2.3.1 WRITER_MAP + R2.3.3 commit**。13 行角色 × 字段白名单看起来是 C2 最硬的落地：有表、有异常码、有版本号、有 R2.9.2 自动审计。但 `commit(role)` 只接受单一角色，而 T08/T17/T20 等核心转移天然跨 3–5 个字段组；按规格实现，commit 必然拒绝这些转移，实现方只能放宽校验或让动作绕过 commit——两种结果都使 single-writer 失效。更微妙的是 R2.9.2-C2 只检查"字段写入是否在 map 中"，而一个真正按 map 拆分的实现根本走不到这条检查。审核者看到 13×N 的表就勾选 C2，却不会追问"哪条规则能以单一角色完成一次转移"。次席是 `claim_ticket`：它看起来把 C3 变成了一行前置条件，实际被 T19/T20 绕开。
