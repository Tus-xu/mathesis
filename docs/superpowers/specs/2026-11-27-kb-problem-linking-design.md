# 题目—教材—知识图谱连接设计（B：开源图谱）

日期：2026-11-27
状态：**设计待批准**（尚未实现）
分支：`feat/kb-problem-linking`
产品口径：模型自洽；不做 SymPy/交叉验证（沿用 2026-11-27 决策）
许可决策：用户确认 **非商业 / 可用 NC 数据**

## 1. 意图与为什么

当前引导式解题的 RAG 不是“没有教材”，而是**题目到教材概念的入口断了**：

- 整题直接检索时，教材里的正确切片经常不进 top-k；
- 题目里没有“离散型随机变量的均值/数学期望”这类教材词，向量/trgm/别名三路都难命中；
- `goal` 没有 `kp_code`，`_candidate_targets` 的名称 bigram 也匹配不上，于是：
  - 没有 KP → 没有教材引用 → 回溯卡降级为“教材里暂时没有可核对的完整链路”；
  - 即使 RAG 返回了泛概率片段，也不是学生真正需要的知识点。

本轮选择 **B：引入开源课程知识图谱作为概念层**，把题目先映射到概念，再由概念去检索教材、走先修图。目标是让“任何一道题”都能找到它对应的教材位置和可教学的前置链，而不是只修一个截图题。

## 2. 目标 / 非目标 / 反目标

### 2.1 目标

1. 题目能稳定映射到 1–3 个课程概念（taxonomy topic），并给出置信度和证据。
2. 概念能定位到教材切片（chunk），RAG 能按 concept/topic 过滤并返回带 citation 的教材内容。
3. 回溯卡能用 concept 的先修边生成 2–3 层可教学链；材料不足时诚实降级，不编造。
4. 新题库/新题面不依赖题号、题目白名单或离线话术。
5. 评测可复现：题目→概念、概念→教材、端到端回溯三层指标。

### 2.2 非目标

- 不接入 SymPy/交叉验证；不把数学正确性作为本轮门禁。
- 不替换现有 301 个 `knowledge_points`，不迁移/删除 `mastery_records`、`error_records`、`chunks.kp_ids`。
- 外部 topic 只服务检索/回溯，不改学生 mastery/error 的计分口径；学情仍按现有 `knowledge_points` 记录，后续如需打通另立迁移。
- 不做通用 GraphRAG 全家桶；本轮只做课程概念层 + 多路检索 + 先修图。
- 不引入 K12-KGraph 数据进生产（许可证为 CC BY-NC-SA 4.0，ShareAlike 会传染；只做离线评测/参考，见 §5.2）。

### 2.3 反目标（出现即失败）

- 让 LLM 自由生成不存在的知识点，或按题目硬编码 KP。
- 为了让截图题通过而写题目特判、题号分支、预置答案。
- 用 reranker 掩盖召回缺失：query/topic 层没接上时，不允许假装“教材没有”。
- 把 NC 数据在未授权商业场景中发布；不保留来源/许可声明。

## 3. 现状证据（本轮已复现）

### 3.1 截图题

题面：`一个箱子里有5个球，分别以1~5号标，若有放回取三次，记至少取出一次的球的个数X，则E(X)=___.`

直接调用 `RAGPipeline.retrieve(content_type="textbook", scope="student")`：

| query | 结果 |
|---|---|
| 整题 | 4 chunks，`7.3.1 离散型随机变量的均值` **不在 top**；top 是“思考/古典概型/超几何”泛片段 |
| `离散型随机变量的均值 数学期望 有放回抽样 随机变量` | `7.3.1` **top1**（chunk `302425e6…`） |
| 题目 + 概念词 | `7.3.1` **top1** |

日志：`kp_count=0`，`_candidate_targets` 名称 bigram 未命中；`build_backtrack` 没有带引用层级 → `None` → 前端“教材里暂时没有可核对的完整链路”。

### 3.2 本地知识层

