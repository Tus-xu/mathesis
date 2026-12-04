# Teacher Prep Round 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make drawing work as a chat attachment with real page-targeted deck insertion, add PPT images to lesson plans without breaking layout, connect the student real-exam bank to the teacher bank, and close the remaining export/deck quality gaps.

**Architecture:** Keep deck writes behind the existing `ppt_v2` asset + patch API; add one deterministic drawing-insert endpoint on 8100 that copies a teacher-photo attachment into `teacher-assets` and appends it to the target slide. Add optional `figures` to the lesson-plan JSON body and render them outside the process table. Proxy the student real-exam API through 8100 rather than duplicating its database.

**Tech Stack:** Vue 3 + Pinia + Vite, FastAPI + SQLAlchemy async, `python-pptx`, ReportLab/python-docx, MinIO, Playwright, pytest/vitest.

**Spec:** `docs/superpowers/specs/2026-12-04-teacher-prep-round2-design.md`

## Global Constraints

- Python 3.12 for `services/teacher-platform`; use `uv` for Python and `pnpm` for Node.
- Never cross-write the 1024-dim student index and 768-dim teacher index.
- Do not use raw PDF/`TextbookPage` as teacher-prep V2 facts; only authorized textbook slices.
- No silent overwrite of existing deck assets; append and preserve.
- No fake OCR, fake insertion, or LLM-generated patch operations.
- All image bytes stay out of logs and commits; use MinIO keys.
- Run Black 26.10.1 on changed Python files before committing.
- UI must work at 1440, 1280 and 800 px; no text overlap or hidden primary actions.

## Review Focus

- A drawing attachment sent without a resolvable page must not write anything; teacher sees a clarification, attachment remains.
- An existing slide with a math figure or old asset must keep its old visual when a new drawing is appended or rejected.
- A lesson-plan figure with a missing MinIO object must not break PDF/DOCX pagination; it is skipped with a warning.
- The real-exam proxy must not expose `pending_qa` or another teacher's local bank; no cross-user leakage.
- An export retry after a transient poll failure must recover the same completed job instead of showing a permanent old error.

---

### Task 1: Share deck asset creation and append-safe insertion

**Files:**
- Modify: `services/teacher-platform/app/ppt_v2/api/router.py`
- Create: `services/teacher-platform/app/ppt_v2/service/drawing_asset.py`
- Test: `services/teacher-platform/tests/unit/ppt_v2/test_draw_asset_upload.py`

**Interfaces:**
- Consumes: `get_storage()`, `PptV2DeckAssetRecord`, `spec_edit.load_deck_row`.
- Produces: `async def store_png_asset(session, *, deck_id: str, data: bytes, source_ref: str | None) -> PptV2DeckAssetRecord` and `def append_slide_asset_operations(slide, asset_id: str) -> list[dict]` (existing assets preserved).

- [ ] **Step 1: Write failing tests** for append operations and duplicate asset id.
- [ ] **Step 2: Run** `pytest tests/unit/ppt_v2/test_draw_asset_upload.py -q`; expect failure.
- [ ] **Step 3: Extract shared PNG validation/storage from the upload route; keep the existing response shape; make append helper return `set_slide.assets = [*old, new]` without duplicates.**
- [ ] **Step 4: Run tests; expect pass.**
- [ ] **Step 5: Commit** `feat(ppt): make drawing asset insertion append-safe`.

### Task 2: Capture every drawing mode as PNG and keep the editor insertion path

**Files:**
- Modify: `frontend/src/components/mathx/draw/FxMode.vue`
- Modify: `frontend/src/components/mathx/draw/GeometryDirector.vue`
- Modify: `frontend/src/components/mathx/draw/HandMode.vue`
- Modify: `frontend/src/components/mathx/draw/DrawBoard.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/useDrawingInsert.ts`
- Test: `frontend/test/teacher-prep-center/drawingPayload.test.ts`

