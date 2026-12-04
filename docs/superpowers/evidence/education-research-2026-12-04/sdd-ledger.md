# SDD ledger — plan: docs/superpowers/plans/2026-12-04-education-research-integration.md

Worktree: D:/zxsy-math-arena-edu (branch feat/education-research)
Base commit: c79617c
Spec: docs/superpowers/specs/2026-12-04-research-education-module-design.md (copied into worktree)
Plan baseline: prototype SHA256 7efcc0cd33efaf37fddc398cc4fcc9589f9afa59362d4b31bdb2217adb33b8e1

## Pre-flight scan

| Pair / task | Produces → Consumes | Finding / ruling |
|---|---|---|
| T1 docs ↔ all | contract/visual clauses | clean; T1 must land before code review |
| T2 models → T4 service | `Education*Row`, Pydantic inputs | clean; T2 table names `research_education_*` chosen over design `edu_*` for 8300 naming consistency |
| T3 analysis → T4 service | `run_analysis(kind, aggregates)` | clean |
| T4 routes → T6 gateway | `GET .../knowledge-packs/{id}`, publish | added GET pack to T4; T6 uses it |
| T5 payload → T5b demo | `EducationSnapshotPayload.source` | T5 interface updated with `source`; T5b only overrides when flag on and real payload insufficient |
| T5b demo ↔ global "no fabricated data" | demo fixture | Ruling: flag-gated demo fixture is an explicit local/demo exception; `source="demo_fixture"` must be stored; production default off; no UI mock badge per product request |
| T6 gateway → T7 publish | pack dict / `knowledge_doc_id` | clean |
| T7 KB → T6 gateway | `publish_pack_to_kb` | clean; publish only after status=approved and 3 checks true |
| T8 client/store → T9/T10 | TS types/actions | clean |
| T9 workspace ↔ T11 presets | `ResearchMode`, `AgentContext.mode` | T9 changes `AgentContext.mode` first; T11 only adds presets; no duplicate type change |
| T9/T10 AI chat ↔ design §8 structured | chat reuse | Ruling: v1 reuses existing Research Agent chat (Markdown + evidence); structured insight card deferred; recorded in plan Execution Notes |
| T10 charts → ECharts | `chartPaletteFrom` | clean |
| T11 landing flag | `VITE_EDUCATION_RESEARCH_ENABLED` | clean; route remains for deep links, API 404 when backend flag off |
| T1/T9 visual spec ↔ prototype | soft gradient | Ruling: only education area gets ambient gradient/compact charts; no big dashboard hero |

Self-consistency: each task's test names match its interfaces; T4 publish body `knowledge_doc_id` matches T6/T7; T5b source field matches T5; T9/T11 mode types consistent.


Task 1: implemented d6e3ed3 (DONE_WITH_CONCERNS: matrix uses new G section because E1-E8 existed; observation only). Review dispatched.

Task 1: review round 1 — Important 1-6 open.
Ruling: table names `research_education_*` are authoritative for this plan; update design doc §7 from `edu_*` and mark conceptual aliases.
Ruling: "研究设置" is a secondary settings panel inside the education workspace, not a fifth first-class view; contract's three-thing scope stays.
Ruling: §77 allows a minimal review-record/state extension; reuse Project/Agent/KB, no generic approval/flow engine.
Ruling: acceptance A-scope note: A9/A10 apply to READ/WRITE/Agent shell; education visual follows VISUAL-SPEC §7.1 and G rows; runtime token is #4F46E5 (doc #0A6CFE is historical drift).
Ruling: visual exception may use `--rw-edu-gradient-brand` (alias of global gradient) for brand/CTA/avatar/insight accent/progress; components still use var(--rw-*), no >16px data-card radius, no decorative glassmorphism.
Ruling: commit the plan and prototype baseline in the Task 1 fix commit for reproducibility.
Deferred minor: AGENTS.md stale "two workspaces" line; full path/status of plan; duplicate-capability note refined in design doc.

Task 1: fix 0bfcb41; scoped re-review dispatched (Important 1-6).
Ruling for Task 2: the brief's `pg_session` fixture does not exist; use the real-PG `pg_url` / `mig_env` patterns from tests/conftest.py and tests/migration/test_migration_roundtrip.py, preserving the test intent (real PostgreSQL, isolated schema).

