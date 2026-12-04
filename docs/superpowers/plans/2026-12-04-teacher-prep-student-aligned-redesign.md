# 教师端备课中心 · 学生化视觉与真工具 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把教师端备课中心重构成学生端视觉语言的一致体验，并把右下角绘图台、教材库/知识库/知识图谱接成真实可用的备课链路，最终录制完整教师备课流程视频。

**Architecture:** 保留 `TeacherV3Layout` 的教师 Shell DOM/导航/路由，只统一品牌、token、背景与备课页布局；新增 `PrepBrandMark`/`PrepAiAvatar`/`PrepAmbient` 共享视觉原语；首页重排为 hero + 底部 composer；Studio 收敛到一套 `--pc-*` token；右下只保留绘图/教材库；后端新增 deck 绘图资产上传、教材检索、KB/KG BFF，全部复用既有 RAG/KG/asset 能力。

**Tech Stack:** Vue 3 + Pinia + Vite + Vitest + Playwright；FastAPI + SQLAlchemy + pytest；MinIO；PostgreSQL；Presenton 8201。

**Spec:** `docs/superpowers/specs/2026-12-03-teacher-prep-student-aligned-redesign-design.md`

## Global Constraints

- 工作目录：`D:/mathesis-teacher-ui`，分支 `feat/teacher-prep-student-aligned`，基线 `main@0f1e59f`。
- 只改教师端：`frontend/src/features/teacher-prep-center/**`、`frontend/src/layouts/TeacherV3Layout.vue`、`frontend/src/styles/teacher-v3.css`、`frontend/src/components/teacherV3/**`、`services/teacher-platform/**`、必要的 `services/api/app/gateway/kb_router.py` 与 `services/api/app/gateway/teacher_knowledge_router.py`。不改学生端未提交文件。
- 备课域只用 `--pc-*`；Shell 用 `--tv3-*`；禁止在备课组件引用 `--ma-*` / `--re-*`。
- 关键色：`--pc-primary #4F46E5`、`--pc-primary-bright #6366F1`、`--pc-violet #7C3AED`、`--pc-accent #06B6D4`、`--pc-page-bg #F7F9FF`、`--pc-text #0F172A`、`--pc-line #E2E8F0`；圆角 12/18/20/999；阴影 `0 10px 30px rgba(16,24,40,.06)`。
- 保留 e2e 选择器：`.pc-home__nl-input`、`.pc-home__nl-send`、`.pc-home__class-btn`、`.pc-home__row`、四页签、发布/导出、附件/语音/引用/SSE。
- 教师 768 只读；8000 1024 KB/KG 通过 BFF；禁止跨库写向量、禁止伪造 citation。
- 绘图复用 `DrawBoard`/`drawCore` 与 `slide.assets`/`add_asset` patch；一页一个图片资产槽；`math_object` 冲突必须确认替换并可撤销。
- 每个任务结束必须有可运行测试/构建证据；UI 任务必须有 1440/1280/800 截图；最终视频无配音。

## Review Focus

1. **800px 响应式**：首页四卡、Studio drawer、Dock 不能把标题压成竖排、不能覆盖 composer/发送键。
2. **首条消息一致性**：首页提交后 Studio 只出现一次用户消息；附件不丢、不重复、AI 上下文可见。
3. **绘图插入可见性**：有 `math_object` 的页面插入 PNG 必须确认替换并可撤销；刷新后仍显示。
4. **知识真实性**：教材/KG 结果必须有真实 locator/topic_code；空结果不得伪造；8000 不可用时显示降级。
5. **AI/产物质量**：对话不能退化成通用聊天；PPT/教案必须真实生成、可预览、可编辑、可导出。

---

