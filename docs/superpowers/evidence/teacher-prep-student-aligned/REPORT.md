# 教师端备课中心 · 学生端对齐重构验收报告

- 日期：2026-12-04
- 分支：`feat/teacher-prep-student-aligned`
- 基线：`main@0f1e59f`（教师端 Studio 已合并版本）
- 本次最终录像会话：`d25c4077-367d-4a14-a6c1-82e47d18c622`
- 录像：`teacher-prep-full-flow.webm`（约 3 分钟，无配音，1440×900）
- 真实产物：`teacher-prep-final-deck.pptx`（9 页，可打开）、`teacher-prep-final-plan.pdf`（3 页，可打开）

## 1. 本轮范围

1. 首页重构为与学生端一致的品牌/渐变/底部 composer 形态；支持主题输入、真实教材章节选择、首条消息附件。
2. Studio 视觉统一：indigo/violet token、透明渐变背景、卡片圆角/阴影、AI π 头像、composer 范围 chip；去掉重复的 AI 状态标签与悬浮 AI 入口。
3. 右下角真实工具：数学绘图工作台（手绘/函数/几何/手写公式）与教材库（教材、知识库、知识图谱、先修链）。
4. 绘图 → 插入当前 PPT 页 → 交给 AI 补充本页讲解片段；绘图作为真实附件进入 Studio 对话。
5. 教材库真实接入 8100 教材目录/章节原文、8000 `/api/kb/retrieve`、8000 `/api/student/knowledge-graph` 与节点先修链。
6. 教师修改意图改为**增量修订**：把本轮教师文本、图片识别结果、当前蓝图带入投影 prompt；同一 blueprint 行 revision 递增，不再重建 revision=1 的平行蓝图。
7. 教材依据 rail 只展示本轮蓝图实际引用的切片，避免把相邻 5.4.2/5.4.3 混进“本节依据”。
8. 教学设计页新增“生成教案与课件”真实 CTA（`useGenerate`），解决确认后无下一步入口的问题。
9. 编辑器工具条改为不换行、次要操作图标化；composer 限制在画布列内，不再压住右侧属性面板；深度编辑页隐藏全局 Dock。

## 2. 关键代码

- `frontend/src/features/teacher-prep-center/home/PrepHome.vue`
- `frontend/src/features/teacher-prep-center/home/PrepHomeComposer.vue`
- `frontend/src/features/teacher-prep-center/home/TextbookPicker.vue`
- `frontend/src/features/teacher-prep-center/workspace/DeckPane.vue`
- `frontend/src/features/teacher-prep-center/workspace/useDrawingInsert.ts`
- `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactDesignTab.vue`
- `frontend/src/features/teacher-prep-center/workspace/conversation/ChatComposer.vue`
- `frontend/src/components/teacherV3/TextbookLibraryPanel.vue`
- `services/teacher-platform/app/teacher_prep/blueprint/prompt.py`
- `services/teacher-platform/app/teacher_prep/blueprint/projector.py`
- `services/teacher-platform/app/teacher_prep/conversation/handler.py`
- `services/teacher-platform/app/teacher_prep/conversation/views.py`

## 3. 测试与构建

| 检查 | 结果 |
|---|---|
| 后端全量单测 `pytest tests/unit -q` | **1411 passed, 18 skipped**（修改前基线 1411；新增增量 prompt 测试后定向 24 passed） |
| 前端全量单测 `pnpm test` | **125 files / 1241 tests passed** |
| `pnpm typecheck` | 通过 |
| `pnpm build` | 通过 |
| Black 26.10.1（改动 Python 文件） | 通过 |
| 真实浏览器链路 | 通过（Playwright，教师账号 13800001007） |
| PPTX 打开检查 | 通过：9 slides，`python-pptx` 可读，文件 99,547 bytes |
| 教案 PDF 打开检查 | 通过：PDF 1.4，3 pages，文件约 10 KB |

## 4. 最终真实链路

录像会话 `d25c4077-367d-4a14-a6c1-82e47d18c622` 的数据库事实：

- 蓝图：`301c4727-0a2a-4264-a283-1b0fa92d7012`，**confirmed，revision 4**。
- PPT deck：`f2f86633-7e97-4920-af46-1a120d6ef041`，**revision 4**，10 pages。
- 教案：revision 2，examples 含原例1 + 补充同类例题。
- 第 7 页（`slide-06`）持有教师手绘图资产 `6218110a-e61b-40f2-b146-e4b8c35b5d30`，并含 AI 生成的“结合手绘图讲解”片段。
- 消息 9：上传 `question-upload.png` 并请求补充同类例题；消息 11 蓝图确认卡；消息 14/16 为提问式评价，未再触发整包重投影。

