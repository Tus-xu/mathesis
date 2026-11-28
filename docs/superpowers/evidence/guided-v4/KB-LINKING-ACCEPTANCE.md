# 课标知识链接 · 教材回溯验收报告（kb-problem-linking）

日期：2026-11-27（首轮）/ 2026-11-28（Task 12 + F1–F8 + F5 最终修复复审）
分支：`feat/kb-problem-linking`，最终代码 HEAD `7daa8b4`（F5 单 SQL 标注保留合并；在其上含 F1–F8 `3a8cc75..9432581`，以及验收提交 `0a84004`/`eb392e0`/`03430d1`；本任务只改 e2e / 证据 / 报告）
状态：**PASS（带 caveat，见 §7）**

> 本报告是 Task 11 的端到端验收证据。所有 UI 证据来自真实浏览器 + 真实 `/api/agent/chat` +
> 真实 PostgreSQL，无答案注入、无离线教学脚本。DB 只用于后台标注落盘与覆盖率的后置只读检查。

## 1. 现场与环境

| 项 | 值 |
|---|---|
| API | `http://127.0.0.1:8000`（`GUIDED_ENGINE_V4=1`、`CURRICULUM_TOPIC_LINKING=1`；已重启加载最终 F5 代码 `7daa8b4`） |
| 最终代码 | `7daa8b4`（F5 单 SQL 标注保留合并；F1–F8 在 `3a8cc75..9432581`） |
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

最终修复波（F2/F8）用同一版本 `--force` 重新导入：

```text
{"topics": 0, "edges": 0, "skipped": 3351}   # 870 个已存在，只刷新字段并重建 embedding
```

- **aliases（F2）**：导入前 0 个 topic 有 alias；导入后 **569/870（65.4%）有 alias，
  共 722 条**（如 `cnm_h252` → `[均值, 数学期望, 期望]`、`cnm_h255` → 含 `伯努利分布`）。
  301 个 topic 仍无 alias（名称已自足，无 `的/与/和/、` 尾词且无 curated 同义词）。
- **manifest（F8）**：写到 `%TEMP%/taxonomy_data/manifest.json`（不提交），记录
  source/license/attribution/version、per-file SHA-256 与 counts（topics 870 /
  edges 1459 / questions 17031）。`source_commit=null`：离线副本无上游 commit 元数据，
  未联网；`--source-commit` 参数已支持并有单测。

### 2.3 chunk / topic 链接（修复波后，stored-vector 模式）

```text
$ .venv/Scripts/python.exe scripts/link_curriculum_chunks.py --no-embed \
    --report %TEMP%/taxonomy_data/coverage_after_fix.json
{"topics": {"linked": 49, "candidates": 359},
 "chunks": {"linked": 327, "unmatched": 463},
 "coverage": {"chunks_total": 790, "chunks_linked": 327,
              "topics_total": 870, "topics_with_chunk": 251}}
```

链接模式：`chunks.embedding` 已全量存在（790/790），因此**没有外呼 embedding**；
chunk→topic 走“册+章精确 → legacy kp_code → 已存向量 top1”三条路径。

| 指标 | 修复波后 |
|---|---|
| approved chunk→topic 链接 | 667（section_match 455 / legacy_kp 14 / embedding 198） |
| candidate chunk→topic | 531 |
| 有教材 chunk 的 topic | 251 / 870 |
| **高中数学 topic（grade 10–14）有 chunk** | **251 / 271（92.6%）** |
| 有 approved chunk 的教材 chunk | 327 / 790 |
| approved topic→KP | 49（candidate 369） |

**覆盖率口径（controller 已接受）**：261/271 的 preflight 按 chapter-prefix 存在性估算；
修复波后实际 approved chunk 覆盖 **251/271（92.6%；修复波前 250/271）**，少 10 个。
现有 790 条教材 chunk 缺少 12 个高中章节的切片：必修一 1.2/1.3/2.3、必修二 9.3/10.2、
选必一 3.3、选必二 4.1/4.4/5.3、选必三 6.1/7.2/7.5，另有数学建模/探究栏目。缺失章节下
仍有 20 个高中 topic 无 approved chunk 链接（清单见 §7.2）。这是教材切片覆盖上限，不是
链接器逻辑错误；按 ruling 接受。

目标概念 `cnm_h252`（离散型随机变量的均值）本身有 2 条 approved 链接：