**Interfaces:**
- Produces: each mode emits or exposes a PNG `data:image/png` snapshot; `toPngFile(payload)` returns `File` for image/formula/functionPlot/geometry/director. Existing `insert(payload)` still supports formula directly.

- [ ] **Step 1: Write failing test** for `toPngFile` converting an image data URL and rejecting non-image geometry without snapshot.
- [ ] **Step 2: Run** `pnpm test -- --run test/teacher-prep-center/drawingPayload.test.ts`; expect fail.
- [ ] **Step 3: Implement snapshot helpers** (FxMode board SVG, GeometryDirector root SVG, HandMode canvas) and `toPngFile`; use white background for transparent PNG.
- [ ] **Step 4: Fix `DrawBoard` so it closes only after a successful insert; on failure keep the board and show retry.**
- [ ] **Step 5: Run test and typecheck.**
- [ ] **Step 6: Commit** `feat(drawing): snapshot all workbench modes for insertion`.

### Task 3: Studio drawing attachment + deterministic drawing-insert endpoint

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/workspace/PrepWorkspace.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/DeckPane.vue`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/useConversation.ts`
- Modify: `frontend/src/features/teacher-prep-center/workspace/conversation/ChatComposer.vue`
- Modify: `frontend/src/features/teacher-prep-center/api/prepCenterApi.ts`
- Modify: `services/teacher-platform/app/teacher_prep/conversation/attachments.py`
- Modify: `services/teacher-platform/app/teacher_prep/conversation/router.py`
- Create: `services/teacher-platform/app/teacher_prep/conversation/drawing_insert.py`
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_drawing_insert.py`
- Test: `frontend/test/teacher-prep-center/drawingAttachment.test.ts`

**Interfaces:**
- `AttachmentIn.kind: Literal["image","drawing"] = "image"` and persisted prop `kind`.
- `POST /prep/conversations/{session_id}/drawing-insert` body `{idempotency_key, expected_revision, message, attachment_key, deck_id}` → `{message_id, assistant_message, deck_id, slide_id, asset_id, revision}`.
- Resolver: `resolve_drawing_target(text, slides) -> slide_id | None` (page number “第 N 页” first, then slide title/teaching_goal). Ambiguous → no write, return clarification.

- [ ] **Step 1: Write backend failing tests** for page resolution, ownership rejection, append patch, ambiguous target no write.
- [ ] **Step 2: Run** targeted pytest; expect fail.
- [ ] **Step 3: Implement endpoint** using Task 1 helper: download attachment bytes from `teacher-photos`, validate PNG/≤4MB, store deck asset, patch target slide `assets` append, append user + assistant messages, do not create a blueprint run.
- [ ] **Step 4: Write frontend failing test** for drawing attachment metadata and send interception.
- [ ] **Step 5: Implement Studio split**: `activeTab === 'ppt'` stages `toPngFile` into `addFiles` and marks `kind='drawing'`; send calls drawing endpoint instead of normal message when a drawing attachment exists; `pptedit` keeps direct insert.
- [ ] **Step 6: Run tests + typecheck + targeted backend pytest.**
- [ ] **Step 7: Commit** `feat(teacher-drawing): send drawings into the conversation and insert by page`.

### Task 4: Lesson plan figures schema and patch

**Files:**
- Modify: `services/teacher-platform/app/teacher_prep/specs/lesson_plan_schema.py`
- Modify: `services/teacher-platform/app/teacher_prep/specs/patch.py`
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_lesson_plan_figures.py`

**Interfaces:**
- `LessonPlanFigure(asset_id: str, object_key: str, sha256: str, width: int, height: int, caption: str | None, anchor_stage: StageKind, order: int, source_slide_id: str | None, source_page_no: int | None)`.
- `LessonPlanSpec.figures: list[LessonPlanFigure] = []` (optional additive JSONB, old bodies parse).
- Patch bucket `figures` supports add/update/remove by `asset_id`.

