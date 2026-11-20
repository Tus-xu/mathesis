# R4 · 最小可运行链路原型走查

> 日期：2026-10-28。位置：`reconstruction/prototype/`。规范：`runtime_link_spec.md` rls-1.2。
> 目的不是演示效果，而是暴露规格中不可实现或自相矛盾的地方。原型只覆盖两条闭环与失败注入，不接生产代码、不调用真实 LLM。

## 0. 运行与证据

```text
python -m reconstruction.prototype
python -m pytest reconstruction/prototype/tests -q
# 6 passed
```

原型包含：

| 组件 | 文件 | 说明 |
|---|---|---|
| 状态对象 | `runtime.py::_initial_state` | JSON 可序列化；`audit.state_version`、`signal_log`、`transition_log`；schema `rls-1.2` |
| 原子补丁提交 | `runtime.py::StateStore` | 每个 patch 带 role；`WRITER_MAP` 校验；越权抛 `StateWriteDenied` |
| 确定性编排 | `runtime.py::Orchestrator` | 读取状态/信号→守卫→转移→动作；无 LLM 调用 |
| 渲染器 | `runtime.py::TemplateRenderer/ForbiddenRenderer` | 只接收 `issue_form/settle` intent；不选动作；测试断言 intent 集合 |
| 判定器 | `runtime.py::judge` | cloze/assemble/binary/sequence/selfex/numline；确定性返回 verdict/signature |
| KG 与最小缺口 | `runtime.py::KG/Orchestrator._locate_gap` | approved 边、可教性、就绪、p_known/evidence_n；fixture 4 节点 2 边 |
| 三闸与返回 | `runtime.py::_handle_verify` | check/transfer/reentry；clean/scaffolded 两种返回 |
| 快速通道 | `runtime.py::_handle_fastlane` | 确认（排序+理由）→迁移→ADVANCE；失败 T15 回 S2 并 taint |
| 失败注入 | `tests/test_runtime.py` | FD-1 猜对无理由/无迁移；FD-5 迁移失败；T08b 支架返回 |

## 1. 圆锥曲线：前置追溯闭环

题：椭圆 `x²/4 + y²=1`，直线 `y=kx+1` 交于 A,B，且 `OA·OB=0`，求 k。标准解：联立得 `(1+4k²)x²+8kx=0`；韦达 `x1+x2=-8k/(1+4k²)`、`x1x2=0`；`x1x2+y1y2=0` 得 `k=±1/2`。

DP：`dp1` 联立消元（KC SUBST）→ `dp2` 韦达（KC VIETA）→ `dp3` 垂直条件（KC PERP）。KG：`VIETA --PREREQUISITE--> SUBST`（procedural, approved, verified_at）。

实际 trace（`python -m reconstruction.prototype`）：

| 回合 | 状态 | 事件 | 关键字段 |
|---|---|---|---|
| 1 | STRATEGY | dp1 正确 | `mastery[SUBST].unaided=1`；推进 dp2 |
| 2–3 | STRATEGY | dp2 同签名错误 ×2 | `invalid_streak=2`、`same_wrong_signature_streak=2`、`level=1` |
| 4 | STRATEGY | 归因 probe，学生选“前置”+自述 | `attribution.kind=prerequisite`；`self_report.matched=true` |
| 5 | PREREQ_PROBE | 缺口探针（SUBST）答错 | `gap_signal={I:1,K:1,S:1,P:0,n:3}`；`probe_confirmed=true` |
| 6 | FILL | 讲解卡确认 | `teach_done=true`；`check_spec` 就绪 |
| 7–9 | VERIFY | check/transfer/reentry 全过 | `return_mode=clean`；`detour.status=passed`；`level=0` |
| 10 | STRATEGY | dp2 重答正确 | `ticket.kind=aided`；`mastery[VIETA].aided=1`、`unaided=0`；`kp_flags[VIETA].detoured=true` |
| 11 | SETTLE | dp3 正确 | `mastery[PERP].unaided=1` |
| 12 | SETTLE | 最终迁移正确 | `exit_reason=completed` |

结算：`SUBST unaided=1`、`VIETA aided=1 / unaided=0`、`PERP unaided=1`。`audit_constitution` 返回 `[]`。