视频步骤：

1. 登录 → 首页主题输入 → 新建会话。
2. 选真实教材《人教A版 · 2019 · 高一 · 必修第一册》→ 5.4.1 章节 → 蓝图确认。
3. 教学设计 CTA 生成课件/教案 → PPT 预览。
4. 教材库：知识图谱搜索“正弦”→ 自动展示节点先修链 → 引用到对话。
5. 上传题目图片 → 要求补充同类例题与解题思路 → 确认新蓝图 → 同步到 PPT/教案。
6. 打开 PPT 编辑器 → 选择例题页 → 绘图工作台手绘曲线 → 插入当前页。
7. 点击“发给 AI”：真实调用 deck `/regen` 补本页讲解片段 → 绘图附件进入 Studio composer → 发送。
8. 继续以提问方式和 AI 讨论例1讲法。
9. 最终 PPT（第 7 页可见手绘图 + AI 片段）、PPT 全屏预览、完整教案编辑器预览。

## 5. 内容质量修复与验证

初始独立内容审计发现并已处理：

- 上传题“补充同类例题”原先只落话术，蓝图/PPT 没有新例题。现在教师文本 + 视觉识别结果进入投影 prompt，最终蓝图/教案/deck 均出现补充例题。
- 修改请求原先会新建 revision=1 蓝图并丢内容。现在复用同一 blueprint 行，revision 递增；最终会话 revision 4，旧例1与流程保留。
- 教材依据原先 18 条混入 5.4.2/5.4.3。现在只投影本轮蓝图实际引用，最终证据 rail 为 6 条左右且与本节相关。
- 绘图原先只作为 asset 挂在当前页，AI 不产生本页文字。现在“发给 AI”先调用真实 deck regen，把讲解片段写回当前页；已验证第 7 页内容与 asset 同时存在。
- 教学设计页确认后无生成入口；新增真实 `GeneratePanel` 入口并验证生成。

## 6. 视觉验收

- 独立视觉审查（初版）评分 6/10，指出：编辑器工具条竖排、composer 压右栏、重复发布入口、Dock 压属性面板、教材库章节只有编号、800 首页标题断行、知识图谱空白过大。
- 已修复：工具条不换行 + 次要操作图标化；composer 限制在画布列；删除重复实心 CTA（保留图标级发布入口）；深度编辑隐藏 Dock；教材库显示完整章节名并自动预览第一段；KG 自动选中首条并展示先修链；800 首页标题单行、入口描述不再断词。
- 复核截图见 `current-*.png`。编辑器第 7 页可见手绘曲线与 AI 讲解；教案编辑器为完整文档，不是只读摘要卡。

## 7. 已知限制 / 未完成项

1. **PPTX 导出 UI 状态竞争**：8200 实际已生成并通过 QA（9/9 页，`openable.opened=true`，99,547 bytes），但导出对话框在部分重试后仍保留上一次 `p3 overflow` 错误，未及时切换为“下载文件”。本次通过带教师 Bearer 的 8200 artifact content 端点取得真实 PPTX。该 UI 状态刷新问题未修复，属于非阻塞但应跟进。
2. 为通过导出 QA，最终导出前通过真实 deck patch 将第 4 页（`slide-03`）由 image-focus 精简为 concept 单要点；因此**导出 PPTX 是 9 页版本**，与录像中 10 页编辑态 deck 不是逐页完全相同。视频与导出产物都真实，但不是同一 revision。
3. 手绘图是教师自由绘制的示意曲线，不是参数化函数对象；AI 讲解把它当作教学示意图使用，未生成可拖参数 `math_object`。绘图工作台的函数模式本身可产生结构化函数，但“插入 deck 后转 math_object”仍未实现。
4. deck 仍有重复/偏填充页（例如“例题精讲”与“例1与图象变换”内容重叠）；本轮未做 deck 级去重/重排。
5. 800px Studio 采用“展开成果”切换，不是三栏同时可见；这是当前响应式取舍。
6. 录像无配音；浏览器控制台在早期试录出现 429，最终录像无 console error。

## 8. 交付判断

主链路——真实教材/KG 引用、上传题补充例题、绘图插入、AI 本页讲解、完整教案预览、真实 PPTX/PDF 产物——已完成并有证据。

