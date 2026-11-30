# 教师端对话式备课工作台（Studio）设计

日期：2026-12-01（Asia/Shanghai）
状态：设计已定稿，进入实施；本设计不修改既有引擎，不做 1024 知识库接入，不宣称盲测已通过。
关联：[完整开发工程书](../../../D:/zxsy教师端PPT+教案生成改造方案/教师端PPT教案对话式改造_完整开发工程书.md)、[开发执行规范](../../../D:/zxsy教师端PPT+教案生成改造方案/智能体自主开发执行规范.md)、[设计输入综述](../../../D:/zxsy教师端PPT+教案生成改造方案/审计附件/2026-12-01_设计输入综述.md)、[V2 视觉基线](../../../D:/zxsy教师端PPT+教案生成改造方案/视觉基线/teacher-studio-reference-v2.html)。

## 1. 意图与目标

把教师端备课中心从「多页签独立面板」改造成 V2 的**对话持续 + 成果持续可见**工作台：教师在左侧与 AI 持续对话（含教材依据、大纲确认、生成进度、页预览、失败恢复），右侧始终可查看四类成果（PPT 课件 / 教案 / 教学设计 / 教材依据），可选中页码引用、打开既有编辑器、导出、发布课堂。所有状态来自真实后端；不新增第二套 Shell、PPT 引擎、教案引擎、RAG 或模型网关。

### 1.1 用户目标

1. 新建会话后，用一句话描述课程，看到 AI 的教材依据与可确认大纲。
2. 确认大纲后看到逐页生成的真实进度与页预览，失败可只重试失败页。
3. 可上传题目截图/资料图片，AI 真实读图并在后续大纲/例题中体现（不确定处请教师确认）。
4. 可选中任意页作为「当前引用」继续对话；可在既有编辑器里局部修改并保存。
5. 可导出真实可编辑 PPTX / 教案 DOCX，重开可编辑；发布课堂前看到精确版本摘要并确认。
6. 全程平台侧栏、身份、顶栏、Dock 不被遮挡或替换；刷新/断线/重进不丢草稿与已生成产物。

### 1.2 非目标（本轮明确不做）

- 不重写 PPT/教案生成内核，不做逐页 LLM 从零生成替代确定性投影。
- 不接入共享 1024 RAG/知识图谱（无安全 ACL/HTTP 契约；见 §8）。
- 不实现 8000 课堂服务的两阶段审批（本轮只做 8100 侧精确版本摘要 + hash 复核 + 前端显式确认；8000 auto-publish 保留为已知缺口）。
- 不做对话内 page patch 的完整提案/确认闭环（本轮提供页上下文、页预览、编辑器内局部修改；聊天内直接改页列入下一轮）。
- 不做深色模式、完整移动端、全量读屏；先保证 1440×900 与 1672×941 桌面主场景与键盘基本可用。

### 1.3 反目标（技术上“能跑”但视为失败）

- 用静态截图/SVG 冒充真实页预览；用 setTimeout 假进度；用 mock 数据填充教材依据。
- 在业务区再画一套平台导航/头像/品牌。
- 复制 V2 的 168 个硬编码色值、装饰性开关（AI 共备/深度思考）或「待验收」演示文案到产品。
- 以 100vw/fixed/负 margin 越出内容区，覆盖侧栏或 Dock。

## 2. 现状证据（摘要）

