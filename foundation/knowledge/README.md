# Mathesis Knowledge Foundation（知识库 + 知识图谱快照）

> 这是全平台共享的知识库 + 知识图谱**可复现快照**，不是 demo 数据。
>
> 架构说明先读：[`docs/architecture/KNOWLEDGE-FOUNDATION.md`](../../docs/architecture/KNOWLEDGE-FOUNDATION.md)。
> 所有 AI Agent / 三端开发者：新增知识、教材、图谱、引用相关功能前必须读本文件。

## 1. 快照内容

`snapshot/` 是 `math_arena` 数据库中以下表的精确数据（gzip JSONL，一行一对象）：

| 文件 | 表 | 行数 | 说明 |
|---|---|---:|---|
| `snapshot/knowledge_docs.jsonl.gz` | `knowledge_docs` | 6 | 5 册人教 A 版 2019 + 1 条旧讲义 |
| `snapshot/chunks.jsonl.gz` | `chunks` | 793 | 教材切片正文 + 1024 维 pgvector + 知识点 UUID |
| `snapshot/knowledge_points.jsonl.gz` | `knowledge_points` | 305 | 内部 MATH-PEP 知识点树 |
| `snapshot/kp_prerequisites.jsonl.gz` | `kp_prerequisites` | 13 | 内部先修边 |
| `snapshot/curriculum_topics.jsonl.gz` | `curriculum_topics` | 883 | 外部 `cn-math-taxonomy` 高中数学概念 + 1024 维向量 |
| `snapshot/curriculum_prerequisites.jsonl.gz` | `curriculum_prerequisites` | 1484 | 外部课标先修 DAG |
| `snapshot/chunk_topic_links.jsonl.gz` | `chunk_topic_links` | 1136 | 教材切片 ↔ 课标概念（approved） |
| `snapshot/curriculum_topic_links.jsonl.gz` | `curriculum_topic_links` | 408 | 内部知识点 ↔ 课标概念（49 approved + 359 candidate） |

`provenance/` 保留来源与许可证材料：

- `provenance/taxonomy/`：`cn-math-taxonomy` commit `5789080b0ddacddb28dd3f9ff43683ffec9ab075` 的 `topics.json.gz` / `dependencies.json.gz`、LICENSE、CITATION。
- `provenance/textbook/`：教材数据集 README、INDEX、CHECKSUMS、`kp_whitelist.csv`、`knowledge_docs.csv`、`sections.csv`、`all_slices.jsonl.gz`（792 条正文 + 1024 维向量源数据）。
- 原始 `mirror/`（27 批 / 11432 图）、所有教材图片、PDF、教师用书**不进入 Git**。

## 2. 恢复

先确保 PostgreSQL（pgvector）和 Alembic schema 已就绪：

```powershell
cd services/api
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe scripts/restore_knowledge_foundation.py --verify-only
.venv/Scripts/python.exe scripts/restore_knowledge_foundation.py --apply
```

- `--apply` 使用 `ON CONFLICT DO NOTHING` 幂等写入；不会删除已有用户数据。
- 建议在全新数据库/空库执行；重复执行不会重复插入。
- 恢复后应看到 `knowledge_docs=6`、`chunks=793`、`knowledge_points=305`、`curriculum_topics=883`、`curriculum_prerequisites=1484`、`chunk_topic_links=1136`、`curriculum_topic_links=408`。

## 3. 数据来源与许可证

- **外部课标图谱**：`cn-math-taxonomy`（`https://github.com/xiaoyang111222/cn-math-taxonomy`），license **CC-BY-NC-4.0**；必须保留 `provenance/taxonomy/LICENSE` 与 attribution。
- **教材切片**：人教 A 版 2019 五册，792 条真实授权切片；仅限授权范围使用。禁止用原 PDF / `TextbookPage` 作为 V2 教材事实源；禁止提交未授权教师用书（`mirror/quarantine`）。
- 详细数据说明见 `provenance/textbook/DATASET-README.md`。

## 4. 给后续 Agent 的接入规则

1. 不要复制本目录里的内容到新表或新服务；直接使用 `docs/architecture/KNOWLEDGE-FOUNDATION.md` 列出的现有服务。
2. 不要新建平行知识库/图谱/RAG；先做 Duplicate Capability Check，KEEP > ADAPT > REPLACE > REMOVE。
3. 学生端/通用 API 1024 维；教师端 768 维；禁止交叉写索引。
4. 任何“已接入”交付必须提供真实检索结果、citation、图谱路径与测试；mock/UI-only 不算。
