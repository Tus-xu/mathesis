# P6 复审：只复核已声明修复的 BLOCKING 项

> STATUS: REVIEW_ONLY · SCOPE: 三份 P6 审核中声明已修的 BLOCKING 项 · CHANGED: 仅本文件
> SNAPSHOT: 代码 @ `c00dd62`（2026-10-28 10:14 +0800）；HEAD `e05a786`（10:16，仅文档）；复核于 10:15–10:22；行号按该代码快照。
> 测试：`services/api/.venv/Scripts/python.exe -m pytest tests/test_sgv5_judge_fixes.py tests/test_sgv5_restate_semantics.py tests/test_sgv5_help_routing.py tests/test_sgv5_strategy.py -q` → **37 passed in 1.07s**（纯函数，无 DB/DOM）。
> 证据：`evidence/` 当前只有 restate/history 截图；**无 numline / figure_probe 真实会话截图**。`v5-new-2-restate.png` 为 02:12（修复前）画面。

## 1. 逐项结论

| # | 复验项 | 判定 | 证据 |
|---|---|---|---|
| 1 | E1 B2 / E2 B3 / E3-06 numline 真值与前端同 tick | **PASS** | `ix_materials.py:967-1024` SymPy 求根→同一 tick 采样；`:1060-1104` 陈述区间解析；`:1145-1189` 退化路径只收单断点且正负互斥，不再发全轴单段。`ix_judge_v4.py:91-123` canonical/反向端点，`:176-203` 全错段→wrong。`NumLineMark.vue:126-141` 按 `axis.points` 同一 tick 切段。测试 `test_sgv5_judge_fixes.py:19-39,117-157`。 |
| 2 | E1 B3 A1 典型题 / 解析失败不发卡 / 真实命中 | **PARTIAL** | 典型式 `f'(x)=(x-1)^2(x+2)` 已命中 numline：`test_sgv5_strategy.py:73-88`，物料三段 neg/pos/pos（`test_sgv5_judge_fixes.py:117-132`）。解析失败 `build_numline_spec` 返回 None，不伪造 numline 真值。但下发层失败仍降级 binary→cloze/expr_input（`main.py:1552-1575,1614-1641`），未实现 `judge_error` 或「A1 未覆盖」声明；手工探针显示 `f'(x)=(x-1)²(x+2)`、`f'(x) 在 (-∞,-2) 上为负…` 等常见写法均 None。真实会话未验证（无 numline 截图）。 |
| 3 | E1 B6 figure_probe 目标泄露 | **PASS** | 坐标移入 `_targets`（`ix_materials.py:1244-1261`）；`view_figure` 逐层 `pop("points")`；多余落点判 partial（`ix_judge_v4.py:245-277`，`test_sgv5_judge_fixes.py:160-172`）。残余：目标仍取图内 `points[:3]`，未由本步断言推导（`ix_materials.py:1241-1247`，B6 后半未修）。 |
| 4 | E1 B7 numline drag 不动即对 | **PARTIAL** | 答案已在 `_targets`（`ix_materials.py:1127-1144`）；judge 有 `require_moved`（`ix_judge_v4.py:132-139`）；前端初始位改 20% 处，不再取答案（`NumLineMark.vue:178-185`）。但 `touched` 只置位未进 payload（`NumLineMark.vue:179,209,242-243`），`DialogView.vue:457-463` 原样转发，全仓库无 `moved` 发送方；当前也没有 drag 下发（所有 numline 默认 sign）。防作弊利用面当前不可达，但 `require_moved` 不算生效。 |
| 5 | E1 B4 artifact 支撑「回原题复用产物」 | **PARTIAL** | 新增 `step.artifacts` 写 `payload/verdict/form_detail`（`main.py:2144-2163`），但全仓库只有写入、无读取方；缺 `artifact_id/canonical/produces/consumes`。`_on_detour_resume` 仍只回原步重问（`main.py:6192-6213`）。只能算「留了快照」，不足以复用产物。 |
| 6 | E3-01/02 复述文案与双选互斥 | **PASS** | lead：`main.py:815-821`；token：`:1092-1101`；结果：`:1156-1196`；note：`ix_materials.py:270-274`——均按 `flawed` 分支。互斥：`RestateCheck.vue:26-30,56-66`（点全对清句选，点句清全对）。测试 `test_sgv5_restate_semantics.py`。注意：`v5-new-2-restate.png` 是修复前画面，flawed 分支修复后截图缺失。 |
| 7 | E3-07/08 数轴选中态、zero 键、全段提交 | **PASS** | 段命中层可见虚线填充（`NumLineMark.vue:255-258`）；选中段有描边（`:259`）；sign 调色板移除「0 为零」（`:39-45`）；`canSubmit` 要求每段已标（`:229-233`）。无 DOM 截图。 |
| 8 | E3-14 skip 是否真 skip | **PARTIAL** | reading/planning 已走 `tutor_action=skip` 状态推进（`MessageBubble.vue:153`、`DialogView.vue:413-426`、`main.py:6610-6655`）。但 guiding/detour 仍回落 `_on_attempt` 并传跳过标签文本（`main.py:6655-6660`）；`skipped:true` 从未发送，`_on_interact` 的 skipped 分支（`main.py:2118-2127`）仍是死代码。`不知道怎么拼/看不出来` 已入 `HELP_REQUEST_RE`（`policy.py:83-88`），但通用「跳过这一步」不在词表，`prompts.py:491` 仍把「[跳过]」判 wrong/partial。 |
| 9 | 开场误插无关前置 | **PASS** | 已有 mastery 记录的学生 `_opening_gate_detour` 直接返回 None（`main.py:4473-4479`）；新用户仍走 `_start_placement`（`:4473-4474`、`:4481-4548`），placement 跳过/回原题保留（`:4729-4761`）。docstring `:4458` 仍写「维持现状」，与代码不一致（仅文案）。 |
| 10 | 未修项是否仍在 | **FAIL（未修，保持撤回）** | transfer 仍只有 detour T17/完成卡（`main.py:5753-5880`），spec 仍要求每形式迁移（`interaction_spec.md:223-225`）；A1 真实会话验收仍无（evidence 无 numline DOM，37 tests 纯函数）；求解等待仍 150s×2（`main.py:765-785,1216-1243`）；`judge_error` 仍不存在，异常→clarification（`ix_judge.py:548-567`）；打字回退仍对所有结构卡开放且走 attempt（`SocraticInteractionCard.vue:78-85`、`MessageBubble.vue:152`、`DialogView.vue:419-426`）。 |

