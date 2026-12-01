# 教师端对话式备课 Studio · 实施与验收报告（2026-12-01）

## STATUS

**本轮垂直切片已实现并完成真实链路验证；不等于 FINAL COMPLETE。** 工作区视觉/交互、图片附件、真实生成与导出、发布审阅已落地；真实产物 P1（渲染静默丢条目、页数不一致、列表双重编号）已修复并重新导出验证。仍存在 8000 两阶段审批缺口、1024 知识库未接入、真盲测隔离未建立。**未 push、未创建 PR。**

## SCOPE

- 分支：`feat/teacher-conversational-prep`（基于 `fcc4556`）。
- 仅教师端：`frontend/src/features/teacher-prep-center/**`、`services/teacher-platform/**`、证据/设计文档；未改学生端、科研端、平台 Shell（`TeacherV3Layout`/`teacher-v3.css`/`router/index.js`）与 8000 服务。
- 未做：1024 RAG/KG 接入、8000 两阶段审批、对话内页 patch 提案/确认、批量/移动端/深色。

## CHANGED（提交）

| 提交 | 内容 |
|---|---|
| `347b23f` | 教师平台新增 DeepSeek 官方 profile（deepseek-flash，含 vision；thinking 默认关） |
| `8e69c0e` | Studio 设计书与 S1-S7 实施计划 |
| `66093de` | Studio 分栏骨架与四页签壳层（S1） |
| `2339bab` | ppt_v2 AI 适配器跟随 DeepSeek profile + PG ai_runs（S5） |
| `bb3f5f9` | 发布审阅精确 revision/hash 复核 + 教案 DOCX 导出（S6） |
| `1fd7be1` | 对话图片附件后端 + vision 分析（S4） |
| `d724839` | 教材导入派生册次/修复既有元数据（6 册可区分） |
| `e8457ee` | 四页签接真实课件/教案/教学流程/教材依据（S2） |
| `2e59445` | 对话内真实进度/页预览、当前引用、列内 composer（S3） |
| `ef4a17f` | 消息读取时附件短期签名 URL |
| `de5737f` | 顶栏「发布课堂」主操作 |
| `97e5f07` | 附件 UI（上传/粘贴/拖拽/识别/刷新恢复，S4） |
| `8e7c078`、`656d726`、`1f77d79` | 窄屏 Dock 避让、Dock 安全区、测试 env 隔离 |
| `0204f2d` | 实施/验收报告与证据清单 |
| `0fabb3c` | 独立视觉审查 P1 修复与证据重拍 |
| 本次提交 | P1 产物完整性修复：LayoutFitError 全量落位、列表续页拆分、8200 引擎版本幂等键、发布审阅渲染页/逻辑页、重新导出验证 |

## VERIFIED（真实链路，非 mock）

环境：5176 Vite；8000 API；8100 教师平台；8200 PPT Studio（Redis 7/6380 + worker）；8201 Presenton（Windows PowerPoint COM）；MinIO 9000；Postgres 54329（`teacher_platform`/`ppt_studio_v2`/`math_arena`）。

1. **蓝图（DeepSeek）**：会话 `b541dc5e…` 选 5.4.1 后生成 7 环节蓝图、18 条真实教材 evidence；`ai_runs feature=teacher_prep_blueprint model=deepseek-flash`。
2. **双投影**：`project_specs(kinds=lesson_plan,deck)` 生成 11 页 deck + LessonPlanSpec；`ai_runs` 无虚假调用。
3. **逐页 enrich**：10 页真实进度事件（`progress` 4→10/10），15s 完成；`ai_runs feature=ppt_v2_enrich` 10 条、均 `deepseek-flash`；页 elements/source_refs 落库。
4. **图片附件 + vision**：上传 900×600 三角函数图 → 消息附件 `analysis_status=done`，分析含题干/LaTeX/图形/备课意图/不确定点；`ai_runs feature=teacher_prep_attachment model=deepseek-flash`；刷新后签名 URL 仍可渲染（`message_view` 读取时重签 600s）。
5. **PPTX 导出**：8100→8200→8201 生成 `exported-deck.pptx`（108,789 bytes），python-pptx 解包 12 页/208 shapes/可编辑文本；QA 曾拦截 p11 overflow，单页 regen 后 p0/p1=0。
6. **教案 DOCX**：`exported-lesson.docx`（39,709 bytes），python-docx 读出 17 段，含教学目标/重难点/教学过程/板书设计。
7. **发布审阅**：`GET /publish-review` 返回 deck v2·10 页·sha、plan v1·sha、课堂状态与 warnings；浏览器对话框真实渲染，无班级时发布按钮禁用（未伪造提交）。
8. **Studio 浏览器矩阵**：1440×900、1672×941（右栏 558px）、1280×900（418px）、800×900（抽屉开合）；每档 `navHit=true`、`scrollW==clientW`、composer 左缘 232 > 侧栏 216；console/network 0 错误（除重复登录 OTP 429 测试噪声）。教师紫气泡 `rgb(80,65,232)`、附件卡在气泡内、真实页/缩略图/四页签/当前引用均可见。

