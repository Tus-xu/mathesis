# P6 / E1 教学有效性审核（V5 交互决策表 × 已实施代码）

> STATUS: REVIEW_ONLY · SCOPE: `interaction_spec.md` 五板块决策表 + `socratic_solver/*` + `frontend/src/components/chat/*` · CHANGED: none · VERIFIED: `tests/test_sgv5_*.py` 29 passed（纯函数，无真实会话/DOM）。
> 结论：V5 的 P0 修复（numline 数值归一、route no_score、R-figure 分发、restate 语义、求助门控）在单测层成立；但“决策表可执行”“A1 符号表可交付”“前置溯源闭环”“迁移进入验收”四项不成立。`interaction_spec.md:200-206` 的“设计覆盖”不能读成“已实现”。
> 现场说明：审阅时 `services/api/app/skills/socratic_solver/main.py` 有 80 行未提交改动（skip/solve_pending，非本报告产生）；下列行号按当前工作树。

## 0. 判定口径

- **BLOCKING**：不修就不能宣称该能力已交付/有效；**MAJOR**：可演示但判据/证据不足，不能写进验收 PASS；**MINOR**：局部参数、文案或可观测性问题。
- “宣称”指文档中的能力表述、验收勾选或对外汇报，不等于代码里存在同名函数。

## 1. 五板块决策表逐条判定

| ID | 触发（代码可识别） | 判据/形式（已实施） | 返回/迁移（已实施） | E1 判定 |
|---|---|---|---|---|
| F-1 | 部分：`SIGN_JUDGMENT_RE` 词面 | numline sign；truth 由 NLP 猜（常为单段），无根点 0 | 无 artifact；无迁移 | **不可宣称（BLOCKING）** |
| F-2 | 否：无“符号表已对”状态 | range 模式无；cloze 只挖关系符/理由 | 无 | 设计 only |
| F-3 | 部分：词表 | binary 只判整步正/负；无参数分支/maps_to | 无 | 设计 only |
| F-4 | 否：不下发 | slider `_answer`=初值，未修 | 无 | 诚实待验证 |
| F-5 | 是：easy∧T2+∧≥2 步 | 跳过 act2/planning；R18 selfex 跳过 | 无迁移；验收“≤3”不成立 | 机制可；效果未证 |
| C-1 | 否：无几何条件状态 | assemble 单槽，取 `step.assertion`；无白名单/全槽 sympy | 槽无 artifact | 设计 only（单槽容器） |
| C-2 | 否 | sequence 无挂载槽；`_groups` 空；P3 已搁置 | 无 | 设计 only（不得列 MVP） |
| C-3 | 部分：`figure_probe_ready` | targets=图上已画点；无“点选后追问定义” | 无 | 部分；不可宣称 |
| C-4 | 否 | cloze/assemble 通用；无 Δ/讨论物料 | 无 | 设计 only |
| S-1 | 否 | route 仅押注；无 frame/棱集合/等价类 | frame 无字段 | 设计 only |
| S-2 | 否 | 无表格 cloze；无 √/数值等价 | 无 | 设计 only |
| S-3 | 部分：通用 assemble | 无法向量/点积谓词 | 无 | 设计 only |
| S-4 | 否 | free+rubric 不存在；free_text 仅四语境 | 无 | 不交付 |
| P-1 | 部分：route | 无模型/条件表；押注不判分 | 无 | 设计 only（仅押注） |
| P-2 | 否 | 无树图/公式空 | 无 | 设计 only |
| P-3 | 否 | 无模拟/seed/trace | 无 | 不交付 |
| P-4 | 否 | 无 rubric | 无 | 不交付 |
| I-1 | 否 | numline 只有 sign/drag；无 range | 无 | 设计 only（range 待新增） |
| I-2 | 否 | binary 不识别定义域；cloze 关系/理由 | 无 | 设计 only |
| I-3 | 否 | triage 只分已知/要求；无整数点 | 无 | 设计 only |

## 2. 关键问题（级别 / 证据 / 最小修复）