## 2. 关键残余（决定 PARTIAL 的原因）

- **A1 仍不是「可交付」而是「典型式可判」**：典型式单测命中 numline，但上标 `²`、自然语言区间陈述等 LLM 常见写法无法生成真值；失败后既不声明 A1 未覆盖，也没有 `judge_error`，而是降级到 binary/cloze/expr_input（`main.py:1552-1575,1614-1641`）。
- **drag 防作弊未接线**：`require_moved` 检查 `payload.moved`，前端只发 `drops`；当前 drag 未下发，因此 B7 的「不动即对」暂时不可利用，但不是修好。
- **artifact 只写不读**：`step.artifacts` 没有消费方，且没有 canonical/artifact_id/依赖声明；「回原题复用产物」仍是路径连续，不是产物连续。
- **skip 只在 reading/planning 是真 skip**：guiding/detour 的跳过仍被当作文本作答；只有被词表命中的「不知道怎么拼/看不出来」才转成求助，通用「跳过这一步」未覆盖。
- **真实运行证据仍缺**：37 个单测全部是纯函数；`evidence/` 没有 numline、figure_probe 的 DOM/console 截图，A1 的「真实会话命中」仍不能写 PASS。

## 3. 可标记 PASS 的修复

- E1 B2 / E2 B3 / E3-06：numline sign 真值与前端同 tick，`-2 vs -2.0`／反向端点／全错段已修（单测）。
- E1 B6：figure_probe 目标坐标移入 `_targets`、渲染图去 points、多余落点判 partial（B6 后半「目标由断言推导」仍缺）。
- E3-01/02：复述卡 lead/token/结果/note 按 `flawed` 分支，双选互斥（flawed 分支需补拍修复后截图）。
- E3-07/08：数轴有选中态、移除整段 0 键、全段标完才可提交（需补 DOM 截图）。
- 开场门控（仅「误插无关前置」）：已有学情学生不再自动 detour；新用户 placement 保留；detour/check/transfer 闭环仍撤回。

## 4. 仍需保持撤回宣称的项

- 「A1 已交付/已验收」：典型式仅单测命中，真实会话未命中；常见写法无法生成真值，失败仍降级。
- 「回原题复用产物」：artifact 只写不读，缺 canonical/artifact_id/produces/consumes。
- 「numline drag 防作弊已闭环」：`moved` 未接线，drag 未下发；一旦下发会每次 clarification。
- 「skip 真是 skip」：guiding/detour 仍是 attempt，`skipped:true` 未接线，通用「跳过这一步」未入求助词表。
- 「迁移义务进入验收」：仍只有 detour T17，`interaction_spec.md:223-225` 的每形式迁移未实现。
- 「A1/figure_probe 真实会话验收」：无 DOM/console 证据，37 tests 纯函数。
- 「求解等待可恢复」：`_await_solve_ready` 仍 150s×2，无 ≤45s 与重试卡。
- 「`judge_error` 已单列」：仍只有 clarification；判定异常仍被当澄清追问。
- 「打字回退走同一判定」：结构卡仍可 `改用打字` 走 attempt 旁路（reading/restate 未封闭）。