Task 1: complete (commits c79617c..0bfcb41, review clean after fix round 1).
Task 1: minor (deferred): E5 evidence cell lost concrete knowledge_docs row check; VISUAL-SPEC §2 token block still lists #0A6CFE (note at :131 sets precedence); prototype literal-color clarification; README nits; plan injected-data note vs committed baseline; §77 could clarify education tables.

Task 2: implemented c2c376e (DONE; tests 4 passed, migration suite 10 passed, contract 23 passed). Review dispatched.

Task 2: review approved with 1 Important — ORM `tenant_id index=True` creates implicit indexes absent from migration (existing 0017 pattern too). Fix round 1: drop `index=True` on the five models' tenant_id to match the composite index; no migration change. Carry `analysis.status` vocabulary `ok|insufficient` into Task 4.

Task 2: complete (commits 0bfcb41..d2c35b4, review clean after fix round 1).
Task 2: minor (deferred): analysis.status vocabulary `ok|insufficient` must match Task 4; `id` default uuid4 diverges from 8300 pattern; updated_at no onupdate; test import cosmetic.

Task 3: implemented 3444ee5 (DONE; 10/10 unit tests). Concern: trend labels attached per series because fixed return schema has no top-level labels. Review dispatched.

Task 3: complete (commit 3444ee5, review clean; 10/10 tests).
Task 3: minor (deferred): U+FFFD in analysis.py:44 docstring; trend per-series `labels` convention must be pinned in Task 4/10; no trend values/labels length guard; trend small-sample filter untested.
Ruling: trend payload shape for frontend is `series:[{name, values, labels}]`; Task 10 must read `series[i].labels`, not a top-level labels key.

Task 4: implemented f6825d1 (16/16 focused integration tests, dual-prefix 7/7). Concerns: re-review published pack 409 by design; Task 2 dict[str,bool] coerces checks; unused review_public_dict. Review dispatched.

Task 4: complete (commit f6825d1, review clean; 16/16 integration + dual-prefix 7/7).
Task 4: minor (deferred): duplicate 422 classes; bool check dead after Pydantic coercion; untested published re-review 409 and non-UUID publish; pack.reviewer not populated; status passthrough no assert; unused review_public_dict.

Task 5: implemented 002ce4e (DONE; 5 passed, ruff clean). Review dispatched. Concern: gap threshold uses count>=min_sample even if an average denominator is smaller.

Task 5: review needs fixes (Important 1-3).
Ruling: require both gap average denominators >= min_sample; error aggregates use distinct student counts and whitelist the five error types (unknown types never emitted/suppressed as raw text); global sample_size < min_sample => insufficient. Skip NULL mastery rows rather than coercing to 0.

Task 5: complete (commits f6825d1..5a26ac0, review clean after fix round 1; 8/8 tests, ruff clean).
Task 5: minor (deferred): record_count counts events while errors[].count counts students; global-insufficient suppressed tokens remain; whitelist drops noncanonical types by design; redundant gap guards.

Ruling: execute Task 7 before Task 6. Task 6's publish route imports Task 7's `publish_pack_to_kb`, but the plan lists Task 6 first; Task 7 depends only on Task 5's pack dict/KB models, so running 7 first removes the forward dependency without changing either task's deliverable.

Task 5b: implemented ecdb86d (DONE; demo 6 + analytics 8 passed, ruff clean). Concerns: variable dictionary changed to 7 entries (verdict/spent_ms, mastery removed); demo gaps use names not codes; no env validator. Review dispatched.

Ruling for Task 7: Task 2/4 pack has no top-level `kp_codes`. Publish reads optional `pack.get("kp_codes")` or `pack["evidence"]["kp_codes"]`; absent → `kp_ids=[]`; provided code missing from knowledge_points → InvalidPackState. Never fabricate KP links.

Task 5b: review needs fixes (Important 1-2).
Ruling: apply demo fallback to every `insufficient=True` return, including the final all-suppressed path; add 30-students/2x15-KP regression. Revert VARIABLE_DICTIONARY to Task 5's real 6-entry dictionary (mastery/occurred_at; no verdict/spent_ms) so real payload metadata is accurate; demo inherits it. Demo gaps may use display names; document that source=demo_fixture means names not codes.

Task 5b: complete (commits 5a26ac0..5590093, review clean after fix round 1; 16/16 tests, ruff clean).
Task 5b: minor (deferred): report prose says 3 insufficient exits (there are 4); TYPE_CHECKING-only annotation get_type_hints edge; demo gaps use display names; all-suppressed test isolation.

