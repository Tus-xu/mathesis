> **历史计划 / LEGACY COMPAT ONLY（2026-11-27）**：v4 仅保留旧会话兼容；
> 2026-11-30 起新会话唯一推荐路线为 `teaching_agent_v1`。不要再按本计划扩展 v4。
> 当前路由见 `docs/architecture/GUIDED-SOLVING-ROUTES.md`。

# 引导式解题 v4（异步智能体教学）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不使用离线教学脚本、不按题目分支的前提下，把现役 `socratic_solver` 升级为「读题先出 + 后台 belief + 在线 move + 提问优先 + 预算/上下段」的智能体教学引擎，并完成黑箱视觉验收。

**Architecture:** 新增 `guided_v4` 纯函数层与编排层，复用现有 reading/交互/判答/回溯/图形/学情；v4 会话在 `_enter_planning` 与 `_followup` 处委派给新引擎，旧会话保持旧路径。后台求解沿用现有 `_bg_solve_and_writeback`，增加 job 状态/代际/租约复核；belief 由求解结果转成 claim，不读取 `plan.steps` 作为教学序列。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy async / PostgreSQL JSONB / Vue 3 / Pinia / Playwright / Ark OpenAI-compatible (`deepseek-v4.1-flash`, `doubao-seed-2.0-mini`).

**Spec:** `docs/superpowers/specs/2026-11-27-guided-agent-platform-design-v4.md` + `docs/superpowers/specs/2026-11-27-guided-execution-visual-acceptance-v2.md`

## Global Constraints

- 禁止离线教学脚本、题目白名单、预置答案/话术、按题号分支；v4 不读取 `plan.steps` 作为教学序列。
- 题目可来自任意未见过的文本/图片；同一引擎覆盖简单/中档/难题/多小问。
- 所有验收黑箱：真实 UI → 公开 `/api/agent/chat` → 真实模型 → 真实 DB；不注入答案、不调内部 eval。
- 预算：简单 2–4（上限 6）、普通 5–8（10）、难题 10–15（15）；同一目标 ≤4 动作；两段题每段 ≤10、上段预留 ≥3。
- 长输出：`finish_reason=length` + 不完整结构化输出 = 拒绝，不机械补 JSON；原始 `reasoning_content` 永不进入 SSE/历史/快照/日志。
- RAG/KG：每个知识动作有检索收据；`explain/backtrack` citations 非空；回溯 ≥3 个可教学节点。
- 圈画：原图归一化 bbox `[x,y,w,h]` + `file_id/image_version/image_width/image_height`；正负对照必须不同判定。
- 不自动 commit；所有改动留在工作区由用户审阅。目标文件有非本轮未提交改动时停止并报告。
- 密钥只从本地未跟踪环境变量注入；不得写入源码/文档/日志/截图。

## Review Focus

1. **未见过的题**：不得依赖题号/题干模板；用任意新题跑通读题→move→完成。测试：Task 6 的 `test_unseen_problem_runs_same_engine` + Task 12 批量回归。
2. **引导中插问**：不能把问题当答推进；必须暂停、回答、给恢复按钮，不自动拉回。测试：Task 2/6 的 `test_question_pauses_and_offers_resume`。
3. **截断/空 JSON**：不能把半截输出当成功；必须拒绝、一次修复、诚实降级。测试：Task 3 的 `test_truncated_incomplete_json_is_rejected`。
4. **圈画坐标越界/错图**：不能把显示容器坐标当原图坐标；越界/版本不符必须拒绝并要求重标注。测试：Task 9 的 `test_bbox_out_of_bounds_rejected`。
5. **预算耗尽**：不能超发或截断伪装完成；必须收束并标未证事项。测试：Task 1/6 的 `test_budget_exhaustion_closes_honestly`。

---

### Task 1: v4 状态、预算与分段（纯函数）

**Files:**
- Create: `services/api/app/skills/socratic_solver/guided_v4/__init__.py`
- Create: `services/api/app/skills/socratic_solver/guided_v4/state.py`
- Create: `services/api/app/skills/socratic_solver/guided_v4/budget.py`
- Test: `services/api/tests/test_guided_v4_state.py`

