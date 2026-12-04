# Final review fix wave — report

Branch: `feat/education-research` · worktree `D:/zxsy-math-arena-edu`
Base reviewed: `b30bec6` · fixes: `2abaf37`, `240f94e`, `5f57aae`, `5664106` (no rebase/amend).

All findings in `final-fix-findings.md` (C1, C2, I3–I11, M1–M4) are addressed below.

---

## Critical

### C1 — `/api/research-v1` education paths bypass the gateway guarantees

**Changed**
- `services/api/app/gateway/research_gateway.py:117-127` — added `_EDUCATION_PATH_RE`
  (`<prefix>/projects/{id}/edu(/|$)`) and the canonical-prefix constant.
- `services/api/app/gateway/research_gateway.py:440-462` — `_education_path_guard()`:
  any education-shaped path under a non-`/api/research-vnext` prefix returns
  `404 EDUCATION_V1_UNSUPPORTED`; the catch-all never forwards it to 8300.
- `services/api/app/gateway/research_gateway.py:468-473` — the guard runs in `_guard`
  before `_forward` (so no signed request, no upstream call, no raw aggregate or
  arbitrary publish mark can reach 8300 through v1).

No handlers were duplicated; only the non-canonical prefix is rejected.

**Covering tests** (`services/api/tests/test_research_edu_router.py`)
- `test_v1_education_dataset_rejected_and_8300_not_called` (`:576`) — v1 POST dataset
  → 404 `EDUCATION_V1_UNSUPPORTED`, `_send_upstream` never called, `build_snapshot`
  never called.
- `test_v1_education_publish_rejected_and_8300_not_called` (`:591`) — v1 POST publish
  → 404 `EDUCATION_V1_UNSUPPORTED`, 8300 never called.

**Command / result**
`services/api/.venv/Scripts/python.exe -m pytest tests/test_research_edu_router.py -q`
→ `24 passed in 6.09s`.

### C2 — publish could mark a pack published while the KB write was lost

**Changed** — `services/api/app/gateway/research_edu_router.py:272-329`
- Accepts `approved` **and** `published`; any other status is still `409 PACK_NOT_APPROVED`.
- `writer_pack` (`:285-287`): a `published` pack re-enters the idempotent KB writer
  with `status="approved"` (the writer only accepts approved; publishing does not
  change the fact that it was approved). The DB row is untouched by this swap.
- `await db.commit()` (`:299`) now runs **before** the 8300 mark (`:310-322`). If the
  mark fails/response is lost, the KB row is already durable; retry hits the writer's
  `research_pack_id` idempotency branch and re-marks idempotently.
- The mark-failure branches no longer `rollback()` (nothing pending remains after the
  commit); 422 `PACK_NOT_PUBLISHABLE` / 503 `KB_PUBLISH_FAILED` still rollback the
  pre-commit transaction.

**Covering tests**
- Updated `test_publish_mark_failure_keeps_committed_doc_for_retry` (`:405`) —
  mark 500 → response 500, `session.events == ["commit"]`, `rollbacks == 0`.
- `test_publish_retry_after_lost_mark_is_idempotent` (`:432`) — first mark lost,
  retry from `published` runs the writer again (`packed_statuses == ["approved","approved"]`),
  2 commits, final 200 `{knowledge_doc_id, pack_id}`.
- `test_publish_published_but_missing_doc_repairs_row` (`:478`) — fetched pack already
  `published` with a doc id, KB row missing → writer re-entered, commit, mark, 200.
- `test_publish_success_returns_doc_and_pack` now asserts `events == ["commit"]`.

**Command / result** — same file: `24 passed`.

---

## Important

### I3 — flag off did not disable most education endpoints

**Changed** — `research_gateway.py:457-462`: when `education_research_enabled` is off,
every education-shaped path on vnext that is not handled by `research_edu_router`
(GET lists, analyses/findings/packs writes, review, …) returns `404 NOT_FOUND`
(same code/message as the router-level flag gate) for all methods. v1 is rejected
first by C1.

**Covering tests** — `test_flag_off_catchall_education_list_returns_404` (`:602`),
`test_flag_off_catchall_education_all_methods_404` (parametrized GET/POST/PUT/PATCH/DELETE, `:616`),
`test_flag_off_v1_education_post_returns_404` (`:634`). All assert 8300 never called.

