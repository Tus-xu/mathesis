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
