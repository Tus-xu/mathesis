# Draft B（知识图谱优先）：PREREQUISITE 边作为可执行运行时路由

> 独立设计代理 B 草案。唯一视角：图谱的边如何变成每回合可执行的路由决策。只读生产代码，未修改任何业务文件，未参考其他草案。
> 引用纪律：本文每条路由决策都标注状态字段或图字段；无字段支撑的推断标 `UNGROUNDED_DECISION`；教学效果主张无迁移证据者标 `DESIGN_HYPOTHESIS`。
> 基线事实：V5 真实会话 detour=0、kb kp 定向 0/4、开场把「集合」当导数前置（`product_design_dossier.md` §1/§6.2、`v4/evidence/kb-coverage.md`）。根因不是图谱缺失，而是**图谱只被当成展示与一次性溯源的数据源，从未进入每回合决策**。

---

## 1. 缺口信号三源融合

### 1.1 三源量化（字段沿用现有运行时，零新表）

| 源 | 量化对象 | 现有字段 | 归一化 |
|---|---|---|---|
| 交互 `I` | 连续无效 + 错误模式 | `plan.routing_state.s{n}.stall_count`、`s{n}.form_fail_streak`、`judge.misconception`、`judge.hypothesis_kp` | 二值 |
| 知识追踪 `K` | 掌握概率低于阈值 | `s{n}.p_known` / `MasteryRecord.mastery`、`evidence_n`、`kt_unknown` | 二值 + 连续值供排序 |
| 学生自述 `S` | 「我不懂这个」 | `self_report.matched`（`policy.HELP_REQUEST_RE` 扩词表）、`self_report.kp_anchor` | 二值 |

```
I = 1  iff  stall_count >= 2
         and (form_fail_streak >= 2 or judge.misconception in GAP_MIS)
GAP_MIS = {concept, formula, logic}          # calculation / reading 不计入（V1 否决）

K = 1  iff  kp_code in upstream_chain(dp.target_kp, depth<=3)   # 仅 approved 边
         and (p_known <= 0.45 or mastery is null)
         and evidence_n >= 1 and kt_unknown = 0

S = 1  iff  self_report.matched
         and (self_report.kp_anchor in chain or self_report.kp_anchor is null)

E(kp) = 0.45*I + 0.30*K + 0.25*S      # 仅用于多候选排序，不作启动阈值
```

### 1.2 融合规则（规则表，非加权阈值单判）

| 命中数 `n = I+K+S` | 动作 | 理由 |
|---|---|---|
| 0 | 走原阶梯 T5/T8（引导、换形式、升层） | 无缺口证据，补位即误诊 |
| 1 | **单题 `probe`**（不下发补课卡），probe 失败则该 kp 的 `I:=1`，`n` 升为 2 | 单信号不可判；probe 是最便宜的反证 |
| ≥2 | 进入 §2 回溯，命中即启动补位 | 宪法 C5 要求前置追溯参与实时路由 |

**防单一信号误判的四条否决（AND-veto，任一命中则该源置 0）**

| 否决 | 条件 | 防的错误 |
|---|---|---|
| V1 slip | `misconception in {calculation, reading}` 或 `verdict in {skipped, clarify}` | 把算错/跳过当概念缺口 |
| V2 chain | `kp_code` 不在本决策点的 approved 上游链（≤3 跳） | **V5 开场误诊「集合→导数」的直接复现路径** |
| V3 reveal | `step.was_revealed = true` | 答案已给，回溯不诚实；改为进复习队列 |
| V4 budget | `policy.detour_budget_left(plan) = false` | G9 预算硬边界保留 |

### 1.3 冷启动降级

无学情时 `K` 只能取保守先验 `p_known=0.30`（`routing.DEFAULT_PRIOR`）并置 `kt_unknown=1`。此时 **`K` 不参与计数**，必须 `I ∧ S` 同时成立才启动补位；禁止按「未学=0」让整条祖先链变成缺口（`kp_graph.locate_gap` 现按 0 计，故冷启动必须绕过它，见 §9）。`G8 placement` 每个会话至多 1 次、仅限首个决策点，答对写中性后验（weight=0.3），答错转 §2 回溯。