**Interfaces:**
- Consumes: none.
- Produces:
  - `new_state(problem: dict, difficulty: str, sub_questions: list[dict]) -> dict`
  - `ensure_state(plan: dict) -> dict`
  - `public_snapshot(plan: dict) -> dict`
  - `MOVES_LIMIT: dict[str,int] = {"easy":6,"medium":10,"hard":15}`
  - `MOVES_TARGET: dict[str,tuple[int,int]]`
  - `GOAL_MAX_MOVES = 4`
  - `plan_segments(sub_questions: list[dict], difficulty: str) -> list[dict]`
  - `can_spend(state: dict, kind: str, segment_id: str|None=None) -> tuple[bool,str|None]`
  - `spend(state: dict, move: dict) -> None`
  - `segment_bridge_ready(state: dict) -> bool`

- [ ] **Step 1: Write failing tests**

```python
# test_guided_v4_state.py
def test_easy_budget_caps_at_six():
    st = new_state({"text": "x+1=2", "sub_questions": []}, "easy", [])
    assert st["budget"]["moves_limit"] == 6
    for i in range(5):
        spend(st, {"id": f"m{i}", "kind": "elicit", "goal_id": "g1", "budget_cost": 1})
    ok, reason = can_spend(st, "elicit")
    assert ok is True
    spend(st, {"id": "m6", "kind": "elicit", "goal_id": "g1", "budget_cost": 1})
    assert can_spend(st, "elicit") == (False, "budget_exhausted")

def test_goal_cap_four():
    st = new_state({"text": "q", "sub_questions": []}, "hard", [])
    for i in range(4):
        spend(st, {"id": f"m{i}", "kind": "hint", "goal_id": "g1", "budget_cost": 1})
    assert can_spend(st, "hint", goal_id="g1") == (False, "goal_cap")

def test_two_subquestions_make_two_segments_with_reserve():
    segs = plan_segments(
        [{"id": "q1", "label": "第(1)问", "text": "..."},
         {"id": "q2", "label": "第(2)问", "text": "..."}], "hard")
    assert [s["id"] for s in segs] == ["seg1", "seg2"]
    assert segs[0]["reserved_for_next"] >= 3
    assert all(s["move_cap"] <= 10 for s in segs)
```

- [ ] **Step 2: Run tests; verify import/name failures**

Run: `services\api\.venv\Scripts\python.exe -m pytest -q services\api\tests\test_guided_v4_state.py`
Expected: FAIL (module/function not defined).

- [ ] **Step 3: Implement state/budget**

`new_state` builds the JSON shape from v4 §2. `plan_segments`: 2 sub-questions → two segments; 3+ → group by `order`/`dependency` fields if present else first half/second half; 1 → one segment. `can_spend` checks terminal, hard limit, per-goal cap, segment cap, and the last-move reserve. `spend` increments `moves_used`, `goal_moves[goal_id]`, `segment_moves[segment_id]`, appends to `committed_moves`. `public_snapshot` returns only §8.3 whitelist fields.

- [ ] **Step 4: Run tests; verify PASS**

- [ ] **Step 5: Add boundary tests**

```python
def test_budget_exhaustion_closes_honestly():
    st = new_state({"text": "q", "sub_questions": []}, "easy", [])
    for i in range(6):
        spend(st, {"id": f"m{i}", "kind": "elicit", "goal_id": "g1", "budget_cost": 1})
    assert can_spend(st, "elicit") == (False, "budget_exhausted")
    assert public_snapshot({"v4": st})["can_actions"] == ["close"]

def test_single_question_has_one_segment():
    assert len(plan_segments([{"id": "q1", "text": "..."}], "medium")) == 1
```

Run and verify PASS.

---

### Task 2: 对话解释与暂停/恢复状态机（纯函数）

**Files:**
- Create: `services/api/app/skills/socratic_solver/guided_v4/dialogue.py`
- Create: `services/api/app/skills/socratic_solver/guided_v4/prompts.py`（仅 `INTERPRET_PROMPT` / `MOVE_PROMPT` / `RESUME_TEXT`）
- Test: `services/api/tests/test_guided_v4_dialogue.py`

**Interfaces:**
- `TurnIntent` dataclass: `kind, has_attempt, question_focus, kp_hint, confidence, ambiguity, reason`.
- `parse_intent(raw: str) -> TurnIntent`（拒绝未知 kind；置信度 0–1）。
- `pause_for_question(state: dict, intent: TurnIntent, checkpoint: dict) -> None`
- `answer_completed(state: dict) -> dict`（生成一次性 `resume_ticket`）
- `consume_resume_ticket(state: dict, ticket: str) -> bool`
- `restore_checkpoint(state: dict) -> dict`