Result: `24 passed`.

### I4 — snapshot failure did not roll back the AsyncSession

**Changed** — `services/api/app/gateway/research_edu_router.py:208-214`: `await db.rollback()`
before the `503 SNAPSHOT_FAILED` envelope (prevents `PendingRollbackError` in `get_db`'s
final commit). The publish failure branches already roll back before commit (see C2);
after the C2 change there is no pending write to roll back on mark failure.

**Covering test** — `test_snapshot_failure_returns_503_envelope` (`:296-316`) now asserts
`session.rollbacks == 1` via a fake session that records the rollback.

### I5 — `pack.reviewer` never populated; review panel said “未提交”

**Changed**
- `services/research-vnext/research_vnext/core/education/service.py:459` — `review_pack`
  writes `pack.reviewer = str(actor_id)` (the HMAC AccessContext actor id already
  passed by `education_routes.review_pack`; no display name invented).
- `frontend/src/features/research-workspace/education/components/ReviewPanel.vue:140-150`
  — `reviewerLabel`: reviewer present → show it (short id when > 12 chars);
  approved/published/rejected with no reviewer → `已记录`; only draft/review without a
  reviewer shows `未提交`. Template `:66` uses it (also covers M4).

**Covering test** — `services/research-vnext/tests/integration/test_education_routes.py:422`
asserts `pack["reviewer"] == ctx_a["actor_id"]` after approve (real PG + HTTP).
Frontend: `frontend/test/research-workspace/education-findings.test.ts:736-...` adds
three reviewer-label tests (approved/empty → 已记录, actor id → short id, draft → 未提交).

### I6 — write responses were not project-guarded; 409 recovery could flip the store back

**Changed** — `frontend/src/features/research-workspace/stores/education.ts`
- `isStale` (`:107-116`) now treats `activeProjectId === null` as “not switched”
  (writes may legitimately start before `loadDatasets`); once bound, any different
  project id is stale.
- All six write actions return `null` after the await if stale before mutating:
  `createDataset` `:150`, `createAnalysisAction` `:188`, `createFindingAction` `:224`,
  `createPackAction` `:260`, `reviewPackAction` `:291`, `publishPackAction` `:310`.
  Their catch branches also avoid writing `error` into the new project.
- `publishPackAction` 409 branch (`:324-326`) only reloads packs when
  `!isStale(projectId)`, then re-checks staleness before setting `error`; the old
  project's packs are never fetched and `activeProjectId` cannot flip back.

**Covering tests** — `frontend/test/research-workspace/education-store.test.ts:427-...`
six “write resolves after project switch” tests (dataset/analysis/finding/pack/review/publish),
including the publish-409 case asserting `activeProjectId` stays `p2`, `error` stays null,
and no `knowledge-packs` GET for the old project.

**Command / result** — `pnpm vitest run test/research-workspace` → 9 files / 115 tests passed.

### I7 — findings retry could strand the workspace in permanent loading

**Changed** — `frontend/src/features/research-workspace/education/FindingsView.vue:367-392`
— added `boot(pid)` used by `reload`, `onMounted` and the project watcher: it loads
datasets first when `!loaded || activeProjectId !== pid`, returns if `!loaded`, and only
then loads findings/packs. Own `booting` state covers retry.

**Covering test** — `frontend/test/research-workspace/education-task12.test.ts:584-...`:
dataset failure → click retry → `listDatasets` called first, then findings/packs,
`loaded=true`, error cleared, no “正在读取科研成果”, finding row rendered.

### I8 — a newly created `insufficient` snapshot was invisible

**Changed** — `frontend/src/features/research-workspace/education/DatasetView.vue`
- Empty state is now keyed on `!sortedDatasets.length` (`:38`), not `insufficient`/`!current`.
- The list renders whenever datasets exist; card highlight uses `current?.id` (`:66-69`)
  so an all-insufficient project does not crash.
- When no ready dataset exists, the detail pane shows an honest
  `data-test="dataset-insufficient-detail"` card: “该快照样本不足，仅作记录…” (`:220-231`).
- Create flow already reloads the list; insufficient rows are now visible after creation.

**Covering test** — `education-task12.test.ts:538-...`: empty project, create returns
`insufficient` → one visible snapshot row, the “仅作记录” detail, and no whole-page
empty state.