- 工作台一次只渲染一个 pane，顶栏只有 课堂设计/PPT/教案 三 Tab：`frontend/src/features/teacher-prep-center/workspace/PrepWorkspace.vue:125-134,252-274`；`shell/PrepCenterShell.vue:34-49`。
- 对话状态内核、SSE、幂等发送、乐观消息、queued 续发已存在：`workspace/conversation/useConversation.ts:250-308,431-445,494-721`；`api/eventsClient.ts`。
- 蓝图确认 ≠ 生成：`confirm_proposal` 仅确认（`conversation/orchestrator.py:2058-2145`），`project_specs` 是独立 action（`:2613-2671`），前端手工串三步（`workspace/useGenerate.ts:98-172`）。
- 逐页 enrich 是真实 TaskIQ 作业并带 n/N 进度（`ppt_v2/service/enrich.py:633-758`）；页身份为位置式 `slide-NN`（`specs/projector.py:1796`），polish/patch 后可漂移。
- 主编辑器预览是 DOM `SlideCanvas`（`ppt/PreviewOverlay.vue:1-8`），真实页图只在 8200 `PAGE_PNG`（`ppt-studio-v2/app/api/routes.py:251-348`）。
- 对话附件端到端缺失：`conversation/router.py:97-105`、`schema.py:147-165`、`ChatComposer.vue:126-129,170-179` 均无附件字段；上传已有服务端中转 `/upload/file` 与 presign（`app/api/platform.py:40-98`）。
- 发布无 revision/hash：`teacher_prep/router.py:437-443`；8000 prepare 后无条件 confirm+publish（`courseapi/domains/classroom/courseware.py:888-1066`）。
- PPT/教案 AI 适配器硬编码 spark/讯飞（`ppt_v2/adapters/ai.py:30-32,83-97,135-166`），与已配置的 DeepSeek profile 割裂；`ai_runs` 生产 sink 未注入（`regen.py:141-142`、`enrich.py:645`、`vision.py:28`）。
- 视觉基线冲突：仓库 `VISUAL-SPEC-V2/V3` 用蓝色 `#2563EB`；用户指定 `teacher-studio-reference-v2.html` 用紫蓝双色。裁决见 §4.1。

## 3. 方案选择

**方案 A（采用）增量分栏 Studio**：在现有 `PrepWorkspace` 内新增 `StudioLayout`：左列沿用 `ConversationStream + ChatComposer`（改为列内 sticky），右列新增 `ArtifactPane` 四页签，使用**新写的 compact 只读预览组件**（页预览/教案预览/教学流程预览/教材依据）。深度编辑仍进入既有 `DeckPane`/`LessonPlanPane` 全宽路由页。所有数据沿用现有 store/API；后端只做加法（附件、生成状态事件、审批摘要）。
- 优点：不动 980px 画布与教案三栏编辑器；可独立回滚；V2 结构一次到位；风险集中在新增组件。
- 代价：预览与编辑两级（V2 本身也区分预览与「打开 PPT 编辑器」）；需写 compact 组件与样式。

**方案 B（否决）把现有编辑器硬塞进 42% 右栏**：DeckPane 固定 200+980+280（`DeckPane.vue:711-733`）、LessonPlanPane 固定 211/310，必然溢出；改 padding 无法解决，违反 Two-Failure Rollback。

**方案 C（否决）纯 HTML 原型**：与“真实链路、真实产物、盲测”要求冲突，且用户明确要求生产改造。

## 4. 设计

### 4.1 视觉与几何

- 平台 Shell 不动：`TeacherV3Layout` 216px 侧栏 + 56px 顶栏 + Dock；备课 header 保持 56px。Studio 只消费 `--pc-viewport-h/--pc-header-h/--pc-center-offset`。
- Studio 内容区（`/teacher-v3/prep/w/:id/*`）：
  - 顶部：`PrepCenterShell`（课程标题/元信息；Tab 改为 PPT 课件 / 教案 / 教学设计 / 教材依据；右侧：新备课、版本历史、资料、历史、发布课堂）。
  - 主体：`grid-template-columns: minmax(0,1fr) clamp(420px, 40%, 560px)`；gap 12px；padding 12px 16px；高度 = 内容区高度，内部各自滚动，页面无整页纵向滚动。
  - ≤1180px 视口：右栏自动收起为抽屉（按钮「展开成果」），左列满宽；≤760px：抽屉全宽覆盖内容区（不覆盖平台侧栏），关闭后焦点恢复。
  - 收起成果：右栏折叠为 0，左列扩宽；状态记忆在当前会话（不写 localStorage 以免污染其他会话）。
