# 课标知识链接 · 教材回溯验收报告（kb-problem-linking）

日期：2026-11-27（本地运行）
分支：`feat/kb-problem-linking`，验收时代码 HEAD `d75794d`（本任务只新增 e2e / 证据，不改产品代码）
状态：**PARTIAL（核心链路真实可用；两处 controller 预期未满足，见 §7）**

> 本报告是 Task 11 的端到端验收证据。所有 UI 证据来自真实浏览器 + 真实 `/api/agent/chat` +
> 真实 PostgreSQL，无答案注入、无离线教学脚本。DB 只用于后台标注落盘与覆盖率的后置只读检查。

## 1. 现场与环境

| 项 | 值 |
|---|---|
| API | `http://127.0.0.1:8000`（`GUIDED_ENGINE_V4=1`、`CURRICULUM_TOPIC_LINKING=1`） |
| 前端 | `http://127.0.0.1:5176`（Vite 代理 `/api` → 8000） |
| 数据库 | PostgreSQL `localhost:54329/math_arena_t03` |
| Alembic | `curriculum_001_topic_layer (head)`；`alembic upgrade head` 为 no-op（已在 head） |
| Embedding | aliyun `xop3qwen8bembedding`，1024 维（env 与 `system_configs` 一致） |
| 账号 | 学生 `13800001001`（`13800001010` 的 demo SMS 返回 400/429，按预案回退） |
| 课标数据 | `cn-math-taxonomy`（CC BY-NC 4.0），只从 `%TEMP%/taxonomy_data/` 读取，未提交进仓库 |

## 2. 迁移 / 导入 / 链接

### 2.1 迁移

```text
$ DATABASE_URL=...math_arena_t03 .venv/Scripts/alembic.exe upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
```

无新增迁移；`current == heads == curriculum_001_topic_layer`。

### 2.2 导入（含真实 embedding，28.3s）

```text
$ .venv/Scripts/python.exe scripts/import_curriculum_taxonomy.py \
    --topics %TEMP%/taxonomy_data/topics.json \
    --dependencies %TEMP%/taxonomy_data/dependencies.json \
    --version cn-math-taxonomy-2026-11-27
{"topics": 870, "edges": 1459, "skipped": 3351, "version": "cn-math-taxonomy-2026-11-27", "license": "CC-BY-NC-4.0"}
```

- 870 个 `cnm_` 数学 topic（3351 个语文/英语/物理等非数学节点跳过），1459 条先修边。
- embedding 分批 32 条调用 aliyun，`vector_dim=1024`；未使用 `--no-embed`。
- 先修 DAG 校验通过（导入前按文件内边 + 库内已有边做三色 DFS）。

### 2.3 chunk / topic 链接（4.6s，stored-vector 模式）

```text
$ .venv/Scripts/python.exe scripts/link_curriculum_chunks.py \
    --report %TEMP%/taxonomy_data/coverage.json
{"topics": {"linked": 42, "candidates": 371},
 "chunks": {"linked": 321, "unmatched": 469},
 "coverage": {"chunks_total": 790, "chunks_linked": 321,
              "topics_total": 870, "topics_with_chunk": 250}}
```

链接模式：`chunks.embedding` 已全量存在（790/790），因此**没有外呼 embedding**；
chunk→topic 走“册+章精确 → legacy kp_code → 已存向量 top1”三条路径。

| 指标 | 实际 |
|---|---|
| approved chunk→topic 链接 | 661（section_match 455 / legacy_kp 8 / embedding 198） |
| candidate chunk→topic | 469 |
| 有教材 chunk 的 topic | 250 / 870 |
| **高中数学 topic（grade 10–14）有 chunk** | **250 / 271（92.3%）** |
| 有 approved chunk 的教材 chunk | 321 / 790 |

