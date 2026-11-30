# 教师端对话式备课 Studio 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在既有平台 Shell 与既有 PPT/教案引擎上，交付「左对话 + 右四页签成果面板」的真实工作台，并打通图片附件、生成进度、导出与发布审阅。

**Architecture:** 新增 `StudioLayout` 仅改工作台内容区：左列复用 `ConversationStream + ChatComposer`（改为列内 sticky），右列新增 `ArtifactPane` 四页签（新写 compact 只读预览组件）；深度编辑继续用既有 `DeckPane/LessonPlanPane/ClassroomPane` 全宽路由。后端只做加法：消息附件、vision 分析、发布审阅端点与 hash 复核、ppt_v2 AI 适配器跟随 DeepSeek profile。

**Tech Stack:** Vue 3 + TypeScript + Pinia + Vitest + Playwright(msedge)；FastAPI + SQLAlchemy async + Pydantic + pytest；MinIO；LiteLLM（DeepSeek 官方端点）；PPT Studio 8200 / Presenton 8201。

**Spec:** `docs/superpowers/specs/2026-12-01-teacher-prep-conversational-studio-design.md`

## Global Constraints

- 不改平台 Shell：`TeacherV3Layout.vue`、`teacher-v3.css`、`router/index.js`、身份与平台导航默认禁改；工作台只在既有内容容器内布局。
- 禁止 `100vw`、`left:0`、负 margin、全局 `nav/aside/body` 选择器、全局 overflow/z-index 改造；Studio 样式全部 scoped 且前缀 `pc-studio-`。
- 新功能只加在 `frontend/src/features/teacher-prep-center/**`、`services/teacher-platform/app/teacher_prep/**`、`app/ppt_v2/adapters/ai.py`、`app/api/platform.py` 等白名单；不改学生端与科研端。
- 不覆盖无关 dirty 文件；只 `git add -- <明确路径>`；提交前 masked secret scan。
- AI 调用统一走 `LlmGateway`；禁止新网关/平行 RAG/平行 PPT 引擎；禁止把 reasoning_content 透传前端。
- 真实数据：页预览来自 deck store 或 8200 真实页图；进度来自 job/page 状态；无命中时显示降级文案，禁止 mock/假进度/假成功。
- 视觉：Studio 区域按 V2 结构/层级/紫蓝语言（scoped token）；既有编辑器保持原 token；1440×900 与 1672×941 验收，1440 为主。
- 文案中文；不出现 V2 演示标记（「待验收」「静态交互样例」「AI 共备/深度思考」装饰开关）。

## Review Focus

- 空 deck / 空 plan / 空 evidence 时，四个页签必须显示诚实空态而不是空白或假数据。
- 生成中切换页签、刷新、断线重连时，右侧与左侧不得出现互相矛盾的完成态。
- 上传未完成、上传失败、发送失败、vision 不可用四种附件状态必须可见且可恢复。
- 发布审阅期间 deck 被编辑（revision/hash 变化）必须 409 而不是发布旧版。
- 800~1280px 窄屏与 200% 文字缩放时，右栏抽屉关闭后侧栏与 composer 不被覆盖、焦点可恢复。

---

### Task 1: Studio 布局骨架与四页签壳层（S1）

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/workspace/PrepWorkspace.vue`（布局与 tab 白名单）
- Modify: `frontend/src/features/teacher-prep-center/shell/PrepCenterShell.vue`（四 Tab + 返回成果 + 发布入口）
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/StudioLayout.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactPane.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactTabs.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactEmpty.vue`
- Modify: `frontend/src/features/teacher-prep-center/tokens/prep.css`（仅追加 `.pc-studio*` scoped token）
- Test: `frontend/test/teacher-prep-center/studioLayout.test.ts`

**Interfaces:**
- Consumes: `usePrepSessionStore().current`（`PrepWorkspaceSnapshot`）；`useDeckEditorStore().syncFromWorkspace(deck)`、`.slides`、`.pageCount`、`.currentIndex`、`.selectSlide(i)`。
- Produces: `StudioLayout.vue` props `{ sessionId: string }`，slot `#conversation`、`#artifact`；`ArtifactTabs.vue` props `{ modelValue: StudioTabKey }`、emits `update:modelValue`；`ArtifactPane.vue` props `{ sessionId: string; tab: StudioTabKey }`；类型 `StudioTabKey = 'ppt'|'plan'|'classroom'|'materials'`（新建 `artifact/types.ts`）。

