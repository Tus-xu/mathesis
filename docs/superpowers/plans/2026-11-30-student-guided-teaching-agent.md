# 学生端 Teaching Agent v1 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 Prompt-first + 轻量证据状态 + 按需工具的新引导引擎替换 GuidedV4 的“固定选项/首项判对/错即回溯/动作数完成”循环，并交付可视觉验收的真实学习链路。

**Architecture:** 新引擎 `teaching_agent` 作为 `socratic_solver` 内部策略，只接管 `plan.engine == "teaching_agent_v1"` 的新会话；复用现有 gateway、SSE、消息持久化、后台求解、RAG/KG、SymPy、图形渲染与 15 种交互组件。单回合由主模型输出结构化教学动作，程序负责 schema、工具执行、判答证据、完成闸门与披露控制。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy JSONB / pytest / Vue 3 / Vitest / Playwright；模型调用复用 `SocraticSolverExecutor._chat` 与 `socratic_*` scene 路由。

**Spec:** `docs/superpowers/specs/2026-11-30-student-guided-teaching-agent-design.md`

## Global Constraints

- Python 3.12、`uv`、`pytest`；Node/pnpm；禁止 pip/npm/yarn。
- 不新建数据库表；状态写入 `TutorSession.plan["ta"]`；消息仍走 `messages.envelope`。
- 只接管 `plan.engine == "teaching_agent_v1"` 的新会话；旧 V3/V4 会话与代码零改动。
- 不删除 legacy / guided_v4 代码；开关可回退。
- 不伪造教材引用、学生证据、图形正确性或完成状态。
- 密钥只读环境变量；不写入日志、fixture、截图、commit。
- 每个任务先写失败测试，再实现，再运行测试，再按明确路径提交。
- 前端改动必须通过 `pnpm typecheck` 与相关 `pnpm test`；真实 UI 用 1440×900 截图验收。

## Review Focus

- 学生提交合法替代解法（先展开/求导/相位法）时不得被判错；Task 4/5/12 测试覆盖。
- 学生只给方向、未给结论时不得标记完成；Task 1/5/12 测试覆盖。
- 学生提问/插话后不得被强制“回到这道题”或丢失待作答卡；Task 5/6/12 测试覆盖。
- 工具超时/无教材引用时不得伪造内容或成功状态；Task 3/5/12 测试覆盖。
- 后续小问答案/最终答案不得提前出现在可见文本；Task 4/12 测试覆盖。

---

## 文件结构

后端新包 `services/api/app/skills/socratic_solver/teaching_agent/`：

| 文件 | 职责 |
|---|---|
| `__init__.py` | 导出 `ENGINE`、`is_ta_session`、`initial_plan_payload`、`enter_guided`、`handle_message` |
| `state.py` | 状态初始化/读取/证据/里程碑/完成闸门（纯函数） |
| `contracts.py` | 回合 JSON dataclass、解析、字段校验 |
| `prompts.py` | 系统提示词、回合 schema、里程碑提示词、降级文案 |
| `context.py` | 上下文构建、私有参考事实裁剪、历史摘要 |
| `tools.py` | `check_math` / `solve_subproblem` / `retrieve_textbook` / `get_prerequisites` / `make_figure` 适配器 |
| `judge.py` | 结构化交互判答、自由文本判答、证据写入 |
| `disclosure.py` | 可见文本泄题守卫 |
| `knowledge_card.py` | 模型请求的知识卡构建（真实教材/RAG + LLM body） |
| `engine.py` | 回合编排、SSE 事件、持久化 |

集成修改：
- `services/api/app/config.py` — 新开关 `teaching_agent_enabled`
- `services/api/app/skills/socratic_solver/main.py` — `_new_problem` / `handle_followup` 分支
- `services/api/app/gateway/agent_router.py` — snapshot 分支
- `services/api/app/services/figure_renderer.py` — `trig_unit_circle`

前端：
- `frontend/src/components/chat/AgentKnowledgeCard.vue`（新增）
- `frontend/src/components/chat/MessageBubble.vue`（分发新卡片）
- `frontend/src/components/chat/messageModel.js`（新 card_type/历史）
- `frontend/src/pages/student/DialogView.vue`（如需新事件）
- `frontend/test/agentKnowledgeCard.test.ts`（新增）

测试：
- `services/api/tests/test_teaching_agent_state.py`
- `services/api/tests/test_teaching_agent_contracts.py`
- `services/api/tests/test_teaching_agent_context.py`
- `services/api/tests/test_teaching_agent_tools.py`
- `services/api/tests/test_teaching_agent_judge.py`
- `services/api/tests/test_teaching_agent_disclosure.py`
- `services/api/tests/test_teaching_agent_engine.py`
- `services/api/tests/test_teaching_agent_scenarios.py`
- `frontend/e2e/teaching-agent-trig.mjs`（新增，真实浏览器）

