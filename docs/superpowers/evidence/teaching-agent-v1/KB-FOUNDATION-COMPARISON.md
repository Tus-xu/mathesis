# 知识库 + 知识图谱地基对比（2026-11-30）

## 结论

之前不是“没有教材知识库”，而是我上一轮只查了当前 `math_arena` 库和旧验收报告，漏掉了仓库旁的完整教材切片数据集与旧版 `math_arena_t03` 验收基线。这是我的调查缺口，已在本轮补齐并比对。

## 三个基线的事实

| 数据源 | knowledge_points | knowledge_docs | chunks | curriculum_topics | curriculum_prerequisites | chunk_topic_links |
|---|---:|---:|---:|---:|---:|---:|
| 当前 `math_arena`（本轮开始时） | 4 | 1（一元二次讲义） | 1 | 0 | 0 | 0 |
| 旧验收 `math_arena_t03`（`KB-LINKING-ACCEPTANCE.md`） | 301（MATH-PEP） | — | 790 | 870 | 1459 | 667 approved（报告口径） |
| 本轮最终 `math_arena` | **305** | **6** | **793** | **883** | **1484** | **1136** |

## 教材切片来源

`引导式解题研究和实验/教材切片数据/README.md`：

- 人教 A 版 2019 五册
- 792 条真实授权教材切片
- 790 条 1024 维向量（2 条源向量缺失）
- 897 处图片引用全部命中本地图片
- 5 个批次：`20260726-A-bixi1-01`、`20260729-A-bixi2-01`、`20260729-A-xbixi1-01`、`20260729-A-xbixi2-01`、`20260729-A-xbixi3-01`

导入脚本：`services/api/scripts/import_textbook_slices.py`
（`--root 引导式解题研究和实验/教材切片数据/batches`）

## 知识图谱来源

`https://github.com/xiaoyang111222/cn-math-taxonomy.git`，commit `5789080b0ddacddb28dd3f9ff43683ffec9ab075`：

- 883 个 `cnm_*` 高中数学 topic
- 1484 条先修边
- `license=CC-BY-NC-4.0`
- manifest：`docs/superpowers/evidence/teaching-agent-v1/taxonomy_manifest.json`

## 本轮真实链路验证

- `RAGPipeline.retrieve("sin x=0 的解为什么是 kπ")` → `answerable=True`，4 条真实教材 chunk。
- `RAGPipeline.retrieve("三角函数的单调递减区间")` → `answerable=True`，4 条真实教材 chunk。
- `curriculum_prereq_paths("cnm_h067")` → 3 层：正弦函数图象与性质 → 用诱导公式求值 → 诱导公式，均有 `has_material=True`。
- `build_backtrack_plan(topic_codes=["cnm_h067"])` → `target=cnm_h067 正弦函数的单调区间`，3 层，每层带真实教材 citation。
- 真实浏览器 `taxonomy-card-check/results.json`：知识卡 `source=textbook`，3 层知识链，3 条教材 citation，`hasFigure=true`，`curriculum_topics` 命中「函数的定义域 / 正弦函数的图象与性质 / 正弦函数的单调区间」。

## 仍需补齐

- 489 条教材 chunk 尚未匹配 topic（4 条切片 `section` 为空，部分章节不在当前精选范围）。
- `curriculum_topic_links` 49 approved + 359 candidate；旧 `knowledge_points` 的 301 条已恢复，但仍有部分 topic 没有 approved legacy KP 映射。
- 教材图片已随数据集存在，但前端知识卡目前展示正文 citation 与动态图，图片级 evidence 尚未全部接入卡片。
