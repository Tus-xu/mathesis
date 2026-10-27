# kb 覆盖率抽样实测（V4 B14 前置基线 / DESIGN §12.1）

> 实测时间：2026-10-27 02:45-02:50（本工作流施工期实测，非上游材料转述）
> 实测环境：开发库 `math_arena`（`postgresql+asyncpg://postgres:postgres@localhost:54329/math_arena`，docker 就绪）；
> 检索链：`app.services.kp_content.get_kp_teaching_content` → `RAGPipeline.retrieve`
> （kernel/rag.py 同一管线；scope=student；gate=KB_SCORE_GATE 0.35）。
> 执行方式：`uv run --no-sync python`（services/api 目录）内联脚本直调，命令与输出见下。

## 1. 库存事实（SQL 实测）

```sql
SELECT d.title, d.source_type, c.chunk_index, c.kp_ids, c.meta
FROM knowledge_docs d LEFT JOIN chunks c ON c.doc_id = d.id;
```

| title | source_type | chunk_index | kp_ids | meta.scope / book_name |
|---|---|---|---|---|
| 2024新高考I卷_导数真题选编.md | textbook | 0 | `[]`（空） | 无 |
| 三角函数恒等变换_错题整理.md | textbook | 0 | `[]`（空） | 无 |
| 导数与函数单调性_课堂笔记.md | textbook | 0 | `[]`（空） | 无 |
| 空间几何体外接球模型.md | textbook | 0 | `[]`（空） | 无 |

- `knowledge_docs`=4、`chunks`=4 —— 与第三轮清零收尾交代的「语料基线漂移 30→4 docs」一致；
- **全部 chunk 的 `kp_ids` 为空数组**、`meta` 无 `scope`/`book_name` 键 → kp 标签召回路与
  kp_codes 定向过滤结构性无召回（`rag.recall kp_count=0`）；
- 知识点表种子编码（MATH-SIM-FACTOR / MATH-SIM-QE-001 等）与 chunk 的 kp_ids 无交集。

## 2. 定向抽样（kp_codes 过滤，V4 内容链主路径）

样本 4 个（2 个种子 kp × 2 查询），命令：`get_kp_teaching_content(db, kp_codes=[kp], query=q)`：

| kp_code | query | degraded | why | n_chunks |
|---|---|---|---|---|
| MATH-SIM-FACTOR | 因式分解 十字相乘 | true | kb_no_hit | 0 |
| MATH-SIM-FACTOR | 因式分解 定义 方法 | true | kb_no_hit | 0 |
| MATH-SIM-QE-001 | 一元二次方程 求根公式 | true | kb_no_hit | 0 |
| MATH-SIM-QE-001 | 二次方程 判别式 | true | kb_no_hit | 0 |

**kp_codes 定向命中率：0/4**（日志证据：`rag.meta_filter kp_count=1` → `rag.recall ... kp_count=0`）。

## 3. 主题级对照（无 kp_codes 过滤）

| query | degraded | why | n_chunks | 命中出处 |
|---|---|---|---|---|
| 导数 单调性 | **false** | null | 3 | 《导数与函数单调性_课堂笔记.md》（quote 含「f'(x)>0 → 单调递增 / 极值点 f'(x)=0 且两侧变号」——即截图中「导数符号判断」前置缺口对应的真实教材内容）；《2024新高考I卷_导数真题选编.md》 |
| 因式分解 | true | kb_no_hit | 0 | 向量路召回 4 但 reranker 降级 → 拒答闸门拦截（`rag.refused gate_score=0.4039 used_reranker=False`） |

**主题级命中率：1/2**（导数符号判断场景可达真实内容；因式分解场景相关度不过闸）。

## 4. 结论与施工处置（如实声明）

1. **当前语料下 kp 定向覆盖率为 0**——V4 内容链（T12 teach 卡 / L2 概念卡）在现库将
   走降级路径：`degraded=true`（why=kb_no_hit）→ LLM 兜底讲解 + 卡面琥珀色降级标签，
   **绝不静默编造出处**（`tests/test_sgv4_content.py` 三降级场景锁定该契约）。
2. 主环（无 kp_codes 的主题检索）对「导数符号判断」这一用户裁决点场景**可命中国产
   真实内容**（本文件 §3 表）——grounded 链路本身有效，覆盖缺口在语料基线（4 docs、
   kp_ids 全空、scope 未标注），属**环境数据操作**（语料重导入 + 导入管线补 kp_ids/scope
   标注），留给用户，非本轮代码任务（DESIGN §6.3 表最后一行同口径）。
3. test_sgv4_content.py 的集成测试以此为前提：**kb 断言全部基于 mock 检索 + 降级真实
   路径**，不假设 kp 定向命中（防假绿）；语料修复后只需重跑本抽样更新本文件。