---

### Task 1: 状态模型与完成闸门

**Files:**
- Create: `services/api/app/skills/socratic_solver/teaching_agent/__init__.py`
- Create: `services/api/app/skills/socratic_solver/teaching_agent/state.py`
- Test: `services/api/tests/test_teaching_agent_state.py`

**Interfaces:**
- Produces: `ENGINE: str = "teaching_agent_v1"`; `SCHEMA_VERSION: int = 1`
- `new_state(problem_text: str, *, image_sha: str | None = None, sub_questions: list[dict] | None = None) -> dict`
- `load_state(plan: dict | None) -> dict`
- `persist_payload(st: dict) -> dict`（返回 `{"engine": ENGINE, "ta": st, "stage": "", "phase": "guiding"}`）
- `add_evidence(st, *, message_id: str, milestone_id: str | None, claim: str, kind: str, status: str, verification: str, assistance: str) -> dict`
- `record_taught(st, *, message_id: str, milestone_id: str | None, claim: str) -> dict`
- `set_milestones(st, milestones: list[dict]) -> None`
- `mark_revealed(st, milestone_ids: list[str], message_id: str) -> None`
- `evaluate_finish(st) -> dict`（`{"allowed": bool, "status": "complete|partial|revealed|in_progress", "missing": list[str]}`）
- `public_snapshot(st) -> dict`（不含私有 spec/correct ids）

- [ ] **Step 1: Write failing tests**

`test_teaching_agent_state.py` 至少覆盖：
```python
def test_new_state_has_one_placeholder_milestone_per_sub_question()
def test_add_evidence_requires_existing_milestone_and_real_message_id()
def test_evaluate_finish_rejects_milestones_without_required_facts()
def test_evaluate_finish_accepts_all_required_facts_with_valid_evidence()
def test_taught_claim_counts_for_completion_but_revealed_does_not_master()
def test_persist_payload_is_engine_and_ta_only()
def test_public_snapshot_strips_private_interaction_spec()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_state.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: Implement `state.py`**

要点：
- `new_state` 初始化 `schema_version`、`engine`、`problem`（text/sub_questions/revision/image_sha256）、`focus=""`、`milestones`（每个子问题一个 `{id:"m1", sub_question_id:"q1", label, required_facts:[], status:"open", source_step_indices:[]}`）、`student_evidence=[]`、`taught_claims=[]`、`open_questions=[]`、`pending_interaction=None`、`summary=""`、`disclosure={"revealed_milestones":[],"blocked_leaks":0}`、`budget={"turns":0,"turns_limit":30,"tool_calls":0,"tool_limit_per_turn":2}`、`recent_turns=[]`。
- `load_state` 对缺失字段补默认值；不信任外部传入的 `status` 值。
- `add_evidence` 要求 `milestone_id` 存在于 `st["milestones"]`（或为 None 但仅在 assessment 为 question/strategy 时允许）；`status in {"valid","partial","invalid"}`；`kind in {"fact","strategy"}`；`assistance in {"independent","hinted","taught","revealed"}`；按 `(message_id, kind, normalized claim)` 去重。
- `record_taught` 把 claim 写入 `taught_claims`，并给对应里程碑记录 `assistance="taught"`（不直接改 status）。
- `evaluate_finish`：所有里程碑 `required_facts` 非空，且每个 fact 在 `student_evidence`（`status=="valid"` 且 `assistance!="revealed"`）或 `taught_claims` 中按归一化文本匹配；全部满足才 `allowed=True,status="complete"`；有 `revealed` 里程碑则 `status="revealed"`；否则 `partial/in_progress`。
- `public_snapshot` 移除 `pending_interaction.private`、`milestones[].source_step_indices` 等内部字段。

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_state.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/skills/socratic_solver/teaching_agent/__init__.py services/api/app/skills/socratic_solver/teaching_agent/state.py services/api/tests/test_teaching_agent_state.py
git commit -m "feat(teaching-agent): state model and completion gate"
```

---

### Task 2: 回合契约解析

**Files:**
- Create: `services/api/app/skills/socratic_solver/teaching_agent/contracts.py`
- Test: `services/api/tests/test_teaching_agent_contracts.py`

**Interfaces:**
- Produces: `TurnOutput`, `Assessment`, `EvidenceClaim`, `InteractionProposal`, `ToolRequest` dataclasses
- `parse_turn_output(raw: str) -> TurnOutput | None`
- `validate_turn_output(output: TurnOutput, allowed_forms: frozenset[str]) -> tuple[TurnOutput | None, str | None]`
- `normalize_claim(text: str) -> str`