- [ ] **Step 1: Write the failing test** — `frontend/test/teacher-prep-center/studioLayout.test.ts` 挂载 `ArtifactTabs`：断言四个 tab 文本为 `PPT 课件/教案/教学设计/教材依据`，点击第 2 个 emit `update:modelValue('plan')`，键盘 ArrowRight 从 ppt 到 plan，`aria-selected` 跟随。
- [ ] **Step 2: Run test to verify it fails** — `cd frontend && pnpm exec vitest run test/teacher-prep-center/studioLayout.test.ts`，预期模块不存在 FAIL。
- [ ] **Step 3: Implement StudioLayout/ArtifactPane/ArtifactTabs/ArtifactEmpty** — grid 两列（左 `minmax(0,1fr)`，右 `clamp(420px,40%,560px)`），≤1180px 右栏变抽屉（按钮 `展开成果/收起成果`），`data-testid="studio-layout"`；tab 键盘模型与 aria；空态组件接收 `title/description/actionLabel?`。
- [ ] **Step 4: Rewire PrepWorkspace** — tab 白名单扩为 `chat|classroom|ppt|plan|materials|overview|pptedit|planedit|classroomedit`；`classroom|ppt|plan|materials` 渲染 `StudioLayout`（左 `ConversationStream`，右 `ArtifactPane`）；`pptedit|planedit|classroomedit|overview|chat` 保持全宽旧布局；无 tab 时默认 `ppt`；composer 仅在 Studio 与 chat 渲染。
- [ ] **Step 5: Update PrepCenterShell** — TABS 改为 `ppt/plan/classroom/materials`（顺序 PPT 课件、教案、教学设计、教材依据）；编辑路由显示「返回成果」；保留 对话/资料/历史/发布课堂 动作。
- [ ] **Step 6: Run tests + typecheck** — `pnpm exec vitest run test/teacher-prep-center/studioLayout.test.ts test/teacher/router.test.ts`；`pnpm typecheck`；预期全绿。
- [ ] **Step 7: Browser evidence** — `node frontend/e2e/_teacher-studio-baseline.mjs`（本任务新增；登录→工作台→1440×900 截图四 tab 与 800px 抽屉）保存 `docs/superpowers/evidence/teacher-studio/S1-*.png`；检查侧栏 bounding box 与 `elementFromPoint` 命中。
- [ ] **Step 8: Commit** — `git add -- <上述文件>`；`git commit -m "feat(teacher-prep): studio 分栏骨架与四页签壳层"`。

### Task 2: 四页签接真实只读产物（S2）