**与预期差异**：plan 预期 ≥261/271；实际 250/271，少 11 个。原因是现有 790 条教材
chunk 语料缺少这些高中章节的切片：必修一 1.2/1.3/2.3、必修二 9.3/10.2、选必一 3.3、
选必二 4.1/4.4/5.3、选必三 6.1/7.2/7.5，另有数学建模/探究栏目。缺失章节下的 21 个
高中 topic 无 approved chunk 链接（清单见 §7.2）。这不是链接器逻辑错误，而是教材
切片覆盖上限。

目标概念 `cnm_h252`（离散型随机变量的均值）本身有 2 条 approved 链接：

| chunk_id | confidence | method |
|---|---|---|
| `302425e6-6bc4-4c7d-b7b4-7f9e8e319ab4` | 0.9 | section_match |
| `a6984fed-3988-41a5-b64b-0436a7aa9483` | 0.9 | section_match |

但 `cnm_h252` 的两个先修节点 `cnm_h250`（分布列，选必三 7.2）与 `cnm_211`（平均数）
都没有 approved chunk，故 `curriculum_prereq_paths(cnm_h252)` 返回空——目标本身可引用，
但没有可教学的先修链（见 §7.1）。

## 3. 题目 → topic 评测（真实 LLM + 真实 DB）

```text
$ DATABASE_URL=...math_arena_t03 .venv/Scripts/python.exe scripts/eval_curriculum_linking.py \
    --questions %TEMP%/taxonomy_data/questions.json \
    --topics %TEMP%/taxonomy_data/topics.json \
    --limit 200 \
    --out docs/superpowers/evidence/guided-v4/kb-linking/topic-eval.json
```

结果（exit 0，7 分钟内完成）：

```json
{
  "taxonomy_version": "cn-math-taxonomy-2026-11-27",
  "n": 200,
  "recall@1": 0.555,
  "recall@3": 0.71,
  "recall@5": 0.71,
  "mrr": 0.6283,
  "latency_ms": 2063.27
}
```

stderr 诊断（原样记录，未修饰）：

```text
warning: 33/200 samples had no usable candidates
(status_counts={"ok": 199, "error": 1}, empty_ranked=33);
0.0 may reflect missing taxonomy, provider failure or empty recall, not a genuine tagger miss
```

- 200 个高中数学 gold 题（题目来自上游 `taxonomy_questions.json`，`topicId` 为 gold）。
- recall@1 = 55.5%，recall@3/5 = 71.0%，MRR = 0.6283，平均 2.06s/题。
- 33/200 样本 ranked 为空（其中 1 个 `status=error`），按 0 计入；因此低分不全是真实
  tagger miss，也可能是候选召回为空或 provider 失败。recall@5 == recall@3 说明命中都
  落在前 3 名。
- 评测共用一个 DB session，`finally` 无条件 `rollback()`；除 `topic-eval.json` 外零持久化。

## 4. 端到端 UI 证据（真实浏览器）

脚本：`frontend/e2e/guided-v4-kb-backtrack.mjs`
命令：

```bash
cd frontend
PHONE=13800001010 OUTDIR=../docs/superpowers/evidence/guided-v4/kb-linking \
  node e2e/guided-v4-kb-backtrack.mjs
```

（`13800001010` 无 demo SMS，自动回退 `13800001001`；`ok=true`，exit 0。）

### 4.1 会话事实

| 项 | 值 |
|---|---|
| conversation_id | `92423c1a-b190-46bc-aa6e-07fab1be7c29` |
| tutor_session_id | `ba48d85b-3434-44e2-b756-5bb4bc3d2d04` |
| 题目 | 袋中 3 红 2 白，有放回取 3 次，求 X 的分布列与 E(X) |
| 后台求解就绪 | 4.0s（`data-wait-ready=1`） |
| 后台标注 topics | `cnm_h250`（分布列，0.95）、`cnm_h255`（二项分布，0.95）、`cnm_h256`（二项分布的均值与方差，0.9） |
| `target_topic_present`（`cnm_h252`） | **false**（见 §7.1） |