## 单元/构建门

- 前端：`pnpm exec vitest run test/teacher-prep-center test/guided-v4-cards.test.ts test/teacher/router.test.ts` → **61 passed**；`test/teacher-prep-v2` 回归 **248 passed**；`pnpm typecheck`、`pnpm build` 通过。
- 后端：`tests/unit` → **1405 passed, 18 skipped**（机器 `.env` 新 key 泄漏已隔离修复）。`tests/contract` 需要独立 8100/测试库/成员夹具，本机 **37 failed/9 errors**，不冒充通过。

## EVIDENCE（主要文件）

- 截图：`S2-real-{ppt,plan,classroom,materials}.png`、`final-1672b-*`、`final-1280b-*`、`final-800b-*`、`final-attachment-{bubble,analysis}.png`、`S4-*.png`、`S6-publish-review.png`、`S1-*.png`。
- 证据 JSON：`S2-real-evidence.json`、`S4-evidence.json`、`S6-publish-review-evidence.json`、`final-*-evidence.json`、`S3-checks.json`。
- 产物：`D:/zxsy教师端PPT+教案生成改造方案/evidence-scripts/exported-deck.pptx`、`exported-lesson.docx`、`trig-question.png`。
- P1 修复后真实产物：`export-r5-1.5.1.pptx`（15 页 / 118,404 bytes / sha256 `28d87f12…`）；发布审阅 `P1-publish-review-15-11.json`（15 渲染页 / 11 逻辑页）。
- P1 修复后真实 PPT 页图：`fixed-p04-five-points.png`、`fixed-p08-derivation-cont.png`、`fixed-p10-derivation.png`、`fixed-p11-example.png`、`fixed-p14-list.png`（取自 8201 引擎 1.5.1 的逐页产物）。
- 修复前页图（保留对照）：`services/ppt-studio-v2/data/artifacts/pages/3049182d…png`（p11）、`7faf8aac…png`（p4）。

## FAILURES / 已知缺陷

1. **P1 渲染静默丢条目 / 页数不一致 / 列表双重编号——已修复（2026-12-01）**：
   - 根因一：presenton `prim_definition`/`prim_derivation`/`prim_takeaway`/`prim_prompt` 等版式按固定高度循环落位，放不下时静默丢弃剩余条目，QA 不检查条目覆盖。
   - 根因二：8100 polish 只按“视觉页”拆续页，没有按列表容量拆页，导致 10 逻辑页 / 12 渲染页并存，发布摘要按逻辑页显示。
   - 根因三：8200 generate 作业只按 deck_id 去重；渲染器升级后同 deck 的已完成作业被永久复用，引擎版本的页级 checkpoint 失效检查没有机会执行——真实表现为升级后重新导出仍得到升级前的字节（118,453 bytes 完全相同），双重编号 `1. 1.` / `5. 1.` 继续存在。
   - 修复：presenton 新增 `LayoutFitError` + `_fit_list`（全部条目落位或显式 422，绝不静默丢；已有 `_strip_no` 防重复编号）；8100 `deck_polish._LIST_PAGE_CAP` + `_split_dense_list_pages` 生成 `*-listcont` 续页；8200 页数预算 12→16；8200 generate 幂等键改为 `deck_id + 引擎版本`；发布审阅同时返回 `pages`（渲染页）与 `logical_pages`（逻辑页），前端明示「含版式续页」。
   - 新证据：`export-r5-1.5.1.pptx`（15 页，118,404 bytes，sha256 `28d87f12…`，全部「五个关键点」5 条齐全，无 `1. 1.`/`5. 1.` 双重编号）；`fixed-p04-five-points.png`、`fixed-p10-derivation.png`、`fixed-p11-example.png`、`fixed-p14-list.png`；发布审阅 API 返回 15 渲染页 / 11 逻辑页（`P1-publish-review-15-11.json`）。