**被拒绝的机制**：最初考虑「`E≥0.6` 即启动补位」的纯加权阈值。拒绝原因：权重不可离线校准，且会把一次 slip 放大成一次 8 分钟绕行，违反 C6（简单题快速通道）与 §5.4 的朴素升层优先原则。改用「计数 + probe 转换」。

---

## 2. 回溯终止条件：可教学的最小缺口

### 2.1 「最小缺口」的可执行定义（五项 AND）

| 条件 | 字段 | 判据 |
|---|---|---|
| C-a 在链上 | `edge.kind=PREREQUISITE`、`edge.status=approved`、`edge.weight>=0.5` | 自 `dp.target_kp` 反向 BFS，`depth<=3` |
| C-b 真缺口 | `s{n}.p_known` 或 `MasteryRecord.mastery` | 点估计 `<=0.45` 且 `p_known_ci_hi < 0.60`（由 `evidence_n` 与 BKT 后验方差推得）；`null` 视为未知（先验 0.30，标 `kt_unknown`） |
| C-c 可教 | `teachability.material_available`、`verify_template_exists` | kb 定向命中 ≥1 片段过 0.35 闸，或 `kp_resource` 有 active 物料；且存在可判定验证模板 |
| C-d 就绪 | 该节点全部直接前置 | `mastery>=0.60` 或 ∈ `excluded`（outer-fringe / ready-to-learn） |
| C-e 粒度 | `node.grain="kc"`、`node.cognitive_type != null` | 中粒度（~39 KC/年级量级），禁止原子级 |

C-c 是本次新增的**硬性终止条件**：拿不到教材材料的前置不是「可教学的最小缺口」，只是图谱上的一个红点。

### 2.2 优先级与确定性选择

排序键（升序，全序，无并列）：`(depth, p_known, -edge.weight, kp_code)`。先浅后深：一次补位应能直接回到原决策点，避免跨两层以上上下文切换（`DESIGN_HYPOTHESIS`：回溯越深，回原步首答通过率越低，需 A/B 验证）。

```
def locate_minimal_gap(G, S, dp, limits):
    chain = bfs_prereq(G, dp.target_kp, depth=3,
                       edge=lambda e: e.kind=="PREREQUISITE" and e.status=="approved"
                                      and e.weight >= 0.5)
    cands = []
    for depth, kp in sorted(chain, key=lambda x: (x[0], x[1].kp_code)):
        if not gap_signal(kp, S):        # §1 的三源计数 + V1-V4
            continue
        if not teachable(G, kp):         # C-c
            continue
        if not ready(G, kp, S, 0.60):    # C-d：直接前置全达标或已 excluded
            continue
        cands.append((depth, S.p_known(kp), -G.edge(dp.target_kp, kp).weight, kp.kp_code))
    if not cands:
        return GapDecision(kind="none", reason="no_teachable_ready_candidate")
    d = min(cands)
    return GapDecision(kind="teach", kp_code=d[3], depth=d[0],
                       evidence=evidence_of(d[3]), node=G.node(d[3]))
```

同输入必同输出：链用 BFS + 按 `kp_code` 稳定排序，候选用四元组全序，无随机、无 LLM 参与（C1、纪律 5）。候选为空时的降级见 §9。

---

## 3. 补位形式匹配表

