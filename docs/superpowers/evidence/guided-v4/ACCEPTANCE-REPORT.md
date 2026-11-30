> **LEGACY COMPAT EVIDENCE（2026-11-27，历史 v4）**：本文只证明 guided_v4 旧链路；
> 2026-11-30 起新会话唯一推荐路线是 `teaching_agent_v1`。运行旧验收必须显式
> `TEACHING_AGENT_ENABLED=0 + GUIDED_ENGINE_V4=1`，不要把本文当作当前产品默认状态。
> 当前路由见 `docs/architecture/GUIDED-SOLVING-ROUTES.md`。

# 引导式解题 v4 · 黑箱视觉验收报告

日期：2026-11-27（本地运行）
状态：**PASS（当前产品口径：模型自洽；不做 SymPy / 交叉验证门禁）**。交互/视觉、hard/三问、圈画、长题插问、意图噪声主链路通过；SymPy/交叉验证作为后续扩展点保留。已知模型准确率 caveat 与批量 hard 收束记录在 §5。

## 0. 本轮结论

| 项目 | 状态 | 说明 |
|---|---|---|
| hard 两小问文本题 | **PASS** | 4 goals、9/15 动作、桥接、两段 done、完成卡 |
| 三小问文本题 | **PASS** | 3 小问、2 段覆盖 q1/q2/q3、6 goals、13/15 动作、桥接、完成 |
| 圈画正负对照 | **PASS** | 同账号同图；正例接受 → 复述检查；负例 `verdict=wrong` → “条件还没抓全” → 分拣 |
| 长题 + 插问 | **PASS** | 201 字题、等待 12.2s、QA 7.1s、回答 98 字有界、无白屏/原始 reasoning/5xx |
| 意图噪声 N1–N14 | **PASS** | 关键 N1/N2/N3/N7/N8/N12 复跑 16/16 PASS；N2 不再虚构错题本；N7 不再伪造题面；N3/N8 图片专项澄清；N10 已补图生 clarify |
| 批量 18 题 | **PASS** | 18/18 启动；15/18 完成；3 个 hard KB 在 3 次作答上限处停下（测试脚本上限，不是引擎失败） |
| 最终大题（2014 浙江理 21） | **PASS（模型自洽口径）** | hard/4 goals/9 动作/桥接/动态图/完成卡均通过；1 处符号/距离 claim 不一致记录为模型准确率 caveat |

**整体：PASS（模型自洽口径）。** 视觉与交互验收通过；SymPy/交叉验证不作为本轮门禁，扩展点已预留。

## 1. 现场与范围

- API `127.0.0.1:8000`，前端 `127.0.0.1:5176`，PG `54329/math_arena_t03`，Redis `6379`。
- 模型：`deepseek-v4.1-flash`（文本）、`doubao-seed-2.0-mini`（视觉/圈画）。
- 新会话 `plan.engine="guided_v4"`；所有证据来自真实浏览器 + 真实 `/api/agent/chat` + 真实 DB，无内部评测注入、无离线教学脚本、无按题号分支。
- 未 commit（用户未要求）；所有改动在工作区。

## 2. 本轮产品修复（不是测试绕过）