| chunk_id | confidence | method |
|---|---|---|
| `302425e6-6bc4-4c7d-b7b4-7f9e8e319ab4` | 0.9 | section_match |
| `a6984fed-3988-41a5-b64b-0436a7aa9483` | 0.9 | section_match |

但 `cnm_h252` 的两个先修节点 `cnm_h250`（分布列，选必三 7.2）与 `cnm_211`（平均数）
都没有 approved chunk，故 `curriculum_prereq_paths(cnm_h252)` 返回空——目标本身可引用，
但没有可教学的先修链（见 §7.1）。

### 2.4 最终修复波（HEAD `9432581`，F1–F8）

| SHA | Subject | 修复点 |
|---|---|---|
| `3a8cc75` | fix(curriculum): derive retrieval aliases and write import manifest | F2 aliases、F8 manifest |
| `bec866f` | fix(backtrack): score topic citations and isolate topic reads in savepoints | F1 引用打分、F6 savepoint |
| `8695d3d` | fix(guided-v4): consume cached topic queries, gate weak tags, preserve tags on commit | F3 query 消费、F4 弱标签门禁、F5 commit 保留 |
| `06b69f0` | feat(curriculum): add fixed few-shot examples with topic-isolated eval | F7 few-shot |
| `9432581` | chore(curriculum): record post-fix 200-question topic eval | 评测证据 |
| `7daa8b4` | fix(guided-v4): preserve topic annotations in one SQL merge (F5) | F5 单 SQL 合并、F4 refinement |

- **F1 引用打分**：`_citations_for_topic` 不再只按 `chunk_index`；新增
  `_topic_tokens` / `_chunk_topic_score`，优先选命中 topic 名称/章节/关键词的切片，避免
  引用兄弟小节（如 `cnm_h035` 的“奇偶性”不再引用“函数的基本性质/最大值”）。
- **F2 aliases**：导入时从名称尾词、章节标题与 curated 同义词派生 alias；569/870 topic
  有 alias（722 条）。实测 `数学期望怎么求` 可经 alias 召回 `cnm_h252`。
- **F3 cached queries**：引擎消费后台标注写下的 `topic_queries`（最多 2 条），不再只存不用。
- **F4 weak-tag gating（最终 refinement）**：retrieval 接收**全部** cached topics（弱标签
  也参与召回），但 backtrack 强候选只取 `confidence >= 0.6` 的 topic；弱标签保留在 plan。
- **F5 单 SQL 标注保留（竞态根治，最终 `7daa8b4`）**：所有 plan 写入走 `_merge_plan_json`
  的一条 UPDATE：先合并其它顶层键，再 `jsonb_set` 合并 `g4_problem`；标注保留在
  PostgreSQL 执行时判断（同 revision 且本轮没有非空 topics → 保留 DB 标注；revision 变化
  → 清空旧标注，绝不复用旧题 tags）。不再做 Python 预读 / savepoint / `FOR UPDATE`
  （`begin_nested()` 会先 flush 本轮未提交的 tag-less plan）。SQL 合并后把 in-memory ORM
  plan 标记已提交，`_commit_plan_safely` 不再整列回写。真实 PostgreSQL RED→GREEN 测试：
  `test_guided_v4_plan_merge_realdb.py`。**Task 11 首轮发现的“继续引导覆盖 topics”竞态
  至此根治。**
- **F6 savepoints**：topic 名称、topic 引用、`curriculum_prereq_paths` 的读操作各自在
  savepoint 内；语句错误只回滚该 savepoint，不毒化请求事务。
- **F7 few-shot**：加入 4 条固定高中示例（仅格式，候选仍限 20 个）；评测跳过 few-shot
  所涉 topic 的 16 道高中 gold 题（refill 到 n=200）。
- **F8 manifest**：导入 manifest 记录 source/license/attribution/version、per-file
  SHA-256 与 counts；`source_commit=null`（离线副本无上游 commit 元数据）。

## 3. 题目 → topic 评测（真实 LLM + 真实 DB）

```text
$ DATABASE_URL=...math_arena_t03 .venv/Scripts/python.exe scripts/eval_curriculum_linking.py \
    --questions %TEMP%/taxonomy_data/questions.json \
    --topics %TEMP%/taxonomy_data/topics.json \
    --limit 200 \
    --out docs/superpowers/evidence/guided-v4/kb-linking/topic-eval.json
```