| 级别 | 问题 | 证据 | 最小修复 |
|---|---|---|---|
| BLOCKING | B1 决策表的“触发”不可执行：无法知道“已求导/已求根/符号表已对/定义域已确认” | `interactions.py:150-160` 输入只有 phase/stage/move/tier/traits/last_perf；`main.py:862-901` 的 traits 由正则/题干文本推断；无 `step.ir`/artifact；规格 §1（`interaction_spec.md:45-50`）却把触发定义为认知状态 | 加 `step.checks/step.ir` 与 `last_artifact` 入 traits；未命中的行在表中标“设计未实现”，不得作为路由规则 |
| BLOCKING | B2 A1 numline truth 与前端分段不是同一分区：正确作答被判 `wrong` | 复现：`axis=[-2,0,2]`、truth=`(-2,2,pos)`（`ix_materials.py:1006-1007` 单段），学生正确标 `(-2,0,pos)+(0,2,pos)`（`NumLineMark.vue:126-141` 按 axis.points 切段）→ `ix_judge_v4.py:174-201` 判 `wrong`；两轮后 `routing.py:280-284` T6 detour | truth 必须由同一 tick 分区生成；sign 由 sympy 从因式/根计算；算不出→`judge_error`，不发卡 |
| BLOCKING | B3 A1 的典型题根本不进入 numline，回落为浅层 cloze | 复现：`f'(x)=(x-1)^2(x+2)，判断各区间符号` → `build_numline_spec` 返回 None（需“为正/递增”词，`ix_materials.py:989-1007`），`build_binary_spec` 返回 None（需正/负词，`:924-936`），最终 cloze 只问“关系是 □”（`:497-505`） | 符号表物料按“零点/因式/区间”结构化生成；不能识别时明确“A1 未覆盖”，不要回落到关系填空冒充 |
| BLOCKING | B4 “回到原题”无 artifact 支撑 | `main.py:816-828` 的 `plan.interactions` 只留最近 8 条且只存 spec；`main.py:2069-2079` 旧 interaction_id 过期即回落文本判答；无 `step.artifacts`；`divergence_critic.md:121-134` 已列缺失字段 | 增 `step.artifacts[]={artifact_id,form,interaction_id,payload,canonical,verdict}` 与 `produces/consumes`；或把规格“返回条件”降级为“回到同一步重发” |
| BLOCKING | B5 前置溯源未闭环，且判定 bug 会被误诊为前置缺口 | `DIAGNOSIS.md:76-80`：detourCount=0、kb 定向覆盖 0/4；`main.py:3351-3365` 零邻接即 fail-open 加档 3；`main.py:3411-3425` T6 只凭 stall 触发；B2/B3 已可制造假 stall | 溯源原因落库（zero_adjacency/material/judge/student）；判定/物料故障不得累加 stall；kb 覆盖修好前不宣称“闭环” |
| BLOCKING | B6 figure_probe 答案泄露且目标可见，退化为“点已画出的点” | `ix_materials.py:1054-1083` 把 `targets` 放在公开键；`ix_judge.py:543-545` 只剥 `_` 前缀；`FigureProbe.vue:98-103` 直接渲染 `fig.params.points`；`ix_judge_v4.py:211-244` 不罚多余落点 | targets 改 `_targets` 并剥离；不把目标点作为普通 planPoints 渲染；多余/错误落点扣分；目标由本步断言推导 |
| BLOCKING | B7 numline drag“不动即对” | `ix_materials.py:976-987` 的 target.x 就是答案；`NumLineMark.vue:178-180` 用 target.x 初始化 dropX；`ix_judge_v4.py:132-155` 容差判定 | 初始位置与答案分离；target 不下发；或本轮下线 drag，仅保留 sign |
| BLOCKING | B8 迁移义务只在文档，未进入验收 | 规格 `interaction_spec.md:224` 要求每形式带平行迁移题；`main.py:5698-5730` 只有 detour T17 的迁移，且失败/物料失败直接 bridge（`:5714-5727,5816-5840`）；`tests/test_sgv5_*` 无迁移用例 | 每个 MVP 形式补 `transfer` 事件、判据与测试；否则撤回 §10.2，不得在验收写“迁移通过” |
| BLOCKING | B9 §10.1 的 MVP 验收证据未满足 | `interaction_spec.md:223` 要求“真实会话命中 + DOM 截图 + 判据单测”；`evidence/` 现有截图仍是 28/8 与 reading annotate，未看到 numline/figure_probe 新形式 DOM；29 个单测均为纯函数 | 对 A1/figure_probe 各跑一条真实会话并留 DOM/console 证据；未完成前只能标“代码具备、运行未证实” |
| MAJOR | M1 fast path 无学习证据，且跳过 R18 selfex | `policy.py:307-317`、`main.py:1107-1122/1260-1271`；`interactions.py:271-279` 与 `main.py:922-923` 使 fast_path 不追加 selfex；`validation_plan.md:52-59` 明确非劣效未做 | 首步若是 binary/choice，保留一次生成式确认或迁移；先做 A/B，再宣称“不牺牲理解” |
| MAJOR | M2 cloze 是“选项识别”而非“构造” | `ix_materials.py:506-535` 把答案放进 `palette_by_blank`；`ClozeFill.vue:23-31` 直接展示正确项；b2 答案是 `reason[:12]` 片段，不是“定理/公式/规则名” | 空位答案改数值/根式/区间并做等价判定；或明确标注为“识别题”，不计入构造证据 |
| MAJOR | M3 “错误分支/快速通道”列多为文案 | 例如 F-1“答对一段后 binary 确认相邻段”、F-2“符号表全对→直接 cloze”、S-2“只补错格”均无状态字段/代码；`judge_numline` 对漏段/错段判 partial 后重发整卡，已对段不写入状态/artifact | 每列给出可测状态与规则号；无实现的格子标“未实现”，不得作为验收判据 |
| MAJOR | M4 表征偏好统计把 partial 当成功，且只作用于 R21 | `learning_profile.py:77` 把 `partial` 计入成功；`interactions.py:392-401` 只在 R21 排序，R9/R10 先返回；`symbolic` 无排序分支；测试只用 `probe_cause`（`test_sgv5_strategy.py:43-61`） | 只计 `correct`（或 0.5 权重）；把偏好用于 R9/R10 的等价候选；补 `elicit` 会话级测试 |
| MAJOR | M5 restate 证据强度不足 | `ix_materials.py:259-270` 只有 2 句 portrait；`RestateCheck.vue:25-31` 是“句1/句2/全部正确”三选一；无错时点“全部正确”即得 correct；猜对率约 1/3 | 至少 3–4 句并绑定理由；无错情况降频；把 restate 当“读题线索”而非掌握证据 |
| MAJOR | M6 `judge_error`/`material_error` 未单列，故障与错误不分 | 规格 §0.2（`interaction_spec.md:27`）把 `judge_error` 列为“目标新增”；代码只有 `clarification` 与物料降级链（`main.py:1517-1549,1579-1606`）；B2 的错误 truth 直接进 `wrong` | 增 `judge_error/material_error` verdict；物料/判定故障不更新掌握、不累加 stall；下发卡片显式声明降级 |
| MAJOR | M7 figure_probe 与本步目标不绑定 | `main.py:892-898` 只要 function 图且有点就 `figure_probe_ready`；`ix_materials.py:1068-1075` 取全部点，不看本步 assertion 问的是哪个对象 | 目标点由 `step.checks/ir` 指定；无目标语义时不发 figure_probe |
| MAJOR | M8 binary 把多段符号压成单值，可能“答对但没做符号表” | `ix_materials.py:909-948` 只按“为正/为负”词判定整步；`SIGN_JUDGMENT_RE` 含“单调/递增”会触发；多区间时 `build_binary_spec` 反而返回 None 或只问整步 | 多区间必须走 numline；binary 只用于单点/单段判断，并绑定区间 id |
| MAJOR | M9 guiding/detour 的卡片“跳过”不再产生 `skipped`，而被当作 attempt | 当前 `_on_skip_action` 的 else 分支把 skip label 送 `_on_attempt`（`main.py:6554-6606`）；规格 §0.2（`interaction_spec.md:18-27`）把 `skipped` 定义为独立 verdict（不更新掌握、+stall） | guiding/detour 保留 `skipped` 通道；或明确 skip 只记 help，不得让跳过标签进入 wrong/partial 与 stall |
| MINOR | m1 `free_text` 的 last_resort 理由可能张冠李戴 | `main.py:1580-1601` 对所有 `FORM_FREE_TEXT` 都用 `rt_expert_withdraw`（“你已经连续独立做对几步”）；R21 物料兜底也是 free_text 时同样文案 | 按 `decision.reason/rule` 选择 `rt_material_failed` 或 `rt_expert_withdraw`；不要复用熟手撤架文案 |
| MINOR | m2 numline 的“0 为零”按钮永远不可能对 | `NumLineMark.vue:43` 给整段上“zero”；truth 只有 pos/neg（`ix_materials.py:1011-1015`）；规格 F-1 说“根点由系统标 0” | sign 模式移除 zero 按钮，或实现点级 zero 并写入 truth |
| MINOR | m3 输入税预算未测量 | 规格 §10.4（`interaction_spec.md:226`）要求 T0≥55/T1≈30/T2≤15；`spent_ms` 仍是客户端上报（`main.py:2115`）；`validation_plan.md:103` 要求改服务端事件时间 | 先落服务端时间戳，再谈预算；否则不要写“输入税已降低” |