- `chunks`：790 条，覆盖人教 A 版 2019 五册（必修一/二、选必一/二/三）。
- `knowledge_points`：301 个；不少是“思考/练习/探究/复习巩固”栏目名（30 个通用名），chunks 的 `kp_ids` 已填但多为 section 级。
- `kp_prerequisites`：192 条 approved，含 `DR/HS/TG` seed 码与 `curriculum` 边；粒度不足以支撑 concept 级回溯。
- `chunks.meta`：有 `book_name`、`section`、`kp_code`、`kp_name`；但 `kp_name` 常是“思考/练习”，不是概念名。

结论：**本地有教材切片，但概念层太薄，题目入口没有接上。**

### 3.3 外部 taxonomy 对截图题的精确落点

- `cnm_h252`：`离散型随机变量的均值`，grade 14，chapter `选必三 第七章 随机变量及其分布 7.3`。
- 先修边：`cnm_h252 -> cnm_h250`（分布列，hard）、`cnm_h252 -> cnm_211`（平均数含义，hard）；`cnm_h253`（方差）反向依赖它。
- 同章还有 `cnm_h249 离散型随机变量`、`cnm_h250 分布列`、`cnm_h255 二项分布`、`cnm_h257 超几何分布`，足以支撑 2–3 层回溯。
- 该 topic 有 4 道自带题（`cnm_h252_q1..q4`），可作为 few-shot 与评测样本。

这说明 B 不是“再加一个泛图谱”，而是能把截图题精确落到 `7.3 均值`，并沿先修边回到分布列/加权平均。

覆盖率预检（只读脚本，2026-11-27）：271 个高中数学 topic 中，**261 个（96%）**的章号前缀能在现有 `chunks.meta.section` 找到；**164 个** topic 名称直接出现在某条 chunk 正文。说明 topic→chunk 的 section 精确/前缀映射是可行的，剩余 10 个需要 embedding/人工补齐。

**Tagger spike（只读，未写库）**：对截图题做 embedding top20 候选 + mini 模型选择，返回：

```json
{"topics":[
  {"code":"cnm_h252","confidence":0.95,"evidence":"题目要求计算离散型随机变量X的数学期望..."},
  {"code":"cnm_h254","confidence":0.9,"evidence":"有放回取球属于伯努利试验..."},
  {"code":"cnm_h255","confidence":0.85,"evidence":"三次有放回取球服从二项分布..."}
],"queries":["离散型随机变量的均值计算","伯努利试验的定义与特征","二项分布的均值公式"]}
```

- `cnm_h252` 正是 `7.3 离散型随机变量的均值`；候选选择耗时约 2.0s（mini）。
- 证明 B 的“题目→概念”可以在真实题上落地；下一步是把 spike 固化为服务、缓存和评测。

## 4. 方案对比与选择

| 方案 | 做法 | 优点 | 代价 | 结论 |
|---|---|---|---|---|
| A 连接器 | 在现有 301 KP 上做 LLM 题目→KP + query expansion | 快、无新数据 | 301 粒度粗，覆盖有限 | 作为 B 的在线链路一部分保留 |
| **B 开源图谱** | 引入课程 taxonomy 作为概念层，题目→concept→chunk→prereq | 覆盖高、题目入口真正接上 | 导入/对齐/评测工作量大；NC 许可 | **本轮主线（用户已选）** |
| C 自建图谱 | 从授权教材切片抽 concept/skill/exercise/prereq | 合法、可长期扩 | 慢、需要人工审核 | 后续数据路线 |

选择 B，但保留 A 的“query expansion/多路召回”作为 B 内部的检索层；C 作为未来替换/补充数据源。B 的数据源选型见 §5。

## 5. 数据源与许可

### 5.1 主数据源：cn-math-taxonomy

- GitHub：`xiaoyang111222/cn-math-taxonomy`（同名镜像 `Guo-astro/cn-math-taxonomy`）。
- 数学：870 个正式知识点（高中 271 个）、1,459 条数学先修边、3,627 道数学题（高中 1,084 道）；对齐人教 A 版 2019 必修两册 + 选择性必修三册；含 `chapter`、`domain`、`grade`、`semester`、`type`、`description`、`mastery_criteria`、`diagnostic_question`。**原始数据没有 `aliases` 字段**，导入时从 name/description/chapter 派生检索别名，人工补充常用同义词。
- 题库 `data/questions.json`：每题有 `topicId`，可用于题目→概念评测/少量 few-shot；不是每道高考题都有，但足以做 gold set。
- 许可：**CC BY-NC 4.0**；用户确认非商业/可用 NC。必须保留来源与许可声明，不用于商业发布。