标注在求解 commit 后由独立 session 写回 `plan->'g4_problem'->'topics'`；E2E 先等标注
落盘再点“继续引导”，避免继续回合的整状态持久化覆盖 topics（该竞态见 §7.5）。

> 说明：E2E 的 `ok=true` **不把** controller 指定的 `cnm_h252` 断言计入通过；该断言
> 在 `assertions.target_topic_present=false` 中单独记录，并在 `run.log` 的
> `assertion_failures` 里保留。本报告不据此宣称该预期通过。

会话消息卡统计（DB `messages.envelope`）：

| card_type | 数量 |
|---|---|
| `socratic_start` | 1 |
| `socratic_interaction` | 2（读题交互，E2E 按产品出口处理） |
| `socratic_wait` | 1 |
| `socratic_step_choice` | 1 |
| `socratic_backtrack` | 2 |
| `socratic_resume` | 3 |
| `socratic_qa` | 1 |

### 4.2 非首选项 → 确定性回溯

- 引导首卡出现 3 个方向选项，E2E **故意选非第一项 B**（真实作答，不注入文本）：
  “先把三次取球的所有可能结果列成树状图，再一个个数红球次数”。
- 判错 → 后端确定性 `_emit_backtrack(reason="wrong_choice")`：
  - `[data-soc-backtrack]` 出现；目标 `cnm_h250`（分布列）。
  - **3 层**：认识离散型随机变量 → 写出样本点与样本空间 → 用集合整理 X 的取值。
  - **1 条教材引用**：`人教A版2019·选择性必修第三册·探究`
    （chunk `70354162-ccb7-4de5-8024-1fda9e246e78`）。
  - 同一回合随后出现 `[data-soc-resume]`（第(1)问·理解与建模）。
- 该回溯走的是课标层：`curriculum_prereq_paths(cnm_h250)` → `cnm_h249` → `cnm_h134`，
  引用只来自 `chunk_topic_links(status=approved)`，不是 legacy `knowledge_points`。

### 4.3 引导中插问 → QA + resume

- E2E 发送 controller 指定问句 `这一步为什么要这样算？`。
- 真实意图分类为 `question`（非 `knowledge_gap`）：返回 `socratic_qa`（1 张）+
  `socratic_resume`（1 张），**没有**新增回溯卡。
- 检索 trace：`topic_status=ok topics=3 kg_edges=3 coverage=1.0`，多 query + topic filter
  真实生效。

### 4.4 知识点问句 → 回溯 + resume

- 因固定问句未产生回溯，E2E 通过真实 UI 追加知识点问句
  `离散型随机变量的均值是怎么算的？`（含“怎么”，命中 knowledge_gap 分支）。
- 结果：`socratic_backtrack`（1 张，3 层，2 条引用）+ `socratic_resume`（1 张）。
  - 层：先写样本空间 → 变量对应样本点 → 取值汇成集合。
  - 引用：《人教A版2019·必修第二册·10.1.1 有限样本空间与随机事件》、
    《人教A版2019·必修第二册·思考》。
  - 真实耗时 151.8s（provider + 回溯构建），不是假进度。

### 4.5 历史刷新回归（Task 9）

- 刷新 `/dialog/92423c1a-...` 重开会话后：
  - `[data-soc-backtrack]` = 2，`[data-soc-resume]` = 3；
  - `.generic-card` = 0；无 `socratic_resume` / 原始 JSON 落入 GenericCard；
  - 回溯卡显示“展开看看 / 回到这道题”，恢复卡显示“回到刚才的目标”。
- 说明 Task 9 的 `socratic_resume` 历史渲染修复在真实历史路径成立。

### 4.6 截图

