# 引导式解题路由与旧引擎隔离

> 状态：**Teaching Agent v1 是唯一推荐路线**；`guided_v4` 与 V2/V3 policy 仅保留旧会话兼容。
>
> 修改任何引导式解题相关代码前，先读本文件 + [`AGENTS.md`](../../AGENTS.md) §15.6。

## 1. 路由决策矩阵

| 场景 | 判定 | 实际引擎 | 代码入口 | 状态 |
|---|---|---|---|---|
| 新会话（默认） | `TEACHING_AGENT_ENABLED=1` | `teaching_agent_v1` | `services/api/app/skills/socratic_solver/teaching_agent/**` | **LIVE / 唯一推荐** |
| 新会话（显式回滚） | `TEACHING_AGENT_ENABLED=0` + `GUIDED_ENGINE_V4=1` | `guided_v4` | `services/api/app/skills/socratic_solver/guided_v4/**` | **LIVE COMPAT / 禁止新功能** |
| 旧会话 | `TutorSession.plan.engine == "guided_v4"` | `guided_v4` | `guided_v4/engine.handle_followup` | **LIVE COMPAT / 只读演进** |
| 旧会话 | 无 `plan.engine`（V2/V3） | V2/V3 policy | `socratic_solver/main.py` 的 policy 分支 | **LIVE COMPAT / 只读演进** |
| 旧会话 | `plan.engine == "teaching_agent_v1"` | `teaching_agent_v1` | `teaching_agent.engine.handle_message` | **LIVE** |
| 会话快照 | TA 会话 | `teaching_agent.state.public_snapshot` | `GET /api/agent/tutor/sessions/{id}/state` | **LIVE** |
| 会话快照 | 旧 v4 会话 | `guided_v4.engine.snapshot_payload` | 同上 | **LIVE COMPAT** |

## 2. 配置默认值（2026-11-30 起）

```env
# 新会话默认 teaching_agent_v1
TEACHING_AGENT_ENABLED=1
# 仅旧会话/回归兼容，禁止作为新产品路线
GUIDED_ENGINE_V4=0
```

行为：

- `TEACHING_AGENT_ENABLED=1` 优先于 `GUIDED_ENGINE_V4=1`；即使两个都开，新会话仍走 TA（`main.py::_new_problem`）。
- 只有 `TEACHING_AGENT_ENABLED=0` 且 `GUIDED_ENGINE_V4=1` 才会把新会话初始化成 `guided_v4`；启动与首轮都会打 `socratic.legacy_guided_engine_enabled` warning。
- 已存在的 `plan.engine=guided_v4` / 无 engine 的历史会话永远按原引擎继续，不受新会话开关影响。

## 3. 新功能应该改哪里

| 需求 | 正确位置 | 禁止位置 |
|---|---|---|
| 新教学策略 / 证据闭环 / 完成判定 | `teaching_agent/state.py`、`judge.py`、`engine.py`、`prompts.py` | `guided_v4/**`、`main.py` 的 V2/V3 policy |
| 新交互卡（选择/填空/连线/公式点选） | `teaching_agent/engine.py` 的 AI Interaction Designer | 题型硬编码规则、`guided_v4` 旧表单 |
| 新知识卡 / 教材引用 / 图谱回溯 | `teaching_agent/knowledge_card.py` + `build_backtrack` | 新建第二套知识卡内核 |
| 路由选择 / 开关 | `services/api/app/config.py` + `main.py::_new_problem` | 任意前端/路由层另造引擎判断 |
| 前端卡片渲染 | `frontend/src/components/chat/**`（按 card_type） | 在页面里按题型猜卡片 |

## 4. 旧路由隔离规则

1. `guided_v4/` 的**旧会话引擎**（engine/state/budget/dialogue/verification/jobs/belief）只允许两类改动：
   - 修复旧会话的真实 bug；
   - 为旧会话提供只读兼容（不改教学行为语义）。