- 视觉语言：新 Studio 区域采用 V2 的紫蓝体系并映射为 **scoped token**（`--pc-studio-*`，只在 Studio 容器生效）：主操作紫 `#5041e8`→`--pc-studio-accent`；选中/链接蓝 `#2463eb`；正文 `#14213a`；次级 `#8796ad`；边线 `#e1e8f1`；底 `#f4f7fa`；圆角 14/10/999；字体 14/1.6。既有平台/编辑器保持原 token，不全局替换。
- 无障碍：Tab 用 `role=tablist/tab/tabpanel` + `aria-selected` + `aria-controls` + 左右方向键；进度 `aria-live=polite`；抽屉/弹层 focus trap + Escape；对比度按 WCAG AA。

### 4.2 左列：对话

- 头部：`AI 备课对话` + 状态 chip（新会话/对话中/待确认/生成中/待审批/可恢复），状态由 workspace 快照派生，不使用固定文案。
- 消息流：复用 `ConversationStream`/`MessageBubble` 全部分发；新增两种**派生卡片**（不写数据库、由真实 store 计算）：
  - `GenerationProgressCard`：当存在 in-flight 生成/enrich 作业时显示真实阶段与 n/N（来源：`store.current.job_summary` + deck pages 数量）；完成后消失并由页预览卡替代。
  - `SlidePreviewCard`：存在 deck 页时显示「第 N 页 · 标题」+ 真实 `SlideThumb`（DOM 画布预览，明确标注「画布预览」；若来自 8200 真实页图则标注「渲染预览」）；点击设置当前页引用；支持翻页。
- 当前引用 chip：`当前引用：第 N 页 · 标题 ×` 显示在 composer 上方；来自右侧选中页或预览卡；清除后恢复「当前范围：整节课」。
- Composer：`ChatComposer` 改为列内 sticky（去掉 viewport fixed），宽度 100%（max 860px），保留 IME composition、Enter/Shift+Enter、草稿、阶段/错误提示、语音入口。附件：图片（选择/粘贴/拖拽）→ 上传 → chip/缩略图 → 随消息发送；上传失败保留草稿可重试；发送中禁用重复提交。
- 空会话：显示 V2 的问候与四个入口（从课程主题开始/上传例题与教学资料/从已有教案开始/从已有 PPT 开始）——只保留真实可用动作：第一个聚焦输入；其余入口若没有真实后端能力则**不渲染**（诚实空态）。

### 4.3 右列：ArtifactPane 四页签

| 页签 | 数据来源 | 内容 | 空态 | 深度入口 |
|---|---|---|---|---|
| PPT 课件 | deck spec + pages（`prepSession.current`/`deckEditor`） | 大页预览（`SlideCanvas` 等比缩放，容器宽 420-560）、页码/翻页、横向缩略图（真实 `SlideThumb`）、选中蓝框、页标题、本次修改摘要（来自 patch/deck 状态，若无则显示「尚未修改」） | 「课件尚未生成：确认教学大纲后，页面将在这里逐张出现」 | 打开 PPT 编辑器 → `/w/:id/pptedit`（既有 DeckPane） |
| 教案 | LessonPlanSpec（`listSessionSpecs`/store） | 六章标题 + 首屏摘要 + 文档缩略（复用 PlanDocument 只读渲染或摘要卡）、版本号 | 「教案尚未生成」 | 打开教案编辑器 → `/w/:id/planedit` |
| 教学设计 | blueprint（`current.blueprint`） | 只读时间轴：环节序号/名称/时长/一句摘要/教材依据数；点击展开三组要点（师问/生活动/板书） | 「教学流程尚未生成」 | 展开完整设计 → `/w/:id/classroomedit`（既有 ClassroomPane） |
| 教材依据 | `TextbookEvidencePanel` 数据 + context evidence | 教材版本/章节、真实 evidence 列表（chunk 摘要/locator）、未命中提示 | 「尚未匹配教材依据」+ 原因 | — |

- 底部 footer：左「草稿 · 已保存 HH:MM」（真实保存时间）或任务状态；右主按钮随页签变化（打开编辑器 / 导出）。
- 页签切换写 URL（`/w/:id/:tab`），刷新保留；编辑器路由 `pptedit/planedit/classroomedit` 全宽渲染既有 pane，顶部有「返回成果」。
- 右栏与左栏共享 deck/plan store；选中页双向同步（缩略图点击 ↔ 当前引用 chip）。

### 4.4 生成闭环（在本轮范围内）