- [ ] **Step 1: Write failing tests**

覆盖：合法 JSON 解析；围栏/前后杂文容忍；非法 `assessment.status` 拒绝；`interaction.form` 不在允许集合拒绝；`tool_requests` 超过 2 条拒绝；空 `reply_md` 拒绝；`finish_proposal.status` 非法拒绝；`milestone_updates` 非列表拒绝。

```python
def test_parse_minimal_turn()
def test_parse_fenced_json()
def test_reject_interaction_form_not_in_catalog()
def test_reject_more_than_two_tool_requests()
def test_reject_empty_reply()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_contracts.py -q`
Expected: FAIL

- [ ] **Step 3: Implement `contracts.py`**

要点：复用 `guided_v4.long_output.parse_json_object`/`strip_reasoning` 的健壮解析；dataclass 字段按设计文档 5.2；`validate_turn_output` 只做字段级校验，不判断教学好坏；`InteractionProposal.spec` 保持 dict；`ToolRequest.name` 允许集合由 `tools.TOOL_NAMES` 注入（避免循环导入时用参数传入）。

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_contracts.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/skills/socratic_solver/teaching_agent/contracts.py services/api/tests/test_teaching_agent_contracts.py
git commit -m "feat(teaching-agent): strict turn contract parser"
```

---

### Task 3: 工具适配器

**Files:**
- Create: `services/api/app/skills/socratic_solver/teaching_agent/tools.py`
- Test: `services/api/tests/test_teaching_agent_tools.py`

**Interfaces:**
- Produces: `TOOL_NAMES = frozenset({"check_math","solve_subproblem","retrieve_textbook","get_prerequisites","make_figure"})`
- `async execute_tool(name: str, args: dict, *, ctx, session, st: dict, plan: dict, chat_fn) -> dict`
- 返回统一 `{"ok": bool, "tool": name, "result": ..., "reason": str|None}`

- [ ] **Step 1: Write failing tests**

覆盖：
```python
async def test_check_math_valid_equivalent_expression()
async def test_check_math_unknown_when_sandbox_raises()
async def test_solve_subproblem_returns_pending_when_plan_has_no_steps()
async def test_retrieve_textbook_returns_degraded_when_no_rag()
async def test_get_prerequisites_allows_zero_edges()
async def test_make_figure_rejects_invalid_params()
async def test_unknown_tool_returns_ok_false()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_tools.py -q`
Expected: FAIL

- [ ] **Step 3: Implement `tools.py`**

要点：
- `check_math`：`args["expr"]` 与 `args["expected"]` → `mathcheck.exprs_equivalent`；异常/超时 → `{"verdict":"unknown"}`；不执行任意代码。
- `solve_subproblem`：`plan.get("steps")` 为空或 `plan.get("solve_pending")` → `pending`；否则按 `focus` 关键词过滤，最多 4 条 `{assertion, reason}`；`final_answer` 仅当 `st["disclosure"]["revealed_milestones"]` 或 `args["allow_final"]` 时返回。
- `retrieve_textbook`：`guided_v4.knowledge.retrieve(ctx.db, ctx.rag, problem, focus, query, kp_codes=...)`；返回 `chunks` 摘要 + `degraded`；异常 → `ok:false, reason:"retrieval_failed"`。
- `get_prerequisites`：`kp_graph.prereq_layers(ctx.db, code, max_depth=args.get("max_depth",3))`；无 code → `ok:false, reason:"no_kp_code"`；0 层是合法结果。
- `make_figure`：`figure_renderer.validate_figure_params` + `render_figure_frames`；非法 → `ok:false`，不抛异常给模型循环。

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_tools.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/skills/socratic_solver/teaching_agent/tools.py services/api/tests/test_teaching_agent_tools.py
git commit -m "feat(teaching-agent): on-demand tool adapters"
```

---

### Task 4: 上下文构建与披露守卫

**Files:**
- Create: `services/api/app/skills/socratic_solver/teaching_agent/context.py`
- Create: `services/api/app/skills/socratic_solver/teaching_agent/disclosure.py`
- Test: `services/api/tests/test_teaching_agent_context.py`
- Test: `services/api/tests/test_teaching_agent_disclosure.py`

**Interfaces:**
- Produces: `build_messages(st, plan, *, student_message: str, judge_result: dict | None = None) -> list[dict]`
- `append_turn_summary(st, *, student: str, tutor: str, max_turns: int = 6) -> None`
- `private_facts(st, plan) -> dict`
- `guard_visible_text(text: str, *, st, plan) -> tuple[str, int]`

- [ ] **Step 1: Write failing tests**