由于第 7 节第 1/2/4 项仍存在，**不宣布 `FINAL COMPLETE`**；当前状态为“主链路验收通过，产物/导出 UI 与 deck 去重仍需一轮收口”。

---

# Round2 追加验收（2026-12-04）

- 分支：`feat/teacher-prep-round2`（基线 `main@4958eb6`）
- 设计/计划：`docs/superpowers/specs/2026-12-04-teacher-prep-round2-design.md`、`docs/superpowers/plans/2026-12-04-teacher-prep-round2.md`
- 证据目录：`docs/superpowers/evidence/teacher-prep-student-aligned/round2/`
- 录制稿：`round2/DEMO-PATH.md`

## 9. 本轮范围

1. **Studio 绘图 → 图片附件 → Agent 插入**：自由画布 / 手写公式笔迹 / 立体几何 / 构图导演 / 函数图统一导出 PNG；插入后进入 composer 附件，教师用自然语言指定页码，`POST /prep/conversations/{sid}/drawing-insert` 确定性改 deck，不经过 LLM patch。
2. **PPT 编辑器直插**：保留“插入当前页”；修复重复上传同一张图触发唯一约束 500；修复 `add_asset` 重复；按渲染层“每页 1 张资产”的既有不变量改为确认后替换，避免不可见图层。
3. **教案图示**：`LessonPlanSpec.figures`（additive）；从 deck 复制字节到教案前缀；教案编辑器“同步图片”幂等追加；图带在五列教学过程表之外；PDF 真实嵌入图片。
4. **高考真题库**：8100 只读代理 8000 `question_bank`（901 道学生可见题），不复制全量题；支持检索、详情（KaTeX）、按需导入教师题库。
5. **上一轮遗留**：导出轮询瞬时错误退避重试；导出对话框真实切换“导出完成/下载文件”；PPT 投影按归一化题干跳过流程页已用例题，减少“例题精讲”重复页。

## 10. 代码

- `services/teacher-platform/app/teacher_prep/conversation/drawing_insert.py`
- `services/teacher-platform/app/teacher_prep/conversation/router.py`
- `services/teacher-platform/app/teacher_prep/conversation/attachments.py`
- `services/teacher-platform/app/teacher_prep/specs/lesson_plan_schema.py`
- `services/teacher-platform/app/teacher_prep/specs/lesson_plan_figures.py`
- `services/teacher-platform/app/teacher_prep/specs/doc_render.py`
- `services/teacher-platform/app/teacher_prep/specs/projector.py`
- `services/teacher-platform/app/tasks/jobs/export_artifact_v2.py`
- `services/teacher-platform/app/ppt_v2/api/router.py`
- `services/teacher-platform/app/domains/bank/real_exam_router.py`
- `frontend/src/components/mathx/draw/{DrawBoard,HandMode}.vue`
- `frontend/src/components/mathx/director/GeometryDirector.vue`
- `frontend/src/features/teacher-prep-center/workspace/useDrawingInsert.ts`
- `frontend/src/features/teacher-prep-center/workspace/PrepWorkspace.vue`
- `frontend/src/features/teacher-prep-center/workspace/plan/{PlanDocument,PlanToolbar}.vue`
- `frontend/src/features/teacher-prep-center/workspace/LessonPlanPane.vue`
- `frontend/src/pages/teacher-v3/RealExamBankView.vue`
- `frontend/src/api/teacherV3.ts`
- `frontend/src/router/index.js`

## 11. 测试与构建

| 检查 | 结果 |
|---|---|
| 后端全量单测 `pytest tests/unit -q` | **1428 passed, 18 skipped**（含手写识别/同图上传幂等回归） |
| 前端全量单测 `pnpm test` | **129 files / 1302 tests passed** |
| `pnpm typecheck` | 通过 |
| `pnpm build` | 通过 |
| 真实浏览器链路（Playwright/msedge，1440×900） | 通过；acceptance 1 次导出 409（revision 过期）由 UI 刷新后重试成功；修复后定向复测 sync 200 / export 200，无 409 |
| 教案 PDF | 5 页，5 张嵌入图片，299,488 bytes，可打开 |
| 真题库 | 列表 901 题；详情/导入 API 200 |

浏览器验收 JSON：`round2/round2-acceptance.json`；视觉补拍：`round2/round2-visual.json`。