### 5.2 辅助数据源：K12-KGraph（只做离线评测/参考）

- GitHub：`haolpku/K12-KGraph`；数据 10,685 节点 / 23,278 边；数学 1,475 concepts、428 skills、471 exercises，含 `tests_concept`、`prerequisites_for`、`appears_in`。
- 许可：数据 **CC BY-NC-SA 4.0**，代码 MIT。ShareAlike 会传染到衍生数据；本轮**不把它导入生产表**，只用于：
  - 离线对照评测题目→concept 与先修链；
  - 设计参考（schema/边的类型），不复制数据。
- 若未来要生产使用，需单独评估 SA 义务或拿到授权。

### 5.3 本地教材切片

- 现有 790 个 `chunks` 是已授权教材切片，是 citation 的唯一来源；外部 taxonomy 只提供概念/先修结构，**不替代教材原文**。
- 不引入未授权 PDF/TextbookPage。

## 6. 架构

### 6.1 分层

```
题目文本
  ↓ ① topic linker（候选召回 + LLM 选择 + 缓存）
curriculum_topics（外部概念层，870）
  ↓ ② topic→chunk link / topic→legacy KP link
chunks（现有 790，教材原文）
  ↓ ③ RAG multi-query + topic filter + RRF
KnowledgeContext（chunks + topic path + citations）
  ↓ ④ curriculum_prerequisites（外部先修图）
backtrack card（2–3 层，带教材引用）
```

现有 `knowledge_points`/`kp_prerequisites` 保持不动；新概念层是**并行表**，通过 link 表连接旧 section KP 和 chunks。

### 6.2 新表（Alembic）

```sql
curriculum_topics (
  id uuid pk,
  code varchar(64) unique,          -- cnm_h001...
  name varchar(160),
  domain varchar(32),               -- 数与代数/图形与几何/统计与概率/综合与实践
  grade varchar(16),
  semester varchar(8),
  chapter varchar(240),
  topic_type varchar(32),           -- conceptual/procedural/reasoning/application/modeling
  description text,
  mastery_criteria jsonb,
  aliases text[],
  source varchar(64),               -- cn-math-taxonomy
  source_version varchar(32),
  license varchar(32),              -- CC-BY-NC-4.0
  embedding vector(1024),           -- name+aliases+description+chapter
  metadata jsonb,
  created_at/updated_at
)

curriculum_topic_links (
  topic_code varchar(64),
  kp_code varchar(32),              -- existing knowledge_points.code
  confidence double precision,
  method varchar(32),               -- section_match/embedding/llm
  status varchar(16),               -- approved/candidate/rejected
  primary key(topic_code,kp_code)
)

curriculum_prerequisites (
  topic_code varchar(64),
  prereq_code varchar(64),
  strength varchar(8),              -- hard/soft
  reason text,
  status varchar(16),               -- approved/needs_review
  source varchar(64),
  primary key(topic_code,prereq_code)
)

chunk_topic_links (
  chunk_id uuid,
  topic_code varchar(64),
  confidence double precision,
  method varchar(32),               -- section_match/legacy_kp/embedding/llm
  status varchar(16),
  primary key(chunk_id,topic_code)
)

problem_topic_tags (
  problem_hash char(64),            -- sha256(normalized problem)
  taxonomy_version varchar(32),
  topics jsonb,                     -- [{code, confidence, evidence}]
  queries jsonb,                    -- textbook-style queries
  model varchar(64),
  created_at
)
```

索引：`curriculum_topics(embedding)` HNSW cosine；`curriculum_topics` name/aliases trigram；`chunk_topic_links(topic_code)`；`curriculum_prerequisites(topic_code)`。

### 6.3 导入与链接流水线

离线脚本 `services/api/scripts/import_curriculum_taxonomy.py`（幂等）：