- 沿用现有三步：`confirm_proposal → project_specs → enrich_deck_v2`（`useGenerate`）。本轮把它接到 Studio：
  - 「确认大纲，生成课件」按钮出现在蓝图卡（既有），点击后立即在对话流显示 `GenerationProgressCard`；
  - 进度取真实 enrich 作业 n/N 与 deck 页数；失败页列出「仅重试失败页」按钮（既有 `retryFailedSlides`）；
  - 生成出的页实时出现在 `SlidePreviewCard` 与右栏 PPT 页签（同一 store，无复制数据）；
  - 刷新/重进由 workspace + job 轮询恢复，不显示假完成。
- 后端只做加法：在 `views.py`/`job_summary` 中暴露 enrich 页进度（若现有字段不足）；不新增生成内核。

### 4.5 图片附件（端到端）

- 前端：
  1. `ChatComposer` 附件按钮/粘贴/拖拽 → 校验类型与 ≤20MB → `POST /api/teacher-v3/upload/file`（服务端中转，multipart）→ 返回 `{key, url, bucket, content_type, size}`；URL 仅用于本次预览，不写入消息。
  2. 本地草稿保存附件元数据（内存 + 组件状态；刷新前必须已发送或提示未发送）。
  3. 发送消息携带 `attachments: [{key, name, content_type, size}]`；上传未完成禁止发送；发送失败保留附件可重试。
- 后端：
  1. `SendMessageRequest` 增加可选 `attachments`（additive；旧客户端不受影响），最多 4 个；`accept_message` 校验：key 必须匹配 `originals/{user_id}/` 前缀（或服务端中转返回的受控 key）、属于该教师、类型为图片、大小 ≤20MB；否则 422。
  2. 用户消息组件升级为 `user_text` 的扩展 props（`attachments` 数组），持久化 JSONB；`MessageView` 返回附件元数据 + **读取时重签**的短期 GET URL（不持久化 URL）。
  3. 后台处理：在意图解析前，若有附件，逐张下载字节 → 魔数/解码校验（Pillow）→ 生成受控 data URL → `LlmGateway.chat(use_case="vision")` 多模态分析（deepseek-flash 原生图片输入；模型不可用则标记 `analysis_status=failed`，绝不假装已识别）→ 结果（题干/公式/图形/意图/不确定点）写入消息附件分析与会话上下文；意图/蓝图 LLM 收到「图片资料分析」文本。
  4. 图片字节不进日志、不进 ai_runs payload；只记 hash/尺寸/模型版本。
- 安全：`/upload/file` 补 magic bytes + Pillow 解码 + 像素上限（如 40MP）+ 失败拒绝；桶内 key 归属校验；不存 base64；不返回永久 URL。
- 降级：vision 不可用时消息显示「图片已收到，待识别（模型不可用）」并可重试识别；不影响文字对话。

### 4.6 模型通道统一

- `AIPlatformAdapter`（ppt_v2）改为**跟随平台 `LlmSettings.active_profile`**：当未显式传 key 且平台 profile 为 `deepseek`（或非 spark 的自定义 profile）时，直接使用 `get_llm_settings()` 构建网关；`vision` 同样走该 profile（deepseek-flash 支持图片）。保留显式 key 的 spark pin 路径与既有测试。
- 所有 ppt_v2 生产调用点（regen/enrich/vision/ai）在可行范围内注入 `PostgresAiRunsSink` 与 `AiRunMeta(feature, task_id, user_id)`；无法取得 user 的链路至少记录 feature/task。
- 验收：对同一份 deck 执行单页 regen + enrich，`ai_runs.model` 必须为 `deepseek-flash`；失败时事件含可恢复错误，不退化为静默 spark。

### 4.7 导出与课堂审批（本轮）