## 3. 三个特别审查的直接回答

- **“回到原题”是否有 artifact 字段支撑？** 没有。只有路径连续性（`current_step` 冻结、scaffold 保持，`main.py:6063-6100`），没有产物连续性；`plan.interactions` 8 条环形且只存 spec，超过 8 张卡连原卡都取不回。见 B4。
- **前置溯源会不会把判定 bug 误诊为前置缺口？** 会，且 B2 已可复现。修复 numline 字符串比较后，同类风险仍在：`build_numline_spec` 的 NLP 单段 truth、cloze 字符串等价（`ix_judge.py:402-437`）、assemble 只升级 s1（`main.py:2211-2231`）、sequence 固定 truth 顺序（`ix_judge.py:248-308`）、annotate 的 LLM/词表 targets（`ix_materials.py:105-140`，截图中的 reading 重试即此）。
- **快速通道是否牺牲理解？** 目前没有证据，不能宣称“不牺牲”。实现确实跳过 act2/planning 与 R18 selfex；若首步是 binary（`FORM_BKT_GUESS["binary"]=0.35`，`routing.py:63-64`），一次猜对就会推进，且没有迁移题接住；`validation_plan.md:52-59` 的非劣效实验尚未做。
- **迁移义务进入验收了吗？** 没有。只写在 `interaction_spec.md:224`；测试、路由、LearningEvent 都没有 per-form transfer；detour 的 transfer 是 fail-open 且失败也 bridge。见 B8。

