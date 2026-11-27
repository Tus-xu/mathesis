# 引导式解题 v4 · 证据索引（自己查看）

本页只做索引，不重复结论。所有路径相对仓库根目录 `D:/zxsy-math-arena`。
先看总报告：[ACCEPTANCE-REPORT.md](ACCEPTANCE-REPORT.md)；子代理工作流的独立评审原文：[WORKFLOW-REVIEW-SUMMARY.md](WORKFLOW-REVIEW-SUMMARY.md)。

## 1. 知识回溯（引导中提问 → 回溯卡 → 恢复）

目录：`docs/superpowers/evidence/guided-v4/interrupt/`

| 文件 | 看什么 |
|---|---|
| `01-before-question.png` | 提问前的引导主线（当前选项卡） |
| `02-question-answered.png` | 知识回溯卡：3 层讲解 + 教材引用 + “回到这道题” |
| `02b-backtrack-open.png` | 回溯卡展开态（与 02 字节相同，历史重复截图，见评审 caveat） |
| `03-after-resume.png` | 点“回到这道题”后原题选项卡恢复 |

另外两处可直接看回溯/问答卡：
- `long-output/04-mid-question.png`：长题引导中插问，QA 卡 + 教材引用 + 恢复卡。
- `intent-noise/12-n9-interrupt-errorbook.png`：活跃引导中问错题本，先回答/入口，再恢复原题。

回溯卡的数据在 DB 的 **消息 envelope** 里，不在公开快照里：

```sql
-- 把 conversation_id 换成你要看的会话
SELECT created_at, role,
       envelope->'blocks' AS blocks
FROM messages
WHERE conversation_id = '2f6e128a-69b7-4b9b-ac11-669b6ebaecc9'
ORDER BY created_at;
```

`envelope.blocks` 中 `card_type=socratic_backtrack` 的 `data.plan.layers[]` 就是：
`title / body_md / kp_code / kp_name / citations[]`（每条 citation 含 `quote / chunk_id / doc_title / kp_codes`）。
回溯触发记录在 `tutor_sessions.plan.g4_dialogue.questions` 与 `g4_evidence.retrieval_trace`。

## 2. 知识来源追踪（教材切片 / 图谱 / claim）

### 2.1 视觉证据

| 文件 | 看什么 |
|---|---|
| `interrupt/02-question-answered.png` | 回溯卡每层下方的《教材》引用与 chunk 来源 |
| `batch/ui-04-knowledge-action.png` | 批量题的知识动作卡（带引用） |
| `batch/ui-05-resumed.png` | 知识动作后恢复主线，引用卡仍在 |
| `long-output/04-mid-question.png` | 长题插问的 QA 卡引用 |
| `big-problem-final/04-bridge-6.png` | 桥接卡携带上段 claim（含“模型自洽”标注） |

### 2.2 DB 里的真实来源

```sql
-- 1) 每次引导动作的检索轨迹（query / coverage / chunk_ids / degraded）
SELECT jsonb_pretty(plan->'g4_evidence'->'retrieval_trace')
FROM tutor_sessions
WHERE id = 'c411c5b9-bb71-4cac-a6c2-4b5be25497c5';

-- 2) 已提交动作引用了哪些 chunk
SELECT m->>'kind' AS kind,
       m->'citations' AS chunk_ids
FROM tutor_sessions,
     jsonb_array_elements(plan->'g4_moves') AS m
WHERE id = 'c411c5b9-bb71-4cac-a6c2-4b5be25497c5';

-- 3) claim 证据（statement / verification / 归属小问）
SELECT jsonb_pretty(plan->'g4_belief'->'claims')
FROM tutor_sessions
WHERE id = 'c411c5b9-bb71-4cac-a6c2-4b5be25497c5';
```

说明：
- `g4_evidence.retrieval_trace[]` 是每次 `retrieve()` 的真实 trace：`trace_id / query / coverage / degraded / chunk_ids`。
- `g4_moves[]` 是已经提交给学生的主线动作；知识动作的 `citations` 在这里。
- `g4_belief.claims[]` 是求解侧的 claim 图；当前验证口径是 `verification=self_consistency`，不是 SymPy。
- 公开快照 `/api/agent/tutor/sessions/{id}/state` **故意不返回** claims/reasoning；要看来源请用上面的 DB 或消息 envelope。

## 3. 每一个引导卡片

卡片截图按“车道 + 轮次”存放；`auto-N.png` 是第 N 次自动点选首选项后的页面状态，`run.log` 里有同一轮的 `observed.choices / bridge / complete` 文本，可与截图对齐。

### 3.1 hard 两小问（`hard-final/`）

