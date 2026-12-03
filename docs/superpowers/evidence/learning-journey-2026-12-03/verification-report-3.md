# 天津卷盲测复核 · 课堂链路（2026-12-04）

## STATUS

课堂链路 P0/P1 修复完成；自动化、真实浏览器音色/图形/完整视频均已复核。该结论只覆盖本轮天津卷课堂链路，不代表 M5 全量发布门通过。

## SCOPE

- 原题：2026 天津卷双曲线，`x²/a² − y²/b² = 1`，左焦点 F、右顶点 A、`|FA|=|FP|`、`∠FAP=30°`，求离心率。
- 本轮只复核：真题优先变式、双师课堂题目/答案一致性、课堂与知识卡图形、课堂音色、课堂链路视频。
- 不重测已稳定的引导链路（仅验证其收口能推进旅程）。

## CHANGED

| 问题 | 修复 |
|---|---|
| 课堂页漂移成其他函数 | 每页 prompt 强制「本课唯一题目」+「本课权威解答」；`journey_problem_drift` 与 `solution_mismatch` 进金标门 |
| 课堂图形差：双曲线只剩三角形/坐标退化 | 后端从 `geometry_claims.conic` 确定性补曲线、裁剪 ±10 视窗；前端 `FigureConicInteractive` 改为 `x=±a·cosh t, y=b·sinh t` 真双支参数化，拖拽按主轴切换分支 |
| 课堂音色难听且会变 | 后端只保留 Edge `zh-CN-XiaoxiaoNeural`，删除 SiliconFlow 备用通道；前端删除两套音色下拉，固定显示「晓晓（清纯女声·已固定）」 |
| 变式不是真题/无图 | 题库优先：`_find_real_exam_variant()` 检索 `question_bank scope=student` 选择题，返回官方答案/解析/来源/图片；未命中才 AI 生成 |
| 教材引用只有文字 | `resolve_chunk_images()` 从授权切片 `batches/{batch_id}/images` 解析真实配图，随 citation 下发 data URI |
| 学生看过答案后旅程卡死 | TA `revealed` 也落终态；`advance_after_guided` 接受 `completed/revealed`；主流程在两种终态都推进旅程 |
| 模型播种的中间等式与学生解法不一致，永远无法收口 | 完成闸门新增：学生写出权威最终答案且已有进展时，允许一个未覆盖里程碑；长推导（≥20 字符）可跨过多个中间等式差异 |

## VERIFIED（自动化）

| 命令 | 结果 |
|---|---|
| `pytest tests/test_classroom_problem_consistency.py` | 11 passed |
| `pytest tests/test_learning_journey_service.py tests/test_journey_*.py tests/test_classroom_problem_consistency.py tests/test_teaching_agent_fact_recording.py` | 111 passed |
| `pytest tests/test_teaching_agent_state.py tests/test_teaching_agent_engine.py tests/test_teaching_agent_scenarios.py` | 51 passed |
| `pnpm test` | 126 files / 1288 tests passed |
| `pnpm typecheck` | passed |
| `pytest` 12 文件（journey/classroom/TA，最终轮） | 164 passed |

## 真题优先变式证据

- `tianjin/40-journeySubmit.json`：变式来源 `高考真题 · 2024全国甲卷（文科）`，题干为焦点 `(0,4),(0,−4)`、点 `(−6,4)` 的真实选择题，选项 A4/B3/C2/D2√2；学生选 A 后返回「回答有误」与官方详解（正确答案 C）。
- `tianjin/39-journey.json`、`41-journey.json`：变式卡在作答前不含 `answer/analysis`，提交后才出现解析。

## 题库地基

- 来源、许可证、固定 commit、导入命令：`foundation/question_bank/README.md`。
- 当前隔离库：980 题（901 student + 79 pending_qa；选择 589 / 填空 164 / 解答 227；带图 79，全部 pending_qa）。
- 学生端只检索 `scope=student`；79 道 GAOKAO-MM 带图题在质检前不对学生可见。

## 浏览器运行态

- TTS（`classroom-runtime/classroom-verify.json`）：真实点击播放后请求 `voice=xiaoxiao`，HTTP 200 `audio/mpeg`，21,456 bytes，magic `fff364`；设置菜单显示「晓晓（清纯女声·已固定）」，无音色下拉（仅语速下拉）。
- 单独端点：`tts-xiaoxiao-runtime.mp3` 21,168 bytes，3.53s，24kHz mono MP3。
- 2D 图形：`classroom-runtime/classroom-verify.json` 在课堂第 2–5 页均检测到 2 条曲线路径，首点 x=48.3 / 397.7（左右支完全分离）；`consoleErrors=[]`。`video/stills/05-classroom-conic.png` 可见渐近线、F₁/F₂/P、焦半径与定义式读数。
- 视频：`video/journey-full-chain.mp4`，3:14.88，1440×900，5.4MB；覆盖标题 → 引导完成 4/4 → 课堂 8 页（含 2D 圆锥曲线）→ 完成返回 → 2024 全国甲卷真题变式 → 判答 → 报告。干净 run 无课堂重试卡；旅程于 17:01:36 完成。
- 关键静帧：`video/stills/00-title.png`、`01-guided-complete.png`、`03-variant-real-exam.png`、`05-classroom-conic.png`、`02-report.png`。

## 已知限制

- TA 里程碑的 `required_facts` 仍由模型播种，可能与学生的合法解法不同；本轮用「权威最终答案 + 完整推导」闸门兜底，未做符号等价校验。
- 79 道带图真题仍在 `pending_qa`，学生端暂不可见；图片支持已实现，但未做抽样质检放行。
- 视频为无配音录屏；TTS 仅单独验证端点与固定音色，不在视频中播放。
