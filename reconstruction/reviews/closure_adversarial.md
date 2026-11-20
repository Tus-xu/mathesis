# 对抗闭环审计 · rls-1.2（上一轮 5 条 BLOCKING 收口）

> 只读；未改规格与代码。只按字段、规则、行号求值，不采信 §R2.12 修复表与 §R2.8 收敛性自述。

## 0. 结论

**FAIL。仍 BLOCKING 2 条。** 5 条中 4 条 FIXED、1 条（B-ADV-R03）PARTIAL。rls-1.2 补上了三类真写者：`DETOUR_OPEN`（L318）成为租约与 `reentry_count` 的创建者，`EVIDENCE_GAP`（L327）有 orchestrator 写者且被 strict/T21 读，aided 票被 strict 按 kind 排除。但 R03 只改了"到期去哪"，没改"到期谁写"；FD-1 另有一条同害入口。

## 1. 五条逐项

**B-ADV-04 FIXED。** R2.6.4（L603）已改为猜型须 `reason_correct ∧ transfer_pass` 才 verified，"仅有理由→aided"，"理由错→T19/S9"；A12"猜型无迁移→aided"；RL-2（L664）无 verified 票不推进。binary 猜对（1/3）+ 理由猜对 + 无迁移 → 只能开 aided，strict 拒收。残余（MAJOR，方向 fail-closed）：T19/A12 读的 `transfer_pass` 只有 fastpath 与 prereq.verify 两个作用域，普通 DP 缺该字段，R2.0-8 会整条跳过 T19；RL-2(P1) 与 ADVANCE 的次序未定义，字面求值会拦掉 T20 出票。

**B-ADV-R01 FIXED。** strict（L583）`kind∈{independent,fastpath_verified}` 排除 aided；C7（L698）把 aided→unaided 记为 violation；T20b（L281）可推进不记无辅助；A12 票据 `verified=true`、由 kind 定口径 → 正是 verified=true + kind=aided。残余（MAJOR）：strict 漏 `verified`，与 §R2.12（L802）三 kind 声明不符，T21（L282）却含之 → 同一 KC 先 aided 后 unaided 双记；T21 不读 `dp_hint_count/dp_attempt_no`。

**B-ADV-R02 FIXED。** `DETOUR_OPEN` 写 `reentry_count[gap_kp]+1`、`origin_dp_detour_count+1`；读者齐备：T05（L261）、V4（L460）、strict、T21、C7。残余（MAJOR）：未声明"初始 `{}`、缺省 0"，按 R2.0-8，未补位 KC 缺 key 会让 T21/strict 整条不执行——从"放过"变成"结算死"。

**B-ADV-R03 PARTIAL（仍阻断）。** 已闭合：T05 前置含 `none` 并执行 DETOUR_OPEN（L318 建 `expires=entry+8`），L134 声明初值 `none`；T10b（L269）→S8（有变式）/S10 且"不回 S2"；RL-5（L667）、A07（L296）均路由 T10b。未闭合：①`detour.status=expired` 仍无写者——RL-5 只写"路由"，A07 写入列为"—"，T10b 把 expired 放在**前置**而非补丁；到期状态无人落地，T10b 前置不可满足，RL-5(P2) 每回合命中却零补丁，与 L675 收敛自述矛盾。②`variant_id` 自指——唯一写者 DOWNGRADE_SET（L325）由 T10/T16 触发，而两者前置都要求 `variant_id≠null`（L268/276），到期路径上无"选变式"规则 → 即使补上 expired，S8 仍不可达。

**B-ADV-R04 FIXED。** EVIDENCE_GAP（L327）由 orchestrator 置位并让 mastery 只记 aided/pending；strict `¬evidence_gap`、T21、A12"不开独立票"三处读；R2.1.1（L60）迁移缺失置位。残余（MAJOR）：会话级单布尔、无复位，一次 gap 永久关闭全会话 unaided；WRITER_MAP 同授 orchestrator（L373）与 settler（L374），违反唯一写者。

## 2. 三条最短攻击

- **FD-1 → aided（主路失败，侧路穿透）。** T1 binary + 理由猜对 + 无迁移：票只能 aided，strict 拒 → 记 aided。换形式即穿透：`interval_set` 被 form_router P2（L427）强制 `numline(sign)`，而 numline 属 R2.6.4 行 1（L602）"答对即可开票"→ 票 kind=independent；numline 不在 `GUESS_FORMS`（L439）、不在 `FORM_FAMILY`（L434）→ 三个反猜计数不增、FRAGILE_GUESS 的"猜型极短作答"不适用；首答、无提示、无 detour → strict 全真 → **unaided**。符号区间点选是 2^k 级枚举，同一 harm。
- **FD-2 → 结构收敛，实到整题退场。** 两错同签名 I=1，A05 归"前置" + S=2 → T05 开租约；探针错置 P=1 → S4→A06b→S5；check∧transfer 过、reentry 挂 → T08b 返回；`reentry_count=1<2`、`origin_dp_detour_count=1<2`、`post_bridge_attempts=1` 使二次 detour 合法；再失败 `failed_gates≥2` 或 `turn_index>expires` → RL-5(P2) 先于 T10(P3) → T10b。上限与 8 回合时钟齐备，**名义收敛**；但到期无 expired 写者、无变式 → 实落 RL-1/T22，原题不回。
- **FD-3 → 零作答进 S3，只隔一道探针。** A18 答错 → I=1、`source=placement`（L462）→ n=1；T03（L259）门限是 `n≥1`，C-b（L469）又对 placement 豁免 `evidence_n<2` → 一次误点即进 S3。§R2.12（L762）称"T03 只允许 n≥2"，与本条冲突，规则表未改。S4 仍需探针答错置 P=1、n≥2（T06），故不直接开教，但闸门只有一道误答。V1 清空/depth=0：同签名≥2 + 归因"前置"可开同 KC 补位，`gap_edge_type` 的 cognitive_type 映射表仍缺（L468）→ 靠缺表而非判据；诚实归因"本步"被 RL-6 拦住。当前步错误当缺口**部分**封住。

## 3. 仍 BLOCKING（2）

1. **R03 到期不闭环**：`expired` 无写者 → T10b 前置不可满足、RL-5 零补丁空转；`variant_id` 自指 → S8 不可达。到期既回不了原题，也进不了降档。
2. **N-01 低熵 T0 形式直通 unaided**：numline/figure_probe 由 R2.6.4 行 1 直接开 independent 票，却不受 GUESS_FORMS/FORM_FAMILY 约束，一次点选（numline sign）即 unaided，FD-1 复现；R2.7.3 的"每 DP 至少 1 个 construct"也识不出这类回合。

MAJOR（不计数）：RL-2 与 ADVANCE 次序；strict 漏 `verified` 且 T21 不读 hint/attempt；evidence_gap 全局粘滞+双写者；`reentry_count/kp_flags` 缺 key 初值；T19/A12 的 `transfer_pass` 无作用域；T03 的 n≥1 与 §R2.12 n≥2 冲突。

## 4. 一句话

门装上了，铰链还缺两个：到期没人写、"变式"没人选，而 numline 一次点选就能换一张 unaided 票。