失败注入（`test_scaffolded_return...`）：reentry 答错 → T08b 支架返回，`return_mode=scaffolded`、`level=2`；随后 dp2 正确只记 `aided`，`unaided=0`。证明“补位后的正确不会冒充无辅助达标”。

## 2. 函数：快速通道闭环

题：`f(x)=x³−3x`，求单调区间。快速通道条件：`dp_plan` 1 项、`dp_cap=1`、`p_prior=0.92`、`difficulty_prior=0.90`。

实际 trace：

| 回合 | 状态 | 事件 | 关键字段 |
|---|---|---|---|
| 1 | FAST_LANE | 确认卡：排序 4 卡 + 理由 r1 | `fastpath.armed=true`；确认/迁移不计入 `dp_attempt_no` |
| 2 | FAST_LANE | 迁移 `x³−3x²` 区间正确 | `fastpath.transfer_pass=true`；`ADVANCE(kind=fastpath_verified)` |
| 3 | SETTLE | 结算 | `mastery[MONO].unaided=1`；`fastpath.state=passed`；`audit.FASTPATH_UNVERIFIED=true` |

失败注入（`test_fastpath_transfer_failure...`）：迁移答错 → T15 回 S2、`fastpath.state=failed`、`evidence_tainted[dp1]=true`；随后作答只记 `aided`，`unaided=0`。系统没有“确认通过就退出”的路径。

## 3. 失败链路：FD-1 伪装理解

注入：binary 选对（1/3），理由选项错，无迁移。

| 回合 | 状态 | 事件 | 结果 |
|---|---|---|---|
| 1 | STRATEGY | binary correct + reason=false | T19 → SELF_SOLVE_AUDIT；不发推进 |
| 2 | SELF_SOLVE_AUDIT | selfex 错 | 审计失败；发迁移 |
| 3 | SELF_SOLVE_AUDIT | 迁移错 | T20b：`guess_flag=true`；`ADVANCE(kind=aided)`；`unaided=0`、`aided=1` |

`audit_constitution` 返回 `[]`；票据 kind=aided，strict 拒收为 unaided。说明“做对但无理由/无迁移”不能换到无辅助掌握。

## 4. 走查暴露的规格缺陷与回流

| # | 缺陷 | 回流 |
|---|---|---|
| R4-1 | 单写者前缀匹配把 `prerequisite.verify_template_exists` 误判成 `prerequisite.verify.*` | R2.3.1 增加字段边界匹配约束 |
| R4-2 | 快速通道确认/迁移若计入 `dp_attempt_no`，strict 会把首答判成重试 | R2.5.2 明确确认/迁移不计入 DP 计数 |
| R4-3 | T14→S10 与 T21 最终迁移可能重复 | R2.5.2 明确快速通道迁移已满足 T21 |
| R4-4 | 转移事件只记 patch 路径，审计无法核对写入值 | R2.9.1 增加 `value_digest` |
| R4-5 | 到期补位直接回 S2 会绕过 C5 | 实现按 T10b→S8/S10；原型只覆盖到期结算 |
| R4-6 | 原型无 `numline` DOM，区间答案用 cloze 承载 | R2.7 允许 `cloze(interval_notation)`；不宣称 numline DOM 已跑通 |

## 5. 原型未覆盖（诚实清单）

- L4 完整路径与 `reveals_downstream` 分支；S8 降档完整闭环；`figure_probe`/`numline` 前端组件。
- 真实 LLM renderer 与判分语义标签；生产 KG 覆盖（真实 kb 0/4）；教师端审计面板。
- 诊断准确性、迁移同构度、快速通道非劣效、延迟后测——全部仍是 `DESIGN_HYPOTHESIS`/`FASTPATH_UNVERIFIED`。

## 6. 结论

原型满足 R4 的六项强制要求：状态对象、确定性编排、仅渲染器、真实前置补位闭环、快速通道闭环、至少一条失败链路的检测与阻断（实际覆盖 FD-1、FD-5，并实现 FD-2 的二次绕行/租约守卫）。它证明“链路可运行、门控可检测”，不证明“促进理解”——后者归 R5。
