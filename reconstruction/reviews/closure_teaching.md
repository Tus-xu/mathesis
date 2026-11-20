# 教学闭环审计 · rls-1.2（rls-1.1 四条 BLOCKING 收口）

> 只读审计；未改规格、未改代码。只核 rls-1.1 的四条 BLOCKING，并复核数学判分是否被修坏。

## 0. 结论

**CONDITIONAL PASS。仍 BLOCKING：0 条。** 03、R01、R02 三条主路径已闭合，06 为 PARTIAL（item 出处校验缺 reader）。四条修复没有把数学判分修坏：四例走向全部正确；新出现的问题只是"该显式而未显式"的标注缺口，未新增"对的判错 / 错的判对"通道。

## 1. 逐项

### B-TEACH-03 — FIXED

- C-b（R2.4.2）明写：`gap_kp==target_kp` 的同 KC 修复可用 `invalid_streak≥2 ∧ same_wrong_signature_streak≥2` 替代 `evidence_n`；`null` 视为未知（先验 0.30），与 V1"`misconception=null` 须同签名"同口径，未评估 KC 不再被读成"证据为零"。
- placement 只走 `T03 S1→S3`，`evidence_n<2` 豁免仅到 probe；FILL（S4）只有 T06 探针答错置 `P=1`、`n≥2` 一条路，无直接 FILL。T03 仍要求 `gap_signal.n≥1`。
- fixture 4 节点（MIDCHORD/SUBST/VIETA/DISCRIM）2 边，两条边两端均在 `nodes`；`from=MIDCHORD`（依赖方）→ VIETA/SUBST（前置），与"回溯沿 from→to"一致，旧版反向已纠正。
- 残余（MAJOR，不阻断）：R2.4.1"冷启动 `evidence_n<2` 必须 `I∧S` 或 placement"未声明与 C-b 的 I-only 放行谁优先，按 KC 读则沉默生仍可能被挡；depth≥1 的未评估祖先仍须 `evidence_n≥2`（宁漏不误）；DISCRIM 无边，§R2.14 写"3 节点"与 fixture 的 4 节点不一致。

### B-TEACH-06 — PARTIAL

- 已闭合：`TransferSpec` 枚举 `verified_by∈{curriculum,expert}` 且"intake 不得自填"；缺失 / `number_only` / 非专家 → `transfer_pass=false`＋`transfer_unverified`＋`evidence_gap`；`evidence_gap` 被 R2.6.1、T21、A12 三处读取，unaided 全被拦。"换系数宣称迁移"主通道已关。
- 未闭合：`intake` 仍是 `transfer_spec` 的唯一 writer，`verified_by` 无出处字段（标注者 / 版本 / 题库 item 指纹），"不得自填"只能靠值守；`item_id≠problem_id` 只写不读——R2.4.4/T14/A09/T21 只读 `criterion_id`，`item_id` 仅在 R2.6.3 的 evidence_n 独立性处出现，T21 结算前不校验 item 出处。同 item 换 `criterion_id` 标签仍可过（需同时伪造 `verified_by`，属二次错误）。

### B-TEACH-R01 — FIXED

- `interval_set`：`endpoint_closure_equiv` 默认 false，仅 `equiv_reason=monotonicity` 的 DP 显式开启；解集 / 定义域永久 false；段容差 0。端点通配已从全局收回到 DP 级。
- 残余（MINOR）：`equiv_reason` 无生成规则（DpSpec 未列、A00/A17 不写），单调 DP 漏标就退化为保守拒绝 `(−1,1)`；R2.7.4"端点开闭等价"与 R2.7.1"须显式开启"两处口径应合并指向 DP 字段。

### B-TEACH-R02 — FIXED

- `point` 行：`object_kind=coordinate` 禁缩放 / 翻转；`object_kind=direction` 才 `vector_scale=true`（先归一化）；`expression` 同限 direction。坐标 E(2,0,2)≁E(1,0,1) 恢复。
- 残余（MINOR）：`object_kind` 域未写 `{coordinate,direction,scalar}`，"scalar 禁符号翻转"未成文；但规则是白名单——非 direction 不缩放，标量天然不被符号翻转等价化，仅当人工把标量 DP 误标 direction 才有风险。

## 2. 四个数学例子复核

1. **单调区间**：单调性 DP 开 `equiv_reason=monotonicity` → `[−1,1]` 判对；`x²<1` 的 `[−1,1]` 属解集，端点永久严格 → 判错。✓
2. **法向量 / 坐标**：`(2,0,0)~(1,0,0)`（direction+scale）✓；`E(2,0,2)≁E(1,0,1)`（coordinate 禁缩放）✓。
3. **线面角**：`√6/6`、`1/√6`、`0.408248` 等价（根式 / 分数等价＋1e-6）✓；`−√6/6` 在默认路径不等价 ✓，仅误标 direction 时有风险。
4. **迁移**：`number_only` → `transfer_pass=false`＋`evidence_gap` → 不记 unaided ✓；无 `verified_by` 同路径 ✓。

## 3. 新增 BLOCKING 检查

- 同 KC 放行只改"谁能进补位"，不改任何判据真值；fixture 纠正方向后 BFS 从依赖方出发，只影响可达性。
- 端点默认 false、坐标禁缩放、标量不缩放，三处都是收紧而非放宽，不会制造新的"错的判对"。
- 未闭合项仍是旧账：合法异系建系后坐标单真值（B=(0,2,0) 被判错，R05）为 MAJOR；`evidence_gap` 全局化使一处缺迁移拖累全会话 unaided，属过度保守，也为 MAJOR。二者均非本轮四条修复引入，不阻断。

## 4. 仍 BLOCKING

无。可进 R4 原型；下列补强项应随原型走查一并验证，不得留到 R5 再补。不阻断的补强建议：给 `verified_by` 加题库出处字段并在 T21 校验 `item_id`；给 `equiv_reason` 补生成规则；`object_kind` 增 `scalar` 并写死禁翻转；`evidence_gap` 由全局 bool 收窄到 DP/KC 级（当前一个 DP 缺迁移会让全会话 KC 都记不了 unaided，过度保守但方向安全）。