- [ ] **Step 1: Write failing tests**

```python
def test_question_pauses_and_offers_resume():
    st = new_state({"text": "q", "sub_questions": []}, "medium", [])
    intent = TurnIntent(kind="knowledge_gap", has_attempt=False, question_focus="离心率",
                        kp_hint="离心率", confidence=0.9, ambiguity=None, reason="")
    pause_for_question(st, intent, {"state": "guiding", "goal_id": "g1"})
    assert st["dialogue"]["state"] == "paused_for_question"
    ticket = answer_completed(st)["resume_ticket"]["id"]
    assert st["dialogue"]["state"] == "resume_offer"
    assert consume_resume_ticket(st, ticket) is True
    assert st["dialogue"]["state"] == "guiding"
    assert consume_resume_ticket(st, ticket) is False  # 一次性

def test_low_confidence_intent_is_clarification_not_answer():
    intent = TurnIntent(kind="answer", has_attempt=True, question_focus=None, kp_hint=None,
                        confidence=0.4, ambiguity="mixed", reason="")
    assert intent.needs_clarification is True

def test_mixed_attempt_keeps_answer_candidate_unjudged():
    intent = parse_intent('{"kind":"question","has_attempt":true,"confidence":0.9,"question_focus":"为什么"}')
    assert intent.has_attempt is True and intent.kind == "question"
```

- [ ] **Step 2: Run tests; verify FAIL.**
- [ ] **Step 3: Implement.** `parse_intent` accepts only the six kinds; unknown → `kind="question", confidence=0.0, ambiguity="unknown"`. `pause_for_question` saves checkpoint + appends question; `answer_completed` issues ticket with `generation`; `consume_resume_ticket` checks ticket/generation and restores.
- [ ] **Step 4: Run tests; verify PASS.**
- [ ] **Step 5: Test consecutive questions**

```python
def test_second_question_keeps_first_ticket_invalid():
    st = new_state({"text": "q", "sub_questions": []}, "medium", [])
    pause_for_question(st, TurnIntent("question", False, None, None, 0.9, None, ""), {"state": "guiding"})
    t1 = answer_completed(st)["resume_ticket"]["id"]
    pause_for_question(st, TurnIntent("question", False, None, None, 0.9, None, ""), {"state": "guiding"})
    t2 = answer_completed(st)["resume_ticket"]["id"]
    assert t1 != t2
    assert consume_resume_ticket(st, t1) is False
    assert consume_resume_ticket(st, t2) is True
```

Run and verify PASS.

---

### Task 3: 长输出/截断治理

**Files:**
- Create: `services/api/app/skills/socratic_solver/guided_v4/long_output.py`
- Test: `services/api/tests/test_guided_v4_long_output.py`

**Interfaces:**
- `class TruncatedOutput(Exception)` with `finish_reason`.
- `ensure_complete(finish_reason: str|None, raw: str) -> None`（长度截断且不完整 → raise；完整 JSON 即使 length → 保留）。
- `parse_json_object(raw: str) -> dict`（只接受单个对象；失败 raise `TruncatedOutput` 以外 `ValueError`）。
- `trim_to_sentences(text: str, max_sentences: int) -> tuple[str,bool]`
- `strip_reasoning(content: str|None, reasoning: str|None) -> tuple[str,str]`

- [ ] **Step 1: Write failing tests**

```python
def test_truncated_incomplete_json_is_rejected():
    with pytest.raises(TruncatedOutput):
        ensure_complete("length", '{"move":"elicit","content":"先看')

def test_complete_json_with_length_is_kept():
    ensure_complete("length", '{"move":"elicit","content":"先看条件"}')  # no raise

def test_trim_to_sentence_boundary():
    text, trimmed = trim_to_sentences("第一句。第二句。第三句。", 2)
    assert text == "第一句。第二句。" and trimmed is True

def test_reasoning_never_leaks_into_content():
    content, reasoning = strip_reasoning(None, "internal chain")
    assert content == "" and reasoning == ""
```