### I9 — education reused READ/WRITE error copy and discarded backend messages

**Changed**
- `frontend/src/features/research-workspace/api/client.ts`
  - `RvError`/`RvApiError` gained `detail` (`:28`, `:36`) and `request()` records the raw
    backend message on HTTP errors / envelopes (`:329`, `:337`). The global
    `mapResearchError` is unchanged.
  - New `mapEducationError` (`:152`) + `toEducationError` (`:202`): 401/403/429 reuse the
    neutral auth copy; known education codes (`PACK_NOT_APPROVED`, `PACK_NOT_PUBLISHABLE`,
    `PACK_NOT_FOUND`, `SNAPSHOT_FAILED`, `KB_PUBLISH_FAILED`, `INVALID_INPUT`, `NOT_FOUND`)
    use the backend message; other 409 → “知识包状态已变化…” ; other 5xx → “科研服务暂时不可用…”;
    no “文件已在别处修改” / “你的论文已保存” in education flows.
- `stores/education.ts` all error paths use `toEducationError` (lines 131, 155, 172, 191,
  208, 227, 244, 263, 294, 319).

**Covering tests** — `education-store.test.ts:376-...`: PACK_NOT_APPROVED 409, KB_PUBLISH_FAILED
503, feature-off NOT_FOUND 404 and code-less 5xx. Updated the tests that encoded the old
wording (`education-store.test.ts` unknown error, `education-workspace.test.ts` overview
failure copy, `education-task12.test.ts` snapshot-create failure copy).

### I10 — feature flag: header segment always visible

**Changed**
- `frontend/src/features/research-workspace/shell/SegmentedWorkspace.vue:76-86` — options is
  a computed list; the education segment is included when
  `isEnvFlagOn(import.meta.env.VITE_EDUCATION_RESEARCH_ENABLED)` **or** the current
  `modelValue === 'education'` (deep link keeps a selected tab).
- `frontend/playwright.config.ts:36` and `frontend/package.json:16` — `e2e:mock` / its Vite
  webServer run with `VITE_EDUCATION_RESEARCH_ENABLED=1`.

**Covering tests** — `education-workspace.test.ts:161-196`: flag on → three segments +
emit; flag off + read → two segments; flag off + education → segment retained and active.

### I11 — verification gap for the two new UI write actions

**Changed** — `frontend/e2e/research-education.spec.ts`
- Header comment now describes the two UI writes (no stale “no manual save-finding UI”).
- Mock state owns `datasets`; `POST /edu/datasets` creates a stateful row; analysis POST no
  longer fabricates a finding.
- Journey now clicks **新建快照** (`:375`) and asserts the new row, then clicks
  **保存为发现** (`:397`), asserts navigation to findings and the new finding row.
- Final teacher-card assertion updated to the real saved applicability
  (十一月学情快照 …), because the finding is now produced by the UI save instead of
  a hardcoded mock finding.

**Command / result** — the bundled Playwright Chromium is not installed on this machine,
so the mocked spec ran with system Chrome through a temporary config
(`frontend/e2e/_pw-edu-fix.temp.config.ts`, deleted afterwards; `cwd` = frontend,
`channel: 'chrome'`, `VITE_EDUCATION_RESEARCH_ENABLED=1`):
`E2E_PORT=5988 pnpm exec playwright test --config e2e/_pw-edu-fix.temp.config.ts research-education.spec.ts`
→ `3 passed (11.0s)`.

---

## Minor

### M1 — U+FFFD docstring + non-dict aggregate items
- `services/research-vnext/research_vnext/core/education/analysis.py:44` — docstring fixed
  (“中声明的分析类型”).
- `analysis.py:65-78` — `_list_items` / `_dict_items`; gaps/mastery/errors filter non-dict
  items and count them as dropped (`:123`, `:170`, `:219`); trend guards non-dict `trend`,
  non-list labels/values and non-dict series entries; `run_analysis` treats a non-dict
  top-level aggregates as `{}` (`:350-353`).
- Tests: `tests/unit/test_education_analysis.py:151-195` (malformed items per kind,
  all-malformed → insufficient, non-list container, non-dict aggregates, trend malformed
  series, non-dict trend). Command: `.venv/Scripts/python.exe -m pytest tests/unit/test_education_analysis.py -q`
  → `20 passed`.