- [ ] **Step 1: Write failing schema round-trip tests** (old body without figures still parses; figure with valid stage parses; invalid stage rejected).
- [ ] **Step 2: Run** targeted pytest; expect fail.
- [ ] **Step 3: Add schema + patch bucket + validation.**
- [ ] **Step 4: Run tests.**
- [ ] **Step 5: Commit** `feat(lesson-plan): add optional figure anchors`.

### Task 5: Lesson plan figure rendering, editor and export

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/workspace/LessonPlanPane.vue`
- Modify: `frontend/src/features/teacher-prep-center/plan/PlanDocument.vue`
- Modify: `frontend/src/features/teacher-prep-center/plan/usePlanAssets.ts` (create if absent)
- Modify: `services/teacher-platform/app/teacher_prep/specs/doc_render.py`
- Modify: `services/teacher-platform/tasks/jobs/export_artifact_v2.py`
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_lesson_plan_doc_render.py`
- Test: `frontend/test/teacher-prep-center/planFigures.test.ts`

**Interfaces:**
- Frontend resolves figure `asset_id` via a plan asset URL endpoint; `max-width:100%`, fixed aspect ratio, missing → placeholder.
- PDF/DOCX render figure band after the process table, grouped by `anchor_stage`, with caption; no images inside table cells.

- [ ] **Step 1: Write failing PDF/DOCX tests** with one figure and one missing asset; assert page count is stable and missing image skipped.
- [ ] **Step 2: Implement asset URL/read path and spec validation.**
- [ ] **Step 3: Implement figure band renderer in `doc_render.py` and editor.**
- [ ] **Step 4: Run backend + frontend tests.**
- [ ] **Step 5: Commit** `feat(lesson-plan): render anchored figures safely in preview and export`.

### Task 6: Sync deck images into lesson plan

**Files:**
- Modify: `services/teacher-platform/app/teacher_prep/conversation/drawing_insert.py`
- Modify: `services/teacher-platform/app/teacher_prep/specs/service.py` (or the existing plan projection service)
- Modify: `services/teacher-platform/app/teacher_prep/specs/router.py`
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_lesson_plan_figure_sync.py`

**Interfaces:**
- `sync_deck_figures_to_plan(session, *, session_id, deck_id) -> int` copies new deck slide assets into the plan prefix and appends missing figures idempotently.
- `POST /prep/sessions/{sid}/lesson-plan/sync-figures` returns `{added, skipped}`.

- [ ] **Step 1: Write failing test** for first sync adds one figure, second sync adds zero, missing stage maps to `new_content`.
- [ ] **Step 2: Implement sync and hook drawing-insert endpoint after deck patch.**
- [ ] **Step 3: Add plan editor “从 PPT 同步图片” real button; no-op with honest message when no deck.**
- [ ] **Step 4: Run tests.**
- [ ] **Step 5: Commit** `feat(lesson-plan): sync deck images into plan figures`.

### Task 7: Teacher real-exam proxy backend

**Files:**
- Create: `services/teacher-platform/app/domains/bank/real_exam_router.py`
- Modify: `services/teacher-platform/app/main.py` (router registration)
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_real_exam_proxy.py`

**Interfaces:**
- `GET /api/teacher-v3/bank/real-exams?q=&year=&difficulty=&kp_code=&q_type=&page=&page_size=` → list with `id="qb:<uuid>"`, stem, type, year, source, difficulty, kp_codes, has_image.
- `GET /api/teacher-v3/bank/real-exams/{id}` → full options/answer/analysis.
- Proxies 8000 `/api/v1/questions` with teacher bearer; maps `choice/blank/solution` to `choice/fill/solve`; never returns `pending_qa`.

- [ ] **Step 1: Write failing tests** for mapping, pending_qa filtering, detail shape.
- [ ] **Step 2: Implement proxy client and routes.**
- [ ] **Step 3: Run tests.**
- [ ] **Step 4: Commit** `feat(bank): proxy real-exam questions for teachers`.