- 导出：工作台导出菜单统一支持 deck PPTX/PDF 与教案 DOCX/PDF/markdown；新增教案 DOCX 入口；导出后轮询 `teacher_artifacts` 并显示真实下载（签名过期可重取）。真实 PPTX 走既有 8100→8200→8201 链；8201 不可用时明确「渲染服务不可用」，不假成功。
- 课堂发布（8100 侧最小审批）：
  1. 点击发布 → 前端调用新只读端点 `GET /prep/sessions/{id}/publish-review`，返回：班级列表、deck revision+spec_sha256+页数、plan revision+sha、课堂快照摘要（讲稿/练习/互动选项）、生成时间。
  2. 对话框展示完整摘要，教师勾选目标班级并输入/点击「确认发布」；前端把 `expected_deck_revision + expected_deck_sha + expected_plan_revision + expected_plan_sha` 一并提交。
  3. 8100 `publish-classroom` 重新读取当前 revision/哈希，不一致返回 409（保留教师草稿与提示），一致才调用 8000；发布成功返回 `courseware_id + 提交时哈希`，前端显示真实状态（preparing/published 轮询不变）。
  4. 已知缺口：8000 prepare 后仍自动 confirm/publish，且无审批令牌；本轮以 8100 的显式确认 + hash 复核降低错版风险，8000 两阶段审批列入下一轮 P0（证据 `courseware.py:1001-1002,1065`）。

### 4.8 知识边界（诚实声明）

- 教师教材依据继续使用 `textbook_v2` 已授权切片与现有 `textbook_id/section_id/chunk` locator；本轮已从 `math_arena` 真实语料恢复 6 册/793 chunk（ACTIVE，见运行记录），不伪造页码。
- 不接入共享 1024 RAG/KG：教师 768 与通用 1024 禁止交叉写；8000 `/api/kb/retrieve` 的 scope 不是完整 ACL，快照 kp_ids/scope 存在 P0 对账问题；本轮不写索引、不直连 DB、不伪造 citation。教材依据页签对无命中显示「AI 概念解释（未匹配教材出处）」的降级文案。
- 后续 D3 卡：经 8000 网关做只读 EvidenceRef 适配（`kind/source_id/chunk_id/content_hash/corpus_version/locator/rights`），验证 ACL 后再灰度。

### 4.9 错误、恢复与真实性

- 失败分层：上传失败（重试/删除）、意图失败（消息保留 + 重试）、蓝图 JSON 失败（既有 deterministic fallback + 错误卡）、enrich 单页失败（只重试该页）、8200/8201 不可用（明确渲染不可用）、导出失败（保留 job 错误）、发布 409（展示 base/current 差异）。
- 断线：SSE 重连 + 权威快照/轮询兜底沿用；新增派生卡片全部由快照计算，刷新可恢复。
- 真实完成：只有 `slide.preview.ready`/artifact 可鉴权读取才显示页图；只有导出 job 成功且文件可下载才显示完成；发布只有 8000 返回 published 才显示已发布。

## 5. 交付范围（本轮）

| 卡 | 内容 | 主要文件（白名单，实施前复核 git status） | 验收 oracle |
|---|---|---|---|
| S1 | Studio 分栏 + 四页签 + 响应式 + 无障碍 | `workspace/PrepWorkspace.vue`、`shell/PrepCenterShell.vue`、新增 `workspace/artifact/*`、`tokens/prep.css`（仅 scoped 追加） | 1440×900/1672×941 截图；侧栏可点；四页签切换；无横向溢出；vitest 组件测试 |
| S2 | 四页签预览接真实数据 | `artifact/ArtifactDeckTab/PlanTab/DesignTab/SourcesTab.vue`、复用 `SlideCanvas/SlideThumb/PlanDocument/evidence`；`api/prepCenterApi.ts` 加法 | 有产物时页数/标题/六章/节点/证据与快照一致；空态不显示假数据 |
| S3 | 对话内派生进度/页预览 + 当前引用 | `ConversationStream.vue`、新增 `GenerationProgressCard.vue`、`SlidePreviewCard.vue`、`ChatComposer.vue`、`useConversation.ts`（只读派生） | 生成中显示真实 n/N；完成后页卡可翻页；点击设置引用；刷新恢复 |
| S4 | 图片附件端到端 | 后端 `conversation/router.py/schema.py/models.py/catalog.py/background.py`、`app/api/platform.py`；前端 `ChatComposer.vue`、`useConversation.ts`、`MessageBubble.vue`、新增 `AttachmentCard.vue` | 上传→发送→刷新可见→AI 分析；越权 key 422；损坏/超限明确错误；vision 不可用诚实降级 |
| S5 | 模型通道统一 + ai_runs | `ppt_v2/adapters/ai.py`（跟随 profile）、`regen.py`/`enrich.py`/`vision.py`（sink 注入，若可行） | ai_runs 出现 deepseek-flash；既有 adapter 测试全绿 |
| S6 | 导出 DOCX + 发布审阅 | `exportApi.ts`、`OverviewPane.vue`、`ArtifactFooter.vue`、`PublishCoursewareDialog.vue`、`teacher_prep/router.py`（review 端点 + hash 校验）、`service.py`（哈希读取） | DOCX 真实打开；发布前摘要完整；hash 变化 409；学生端仅 published 可见 |
| S7 | 测试与证据 | `frontend/test/teacher-prep-center/*.test.ts`、`frontend/e2e/_teacher-studio-*.mjs`（或 spec）、后端 pytest 新用例、evidence 目录 | 单元/集成/E2E 全绿；截图逐张检查；console/network 无新增错误 |