2. **8000 两阶段课堂审批缺失**：本轮只有 8100 审阅摘要 + revision/hash 复核 + 前端显式确认；8000 `prepare` 后仍自动 confirm+publish（`courseware.py:1001-1002,1065`），无审批令牌。测试账号无 8000 班级成员关系，发布按钮禁用，未做真实学生可见性验证。
3. **1024 RAG/KG 未接**：教师仍用 `textbook_v2`（已从真实 793 chunk 恢复，ACTIVE）；未伪造 citation；共享 1024 的 ACL/HTTP 契约未满足，D3 未完成。
4. **对话内页 patch 未闭环**：页上下文/引用/预览已具备；聊天直接改页仍走既有编辑器/单页 regen（提案→应用），未在消息流内完成提案/确认。
5. **真盲测未建立**：同一机器/同一会话执行实现与验收；视觉审查可由独立图像 Reviewer 完成，但 G3 技术隔离不成立，不能称“盲测通过”。
6. **契约测试环境不绿**：需要独立 8100/测试库/成员夹具，本机失败不计入本轮；不得包装为全量通过。
7. **附件分析展示**：识别结果按纯文本展示 LaTeX（未走 KaTeX），P2；教师气泡内附件卡片在 800px 下图片较宽，可滚动查看。
8. **Enrich 溢出**：内容过密页会被 8200 QA 拦截（p11 overflow），本轮以单页 regen 解决；生成端尚未内置密度约束/自动收敛。
9. **测试登录频控**：重复取证时出现 OTP 429 console error（仅测试环境；不影响产品链路）。

## VISUAL（本会话逐图复核）

| 图片 | 视口 | 观察 | 判定 |
|---|---|---|---|
| `S2-real-ppt.png` | 1440×900 | 侧栏完整、四页签、真实页/缩略图/修改摘要、紫气泡附件、composer 左列 | PASS |
| `S2-real-plan.png` | 1440×900 | 六章标题+摘要真实、v1、页脚编辑器入口 | PASS（摘要 2 行截断符合设计） |
| `S2-real-classroom.png` | 1440×900 | 6 环节时间轴、时长合计 45 分钟、真实摘要 | PASS |
| `S2-real-materials.png` | 1440×900 | 真实教材/章节/18 条 evidence（locator+snippet） | PASS（LaTeX 以原文展示，P2） |
| `final-1672b-ppt.png` | 1672×941 | 右栏 558px、四页签/翻页/缩略图、无横向滚动 | PASS |
| `final-1280b-ppt.png` | 1280×900 | 右栏 418px、标题/页/缩略图可读；第三缩略图部分裁切（可横滚） | PASS（P2） |
| `final-800b-ppt.png` | 800×900 | 抽屉关闭、composer 避让 Dock、侧栏 216 可命中 | PASS（占位文案截断 P2） |
| `final-800b-drawer-open.png` | 800×900 | 抽屉覆盖内容区不覆盖侧栏，收起入口/页/缩略图可用 | PASS |
| `final-800b-drawer-closed.png` | 800×900 | Escape 后内容恢复、焦点可见 | PASS |
| `final-attachment-bubble.png` | 1440×900 | 紫底白字教师气泡内真实图片/文件名/已识别/查看结果 | PASS |
| `final-attachment-analysis.png` | 1440×900 | 识别结果五段（题干/公式/图形/意图/不确定），低信任提示 | PASS（LaTeX 原样展示 P2） |
| `S6-publish-review.png` | 1440×900 | 真实 deck v2 · 14 渲染页（10 逻辑页，含版式续页）/sha、plan v1、课堂状态、无班级时禁用提交；目标会话 15/11 见 API JSON | PASS |
| 修复前 8200 页图 p11/p4 | 1280×720 | 真实可读、无溢出；knowledge_card 条目静默截断（5→3、5→2） | FAIL（P1，已修复，保留对照） |
| 修复后 8201 页图 p04/p10/p11/p14 | 1280×720 | 五个关键点 5 条齐全；推理 8 步、例题 12 步、续页 5 步全部落位；编号 1-12 无 `1. 1.` 双重；无文本溢出 | PASS（内容完整性） |

几何：四档 `navHit=true`、`scrollW==clientW`、composer 左缘 232>侧栏 216；console/network 无业务错误（重复 OTP 429 为测试噪声）。独立图像 Reviewer 的报告见 `VISUAL-REVIEW.md`（若存在；本表为本会话人工复核，不能替代独立盲审）。

## 独立视觉审查与修复回应

独立图像 Reviewer 报告见 `VISUAL-REVIEW.md`（P0=0 / P1=9 / P2=13，审查时总体 FAIL）。收到报告后已完成以下修复并重拍证据：