### Task 8: Teacher bank UI real-exam source

**Files:**
- Modify: `frontend/src/pages/teacher-v3/BankView.vue`
- Modify: `frontend/src/api/teacherV3.ts`
- Modify: `frontend/src/features/teacher-prep-center/api/prepCenterApi.ts` if shared types live there
- Test: `frontend/test/teacher/realExamBank.test.ts`

**Interfaces:**
- Bank page source selector gains “高考真题”; list/detail use Task 7; “加入专题夹” creates a local snapshot in `quiz_questions` with `source="gaokao-bench:<id>"` and existing folder ref.

- [ ] **Step 1: Write failing UI test** for source tab, list mapping, detail preview, import action.
- [ ] **Step 2: Implement API client and UI.**
- [ ] **Step 3: Run tests + typecheck.**
- [ ] **Step 4: Commit** `feat(bank): browse and import real-exam questions`.

### Task 9: Export poll recovery and deck duplicate-page merge

**Files:**
- Modify: `frontend/src/features/teacher-prep-center/api/exportApi.ts`
- Modify: `frontend/src/features/teacher-prep-center/shell/PrepCenterShell.vue`
- Modify: `services/teacher-platform/app/teacher_prep/specs/projector.py`
- Test: `frontend/test/teacher-prep-center/exportRecovery.test.ts`
- Test: `services/teacher-platform/tests/unit/teacher_prep/test_deck_dedupe.py`

**Interfaces:**
- Export slot keeps `jobId`, `jobRevision`, `lastError`; poll retries transient failures with backoff; retry aborts old controller and resumes by jobId.
- `merge_duplicate_lesson_pages(slides)` merges same normalized example stem/title, keeps solution, and does not violate the 8-page floor.

- [ ] **Step 1: Write failing frontend test** for transient 500 then completed job → download available; old error cleared on reopen.
- [ ] **Step 2: Write failing backend test** for duplicate example pages merged and 8-page minimum preserved.
- [ ] **Step 3: Implement both fixes.**
- [ ] **Step 4: Run tests.**
- [ ] **Step 5: Commit** `fix(prep): recover exports and dedupe deck example pages`.

### Task 10: End-to-end verification and demo script

**Files:**
- Create: `docs/superpowers/evidence/teacher-prep-round2/DEMO-PATH.md`
- Create: `docs/superpowers/evidence/teacher-prep-round2/REPORT.md`
- Create: `frontend/e2e/teacher-prep-round2-demo.mjs`
- Test: use the real local stack, final screenshots + short video.

**Interfaces:**
- Demo path must be a literal click-by-click / text-entry script a teacher can follow, including expected visible result at each step.

- [ ] **Step 1: Start/verify 8100, 8200, 8201, 5178, MinIO, Postgres.**
- [ ] **Step 2: Run backend/frontend suites, typecheck, build.**
- [ ] **Step 3: Walk the real flow:** login → prep → drawing attachment → insert page 3 → PPT preview → editor direct insert → plan figure band → PDF/DOCX export → real-exam bank import.
- [ ] **Step 4: Capture before/after screenshots at 1440/1280/800; independent visual review.**
- [ ] **Step 5: Write `DEMO-PATH.md` with exact steps and expected results; record short video only if the user asks.**
- [ ] **Step 6: Commit evidence and final report.**

---

## Self-Review

- Spec coverage: drawing Studio/editor split (Tasks 1–3), lesson plan figures (4–6), bank (7–8), prior gaps (9), demo/evidence (10).
- Type consistency: figure fields, attachment `kind`, endpoint names and `slide_id`/`asset_id` are consistent across tasks.
- Review Focus: each of the five failure modes has a test in Tasks 1, 3, 4/5, 7 and 9.
- Proportion: tasks point to interfaces and test behavior; implementation details are left to the executor with the spec.