1. 读 `topics.json` / `dependencies.json` / `questions.json`（从临时下载目录；不把外部原始大文件提交进仓库，只提交导入脚本 + `taxonomy_version` + 转换后的 manifest）。**只导入 `id` 以 `cnm_` 开头的数学节点**（4200+ 文件含语文/英语/物理等，不导入其它学科）。**固定上游 commit SHA**，导入 manifest 记录 commit、文件 SHA-256、节点/边/题数、许可证；升级时整批重建，不增量混版本。
2. 校验：节点数、边数、重复 code、先修环（DAG）、高中覆盖。
3. 插入 `curriculum_topics`，批量 embedding：
   - 文本 = `name + aliases + description + chapter`；
   - 失败时保留 NULL，检索走 trgm fallback。
4. 插入 `curriculum_prerequisites`；`status`：默认 `approved`，环/自环/跨学段异常置 `needs_review`。
5. `curriculum_topic_links`：
   - 精确/规范化匹配 `chapter` 的 section 与现有 `knowledge_points.name`；
   - 同册同章 + 名称 bigram/embedding；
   - 低置信置 `candidate`，不参与默认过滤。
6. `chunk_topic_links`：
   - `chunks.meta.kp_code` → legacy KP → topic link；
   - `chunks.meta.section` + `book_name` 与 topic `chapter` 精确/模糊匹配；**先做册别归一化**（`选必三` ↔ `选择性必修第三册`，`高一/高二` ↔ 必修一/二），禁止只按 `7.3` 这种章号跨册匹配；
   - topic text 与 chunk content embedding top1，阈值以上才 `approved`；
   - 歧义样本输出 review CSV，不静默猜。
7. 生成 `coverage-report.json`：chunk 覆盖率、topic 覆盖率、高中三册覆盖率、无链接 topic/chunk 清单。

### 6.4 Topic linker（题目→概念）

`services/api/app/services/curriculum_topic_linker.py`：

```python
async def tag_problem(
    db, rag, chat_fn, problem_text: str, *, top_k: int = 20
) -> TopicTagResult:
    # 1) 缓存：sha256(normalized problem)+taxonomy_version
    # 2) 候选召回：
    #    - curriculum_topics embedding cosine top 12
    #    - name/aliases pg_trgm top 8
    #    - 合并去重，最多 20
    # 3) LLM 选择：只允许返回候选中的 code；1–3 个；
    #    输出 {topics:[{code,confidence,evidence}],queries:[...]}
    # 4) 置信度 <0.45 或没有 topic：标记 low_confidence，
    #    返回候选与 textbook-style queries 供检索 fallback
```

LLM prompt 约束：

- 只从候选 `code` 中选，不得自由命名；
- 每个 topic 必须给 1 句题目依据（引用题面词）；
- 不确定时返回空 + `confidence` 低，不硬猜；
- 同时输出 1–3 条教材式查询（概念名 + “定义/性质/教材”），不得给答案。

few-shot 示例来自 `questions.json` 的高中题（3–5 条），每次 prompt 固定；few-shot 使用的 topic/题目与 200 道评测题**按 topic 隔离**，避免同题泄漏。后续可换成检索式示例。

### 6.5 RAG 接入

在 `RAGPipeline.retrieve` 增加可选 `topic_codes: list[str] | None`：

- 向量/trgm/云路：join `chunk_topic_links`，按 `topic_codes` 过滤（与现有 `kp_codes` 取并集/交集，默认并集）。
- `_kp_tag_search`：匹配 `curriculum_topics.aliases/name`，通过 `chunk_topic_links` 取 chunks。
- 无 `topic_codes` 时行为完全不变（向后兼容）。

在 `guided_v4/knowledge.retrieve`：

1. **只读缓存，不每次重跑 tagger**：topic tag 在题目创建后后台计算一次（或首次知识动作前计算一次），写入 `problem_topic_tags` 与 `g4_problem.topics`；之后每个 move 直接复用。
   - tagger 预算：p95 ≤2s（mini 模型）；超过则回退“问题 + 名称/别名匹配”的查询扩展，标 `topic_tag=missing`，不阻塞引导。
   - 不在每个 move 调 LLM 做 topic tagging；否则 10–15 个动作会重复付费且拖慢。
2. 把 topics 写入 `KnowledgeContext`（新增字段）。
3. 查询集合：
   - 原题；
   - 每个 topic：`"{name} {aliases} 定义 性质 教材"`；
   - 若 `tag.queries` 有，追加最多 2 条。