### M2 — acceptance matrix referenced a nonexistent endpoint
- `docs/research-workspace/ACCEPTANCE-MATRIX.md:107` now cites the real publish response
  `{knowledge_doc_id, pack_id}` plus `GET .../knowledge-packs/{pack_id}` returning
  `status="published"` with the same doc id.

### M3 — review feedback leaked across packs
- `ReviewPanel.vue:127-134` — watcher on `livePack.value.id` clears `message` and `busy`.
- Test: `education-findings.test.ts` “切换知识包时清掉上一个包的发布反馈”.

### M4 — “审核人：未提交” after a review
- Covered by I5 UI: approved/rejected/published with an empty reviewer show `已记录`
  (`ReviewPanel.vue:140-150`), with tests in `education-findings.test.ts:736-...`.

---

## Suites run (exact commands / results)

| Area | Command | Result |
|---|---|---|
| 8000 focused | `services/api/.venv/Scripts/python.exe -m pytest tests/test_research_edu_router.py -q` | 24 passed |
| 8000 gateway retry | `... -m pytest tests/test_research_gateway_retry.py -q` | 18 passed |
| 8000 education suites | `... -m pytest tests/test_research_edu_router.py tests/test_research_gateway_retry.py tests/test_education_publish.py tests/test_education_analytics.py tests/test_education_demo.py -q` | 68 passed |
| 8000 ruff | `... -m ruff check app/gateway/research_gateway.py app/gateway/research_edu_router.py tests/test_research_edu_router.py` | All checks passed |
| 8300 unit | `services/research-vnext/.venv/Scripts/python.exe -m pytest tests/unit/test_education_analysis.py -q` | 20 passed |
| 8300 integration | `... -m pytest tests/integration/test_education_routes.py -q` | 19 passed (real PG) |
| 8300 combined | `... -m pytest tests/unit/test_education_analysis.py tests/integration/test_education_routes.py tests/migration/test_0020_education.py -q` | 43 passed |
| 8300 ruff (changed analysis) | `services/api/.venv/Scripts/python.exe -m ruff check services/research-vnext/research_vnext/core/education/analysis.py` | All checks passed |
| Frontend unit | `cd frontend && pnpm vitest run test/research-workspace` | 9 files / 115 tests passed |
| Frontend typecheck | `cd frontend && pnpm typecheck` | exit 0 (vue-tsc --noEmit) |
| Mocked E2E (system Chrome) | `E2E_PORT=5988 pnpm exec playwright test --config e2e/_pw-edu-fix.temp.config.ts research-education.spec.ts` | 3 passed |

Notes on verification:
- The first combined 8300 run showed one failure
  (`test_list_analyses_returns_created_rows`); it passed in isolation and on the full
  rerun (43 passed), so it is an ordering/DB-reuse flake, not a regression from these
  changes.
- `ruff` default rules report pre-existing `UP017` (`service.py:78`) and import-sort
  findings in the two 8300 test files; these lines were not introduced by this wave
  (no import changes in those tests). The new analysis code is clean.

---

## Design notes / concerns

1. **C2 published repair**: the KB writer (`publish_pack_to_kb`) validates
   `status == "approved"`. For a `published` pack the route re-enters it with a copy whose
   `status` is set to `approved` (request payload only; DB/8300 state untouched). If the
   pack was published with a doc id that no longer exists, the repair writes a new doc and
   the response returns the **actual** KB row id; the 8300 mark remains idempotent and
   keeps the first id by design, so the pack field can differ from the repaired row in that
   already-corrupt case.
2. **Stale-write semantics**: `isStale` now treats “no project bound yet” as not stale.
   This is required so writes issued before `loadDatasets` (and the existing unit tests)
   are not dropped; once a project is bound, all cross-project late responses are dropped.
3. **I9 known-code list includes `NOT_FOUND`** so the feature-off 404 shows the backend
   “教育科研功能未启用” instead of the generic “内容不存在”.
4. **E2E**: the temp Playwright config is not committed; the committed config only adds
   the flag to the mock webServer command.
5. No schema change, no new dependency, no UI demo labels; tenant/project scoping and
   privacy behavior unchanged.
