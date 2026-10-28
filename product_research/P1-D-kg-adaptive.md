# P1-D 知识图谱与自适应路径线 · 交互解剖

> 研究性质：只读调研，不改代码。范围：LLM+KG 前置识别（学术）、新高考数学 KG 平台、开源 math-KG、松鼠 AI 类自适应、Khan Academy mastery（对照）、ALEKS / Math Academy（KST 基准）。
> 证据标注格式：`[对象, 证据类型, 样本/效应量]`；缺任一项标 `WEAK_EVIDENCE`。产品先例与实证支持分开写。

## 0. 结论摘要

1. **行业主流不是"掌握度阈值找最低祖先"，而是"可学边界（ready-to-learn / outer fringe）+ 前置闭环重试"**：ALEKS 用 KST 外边缘，Math Academy 用"诊断补前置→重试同一课"，我们 G10 的 outer-fringe 方向正确。[ALEKS, 产品+理论, ~400 题型/课程；Math Academy, 产品文档, 无量化]
2. **前置边不是"越细越好"，也不是"LLM 自动生成即可"**：GPT-4o 在 LectureBankCD 前置二分类仅 74.59% Acc / 77.71% F1，约 1/4 边是错的，只能做 draft。[Graphusion, 基准评测, LectureBankCD]
3. **粒度有一个可复用的工程锚点：一个知识点 = 一次 5 分钟微课/一课时**。Math Academy 每课程 500–1000 个知识点、每题约 20 题；中文实践者 300+ 个初中知识点、1 KP=1 课时。[Math Academy, 厂商文档；中文实践博客, 单案例]
4. **"补完回原题"在行业里是少数派**：Math Academy 明确"同一课失败两次→针对前置补练→重试同一课"；ALEKS 回到目标主题而非原题；松鼠 AI"打地基"直接下探年级，公开材料未见回归原题。[三者为产品文档级证据]
5. **效果量级必须克制**：Khan Academy 11k 学生 RCT 为 +0.12–0.17 SD，Khanmigo 两年整群 RCT 仅 0.06–0.08 SD/年（0.14 SD 为"全年活跃"推算）。练习类软件的实验区间约 0.05–0.20 SD。[Khan Academy RCT, 2024/2026]
6. **本仓库 kp_graph 当前是"脊骨"不是"网"**：29 节点 / 45 边（≈1.55 边/节点），章级粒度，且存在"课标顺序冒充概念前置"的边（TG-01←EL-02 注释自述"必修一主线顺序"）。这决定了缺口定位长期只能落在"上一章"。

## 1. 现状基线（只读核对，用于对照，不是调研结论）

| 维度 | 现状 | 证据 |
|---|---|---|
| 粒度 | 章/主干级：集合、函数、指对、三角、向量、数列、导数、解析几何、立体几何、概率统计 = 29 码 | `services/api/app/services/kp_graph.py`、`scripts/seed_kp_prerequisites.py` |
| 边数 | 迁移 9 + 脚本 36 = 45（脚本 docstring 写"33 条"，与 `EDGES` 实际 36 条不符，文档漂移） | `m2_010_growth_foundation.py:65-69`；`seed_kp_prerequisites.py:45-91` |
| 边来源 | 全部 `source=curriculum, status=approved`；`llm/behavior` 仅枚举预留 | `sgv2_kp_graph_extension.py` |
| 缺口判定 | 静态规则：`mastery < 0.4` 且取 outer-fringe（直接前置全达标）→ 平手取 BFS 最近；无 ready 候选回退"最低掌握度" | `kp_graph.py:110-207` |
| 触发 | 三闸：开场门控 / 受挫（concept 连续 2 次 或 wrong 累计 3 次）/ 显式求助 | `policy.py:379-410` |
| 闭环 | 有：检验通过→桥接语回原步（档位不降）；probe 通过→回原步+1 档；skip→回原步强制档 3 | `main.py:5504+`、`6012-6080` |
| 掌握度 | BKT 仅当单人作答 ≥20 时才启用（当前中位数 2 题，实际走 BKT-lite/正确率） | `services/api/app/services/bkt.py:22-54` |
| 已知断点 | KC 标注失败→`kp_code` 为空→detour 静默不启动（已在 V4 加 warning，仍未根治） | `docs/design/student-guided-solving-v4/evidence/v4-EVIDENCE-MANIFEST.md:51-64` |