4. 对每个 query 调 `rag.retrieve`（带 `topic_codes`，高置信时；低置信不带过滤）。
5. 知识层 RRF 融合 + 去重，最多 6 chunks；保留每个 chunk 的 `topic_code` 来源。
6. 覆盖度 = chunk 覆盖 + topic 覆盖 + KG 覆盖；低覆盖 → `degraded="low_coverage"`，不编造。

不在本轮引入 HyDE（会生成假教材段落，增加幻觉）；多 query 只来自 taxonomy 名称/描述，不自由发散。

### 6.6 回溯接入

- `build_backtrack` 增加 `topic_codes` 参数；优先用 tagger 结果作为 target。
- `_candidate_targets`：先加 tag topics；旧的 RAG/名称匹配作为 fallback。
- `_citations_for_kp`：支持 topic code：
  - 先查 `chunk_topic_links`；
  - 再回退现有 `chunks.kp_ids`（legacy KP）；
  - 都没有 → 该层无引用，按现有规则丢弃/降级。
- `prereq_paths`：优先 `curriculum_prerequisites`；没有则回退 `kp_prerequisites`。
- 层数 2–3；不足 3 个可教学节点 → `degraded="insufficient_nodes"`，保留有引用层。
- **当前教材 chunks 只有高中五册**：K-9 topic 只用于先修图完整性，不保证有教材引用；回溯路径优先选“有 chunk_topic_links 的 topic”，无引用的 K-9 层不生成讲解层（避免编造），并记录 `layer_without_chunk`。

### 6.7 前端 / UX

- 回溯卡显示 topic 名称 + 教材章节（如“7.3.1 离散型随机变量的均值”），不显示内部 UUID。
- `socratic_resume` 当前被渲染成原始 JSON 卡（截图）；修复 MessageBubble/历史 envelope 的分发，确保走 `SocraticResumeCard`。
- 低置信 tag 的文案：“我先按最接近的教材知识点查，可能不是唯一路径”，并给“再查一次/换知识点”。
- 不把 taxonomy ID 暴露给学生。

## 7. 评测与验收

### 7.1 数据集

- **题目→topic**：从 `questions.json` 取高中题 200 道（按 grade/章节分层；避免与 few-shot 重叠），gold = `topicId`。
- **概念→教材**：为每个 gold topic 取 `chunk_topic_links` 的 approved chunks 作为目标；人工抽检 30 个 topic。
- **真实题**：截图题 + 近 30 天 `tutor_sessions` 中带“教材里暂时没有可核对”的 20 道题；人工标注目标 topic/chunk。
- **不要**用 2014 浙江椭圆题作为唯一 gold；它只作为最终大题回归之一。

### 7.2 指标

| 层 | 指标 | 目标 |
|---|---|---|
| topic tagger | Recall@1 / @3 / @5, MRR | @3 ≥ 0.80；MRR ≥ 0.62 |
| 概念→教材 | chunk Recall@5, MRR | ≥ 0.85 / ≥ 0.65 |
| 端到端 | 回溯卡有 citation 的比例 | ≥ 0.80（20 道真实题） |
| 延迟 | topic tag p50/p95 | p95 ≤ 6s（后台可异步） |
| 回归 | 现有 v4/legacy 测试 | 全绿；无 301 KP/ mastery 回归 |

阈值是验收目标，不是已达成事实；首轮可先记录 baseline，再调。

**已跑离线 baseline（2026-11-27，200 道高中题，embedding=name+description+chapter）**：

- Recall@1 **0.550**，Recall@3 **0.795**，Recall@5 **0.875**，MRR **0.689**。
- 说明仅靠 embedding 已接近 R@3 目标；LLM 在 top20 候选中做选择/证据约束，目标是把 R@1 拉高、把 R@3 稳定到 ≥0.80。
- 该 baseline 不写库、不改产品，仅作为方案可行性证据。

### 7.3 Baselines / ablations

1. 现状：整题单 query。
2. A：概念词 query expansion（无 topic filter）。
3. B1：topic tag + filter。
4. B2：B1 + 多 query RRF。
5. B3：B2 + prereq 图扩展。
报告每层增益，避免“看起来更好”。

## 8. 迁移与上线