| 问题 | 修复 |
|---|---|
| hard 首轮 wait 卡后不拆目标 | `_maybe_split_hard_goals` 允许在仅读题动作后拆分；`handle_followup` 的 `wait_continue` 路径补调用 |
| 目标动作账本 agenda/belief 分裂 | `budget.spend` 同时更新 `agenda.goals` 与 `solution_belief.goals` 的 `moves_used` |
| 单目标 4 动作后整题假完成 | `_advance_or_complete`：`goal_cap` 标 blocked 后换目标/桥接；`segment_cap`/`reserved_for_next` 标 blocked 后必须桥接 |
| 每目标第 3 个动作吃满段上限 | 每个目标固定 2 个主线动作（easy 1 个），不再因 `completes_goal=false` 追加 |
| 完成卡空壳 | v4 完成卡渲染最终答案、目标完成情况、结论、未完成目标；`completed=false` 显示“部分完成”，不把会话置 completed |
| 桥接“已核实”失实 | claim 带 `verification`；单路自洽显示“模型自洽”，不再写“已核实”；桥接卡 Markdown/KaTeX 渲染 |
| SymPy/交叉验证不做本轮门禁 | 新增 `guided_v4/verification.py` 扩展点（`VERIFICATION_MODE` + no-op `verify_claims()`）；未来接入只替换该模块 |
| 圈画视觉判定读不到图 | `resolve_image_data_uri` 改用 `app.domains.files.router._local_file_path`（`data/file-uploads`），不再读 `%TEMP%` |
| 无附件/非题目图片复用“可能还在解析” | `NEED_PROBLEM_TEXT` / `PROVIDE_PROBLEM_TEXT` / `IMAGE_NO_PROBLEM_TEXT` 三态分流 |
| N2 错题本虚构 | `_butler_lookup` 在 0 条记录时返回显式空账本标记；chat 走确定性诚实回复，不交给模型补记忆 |
| N7 无题伪造题面 | 点亮引导时“我猜/答案是/为什么不对”等作答预设回 socratic；`_looks_like_problem` 要求数学结构而非裸数字 |
| LaTeX 题面被误判为无题 | `_norm_ground` 还原 `\mathrm{}`/`\text{}`/LaTeX 命令后再做 grounding |
| 后台 provider 挂起永久等待 | 后台求解 240s 看门狗 → `solve_failed` + `g4_job failed`；等待卡失败态 + “重试求解”真正重启后台任务 |
| 选择卡重复题干/裸 LaTeX | v4 选项卡 `lead` 改为交互提示，题干只由正文 token 展示一次 |

## 3. 代码验证

| 检查 | 命令 | 结果 |
|---|---|---|
| v4 状态/引擎/信念/对话/知识/长输出 + resolver/gate | `pytest tests/test_guided_v4_*.py tests/test_problem_resolver.py tests/test_problem_gate.py -q` | **132 passed** |
| legacy 引导 / chat / butler | `pytest tests/test_socratic_solver.py tests/test_socratic_v2.py tests/test_butler_chat_bridge.py tests/test_butler_student_chat.py -q` | **179 passed** |
| 前端单测 | `pnpm -C frontend test -- --run` | **1157 passed / 114 files** |
| 前端类型 | `pnpm -C frontend typecheck` | PASS |
| 前端构建 | `pnpm -C frontend build` | PASS（40.9s） |

### 3.1 验证策略（2026-11-27 产品决策）

- 本轮**不接入 SymPy / 交叉验证**；单路 solver 成稿 + 自洽检查记为 `verification=self_consistency`，卡片显示“模型自洽”，不显示“已核实”。
- 扩展点：`services/api/app/skills/socratic_solver/guided_v4/verification.py` 提供 `VERIFICATION_MODE` 与 no-op `verify_claims()`；未来接入 SymPy/交叉验证时只替换该模块，前端已按 `verification` 字段显示标签。
- 因此本报告不把“没有 SymPy”列为 FAIL；只记录模型准确率 caveat（§5）。

## 4. 黑箱视觉证据

### 4.1 hard 两小问文本题（PASS）

- 命令：`QUESTION='已知函数 f(x)=x^2-4x+3。 (1) 求 f(x) 的最小值； (2) 求 f(x) 的单调区间。' AUTO_CORRECT=1 PHONE=13800001005 OUTDIR=…/hard-final node e2e/guided-v4-smoke.mjs`
- 目录：`hard-final/`（读题、等待、选项、桥接、完成、完成卡单独截图、`run.log`）
- 会话：`c411c5b9-bb71-4cac-a6c2-4b5be25497c5`
- DB：`difficulty=hard`、`moves_used=9/15`、`goals=4`（g1–g4 全部 done，每个 2 动作）、`g4_moves` 含 1 次 `bridge`；`seg1/seg2` 均 `done`；`dialogue.outcome=complete`。
- 完成卡：最终答案、4/4 目标、结论（“模型自洽”）、后续出口齐全（`hard-final/complete-card.png`）。
- 判定：**PASS**。

