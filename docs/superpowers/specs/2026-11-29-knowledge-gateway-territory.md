# 知识库 / 知识图谱工具箱是否作为 Agent 的"必经地盘"——分析

- 日期：2026-11-29
- 关联：`app/skills/socratic_solver/guided_v4/knowledge.py`、`app/services/kp_graph.py`、`app/kernel/rag.py`

## 1. 现状：有"最好的工具箱"，但它不是唯一入口

- 最完整的知识取证实现是 `guided_v4.knowledge`：RAG 多 query 扩展、RRF 融合、覆盖度、degraded、引用只来自真实切片、图谱前置链。
- 但它住在 `socratic_solver/` 技能目录下，身份像"引导解题的私产"。
- 全仓仍有 **15+ 处直接调 `rag.retrieve`**：
  - `skills/qa_rag/main.py:192`
  - `skills/smart_quiz/main.py:1598`
  - `skills/socratic_solver/main.py:5566,8246`
  - `skills/socratic_solver/backtrack.py:275,414`
  - `gateway/kb_router.py:422`、`gateway/tools_router.py:96`
  - `domains/classroom/{openmaic_adapter,rag_orchestrator}.py`
  - `butler/workflow_tools.py:373`、`services/kp_content.py:59`
- 图谱侧相对好一些：`kp_graph` 已是服务层，但 `growth_router`、`learning_profile`、`curriculum_topics`、`socratic/backtrack` 各自直连。

**风险**：ACL/引用/降级/覆盖度口径分散；新增 Agent 能力很容易再写一条直连；两用户隔离修一处、漏一处。

## 2. 结论：应该成为"地盘"，但要精确定义

### 2.1 「是」的部分：知识能力的**唯一入口**
凡是要"查教材/查资料/查图谱/要引用证据"的动作，必须经过统一 **Knowledge Access Layer（KAL）**，禁止旁路直连 RAG/KG。理由：
- ACL（owner/uploader/allowlist）与两用户隔离只能有一个实现点；
- 引用（chunk_id→出处）与 degraded/coverage 语义只能有一个口径；
- 未来换 Embedding/Rerank/GraphRAG 只改一处；
- 可观测性（trace、命中率、p95）统一。

### 2.2 「不是」的部分：不是"每轮必须调用"
把"必经之路"理解成"每轮强制检索"是错的：
- 无关闲聊/纯计算/引导追问也检索 → 延迟 + 噪声 + 反而不如模型直答；
- 正确语义是 **on-demand tool**：模型判断需要证据时才走 KAL；一旦需要，就必须走 KAL，不能直连。

一句话：**能力入口唯一，调用按需。**

## 3. 目标形态

```
app/knowledge/                    # 平台地盘（不属于任何技能）
  gateway.py                      # KnowledgeGateway.retrieve / prerequisites
  contracts.py                    # EvidenceBundle / EvidenceRef / PrereqGraph / Degraded
  rag_adapter.py                  # 唯一允许 import app.kernel.rag 的适配器
  graph_adapter.py                # 唯一允许 import app.services.kp_graph 的适配器
  policy.py                       # ACL / allowlist / 引用规则
```
- `guided_v4.knowledge` 先作为实现被 KAL 调用；稳定后整体迁入 `app/knowledge/`，`guided_v4` 只留薄适配。
- Agent 的 `knowledge.retrieve` / `knowledge.prerequisites` 只依赖 `KnowledgeGateway`。
- 其他技能（qa_rag/smart_quiz/socratic/backtrack/butler/classroom/kb_router）逐步改为调 KAL，严禁新增直连。

## 4. 落地顺序（低风险）

1. **建 facade**：`KnowledgeGateway` 包装现有 `guided_v4.retrieve` + `kp_graph`，先让 `app/agent` 使用（已完成 80%：Agent 工具已走 guided_v4/kp_graph）。
2. **锁边界**：架构测试禁止 `app/agent/**` 直接 import `app.kernel.rag` / `app.services.kp_graph`；禁止新增 `rag.retrieve(` 直连（allowlist 现有清单）。
3. **迁移存量**：按"学生对话相关优先"顺序迁移 qa_rag → socratic/backtrack → smart_quiz → butler/classroom/kb_router；每处加行为回归（同 query 的命中/引用/degraded 不变）。
4. **迁包**：`guided_v4.knowledge` → `app/knowledge`，保留旧路径 re-export 一个版本。
5. **收口指标**：citation 准确率、coverage、degraded 率、p95、两用户隔离回归。

## 5. 风险

- `guided_v4.knowledge` 带 socratic 特定行为（topic 扩展、2s tagger、RRF）；泛化时不能改变引导链路的既有口径 → 先包一层、再迁移，保留原测试。
- 若强制所有技能改 KAL 过大，先做"新代码必须走、旧代码逐步迁"，避免大爆炸。
- KAL 不是新服务/新部署，只是 `app/knowledge` 逻辑包；不违反"禁止平行内核"。

## 6. 最终建议

- **是**：把 KB/KG 能力做成平台唯一知识入口（地盘）。
- **不是**：不是每轮强制调用；按需、但不可旁路。
- 先落 `KnowledgeGateway` facade + 边界测试 + 迁移清单；这一步与旧编排层清退相互独立，可并行。
