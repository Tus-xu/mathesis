# P6 三视角审核记录与修复状态

> 日期：2026-10-28。
> 审核文档：`review_e1_teaching.md`（教学有效性，9 BLOCKING）、`review_e2_curriculum.md`（高中数学适配，4 BLOCKING）、`review_e3_usability.md`（对抗性可用性，6 BLOCKING）。
> 规则：至少两个视角标记 BLOCKING 的条目必须修改并复审；分歧用证据解决，不用投票。本文件只记录可验证状态，不替代审核原文。

---

## 1. 共识 BLOCKING（≥2 视角）

| # | 问题 | 提出方 | 修复 | 复验证据 | 状态 |
|---|---|---|---|---|---|
| C1 | 无错复述仍说「藏了一处错误」，两条分支都假认错 | E3-01（E1 亦提复述证据弱） | 卡头/token/成功/失败文案按 `flawed` 分支；无错时「全部正确」判对、误指句子只提示不记 reading 误概念 | `main.py::_emit_reading_act2/_on_reading_interact`；`RestateCheck.vue`；真实截图 `evidence/v5-restate-first-move.png` | **PASS（文案/判定）**；证据强度仍只能算「审题线索」 |
| C2 | 「全部正确」与句子可同时选中，提交只发全对 | E3-02 | 两状态互斥（点句子清全对） | `RestateCheck.vue::pickSentence` | **PASS** |
| C3 | numline 真值与前端分段不是同一 tick；正确学生被判错并误诊前置 | E1 B2、E2 B3、E3-06 | sign 真值改为 SymPy 从 `f'(x)=…` 求根/陈述句解析，按同一 tick 分区采样；解析失败不发卡；`-2/-2.0`/反向端点/全错段已修 | `ix_materials.py::_sign_table_from_assertion`；`test_sgv5_judge_fixes.py::TestSignTableFromDerivative/TestSignStatementParser/TestNumlineNormalization` | **PARTIAL**：单测 PASS；真实多段 numline 会话未命中（B9） |
| C4 | figure_probe 目标已画在图上/答案泄露/乱点判对 | E1 B6 | targets 移入 `_targets`；渲染图去 points；多余落点判 partial | `ix_materials.py` / `ix_judge_v4.py`；`TestFigureProbeWiring/TestFigureProbeExtraPicks` | **PASS（代码）**；真实命中未验证 |
| C5 | 数轴 drag 不动即对 | E1 B7 | 答案移入 `_targets`；`require_moved`；前端初始位不取答案；**d9a900d 补发 `moved`** | `ix_materials.py` / `ix_judge_v4.py` / `NumLineMark.vue`；`TestNumlineDragMovedGate` | **PASS（单测；drag 当前未路由）** |
| C6 | 卡片「跳过」不是 skip，求助被当作答/写错题本 | E1 M9、E3-14 | 独立 `skip` 动作；reading/planning 确定性推进；guiding/detour 跳过仍回落 attempt（未接 `skipped:true`）；通用「跳过这一步」已并入求助词表（d9a900d） | `DialogView.vue` / `main.py::_on_skip_action` / `policy.HELP_REQUEST_RE`；真实会话 skip→restate 已复现 | **PARTIAL（reading/planning PASS；guiding/detour 未接 skipped）** |
| C7 | A1 符号表不能宣称已交付（典型题不进入 numline；真值单段） | E1 B2/B3、E2 F5/F6 | 增加 SymPy/陈述解析、多段真值、R-judge 路由；无法解析不发卡 | 同上 C3；`TestDerivativeSignTableRouting` | **PARTIAL**：仍无真实多段 DOM/完整题型覆盖 |
| C8 | 迁移义务只在文档，未进入验收 | E1 B8、E2 多处 | 未实现 per-form transfer；保持撤回宣称 | `validation_plan.md` §3/§4；无测试 | **FAIL（未交付）** |
| C9 | 前置溯源未闭环，判定 bug 会误诊前置 | E1 B5、E2 F6 | 修 numline 判定；**新增**：已有学情学生不在开场被前置链打断（真实会话导数题插入「集合」探测）；只保留 stall/求助触发 | `main.py::_opening_gate_detour`；placement 测试 8 项通过 | **PARTIAL**：开场误插已修；真实 detour/check/transfer 仍 0 |
| C10 | artifact 不足，回原题无产物连续性 | E1 B4 | 最小 `step.artifacts`（payload/verdict/form_detail）+ 交互登记 8→40 | `main.py::_on_interact` | **PARTIAL**：有快照；无 produces/consumes/失效 |
| C11 | 多源引导/形式命中未证实 | E1 D2/B9、E3 | 打开 figure_probe/numline 分发；真实会话仍以 annotate/restate/cloze/expr 为主 | `formsSeen` 真实日志 | **FAIL（未证实）** |