### Task 1: 视觉 token 与共享原语

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/tokens/prep.css`
- Create: `frontend/src/features/teacher-prep-center/ui/PrepBrandMark.vue`
- Create: `frontend/src/features/teacher-prep-center/ui/PrepAiAvatar.vue`
- Create: `frontend/src/features/teacher-prep-center/ui/PrepAmbient.vue`
- Test: `frontend/test/teacher-prep-center/visualPrimitives.test.ts`

**Interfaces:**
- Produces: `<PrepBrandMark :size="34" />`、`<PrepAiAvatar :size="32" />`、`<PrepAmbient />`；`--pc-page-bg`、`--pc-primary-*`、`--pc-violet`、`--pc-accent`、`--pc-surface`、`--pc-line`、`--pc-radius-*`、`--pc-shadow-*`、`--pc-ambient-*`。

- [ ] **Step 1: 写失败测试**
```ts
import { mount } from '@vue/test-utils'
import PrepBrandMark from '@/features/teacher-prep-center/ui/PrepBrandMark.vue'
import PrepAiAvatar from '@/features/teacher-prep-center/ui/PrepAiAvatar.vue'
it('brand and ai avatar render the unified π mark', () => {
  expect(mount(PrepBrandMark, { props: { size: 34 } }).text()).toContain('π')
  expect(mount(PrepAiAvatar, { props: { size: 32 } }).text()).toContain('π')
})
```
- [ ] **Step 2: 运行失败**
Run: `cd frontend && pnpm vitest run test/teacher-prep-center/visualPrimitives.test.ts` → FAIL module not found.
- [ ] **Step 3: 实现**
`prep.css` 删除 `.pc-studio` 独立紫蓝子色板，新增设计文档 6.1 的 `--pc-*` 值；`.pc-studio` 只做别名。三个 SFC 用 scoped CSS，品牌渐变 `linear-gradient(135deg,#4F46E5,#7C3AED,#06B6D4)`，π 用衬线 italic，AI 头像同一渐变但带 spark 小点；`PrepAmbient` 三个 absolute 光斑、`pointer-events:none`。
- [ ] **Step 4: 运行通过**
Run 同上 → PASS；`pnpm typecheck`。
- [ ] **Step 5: 提交**
`git add frontend/src/features/teacher-prep-center/tokens/prep.css frontend/src/features/teacher-prep-center/ui frontend/test/teacher-prep-center/visualPrimitives.test.ts && git commit -m "feat(teacher-prep): unify prep visual tokens and brand primitives"`

### Task 2: 教师 Shell 品牌、侧栏与 ambient 背景

**Files:**
- Modify: `frontend/src/layouts/TeacherV3Layout.vue`
- Modify: `frontend/src/styles/teacher-v3.css`
- Test: `frontend/test/teacher/router.test.ts`（已有，更新断言）

**Interfaces:**
- Consumes: `PrepBrandMark`、`PrepAmbient`。
- Produces: `.tv3-app` 背景透明 + ambient；`.tv3-nav__brand-badge` π 渐变；`.tv3-nav__item.is-active` 浅靛底；`isPrepHome` 时顶栏标题隐藏（`data-testid="tv3-topbar-title"` 仍存在但视觉隐藏）。

- [ ] **Step 1: 更新测试**：router test 断言 teacher-v3 路由仍 lazy-load；新增 shell mount 断言品牌文本 `智学数研` 与 `教师端`，不再断言“教师工作台”副标题。
- [ ] **Step 2: 运行失败**：`cd frontend && pnpm vitest run test/teacher/router.test.ts`。
- [ ] **Step 3: 实现**：改品牌区为 `<PrepBrandMark :size="34" />` + “智学数研” + `教师端` pill；侧栏 active 改 `--tv3-primary-soft`/`--tv3-primary` + 3px 指示条；`.tv3-app` 加 `PrepAmbient`，背景改为透明/`--tv3-bg`；顶栏 `rgba(255,255,255,.78)` + blur；`isPrepHome` 加 class 隐藏重复标题。
- [ ] **Step 4: 验证**：router test PASS；`pnpm typecheck`；1440/1280/800 截图题库/课堂/资源页无回归。
- [ ] **Step 5: 提交**。

### Task 3: 首页 hero、入口卡、最近备课与底部 composer

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/home/PrepHome.vue`
- Modify: `frontend/src/features/teacher-prep-center/copy/prepCopy.ts`
- Create: `frontend/src/features/teacher-prep-center/home/PrepHomeComposer.vue`
- Create: `frontend/src/features/teacher-prep-center/home/TextbookPicker.vue`
- Test: `frontend/test/teacher-prep-center/prepHome.test.ts`
- Test: `frontend/test/teacher-prep-center/textbookPicker.test.ts`

**Interfaces:**
- Consumes: `PrepBrandMark`?（Shell 已有）、`PrepAiAvatar`、`listSessions`/`createFromMessage`、`prep.classes`。
- Produces: `PrepHomeComposer` props `{ classId: string; classes: V3ClassInfo[]; disabled?: boolean }`，emits `update:classId`、`submit(payload: { message: string; class_id: string | null })`；保留 `.pc-home__nl-input/.pc-home__nl-send/.pc-home__class-btn`。
- Home `submitNl()` 调 `createFromMessage(message, classId, attachments?)`（Task 4 扩展）。

- [ ] **Step 1: 写失败测试**：mount Home with fetch stub returning one session; assert hero text `今天想准备什么`, 4 entry cards, `.pc-home__row` count 1, composer at bottom class `.pc-home__composer`; submit fills input/clicks `.pc-home__nl-send`, asserts `createConversation` called with message/class; “从教材开始” opens TextbookPicker and a section pick calls `pickSection`.
- [ ] **Step 2: 运行失败**。
- [ ] **Step 3: 实现**：重排 template 为 `pc-home__hero`、`pc-home__entries`、`pc-home__recent`、`pc-home__composer`；删除顶部 `pc-home__nl` 与 AI 胶囊；四卡 2×2/4 列响应式；最近列表保留真实数据/空态/失败重试；底部 composer sticky，860 max，班级 chip + textarea + 发送（Task 4 加附件）；`TextbookPicker` 用真实 `/textbooks` + `/sections` + KG 入口，选中后创建会话并 `pickSection`，禁止只 prefill。
- [ ] **Step 4: 验证**：`pnpm vitest run test/teacher-prep-center/prepHome.test.ts test/teacher-prep-center/textbookPicker.test.ts` PASS；1440/1280/800 截图；800 无竖排/截断。
- [ ] **Step 5: 提交**。

### Task 4: 首条消息附件契约与首页提交

**Files:**
- Modify: `services/teacher-platform/app/teacher_prep/conversation/schema.py`
- Modify: `services/teacher-platform/app/teacher_prep/conversation/router.py`
- Modify: `services/teacher-platform/app/teacher_prep/conversation/service.py`
- Modify: `frontend/src/features/teacher-prep-center/api/prepCenterApi.ts`
- Modify: `frontend/src/features/teacher-prep-center/stores/prepSession.ts`
- Modify: `frontend/src/features/teacher-prep-center/home/PrepHomeComposer.vue`
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_conversation_attachments.py`
- Test: `frontend/test/teacher-prep-center/prepHome.test.ts`

**Interfaces:**
- `CreateConversationRequest.attachments: list[AttachmentIn] | None`（复用 `AttachmentIn`，≤4）。
- `createConversation(payload: { idempotency_key; message; class_id?; attachments?: AttachmentIn[] })`.
- `PrepHomeComposer` emits `submit({ message, class_id, attachments })`; uploads via `POST /api/teacher-v3/upload/file` first, passes `key/name/content_type/size`.
- 首条消息 attachments 进入 `workspace` snapshot 的消息与 AI 上下文；失败回执明确。

- [ ] **Step 1: 写失败测试**：backend create with attachments persists message attachments; invalid key/oversize → 422; frontend composer uploads then submits descriptors.
- [ ] **Step 2: 运行失败**。
- [ ] **Step 3: 实现**：schema additive；router 传入 attachments；service 复用 `validate_attachment_items`/`analyze_attachments` 写首条 user message；frontend API/type/store 扩展；composer 文件选择/粘贴/拖拽（复用 ChatComposer 逻辑或抽小 composable）。
- [ ] **Step 4: 验证**：pytest targeted、frontend vitest、typecheck。
- [ ] **Step 5: 提交**。

### Task 5: Studio 视觉收口与 scope chip

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/workspace/PrepWorkspace.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/artifact/StudioLayout.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactTabs.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactPane.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/artifact/ArtifactDeckTab.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/ChatComposer.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/ConversationStream.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/MessageBubble.vue`
- Test: `frontend/test/teacher-prep-center/studioLayout.test.ts`、`artifactTabs.test.ts`、new `chatComposerScope.test.ts`

**Interfaces:**
- `ChatComposer` 新增 `.pc-composer__context` 首行：scope chip `<button data-testid="composer-scope">当前范围：整节课</button>`；未选页不显示 `data-testid="composer-current-ref"`；`×` flex 对齐。
- `StudioLayout` 左/右同一 16–18px 白卡；右栏 `clamp(380px,36%,520px)`；≤1280 drawer，≤900 full。
- `MessageBubble` 统一 `PrepAiAvatar`。

- [ ] **Step 1: 写失败测试**：scope chip exists/aligns; no current ref without selected page; tabs count; composer placeholder.
- [ ] **Step 2: 运行失败**。
- [ ] **Step 3: 实现**：删除 `.pc-studio` 子色板引用，全部用 `--pc-*`；移动 scope chip 进 composer；统一头带/页签字号/正文 ≥13px；统一 AI 头像/时间戳；清理死 CSS。
- [ ] **Step 4: 验证**：targeted tests + `pnpm typecheck` + 1440/1280/800 截图；800 无 Dock 覆盖。
- [ ] **Step 5: 提交**。

### Task 6: Dock 收敛为绘图 + 教材库

**Files:**
- Modify: `frontend/src/components/teacherV3/TeacherCompanionDock.vue`
- Modify: `frontend/src/layouts/TeacherV3Layout.vue`
- Modify: `frontend/src/features/teacher-prep-center/home/PrepHome.vue`
- Test: `frontend/test/teacher-prep-center/companionDock.test.ts`

**Interfaces:**
- Dock emits only `tool: 'draw' | 'resource'`；AI 入口在 `/prep/**` 隐藏；`pageKey` 使用前缀匹配，`/prep/w/**` 显示 draw。
- 两个按钮 44px 白底、品牌线性图标、hover label；`.ck-root` 不与 composer 重叠（`--pc-dock-clear` 64px）。
- `PrepHome` 删除 `.pc-home__ai`。

- [ ] **Step 1: 写失败测试**：mount Dock at `/teacher-v3/prep/w/x/classroom` → draw exists, AI not; at `/teacher-v3/prep` → `pc-home__ai` absent.
- [ ] **Step 2: 运行失败**。
- [ ] **Step 3: 实现**：改 MATRIX/pageKey 前缀；删除 AI 模板/emit 或按域隐藏；改样式；Layout 的 `drawTargetCtx` 支持 `/prep/w/**` 与当前页；移除 PrepHome AI 胶囊。
- [ ] **Step 4: 验证**：test PASS；typecheck；截图。
- [ ] **Step 5: 提交**。

### Task 7: Deck 绘图资产上传与 patch

**Files:**
- Modify: `services/teacher-platform/app/ppt_v2/api/router.py`
- Create: `services/teacher-platform/app/ppt_v2/service/draw_assets.py`
- Modify: `services/teacher-platform/app/ppt_v2/service/spec_edit.py`（如需 asset 注册）
- Test: `services/teacher-platform/tests/unit/ppt_v2/test_draw_asset_upload.py`

**Interfaces:**
- `POST /api/teacher-v3/artifacts/decks/{deck_id}/assets` multipart `file`, optional `target_slide_id`, `source_ref`.
- Returns `{ asset_id, object_key, sha256, mime_type, size_bytes, width, height }`.
- Validates PNG magic, ≤4MB, deck ownership; writes `teacher-assets/teacher-drawings/<deck>/<sha>.png`; creates `PptV2AssetRecord(kind='TEACHER_UPLOAD', rights_status='ACTIVE', preserve_original=True, source_ref=...)`.
- Frontend then `POST /patches` `add_asset` + `set_slide` (assets `[asset_id]`); `math_object` conflict handled client-side.

- [ ] **Step 1: 写失败测试**：upload PNG 200 / non-PNG 422 / >4MB 413 / wrong owner 403 / duplicate sha idempotent; patch apply attaches asset.
- [ ] **Step 2: 运行失败**。
- [ ] **Step 3: 实现** 复用 artifact store/storage 与 spec_edit；no new table.
- [ ] **Step 4: 验证** pytest targeted + type.
- [ ] **Step 5: 提交**。

### Task 8: 绘图前端闭环（DeckPane / PrepWorkspace / 发给 AI）

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/api/deckApi.ts`
- Modify: `frontend/src/features/teacher-prep-center/workspace/DeckPane.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/PrepWorkspace.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/useConversation.ts`（附件 handoff）
- Modify: `frontend/src/components/mathx/draw/DrawBoard.vue`（仅加 `context`/export API，不改模式实现）
- Test: `frontend/test/teacher-prep-center/drawInsert.test.ts`

**Interfaces:**
- `uploadDeckDrawing(deckId, file, { targetSlideId?, sourceRef? })` → `{ asset_id, ... }`.
- `insertDrawing(deckId, revision, slideId, assetId, replaceMathObject: boolean)` → patch apply.
- DrawBoard emits `insert` payload; Studio listener converts PNG (canvas) and calls upload/insert; if `math_object`, show confirm; undo restores prior slide snapshot.
- "发给 AI": upload PNG via existing chat upload, add attachment to composer, prefill instruction.

- [ ] **Step 1: 写失败测试**：upload/insert calls correct endpoints; math_object confirmation gate; refresh retains asset (mock store).
- [ ] **Step 2: 运行失败**。
- [ ] **Step 3: 实现**；`DeckPane` 工具条加“绘图”；`PrepWorkspace` 监听 `tv3-companion-insert`；DrawBoard export PNG helper.
- [ ] **Step 4: 验证**：test/typecheck/build；真实 1440/1280 截图。
- [ ] **Step 5: 提交**。

### Task 9: 教材检索 / KB / KG 后端

**Files:**
- Modify: `services/teacher-platform/app/teacher_prep/router.py` or new `teacher_prep/knowledge_router.py`
- Create: `services/teacher-platform/app/teacher_prep/knowledge/service.py`
- Modify: `services/api/app/gateway/kb_router.py`（additive locator/content_hash/kp_codes/topic_codes）
- Create: `services/api/app/gateway/teacher_knowledge_router.py`（topics/kg）
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_knowledge_search.py`
- Test: `services/api/tests/test_teacher_knowledge_router.py`

**Interfaces:**
- `GET /api/teacher-v3/textbook/search?q=&limit=` → `{items:[{section_id, section_path, title, snippet, locator, textbook_id}]}`.
- `GET /api/teacher-v3/textbook/sections/{section_id}/view` → section/chunks (no session required).
- `GET /api/teacher-v3/knowledge/search?q=` → BFF to 8000 `/api/kb/retrieve`; DTO includes locator/content_hash/kp_codes/topic_codes.
- `GET /api/teacher-v3/knowledge/topics?q=` → 8000 `/api/teacher/knowledge/topics`.
- `GET /api/teacher-v3/knowledge/kg?topic_code=|kp_code=&layer=internal|curriculum|both` → approved prereq paths.

- [ ] **Step 1: 写失败测试**：textbook search real chunks; KB DTO; KG internal/curriculum/both; 8000 unavailable 503 → BFF 503 with structured error.
- [ ] **Step 2: 运行失败**。
- [ ] **Step 3: 实现**：reuse `textbook_v2` provider, `RAGPipeline`, `kp_graph.prereq_paths`, `curriculum_prereq_paths`; no new tables.
- [ ] **Step 4: 验证** targeted pytest.
- [ ] **Step 5: 提交**。

### Task 10: TextbookLibraryPanel

**Files:**
- Create: `frontend/src/components/teacherV3/TextbookLibraryPanel.vue`
- Modify: `frontend/src/layouts/TeacherV3Layout.vue`
- Modify: `frontend/src/features/teacher-prep-center/api/prepCenterApi.ts`
- Modify: `frontend/src/features/teacher-prep-center/stores/prepSession.ts`（reference chip）
- Test: `frontend/test/teacher-prep-center/textbookLibrary.test.ts`

**Interfaces:**
- Panel tabs `教材 / 知识点 / 先修`; search input; results with citation; actions `引用到对话` / `问 AI` / `查看原文`.
- `prepCenterApi.searchTextbook`, `searchKnowledge`, `listTopics`, `getPrereqPaths`.
- Reference chip data `{ title, locator, snippet, topic_code? }` passed to `ChatComposer`; AI context includes it.

- [ ] **Step 1: 写失败测试**：search renders real citation; empty state; reference action adds chip.
- [ ] **Step 2: 运行失败**。
- [ ] **Step 3: 实现**；delete mock POOL; replace ResourceCompanionPanel usage; style with `--pc-*`.
- [ ] **Step 4: 验证** test/typecheck/build + screenshots.
- [ ] **Step 5: 提交**。

### Task 11: 端到端集成与自动化验收

**Files:**
- Create: `frontend/e2e/teacher-prep-student-aligned-flow.mjs`
- Create: `frontend/e2e/teacher-prep-visual-capture.mjs`
- Create: `docs/superpowers/evidence/teacher-prep-student-aligned/` evidence
- Test: the two scripts

**Interfaces:**
- Flow: login → home → composer message + attachment → Studio → textbook library search/select → KB/KG → upload image problem → ask for example → drawing → insert/upload → ask AI add fragment → discuss modification → generate PPT preview → full PPT/lesson preview → PPT editor modify.
- Screenshots 1440/1280/800; console/network clean.

- [ ] **Step 1: 写脚本** with stable selectors/testids; use real 8100/8200/8201 and seeded teacher.
- [ ] **Step 2: 运行并修复** UI/API gaps; record evidence JSON.
- [ ] **Step 3: 验证** all steps pass; artifact exists; no console errors.
- [ ] **Step 4: 提交** scripts/evidence.

### Task 12: 完整流程视频与最终视觉审查

**Files:**
- Create: `frontend/e2e/record-teacher-prep-flow.mjs`
- Output: `docs/superpowers/evidence/teacher-prep-student-aligned/teacher-prep-full-flow.webm` (or mp4 if toolchain supports)
- Create: `docs/superpowers/evidence/teacher-prep-student-aligned/REPORT.md`
- Create: `docs/superpowers/evidence/teacher-prep-student-aligned/VISUAL-REVIEW.md`

**Interfaces:**
- Playwright `recordVideo` 1440×900, no audio; run the full Task 11 flow with real AI, wait for real generation, no mock.
- Visual reviewer (independent agent) checks chat quality, agent intelligence, PPT/lesson quality, frontend style; report P0/P1/P2.
- Final report includes commands, test counts, screenshots, video path, known limitations.

- [ ] **Step 1: 录制脚本** with `recordVideo`; ensure services current code.
- [ ] **Step 2: 运行完整链路**; if AI 429/timeout, retry with backoff and record truthfully; no fake.
- [ ] **Step 3: 视觉审查** by fresh agent; fix P0/P1; rerun.
- [ ] **Step 4: 生成 REPORT/VISUAL-REVIEW/MANIFEST**; commit.
- [ ] **Step 5: 最终验证** `pnpm typecheck`, `pnpm test`, `pnpm build`, pytest targeted; output `FINAL COMPLETE` only if all pass.

---

## Self-Review

- **Spec coverage:** 6.1 → Task 1; 6.2 → Task 2; 6.3 → Tasks 3/4; 6.4 → Task 5; 6.5 → Task 6; 6.6 → Tasks 7/8; 6.7 → Tasks 9/10; 6.8 → Tasks 4/7/9; 6.9 → Tasks 8/9/10; 7 → Tasks 11/12.
- **Review Focus tests:** 800px in Tasks 3/5/6/11; first-message in Task 4/3; math_object in Task 8; knowledge truth in Task 9/10; AI/artifact quality in Task 11/12.
- **Type consistency:** `PrepHomeComposer` emits `{ message, class_id, attachments }`; `createFromMessage` accepts same; `uploadDeckDrawing` returns `asset_id`; `insertDrawing` uses `add_asset`/`set_slide`; `TextbookLibraryPanel` reference shape `{ title, locator, snippet, topic_code? }`.
- **Proportion:** 12 tasks, each with test/implement/verify/commit; code bodies limited to interfaces/signatures. Full plan ~ spec length; implementation details left to builder.

> **Execution method:** User explicitly approved autonomous implementation with no further approvals. Use native execution in this worktree; dispatch independent reviewers/visual agents at gates. Do not ask for plan approval.