- [ ] **Step 2: Run; verify FAIL.**
- [ ] **Step 3: Implement** per spec §6.2. `ensure_complete` uses `json.loads` on the raw object when finish_reason indicates length; if parse fails → raise. If parse succeeds → keep even if length.
- [ ] **Step 4: Run; verify PASS.**
- [ ] **Step 5: Test 4-sentence explain cap**

```python
def test_explain_capped_to_four_sentences():
    text, trimmed = trim_to_sentences("一。二。三。四。五。", 4)
    assert text.endswith("四。") and trimmed is True
```

Run and verify PASS.

---

### Task 4: Belief 转换与 job 状态

**Files:**
- Create: `services/api/app/skills/socratic_solver/guided_v4/belief.py`
- Create: `services/api/app/skills/socratic_solver/guided_v4/jobs.py`
- Modify: `services/api/app/skills/socratic_solver/main.py:559-760`（后台求解写回处）
- Test: `services/api/tests/test_guided_v4_belief.py`

**Interfaces:**
- `build_belief(solve_plan: dict, sub_questions: list[dict]) -> dict`
  - claims from `solve_plan["steps"]` `assertion/reason` + `verified`; never keep `step_no` as teaching order.
  - goals derived from sub-questions; `required_claim_ids` by matching `sub_question_id` or anchor.
- `readiness(belief: dict, goal: dict) -> bool`
- `job_update(state: dict, status: str, stage_text: str|None=None, **kw) -> None`（递增 `status_seq`）
- `job_is_current(state: dict, generation: int, lease: str) -> bool`

**Integration:** `_bg_solve_and_writeback` after writing `sol_plan` calls `build_belief` when `plan.engine=="guided_v4"` and merges `plan["v4"]["solution_belief"]` + `job.status="ready"`; on failure sets `status="failed"`, keeps parsed claims. Add `job_generation`/`lease_token` generated at launch and checked before merge.

- [ ] **Step 1: Write failing tests**

```python
def test_build_belief_does_not_expose_step_order():
    plan = {"steps": [{"assertion": "a1", "reason": "r1", "verified": True},
                      {"assertion": "a2", "reason": "r2", "verified": True}],
            "final_answer": "x"}
    b = build_belief(plan, [{"id": "q1", "label": "第(1)问"}])
    assert [c["statement"] for c in b["claims"]] == ["a1", "a2"]
    assert all("step_no" not in c for c in b["claims"])
    assert b["goals"][0]["required_claim_ids"] == ["c1", "c2"]

def test_job_generation_rejects_stale_write():
    st = new_state({"text": "q", "sub_questions": []}, "medium", [])
    st["job"].update({"generation": 2, "lease_token": "new"})
    assert job_is_current(st, 1, "old") is False
    assert job_is_current(st, 2, "new") is True

def test_partial_belief_ready_for_first_goal():
    b = build_belief({"steps": [{"assertion": "a1", "verified": True}]},
                     [{"id": "q1"}, {"id": "q2"}])
    b["goals"][0]["status"] = "done"
    assert readiness(b, b["goals"][0]) is True
    assert readiness(b, b["goals"][1]) is False
```

- [ ] **Step 2: Run; verify FAIL.**
- [ ] **Step 3: Implement** belief/job; add main.py writeback branch with `job_is_current`; on stale write, skip without failing.
- [ ] **Step 4: Run; verify PASS.**
- [ ] **Step 5: Run existing solver tests**

Run: `services\api\.venv\Scripts\python.exe -m pytest -q services\api\tests\test_socratic_solver.py services\api\tests\test_socratic_v2.py`
Expected: PASS (legacy unaffected).

---

### Task 5: 知识上下文适配（RAG + KG）

**Files:**
- Create: `services/api/app/skills/socratic_solver/guided_v4/knowledge.py`
- Test: `services/api/tests/test_guided_v4_knowledge.py`（用 fake rag/kg，不连真实库）

**Interfaces:**
- `@dataclass KnowledgeContext: query, chunks, kg_path, coverage, trace_id, degraded`
- `retrieve(db, rag, problem_text, goal_text, student_text, kp_codes=None) -> KnowledgeContext`
- `require_citations(ctx: KnowledgeContext) -> list[dict]`（空 → `MissingCitations`）
- `build_backtrack(db, problem_text, goal_text, query, kp_code=None) -> dict | None`（复用 `backtrack.build_backtrack_plan`；≥3 节点校验）

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.asyncio
async def test_retrieve_uses_goal_and_student_question():
    fake = FakeRag(chunks=[{"chunk_id": "c1", "quote": "离心率"}])
    ctx = await retrieve(None, fake, "椭圆题", "建立切点条件", "离心率怎么求")
    assert "离心率" in ctx.query and len(ctx.chunks) == 1 and ctx.coverage > 0