| 缺口认知类型 | 首选形式 | 为什么匹配（证据） | 禁用/反例 |
|---|---|---|---|
| `concept` 概念缺失 | 正反例 `binary` 对照 + 一句「为什么」单空 `cloze` | ICAP 的 Active→Constructive 是最大一跳（§5.2 规则 2）；概念需反例边界，不是记忆 | 禁用 `figure_probe`：点选只证明能指认，不证明概念边界 |
| `procedure` 程序性缺口 | `assemble` 符号拼装（2–3 空）→ `cloze` 分步 | VanLehn 2011：步骤级 d=0.76 vs 答案级 0.31；STACK 按键 19→8 | 禁用 `free_text`：C4 输入税；禁用整页动画（g=0.226） |
| `condition_judgment` 条件判别 | `binary` 二选一（「要不要单独讨论」）+ `triage` 三选卡 | 条件判别是二值命题，判据可枚举 | **禁用 `numline`**：其判据是区间集合，无法表达「此情形是否被设线方式覆盖」 |
| `representation` 表征困难 | `figure_probe` / `figure_slider` / `numline`，且必须前置「先预测再操作」 | GeoGebra g=0.653 但属近迁移；Bokosmaty 2017：自己拖与看教师拖迁移无差异 → 必须配预测 | 禁用纯拖拽无产出：拖拽只买到效率（Ponce 2021） |
| `strategy` 策略缺失 | `sequence` 步骤骨架拖拽 + 每步一句理由 | Alfieri 2011 引导发现 d=0.50；纯生成 d=−0.15 | **禁用 `cloze` 填策略**：把策略外包成填空，学生只做运算 |

三条形式约束全表生效：T0/T1 覆盖（C4）；判分必须走符号引擎（§5.8「LLM 只做三件事」）；每次下发必须绑定 `verify_template`，否则不启动补位（C5 门控前提）。

---

## 4. 补位验证交互：判据是「新情境下正确应用」

### 4.1 最小验证交互

单题、同构异表（换数字/换参数/换表征，C9 平行迁移口径）、结构化 T0/T1、符号引擎判定、零 LLM 判分。

**通过判据（全部 AND）**：`verdict=correct` ∧ `hint_level=0` ∧ `attempt_no=1` ∧ `spent_ms <= 1.5*FORM_BASE_MS[form]` ∧ `edit_count < 2`。任一项不满足记 `verify_pass=0`（strict 口径，C7）。

### 4.2 必须记录的字段

`verify_id`、`gap_kp`、`origin_dp_id`、`form`、`item_id`、`verdict`、`attempt_no`、`hint_level`、`spent_ms`、`edit_count`、`judge_engine`（sympy/text）、`ts`、`form_mismatch`、`kg_version`。

### 4.3 区分「没学会」与「形式不匹配」

形式等价类 `FORM_EQUIV = {assemble↔cloze, binary↔triage, numline↔binary}`，同类共用同一判定器，换形式不换判据。

| 轮次 | 事件 | 判定 |
|---|---|---|
| 1 | 首答失败 | 改发**同一题换形式**（`FORM_EQUIV`，至多 1 次），不降层 |
| 2a | 换形式后通过 | `form_mismatch=1`：形式不匹配，**不给掌握学分**，回原题；同缺口不再重试 |
| 2b | 换形式仍失败 | `unlearned=1`：进入 §5 降级（更深一层 or L3 + 前置未闭环 + 出口提议） |
| 任意 | `judge_engine` 报错或解析失败 | 既不算学会也不算没学会：同形式重发一次，封顶 2 次，记 `judge_error` |

此判别必须确定性：只看「两次形式 × 判定结果」的 2×2 表，不读对话内容。

---

## 5. 返回门控与防迷失

**门控**：`return_allowed = (verify_pass=1)`。不通过不得回原题，更不得直接给原题答案（C5）；唯一例外是学生显式放弃 → 走 T0b bypass 出口。

**返回结构**：`return_frame`（栈式，深度 ≤2）

```
return_frame = {
  stack: [{origin_dp_id, origin_step_no, anchor_text, scaffold_pos, gap_kp}],  # LIFO
  breadcrumb: ["原题第3步：用韦达定理求中点", "补位：根与系数关系"],
  resume_mode: "same_step_same_form"    # 回原步原形式，不整题重做
}
```