覆盖：
```python
def test_context_contains_problem_evidence_and_tools_but_not_final_answer_for_multi_part()
def test_context_includes_final_answer_after_reveal()
def test_context_keeps_recent_turns_bounded()
def test_disclosure_blocks_final_answer_in_guided_mode()
def test_disclosure_allows_final_answer_after_reveal()
def test_disclosure_blocks_future_sub_question_assertion()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_context.py tests/test_teaching_agent_disclosure.py -q`
Expected: FAIL

- [ ] **Step 3: Implement `context.py` / `disclosure.py`**

要点：
- 系统提示词来自 `prompts.SYSTEM_PROMPT`；动态上下文用 JSON 块（模式、题目、子问题、focus、active_method、已确认证据、已讲授事实、open_questions、最近对话、可用工具）。
- `private_facts`：steps 全部 assertion 作为私有参考；多小问且未 reveal 时省略 `final_answer`；单问/已 reveal 才包含。
- `guard_visible_text`：先 `normalize_for_compare`；若未 reveal 且包含 `final_answer` → 返回安全提示文本并计数；若当前 focus 对应里程碑 `source_step_indices`，用 `max(index)+1` 作为 `current_step` 调 `parsing.find_leak`；命中返回替换文本。替换文本固定为“这一步先不展开完整结论，我们先看你能写到哪一步。”
- `append_turn_summary` 只保留最近 6 条 `{role,text}`，不存私有事实。

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_context.py tests/test_teaching_agent_disclosure.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/skills/socratic_solver/teaching_agent/context.py services/api/app/skills/socratic_solver/teaching_agent/disclosure.py services/api/tests/test_teaching_agent_context.py services/api/tests/test_teaching_agent_disclosure.py
git commit -m "feat(teaching-agent): context builder and disclosure guard"
```

---

### Task 5: 判答、证据与完成闸门接线

**Files:**
- Create: `services/api/app/skills/socratic_solver/teaching_agent/judge.py`
- Create: `services/api/app/skills/socratic_solver/teaching_agent/prompts.py`
- Test: `services/api/tests/test_teaching_agent_judge.py`

**Interfaces:**
- Produces: `judge_free_text(message: str, *, focus: str, plan: dict, chat_fn) -> dict`（`{"verdict":"valid|partial|invalid|unknown","feedback":str,"evidence":[...],"misconception":str|None}`）
- `judge_interaction(form: str, private_spec: dict, payload: dict) -> dict`
- `apply_assessment(st, *, message_id: str, assessment, judge_result: dict | None) -> dict`（写证据/里程碑，返回变更摘要）

- [ ] **Step 1: Write failing tests**

覆盖：
```python
async def test_free_text_equivalent_expression_is_valid_not_invalid()
async def test_free_text_unknown_does_not_create_negative_evidence()
def test_choice_judge_uses_private_correct_ids_not_position()
def test_apply_assessment_marks_milestone_done_only_when_all_facts_evidenced()
def test_partial_does_not_reissue_or_complete_goal()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_judge.py -q`
Expected: FAIL

- [ ] **Step 3: Implement `judge.py` + `prompts.py`**

要点：
- 自由文本：先 `mathcheck.judge_fastpath(message, expected_assertion)`；`True` → valid；`False` → invalid（但仅当 `variable_gate_ok` 通过）；`None` → LLM `JUDGE_PROMPT`（scene `socratic_ta_judge`，temp 0.2）；LLM 返回 `unknown` 时不得写负面证据。
- 结构化：`choice` 用 `st["pending_interaction"]["private"]["correct_ids"]` 按 id 判；其他 form 调 `ix_judge.judge(form, private_spec, payload)`；未知 form/非法 payload → `verdict="unknown"`，不判错。
- `apply_assessment`：只写评估中的 `evidence`（kind/claim/confidence），`milestone_updates` 只接受 `done|open|partial` 且里程碑存在；`done` 必须由 `state.evaluate_finish` 的同一规则复核（否则降为 open）。
- `prompts.py` 包含系统提示词（设计文档 5.2 的原则）与 `JUDGE_PROMPT`、`MILESTONE_PROMPT`、`FALLBACK_TEXT`。

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_judge.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/skills/socratic_solver/teaching_agent/judge.py services/api/app/skills/socratic_solver/teaching_agent/prompts.py services/api/tests/test_teaching_agent_judge.py
git commit -m "feat(teaching-agent): evidence-based judging"
```

---

### Task 6: 回合引擎与 SSE

**Files:**
- Create: `services/api/app/skills/socratic_solver/teaching_agent/engine.py`
- Create: `services/api/app/skills/socratic_solver/teaching_agent/knowledge_card.py`
- Test: `services/api/tests/test_teaching_agent_engine.py`