## 2. 逐系统解剖

### 2.1 LLM + KG 前置知识识别（学术，2023–2025）

| 问题 | 结论与证据 |
|---|---|
| 1 粒度/建边 | 概念对（concept pair）级，边来自专家课纲 + 数据挖掘（GNN/孪生网络）+ LLM 抽取。Graphusion 用 LLM 从教材构建概念图并在 LectureBankCD 上做前置二分类；DSN-PRL 用方向感知孪生网络预测先序关系，称在三基准超基线 `[DSN-PRL, 论文摘要, 无具体 F1 → WEAK_EVIDENCE]` |
| 2 缺口识别 | 学术侧主流是"知识追踪估计 + 前置约束/传播"，不是规则阈值。PDKT-C 把前置对建模为 ordering pair 作为 KT 约束，缓解数据稀疏，提升掌握预测 `[Chen et al. 2018, 会议论文, 无效应量 → WEAK_EVIDENCE]`；后续图 KT（GKT/APGKT/SPARK-KT 一类）把概念图作为结构先验，但**输出是预测精度，不是"该不该补课"的决策规则** |
| 3 回原题闭环 | 学术框架基本不涉及。KT 论文的评估对象是下一次作答预测，不是教学干预闭环 `[综述性判断，无单篇可引 → 记为研究空白]` |
| 4 效果数据 | 只有边抽取/预测指标：GPT-4o 前置关系 74.59% Acc、77.71% F1（BERT 72.42% Acc）`[Graphusion, 基准, LectureBankCD]`。无学习增益数据 |
| 5 失败模式 | 论文自述 LLM 抽取"质量控制"是瓶颈（需人工复核、需加前置链）`[Rate-Distortion KG, 2025, 定性]`；LLM 抽取的边缺证据句、方向易反，是公认弱点 `WEAK_EVIDENCE（多篇二手综述提及，未取到单篇量化）` |

**判读**：LLM 适合"提议 draft 边 + 附 evidence"，不适合直接进 approved。75% 准确率意味着 4 条边错 1 条，而错误前置会直接把学生送去补一个不存在的缺口。

### 2.2 新高考数学知识图谱平台（评测学 / 教师自建图谱 / 松鼠 AI 高中案例）

| 问题 | 结论与证据 |
|---|---|
| 1 粒度/建边 | 评测学：知识点关系含"上下位/包含/先后序"，"先行知识点"可为 0/1/多个且跨年级，人工教研梳理，公开文章明确"工作量庞大、无法一蹴而就"`[评测学, 产品说明, 无量化]`。教师自建高中数学图谱：按教材章节 + 核心素养分层，节点挂"教材位置/素养"，仍是人工标注 `[B 站/知乎公开产品, 单案例]` |
| 2 缺口识别 | 产品化路径普遍是"初始测评定位 → 推薄弱点"，规则不公开。评测学只描述图结构，未公开触发阈值 `[产品文档, 无阈值 → WEAK_EVIDENCE]` |
| 3 回原题闭环 | 公开材料未见"补完回原题"的显式机制；图谱主要服务于"查漏补缺"与推荐，不是题内闭环 `[证据缺失，记为未公开]` |
| 4 效果数据 | 无公开实证（无 RCT、无前后测报告）`[无公开实证]` |
| 5 失败模式 | 公开讨论集中在"梳理成本高、教材改版需重维护"，而非算法失败 `[从业者文章, 定性]` |

### 2.3 开源 math-knowledge-graph（os-taxonomy / Gitee math-knowledge-graph）