2. 不得向旧会话引擎添加新题型、新交互、新知识卡、新完成逻辑或新模型调用。
3. **共享模块不是 legacy**：`guided_v4/knowledge.py`、`guided_v4/long_output.py`、`guided_v4/__init__.py` 被 `teaching_agent/` 直接复用（RAG、JSON/长输出解析、知识回溯），属于 **LIVE**；不得随旧 v4 会话退役一起删除。详见 `docs/LIVE_LEGACY_REGISTER.md`。
4. 不得删除旧会话引擎或 V2/V3 policy，直到：
   - 旧会话迁移完成，且
   - 有 parity 证据证明新引擎覆盖旧行为，且
   - 更新 `docs/LIVE_LEGACY_REGISTER.md` 与 AGENTS。
5. 任何新代码如果把 `GUIDED_ENGINE_V4` 当作产品默认值、或在 UI 上暴露旧引擎选择，视为架构回退。

## 5. 验证清单

```powershell
cd services/api
TEACHING_AGENT_ENABLED=1 GUIDED_ENGINE_V4=0 pytest tests/test_teaching_agent_entry.py tests/test_teaching_agent_*.py -q
TEACHING_AGENT_ENABLED=0 GUIDED_ENGINE_V4=1 pytest tests/test_guided_v4_engine.py -q
```

必须证明：

- TA 新会话写入 `plan.engine=teaching_agent_v1` 并跳过旧读题第一幕；
- TA 关闭 + V4 开启时旧会话兼容路径仍可用；
- TA 开启 + V4 开启时 TA 优先；
- 旧 `guided_v4` 会话的 follow-up 不被 TA 截走；
- 快照端点对 TA 不泄露 `pending_interaction.private`。

## 6. 首回合求解、失败升级与知识候选（2026-12-01）

### 6.1 首回合短暂等待参考解

- `main.py::_retrieve_draft()` 现在是题目级 RAG 的唯一首查：返回 `(draft, knowledge_pack)`。
- `enter_guided()` 在 `plan.solve_pending=True` 时先发 `status(stage=solving)`，最多等待
  `TEACHING_AGENT_FIRST_TURN_SOLVE_WAIT_S`（默认 6s）；到点仍未就绪则如实继续，
  由 prompt 限制只做题意/方向，不做深层微分解。
- 不等待/不伪造 `steps`；`solve_failed` 仍保持诚实降级。

### 6.2 同一教学焦点的失败升级

- `state.step_attempts` 记录 `{key, failures, streak, last_verdict}`：
  - `failures`：当前焦点（focus）内连续失败数，**只由它驱动 2/3 次升级阈值**；
  - `streak`：跨微步骤连续失败数，仅作遥测/日志，不参与“同一微步骤”阈值，
    避免学生正常进入新步骤各错一次就被误判成同一微步骤连续失败。
- 2 次连续失败：prompt 要求**升级提示**，不得重复同一问题/继续拆更小步骤。
- 3 次连续失败：prompt 要求**完整示范当前步骤或收口**；服务端同时抑制新的
  微步骤卡（`retry_budget_suppress_card`），只阻断循环，不替模型编造示范内容。
- `valid` 清零；`unknown` 不计失败；升级不得改变当前题目、焦点或解法路线。

### 6.3 题目知识候选（KB + KG）

- 首查复用 `_retrieve_draft()` 的同一次 RAG 结果，构造 `plan["knowledge_pack"]`：
  - `chunks`：top 3 学生端教材切片（含 `chunk_id/doc_title/kp_code/quote`）；
  - `kg_path`：从首个 `kp_code` 取 `kp_graph.prereq_layers`；若为 `cnm_*` 课标概念，
    改走 `curriculum_prereq_paths`；
  - 只作为模型上下文里的“题目知识候选（内部，可选）”，不自动发知识卡，
    不改变焦点/解法路线；学生明确概念缺口时才由模型请求知识卡。
- 不新建第二套 RAG/图谱/RAG 内核；全部走 `ctx.rag.retrieve`、`kp_graph`、
  `curriculum_topics` 既有服务。