**Interfaces:**
- Produces:
  - `engine.ENGINE = "teaching_agent_v1"`, `is_ta_session(session) -> bool`
  - `initial_plan_payload(question: str, image_sha: str | None = None) -> dict`
  - `async enter_guided(executor, session, ctx, meta) -> AsyncGenerator[dict, None]`
  - `async handle_message(executor, session, message, tutor_action, ctx, meta, *, tutor_interaction=None, client_msg_id=None, attachment_text="", image_file_ids=None) -> AsyncGenerator[dict, None]`
- Produces `knowledge_card.build_card(ctx, st, request, chat_fn) -> dict | None`

- [ ] **Step 1: Write failing tests**

使用 fake executor（参考 `tests/test_guided_v4_engine.py`），覆盖：
```python
async def test_enter_guided_emits_natural_text_and_no_default_choice_card()
async def test_llm_wrong_on_legit_strategy_does_not_emit_backtrack()
async def test_wrong_emits_specific_feedback_no_resume_card()
async def test_question_interruption_answers_and_keeps_pending_interaction()
async def test_tool_loop_executes_and_second_call_produces_reply()
async def test_completion_rejected_without_evidence_emits_partial_text()
async def test_choice_card_does_not_expose_correct_index_or_ids()
async def test_state_persisted_under_ta_key()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_engine.py -q`
Expected: FAIL

- [ ] **Step 3: Implement `engine.py`**

要点：
- 回合流程：`build_messages` → `executor._chat`（scene `socratic_ta_turn`，temp 0.35，max_tokens 900）→ `parse/validate` → 若有 `tool_requests`，执行 ≤2 个，追加 tool 消息，再 `_chat` 一次（scene `socratic_ta_turn`）→ 解析最终输出。
- 输出：`reply_md` 经 `guard_visible_text` 后 `yield {"type":"token","data":{"text":...}}`；`interaction` → `socratic_step_choice`（form choice）或 `socratic_interaction`（其他）；`knowledge_request` → `knowledge_card.build_card` → `socratic_knowledge`；`figure_request`/tool make_figure → `figure` 事件；`finish_proposal` → `state.evaluate_finish`，允许则 `socratic_complete`，否则忽略并追加一句“还差……”。
- 持久化：`st["budget"]["turns"] += 1`；`append_turn_summary`；`executor._write_plan_merge(ctx.db, session.id, state.persist_payload(st))`；`executor._set_plan_committed(session, {**plan, **payload})`；`ctx.db.commit()`。
- 解析失败一次：温度 0.1 重试；仍失败只发 `FALLBACK_TEXT`，不生成卡片。
- 交互提交：`tutor_action == "interact"` → `judge_interaction` → 将 `judge_result` 作为 `student_message` 的补充注入下一回合；`choice` 文本 → 按 `pending_interaction` 的选项文本映射，未命中视为自由文本。
- 学生提问/插话：不改变 `pending_interaction`（除非模型明确取消），不自动发 resume。
- `knowledge_card.build_card`：优先 `build_backtrack`（真实 RAG/KG + LLM body）生成 title/layers；映射为 `summary_md` + `body_md` + `citations` + `source`（有 citations→"textbook"，否则 "ai"）；无内容返回 None，引擎不发明知卡。

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_engine.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/skills/socratic_solver/teaching_agent/engine.py services/api/app/skills/socratic_solver/teaching_agent/knowledge_card.py services/api/tests/test_teaching_agent_engine.py
git commit -m "feat(teaching-agent): turn engine and SSE"
```

---

### Task 7: 入口集成与读题旁路

**Files:**
- Modify: `services/api/app/config.py`
- Modify: `services/api/app/skills/socratic_solver/main.py` (`_new_problem` ~490-592, `handle_followup` ~2258-2295)
- Modify: `services/api/app/gateway/agent_router.py` (`tutor/sessions/{id}/state` ~3222-3245)
- Test: `services/api/tests/test_teaching_agent_entry.py`

**Interfaces:**
- Consumes: `initial_plan_payload`, `enter_guided`, `handle_message`, `is_ta_session`, `public_snapshot`
- Produces: config `settings.teaching_agent_enabled: bool = True`（env `TEACHING_AGENT_ENABLED`，默认新会话启用；可设 0 回退）

- [ ] **Step 1: Write failing tests**

覆盖：
```python
def test_new_ta_session_sets_engine_and_skips_reading_act1()
def test_old_v4_session_still_uses_reading_and_is_untouched()
def test_followup_routes_to_ta_before_v4_and_policy()
def test_snapshot_returns_ta_state_for_ta_session()
def test_ta_flag_off_keeps_legacy_path()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_entry.py -q`
Expected: FAIL

- [ ] **Step 3: Implement integration**

要点：
- `config.py` 增加 `teaching_agent_enabled: bool = True` 字段；env 解析沿用 pydantic settings。
- `_new_problem`：初始化 plan 时，若 `settings.teaching_agent_enabled`，`plan.update(initial_plan_payload(question, image_sha))`；建会话后，若 `is_ta_session(session)`：发 `socratic_start` 后**跳过** `_emit_reading_act1`，先 `_launch_background_solve`，再 `async for ev in enter_guided(...)`；仍执行 `_touch_plan`/commit。
- `handle_followup` 最顶部（在 `policy.ensure_state` 之后、V4 分支之前）：若 `is_ta_session(session)`，转 `handle_message(...)` 并 `return`。
- `agent_router` snapshot：若 `plan.engine == "teaching_agent_v1"`，返回 `public_snapshot(load_state(plan))`；否则保持 V4。
- 不修改 V4 的 `is_v4_session` 与旧 reading 代码。

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_entry.py tests/test_guided_v4_engine.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/config.py services/api/app/skills/socratic_solver/main.py services/api/app/gateway/agent_router.py services/api/tests/test_teaching_agent_entry.py
git commit -m "feat(teaching-agent): new-session entry and reading bypass"
```