| 问题 | 结论与证据 |
|---|---|
| 1 粒度/建边 | os-taxonomy（Marble Skill Taxonomy）：4–15 岁 8 学科、**1,590 个微主题、3,221 条前置边**，DAG，边分 `hard/soft` 并附"人话理由"，对齐 7 套课标（3,261 条映射），JSON 零依赖，ODbL `[os-taxonomy, 开源数据集, 1590 节点/3221 边]`。Gitee `ynlp/math-knowledge-graph` 为小学到大学的概念/定理依赖，声明用于路径规划与智能辅导，但 README 未见规模与验证 `[WEAK_EVIDENCE]` |
| 2 缺口识别 | 数据集本身不含诊断算法；生态用法是"给 LLM 当外挂/包成 MCP 查'学这个之前要会什么'"`[项目说明, 无算法]` |
| 3 回原题闭环 | 无。定位是"结构化底座"，闭环由上层产品负责 `[数据集边界]` |
| 4 效果数据 | 无学习效果数据；只有结构指标（边/节点比 ≈2.0）`[无公开实证]` |
| 5 失败模式 | 社区讨论集中在"硬/软前置混用会让路径过约束"，以及课标对齐粒度不一致 `[二手讨论, 定性 → WEAK_EVIDENCE]` |

**可复用点**：`hard/soft` 二分 + 每条边一句理由 + 课标条款编号，是最低成本的可审计边结构，正好对应我们 `source/confidence/evidence/status` 四列（已建，未用满）。

### 2.4 松鼠 AI（自适应产品先例，重点看"打地基"）

| 问题 | 结论与证据 |
|---|---|
| 1 粒度/建边 | "超纳米级拆分"：初中数学 **>10,000 个知识点**（教材通常 2,000–3,000）；创始人称一元二次方程 ALEKS 拆 13 个、松鼠拆 107 个；依赖关系部分由贝叶斯网络/算法挖掘 `[创始人访谈 + 媒体转述, 单方口径]` |
| 2 缺口识别 | 初始测评 + 答题行为（路径、停留时长、重复错误）+ 错因标注驱动；"高阶知识点反复出错 → 自动溯源补前置"（"打地基"）`[厂商材料, 无阈值/无混淆矩阵 → WEAK_EVIDENCE]` |
| 3 回原题闭环 | **未见**。公开描述是"推送低年级内容根治漏洞""短期看似慢"，语义上是**换到另一条更低年级的路径**，不是回原题 `[厂商材料, 定性；无回归原题的公开证据]` |
| 4 效果数据 | ① 8 小时初中数学对照：AI 组掌握 42 个知识点 vs 真人 28 个；提分 +5.4 vs +0.7（公司口径，未给 n/分配方式）`[WEAK_EVIDENCE]`；② 聊城文苑高中：实验组 84 人 vs 对照 198 人，期中 104.7 vs 73.55（满分 120），称发表于《中国教育信息化》`[准实验, 84/198, 非随机、校本实施混杂]`；③ 吉尼斯 1,662 人：六年级 87.58 vs 78.80、七年级 92.91 vs 79.07 `[企业发起, 非独立]`；④ "效率提升 5–10 倍"为营销口径 `[无实证]` |
| 5 失败模式 | 公开讨论几乎只有正面材料；可观察到的结构性风险是"打地基"会把学生长期带离当前学习单元（路径漂移），且 107 个 KP/知识点会让补课单元切得过碎 `[推断，需以产品实测为准 → 标 HYPOTHESIS]` |

### 2.5 Khan Academy mastery（对照：概率模型退场）