Task 7: implemented 5ff8e62 (DONE; 8/8 tests, ruff clean). Concerns: caller owns commit/rollback; embedding-dim errors are ValueError; repeated pack returns old doc; evidence serialized including kp_codes. Review dispatched.

Task 7: review Approved with 2 Important: idempotency concurrency race; evidence PII persisted verbatim.
Ruling: fix idempotency with a transaction-scoped advisory lock keyed by research_pack_id (no schema change; only this service writes research packs). Add recursive evidence PII key sanitization + nested-PII test. Also validate required content fields, non-string kp_codes, and use EMBEDDING_DIMENSION constant.

Task 7: complete (commits 5590093..ec32918, review clean after fix round 1; 10/10 tests, ruff clean).
Task 7: minor (deferred): PII sanitizer is key-based only (benign-key values/free-text pass); substring name may drop filename; no concurrency test; lock is PostgreSQL-specific.

Task 6: implemented e5e22fb (10/10 gateway tests, 28/28 with retry, ruff clean). Concern: flag-off unauthenticated returns 401 before 404; IDs pass-through strings. Review dispatched.

Task 6: review Needs fixes (Important: build_snapshot failures escape as 500; Minor: flag-off 401/403 before 404, malformed 200 pack body).
Ruling: wrap build_snapshot in try/except -> 503 SNAPSHOT_FAILED envelope + test; move flag-off check to a router-level dependency so it returns 404 before auth; guard pack JSON parse -> 502. Defer mark-specific timeout/traceparent/compensation/test gaps as minors.

Task 6: complete (commits ec32918..d521a23, review clean after fix round 1; 13/13 + 31/31, ruff clean).
Task 6: minor (deferred): snapshot-failure branch no db.rollback; malformed body 422 before flag 404; publish flag-off status-only test; IDs pass-through; mark call holds lock/timeout; traceparent not forwarded; no window order validation; success-order/status-override test gaps.
Ruling: Task 8 requires `listAnalyses`, but Task 4 routes only POST/GET-by-id; add a small Task 4b backend amendment: `list_analyses` service + `GET /projects/{id}/edu/analyses` returning `{"items"}` with project scoping and tests. This is a plan/interface gap, not a new capability.

Task 4b: implemented d362265 (19/19 focused; ruff unavailable in env). Review dispatched.

Task 4b: complete (commit d362265, review approved; 19/19 integration). Minors: no created_at tiebreak; no pagination; no direct cross-tenant test; ruff unavailable in env.

Ruling for Task 9: extend `WorkspaceMode` in api/types.ts to `'read'|'write'|'education'` instead of adding a separate `ResearchMode`. This keeps the six agent child components type-compatible (education falls through read-like branches until Task 11 adds education presets/text). Also modify `shell/ResearchWorkspaceShell.vue` onWorkspaceChange to route education; the Task 9 brief's file list omitted it and the agent child typing.

Task 8: implemented 9c6f1d4 (DONE; 9/9 store tests, full suite 33/33, typecheck exit 0). Concerns: insufficient also true on failed empty load (views render error first); shared loading; local published status. Review dispatched.

Task 8: review Approved with 4 Important robustness findings.
Rulings: fix error-blind `insufficient` (require error null / loaded), add project/stale-response guard, add publish 409 recovery by reloading packs. Keep single shared `loading` and per-call idempotency key as plan-mandated (recorded); views must render error before insufficient.

Task 8: complete (commits d362265..783a87b, review clean after fix round 1; 13/13 focused, 37/37 suite, typecheck 0).
Task 8: minor (deferred): 409 recovery can flip active project if publish response lands after switch; write actions lack stale guard; views must render error before insufficient.

Task 9: implemented 8997eee (6/6 focused, 43/43 suite, typecheck 0). Concerns: ContextChips education gets write-style until Task 11; analysis/findings placeholders; no browser screenshots. Review dispatched.

Ruling for Task 10: `ErrorDonut` needs ECharts PieChart, which `useEcharts.js` does not register; add PieChart to the existing `echarts.use([...])` in Task 10. `chartPaletteFrom(element)` must read `--rw-*` from `[data-research-app]`, not documentElement.

Task 9: review Needs fixes (Important 1-3).
Ruling: lift selected/current dataset into useEducationStore (selected ready > first ready > none), gate stats/insufficient on ready datasets, use one current dataset across Overview/Sidebar/Agent context; gate unloaded empty on loaded; provide real browser screenshot evidence via Vite + Playwright with mocked research/auth responses (READ header third segment + education route). Analysis CTAs may stay placeholder until Task 10 but label honestly.