---

### Task 8: 里程碑播种（后台参考解）

**Files:**
- Modify: `services/api/app/skills/socratic_solver/teaching_agent/engine.py`
- Modify: `services/api/app/skills/socratic_solver/teaching_agent/state.py`
- Test: `services/api/tests/test_teaching_agent_milestones.py`

**Interfaces:**
- Produces: `seed_milestones(st, plan, *, chat_fn=None) -> bool`
- 每个 milestone 增加 `source_step_indices: list[int]`，用于披露守卫。

- [ ] **Step 1: Write failing tests**

覆盖：plan 无 steps → False；单问 steps → 每个 assertion 一个 milestone 或合并为 2-4 个；LLM 提议的 fact 不在参考解中 → 丢弃；同一 milestone 重复播种幂等；法案 fact 为空 → 不标记可完成。

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_milestones.py -q`
Expected: FAIL

- [ ] **Step 3: Implement `seed_milestones`**

要点：
- 优先 `MILESTONE_PROMPT`（输入子问题 + `plan["steps"]` assertions + final_answer），要求输出 `[{sub_question_id,label,required_facts,source_step_indices}]`；服务端校验每个 fact 的归一化文本出现在某个 step assertion/final_answer 中，且 index 有效；不通过则丢弃该 fact。
- LLM 失败/为空 → 确定性 fallback：每个 step 一个 milestone（`label=assertion[:40]`, `required_facts=[assertion]`, `source_step_indices=[i]`）；若 steps 为空 → 返回 False。
- `st["milestones"]` 已有非空 required_facts → 幂等返回 True。
- 在 engine 每次回合前若 `plan["steps"]` 就绪且未播种，调用一次（不额外阻塞首回合；失败保持未播种，完成闸门拒绝 complete）。

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_milestones.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/skills/socratic_solver/teaching_agent/engine.py services/api/app/skills/socratic_solver/teaching_agent/state.py services/api/tests/test_teaching_agent_milestones.py
git commit -m "feat(teaching-agent): milestone seeding from reference solution"
```

---

### Task 9: 前端知识卡

**Files:**
- Create: `frontend/src/components/chat/AgentKnowledgeCard.vue`
- Modify: `frontend/src/components/chat/MessageBubble.vue`
- Modify: `frontend/src/components/chat/messageModel.js`
- Test: `frontend/test/agentKnowledgeCard.test.ts`

**Interfaces:**
- Card payload:
```json
{"card_type":"socratic_knowledge","session_id":"...","title":"...","summary_md":"...","body_md":"...","source":"textbook|ai","citations":[],"blocks":[{"type":"figure","figure":{}}],"degraded":null,"return_label":"回到题目"}
```
- Component props `card`; emits `dismiss`.

- [ ] **Step 1: Write failing Vitest**

覆盖：无 body 显示降级文案；有 body 渲染 Markdown/LaTeX；source=ai 显示“AI 概念解释（未匹配教材出处）”；source=textbook 显示引用徽标；blocks figure 渲染；折叠/展开。

- [ ] **Step 2: Run test to verify it fails**

Run: `cd frontend && pnpm vitest run test/agentKnowledgeCard.test.ts`
Expected: FAIL

- [ ] **Step 3: Implement component + routing**