为什么是栈而不是树/自由跳转：补位最多嵌套 2 层（A→B→A），栈能保证「从哪来回哪去」且只读面包屑不给学生任意跳转入口（减少迷失与滥用，`DESIGN_HYPOTHESIS`：面包屑密度 ≤2 条时回原步成功率更高，需可用性验证）。

**降级与循环上限**

| 情形 | 动作 | 上限 |
|---|---|---|
| 验证失败且还有更深候选（`depth<3`） | 排除当前 kp（`excluded += kp`），重跑 §2 | 同决策点补位尝试 ≤2 |
| 连续 2 次补位失败 | 标 `prereq_unclosed=1` 写入该步；回原题升层但**不越过 L3**，先发 `exit_offer`，学生接受后才可 L4（C8 只允许显式放弃） | — |
| 会话级 | `session_gap_budget = 3`（替代 G9 的 2） | 超出后只允许 probe |
| 嵌套 | `stack.depth <= 2` | 超深即强制回原题 |
| 返回后又 stall≥2 且同一 kp | 该 kp 进 `detour_blocked`，不再回溯 | 沿用 `policy.detour_blocked_kps` |

---

## 6. KG 运行时数据契约

节点/边可序列化为本地 JSON，字段 snake_case；`kg_version` 进每条决策与 LearningEvent。

```json
{
  "kg_version": "kg-2026.11-r1",
  "cognitive_types": ["concept","procedure","condition_judgment","representation","strategy"],
  "edge_defaults": {"kind":"PREREQUISITE","source":"curriculum","status":"approved","confidence":0.8},
  "nodes": [
    {"kp_code":"MATH-QE-FORM","name":"化为一般式","grain":"kc","cognitive_type":"procedure","difficulty_prior":0.20},
    {"kp_code":"MATH-QE-DISCRIM","name":"判别式与交点个数","grain":"kc","cognitive_type":"condition_judgment","difficulty_prior":0.45},
    {"kp_code":"MATH-QE-VIETA","name":"根与系数关系","grain":"kc","cognitive_type":"procedure","difficulty_prior":0.40,
     "misconceptions":["MIS-VIETA-SIGN","MIS-VIETA-SWAP"],
     "teachability":{"material":"kb:slice-0142","verify_template":"assemble:2blank"}},
    {"kp_code":"MATH-CONIC-SUBST","name":"直线与圆锥曲线联立","grain":"kc","cognitive_type":"procedure"},
    {"kp_code":"MATH-CONIC-SLOPE","name":"斜率不存在/为零的分类","grain":"kc","cognitive_type":"condition_judgment",
     "misconceptions":["MIS-SLOPE-MISS"]},
    {"kp_code":"MATH-CONIC-MIDCHORD","name":"中点弦与点差法","grain":"kc","cognitive_type":"strategy"}
  ],
  "edges": [
    {"from":"MATH-CONIC-MIDCHORD","to":"MATH-CONIC-SUBST","weight":0.90,"expert_kappa":0.71,"cooccur_lift":1.9,"verified_at":"2026-10-20"},
    {"from":"MATH-CONIC-SUBST","to":"MATH-QE-VIETA","weight":0.85,"expert_kappa":0.68,"cooccur_lift":1.7},
    {"from":"MATH-CONIC-SUBST","to":"MATH-QE-DISCRIM","weight":0.80,"expert_kappa":0.74,"cooccur_lift":1.5},
    {"from":"MATH-QE-VIETA","to":"MATH-QE-FORM","weight":0.90,"expert_kappa":0.80},
    {"from":"MATH-QE-VIETA","to":"MATH-QE-DISCRIM","weight":0.60,"expert_kappa":0.55},
    {"from":"MATH-CONIC-SUBST","to":"MATH-CONIC-SLOPE","weight":0.70,"expert_kappa":0.66}
  ],
  "misconceptions": [
    {"mis_id":"MIS-VIETA-SIGN","kp_codes":["MATH-QE-VIETA"],"desc":"和取 +b/a（符号错）","severity":2},
    {"mis_id":"MIS-VIETA-SWAP","kp_codes":["MATH-QE-VIETA"],"desc":"和积对调","severity":2},
    {"mis_id":"MIS-SLOPE-MISS","kp_codes":["MATH-CONIC-SLOPE"],"desc":"设 y=k(x-1) 漏竖直/水平情形","severity":3}
  ]
}
```