GitHub CI：Frontend Typecheck/Test/Build 与 Protocol Consistency 通过；`Backend Lint` 在 `services/api` 的 10 个既有文件上失败（`main@4958eb6` 同样失败，属学生端未格式化文件），本 PR 未触碰这些文件。

## 12. 本轮真实链路与证据

1. 自由画布画曲线 → 插入课件 → composer 出现 `drawing.png` 附件与预填提示（`r2-02`）。
2. 发送“请把这张图插入到第 9 页「练一练」” → `drawing-insert` 200 → 对话回复“已把绘图插入第 9 页…” → deck v16（`r2-03`）。
3. 手写公式笔迹 → 图片附件（`r2-04`）；构图导演真实渲染正方体截面 → 图片附件（`r2-05/06`）；函数图 → 图片附件（`r2-07`）。
4. PPT 编辑器第 9 页 → 绘图 → 直插成功 → 页面出现曲线（`r2-08/09`）。
5. 教案编辑器“同步图片” → 图带 5 张图，`naturalWidth=1280` 真实加载；同步同时移除 1 张被替换旧图（`r2-10/23`）。
6. 导出教案 PDF → 界面显示“导出完成”并给下载按钮（`r2-12`）；最终 PDF 5 页含 5 图（`teacher-prep-round2-plan-after-reconcile.pdf`）。
7. 高考真题库 901 题 → 详情弹层（题干/选项/答案/解析 KaTeX）→ 导入教师题库（`r2-13/14/15/20`）。
8. 响应式 1440/1280/800：题库列表与详情弹层均无溢出（`r2-16..22`）。

## 13. Round2 已知限制

1. 手写公式“识别为公式”已接统一视觉网关（deepseek profile → deepseek-flash），真实浏览器识别验证通过：手写 × → `	imes`，MathField 可审查后插入；服务失败时 UI 显示产品化错误，不返回假 LaTeX。
2. 课件渲染层每页只展示 1 张资产（既有不变量）。本轮改为“确认后替换”，不再追加不可见图层；旧资产记录保留但不显示。
3. 教案 figures 同步会移除“源页仍存在但图片已被替换”的旧图；源页被删除时保留（复制字节、防 deck 删除失联的设计取舍）。
4. 真题解析来自上游题库原文，个别公式定界符不完整时按 KaTeX 容错渲染；未清洗上游文本。
5. 录制稿使用已有会话 `d25c...`，其中第 8 页“例题精讲”与第 10 页仍可能显得重复；新一轮生成已加入例题去重，但旧会话不会自动重排。

## 14. Round2 交付判断

本轮三项用户点名改造——绘图工作台的立体几何/手写公式/构图导演可用、绘图以图片附件进入会话并由 Agent 真实插入、题库接入学生端高考真题底座——全部完成真实链路验收。导出旧错误与重复绘图 500 也已修复。

仍不宣布 `FINAL COMPLETE`：旧会话 deck 仍有重复页；这些已明确记录为非阻塞限制。

## 15. 手写公式真实识别接入（2026-12-04 追加）

- 复用 `LlmGateway.vision`；`active_profile=deepseek` 时解析到 `deepseek-flash`，未新建第二套 OCR/RAG/模型网关。
- 前端把原始笔迹坐标 `[[[x,y],...],...]` 发给 `POST /api/teacher-v3/draw/hand-recognize`；后端栅格化为白底黑线 PNG（960×480），再调用视觉模型。
- SSE 序列：`meta` → `recognizing` → `result {latex, confidence, model}` → `done`；失败返回产品化 `error`，绝不返回假 LaTeX。
- 识别结果只进 MathField 审查（标签「视觉模型识别 · deepseek-flash · 请核验」），不直接落库/入课件。
- 测试：`tests/unit/domains/test_hand_recognize.py` 10 passed；`tests/contract/test_sse_sequences.py` 手写识别 3 passed（成功/供应商失败/非法笔迹）；前端 `v3Draw.test.ts` 38 passed。
- 真实调用（本机 8100，DeepSeek 额度恢复后）：`meta → recognizing → result {latex:"\times", confidence:0.95, model:"deepseek-flash"} → done`；浏览器截图 `r2-24-hand-ocr-real-success.png`，`hand-ocr.json`。
- 真实失败态仍保留证据：`r2-24-hand-ocr-real-402.png`（额度不足时 UI 显示产品化提示，无假结果）。
- 边界：当前真实调用验证的是简单手写 ×；复杂多符号公式仍需教师逐项核验。