- `AgentKnowledgeCard.vue`：内联卡片，头部 title + source badge + 展开/收起；body 用 `MarkdownView`；`blocks` 中 `figure` 用 `MathFigure`；引用用 `SocraticCitations`；`degraded` 显示警告；底部可选 `return_label` 按钮 emit `dismiss`。
- `MessageBubble.vue`：`cardType(c) === 'socratic_knowledge'` 分发；不传 used 态。
- `messageModel.js`：`CARD_ZH`/历史回显识别；未知字段安全。
- `DialogView.vue`：`@dismiss` 可发一条轻量 `tutorAction:"dismiss_knowledge"` 或仅本地折叠（本轮选择本地折叠，不增加后端动作）。

- [ ] **Step 4: Run test + typecheck**

Run: `cd frontend && pnpm vitest run test/agentKnowledgeCard.test.ts && pnpm typecheck`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/chat/AgentKnowledgeCard.vue frontend/src/components/chat/MessageBubble.vue frontend/src/components/chat/messageModel.js frontend/src/pages/student/DialogView.vue frontend/test/agentKnowledgeCard.test.ts
git commit -m "feat(teaching-agent): inline AI knowledge card"
```

---

### Task 10: 三角函数动态图（单位圆）

**Files:**
- Modify: `services/api/app/services/figure_renderer.py`
- Test: `services/api/tests/test_figure_renderer_unit_circle.py`
- Modify: `frontend/src/components/chat/MathFigure.vue`（若需识别新类型，通常 frames 数据已可渲染）

**Interfaces:**
- `validate_figure_params` 接受 `{"type":"trig_unit_circle","params":{"angle_deg":float,"show_sin":bool,"show_cos":bool,"highlight_zero":bool,"highlight_intervals":bool}}`
- `render_figure` 生成确定性 SVG；`render_figure_frames` 支持多帧（0°, 30°, 90°, 180°, 270°）。
- 图内数学：点 `(cos θ, sin θ)`，正弦/余弦投影、零点 `(1,0),(-1,0)` 高亮；标签用 LaTeX/Unicode。

- [ ] **Step 1: Write failing test**

覆盖：非法 angle → FigureParamsError；SVG 含单位圆、点坐标、sin/cos 投影；确定性（同一参数两次渲染相同）；帧数/标签正确。

- [ ] **Step 2: Run test to verify it fails**

Run: `cd services/api && uv run pytest tests/test_figure_renderer_unit_circle.py -q`
Expected: FAIL

- [ ] **Step 3: Implement renderer**

要点：扩 `_SUPPORTED_TYPES`；新增 `_validate_trig_unit_circle` 与 `_trig_unit_circle_svg`；复用现有坐标变换/文字辅助；输出 `data_uri` 帧由 `render_figure_frames` 统一处理；不引入外部依赖。

- [ ] **Step 4: Run test to verify it passes**

Run: `cd services/api && uv run pytest tests/test_figure_renderer_unit_circle.py tests/test_socratic_figures.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/services/figure_renderer.py services/api/tests/test_figure_renderer_unit_circle.py
git commit -m "feat(figures): deterministic trig unit circle frames"
```

---

### Task 11: 场景测试 G01–G12

**Files:**
- Create: `services/api/tests/test_teaching_agent_scenarios.py`
- Create: `services/api/tests/fixtures/teaching_agent_scenarios.py`（若需要）

**Interfaces:**
- 使用 fake LLM 脚本返回 `TurnOutput` JSON；用 `FakeExecutor` 驱动 `engine.handle_message`；断言事件序列与 `plan["ta"]`。

- [ ] **Step 1: Write failing scenarios**

至少：
```python
async def test_g01_accepts_expand_sin2x_and_asks_for_real_work()
async def test_g02_direction_only_does_not_complete_definition_domain()
async def test_g03_period_misconception_gets_local_correction_not_domain_backtrack()
async def test_g05_bridge_does_not_leak_decreasing_interval()
async def test_g08_unknown_sinx_zeros_produces_knowledge_card_then_returns()
async def test_g09_direct_solution_marks_revealed_not_complete()
async def test_g10_interruption_keeps_session_and_pending_card()
async def test_g12_tool_failure_emits_degraded_without_fake_citation()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_scenarios.py -q`
Expected: FAIL（引擎未实现完整）

- [ ] **Step 3: Fix engine/contracts to satisfy scenarios**

不新增硬规则；修正协议/状态/披露/完成闸门。若发现设计缺口，更新设计文档。

- [ ] **Step 4: Run all TA tests**

Run: `cd services/api && uv run pytest tests/test_teaching_agent_*.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/tests/test_teaching_agent_scenarios.py
git commit -m "test(teaching-agent): G01-G12 scenario matrix"
```

---

### Task 12: 真实浏览器 E2E 与视觉验收

**Files:**
- Create: `frontend/e2e/teaching-agent-trig.mjs`
- Create: `docs/superpowers/evidence/teaching-agent-v1/ACCEPTANCE.md`（运行后生成）

**Interfaces:**
- 复用 `guided-v4-smoke.mjs` 登录/发送/观察模式；新增选择器：`.soc-ix[data-soc-ix-form]`、`.soc-choices`、`.soc-knowledge`、`.math-figure`、`[data-ta-*]`。
- 环境：`BASE=http://127.0.0.1:5176`，真实 API，`TEACHING_AGENT_ENABLED=1`。