| 文件 | 内容 |
|---|---|
| `01-after-send-reading.png` | 发送题目后的读题/等待 |
| `02-wait-ready.png` | 后台求解就绪 |
| `03-first-guidance.png` | 继续后的首卡 |
| `04-non-first-choice.png` | 非首选项作答后 |
| `05-backtrack-open.png` | 非首选项回溯弹层（3 层 + 引用） |
| `06-mid-question.png` | 固定问句后的 QA + resume |
| `06b-mid-followup.png` | 知识点问句后 |
| `06b-followup-backtrack-open.png` | 知识点问句回溯弹层（3 层 + 2 引用） |
| `07-cards.png` | 第一屏卡片汇总 |
| `08-history-reload.png` | 刷新重开后的历史卡片 |

`result.json` / `run.log` 记录 `topic_codes`、`backtrack_layers`、`citations`、
`resume_raw_json=false`、phone、base、timestamps、assertions 与 console/network 错误。

## 5. 回归测试

| 套件 | 命令 | 结果 |
|---|---|---|
| 后端 curriculum + guided_v4 + resolver + legacy | `services/api/.venv/Scripts/python.exe -m pytest services/api/tests/test_curriculum_*.py services/api/tests/test_guided_v4_*.py services/api/tests/test_problem_resolver.py services/api/tests/test_socratic_solver.py services/api/tests/test_socratic_v2.py -q` | **361 passed**（25.06s） |
| 前端定向单测 | `pnpm --dir=frontend exec vitest run test/guided-v4-resume-render.test.ts test/guided-v4-cards.test.ts test/chatCardContract.test.ts` | **53 passed / 3 files** |
| 前端类型 | `pnpm --dir=frontend run typecheck` | **PASS**（无输出） |

（`pnpm --dir frontend ...` 在本机 pnpm 9.0.0 被解析为子命令失败；等价的
`pnpm --dir=frontend ...` 执行成功。）

## 6. 证据索引

目录：`docs/superpowers/evidence/guided-v4/kb-linking/`

- `result.json`：E2E 全量结果（topics、backtrack layers、citations、history reload、assertions）
- `run.log`：会话 id、topic_codes、失败断言、console/network 错误
- `topic-eval.json`：题目→topic 评测指标
- 10 张截图见 §4.6
- 导入/链接覆盖率：`%TEMP%/taxonomy_data/coverage.json`（外部临时目录，不提交）

## 7. 已知 caveat 与偏差

### 7.1 `cnm_h252` 未被标注（controller 预期未满足）

controller 预期 `g4_problem.topics` 含 `cnm_h252`（离散型随机变量的均值）。实际标注为
`cnm_h250`（分布列）、`cnm_h255`（二项分布）、`cnm_h256`（二项分布的均值与方差）。
离线对同一题面连续探测 6 次，tagger 稳定返回 h250/h255/h256，未出现 h252；h252 在
embedding 候选里排第 10（共 20 个候选），LLM 选择了更具体的二项分布簇。

从产品语义看，本题是 n 重伯努利试验，`h256 二项分布的均值与方差` 比一般性的
`h252 离散型随机变量的均值` 更贴合；但这一结果**不等于** controller 指定的验收断言。
另外，即使 h252 被标注，它的先修节点 h250 / cnm_211 都没有教材 chunk，
`curriculum_prereq_paths(h252)` 为空，无法形成 2–3 层可教学回溯链。

### 7.2 覆盖率 250/271，低于预期 261/271

21 个未链接高中 topic（括号内为本次 `chunk_topic_links` 无 approved 链接的 code）：

- 必修一 1.2（cnm_h005/h007）、1.3（cnm_h011）、2.3（cnm_h024/h025/h026）
- 必修二 9.3（cnm_h133）、10.2（cnm_h141）
- 选必一 3.3（cnm_h196）
- 选必二 4.1（cnm_h198/h199）、4.4（cnm_h214）、5.3（cnm_h228/h229）
- 选必三 7.2（cnm_h250/h251）
- 数学建模/探究（cnm_h053/h054/h096/h243/h271）