| 问题 | 结论与证据 |
|---|---|
| 1 粒度/建边 | 技能（skill）级，一门课数十到数百 skill；先修关系由内容团队维护，**不是**运行时图推理。状态四档：attempted → familiar → proficient → mastered，由启发式规则（答对数量）驱动，而非概率模型 `[Khan 官方博客 + arXiv 2605.04816 综述, 定性]` |
| 2 缺口识别 | 不做"前置缺口定位"。mastery challenge 混合已学 skill 做间隔复现；缺口体现为某 skill 卡在 familiar `[官方文档, 定性]` |
| 3 回原题闭环 | 有弱闭环：skill 未到 proficient 可重复练同一练习；但**没有"补前置→回原题"链路**，前置只是一条可点的知识地图链接 `[官方文档]` |
| 4 效果数据 | ① 11k 学生 RCT（Oreopoulos，多伦多大学）：3–6 年级、每周 ~35 分钟，年末数学 **+0.12–0.17 SD**；7–8 年级无同等效果 `[RCT, ~11,000]`；② Khanmigo 两年整群 RCT（田纳西 18 所初中）：每学期 +1.3 全国百分位 ≈ **0.06–0.08 SD/年**，全年活跃推算 0.14 SD，且与"不用 AI 的 Khan 练习"相近；中位数学生只在 17% 的错题环节向 AI 发消息 `[整群 RCT, 18 校]` |
| 5 失败模式 | 官方与研究者都承认：**参与度**是天花板（给了工具但不用）；概率掌握度在低数据下不稳定，故改用可解释启发式 `[RCT 作者结论 + 官方博客]` |

### 2.6 ALEKS / Math Academy（KST 基准，回答"闭环长什么样"）

| 问题 | 结论与证据 |
|---|---|
| 1 粒度/建边 | ALEKS：一门课 ~400 个"问题类型"，知识空间由专家定义 + 数据校验（"掌握 Y 则掌握 X 的概率"）`[KST 论文 + 产品文档, ~400 题型]`。Math Academy：全体系数千主题、每课程 500–1,000 知识点、每知识点约 20 题、题库 1–2 万题；**前置边与"包含关系"全部专家手工构建**，明确不用算法生成 `[官方 FAQ, 厂商文档]` |
| 2 缺口识别 | ALEKS：外边缘 = "此刻可学"集合，初始评估 ~25 题自适应收敛；Math Academy：诊断测试**同时测本课程与低年级前置**，缺口自动进学习计划 `[产品文档, 定性]` |
| 3 回原题闭环 | **Math Academy 是行业里最接近我们设计的**：同一课失败两次 → 先针对该生具体困难点做前置补练 → 再要求重试同一课 `[官方 FAQ, 定性]`。ALEKS 是"补完前置，目标主题回到外边缘"，回的是**主题**不是**原题** `[KST 外边缘语义]` |
| 4 效果数据 | ALEKS：ASU Online 实施后 C 及以上比例 58%→69%（厂商案例，前后对比非随机）`[厂商案例, 单校]`；课后项目 RCT（25 周）显示 ALEKS 组与专家教师组成绩相当，但**所需教师帮助显著更少**`[RCT, Computers & Education 2013]`；"90% 掌握率/97% 预测准确率"为厂商口径 `[WEAK_EVIDENCE]`。Math Academy："同样时间覆盖约 4 倍内容"为自述，无同行评审 `[WEAK_EVIDENCE]` |
| 5 失败模式 | KST 的命门是**知识空间有效性**：结构错了，评估与"可学"判断一起错；Math Academy 的命门是**人工成本**（数万条边 + 每 KP 20 题，官方自述"在人力极限边缘"）`[官方 FAQ, 定性]` |

## 3. 横向对比

| 系统 | 粒度 | 建边方式 | 缺口触发 | 补位后回原题 | 实证强度 |
|---|---|---|---|---|---|
| 本仓库 kp_graph | 章级 29 节点 / 45 边 | 课标人工（含教学顺序边） | mastery<0.4 + outer-fringe + 3 行为闸 | **有（回原步，保档）** | 无学习效果实证 |
| 学术 LLM+KG | 概念对 | 专家+挖掘+LLM | KT 预测，无教学触发 | 无 | 边抽取 75% Acc |
| 评测学/教师图谱 | 课时级 | 人工教研 | 测评定位，未公开 | 未见 | 无 |
| os-taxonomy | 微主题 1590/3221 边 | 人工 + 课标对齐（hard/soft） | 不含算法 | 无 | 无 |
| 松鼠 AI | 纳米级 10,000+ | 人工拆分 + 算法挖关联 | 反复出错→溯源 | 未见（换路径） | 公司口径 + 1 项准实验 |
| Khan Academy | skill 级 | 内容团队 | 无前置定位 | 弱（重练同 skill） | RCT +0.12–0.17 SD |
| ALEKS | ~400 题型/课程 | 专家 + 数据校验 | 外边缘 | 回主题 | 1 项 RCT（等价教师） |
| Math Academy | 500–1000/课程 | 全人工 | 诊断含低年级 | **有（重试同一课）** | 自述 4x，无 RCT |