- [ ] **Step 1: Write E2E script**

流程：学生登录 → 发送三角题 → 等首条自然文本（断言没有 `socratic_step_choice`）→ 依次提交合法路线/定义域/化简/周期/第二问；中途插入一个问题；请求知识卡；检查图形；每步截图到 `docs/superpowers/evidence/teaching-agent-v1/screens/`；记录 DOM 形式计数、卡片文本、`plan["ta"]`（通过 API 或前端状态）。

- [ ] **Step 2: Run backend + frontend**

命令：
```bash
pnpm dev
```
或分别启动 API/前端；确保 `TEACHING_AGENT_ENABLED=1`、`GUIDED_ENGINE_V4=0`。

- [ ] **Step 3: Run E2E and capture evidence**

Run: `cd frontend && node e2e/teaching-agent-trig.mjs`
Expected: 完成第一问 + 第二问，截图齐全；无 console error。

- [ ] **Step 4: Visual review every screenshot**

用视觉逐张检查：布局、公式、知识卡、图形、交互、文案、无溢出/空白/重复；记录 PASS/FAIL 与截图路径。

- [ ] **Step 5: Fix visual/functional defects and rerun**

按两轮失败回滚规则：同一结构问题两轮不改善 → 回到最后稳定实现并换方案。

- [ ] **Step 6: Commit evidence + script**

```bash
git add frontend/e2e/teaching-agent-trig.mjs docs/superpowers/evidence/teaching-agent-v1
git commit -m "test(teaching-agent): real-browser E2E and visual evidence"
```

---

### Task 13: 回归、开关与最终验收

**Files:**
- Modify: `docs/superpowers/evidence/teaching-agent-v1/ACCEPTANCE.md`
- Modify: `docs/superpowers/plans/2026-11-30-student-guided-teaching-agent.md`（勾选完成项）

- [ ] **Step 1: Backend regression**

Run: `cd services/api && uv run pytest tests/test_guided_v4_*.py tests/test_socratic_*.py tests/test_teaching_agent_*.py -q`
Expected: 全绿（已知既有失败需如实记录并在 ACCEPTANCE 说明）。

- [ ] **Step 2: Frontend checks**

Run: `cd frontend && pnpm typecheck && pnpm vitest run test/agentKnowledgeCard.test.ts`
Expected: PASS。必要时 `pnpm build`。

- [ ] **Step 3: Flag off regression**

以 `TEACHING_AGENT_ENABLED=0` 启动，发送同一题，确认走旧链路且无 TA 卡片；记录截图/日志。

- [ ] **Step 4: Final acceptance matrix**

在 `ACCEPTANCE.md` 填：G01–G12、V1–V6、数学正确性、视觉、性能、回归、未验证项。全部关键项 PASS 才写 FINAL COMPLETE；否则写 PARTIAL + 阻塞项。

- [ ] **Step 5: Commit**

```bash
git add docs/superpowers/evidence/teaching-agent-v1/ACCEPTANCE.md docs/superpowers/plans/2026-11-30-student-guided-teaching-agent.md
git commit -m "docs(teaching-agent): acceptance report and evidence index"
```

---

## 自检

- **Spec coverage:** 设计文档 §4 架构 → Task 6/7；§5.1 状态 → Task 1；§5.2 协议 → Task 2/6；§5.3 工具 → Task 3；§5.4 形式 → Task 5/6；§5.5 判答 → Task 5；§5.6 完成 → Task 1/5/8；§5.7 披露 → Task 4；§5.8 中断 → Task 6；§6 前端 → Task 9/10；§7 读题 → Task 7；§8 开关 → Task 7/13；§9 测试 → Task 11/12/13；§10 阶段 → 全部。
- **Step scan:** 每个任务含失败测试、实现、通过验证、提交；无“TBD/适当处理”空步骤。
- **Type consistency:** `TurnOutput`/`Assessment`/`EvidenceClaim` 在 Task 2 定义，Task 5/6 使用；`state.persist_payload` 在 Task 1 定义，Task 6 使用；`TOOL_NAMES` 在 Task 3 定义，Task 2 通过参数注入避免循环。
- **Review Focus:** 每条均在 Task 4/5/11/12 中有测试。
- **Proportion:** 计划以接口/测试为主，未复制实现代码。