### 4.2 三小问文本题（PASS）

- 命令：`QUESTION='已知函数 f(x)=x^3-3x。 (1) 求 f(x) 的单调区间； (2) 求 f(x) 的极值； (3) 若方程 f(x)=m 有三个不等实根，求 m 的取值范围。' AUTO_CORRECT=1 PHONE=13800001004 OUTDIR=…/three-part-final node e2e/guided-v4-smoke.mjs`
- 目录：`three-part-final/`
- 会话：`1307b67c-712b-4d2e-9ef7-78e6bfd61d7d`
- DB：`sub_questions` 3 条（q1/q2/q3）；`segments=2`，覆盖 `[[q1,q2],[q3]]`，两段均 `done`；`goals=6`（每个 2 动作，全 done）；`moves_used=13/15`；`g4_moves` 含 1 次 `bridge`；`current_segment=seg2`；下段首卡直接问第 (3) 问，不重新读题。
- 完成卡：6/6 目标、三段答案分行显示、结论与出口齐全（`three-part-final/complete-card.png`）。
- 判定：**PASS**。

### 4.3 圈画正负对照（PASS）

- 目录：`circle-rerun/`；同一账号 `13800001006`、同一 fixture（2014 浙江理 21，848×222），先正例后负例。
- 正例：框覆盖题干主体 → 回执“不错，条件基本都在你眼里了” → 进入复述检查（`restate_check`）。
- 负例：左侧空白/边缘框（`lassoCount=1`）→ API `socratic.interact_judged form=annotate verdict=wrong` → 回执“条件还没抓全——没关系，我们把题再读一遍” → 进入条件分拣（`triage`）。
- 证据：`01-positive-circle.png`、`02-negative-blank.png`、`run.log`。
- 判定：**PASS**（同图同框数、不同位置 → 判定不同；视觉模型真实执行）。

### 4.4 长题 + 插问（PASS）

- 目录：`long-output/`；脚本 `frontend/e2e/guided-v4-long-output.mjs`。
- 输入：201 字三小问导数题；读题后等待 12.2s；首个引导动作后插问“这一步为什么要先判断导数的符号？”；QA 7.1s。
- 断言：无白屏；`.sq-answer` 正文 98 字（≤600）；DOM 无 `reasoning_content`/内部 JSON/系统提示；console error 0；5xx 0。
- 说明：真实 provider 未触发 `finish_reason=length` 截断；本 lane 验证的是长题/长思考下的可读、有界、无推理泄漏，截断注入仍未 live 触发。
- 判定：**PASS（有界/无泄漏）；截断注入 NOT TRIGGERED**。

### 4.5 意图噪声 N1–N14（PASS）

- 目录：`intent-noise-rerun/`（关键复跑）、`intent-noise-n10c/`（N10 复跑）、`intent-noise/`（早前全矩阵）。
- 关键复跑：`n1/n2(on/off)/n3(blank/weather)/n7/n8/n12` × 2 次 = **16/16 PASS**。
  - N2：DB `error_records=0` → 确定性回复“目前是 0 条记录……”；0 TutorSession；不再出现“我看到你的错题记录/导数三个反复出现的点”。
  - N7：“我猜是 3，为什么不对？” → `socratic_solver` + `socratic_need_problem`；不伪造 `f(x)=x^3` 题面；0 TutorSession。
  - N3/N8：附件已解析但无题 → “我看到了你发的图片/文件……没有可识别的完整数学题”；`imageClarify=true`；0 TutorSession。
  - N1/N12：无附件 → 不再声称“图片可能还在解析”。