Task 9: complete (commits 783a87b..3c92a38, review clean after fix round 1; 25/25 focused, 132 files/1329 tests, typecheck 0; screenshots at 1440/1672).
Task 9: minor (deferred): sidebar dead insufficient branch; unreachable !current branch; refresh during loaded insufficient no loading; ContextChips write-style until Task 11; read-header-1440 blank below header.
Ruling for Task 10: add EducationWorkspace.vue, EducationOverview.vue, DatasetView.vue to the file list so AnalysisView/FindingsView are actually mounted and the disabled analysis CTAs are enabled. Add PieChart to useEcharts. No READ/WRITE changes.

Task 10: implemented 0fe1b7d (DONE; 18/18 focused, 67/67 suite, typecheck 0). Concerns: no browser visual verification (jsdom no ECharts); grade/time persisted but Task 3 ignores; no separate submit-review transition. Review dispatched.

Ruling for Task 11: add `api/types.ts` to the commit to extend the `AgentPreset` union with education_interpret/hypothesis/bias/pack; add education branches to AgentPanelHeader/Composer/ContextChips and landing. Capture real browser screenshots of the education Agent presets and landing entry (Vite + Playwright mocks), not just jsdom.

Task 10: review Needs fixes (Important 1-5).
Ruling: resolve the dataset by `selectedAnalysis.dataset_id` for the result hint and Agent message; reload datasets/analyses/findings on project change and when entering a section with !loaded; disable/annotate grade/time filters (Task 3 ignores params); capture real browser ECharts screenshots via Vite+Playwright mocks. Add a mismatch test.

Ruling for Task 11 (additional): add `agent/ResearchAgentPanel.vue` to scope so education presets are actually dispatched: education_interpret/hypothesis/bias must call the existing `postChatMessage` chat path with an aggregate-only message, and education_pack must call `createPack`; do not send education presets to the read/write `/agent/tasks` preset backend. Also add `api/types.ts` for the AgentPreset union and browser screenshots of presets/landing.

Task 10: fix round 1 re-review — findings 1,2,4,5 addressed; finding 3 residual open: EducationWorkspace.loadProject unconditionally calls loadSectionData after failed datasets, loadAnalyses clears dataset error, AnalysisView stays loading. Fix round 2: gate loadSectionData on education.loaded / preserve dataset error; add workspace-path failure test; fix duplicate 1672 evidence and ConsumptionPreview outside error chain.

Task 10: complete (commits 0fe1b7d..69d0e9f, review clean after fix round 2; 34/34 focused, 1354 tests, typecheck 0; browser evidence distinct at 1672).
Task 10: minor (deferred): FindingsView.reload can clear dataset error without restoring datasets (same class, non-blocking); AnalysisView can show one stale frame during section reload; 1440 review/consumption evidence identical.

Gap found while preparing live demo (to fix after Task 11): DatasetView has no “新建快照” UI though store/backend support createDataset; AnalysisView has no “保存为发现” UI though store/backend support createFinding. Add both (small Task 9b/10b) so the demo can be created through the UI, not only API.

Live backend smoke (worktree 8001 + 8301, journey DB, demo flag on): login researcher → existing Smoke Project → create dataset 201 (source=demo_fixture, N=1284, records=18642, kps=6) → gaps analysis 201/status ok → finding 201 → pack 201 → review 200 → publish 200 (knowledge_doc_id). A pack with fake kp_code MATH-PEP-BIXI1-5.5 was correctly rejected 422 PACK_NOT_PUBLISHABLE; publish without KP codes succeeded (embedding 1024).

Task 11: implemented 6f291a1 (9/9 agent tests, 83/83 suite, vue-tsc clean, 2/2 mocked E2E at 1440/1672). Concerns: E2E uses system Chrome and route mocks, not live backend; Chromium download stalled. Review dispatched.

Task 11: review Needs fixes (Important 1-3).
Ruling: gate `hasSelection`/SelectionContextCard and READ-only prompt actions on mode !== education (or clear selection on entry); load findings before `education_pack` decides, and use local feedback instead of posting a fake user chat message when none; extend E2E to the full journey with mocks or explicitly record acceptance in the report. Live video will also cover the journey.

Task 11: fix c89f312 (selection/mode isolation, education_pack loads findings/local feedback, full mocked journey E2E 3/3; focused 10/10, 84/84, vue-tsc clean). Scoped re-review dispatched.

