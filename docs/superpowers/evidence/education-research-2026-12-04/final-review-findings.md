# Final review fix wave — complete findings

Branch: `feat/education-research`, worktree `D:/zxsy-math-arena-edu`, HEAD `b30bec6`.
Base for this wave: `b30bec6`. One fixer owns backend and frontend; commit path-scoped (never `git add .`).

## Critical

### C1. `/api/research-v1` catch-all bypasses both education gateway guarantees
`services/api/app/gateway/research_gateway.py:113` catch-all forwards both `/api/research-vnext` and `/api/research-v1` to 8300 (`:442-456`), but the protected education routes are registered only under `/api/research-vnext` (`research_edu_router.py:79-82`). 8300 mounts the education router under both prefixes, so `/api/research-v1/projects/{id}/edu/datasets` and `/api/research-v1/.../knowledge-packs/{id}/publish` reach 8300 raw: client aggregates can be persisted, and publish can mark a pack published with an arbitrary `knowledge_doc_id` without any KB write.
Fix direction (minimal, safe): make the catch-all reject education paths under the non-canonical prefix with 404 `EDUCATION_V1_UNSUPPORTED` (do not duplicate handlers), so the only path is `/api/research-vnext` through the gateway handlers. Add tests: v1 POST dataset → 404 and 8300 not called; v1 POST publish → 404.

### C2. Publish can mark a pack `published` while the KB write is lost, unrecoverably
`services/api/app/gateway/research_edu_router.py:276-306`: `publish_pack_to_kb` only flushes; 8300 mark runs before the request-end commit (`database.py:32-42`). If the mark commits but the later commit fails, or the mark response is lost, 8300 says `published` with a `knowledge_doc_id` that has no KB row, and retry is rejected 409 `PACK_NOT_APPROVED`.
Fix direction: commit the KB transaction before calling the 8300 mark; treat `publish_pack_to_kb` as idempotent on retry. When the fetched pack is already `published` (whether the doc exists or not), re-enter the idempotent KB writer to ensure the row exists, then `mark_pack_published` (idempotent) and return success. Keep 409 only for statuses other than `approved`/`published`. Add a test for the published-but-missing-doc repair path.

## Important

### I3. Flag off does not disable most education endpoints
`EDUCATION_RESEARCH_ENABLED=0` only gates the two vnext route dependencies (`research_edu_router.py:60-76`, `main.py:328-330`); the catch-all forwards every other `/edu/*` path (GET lists, POST analyses/findings/packs/review) and the v1 bypass above.
Fix direction: in the catch-all add an education-path guard for both prefixes that returns 404 when the flag is off, for every method. Tests: flag-off GET datasets list → 404; flag-off v1 POST → 404.

### I4. Snapshot failure does not roll back the AsyncSession
`research_edu_router.py:207-210` returns 503 without `await db.rollback()`, so `get_db` can raise `PendingRollbackError` and produce a 500 instead. Also check the publish failure branch for the same problem.
Fix: roll back before returning the 503/502 envelope; add a test asserting rollback (real dependency or fake session that records rollback).

### I5. `pack.reviewer` never populated → review panel says “审核人：未提交” after approval
`services/research-vnext/research_vnext/core/education/service.py:417-459` updates status/checks but never sets `pack.reviewer`; `pack_public_dict` returns `""`; `frontend/.../education/components/ReviewPanel.vue:66` renders `reviewer || '未提交'`.
Fix: populate `pack.reviewer` at review time from the acting identity available at 8300 (the HMAC access context actor id — inspect what the route has; use it verbatim, no invented display name). In the UI, when approved/rejected and reviewer is an id, show a short id or “已记录”; never show “未提交” for a completed review. Add a service/route test asserting the returned pack carries the reviewer.

### I6. Write responses are not project-guarded; 409 recovery can flip the store back
`frontend/src/features/research-workspace/stores/education.ts:134-152, 171-187, 206-222, 241-257, 270-287, 289-314` (409 at 308). All six write actions mutate after `await` without `isStale(projectId)`; `publishPackAction`'s 409 calls `loadPacks(oldProjectId)`, whose `beginProject` flips `activeProjectId` back and wipes the new project.
Fix: after every await, `if (isStale(projectId)) return null` before mutating; in the 409 branch only `await loadPacks(projectId)` when `!isStale(projectId)`. Add “write resolves after project switch” tests.