**Files:**
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactDeckTab.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactPlanTab.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactDesignTab.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactSourcesTab.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactFooter.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactPane.vue`
- Test: `frontend/test/teacher-prep-center/artifactTabs.test.ts`

**Interfaces:**
- Consumes: `usePrepSessionStore().current.artifact.{teaching_deck,lesson_plan,blueprint,context}`、`.evidence`；`useDeckEditorStore().slides/pageCount/currentIndex/selectSlide/savedAt`；`fetchLessonPlanSpec(specId)`（`api/lessonPlanApi.ts`）；`PrepTimelineMessage`/`PrepBlueprintStage`。
- Produces: `ArtifactDeckTab` emits `select-page(index:number)`、`open-editor()`；`ArtifactPlanTab` emits `open-editor()`；`ArtifactFooter` props `{ savedAt: string|null; statusText: string; primaryLabel: string|null }`、emits `primary`。

- [ ] **Step 1: Failing test** — 用 store stub 提供 3 张 slides + lesson_plan summary：断言 PPT tab 渲染 3 个 `[data-testid="deck-thumb"]`、选中态跟随 `currentIndex`、点击第 2 个触发 `select-page(1)`；教案 tab 渲染 6 个章节标题；无产物时四个 tab 均出现 `data-testid="artifact-empty"`。
- [ ] **Step 2: Run to fail** — 同上命令，预期组件缺失 FAIL。
- [ ] **Step 3: Implement DeckTab** — 大页 `SlideCanvas`（`scale` 适配容器，最大 100%）、页码 `n / N`、左右按钮、`SlideThumb` 横排、页标题（`slide.title || '第N页'`）、页签底部「打开 PPT 编辑器」。
- [ ] **Step 4: Implement PlanTab** — `listSessionSpecs(sessionId)` 取最新 spec → `fetchLessonPlanSpec`；展示标题、revision、六章标题（目标/重难点/准备/过程/板书/作业或 spec 实际块名），正文摘要 2 行；空态与错误可见。
- [ ] **Step 5: Implement DesignTab** — 只读时间轴：`blueprint.body.lesson_flow` 序号/名称/时长/摘要/evidence 数；点击展开三组要点；无蓝图空态。
- [ ] **Step 6: Implement SourcesTab** — 复用 `TextbookEvidencePanel` 的 compact 容器或直接渲染 `current.evidence` + `context.source/section`；无命中显示「尚未匹配教材依据」+ 检索状态；禁止伪造 chunk/页码。
- [ ] **Step 7: Footer + wiring** — 保存时间取 `deckStore.savedAt`；主按钮按 tab：PPT→打开编辑器，教案→打开编辑器，其他→导出；跳转 `/w/:id/pptedit|planedit|classroomedit`。
- [ ] **Step 8: Run tests + typecheck + screenshots** — vitest、`pnpm typecheck`、E2E 截图（真实 deck 需先生成；无产物时用空态截图）。
- [ ] **Step 9: Commit** — `feat(teacher-prep): artifact 四页签接入真实产物`。

### Task 3: 对话内进度/页预览与当前引用（S3）

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/ConversationStream.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/ChatComposer.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/useConversation.ts`（只读派生，不改发送语义）
- Create: `frontend/src/features/teacher-prep-center/workspace/conversation/GenerationProgressCard.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/conversation/SlidePreviewCard.vue`
- Test: `frontend/test/teacher-prep-center/conversationDerivedCards.test.ts`

**Interfaces:**
- Consumes: `store.current.job_summary`（数组项含 `status`,`progress` 或 job 字段）、`deckStore.slides/pageCount/currentIndex/selectSlide`、`useGenerate().state`（`phase/stage/failedSlideIds`）。
- Produces: composer 暴露 `currentPageLabel: ComputedRef<string|null>`（来自 `deckStore.currentIndex`）；`SlidePreviewCard` props `{ slides: DeckSlide[]; index: number }` emits `select(index)`；`GenerationProgressCard` props `{ stage: string; done: number; total: number; failed: number }`。

- [ ] **Step 1: Failing test** — 3 张 slides、job_summary 含 enrich 进度 2/3：断言消息流末尾出现 `[data-testid="generation-progress"]` 文案含 `2 / 3`；完成后消失、出现 `[data-testid="slide-preview-card"]` 且标题为当前页；点击页卡调用 `selectSlide`。
- [ ] **Step 2: Run to fail**。
- [ ] **Step 3: Implement derived cards** — 在 `ConversationStream` 消息列表后渲染（不写库、不伪造）；进度值只取真实 `job_summary`/`useGenerate`；无真实值时不渲染进度卡。
- [ ] **Step 4: Composer sticky + 当前引用 chip** — `.pc-composer` 改为 `position: sticky; bottom: 12px; width: 100%; max-width: 860px`（删 fixed/left/translate）；chip 显示 `当前引用：第 N 页 · 标题 ×`，清除后显示 `当前范围：整节课`；点击页卡/缩略图同步。
- [ ] **Step 5: Tests** — `pnpm exec vitest run test/teacher-prep-center/conversationDerivedCards.test.ts`；另跑 `frontend/test/guided-v4-cards.test.ts` 等既有对话测试防回归。
- [ ] **Step 6: 800px 侧栏防覆盖实测** — Playwright 800×900 + 200% 文字：composer 不进入平台侧栏矩形、侧栏 elementFromPoint 命中自身；截图存档。
- [ ] **Step 7: Commit** — `feat(teacher-prep): 对话内真实进度/页预览与当前引用`。

### Task 4: 图片附件端到端（S4）