结果（exit 0；修复波 `9432581` 记录）：

```json
{
  "taxonomy_version": "cn-math-taxonomy-2026-11-27",
  "n": 200,
  "recall@1": 0.59,
  "recall@3": 0.71,
  "recall@5": 0.71,
  "mrr": 0.6458,
  "latency_ms": 1343.3
}
```

修复波诊断（来自 `final-fix-report.md`）：

- few-shot topic isolation：跳过 16 道 high-school gold 题（其 topic 被 few-shot 示例使用），
  从后续文件顺序 refill 到 n=200。
- `status_counts={"ok": 198, "error": 2}`，`empty_ranked=31/200`。

- 200 个高中数学 gold 题（题目来自上游 `taxonomy_questions.json`，`topicId` 为 gold）。
- Before → After：recall@1 **0.555 → 0.590**，recall@3 **0.71 → 0.71**，
  recall@5 **0.71 → 0.71**，MRR **0.6283 → 0.6458**，平均耗时 **2063.27 → 1343.30 ms**。
- **Spec target recall@3 ≥ 0.80 仍未达到（0.71）**，如实记录。31/200 样本 ranked 为空
  （按 0 计入），gold 常不在 20 个候选内或被过滤；这是 candidate recall / 选择策略问题，
  few-shot 示例无法单独修复（需 candidate quota / embedding-alias 阈值 / 两阶段选择）。
- 评测共用一个 DB session，`finally` 无条件 `rollback()`；除 `topic-eval.json` 外零持久化。

## 4. 端到端 UI 证据（真实浏览器）

脚本：`frontend/e2e/guided-v4-kb-backtrack.mjs`
命令：

```bash
cd frontend
PHONE=13800001010 OUTDIR=../docs/superpowers/evidence/guided-v4/kb-linking \
  node e2e/guided-v4-kb-backtrack.mjs
```

（`13800001010` 无 demo SMS，自动回退 `13800001001`；F5 最终代码下本轮 `ok=true`，
`assertion_failures=[]`，exit 0；运行约 4m17s。）

### 4.1 会话事实

| 项 | 值 |
|---|---|
| 本次 E2E run | `2026-11-27T17:50:55Z` → `2026-11-27T17:55:12Z`（约 4m17s） |
| conversation_id | `d92401a2-71ac-4505-a81e-7e968d09c706` |
| tutor_session_id | `7525ce23-684a-4caa-acfa-7499f68e3799` |
| 题目 | 袋中 3 红 2 白，有放回取 3 次，求 X 的分布列与 E(X) |
| 后台求解就绪 | 3.0s（`data-wait-ready=1`） |
| 后台标注 topics | `cnm_h250`（分布列，0.95）、`cnm_h255`（二项分布，0.95）、`cnm_h256`（二项分布的均值与方差，0.9） |
| `expected_topic_set_hit` | **true**（∩ `{cnm_h250, cnm_h255, cnm_h256}`） |
| `mean_topic_present` | **true**（`cnm_h256`） |
| `h252_present_diagnostic` | false（仅诊断，不再作为 required assertion） |

标注在求解 commit 后由独立 session 写回 `plan->'g4_problem'->'topics'`；E2E 先等标注
落盘再点“继续引导”（竞态已在 Task 12 + F5 单 SQL 合并根治，见 §7.5）。

> 断言口径：`ok=true` 仅当 `assertion_failures` 为空；本轮 `assertion_failures=[]`，
> exit 0。topic 的 required assertions 是 `expected_topic_set_hit` 与
> `mean_topic_present`，不再是单一 `cnm_h252`。

会话消息卡统计（DB `messages.envelope`，最终 run）：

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
  “先按不放回的情形算每次概率，再套到这道题里”。
- 判错 → 后端确定性 `_emit_backtrack(reason="wrong_choice")`：
  - `[data-soc-backtrack]` 出现；目标 `cnm_h250`（分布列），标题「从样本空间到离散型随机变量」。
  - **3 层**：先写出样本空间 → 把次数看成变量 → 用集合整理取值。
  - **2 条教材引用**：《人教A版2019·必修第二册·10.1.1 有限样本空间与随机事件》、
    《人教A版2019·必修第二册·思考》——F1 引用打分按 topic 名称/章节选择，不再按
    `chunk_index` 误引兄弟小节。
  - 同一回合随后出现 `[data-soc-resume]`（第(1)问·理解与建模）。