## 4. 效果数据汇总（只列可引用数字）

| 来源 | 研究类型 | 样本 | 结果 |
|---|---|---|---|
| Khan Academy RCT | 随机对照 | ~11,000，3–6 年级 | +0.12–0.17 SD/年（35 min/周）；7–8 年级无效 |
| Khanmigo 两年实验 | 整群 RCT | 18 所初中 | 0.06–0.08 SD/年；0.14 SD（全年活跃推算） |
| ALEKS @ ASU Online | 前后对比 | 单校单课 | C 及以上 58%→69% |
| ALEKS 课后项目 | RCT | 25 周，中学生 | 与专家教师等效，教师介入更少 |
| 松鼠 AI 聊城文苑 | 准实验 | 84 vs 198 | 104.7 vs 73.55（/120） |
| 松鼠 AI 8 小时实验 | 对照（公司） | 未披露 | 42 vs 28 知识点；+5.4 vs +0.7 |
| Graphusion | 基准评测 | LectureBankCD | 74.59% Acc / 77.71% F1 |
| wheel-spinning 研究 | 日志分析 | 123,000 份作业 | 掌握=连续 3 对；10 题未掌握=空转 |

**判读**：所有"图谱/自适应"的效果量都在 0.05–0.20 SD 量级，松鼠 AI 的"+31 分"更可能来自课时增量与实施强度，而不是图谱本身。任何"图谱上线即提分"的承诺都不成立。

## 5. 失败模式（公开资料 + 结构化风险）

| 失败模式 | 证据 | 对本仓库的含义 |
|---|---|---|
| 图过粗 → 缺口=上一章 | 我们 29 节点/45 边、1.55 边/节点；BFS 深度 4 内几乎覆盖整条链 | 补课单元过大，学生倾向 skip（产品已有 skip 分支，等于承认） |
| 图过细 → 关系爆炸 + 召回噪声 | 中文实践者：拆到"最小教学单元"后关联爆炸、检索召回不相关，改为"1 KP=1 课时"；松鼠 107 KP/一元二次方程 | 扩图目标应是 100–150 个"微课单元"，不是 10,000 |
| 误判前置（边错） | LLM 边抽取 ~75% Acc；我们种子里 TG-01←EL-02 注释即"必修一主线顺序" | 教学顺序 ≠ 概念依赖；这类边会把学生送去补"其实不需要"的内容 |
| 补课不回归 / 路径漂移 | 松鼠"打地基"下探年级；ALEKS 回主题不回题；Math Academy 才回原课 | 我们"回原步保档"是差异化优势，但缺数据证明它有效 |
| 反复补同一缺口 | wheel-spinning（10 题不掌握）；我们 G9 blocked + 会话 ≤2 | 硬闸只做"停"，未做"换策略"（换表征/换模态） |
| 冷启动"未学=不会" | 我们曾每題开场必绕行，已用 placement 修 | 仍需监控 placement 通过率，否则变成新的开场负担 |
| 掌握度模型在低数据下失真 | BKT 门槛 20 题，实际中位数 2 题；Khan 从概率模型退回启发式 | 不要用 BKT 后验做缺口判据，除非单人单 kp 有足够样本 |

## 6. 对现有 kp_graph 路由的可借鉴点