字段约束：`source ∈ {curriculum, behavior, expert}`；`status ∈ {draft, approved}`，draft 边不参与回溯（沿用 `kp_graph` 既有口径）；`verified_at` 缺省即视为过期，降权至 0.4。Misconception 是一等节点，`judge.hypothesis_kp` 经 `misconception → kp_codes` 反查即得行为信号（复用 G3 双信号，不新建通道）。

---

## 7. 圆锥曲线题完整走查

题：椭圆 `x²/4 + y² = 1`，过 `P(1,0)` 的直线 `l` 交椭圆于 `A、B`，求弦 `AB` 中点 `M` 的轨迹方程。`dp.target_kp = MATH-CONIC-MIDCHORD`。

| 决策点 | 信号（字段） | 图查询 | 选定动作 | 形式 | 判据 | 返回目标 |
|---|---|---|---|---|---|---|
| DP1 设线 | `stall_count=1` → `I=0`；`kt_unknown=1` → `K` 不计（§1.3）；无自述 `S=0` → `n=0` | 不查（n=0） | T5 引导，**不回溯** | `binary`：「设 x=ty+1 是否覆盖所有过 P 的直线」 | 判据=覆盖性二值 | — |
| DP2 联立+判别式 | DP1 通过（`p_known=0.62`） | 仅登记 `MATH-CONIC-SUBST` | 正常推进，`assemble` 填 `(t²+4)y²+2ty-3=0` | 符号拼装 | Δ=16t²+48>0 恒成立 | — |
| **DP3 韦达→中点** | 两次 `wrong`：`stall_count=2`、`form_fail_streak=2`、`misconception=formula`、`self_report`=「我总记成加号」、`kp_anchor=MATH-QE-VIETA` → `I=1,S=1`；`K=1`（`p_known=0.31`，`evidence_n=3`）→ `n=3` | `bfs_prereq(MIDCHORD, ≤3)` → VIETA(0.28, d=2)、SUBST(0.74, d=1)、DISCRIM(0.66, d=2)、FORM(0.81, d=2) | `locate_minimal_gap` → **MATH-QE-VIETA**（d=2，p 最低，前置 FORM/DISCRIM 均 ≥0.60 → ready） | `assemble` 2 空（给 `3x²-5x+2=0` 填和与积，选 `-b/a` 依据） | 两空全对 ∧ 无提示 | — |
| 补位验证 | `verify` 新情境 `2x²+7x-4=0`（异表同构） | 固定 `verify_template` | 通过：`correct, hint=0, attempt=1, 9.8s ≤ 1.5×25s` | `cloze` | strict 五条件 | 回 DP3 |
| DP3 复返 | `resume_mode=same_step_same_form` | — | 同题重发（原形式 `cloze`） | `cloze` | `y1+y2=-2t/(t²+4)` | — |
| DP4 消参+范围 | 第一次 `wrong`（丢范围 `x∈[0,1]`）→ `I=0`（stall<2） | 不回溯 | T5 引导 | `sequence` 排序 + 一句理由 | 轨迹 `(x-1/2)²+4y²=1/4`；`0≤x≤1` | — |

关键点：DP1 的首次错误**故意不触发**回溯（`stall≥2` 门 + 冷启动 `K` 不计），证明融合规则不是「错就补课」；DP3 的触发同时具备三源证据，且回溯停在「韦达定义」而非更深的「解方程」，因为 FORM/DISCRIM 已达标（C-d）。整个补位不新增表、不新增 LLM 判定，只多一次图查询与一次结构化验证。