@pytest.mark.asyncio
async def test_explain_without_citations_is_rejected():
    with pytest.raises(MissingCitations):
        require_citations(KnowledgeContext(query="q", chunks=[], kg_path=[], coverage=0, trace_id="t", degraded="no_hit"))

@pytest.mark.asyncio
async def test_backtrack_requires_three_nodes():
    # fake builder returns 2 nodes → None or degraded card
    card = await build_backtrack(None, "题", "目标", "离心率", builder=fake_two_node_builder)
    assert card is None or card["degraded"]
```

- [ ] **Step 2: Run; verify FAIL.**
- [ ] **Step 3: Implement** using `ctx.rag.retrieve`/existing pipeline; cache key includes problem revision/goal/concept; trace persisted by engine. Do not invent citations when low coverage.
- [ ] **Step 4: Run; verify PASS.**

---

### Task 6: Move 引擎核心

**Files:**
- Create: `services/api/app/skills/socratic_solver/guided_v4/engine.py`
- Test: `services/api/tests/test_guided_v4_engine.py`（fake executor + fake LLM，不调真实模型）

**Interfaces:**
- `async def enter_guiding(executor, session, ctx, meta) -> AsyncGenerator[dict,None]`
- `async def handle_followup(executor, session, params, ctx, meta) -> AsyncGenerator[dict,None]`
- `async def decide_move(executor, session, ctx, student_text=None) -> dict`
- `validate_move(state, move, knowledge) -> None`（预算/泄题/长度/citations/图参数）
- Move schema: `{move, goal_id, content, choices, correct_index, expect, citations, figure, reason_code}`

**Flow:** load state → interpret text (Task 2) → if question: pause, answer (RAG/backtrack), resume card → else judge attempt (choice exact match or `executor._judge`) → correct: goal done, next move; wrong: feedback + deterministic backtrack; partial: hint; then decide next move. If goal evidence not ready: emit `socratic_wait` with job stage; no 150s block.

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.asyncio
async def test_unseen_problem_runs_same_engine(fake_executor, fake_llm):
    events = [e async for e in enter_guiding(fake_executor, fake_session("任意新题"), fake_ctx(), {})]
    assert any(e["data"].get("card_type") == "socratic_step_choice" for e in events if e["type"] == "card")
    assert not any("step_no" in str(e) for e in events)

@pytest.mark.asyncio
async def test_question_pauses_and_offers_resume(fake_executor, fake_llm):
    events = [e async for e in handle_followup(fake_executor, fake_session("q"), {"question": "离心率怎么求"}, fake_ctx(), {})]
    types = [e["data"].get("card_type") for e in events if e["type"] == "card"]
    assert "socratic_qa" in types and "socratic_resume" in types

@pytest.mark.asyncio
async def test_wrong_choice_forces_backtrack(fake_executor, fake_llm):
    events = [e async for e in handle_followup(fake_executor, fake_session("q"), {"tutor_action": "attempt", "question": "错误方向"}, fake_ctx(), {})]
    assert any(e["data"].get("card_type") == "socratic_backtrack" for e in events if e["type"] == "card")
```

- [ ] **Step 2: Run; verify FAIL.**
- [ ] **Step 3: Implement** engine with small prompts. `decide_move` calls `executor._chat` scene `guided_v4_move` with JSON schema; parse via Task 3; validate; fallback to deterministic `elicit` with `executor._step_choices`. Use `socratic_step_choice` card for choices; `socratic_interaction` only if a material builder is explicitly requested. Persist `committed_moves`, `budget`, `dialogue`, `evidence` atomically via `executor._write_plan_merge`.
- [ ] **Step 4: Run; verify PASS.**
- [ ] **Step 5: Add wait/bridge tests**

```python
@pytest.mark.asyncio
async def test_wait_card_when_belief_not_ready(...):
    assert "socratic_wait" in card_types

@pytest.mark.asyncio
async def test_bridge_after_first_segment(...):
    assert "socratic_bridge" in card_types
```

Run and verify PASS.

---