## 4. E1 认可的 MVP 条目（仅限已实现且判据可复现的部分）

- numline 数值 canonical：`-2 vs -2.0`、反向端点、全错段→wrong；`test_sgv5_judge_fixes.py:19-39`。
- route_commit no_score：不更新掌握、不清 stall、不推进；`ix_judge.py:314-341`、`test_sgv5_judge_fixes.py:42-56`。
- 押注回看：`policy.py:868-889` + `main.py:4075-4089`（首次 wrong 时引用押注）。
- R13/R21 求助门控：卡壳求助不再被 free_text 接管；`interactions.py:286-295,378-379`、`test_sgv5_help_routing.py:27-72`。
- restate 语义修复：第一步猜测不再混入可挑错句，掺错改为漏条件/目标读错/量词读错；`ix_materials.py:281-326`、`RestateCheck.vue:20-24`、`test_sgv5_restate_semantics.py:12-52`。
- R-figure 分发：function 图 + 点目标可命中，且不抢 sign judgment；`interactions.py:302-309`、`main.py:892-898`、`test_sgv5_judge_fixes.py:58-110`。只认可“可达”，不认可“认知动作有效”。
- oversplit 诚实标记：`main.py:7542`、`MessageBubble.vue:117-119`；只标记，不合并。
- fast path 机制：`policy.py:307-317`、`main.py:1107-1122/1260-1271`；只认可“机制”，不认可“效果”。

## 5. E1 要求撤回的宣称

- “16 种形式/多源引导已落地”：真实命中仍以 annotate/restate/free_text 为主；V5 只把 numline/figure 的分发打开，没有真实命中证据（B9）。
- “A1 符号表已交付”：典型题不进入 numline（B3）；numline truth 与分段错位（B2）；drag 不动即对（B7）。
- “figure_probe 是可判的认知动作”：targets 下发、目标点已画出、多余点不罚（B6），只能算“点可见点”。
- “前置溯源闭环/回原题保留产物”：无 artifact（B4）；detour=0、kb 0/4（B5）。
- “迁移义务进入验收”：只有文档（B8）。
- “fast path 不牺牲理解”：无非劣效证据，且跳过 R18 selfex（M1）。
- “S2/C-1/C-2/S-1/P-3/I-1 等决策条目可执行”：表中是设计语言，代码只有通用容器或完全缺失（§1 表）。
- “judge_error 已单列”：仍只有 clarification/降级链，故障与错误不分（M6）。
- “表征偏好提高参与/学习”：只调 R21 顺序，partial 误计成功，symbolic 无效果（M4）；只能写“顺序可调”，不能写“学习增益”。
- “restate 能证明审题掌握”：2 句三选一，证据强度不足（M5）；只能写“审题线索”。
- “V5 MVP 已验收”：§10.1 的真实会话/DOM 证据缺失（B9）；当前只能写“单测通过”。

NEXT：先修 B1-B4（触发/分区/artifact/溯源）与 B6/B7（figure_probe/numline drag），再按 §10.1 跑真实会话；在此之前不进入“有效性”验证。