- 该回溯走的是课标层：`curriculum_prereq_paths(cnm_h250)` → `cnm_h249` → `cnm_h134`，
  引用只来自 `chunk_topic_links(status=approved)`。

### 4.3 引导中插问 → QA + resume

- E2E 发送 controller 指定问句 `这一步为什么要这样算？`。
- 真实意图分类为 `question`（非 `knowledge_gap`）：返回 `socratic_qa`（1 张）+
  `socratic_resume`（1 张），**没有**新增回溯卡。
- 检索 trace（F3 + F4 refinement）：2 次 `retrieve`，每次 `coverage=1.0`、6 个 chunks；
  后台标注的 `topic_queries` 已由引擎消费（最多 2 条），retrieval 接收全部 cached
  topics，backtrack 强候选只取 `confidence >= 0.6`。

### 4.4 知识点问句 → 回溯 + resume

- 因固定问句未产生回溯，E2E 通过真实 UI 追加知识点问句
  `离散型随机变量的均值是怎么算的？`（含“怎么”，命中 knowledge_gap 分支）。
- 结果：`socratic_backtrack`（1 张，3 层，2 条引用）+ `socratic_resume`（1 张）。
  - 层：样本点与样本空间 → 离散型随机变量 → 集合语言辅助。
  - 标题「先定随机变量再列分布列」；引用《人教A版2019·必修第二册·10.1.1 有限样本空间
    与随机事件》《人教A版2019·必修第二册·思考》。
  - 真实耗时 151.8s（provider + 回溯构建），不是假进度。

### 4.5 历史刷新回归（Task 9）

- 刷新 `/dialog/d92401a2-71ac-4505-a81e-7e968d09c706` 重开会话后：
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
| `05-backtrack-open.png` | 非首选项回溯弹层（3 层 + 2 引用） |
| `06-mid-question.png` | 固定问句后的 QA + resume |
| `06b-mid-followup.png` | 知识点问句后 |
| `06b-followup-backtrack-open.png` | 知识点问句回溯弹层（3 层 + 2 引用） |
| `07-cards.png` | 第一屏卡片汇总 |
| `08-history-reload.png` | 刷新重开后的历史卡片 |

`result.json` / `run.log` 记录 `topic_codes`、`backtrack_layers`、`citations`、
`resume_raw_json=false`、phone、base、timestamps、`assertion_failures` 与
console/network 错误。

## 5. 回归测试

最终修复波（`eb392e0..9432581`）已跑 required covering suites + socratic/guided 回归：

```text
.venv/Scripts/python.exe -m pytest \
  tests/test_curriculum_import.py tests/test_curriculum_links.py \
  tests/test_curriculum_topic_linker.py tests/test_curriculum_topic_linking_flag.py \
  tests/test_backtrack_topics.py tests/test_guided_v4_knowledge_topics.py \
  tests/test_guided_v4_engine.py tests/test_curriculum_eval_metrics.py \
  tests/test_guided_v4_knowledge.py tests/test_guided_v4_belief.py \
  tests/test_guided_v4_dialogue.py tests/test_guided_v4_state.py \
  tests/test_iter05_socratic.py tests/test_socratic_completion.py \
  tests/test_socratic_solver.py tests/test_socratic_v2.py
=> 378 passed (26.34s)
```

F5（`7daa8b4`）另加真实 PostgreSQL 覆盖：
`services/api/tests/test_guided_v4_plan_merge_realdb.py`（dirty-session RED→GREEN），
以及 `test_guided_v4_engine.py` / `test_curriculum_topic_linking_flag.py` 的 F5/F4 用例。
本 evidence refresh 按指示只重跑 E2E，未重复跑 full regression。

首轮验收（产品代码 `d75794d`）的前端/后端证据仍有效：

| 套件 | 结果 |
|---|---|
| 后端 curriculum + guided_v4 + resolver + legacy | **361 passed**（25.06s） |
| 前端定向单测（resume-render / cards / chatCardContract） | **53 passed / 3 files** |
| 前端类型 | **PASS**（`vue-tsc --noEmit`） |

（`pnpm --dir frontend ...` 在本机 pnpm 9.0.0 被解析为子命令失败；等价的
`pnpm --dir=frontend ...` 执行成功。）