Task 11: re-review round 1 — findings 1-3 addressed; new Important regression: education_pack unconditionally loadFindings, clears dataset error while loaded=false, strands views in loading. Fix round 2: gate pack load on education.loaded; local feedback if not ready; test dataset-error + pack click.
Ruling: Task 12 (parallel) adds manual save-finding UI, making the no-finding feedback text accurate.

Task 11: complete (commits 6f291a1..9037bd4, review clean after fix round 2; 11/11 focused, 85/85, typecheck 0; full mocked journey E2E 3/3).
Task 11: minor (deferred): loaded=false feedback wording also covers loading; test error assertion redundant; report's no-manual-save-finding claim stale once Task 12 lands.

Task 12: implemented d24624e (9/9 focused, 94 suite, typecheck 0; demo labels removed; new snapshot + save finding UI). Review dispatched.

Task 12: review round 1 — Important 1-2 open: (1) saved evidence keys (dataset_id/sample_size/kind/summary) never rendered by FindingsView (only analysis_id/metric/value) so every saved finding shows generic 证据引用; (2) selectedAnalysisDataset falls back to currentDataset, persisting another dataset's sample_size/applicability (or sample_size 0) under analysis.dataset_id. Minors deferred: findingSaved feedback unmounts before paint; save button re-enabled after success (duplicate findings); save test uses one dataset == current; no save-failure test; modal has no Escape/focus trap; demo_fixture copy says 学生端匿名聚合.
Task 12: fix round 1/5 dispatched to implementer a20ccd11269840d10 (strict analysis.dataset_id resolution, renderable evidence, updated tests).
Task 12: fix round 1/5 (2 addressed, 0 open — renderable evidence with analysis_id/metric/value; strict analysis.dataset_id resolution, save hidden when unresolved; commits d24624e..b30bec6; focused 12/12, suite 97/97, typecheck 0). Scoped re-review: all findings addressed, no new breakage.
Task 12: complete (commits 9037bd4..b30bec6, review clean after fix round 1).
Task 12: minor (deferred): datasetForAnalysis display/interpret fallback to current dataset for historical analyses (same misattribution class, display-only, pre-existing); findingSaved feedback unmounts before paint; save button re-enabled after success; no save-failure test; modal no Escape/focus trap; demo_fixture copy says 学生端匿名聚合.

Ruling: final whole-branch review split into backend (services/*) and frontend (frontend/*) packages, both on the most capable model, run in parallel — the combined 578KB code diff plus the 115KB prototype would risk reviewer context exhaustion; each reviewer is instructed to verify the 8000↔8300 and client↔gateway seams from its side, and the controller reconciles both reports. Cost if wrong: a cross-cutting issue neither half owns could slip; mitigated by explicit seam instructions and the controller's own final verification.

Final review (backend, opus, 19734a3..b30bec6): With fixes — Critical 1 (v1 catch-all bypasses education gateway: raw aggregates + publish), Critical 2 (publish can mark published without KB row, unrecoverable), Important 3 (flag-off not enforced on catch-all), 4 (snapshot failure missing rollback), 5 (pack.reviewer empty).
Final review (frontend, opus): With fixes — Important 1 write stale guards/409 flip, 2 Findings retry dead end, 3 insufficient snapshot invisible, 4 READ/WRITE error copy, 5 header segment not flag-gated, 6 E2E never clicks create/save.
Final fix wave: one fixer (opus) with complete findings at final-fix-findings.md; includes selected minors M1-M4.

Final fix wave: commits b30bec6..5664106 (2abaf37 gateway bypass+publish repair, 240f94e reviewer+aggregate guard, 5f57aae UI stale/errors/flag, 5664106 acceptance E5 doc). Tests: 8000 68 passed + ruff clean; 8300 43 passed real PG; frontend 115 passed, typecheck 0; mocked E2E 3/3. Scoped re-review dispatched.
Live verification (restarted 8001/8301 on fixed code): v1 dataset POST 404 EDUCATION_V1_UNSUPPORTED, v1 publish POST 404, no forged dataset persisted; republish of published pack 200 with unchanged knowledge_doc_id; UI create-snapshot + run mastery + save-finding through 5187 passed (snapshot visible, finding with analysis_id/sample_size/dataset evidence chips, no demo labels, no console errors). Screenshots at docs/research-workspace/evidence/2026-12-04-live-ui/.