### Task 7: main.py 挂点 + 快照端点

**Files:**
- Modify: `services/api/app/skills/socratic_solver/main.py:219`（run 分支）、`main.py:1306`（`_enter_planning` 入口）、`main.py:1878`（`_followup` 入口）、`main.py:489-505`（v4 state 初始化）
- Modify: `services/api/app/gateway/agent_router.py`（新增 `GET /api/agent/tutor/sessions/{id}/state`；动作白名单扩 `wait_continue/share_thought/resume_goal/enter_next_segment/retry_belief/abandon_problem`）
- Test: `services/api/tests/test_guided_v4_integration.py`

**Interfaces:**
- `is_v4_session(session) -> bool`
- `snapshot_payload(session) -> dict`
- Feature flag `settings.guided_engine_v4: bool = True`（config.py）

- [ ] **Step 1: Write failing tests**（用 TestClient/httpx；fake skill；登录 fixture）
  - `test_snapshot_hides_claims_and_reasoning`
  - `test_snapshot_rejects_other_user`
  - `test_v4_followup_delegates_to_engine`
  - `test_legacy_session_unchanged`
- [ ] **Step 2: Run; verify FAIL.**
- [ ] **Step 3: Implement** branch + endpoint. `_new_problem` sets `plan["engine"]="guided_v4"` and `plan["v4"]=new_state(...)` when flag on; `_enter_planning` delegates; `_followup` delegates when stage not reading. Snapshot only whitelist fields.
- [ ] **Step 4: Run; verify PASS.**
- [ ] **Step 5: Run full socratic test suite**

Run: `services\api\.venv\Scripts\python.exe -m pytest -q services\api\tests\test_socratic_solver.py services\api\tests\test_socratic_v2.py services\api\tests\test_sgv4_compat.py`
Expected: PASS.

---

### Task 8: 前端 thinking/wait/QA/resume/bridge 卡

**Files:**
- Create: `frontend/src/components/chat/SocraticThinkingStatus.vue`
- Create: `frontend/src/components/chat/SocraticWaitCard.vue`
- Create: `frontend/src/components/chat/SocraticQaCard.vue`
- Create: `frontend/src/components/chat/SocraticResumeCard.vue`
- Create: `frontend/src/components/chat/SocraticBridgeCard.vue`
- Modify: `frontend/src/components/chat/MessageBubble.vue`
- Modify: `frontend/src/pages/student/DialogView.vue`（动作发送）
- Modify: `frontend/src/composables/useChat.js`（快照轮询；等待态允许输入）
- Test: `frontend/test/guided-v4-cards.test.ts`

**Interfaces:**
- Cards: `socratic_wait` `{stage_text,elapsed_ms,can_continue,session_id,resume_ticket?}`; `socratic_qa` `{question,answer,citations,resume_ticket}`; `socratic_resume` `{goal_label,resume_ticket}`; `socratic_bridge` `{claims,remaining_goals,bridge_ticket}`.
- Emits: `wait:continue`, `wait:thought`, `wait:ask`, `resume`, `bridge:continue`.
- `pollTutorState(sessionId)` → `GET /api/agent/tutor/sessions/{id}/state`，1s→2–5s 退避，终态停止。

- [ ] **Step 1: Write failing Vitest tests**：渲染各卡、按钮 emit、wait 轮询到 ready 后按钮变“继续引导”、qa 引用展开、resume 只发一次。
- [ ] **Step 2: Run `pnpm -C frontend test`；verify FAIL.**
- [ ] **Step 3: Implement components + dispatch + polling.**
- [ ] **Step 4: Run tests + `pnpm -C frontend typecheck`；verify PASS.**
- [ ] **Step 5: Browser smoke**（live）：输入文字题，截图首卡/等待/恢复。

---

### Task 9: 圈画原图坐标契约

**Files:**
- Modify: `frontend/src/components/chat/AnnotateCanvas.vue:193-255`
- Modify: `frontend/src/pages/student/DialogView.vue:505-516`
- Modify: backend annotate handler in `main.py`（校验 bbox/image meta）
- Test: `frontend/test/annotate-original-coords.test.ts` + `services/api/tests/test_guided_v4_annotate.py`

**Interfaces:** 上行 payload 增加 `file_id,image_version,image_width,image_height,bbox_norm`；后端 `validate_bbox(payload) -> None|error`。