现有 `chunks.meta.volume/section` 对 12 个高中章节没有切片（必修一 1.2/1.3/2.3、
必修二 9.3/10.2、选必一 3.3、选必二 4.1/4.4/5.3、选必三 6.1/7.2/7.5）；790 条 chunk
只覆盖 60 个册+章 key。要让覆盖率 ≥261，需要补教材切片，而不是放宽链接阈值。

### 7.3 K-9 / 无 chunk 节点

无 approved chunk 的 topic 不会作为可教学回溯层（`curriculum_prereq_paths` 的
`material_codes` 过滤）。本轮直接可观察的例子是 `cnm_h250`（选必三 7.2 无 chunk）：
它作为被标注 topic 出现，但自身不能作为引用层；回溯改为引用它的先修
`cnm_h249` / `cnm_h134`（有 chunk）。这与“不编造教材内容”的设计一致。

### 7.4 固定问句的意图不稳定

`这一步为什么要这样算？` 被真实 intent 分类为 `question`，只产生 QA + resume；
不会走 `knowledge_gap` 回溯分支。要触发“问题 → 回溯”，需要含“怎么”的知识点问句
（本轮追加的 `离散型随机变量的均值是怎么算的？` 成功触发）。这不是注入，是真实 UI
的第二次提问；但 controller 期望的“单句固定问句直接逼出回溯”未成立。

### 7.5 后台标注与继续回合的竞态（真实产品 bug，未修复）

首次 E2E 运行（23:10–23:12）观察到：后台标注在求解 commit 后写入
`g4_problem.topics`，但若学生此时点“继续引导”，requests 回合用求解前加载的
in-memory `st` 做整状态 `_persist`，会把刚写入的 topics 覆盖掉。该轮 DB 里
`g4_problem` 只剩 `text/image/locked/source/revision/sub_questions`，回溯退化为
legacy KP 路径。

本轮 E2E 通过“先等标注落盘再继续”规避，标注成功保留；但产品侧没有对“继续”与后台
标注的并发做保护。建议单独修复（例如 `_persist` 不写 `problem`，或写回前 re-read
topics / 在 `problem` 上做 JSONB 键级合并）。本任务按约束未改产品代码。

### 7.6 其它

- **CC BY-NC 4.0**：课标数据仅本地验收使用，未提交仓库；生产使用需确认许可。
- **评测 gold 来源**：`taxonomy_questions.json` 的 `topicId` 为上游数据集标注，未独立复核。
- **provider 400 fallback**：日志多次出现 ark `400` → spark 回退；最终回答/回溯均成功，
  无用户可见失败，但会增加延迟（知识点回溯 151.8s）。
- **未触发路径**：topic filter 为空时的自动放宽重试、先修环拒绝、跨册拒绝等边界
  仍以单测覆盖为主，本轮 UI 未逐一 live 触发。
- 本任务未修改任何产品代码；`frontend/e2e/guided-v4-kb-backtrack.mjs` 为新增验收脚本。

## 8. 判定

**PARTIAL。**

已真实通过：870 topics / 1459 edges 导入、250/271 高中 topic 教材覆盖、题目标注落盘、
topic 过滤检索（topics=3 / kg_edges=3 / coverage=1.0）、非首选项确定性回溯（3 层 +
真实教材引用）、插问 resume、历史刷新后 resume/backtrack 卡片正常渲染（无原始 JSON）。

评测（200 题，exit 0）：recall@1 0.555、recall@3 0.71、recall@5 0.71、MRR 0.6283、
平均 2.06s/题；33/200 样本 ranked 为空（按 0 计入，stderr 有诊断）。

未满足 controller 的两项预期：

1. `g4_problem.topics` 不含 `cnm_h252`（实际为 h250/h255/h256）；
2. 高中 topic 覆盖率 250/271，低于 261/271。

两项都源于数据/模型选择而非链路失效；建议 controller 决定是调整验收目标，还是补
教材切片 / 调整 tagger 选择策略。