**Files:**
- Modify: `services/teacher-platform/app/teacher_prep/conversation/router.py`（SendMessageRequest + 后台参数 + 受理校验）
- Modify: `services/teacher-platform/app/teacher_prep/conversation/orchestrator.py`（accept_message 存储附件 props；send_message 可选 attachment_context）
- Modify: `services/teacher-platform/app/teacher_prep/conversation/catalog.py`（`UserTextProps.attachments` 可选）
- Modify: `services/teacher-platform/app/teacher_prep/conversation/background.py`（vision 分析 + context 注入 + 更新消息）
- Create: `services/teacher-platform/app/teacher_prep/conversation/attachments.py`
- Modify: `services/teacher-platform/app/api/platform.py`（magic bytes/Pillow/尺寸校验）
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/ChatComposer.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/useConversation.ts`（发送 attachments）
- Modify: `frontend/src/features/teacher-prep-center/api/prepCenterApi.ts`（sendMessage payload 加 attachments）
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/MessageBubble.vue`
- Create: `frontend/src/features/teacher-prep-center/workspace/conversation/AttachmentCard.vue`
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_conversation_attachments.py`；`frontend/test/teacher-prep-center/composerAttachments.test.ts`

**Interfaces:**
- Consumes: `uploadFile(file)`（`frontend/src/api/teacherV3Upload.ts`）、`get_storage().get_object(bucket,key)`、`LlmGateway.chat(messages, use_case="vision")`。
- Produces: 请求体 `attachments?: {key:string; name?:string; content_type?:string; size?:number}[]`（≤4）；`UserTextProps.attachments?: AttachmentProp[]`；`AttachmentProp = {key, name, content_type, size, width?, height?, analysis_status: 'pending'|'done'|'failed', analysis?: string}`；`MessageView` 附件含 `url`（读取时 presign_get 600s）。

- [ ] **Step 1: Backend failing test** — 构造 user 与 key `originals/{other}/x.png`：`accept_message` 抛 422/403；合法 key（测试用 MinIO fake 或 monkeypatch storage）通过并落库 props；超过 4 个/非图片 422。
- [ ] **Step 2: Run to fail** — `cd services/teacher-platform && .venv/Scripts/python.exe -m pytest tests/unit/teacher_prep/test_conversation_attachments.py -q`。
- [ ] **Step 3: Implement attachment validation + persistence** — `attachments.py`：前缀/归属/MIME/大小校验；`UserTextProps` 扩展；`accept_message` 写入 props 并把 attachments 传给后台。
- [ ] **Step 4: Vision analysis** — `analyze_attachments(gateway, props, teacher_text)`：下载字节→Pillow 解码（像素上限 40MP）→data URL→`gateway.chat([{role:user, content:[text,image_url...]}], use_case="vision")`；失败返回 `analysis_status='failed'` 且不抛；结果写回 `component_props`（新 session 提交）。
- [ ] **Step 5: Background uses analysis** — `process_accepted_message` 在 intent 前调用；把 `【图片资料分析】…` 追加到传给 `parse_intent_with`/`send_message` 的 message（≤1200 字），持久化用户消息文本不变。
- [ ] **Step 6: Upload hardening** — `/upload/file` 读前 16 字节魔数（png/jpeg/webp/gif）、Pillow verify、像素/字节上限；非法明确 415/422。
- [ ] **Step 7: Frontend** — composer 附件按钮/粘贴/拖拽；上传中 chip 显示进度，失败可重试/删除；发送 payload 带 attachments；`MessageBubble` 新增附件渲染（缩略图 + 状态 + 点击放大）；`AttachmentCard` 显示 `识别中/已识别/未识别（模型不可用）`。
- [ ] **Step 8: Frontend test + real E2E** — vitest 覆盖上传中/失败/发送；真实浏览器上传一张三角函数图并发送，验证刷新后缩略图仍在、AI 回复含图片内容/诚实降级；截图存档。
- [ ] **Step 9: Commit** — `feat(teacher-prep): 对话图片附件与多模态分析`。

### Task 5: PPT/教案 AI 通道统一到 DeepSeek（S5）

**Files:**
- Modify: `services/teacher-platform/app/ppt_v2/adapters/ai.py`
- Modify: `services/teacher-platform/app/ppt_v2/service/regen.py:135-150`、`service/enrich.py:640-655`、`adapters/vision.py:20-35`（注入 sink/meta，若 session factory 可取）
- Test: `services/teacher-platform/tests/unit/ppt_v2/test_ai_profile_follows_platform.py`

**Interfaces:**
- Consumes: `get_llm_settings()`（`active_profile/model_deepseek/...`）、`PostgresAiRunsSink`。
- Produces: `AIPlatformAdapter._platform_settings() -> LlmSettings | None`；当 `active_profile in ('deepseek','matrix')` 且未显式传 key 时，`_text_gateway()/_vision_gateway()` 使用平台 settings（不 pin spark）；`chat/structured/vision` 行为不变。

- [ ] **Step 1: Failing test** — `monkeypatch.setenv("LLM_ACTIVE_PROFILE","deepseek")` 并构造 `AIPlatformAdapter(backend=FakeBackend())`：`await adapter.chat([...], use_case="deck_enrich")` 的 backend 收到 `model="deepseek-flash"` 且 `extra_body={"thinking":{"type":"disabled"}}`；显式传 `text_key` 时仍走 spark pin（回归）。
- [ ] **Step 2: Run to fail** — `.venv/Scripts/python.exe -m pytest tests/unit/ppt_v2/test_ai_profile_follows_platform.py -q`。
- [ ] **Step 3: Implement profile-follow** — 增加 `_platform_settings()`；`_text_gateway` 优先平台 profile（未显式 key）；`_vision_gateway` 同；保留 `_env_text_channel` 的 spark 兼容分支。
- [ ] **Step 4: Inject sink** — 在 regen/enrich/vision 构造 adapter 处传 `runs_sink=PostgresAiRunsSink(session_factory())`（若该模块已有 factory；无则只传 feature meta 并记录 TODO 证据，不阻断）。
- [ ] **Step 5: Run existing ppt_v2 tests** — `pytest tests/unit/ppt_v2 tests/contract/test_ppt_v2_provider_contracts.py -q` 全绿。
- [ ] **Step 6: Live verify** — 对真实 deck 触发单页 regen；`select model from ai_runs where feature like 'ppt_v2%'` 出现 `deepseek-flash`；记录截图/SQL 输出。
- [ ] **Step 7: Commit** — `feat(teacher-llm): ppt_v2 AI 适配器跟随平台 DeepSeek profile`。

### Task 6: 导出 DOCX 与发布审阅（S6）

**Files:**
- Modify: `services/teacher-platform/app/teacher_prep/router.py`（`GET /prep/sessions/{id}/publish-review`；publish body 增 `expected_deck_revision/expected_deck_sha/expected_plan_revision/expected_plan_sha`）
- Modify: `services/teacher-platform/app/teacher_prep/service.py`（读取 deck/plan revision + sha；发布前复核）
- Modify: `frontend/src/features/teacher-prep-center/api/prepCenterApi.ts`（review 类型与 publish payload）
- Modify: `frontend/src/features/teacher-prep-center/api/exportApi.ts`（lesson docx）
- Modify: `frontend/src/features/teacher-prep-center/publish/PublishCoursewareDialog.vue`（摘要 + 显式确认 + 409 展示）
- Modify: `frontend/src/features/teacher-prep-center/workspace/OverviewPane.vue`（DOCX 入口）
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_publish_review.py`；`frontend/test/teacher-prep-center/publishReview.test.ts`