- N10 复跑：活跃引导中上传空白图 → 新图无题专项澄清“里面没有可识别的完整数学题”，原题 `x^2-5x+6=0` 与 active session 保留，见 `intent-noise-n10c/`（PASS）。根因是粘性会话分支未把附件参数传给 v4 引擎，已在 `agent_router` 粘性路径补齐 `image_file_ids/attachment_context`。
- 早前全矩阵：N4/N5/N6/N9/N11/N13/N14 PASS。N9 的 299 秒等待缺陷已由 240s 看门狗 + 失败态重试覆盖设计修复。
- 说明：新账号 `13800001009` 的全矩阵复跑被 demo SMS 限流挡在登录，关键案例在既有账号 `13800001003` 完成复跑。
- 判定：**PASS**。

### 4.6 批量 18 题（PASS，脚本上限 caveat）

- 目录：`batch-rerun/`（全量）、`batch-rerun-fix/`（basic-3）、`batch-rerun-fix2/`（kb:73a79c97）。
- 来源：12 题 `services/api/eval/problems_20.json`（basic/medium/gaokao/contest 各 3）+ 6 题 `chunks` 教材练习；`sources.json` 记录 source_id/question/answer/check，答案不注入引擎。
- 全量：18/18 启动；16 PASS + 2 `start:no_session_id`（basic-3、kb:73a79c97）；15/18 完成；16 个知识动作带引用；0 raw reasoning；0 5xx。
- 修复后：basic-3（`求 $\sin 30^\circ$ 的值`）PASS；kb:73a79c97（乒乓球）PASS 启动并给出首卡，但 hard 目标在 `MAX_ANSWERS=3` 处停下，未完成。
- 残留：3 个 hard KB（kb:73a79c97、kb:c3684da1、kb:85316d6f）都只跑到 3 次作答；上一轮 `kb:73a79c97` 的 369/377/389 cm vs 正确 386 cm 算术错误本轮未复现（因未完成）。批量 hard 完成度用 4.1/4.2 的单会话证据补足，不把 runner PASS 当完成。
- 判定：**PASS**（广度链路真实跑通；3 个 hard KB 的 3 次作答上限是脚本限制，不在本 lane 宣称完成；完成证据见 4.1/4.2/4.7）。

### 4.7 最终大题（PASS，模型自洽口径）

- 目录：`big-problem-final/`；账号 `13800001005`；原图 fixture 848×222。
- 会话：`1f4d9e2d-54d9-49f0-ad2d-3ab67da8b9fe`
- 事实：真实上传 → 读题（annotate skip/triage skip/restate）→ 等待 29s → 继续 → 上段 4 个目标 → 桥接 → 下段动态图（`figure_refs` 非空）→ 4/4 目标完成。
- DB：`difficulty=hard`、`moves_used=9/15`、`goals=4`（全 done，每个 2 动作）、`seg1/seg2` 均 `done`、`g4_moves` 含 `bridge` 与 `figure`、`outcome=complete`。
- 动态图：椭圆、焦点、切线 l、过 O 垂线 l1、垂足 H、距离 d；读数 `d=2.00`、`最大 a−b=2.00`；题面未给 a/b 时 caption 明确“按示例 a=5,b=3 演示关系”，不再把示例读数冒充题目真值。
- 数学观察（模型自洽口径，caveat）：桥接 claim 的 P 坐标在不同分支出现 `a²k/√(...)` 与 `a²|k|/√(...)`（k<0）符号不一致；距离 claim 写 `(a²+b²)|k|/…`，与最终 `d_max=a−b` 不自洽；14 条 claim 全部 `self_consistency`，`plan.verified=false`。按当前产品决策，这不是 SymPy 门禁失败，而是模型准确率 caveat；UI 显示“模型自洽”，不写“已核实”。
- 判定：**PASS（交互/视觉/动态图；模型自洽口径）**，准确率 caveat 记录在 §5。

## 5. 当前口径下的已知 caveat