**明确延后**：对话内页 patch 提案/确认（需提案存储 + 新卡片生命周期）、8000 两阶段审批与审批令牌、1024 RAG/KG 适配、PPT 数学图形参数化（仅 ellipse）、批量导出/打印、深色模式、移动端。

## 6. 测试与验收（详见计划文档）

- 单元：后端附件校验/哈希复核/模型 profile；前端 Studio 布局/页签/引用/附件状态机（vitest + @vue/test-utils）。
- 集成：8100 真实 DB + MinIO + DeepSeek（vision 真图）；8200/8201 真实导出。
- 浏览器（盲测口径，独立运行者执行）：教师登录 → 首页 → 新建 → 上传图 → 大纲确认 → 生成 → 页预览/引用 → 编辑器局部改 → 导出 DOCX/PPTX → 发布审阅 → 刷新/断线恢复；1440×900 与 1672×941 全视口截图；另测 1280、~800、200% 文字；侧栏几何/命中检查。
- 逐图审查：每张截图逐张打开、200% 分区检查；每个真实 PPT 页与导出重渲染页逐页看；记录 PASS/FAIL/BLOCKED。
- 已知无法本轮证明：8200/8201 多副本、外部模型质量分布、性能 SLO、盲测隔离（本轮为同机独立非盲审；保留集未建立）。

## 7. 风险与回滚

| 风险 | 规避 | 回滚 |
|---|---|---|
| Studio 布局破坏既有编辑器 | 编辑器保持独立路由全宽；预览组件只读 | 路由级开关 `studio` 关闭即恢复原 pane 行为 |
| 页身份漂移导致引用错页 | 引用以 `slide_id + revision` 展示；不承诺跨 revision 稳定；不写审批绑定 | 隐藏页引用，仅按索引展示 |
| 附件安全/越权 | 归属前缀校验 + magic/Pillow + 尺寸限制 + 重签 URL | 关闭附件入口（feature flag），保留已存消息只读 |
| DeepSeek 渠道质量/超时 | 保留 spark/救援配置；结构化重试；失败可恢复 | 切回 `LLM_ACTIVE_PROFILE=spark`（配置级） |
| 8201 COM 不稳定 | 单实例串行；失败明确提示 | 导出入口显示「渲染服务不可用」，不回退假页图 |
| 发布错版 | 8100 审批摘要 + revision/hash 复核 409 | 关闭新发布入口；保留既有发布（标已知缺口） |

## 8. 与既有合同的关系

- 保留 `docs/product/teacher-prep-center/` 产品合同与既有 Golden 对既有编辑器的约束；本轮 Studio 是新增工作台形态，视觉按用户指定 V2 HTML（结构/层级/紫蓝语言），不重绘既有编辑器。
- 保留 `AGENTS.md` 的 Shell 继承、Dirty Worktree、Duplicate Capability Check、真实用户链路与证据规则。
- 与工程书冲突时：安全/数据完整性 > 当前可复现行为 > 本轮用户指令 > 产品合同 > 视觉基线；本轮已按此顺序裁决（例如 1024 暂不接、8000 审批缺口如实标注）。
