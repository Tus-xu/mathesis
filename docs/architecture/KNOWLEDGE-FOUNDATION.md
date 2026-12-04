# 知识库 + 知识图谱统一底层地基

> 状态：**共享基础设施（Foundation）**，不是 demo，也不是某一端私有模块。
>
> 所有 AI Agent / 三端开发者：在新增与教材、知识点、先修关系、引用、检索、补课、
> 学情归因相关的功能前，先读本文件与 [`foundation/knowledge/README.md`](../../foundation/knowledge/README.md)。

## 1. 一句话结论

Mathesis 的知识库（教材文本切片）与知识图谱（内部知识点树 + 外部课标 DAG）位于**同一个 PostgreSQL / pgvector 数据库**，通过显式桥接表连接，并由同一组服务对外提供检索与回溯能力。后续学生端、教师端、科研端和所有 Agent 都应接入这套地基，不得另建平行知识库或平行图谱。

## 2. 物理结构

```text
PostgreSQL: math_arena（学生端 / 通用 API，1024 维）
├── 知识库层（文本）
│   ├── knowledge_docs        教材文档（6）
│   └── chunks                教材切片 + 1024 维 pgvector（793）
│
├── 知识图谱层（概念）
│   ├── knowledge_points      内部 MATH-PEP 知识点树（305）
│   ├── kp_prerequisites      内部先修边（13）
│   ├── curriculum_topics     外部 cn-math-taxonomy 概念（883）
│   └── curriculum_prerequisites  外部先修 DAG（1484）
│
├── 真题题库层（学生练习 / 举一反三；只读，不写知识图谱）
│   └── question_bank         真实高考题 + 官方答案 + 解析 + 图片（980；901 student 中 532 已回填 kp_codes）
│
└── 桥接层（把文本和概念连起来）
    ├── chunks.kp_ids             切片 → 内部知识点（UUID 数组）
    ├── curriculum_topic_links    内部知识点 ↔ 外部课标概念（408；49 approved + 359 candidate）
    └── chunk_topic_links         教材切片 ↔ 外部课标概念（1136 approved）
```

教师端 `services/teacher-platform` 使用独立的 **768 维**教材索引；学生端 / 通用 API 使用 **1024 维**索引。**两者禁止交叉写索引**；教师端如需使用本统一地基，必须通过同步/适配层，不能直接写 `chunks`。

## 3. 对外服务（唯一推荐入口）

| 能力 | 服务 / 函数 | 说明 |
|---|---|---|
| 教材文本 RAG | [`RAGPipeline.retrieve()`](../../services/api/app/kernel/rag.py) | 支持 `kp_codes`（内部知识点）与 `topic_codes`（外部课标）元数据过滤；返回真实 chunk + citation |
| 内部知识点先修 | `app.services.kp_graph` | 读 `knowledge_points` / `kp_prerequisites`，只消费 approved 边 |
| 外部课标先修 | [`curriculum_prereq_paths()`](../../services/api/app/services/curriculum_topics.py) | 只消费 `curriculum_prerequisites.status='approved'`；只有 `chunk_topic_links approved` 的节点才算可教学 |
| 题目 → 课标概念 | [`tag_problem()`](../../services/api/app/services/curriculum_topic_linker.py) | embedding + alias 候选 + LLM 选择，写 `problem_topic_tags` |
| 知识链 / 知识卡 | [`build_backtrack()`](../../services/api/app/skills/socratic_solver/guided_v4/knowledge.py) / [`build_backtrack_plan()`](../../services/api/app/skills/socratic_solver/backtrack.py) | 组合图谱路径与真实教材 citation；无命中必须诚实降级，不伪造引用 |
| 真题变式 / 练习 | `journey_practice_router._find_real_exam_variant()` | 先检索 `question_bank`（`scope=student`，官方答案），未命中才生成式变式；判分只认官方答案 |

## 4. 当前已验收事实（2026-11-30）