> 最终 evidence refresh 只重跑 E2E；按 controller 指示，不重复跑 full regression 与
> 200-question eval（修复波已跑 378 tests 并记录 eval）。

## 6. 证据索引

目录：`docs/superpowers/evidence/guided-v4/kb-linking/`

- `result.json`：E2E 全量结果（topics、backtrack layers、citations、history reload、assertions）
- `run.log`：会话 id、topic_codes、`ok`/exit code、失败断言、console/network 错误
- `topic-eval.json`：修复波后 200 题评测指标（n=200、recall@1 0.59、recall@3/5 0.71、
  MRR 0.6458、latency 1343.3ms）
- 10 张截图见 §4.6
- 修复波报告（本地）：`.superpowers/sdd/2026-11-27-kb-problem-linking/final-fix-report.md`
- 导入/链接覆盖率与 manifest：`%TEMP%/taxonomy_data/coverage_after_fix.json`、
  `%TEMP%/taxonomy_data/manifest.json`（外部临时目录，不提交）

## 7. 已知 caveat 与偏差

### 7.1 期望 topic 集合（controller ruling，2026-11-28）

Task 11 fix round 接受 tagger 的实际集合：`cnm_h250`（分布列）、`cnm_h255`（二项分布）、
`cnm_h256`（二项分布的均值与方差）。旧验收的单一 `cnm_h252` 判据来自早期 spike 措辞；
本题是 n 重伯努利试验，`h256` 直接覆盖“二项分布的均值”，比一般性的 `h252` 更贴合。

E2E 现在的 required assertions：

- `expected_topic_set_hit`：`topic_codes` ∩ `{h250,h255,h256}` ≠ ∅；
- `mean_topic_present`：`topic_codes` ∩ `{h252,h256}` ≠ ∅（本轮由 h256 满足）。

`h252` 仅作为 `h252_present_diagnostic` 记录（本轮 false），不再要求。另：即使 h252
被标注，它的先修 h250 / cnm_211 都没有教材 chunk，`curriculum_prereq_paths(h252)` 为空，
无法形成 2–3 层可教学回溯链；这也是引擎选择 h250 作为回溯锚点的原因之一。

### 7.2 覆盖率 251/271（92.6%）— controller 已接受

261/271 的 preflight 按 chapter-prefix 存在性估算；修复波后实际 approved chunk 覆盖
251/271（92.6%）。controller 已接受该口径：现有 790 条教材 chunk 缺少 12 个高中章节的
切片，这是语料覆盖上限，不是链接器逻辑错误。

20 个未链接高中 topic（括号内为本次 `chunk_topic_links` 无 approved 链接的 code）：

- 必修一 1.2（cnm_h005/h007）、1.3（cnm_h011）、2.3（cnm_h024/h025/h026）
- 必修二 9.3（cnm_h133）、10.2（cnm_h141）
- 选必一 3.3（cnm_h196）
- 选必二 4.1（cnm_h198/h199）、5.3（cnm_h228/h229）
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

### 7.4 固定问句的意图

`这一步为什么要这样算？` 被真实 intent 分类为 `question`，只产生 QA + resume；
`离散型随机变量的均值是怎么算的？`（含“怎么”）命中 `knowledge_gap`，产生
backtrack + resume。两者都是真实 UI 提问；“问题 → 回溯”由第二个问句满足。这是
intent 模型的真实行为，不是注入，也不是固定问句的失败。

### 7.5 后台标注竞态 — Task 12 + F5 单 SQL 合并已根治

首轮验收（`0a84004` 之前）观察到：后台标注写回 `g4_problem.topics` 后，若学生点
“继续引导”，request 回合用求解前加载的 in-memory `st` 做整状态 `_persist`，会覆盖
刚写入的 topics（该轮 DB 里 `g4_problem` 只剩 text/image/locked/source/revision/
sub_questions）。

修复分两步：

- Task 12（`4f496b6..9c0c3c7`）：`_persist` 按 revision 从 DB 保留
  `topics/topic_queries`；后台标注 Phase 2 改为 `jsonb_set` 嵌套合并。