| Reviewer P1 | 处理 | 新证据 |
|---|---|---|
| 教材依据暴露 `##`/`$...$`/locator/英文标签 | 中文 kind、`cleanInlineSlice`+KaTeX、重复标题剥离、「查看出处」折叠 locator | `final2-1440-materials.png`、`final3-800-materials-drawer.png` |
| 识别结果展示错乱 LaTeX、底部被裁 | KaTeX 渲染清洗后的分析；分析卡 260px 内滚 | `final-attachment-analysis.png` |
| 800px 课时标题消失/截断 | Studio 左栏副标题显示「课题 · 第 N 课时」；抽屉头显示课程标题；抽屉铺满内容区 | `final3-800-ppt-drawer.png`、`final3-800-materials-drawer.png` |
| 800px 证据与文件名不符 | 截图脚本在窄屏先展开成果抽屉再截每页签 | `final3-800-{ppt,plan,classroom,materials}-drawer.png` |
| 发布审阅课时错位/旧蓝色 | 等当前会话加载后再打开；主按钮改紫 `#5041e8`；警告色 `#b45309` | `S6-publish-review.png`（背景 5.4.1，紫色主按钮） |
| 关键警告/识别色/占位对比度 | 警告 `#b45309`、已识别 `#15803d`、placeholder `#6b7280` | 上述截图 |
| 教案标题“教学目标 1” | 去掉尾部编号 | `final2-1440-plan.png` |

仍开放（诚实保留）：
- **P1 已修复** 8200/8201 渲染丢条目、页数不一致与列表双重编号（见 FAILURES #1）；新导出与页图已验证。
- **P2** 复杂表格/行列内容被压成编号列表（如「x 0 π/2 …」占一行），内容完整但教学可读性一般；密度 QA 仍有 13 页 density 提示（非阻断）。
- **P1 部分** 悬浮 AI FAB 仍可能覆盖视口右下角的最后一张证据卡（已给成果滚动区 96px 底部安全区，滚到底可见，但首屏仍可能压住）。
- **P1 证据缺口** 失败/恢复态无最终浏览器截图（错误卡与单页重试有单元/既有实现，未在 Studio 实拍）。
- **P2** 缩略图条右侧裁切、宽屏成果面板无「教学成果」标题/收起、AI 首句蓝色/免责声明、教案长摘要无展开。
- 视觉结论：骨架/层级/侧栏保护 PASS；真实产物内容完整性 P1 已修复（新页图与 PPTX 验证 PASS），整体视觉验收仍受 8000 审批、失败态证据缺口与 P2 项约束，不能判 FINAL PASS。

## 验收矩阵（本轮）

| 维度 | 状态 | 依据 |
|---|---|---|
| Product/UX | 通过（切片） | 左对话+右四页签、真实页/教案/流程/依据、空态诚实 |
| Functional | 通过（真实链路） | 创建→选择→蓝图→确认→投影→enrich→预览 |
| Visual | 待独立 Reviewer 结论 | 1440/1672/1280/800 截图；见 `VISUAL-REVIEW.md` |
| Artifact | 通过（P1 修复后） | PPTX/DOCX 真实可开、可编辑；15 页导出全部条目落位、无双重编号；发布审阅 15 渲染页 / 11 逻辑页；表格压成列表为 P2 |
| Reliability | 部分 | 刷新恢复、上传失败重试、发布 409 复核；SSE/进程内任务未做故障注入 |
| Performance | 未测 | 无 SLO/压测数据，禁止编造 |
| Security | 部分 | 附件归属/魔数/Pillow/签名 URL；8200 owner 校验未改；未做 A/B 越权实测 |
| Math | 未独立复核 | 页内公式/图形由 DeepSeek 生成，未经数学教师逐题复核 |

## NEXT INTERNAL ACTIONS（按优先级）

1. ~~修复/阻断 P1 渲染丢条目，再重导 PPTX/DOCX~~（已完成：`LayoutFitError` + 列表续页拆分 + 引擎版本进入生成幂等键；新导出 15 页验证通过，见 FAILURES #1）。
2. 8000 课堂准备→审阅→按 hash 批准→发布两阶段 + 审批令牌；真实班级成员测试。
3. 1024 共享 RAG 只读 EvidenceRef 适配（ACL 验证后灰度），保持 768 历史只读。
4. 对话内页 patch 提案/确认（proposal 持久化 + 卡片生命周期）。
5. 建立隔离盲测环境（账号/数据/服务），完成 G3；性能基线与故障注入。
6. 视觉 Reviewer 的 P0/P1 项修复并重拍证据。

## 回滚

- 代码：回滚本分支提交即可；Studio 仅新增路由/组件，不删旧路由，旧编辑器/发布入口仍在。
- 配置：`LLM_ACTIVE_PROFILE=spark` 即回退模型通道（不改代码）。
- 数据：附件/发布审阅均为 additive 字段/端点；无迁移删除、无历史数据改写。