| 项 | 数量 / 结果 |
|---|---:|
| `knowledge_docs` | 6 |
| `chunks` | 793（5 册人教 A 版 2019 教材切片 + 1 条旧讲义） |
| 带 1024 维向量 | 790 条（2 条源向量缺失，入库时标注，不伪造） |
| `knowledge_points` | 305（301 条 MATH-PEP + 原有 4 条） |
| `kp_prerequisites` | 13 |
| `curriculum_topics` | 883（`cnm_*` 高中数学） |
| `curriculum_prerequisites` | 1484 |
| `chunk_topic_links` | 1136 approved |
| `curriculum_topic_links` | 408（49 approved + 359 candidate） |
| RAG 实测 | `RAGPipeline.retrieve("sin x=0 的解为什么是 kπ")` → `answerable=True`，4 条真实教材 chunk |
| 图谱实测 | `curriculum_prereq_paths("cnm_h067")` → 3 层，全部 `has_material=True` |
| 知识卡实测 | `source=textbook`、3 层知识链、3 条真实 citation、动态图、课标 chips、`consoleErrors=0` |
| `question_bank` | 980（901 student + 79 pending_qa；选择 589 / 填空 164 / 解答 227；带图 79） |
| 题库 `kp_codes` 回填 | 532 / 901（`keyword_backfill_v1`，章节级粗标；369 未命中）；`practice/kp-catalog` 36 个有题章节 |
| 真题变式实测 | 2024 全国甲卷真实选择题 + 官方答案 C；错答判分并写入错题本 |
| 练题真题实测 | 「双曲线及其标准方程」special `count=5` → 5 真题 / 0 AI（2015新课标Ⅱ、2023全国甲卷理…） |

证据：`docs/superpowers/evidence/teaching-agent-v1/KB-FOUNDATION-COMPARISON.md`、`taxonomy-card-check/results.json`、`ACCEPTANCE.md`、`foundation/question_bank/README.md`。

## 5. 来源与许可证

- **外部课标图谱**：`https://github.com/xiaoyang111222/cn-math-taxonomy`，commit `5789080b0ddacddb28dd3f9ff43683ffec9ab075`，license **CC-BY-NC-4.0**。必须保留来源、许可证与 attribution；不得删除 NOTICE。
- **教材切片**：人教 A 版 2019 五册，792 条**授权**教材切片；只允许使用授权切片。禁止用原 PDF / `TextbookPage` 冒充 V2 教材事实源；禁止提交未授权的教师用书（数据集 `mirror/quarantine` 已隔离）。
- **高考真题题库**：GAOKAO-Bench / GAOKAO-Bench-Updates / GAOKAO-MM，均 Apache-2.0（Updates 随上游）。仅非商业教学研究使用；原始数据集不进入 Git，来源、commit 与导入命令见 [`foundation/question_bank/README.md`](../../foundation/question_bank/README.md)。
- 远程可复现快照见 [`foundation/knowledge/`](../../foundation/knowledge/)；原始镜像、图片、PDF 不进入 Git。

## 6. 恢复方式

```powershell
cd services/api
# 只校验快照计数，不写库
.venv/Scripts/python.exe scripts/restore_knowledge_foundation.py --verify-only
# 写入当前 math_arena（幂等；新环境先执行 alembic upgrade head）
.venv/Scripts/python.exe scripts/restore_knowledge_foundation.py --apply
# 题库单独从上游拉取并导入（幂等；不进快照）
.venv/Scripts/python.exe scripts/fetch_gaokao_datasets.py
.venv/Scripts/python.exe scripts/import_gaokao_bench.py
.venv/Scripts/python.exe scripts/import_gaokao_multichoice.py
.venv/Scripts/python.exe scripts/import_gaokao_mm.py
```

## 7. 所有 Agent 必须遵守的硬规则

1. **先找现有能力，再写代码**：目标能力 → 搜索本文件列出的表/服务 → 有则 KEEP / ADAPT；没有才允许扩展。
2. **禁止新建平行知识库 / 平行图谱 / 第二套 RAG**：不得创建 `NewKnowledgeBase`、`ResearchRAGServiceV2`、`TeacherPrepEngineV3` 之类替代实现。
3. **教材事实只来自真实切片**：无真实命中时必须标注「AI 概念解释（未匹配教材出处）」或降级，不得编造页码、引文、chunk_id。
4. **维度隔离**：学生/通用 = 1024，教师 = 768；禁止交叉写索引。
5. **桥接优先**：新增知识点/课标能力必须通过 `chunk_topic_links` / `curriculum_topic_links` / `chunks.kp_ids` 接入，不得绕过桥接直接拼字符串。
6. **交付必须有真实证据**：检索结果、citation、图谱路径、测试至少各一项；只有 UI 卡片 / mock 不算接入。
7. **远程同步**：地基数据只从 `foundation/knowledge/` 快照恢复，不手工复制生产表；不得把 `.env`、密钥、220MB 原始镜像、教师用书、原 PDF 提交进仓库。