---

## 2. 单视角 BLOCKING（仍未修）

| # | 问题 | 提出方 | 状态 | 为什么不能算 PASS |
|---|---|---|---|---|
| S1 | 求解等待最长 150s×2，无卡可做、无重试 | E3-20 | 未修 | 仍有长等待/降级无重试 |
| S2 | judge 异常被当澄清，学生以为答错 | E3-22、E1 M6 | 未修 | 无 `judge_error` 通道 |
| S3 | 结构化卡「改用打字」绕过同一判定 | E3-16 | 未修 | reading/restate 文本仍走 attempt |
| S4 | 触控/键盘/44px 无障碍 | E3-25/26/28 | 未修 | SVG 指针交互无键盘等价 |
| S5 | 21 步自动合并/决策点化 | E1/E2/E3 | 仅标记 | 求解链仍可 21 步 |
| S6 | S2 坐标表、C1 双槽、S1 建系、P3 模拟 | E1/E2 | 未实现 | 只有规格 |
| S7 | fast path 不牺牲理解 | E1 M1、E3-18 | 未验证 | 无非劣效实验；跳过 R18 selfex |
| S8 | restate 证据强度 | E1 M5 | 部分 | 2 句三选一，只能算审题线索 |

---

## 3. 必须撤回的宣称（审核后仍然有效）

1. 「16 种形式/多源引导已落地」——真实命中仍以 annotate/restate/cloze/expr 为主；numline/figure 只有代码可达。
2. 「A1 符号表已交付」——只有导数符号表单测与代码路径；无真实多段会话 DOM、无偶重根变式物料。
3. 「figure_probe 是可判的认知动作」——只修了泄露/乱点；目标与步骤语义仍未绑定，真实命中未验证。
4. 「前置溯源闭环/回原题保留产物」——开场误插已修，但 detour=0、kb 0/4、artifact 只有最小快照。
5. 「迁移义务进入验收」——没有 per-form transfer 测试。
6. 「fast path 不牺牲理解」——无非劣效证据。
7. 「手写/语音/3D/作图已支持」——无专用引擎与 rubric；P5 单样本已证通用 OCR 失败。
8. 「V5 MVP 已验收」——§10.1 的真实会话/DOM 证据不完整。

---

## 4. 复审（BLOCKING 修复）

复审文件：`review_rereview.md`（代码快照 `c00dd62`，37 个纯函数测试通过）。结论：

- **PASS**：numline 同 tick 真值/数值归一/全错段；figure_probe 目标隐藏/去 points/多余落点；复述 flawed 分支与双选互斥；数轴选中态/zero 移除/全段提交；开场误插无关前置。
- **PARTIAL**：A1 典型式单测命中但常见写法（上标 ²/自然语言区间）仍 None，失败降级 binary/cloze/expr_input；drag 的 `moved` 在快照中未接线（**d9a900d 已补**）；artifact 只写不读；skip 只在 reading/planning 是真 skip。
- **FAIL/未修**：per-form transfer、A1 真实验收、150s×2 求解等待、`judge_error`、打字回退绕过。

复审后补丁：`d9a900d`（drag 上报 `moved`、通用「跳过这一步」入求助词表）。复审快照之后新增的代码需按同样判据再验，不能自动升级为 PASS。

---

## 5. 结论

- 可标记 PASS 的修复：复述文案/互斥、numline 数值规范化、figure 目标隐藏/乱点、drag 不动即对、skip 接线、route_commit no_score、开场误插前置。
- 必须保持撤回的宣称：A1 全面交付、前置闭环、迁移、多模态、多源引导、快速通道学习效果。
- 下一步 Gate：5 名目标学生 × 3 题，不出现「点对判错/点了没反应/跳过被当作答」；再做小样本迁移/非劣效实验。