### I7. Findings retry can strand the workspace in permanent loading
`frontend/.../education/FindingsView.vue:369-372` retry only loads findings/packs after a dataset failure; those succeed and clear `error`, leaving `loaded=false` with no retry, so Overview/Dataset/Analysis show “正在读取研究数据…” forever.
Fix: `FindingsView.reload` bootstraps datasets first (`if (!store.loaded) await store.loadDatasets(pid); if (!store.loaded) return;`), with its own booting state, then findings/packs. Add a regression test: dataset failure → findings retry success → overview no longer stuck.

### I8. A newly created `insufficient` snapshot is invisible
`frontend/.../education/DatasetView.vue:37-77` + submit 513-517: with no ready dataset, `createDataset` returning `insufficient` leaves `currentDataset=null`, so the whole list block is replaced by “样本不足”; the modal closes with no visible result and users create duplicates.
Fix: render the snapshot list whenever `datasets.length > 0` (independent of `currentDataset`), with an honest detail state “该快照样本不足，仅作记录”; after create, show the created snapshot even when insufficient. Add a test: empty project + create returns insufficient → row visible.

### I9. Education reuses READ/WRITE error copy and discards backend messages
`frontend/.../api/client.ts:89-101` via `stores/education.ts` `toRvError`: 409 always says “文件已在别处修改…”, 5xx says “AI 服务暂时不可用。你的论文已保存。”, feature-off 404 says “内容不存在…”, even for `PACK_NOT_APPROVED`/`PACK_NOT_PUBLISHABLE`/`SNAPSHOT_FAILED`/`KB_PUBLISH_FAILED`.
Fix: education-scoped mapping (store or small wrapper) keyed by `code`/status, using the backend `message` for known codes and neutral education copy otherwise; do not change the global READ/WRITE mapper. Update the Task 12 test that locks the old wording.

### I10. Feature flag: header segment always visible
`shell/SegmentedWorkspace.vue:62-66`, `shell/GlobalHeader.vue:17-22` always show 教育科研, while landing is gated (`landing/ResearchLanding.vue:190-193`). With `VITE_EDUCATION_RESEARCH_ENABLED=0` users can enter a workspace whose endpoints 404.
Fix: gate the education segment with `isEnvFlagOn`, but keep it visible when the current mode is education (deep link). Add a component test for both flag states.

### I11. Verification gap for the two new UI write actions
`frontend/e2e/research-education.spec.ts` never clicks 新建快照 or 保存为发现; its header comment says there is no manual save-finding UI.
Fix: extend the mocked E2E to create a snapshot and save a finding through the UI, assert the new rows, and update the stale comment; ensure `e2e:mock` runs with `VITE_EDUCATION_RESEARCH_ENABLED=1` (script/webServer env). Controller will add live screenshots afterwards.

## Minor (include only these, cheap)
- M1. `research_vnext/core/education/analysis.py:44` U+FFFD in docstring; also guard non-dict aggregate items (`dict(item)`/`item.get`) so malformed input yields 422/insufficient, not 500.
- M2. `docs/research-workspace/ACCEPTANCE-MATRIX.md:107` references nonexistent `GET .../consumption-preview`; replace with the real pack GET/response evidence line.
- M3. `ReviewPanel.vue:124-125` feedback message leaks across packs; reset `message`/`busy` when `livePack.id` changes.
- M4. `ReviewPanel.vue:66` “审核人” label must not claim “未提交” when a review exists (covered by I5 UI part).

## Constraints
- No new dependencies; no schema change beyond what is strictly required (prefer none).
- Keep 8300 tenant/project scoping and privacy behavior unchanged except the fixes above.
- Do not weaken the demo flag behavior; do not add UI demo labels.
- Tests: add the listed regressions; run focused suites for both services and frontend, full education-related suites, typecheck; report commands and output.
- Commit only files you changed, with explicit `git add -- <paths>`; no `.env`, no `vite.demo.config.js`, no evidence binaries.
- Do not push, merge, or open a PR.
