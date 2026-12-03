# 天津卷课堂链路 · 最终报告（2026-12-04）

## STATUS

**本轮课堂链路 COMPLETE**（真题变式 / 课堂一致性 / 音色 / 2D 图形 / 完整视频）。
不是 M5 全量发布门通过，也不宣称掌握度或全题库质检完成。

## SCOPE

- 原题：2026 天津卷双曲线离心率题。
- 复核：引导收口 → 个性化课堂 → 返回 → 真题变式 → 判答 → 报告。
- 改动集中在 `services/api/app/domains/classroom/`、`services/api/app/gateway/journey_practice_router.py`、`services/api/app/skills/socratic_solver/teaching_agent/`、`services/api/app/services/learning_journey.py`、学生端 `DualView` / `JourneyStatusCard` / `FigureConicInteractive`。

## CHANGED

- 课堂每页注入唯一原题 + 权威解答；新增 `problem_drift` 与 `solution_mismatch` 门。
- 修复 `solution_mismatch` 分式规范形误判（`\frac{4}{3}` → `((4)/(3))`），合法的 `e=4/3` 不再被误判。
- 课堂失败页自动重试一次，避免单页空返回把整课卡在 `classroom_pending`。
- 2D `FigureConicInteractive` 改为真双支参数化；拖拽按主轴切换分支；后端从 `geometry_claims.conic` 补曲线并裁剪视窗。
- 音色唯一固定为 Edge `zh-CN-XiaoxiaoNeural`；删除 SiliconFlow 备用与前端音色下拉。
- 真题优先变式：`_find_real_exam_variant()` 先查 `question_bank`，官方答案/解析/来源/图片；未命中才 AI 生成。
- 教材切片图片随 citation 下发（`resolve_chunk_images`）。
- TA `revealed` 落终态并推进旅程；最终答案 + 完整推导可跨过模型播种的中间等式差异（含 `\frac43` 紧凑写法）。

## VERIFIED

| 项 | 结果 |
|---|---|
| 后端 journey/classroom/TA 12 文件 | 164 passed |
| 后端全量 `pytest tests` | 未完成：进程在非本轮用例处长时间无进展，已停止；以 targeted 164 为准 |
| 前端全量 | 126 files / 1288 tests passed |
| 前端 typecheck / build | passed（build 21.03s） |
| 课堂 TTS 运行态 | `voice=xiaoxiao`，200 `audio/mpeg`，21,024 bytes，`consoleErrors=[]` |
| 2D 图形运行态 | 第 2–5 页各 2 条路径，首点 x=48.3 / 397.7（左右支分离） |
| 真题变式 | 2024 全国甲卷（文科）真实选择题，官方答案 C；错答后出现详解 |
| 完整视频 | `video/journey-full-chain.mp4` 3:14.88，1440×900，5.4MB |

## EVIDENCE

- 视频：`video/journey-full-chain.mp4`；静帧 `video/stills/`。
- 运行态：`classroom-runtime/classroom-verify.json`、`01-voice-fixed.png`、`02-tts-playing.png`、`03-conic-page-*.png`。
- 真题变式：`tianjin/40-journeySubmit.json`（2024 全国甲卷，答案 C）。
- 题库地基：`foundation/question_bank/README.md`（980 题；901 student + 79 pending_qa）。
- 详细复核：`verification-report-3.md`；验收矩阵新增 PR-16–PR-20。

## FAILURES / 未覆盖

- 79 道 GAOKAO-MM 带图题仍 `pending_qa`，学生端不可见。
- TA 里程碑 `required_facts` 仍由模型播种；本轮用最终答案 + 完整推导兜底，未做符号等价引擎。
- 课堂第 1 页 `needs_review`（缺结构化断言）、部分非 conic 几何页仍走 3D 引擎；不影响本轮金标门与 2D 圆锥曲线页。
- 12 题多领域矩阵、移动端/读屏、多 worker/SLO 未在本轮执行。

## NEXT INTERNAL ACTION

1. 对 `pending_qa` 带图题做抽样答案质检后分批放行。
2. 用 12 题矩阵复跑课堂链路，重点覆盖非 conic 几何页的 3D 图形质量。
3. 全量后端套件与 build 结果回填本报告。