- `reading-card.png`：读题卡
- `guiding-state.png`：首个引导卡
- `wait-ready.png`：后台求解就绪的等待卡
- `auto-0.png` … `auto-6.png`：每一轮引导选项卡
- `bridge.png`：上下段桥接卡（上段结论 + 下段目标）
- `segment2-first-card.png`：下段首卡
- `complete.png` / `complete-card.png`：完成页与完成卡单卡截图
- `run.log`：本轮 JSON（`choices`、`bridge`、`complete`、`readingForms`）

### 3.2 三小问（`three-part-final/`）

- `reading-card.png`
- `wait-ready.png` / `after-wait.png`
- `auto-0.png` … `auto-10.png`：6 个目标、13 个动作的选项卡
- `bridge.png`：上段（q1+q2）→ 下段（q3）桥接
- `segment2-first-card.png`：下段首卡（直接问第 (3) 问）
- `complete.png` / `complete-card.png`
- `run.log`

### 3.3 最终大题（`big-problem-final/`）

- `01-uploaded.png`：原图上传完成
- `02-wait.png` / `03-wait-ready.png`：后台求解等待与就绪
- `04-bridge-6.png`：两问之间的桥接卡
- `05-figure-8.png`：动态图静态帧（l / l1 / P / H / d）
- `06-figure-interactive-8.png` / `07-figure-dragged-8.png`：可拖动帧与拖动后
- `07-round-*.png`：每一轮选项卡
- `08-final.png`：完成页
- `run.log`：`bridgeClicked / figureOpened / observed`

### 3.4 批量（`batch/`、`batch-rerun/`、`batch-rerun-fix*/`）

- `batch/ui-01-reading-card.png`：批量题读题卡
- `batch/ui-02-wait-ready.png`：等待就绪
- `batch/ui-03-first-choice.png`：首个选项卡
- `batch/ui-04-knowledge-action.png`：知识动作 / 引用
- `batch/ui-05-resumed.png`：恢复主线
- `batch/ui-06-first-answer.png`：首次作答
- `batch/results.json`：每题 `answers[] / first_card / bridge_seen / complete_seen / snapshot`
- `batch/sources.json`：题目来源（eval / chunks）、answer/check，未注入引擎
- `batch-rerun-fix2/results.json`：乒乓球 hard 题复跑（首卡已出现，3 次作答上限）

### 3.5 意图噪声（`intent-noise/`、`intent-noise-rerun/`）

- `intent-noise/01…17-*.png`：N1–N14 每个 case 的最终页面
- `intent-noise-rerun/01…16-*.png`：关键失败项修复后的 2 次复跑
- `intent-noise/results.json` / `intent-noise-rerun/results.json`：每个 case 的 SSE 摘要、卡片类型、DB TutorSession 数、console/network errors、verdict

## 4. 关键会话（直接查 DB / 打开会话）

| 车道 | tutor_session_id | conversation_id |
|---|---|---|
| hard 两小问 | `c411c5b9-bb71-4cac-a6c2-4b5be25497c5` | `056a575e-beb6-4e39-8a84-28c5552d710b` |
| 三小问 | `1307b67c-712b-4d2e-9ef7-78e6bfd61d7d` | `4ccef7d6-53df-423d-a5cf-051bea3612a5` |
| 最终大题 | `1f4d9e2d-54d9-49f0-ad2d-3ab67da8b9fe` | `90dc2e8f-b1b2-4c76-b05e-4e277fdba597` |
| 回溯示例 | `8f597c2c-12b8-457f-99c5-55ee950f3a00` | `2f6e128a-69b7-4b9b-ac11-669b6ebaecc9` |

在浏览器打开：`http://127.0.0.1:5176/dialog/<conversation_id>`。

## 5. 子代理工作流原文

- `WORKFLOW-REVIEW-SUMMARY.md`：六条 lane + 视觉/数学/功能/完整性评审的原始返回（从 workflow 结果转存，避免临时目录被清理）。
- `ACCEPTANCE-REPORT.md`：本轮最终汇总。
- 工作流的临时任务输出（含全部 agent 文本）在 `C:\Users\徐超\AppData\Local\Temp\claude\...\tasks\`，只作运行日志；可长期查看的是上面两份。

## 6. 两个已知证据 caveat

1. `interrupt/02-question-answered.png` 与 `02b-backtrack-open.png` 字节相同，是同一状态的两个文件名；看回溯内容任选其一。
2. `batch/ui-02-wait-ready.png` 与 `batch/ui-03-first-choice.png` 在早期批量里字节相同，不能当作“等待态 + 首卡态”两张独立证据；等待/首卡请以 `batch-results.json` 的 `snapshot` 与 `first_card` 字段为准，或看 `long-output/02-wait-ready.png`。