**Interfaces:**
- Consumes: deck spec sha（`spec_sha256`/`content_hash` 现有字段，若无则 `hashlib.sha256(canonical_json)`）、plan spec revision/sha。
- Produces: `GET .../publish-review` → `{classes:[{class_id,name,grade,student_count}], deck:{revision,sha256,pages,title}, plan:{revision,sha256,title}|null, classroom:{script_ready,practice_count,interaction_count}, generated_at}`；`POST .../publish-classroom` body 增 4 个 expected 字段；不一致 409 `{error_key:'publish_version_conflict', current:{...}}`。

- [ ] **Step 1: Backend failing test** — 构造 deck v3，approve 时 expected v2 → 409；一致 → 调 8000 mock 成功；review 端点返回真实 revision/sha/页数。
- [ ] **Step 2: Run to fail**。
- [ ] **Step 3: Implement review + hash guard** — sha 用 canonical JSON（sort_keys、ensure_ascii=False）确定性计算；发布前重新读取并比对；不改变既有 8000 调用契约（新增字段转发或忽略）。
- [ ] **Step 4: Frontend review dialog** — 打开即拉 review；展示班级选择（真实 classes）、deck/plan 版本与页数、课堂摘要；确认按钮提交 expected 字段；409 展示「版本已变化，请重新审阅」并刷新 review。
- [ ] **Step 5: DOCX export** — `exportApi.runExport` 支持 `lesson_docx`（后端已支持）；OverviewPane 与 ArtifactFooter 调用；下载后用 python-docx 解包验证六章标题存在。
- [ ] **Step 6: Tests + real E2E** — 发布审阅真实链路（班级选择→确认→8000 preparing/published 轮询）；版本变化 409；截图。
- [ ] **Step 7: Commit** — `feat(teacher-prep): 导出 DOCX 与发布审阅 hash 复核`。