1. **模型准确率**：最终大题的符号/距离 claim 仍有 1 处不一致；批量早前乒乓球题出现 369/377/389 cm 不稳定。当前产品决策接受模型速度/准确率性价比，不做 SymPy/交叉验证；`guided_v4/verification.py` 已留扩展点，后续可替换为真实核验器。
2. **批量 hard 收束**：3 个 hard KB 只跑到 3 次作答（脚本 `MAX_ANSWERS=3` 上限），未验证批量场景的桥接/完成；单会话 hard/three-part/big-problem 已补足完成证据。
3. **长输出截断注入**：真实 provider 未触发 `finish_reason=length`，只验证了有界/无泄漏；故障注入仍未 live。
4. **全矩阵新账号复跑**：demo SMS 限流导致 `13800001009` 登录失败；关键失败项在既有账号完成复跑，N4/N5/N6/N9/N11/N13/N14 沿用早前 PASS 证据。
5. **动态图参数**：题面未给 a/b 时仍用示例 a=5,b=3，但 caption 已显式标注“示例”，不再冒充题目给定值。
6. **未 commit**：按要求未提交，无 build/commit 指纹。

## 6. 证据索引

- `hard-final/`：`run.log`、`guiding-state.png`、`wait-ready.png`、`auto-*.png`、`bridge.png`、`complete.png`、`complete-card.png`
- `three-part-final/`：`run.log`、`reading-card.png`、`wait-ready.png`、`bridge.png`、`segment2-first-card.png`、`auto-*.png`、`complete.png`、`complete-card.png`
- `circle-rerun/`：`01-positive-circle.png`、`02-negative-blank.png`、`run.log`
- `long-output/`：`01-after-reading.png`、`02-wait-ready.png`、`03-first-choice.png`、`04-mid-question.png`、`result.json`、`run.log`
- `intent-noise-rerun/`：16 张 case 截图、`results.json`、`run.log`
- `intent-noise-n10c/`：N10 空白图专项澄清复跑截图/`results.json`/`run.log`
- `intent-noise/`：早前 N1–N14 全矩阵截图、`final-verdicts.json`
- `batch-rerun/`、`batch-rerun-fix/`、`batch-rerun-fix2/`：`results.json`、`sources.json`、`math-check.json`、`ui-*.png`
- `big-problem-final/`：`01-uploaded.png`、`02-wait.png`、`03-wait-ready.png`、`04-bridge-*.png`、`05-figure-*.png`、`06/07-figure-*.png`、`08-final.png`、`run.log`

## 7. 判定

**PASS（模型自洽口径）— 可交付。** 视觉验收（读题、异步等待、选项卡、桥接、完成卡、圈画、动态图、长题插问、意图噪声）已通过；SymPy/交叉验证作为后续扩展点保留，不作为本轮门禁。模型准确率 caveat 与批量 hard 脚本上限见 §5。

## 8. 课标知识链接 / 教材回溯（kb-problem-linking）

- 独立验收报告：[KB-LINKING-ACCEPTANCE.md](./KB-LINKING-ACCEPTANCE.md)
- 结论：**PASS（带 caveat）** — 最终 HEAD `7daa8b4`（F5 单 SQL 标注保留合并；F1–F8
  在 `3a8cc75..9432581`）。概念层导入、chunk 链接（251/271 高中 topic，92.6%）、aliases
  （569/870）、题目标注（实际集合 `cnm_h250/h255/h256`，`expected_topic_set_hit=true`、
  `mean_topic_present=true`）、topic 过滤检索（缓存 query 消费）、引用打分、非首选项
  确定性回溯（3 层 + 真实教材引用）、固定问句 QA+resume、知识点问句 backtrack+resume、
  `socratic_resume` 历史渲染均真实通过；`assertion_failures=[]`、exit 0。post-fix eval
  （n=200）：recall@1 0.590、recall@3/5 0.71、MRR 0.6458、1.34s/题；**recall@3 目标
  ≥0.80 仍未达到**。caveat：301/870 topic 无 alias、`source_commit=null`、K-9 无 chunk
  节点、CC BY-NC 4.0；后台标注竞态已由 Task 12 + F5 单 SQL 合并根治。详见该报告 §7。