1. **把 outer-fringe 作为唯一缺口语义，并把回退率变成产品指标**：`outer_fringe_empty_fallback` 目前只是 info 日志。ALEKS/Math Academy 的"可学边界"必须可观测；回退率高说明图或掌握度数据不足，应转入"补数据"而不是继续绕行。
2. **边必须分型，不只分来源**：加 `edge_type = conceptual | curricular | procedural`（os-taxonomy 的 hard/soft 同类）。`TG-01←EL-02`（"必修一主线顺序"）应标 curricular，不参与缺口定位或降权，否则会把教学进度误判为认知前置。
3. **粒度目标写死为"一次 5 分钟微课可讲完"**：以 29 个章级节点为骨架，扩到 100–150 个微课单元（每章 3–5 个），边密度目标 ≥2 边/节点。Math Academy 的 500–1000/课程与中文实践者的"1 KP=1 课时"指向同一量级。
4. **把"回原题"做成可度量的对象，而不是一句文案**：Math Academy 的"失败两次→补前置→重试同一课"与我们 detour 同构。建议在 `plan.detours[]` 增 `retry_outcome`（原步重试后 verdict）与 `mastery_delta`，形成"补课→回归→原题是否通过"的闭环率指标。
5. **LLM 只做 draft 边，且必须带 evidence 句 + 方向自检**：75% 准确率下，`schema 引导 + 反例样例 + 双向一致性检查（A→B 与 B→A 同时为真则拒绝）` 比"多让模型想一步"更有效；审批流已建（status draft/approved），缺的是 LLM 批量提议的入口与拒绝率统计。

## 7. 应避免的失败模式

1. **用课标顺序冒充前置**：这是当前种子数据最具体的缺陷。后果不是"补错课"，而是"补了也不需要，且挤掉了真正的缺口"。
2. **把图扩到纳米级**：松鼠 AI 的 10,000+ 依赖其 10 年教研与 20 亿行为数据；我们没有对应的标注产能，扩到纳米级只会得到一张不可审计的图。过细还会让 detour 的 5 分钟承诺失效。
3. **让补课变成"另一条学习路径"**：一旦 detour 允许跨题、跨步、跨会话延续，原题上下文就丢了。现有"绕行不跨题"（新题入口）与"回原步保档"应作为硬约束保留。
4. **用 BKT 后验当缺口判据**：我们自己的数据（中位数 2 题）已证明参数不可估；Khan 退回启发式也是同一教训。阈值 + 连续错误 + 行为信号更稳。
5. **反复补同一缺口只做"阻断"不做"换策略"**：blocked 后只降档，学生会停在"看得见答案但不会"的状态；应提供第二种补位形态（图形/动态演示/类比），否则 wheel-spinning 只是从"重复补课"变成"重复看示范"（cold start 的 placement 同理，需监控首题放弃率，避免诊断变成第二道考试）。

## 8. 桥接假设与反例条件

- **H1｜边密度假设**：把每节点入度从 ~1.5 提到 ≥2、并区分边型后，缺口定位会从"上一章"下沉到"可补的最小单元"。
  *反例条件*：若 BFS≤4 内的 `<0.4` 候选长期只有 1–2 个（mastery 记录稀疏），增边不改变 gap 选择 → 应先补作答数据/测评覆盖，而不是继续扩图。
- **H2｜回原题假设**：补位后回原步保档，比"换路径继续学"更能保住原题上下文并提升迁移。
  *反例条件*：若 detour 通过后原步重试失败率 >70%，说明补的 kp 不是真卡点（误判前置）或补课物料难度错配 → 闭环形式无效，需改判据而非改文案。
- **H3｜行为信号优先假设**：`judge.hypothesis_kp` 命中前置链时优先于静默掌握度，能降低误判率。
  *反例条件*：若 hypothesis_kp 命中前置链的比例 <30%（KC/错因标注噪声过大），行为信号会把学生带偏 → 回退到"掌握度 + outer-fringe"，行为信号只做 tie-break。
- **H4｜硬闸无害假设**：单会话 detour ≤2 + 同 kp blocked 消除循环，且不显著损害完成率。
  *反例条件*：若 blocked 触发后原题完成率显著下降（学生直接退出），说明闸门过紧 → 改为"降档 + 换表征继续"，而不是阻断补位。
- **H5｜链深足够假设**：BFS 深度 4 覆盖绝大多数真实缺口。
  *反例条件*：若真实缺口频繁落在 depth>4（如导数压轴题的真实缺口是分数运算），需允许"跨链跳转"或按题目步骤反查而非只沿章级链回溯。

## 9. 来源清单