### Task 7: 集成验收、盲测与视觉证据（S7）

**Files:**
- Create: `frontend/e2e/teacher-studio-e2e.mjs`（真实登录/上传/生成/编辑/导出/发布/恢复，输出 JSON + 截图）
- Create: `frontend/e2e/teacher-studio-visual.mjs`（1440×900、1672×941、1280、800、200% 文字；四页签/空态/生成/失败/发布）
- Create: `docs/superpowers/evidence/teacher-studio/manifest.json`（逐图清单：case/状态/视口/hash/verdict）
- Test: 全量 `frontend` vitest + `services/teacher-platform` 相关 pytest

- [ ] **Step 1: Unit/integration sweep** — 前端 `pnpm exec vitest run`（至少 teacher-prep 相关 + 既有对话回归）；后端 `pytest tests/unit tests/contract -q`（教师平台）。
- [ ] **Step 2: Real E2E main journey** — 登录 → 新建 → 上传图 → 确认大纲 → 生成 → 页预览/引用 → 编辑器改一页 → 导出 PPTX/DOCX → 发布审阅 → 刷新恢复；每步截图 + network 摘要；失败即记录不做假通过。
- [ ] **Step 3: Visual matrix** — 四页签 × 空/有产物 × 1440/1672/1280/800；200% 文字；侧栏全视口截图（不裁剪外壳）；每图 SHA-256 + 逐张人工（本会话）分区检查记录。
- [ ] **Step 4: Artifact verification** — 导出 PPTX 用 python-pptx 解包检查页数/文本/可编辑形状；DOCX 用 python-docx 检查章节；8200 页图与 PPTX 页数一致。
- [ ] **Step 5: Sidebar protection evidence** — 每张全图检查导航可见/可点/命中；记录 bounding box 与 elementFromPoint；模态开合与焦点恢复。
- [ ] **Step 6: Fix pass** — 对 FAIL/BLOCKED 逐项修复并重跑；保留第一次失败证据。
- [ ] **Step 7: Final report** — `docs/superpowers/evidence/teacher-studio/REPORT.md`：STATUS/SCOPE/CHANGED/VERIFIED/EVIDENCE/FAILURES/NEXT；明确未通过项与阻塞。
- [ ] **Step 8: Commit** — `test(teacher-prep): studio 端到端与视觉验收证据`。

## 执行顺序与并行

1. Batch A（并行）：Task 1（前端骨架）+ Task 5（后端 AI profile）。
2. Batch B（并行）：Task 2（页签数据）+ Task 6 后端部分（review/hash，独立文件）。
3. Batch C：Task 3（对话卡片/composer）——与 Task 4 共用 `ChatComposer.vue`，必须串行。
4. Batch D：Task 4（附件端到端）。
5. Batch E：Task 6 前端部分 + Task 7 验收。

并行代理不得改同一文件；交接按 `STATUS/SCOPE/CHANGED/VERIFIED/EVIDENCE/FAILURES/NEXT`。

## 回滚

- 每卡独立提交；Studio 布局可通过路由级开关回退（`PrepWorkspace` 保留旧布局分支）。
- 附件为 additive 字段/组件；关闭前端入口 + 后端 feature flag 即回退，历史消息只读。
- 发布审阅端点 additive；旧发布路径保留但标记已知缺口。
- AI profile 通过环境变量回退（`LLM_ACTIVE_PROFILE=spark`），不改代码。