---

## 8. 与 V5 的关系

| V5 机制 | 决策 | 一句理由 | 条款 |
|---|---|---|---|
| `detour` 五段状态机（probing→checking→transferring→bridge） | **KEEP** | 骨架已是 C5 要求的「补位→验证→返回」，缺的只是触发源与定位算法 | C5、C1 |
| `detour` 触发（`route_turn` T6 的 `detour_available` 布尔） | **ADAPT** | 改为消费 §1 三源计数与 §2 `GapDecision`，不再由单布尔决定 | C1、C3 |
| `kp_graph.locate_gap` | **REPLACE** | 阈值 0.4 + BFS 最近 = 只看掌握度，未含就绪/可教/认知类型，且未学按 0 计导致祖先全红 | C3、C10 |
| `policy.detour_budget`（≤2） | **ADAPT** | 升为 `session_gap_budget=3` 并加 per-dp 与嵌套上限，防补位挤占原题 | C6 |
| `policy.detour_blocked_kps` | **KEEP** | 已是防「跳过→再错→再绕同一缺口」的确定性闸 | C3 |
| `kp_content.get_kp_teaching_content` | **KEEP（升级语义）** | 从「讲解素材」升级为可教性判据 C-c，kb 0/4 时该前置直接不入选 | C5 |
| `main._opening_gate_detour` 对已有学情用户 | **DROP** | 开场一次性溯源已被证明误诊（集合→导数），前置门控应逐决策点触发 | C3、C6 |
| `G8 placement`（冷启动微评估） | **KEEP** | 唯一合法的冷启动入口，限 1 次且不占补位预算 | C5 |
| detour 迁移失败 fail-open 直桥 | **DROP** | 验证不通过必须可识别，不能静默 bridge；改为 §9 的显式降级码 | C5、C3 |

---

## 9. 图谱不可用 / 数据缺失的降级

| 情形 | 检测 | 行为 | 用户可见 | 记录 |
|---|---|---|---|---|
| 图服务异常 | 加载抛错/超时 | 不补位，走 T7 换表征 + T8 升层 | 无补课卡（不假装有图） | `kg_unavailable=1` |
| 目标 kp 零邻接 | `GapResult.zero_adjacency=True` / `edge_coverage<1` | 用 `errorhunt` 做误解辨析，不声称「已定位前置」 | 「先确认卡点」 | `kg_edge_missing=1` + 覆盖率 |
| 有节点但无材料 | `teachable=0` | 试下一候选；全无 → L3 范例渐隐 | 卡面标「本题无教材出处」 | `ungrounded_teach=1` |
| 全部候选不就绪 | C-d 全 false | 取 `depth` 最大者做 1 题 probe 再判，不直接讲 | — | `gap_unready=1` |
| 冷启动无学情 | `kt_unknown=1` | 先验 0.30，须 `I∧S`，placement 1 次 | — | `prior_source="default"` |
| 验证物料构建失败 | `verify_template_exists=0` | **不启动补位**（fail-closed） | 「这题先按原路走」 | `verify_material_missing=1` |

不变式：任何降级都不得输出「你缺的是 X 前置」这类未经验证的断言；所有降级码进 `meta.socratic`，可回放、可统计。图上无证据即无教学动作——这是本设计相对 V5 最硬的一条纪律。

---

## 10. 诚实边界

- 形式匹配表的映射依据是 §5.2 的模块级证据，**未做 per-cognitive-type 迁移对照**，全部标 `DESIGN_HYPOTHESIS`。
- 「浅层优先回溯更快回到原题」`DESIGN_HYPOTHESIS`，需在 P7 以「回原步首答通过率 +10pp、时长 ≤1.5×」检验。
- 中粒度 KC 与现有 `knowledge_points.code` 编码是否对齐尚未验证；`assert_code_alignment` 覆盖率为 0 时本设计整体退化为 §9 第一行（`kg_unavailable`），不得假装可用。