- [ ] **Step 1: 写失败测试**：容器缩放后 bbox 仍映射原图；越界/负面积拒绝；同图同框数不同位置判定不同。
- [ ] **Step 2: 跑测试 verify FAIL.**
- [ ] **Step 3: 实现坐标换算与校验。**
- [ ] **Step 4: 跑测试 verify PASS.**

---

### Task 10: conic 切线/垂线/距离

**Files:**
- Modify: `services/api/app/services/figure_renderer.py`（conic params）
- Modify: `frontend/src/components/mathx/FigureConicInteractive.vue`
- Test: `services/api/tests/test_figure_conic.py`（新增）+ `frontend/test/figure-conic-tangent.test.ts`

**Interfaces:** conic params 新增 `tangent`, `normal_through_origin`, `distance`, `max_distance`；前端 props 同名；所有坐标由 `a,b,t` 推导。

- [ ] **Step 1: 写数学失败测试**：t=30/45/60、极值 a−b、a=5,b=3 → t≈37.7612°, d=2；切线-椭圆单交点。
- [ ] **Step 2: 跑测试 verify FAIL.**
- [ ] **Step 3: 实现后端 spec + 前端联动。**
- [ ] **Step 4: 跑测试 verify PASS.**

---

### Task 11: 回溯卡行为修复

**Files:**
- Modify: `frontend/src/components/chat/SocraticBacktrackCard.vue:223-224`
- Modify: `frontend/src/components/chat/MessageBubble.vue:126-129`
- Test: `frontend/test/backtrack-card.test.ts`

**Interfaces:** `open` 默认 false；`watch(layers)` 不自动弹；只允许一个 Teleport；新增 `emit('resume')` 发 `resume_goal`。

- [ ] **Step 1: 写失败测试**：历史卡不自动弹；两次挂载只有一个弹层；点“回到这道题”emit resume。
- [ ] **Step 2: 跑测试 verify FAIL.**
- [ ] **Step 3: 实现。**
- [ ] **Step 4: 跑测试 verify PASS.**

---

### Task 12: 黑箱验收脚本与 Workflow

**Files:**
- Create: `frontend/e2e/guided-v4-acceptance.mjs`
- Create: `docs/superpowers/evidence/guided-v4/README.md`
- Workflow script: inline（phases: Setup / Text / Image+Interrupt / Fault / BigProblem / Review）

**Cases:** A 文字简单、B 文字中档+错选+插问、C 文字难题、D 图片正负圈画、E 异步等待、F 插问/回溯、G 截断/限流、H 两段桥接、I 批量 ≥12 题、J 大题原图最后。

- [ ] **Step 1: 写脚本**：真实登录、新会话、截图链、`manifest.json`、trace；断言无 `reasoning_content`、无 fixture 注入。
- [ ] **Step 2: 跑 A/B 用例；verify 截图与快照。**
- [ ] **Step 3: 跑 D/E/F；verify 正负对照、等待、恢复。**
- [ ] **Step 4: 跑 I 批量；verify 同一引擎、citations、预算。**
- [ ] **Step 5: 最后跑 J 大题；verify 两段、动态图、数学真值。**
- [ ] **Step 6: Workflow 汇总独立评审；输出验收矩阵与证据索引。**

---

## Self-Review

- **Spec coverage:** §3 异步（Task 4/6/7/8）、§4 插问（Task 2/5/6/8）、§5 预算分段（Task 1/6）、§6 长输出（Task 3/4）、§7 RAG（Task 5）、§9 圈画/图形（Task 9/10）、§12 验收（Task 12）均有任务。
- **No per-problem scripts:** Task 6 的 move schema 与 Task 12 的未见题用例共同约束；生产目录静态检查加入 Task 12 Step 1。
- **Type consistency:** `new_state`/`can_spend`/`spend`/`readiness`/`job_is_current`/`public_snapshot` 名称在后续任务一致。
- **Review Focus:** 五个高风险输入各有测试（Task 1/2/3/6/9/12）。
- **Proportion:** 计划只锁接口、测试与文件，不写完整实现。

## Execution Handoff

用户已明确要求「多子代理 + Workflow + superpowers，全程自主运行直至视觉验收」，因此不等待执行方式选择，直接按 Task 1→12 推进；每个 Task 由实现子代理完成、独立评审子代理验收，最后 Workflow 汇总视觉验收。