1. Graphusion（RAG 科学 KG 构建，LectureBankCD 前置二分类 74.59% Acc）https://arxiv.org/html/2410.17600v2
2. Rate-Distortion Guided KG Construction from Lectures（LLM 抽取的质量控制讨论）https://arxiv.org/html/2511.14595v1
3. 基于方向感知孪生网络的知识概念先序关系预测（DSN-PRL）https://www.jsjkx.com/CN/10.11896/jsjkx.250600005
4. Prerequisite-Driven Deep Knowledge Tracing（Chen et al., ordering-pair 约束）https://www.zhangqiaokeyan.com/academic-conference-foreign_7th-world-multiconference-systemics-cybernetics-informatics_thesis/0705014327558.html
5. os-taxonomy（Marble Skill Taxonomy：1590 微主题 / 3221 前置边 / hard-soft / ODbL）https://github.com/withmarbleapp/os-taxonomy
6. os-taxonomy 中文解读（规模、边强度、课标对齐）https://blog.csdn.net/gitblog_00126/article/details/168545058
7. Gitee math-knowledge-graph（小学到大学概念依赖）https://gitee.com/ynlp/math-knowledge-graph
8. 评测学知识图谱（先行知识点、跨年级前置）https://www.toutiao.com/article/6967223037037380104/
9. 中文实践：知识点图谱粒度与 LLM 标注 ~70% 准确率 http://www.mrgr.cn/news/15178
10. 松鼠 AI 知识点拆分规模（ALEKS 13 vs 松鼠 107；初中数学 10,000+）https://www.36kr.com/p/1723000258561
11. 松鼠 AI 8 小时对照实验与"打地基"说明 https://mtz.china.com/touzi/2025/1215/207792.html
12. 松鼠 AI 聊城文苑高中 84 vs 198 对照 https://m.itbear.com.cn/html/2026-10/1577056.html
13. 松鼠 AI 吉尼斯 1,662 人实验 https://m.tech.china.com/hea/articles/20260115/202601151797927.html
14. Khan Academy mastery 四档与"proficient 作为度量" https://blog.khanacademy.org/why-khan-academy-will-be-using-skills-to-proficient-to-measure-learning-outcomes/
15. Khan Academy 11k 学生 RCT（+0.12–0.17 SD）https://blog.khanacademy.org/university-of-toronto-randomized-controlled-trial-of-11k-students-demonstrates-a-meaningful-positive-effect-of-khan-academy-on-student-learning/
16. Khanmigo 两年整群 RCT（0.06–0.08 SD/年，参与度低）https://edworkingpapers.com/ai26-1551
17. Build AI Companions（Khan mastery 启发式与概率模型退场）https://arxiv.org/html/2605.04816v2
18. ALEKS 与 KST：外边缘/内边缘 https://www.sciencedirect.com/science/article/abs/pii/S0022249621000134
19. ALEKS ASU Online 58%→69% https://www.aleks.com/highered/
20. ALEKS 课后项目 RCT（与专家教师等效、教师介入更少）https://m.zhangqiaokeyan.com/academic-journal-foreign_computers-education_thesis/020411090266.html
21. Math Academy 知识图谱与"知识边界"（中文译介）https://zhuanlan.zhihu.com/p/18159574293
22. Math Academy 图谱构建（500–1000 KP/课程、每 KP ~20 题、全人工）https://zhuanlan.zhihu.com/p/1916803246829314569
23. Math Academy 练习 FAQ（失败两次→前置补练→重试同一课）https://zhuanlan.zhihu.com/p/1904986844518684475
24. wheel-spinning（123,000 作业；3 连对=掌握，10 题未掌握=空转）https://www.edutopia.org/article/difference-between-productive-struggle-and-spinning-your-wheels
25. 仓库内证据：`services/api/app/services/kp_graph.py`、`services/api/scripts/seed_kp_prerequisites.py`、`services/api/app/skills/socratic_solver/policy.py`、`docs/design/student-guided-solving-v2/DESIGN.md` §3.5/§4.2、`docs/design/student-guided-solving-v4/evidence/v4-EVIDENCE-MANIFEST.md`