1. Alembic migration 新建 5 张表（不改现有表；可回滚 drop 新表）。
2. 离线导入 + 链接，生成 coverage report；低于阈值不打开 feature flag。
3. `KB_TOPIC_LINKING=1` 控制：
   - `knowledge.retrieve` 走新 tagger/multi-query；
   - 关闭时完全保持现行为。
4. 灰度：先学生端 `scope=student`、高中题；低置信回退旧路径。
5. 回滚：flag off；新表保留，不影响旧链路。

## 9. 失败与可观测性

新增 trace 字段：

- `topic_tag.status`（ok/low_confidence/empty/error）
- `topic_tag.topics`（code/confidence）
- `retrieval.queries`（脱敏后的 query 数）
- `chunk_topic_links.coverage`
- `degraded_reason`：`topic_link_low_confidence` / `topic_chunk_missing` / `rag_unavailable` / `low_coverage`

日志不打印完整题目/答案；引用只来自真实 chunk。

## 10. 风险与缓解

| 风险 | 缓解 |
|---|---|
| NC 许可/商业使用 | 用户确认非商业；保留 LICENSE/attribution；构建时检查 `license` 字段 |
| cn-math-taxonomy 是 AI 生成、未教师审核 | 只用其概念/先修结构；教材 citation 来自现有授权切片；低置信不硬推 |
| topic→chunk 链接噪声 | 精确 section 优先；embedding 只做候选；阈值 + 人工抽检；coverage report |
| LLM 题目→topic 误判 | 只允许候选 ID；confidence；多 query fallback；评测集 |
| 多 query 漂移 | 只扩概念名/别名，不做 HyDE；RRF + 去重；低覆盖降级 |
| 性能 | topic tag 缓存；embedding 预计算；检索并行；后台可异步 |
| 旧 301 KP 数据冲突 | 新表并行，不迁移/不删除；link 表保留 legacy 映射 |

## 11. 交给实现者的决定

- 具体 Alembic revision 名、模型文件位置（`app/models/curriculum.py`）。
- 导入脚本放 `services/api/scripts/`，原始 JSON 不进仓库；只提交 `taxonomy_version` 与转换后的 seed/链接产物（按仓库数据策略）。
- `topic_codes` 过滤默认并集还是交集：建议高置信 topic 用交集，低置信用并集；在实现时用评测决定。
- 阈值（0.45/0.5/0.85）先用上面初始值，评测后调。
- 是否把 `problem_topic_tags` 做成持久缓存表或只放 session plan：建议表（跨会话复用/评测）。

## 12. 验收清单

- [ ] 截图题：tagger 命中 `7.3.1 离散型随机变量的均值`；RAG top5 含该 chunk；回溯卡有 2–3 层和 citation；不再出现“教材里暂时没有可核对”。
- [ ] 20 道真实题：≥80% 回溯卡有 citation；低置信时诚实降级。
- [ ] 200 道高中题：topic Recall@3 ≥0.80；chunk Recall@5 ≥0.85。
- [ ] 现有 301 KP、mastery/error、RAG legacy 路径无回归。
- [ ] 新表 migration up/down 可执行；flag off 行为与现网一致。
- [ ] NC attribution 在文档/关于页可见；K12-KGraph 未进生产表。
- [ ] `socratic_resume` 不再渲染原始 JSON。

## 13. 参考

- cn-math-taxonomy: https://github.com/xiaoyang111222/cn-math-taxonomy（CC BY-NC 4.0）
- K12-KGraph: https://github.com/haolpku/K12-KGraph（数据 CC BY-NC-SA 4.0，代码 MIT）
- K12-KGraph paper: https://arxiv.org/html/2605.09635
- KGMR-QA（图谱优化+多路召回）: http://mlopt.scnu.edu.cn/a/20260922/760.html
- Automate Knowledge Concept Tagging on Math Questions with LLMs: https://arxiv.org/abs/2403.17281
- Knowledge Tagging System on Math Questions via LLMs with Flexible Demonstration Retriever: https://arxiv.org/abs/2406.13885
- Hybrid Retrieval-Augmented Generation on Serverless PostgreSQL（HyDE/Graph/RRF 对比）: https://zenodo.org/records/19394029