- 最终 **F5（`7daa8b4`）**：所有 plan 写入统一走 `_merge_plan_json` 的**一条 SQL
  UPDATE**：先合并其它顶层键，再 `jsonb_set` 合并 `g4_problem`；标注保留由 PostgreSQL
  在执行时判断（同 revision + 本轮无非空 topics → 保留 DB 标注；revision 变化 → 清空旧
  标注）。不再做 Python 预读 / savepoint / `FOR UPDATE`——因为 `begin_nested()` 进入
  嵌套事务会先 flush 本轮未提交的 tag-less plan，预读永远读不到后台标注。SQL 合并后把
  in-memory ORM plan 标记已提交，`_commit_plan_safely` 不再整列回写。真实 PostgreSQL
  RED→GREEN 测试 `test_guided_v4_plan_merge_realdb.py` 覆盖 dirty-session 场景。

因此“继续引导 / 整 plan commit 覆盖 tags”的竞态在最终 HEAD `7daa8b4` 已根治。

本轮 E2E 在重启后的 API 上通过（`expected_topic_set_hit=true`、
`mean_topic_present=true`）。

### 7.6 其它

- **recall@3 未达 spec target**：200 题 recall@3 = 0.71，目标 ≥0.80（missed）。修复波
  提升 recall@1（0.555 → 0.590）、MRR（0.6283 → 0.6458）、降低延时（2063 → 1343 ms），
  但 recall@3/5 未变；31/200 ranked 为空，candidate recall / 选择策略仍需调优。
- **alias 覆盖部分**：569/870 topic 有 alias，**301/870 仍无 alias**（名称已自足且无
  curated 同义词）；未伪造 per-topic alias。
- **source_commit=null**：离线副本无上游 commit 元数据，manifest 只记录 per-file SHA-256。
- **CC BY-NC 4.0**：课标数据仅本地验收使用，未提交仓库；生产使用需确认许可。
- **K-9 / 无 chunk 节点**：见 §7.3。
- **评测 gold 来源**：`taxonomy_questions.json` 的 `topicId` 为上游数据集标注，未独立复核。
- **provider 400 fallback**：日志多次出现 ark `400` → spark 回退；最终回答/回溯均成功，
  无用户可见失败，但会增加延迟（知识点回溯约 150s）。
- **未触发路径**：topic filter 为空时的自动放宽重试、先修环拒绝、跨册拒绝等边界
  仍以单测覆盖为主，本轮 UI 未逐一 live 触发。
- Task 11 只改 e2e / 报告 / 证据；产品修复在 Task 12 与最终修复波（F1–F8）。

## 8. 判定

**PASS（带 caveat）。**

最终 F5 代码（HEAD `7daa8b4`）E2E：`ok=true`、`assertion_failures=[]`、exit 0。
已真实通过：

- 870 topics / 1459 edges 导入；aliases 569/870（722 条）；251/271 高中 topic 教材覆盖
  （92.6%，accepted）；
- 题目标注落盘：`cnm_h250/h255/h256`，`expected_topic_set_hit=true`、
  `mean_topic_present=true`；
- F3 cached queries 生效：检索 trace 2 次 `retrieve`，每次 `coverage=1.0`、6 个 chunks；
  `topic_queries` 参与召回（最多 2 条），retrieval 接收全部 topics；
- F1/F4/F5/F6 生效：回溯目标 h250，3 层，真实教材引用；F5 单 SQL 标注保留合并 +
  真实 Postgres dirty-session 测试；F4 仅 ≥0.6 的 topic 进入 backtrack 强候选；
- 固定问句 QA+resume；知识点问句 backtrack+resume（3 层，2 条引用）；
- 历史刷新：2 backtracks / 3 resumes / 0 GenericCard / 无原始 JSON；
- 评测（200 题，exit 0）：recall@1 **0.590**、recall@3/5 **0.71**、MRR **0.6458**、
  **1.34s/题**；**recall@3 spec target ≥0.80 仍未达到（0.71）**，31/200 ranked 为空
  （按 0 计入）。

**Caveats（accepted / recorded）**：recall@3 below target（candidate recall/选择策略）；
301/870 topic 仍无 alias；覆盖率 251/271（12 章节无切片；261 preflight 按 chapter-prefix
估算）；`source_commit=null`（离线副本）；K-9 / 无 chunk 节点不能作为回溯层；
CC BY-NC 4.0；评测 gold 来自上游；固定问句意图为 `question`（回溯由后续知识点问句触发）；
provider 400 fallback 增加延迟（约 150s）；部分边界路径仍以单测覆盖。后台标注竞态已在
Task 12 + F5 单 SQL 合并根治。
