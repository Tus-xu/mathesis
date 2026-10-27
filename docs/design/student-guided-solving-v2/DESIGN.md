# 引导式解题 V2 重构总体设计（DESIGN）

| 项 | 值 |
|---|---|
| 文档 | `docs/design/student-guided-solving-v2/DESIGN.md` |
| 关联契约 | 同目录 `CONTRACT.md`（引导协议与验收契约；冲突时以契约的产品行为定义 + 真实运行行为为准，AGENTS.md §0 优先级） |
| 日期 | 2026-10-25（总体设计重写版） |
| 状态 | **后端施工完成（2026-10-25，未提交）**——§10.3 后端有序步骤 1-12 全部落码并实跑验证（三批施工记录见 §10.3；验收矩阵 §11 状态已逐项更新）；剩余为非后端义务：A15 生产库编码对齐（数据工程）、§10.4 前端步骤、A13/A14 浏览器与延迟实测 |
| 目标 | 消除「机械选项循环」；建立「诊断 → 定位知识缺口 → 按需前置补课 → 分层苏格拉底引导 → 收敛确认 → 总结沉淀」闭环；把学情/画像/知识图谱接进引导链路 |
| 铁律遵守 | 全部 KEEP/ADAPT：不改 solver 求解链、不改防泄题管线、不改会话粘连路由、不新建第二套引擎/认证/知识图谱服务 |

**证据基线说明（本会话亲历，2026-10-25）**：本文所有 `path:line` 均为本次会话亲自读码核实（工作区当前 V2 版本）；旧版（用户实际在用的已提交基线）行为以 `git show HEAD:services/api/app/skills/socratic_solver/main.py`（HEAD=037d99d）取证，行号显式标注 `HEAD main.py:NNN`。本会话实跑并全过的检查：

```text
cd services/api && DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:54329/mathesis_test \
  .venv/Scripts/python.exe -m pytest tests/test_socratic_v2.py -q
  → 51 passed in 3.80s
同法 pytest tests/test_socratic_solver.py tests/test_iter05_socratic.py -q → 51 passed in 5.23s
cd frontend && pnpm vitest run test/socraticV2Chat.test.ts test/messageModel.test.ts → 28 passed (15+13)
```

（conftest 提示测试库 seed 缺 `knowledge_points` 表，依赖库表的测试不受本次两个文件影响；全仓库测试套件本会话未跑。）四份勘察与四份前沿调研由任务材料提供，引用处标注（勘察）（调研）。

**标记约定**：【已落码】= 工作区已实现且本会话实读/实跑确认；【待施工 G#】= 剩余缺口（§10.3 施工步骤与之一一对应）。

---

## 0. 一页纸结论

**病灶（用户三个不满的结构根源，均在已提交基线确凿）**：

1. **机械循环（不满 1）**：HEAD 版判答后的每条非推进路径都重发一批新生成的「下一步思路」选项卡——`HEAD main.py:756`（partial）、`:797`（clarification）、`:1029`（wrong，注释自述「补发选项让学生可以直接点选纠偏方向」），加上首步 `:393`、历史步回点 `:447`、答对进下一步 `:916` 共六处发射；提示按错误次数机械封顶 `HEAD main.py:963-964`（`auto_level = min(attempts_on_step, 3)`）；`current_step` 只在答对推进（`HEAD main.py:851` `_on_correct`）——完全不懂的学生在同一步无限收到「新一批选项 + 升档提示」，无轮次上限、无出口。选项兜底 `_FALLBACK_STEP_CHOICES` 三句全场通用文案保证「选项必须永远有」。
2. **无前置回溯（不满 2）**：HEAD 版技能全目录 grep `kp/prereq/mastery/bkt/fsrs` 零命中（勘察取证，本会话以 HEAD 版 `_on_wrong` 全文复核——判错后既不写掌握度也不归因知识点）；JUDGE 的 misconception 只进纠偏文案；知识图谱只是 `student_router.py` 的独立只读端点，被 GraphView 消费，出口是跳练习页，不回到引导对话。
3. **学情孤岛（不满 3）**：HEAD 版 `_update_mastery` 只被判分链（learning-events / practice_submit）调用，引导链零调用；画像仅开场注入一次；会话结束不写 mastery / learning_events / 情景记忆。

**药方（已按本设计落码）**：在 `socratic_solver` 内建确定性策略层 `policy.py`（纯函数、零 IO），承载六阶段状态机、五档脚手架、每步 8 轮预算、错因假设队列、gap 门控与 detour 分流判定；`kp_graph.py` 服务层承载前置链/缺口定位/编码对齐断言；判答扩为「错步定位 + 错因假设 + 追问」诊断器；KC 标注把每步映射到知识点；每步判答经 `_update_mastery(weight)` 写掌握度 + `LearningEvent(socratic_step)`；会话末沉淀五动作。前端加错因卡/补课卡/进度条/已用态。**不新建引擎、不改传输协议（仍 POST /api/agent/chat SSE）**。

**剩余缺口（本设计新识别，全部有代码证据）**：~~G1~G13 全部 13 项已于 2026-10-25 三批施工闭环（见 §10.3 三批施工记录与 §13 验证记录）——G1 take-up 双向权变、G2 假设轮转、G3 hypothesis_kp 双信号、G4 画像缓存失效+butler 映射、G5 判答 15s 硬超时、G6 bypass 出口、G7 输出审查管道三计数、G8 冷启动微评估、G9 detour 硬边界、G10 outer-fringe、G11 一跳掌握度传播、G12 query_kp_deps 委托 kp_graph、G13 会话观测+模拟学生回归（真实外呼跑通）。**后端无剩余施工项；遗留为非后端义务**：A15 生产库编码对齐（数据工程）、前端 §10.4（G15 选项标题差异化/detour 记录回显/e2e 断言/四态截图）、A13/A14 的浏览器与首答延迟实测。**

---

## 1. 问题诊断

### 1.1 现状链路全景（V2 已落码版）

```text
学生发题 → POST /api/agent/chat（agent_router.py:377）
  → tutor 分流三层（agent_router.py:723-800）：显式 tutor_session_id(:739-757) /
    active 会话粘连(:758-779) / 无会话动作兜底(:780-800)——均直派 skill_id=socratic_solver，
    tutor_action 白名单两处（:765-772、:780-787）含 detour_skip/resume，client_msg_id 三层透传
  → SkillContext 装配（agent_router.py:1129-1141）→ skill.run 流式 + 30s 心跳（:1196-1223）
新题（main.py:258-509 _new_problem）：
  题库底稿 RAG 2.5s → _solve_verified/_solve_once 求解（TIR+截断续写+解析重试）→ 诚实降级
  → plan 落库即 commit（main.py:405-411，断流保护）
  → policy.ensure_state + phase=opening（main.py:361-362）
  → 起步档推导（main.py:367-404：冷启动 1 / 画像 weak 命中 1 / 掌握度口径 / 有档案新 kp 0）
  → KC 标注 ≤3s（main.py:375-382、1545-1597）→ mastery_baseline（main.py:386）
  → 开场门控 detour（main.py:443-455 → 1599-1621）
  → 开场引导（画像+teaching 注入 main.py:460-486）→ 选项卡单发（main.py:493-507）
多轮（main.py:513-701 _followup → 875-1149 _on_attempt）：
  分流优先级：detour active(:895-906) > converging(:908-914) > 出口确认短路(:918-923) > 判答(:925)
  → _judge（main.py:3095-3203：sympy 快速通道 + 质疑短路 :3148-3157 + LLM JSON 契约 :410-484）
  → correct(:1002) → _on_correct(:1151-1258)：最后一步进 converging(:1170-1194)；否则渐退起点进下一步(:1196-1258)
  → partial(:1009) → 假设入队(:1012-1014) + probe 追问(:1041-1043) + 错因卡(:1060) + 预算兜底(:1062-1071)
  → wrong(:1072) → _on_wrong(:1304-1450)：take-up 升档(:1318-1321) + 学情/错题(:1334-1342)
    + 受挫门控 detour(:1347-1364) + 轮次预算出口(:1374-1391) + WRONG_FEEDBACK(:1393-1432) + 错因卡(:1449)
  → clarification(:1078-1107，不补发选项 :1106-1107)；off_topic(:1108-1145，复读轮换)
  → 每轮进度卡(:1147-1149) → 统一 commit(:681-689) → 错因 AI 回填调度(:693-701)
出口：非最后一步档 4 揭示（_reveal_step_exit main.py:2231-2307，学生确认制）；最后一步 answer→confirm 整题揭示
结束：converging 学生回应（_on_soft_confirm main.py:841-873）→ wrapped → _sediment_session 五动作（main.py:2328-2415）
```

### 1.2 不满 1 的机制本体与修复（HEAD 取证 → V2 现状）

| 证据 | HEAD 位置 | V2 现状 |
|---|---|---|
| 选项卡六处发射，判负分支每轮重发 | `HEAD main.py:756/797/1029`（注释自述「答错纠偏后…补发选项」） | **已修**：选项单发纪律——仅首步/新步未发过时生成一次，`choice_issued` 置位后 partial/clarification/wrong/回归分支一律不再生成（`main.py:493-507`、`:1242-1258`、`:1106-1107`、`:1450`）；历史步回点重放原选项（`main.py:539-597`） |
| 提示按错误次数机械封顶 | `HEAD main.py:963-964` | **已修**：take-up 升档（wrong→+1 档，`main.py:1318-1321`）+ 答对渐退起点（`main.py:1198-1203`，`policy.next_step_start_pos` policy.py:189-191）；`streak_independent` 替代硬归零（`main.py:1163-1166`） |
| 死循环无出口 | `HEAD main.py:851`（步只进不退）+ 无轮次上限 | **已修**：每步 8 轮预算（`policy.ROUND_BUDGET_LIMIT` policy.py:55；`bump_round`/`round_exhausted` policy.py:197-220；`main.py:936-937/:762` 计数），耗尽 → 强制档 3 示范（`main.py:1381-1384`）→ 出口选择（`main.py:1385-1391`）→ 学生确认制揭示（`main.py:918-923/:2231-2307`） |
| 兜底选项保证永远有 | `HEAD main.py:2019-2023` → 现 `main.py:3523-3527` | **保留**（能力连续性：冷启动低门槛入口），但配合单发 + 已用态治理 |
| 零测试保护 / e2e 固化模板行为 | `services/api/tests` 零断言；`e2e:67` 只查「有选项卡」 | **已修**：`test_socratic_v2.py` 51 项（本会话实跑全过，含选项单发/预算出口/detour 隔离/泄题拦截）；e2e 断言重写为「每步选项卡 ≤1（data-soc-choice-step 去重）、wrong 后必有错因卡、完成卡含掌握度增量」（`frontend/e2e/demo-seed-verify.mjs:65-75`，本会话实读） |

### 1.3 不满 2 的机制本体与修复

| 证据 | HEAD 位置 | V2 现状 |
|---|---|---|
| 技能与图谱零接线 | HEAD 技能目录 grep `kp/prereq/mastery` 0 命中（勘察取证，本会话以 HEAD `_on_wrong` 全文复核） | **已修**：KC 标注（`main.py:1545-1597`）→ `_resolve_kp`（`main.py:1508-1516` 复用 `student_router._resolve_kp_code`）→ `plan.steps[i].kp_code/kp_name`；detour 全套（`main.py:1760-2221`）；`kp_graph.py` 服务层（`locate_gap`/`prereq_chain`/`assert_code_alignment`） |
| 诊断信号丢弃 | HEAD `misconception` 只进文案 | **已修**：JUDGE 契约五新字段（`prompts.py:414-425`）→ 错因卡（`main.py:2309-2326`）→ 错题归因（`main.py:1260-1302` 补传 `error_type/kp_code`，`origin='socratic'`）→ meta.socratic 信封（`main.py:2426-2437`） |
| 图谱数据两单点 | — | **仍存**（本设计重点）：① KC 标注是 3s 硬超时的自由文本生成 + 名称模糊匹配（`main.py:1552-1570`、`student_router.py:2936-2961` name contains 兜底），失败 → 该步无 kp_code → 掌握度跳过（`main.py:1703-1705`）、opening gate 返回 None（`main.py:1607-1609`）、detour 直接不启动（`main.py:1779-1781`）——**全链静默退化，仅一条 info 日志 `socratic.kc_tag_failed`（`main.py:1572`）**；② `locate_gap` 只消费 `status='approved'` 边（`kp_graph.py:56-61`），零邻接仅 ERROR 日志 + `zero_adjacency` 标记（`kp_graph.py:132-141`）——生产库边表是否已重建到 `knowledge_points` 编码空间未验证，未对齐期间 detour 永不触发（降级为强制加档，行为诚实但能力空置） |

### 1.4 不满 3 的机制本体与修复

| 证据 | HEAD 位置 | V2 现状 |
|---|---|---|
| 引导链零学情写入 | HEAD `_update_mastery` 仅判分链调用 | **已修**：`record_step_outcome`（`main.py:1678-1756`）——软正确 weight 表写入 `_update_mastery`（`student_router.py:2867-2933`，weight 参数 clamp `:2901`）+ `LearningEvent(socratic_step)` 幂等键含 client_msg_id（`main.py:1731-1753`） |
| 画像一次性注入 | HEAD `main.py:363` 开场一次 | **部分已修**：每轮 `_teaching_context`（`main.py:1623-1676`，≤340 字符 fail-open：薄弱 Top3 + 本步 kp 掌握档 + 最近未掌握前置 + 轮次档位 + 最近作答）注入全部 guide/hint/wrong/partial/clarification 模板（`prompts.py:396-399` 槽位） |
| 会话不沉淀 | HEAD 无 | **已修**：`_sediment_session` 五动作（`main.py:2328-2415`：socratic_completed 事件 + butler emit + 情景记忆 + mastery_delta 缓存 + 错题归因已实时） |
| 画像实时性 | — | **仍存**（G4）：`learning_profile.invalidate`（`learning_profile.py:363`）在引导链零调用（本会话 grep 证实）；`butler/orchestrator.py:54` 事件映射仅 `quiz_judge/error_recorded/mastery_changed/error_reviewed`——`socratic_step/socratic_completed` 不触发画像刷新 |

---

## 2. 重构总策略：KEEP / ADAPT 决策表（as-built）

| 现有能力 | 决策 | 实施证据 |
|---|---|---|
| 求解链 `_solve_verified/_solve_once`（TIR/续写/闩锁/解析重试/诚实降级） | **KEEP 原样** | `main.py:258-341`、`main.py:73-79` 预算常量；`test_socratic_solver.py` 回归 51 项全过 |
| 防泄题管线 `find_leak` + `_stream_student_text` 滑窗/严指令重生成/零泄露兜底 | **KEEP 原样**，全部新文本路径（引导/纠偏/detour 物料）均走它 | `main.py:3249-3339`；detour 物料程序化泄题检查 `main.py:1901-1913`（泄题→换题重生成→仍命中跳过绕行 `:1801-1819`） |
| `_judge` 判答（sympy 快速通道/质疑短路/宽容判定/自洽纪律/new_problem 硬闸） | **ADAPT**：契约扩 5 字段 + 预算 600→900 + 上下文扩步骤链与 teaching 块 | `prompts.py:410-484`、`main.py:84/:3166-3179/:3198-3199`；解析回落 `main.py:3205-3245` |
| 三级提示 → 五档脚手架 | **ADAPT**：`policy.py:35-51`，旧 hint_level 列存 0-3 兼容（`main.py:1454-1456` 同步） | `policy.py:139-148` |
| `_step_choices` 选项卡 | **ADAPT**：每步一次 + 已用态 + 历史重放 | §1.2 行 |
| TutorSession 状态机 + plan JSONB + 断流三 commit 点 + regenerate 快照 | **KEEP 原样**，V2 状态全进 plan（deepcopy 快照自动覆盖） | `models/tutor_session.py:51-53`；`main.py:405-411/:681-689`；快照 `main.py:703-736` |
| 会话粘连路由 | **KEEP**，白名单两处同步扩 `detour_skip/resume` | `agent_router.py:765-772/:780-787` |
| `_update_mastery`/`_resolve_kp_code`/`_upsert_error_record` | **ADAPT**：weight 可选参数（默认 1.0，现有调用方零改动）+ 调用侧补传归因 | `student_router.py:2874/:2883-2887`；`main.py:1283-1294` |
| 知识图谱四端点 | **KEEP**，抽服务层薄封装，GraphView 契约不变 | `growth_router.py:1567-1573` 薄封装实读 |
| learning_events / butler event_bus / FSRS / bkt.py | **KEEP**，新增 `socratic_*` 事件类型；bkt 全量不动 | `main.py:1731-1753/:2358-2377`；`models/learning_event.py:47` 幂等索引 |
| 后台通道 `socratic.autosolve` | **KEEP**，直接消费 skill.run 事件流自动获得新链路 | （勘察）`task_handlers_socratic.py:101-275` |
| 错题本/举一反三/双师课堂/动态图形/上传讲解/深链 | **KEEP 原样**；DualView 同步新动作值 | `DualView.vue:1601-1605`（本会话实读：detour_skip/resume/stuck 已同步） |

**REPLACE/REMOVE：无。** 不触碰 `docs/LIVE_LEGACY_REGISTER.md` 登记的 LIVE COMPAT 文件（`v1_compat_router.py` 三消费者：学生错题本、资料上传、student_kb_router）。

---

## 3. 对话策略引擎（教育设计）

### 3.1 设计原则（来自调研，全部落码为确定性规则或契约）

1. **权变（Wood & Wood）**：支持强度是学生即时表现的函数——升档由 verdict 驱动（已落码），降档由 uptake/独立答对驱动（**G1 待接线**，§3.4）。
2. **专长逆转 + 自适应渐退（Renkl & Atkinson fading）**：新手给工作示例，已入门者撤脚手架——`starting_scaffold`（policy.py:154-172）按掌握度定起点，`next_step_start_pos`（policy.py:189-191）答对后渐退（已落码）。
3. **先试后教有边界（Sinha & Kapur 2021；Kapur productive failure）**：低门槛首试诊断开场；前置完全缺失时先补前置再回题（detour，§3.5）——但冷启动「未学≠不会」，需微评估区分（**G8**）。
4. **精细反馈 >> 对错判定（van der Kleij 2015）**：错因卡承载「错在哪一步的哪个动作 + 学生原话 + 一次一问」（已落码）。
5. **无限循环是内生倾向（PEARL 消融）**：轮次预算硬闸对抗（已落码）；「跳过绕行后再触发」是残留循环（**G9**）。
6. **给答案护栏 + hint abuse（Aleven 2016；Baker gaming）**：揭示学生确认制、was_revealed 不计掌握度（`main.py:1701-1702`）、提示连点反问不升级（`main.py:744-747`）——「摆烂式要答案」需主动出口而非绝对禁答（Khanmigo 弃用教训）（**G6**）。
7. **反谄媚**：质疑确定性短路（`main.py:3148-3157`）+ 判答自洽纪律（`prompts.py:464-475`）——学生质疑走 clarification 而非 off_topic，判 wrong 前先复算学生自己的设定。
8. **教学法在代码层、生成层只填文本（Kestin 2025 RCT 架构同构）**：policy.py 纯函数策略层 + prompts.py 模板族。

### 3.2 六阶段状态机【已落码】

阶段存 `plan.phase`（`policy.py:24-31`）；与 `TutorSession.status`（active/completed/revealed/degraded/abandoned，`models/tutor_session.py:18-22`）正交：status 管会话生命周期，phase 管教学阶段。旧会话无 phase 缺省 guiding，零迁移（`policy.py:31/:101`）。

```text
S0 opening ──首答判定──► S3 guiding ◄──桥接──► S2 detour
                            │  ▲   受挫/求助/开场缺口  │
                            │  └──────────────────────┘
                            ▼ 最后一步答对
                       S4 converging ──任何回应──► S5 wrapped（终态）
```

| 阶段 | 进入条件 | 退出条件 | 状态落点与关键代码 |
|---|---|---|---|
| **S0 opening（诊断开场）** | `_new_problem` 求解成稿 + `policy.ensure_state`（`main.py:361-362`） | 第一次真实作答被判定（进入 S3 分支） | 开场引导注入画像+teaching（`main.py:460-486`）+ 选项卡单发（`:493-507`）；`plan.mastery_baseline` 记录本题 kp 初始掌握度（`:386`，完成卡 before 唯一取数源——MasterySnapshot 同日同 kp 覆盖为最新后验值，`student_router.py:2917-2932`）；开场门控可在 S0 直接进 S2（`:443-455`） |
| **S3 guiding（分层引导）** | S0 首答判定 / detour 回归 | 最后一步答对→S4；gap 门控命中→S2；预算耗尽→档 3 出口链 | `_on_attempt` 主循环（`main.py:916-1149`）；判答诊断器（§3.3）；五档权变（§3.4） |
| **S2 detour（前置补课）** | gap 门控三触发器之一（§3.5）且 `locate_gap` 定位到缺口且物料生成/泄题检查通过 | 检验通过→S3（桥接）；沿链退层 2 次失败→S3 强制档 3；学生跳过→S3 强制档 3 | `plan.detours[]`（`main.py:1822-1841`）；phase 置 detour（`:1843`）；检验题作答分流隔离（`main.py:2003-2174`，原题进度冻结） |
| **S4 converging（收敛确认）** | 最后一步判 correct 且非 revealed（`main.py:1170-1176`） | 任何回应放行（`_on_soft_confirm` `main.py:841-873`，不计分、内容注入总结） | 自我解释邀请 CONVERGE_INVITE（`prompts.py:503-514`；证据：Bisra 2018 元分析 g≈0.55，调研④） |
| **S5 wrapped（总结沉淀）** | S4 完成 / reveal 完成 / 会话 degraded | 终态 | 总结 + 完成卡 V2 + `_sediment_session` 五动作（`main.py:2328-2415`） |

**与既有机制的兼容**：regenerate 快照 deepcopy 整个 plan，phase/scaffold/detours 自动恢复（`main.py:703-736`）；历史步回点在非 wrapped 时重置为 guiding 并重放当步选项（`main.py:539-563`）。

### 3.3 判答升级：错因假设诊断器【已落码；假设轮转 G2 待接线】

**JUDGE 输出契约**（`prompts.py:410-484`，向后兼容：新字段缺失 → `_parse_judge` 置 None 回落现状文案，`main.py:3205-3245`）：

```json
{
  "analysis": "一两句分析（现有）",
  "verdict": "correct|partial|wrong|clarification|new_problem|off_topic",
  "misconception": "concept|formula|calculation|logic|reading|null",
  "feedback_hint": "给引导老师的建议（现有）",
  "error_move": "步内定位：错在哪个具体动作，如『把判别式算成了 b²-4ac 的相反数』",
  "evidence_quote": "学生原话关键依据句（≤30 字，原样摘引）",
  "probe_question": "针对该错因的一个追问（不含答案、一次一问、≤60 字）",
  "uptake": "absorbed|not_absorbed|unclear",
  "hypothesis_kp": "错因最可能关联的知识点名称（自由文本）"
}
```

**追问生成循环（取代「答错→新一批选项」）**【已落码主干 / G2 待接线】：

1. wrong/partial 后老师文本 = 针对错因的追问：prompt 携带 `probe_hint=judge.probe_question || feedback_hint`、`error_move`、`evidence_quote`（`main.py:1041-1043/:1413-1415`）+ `attempts_history` 本步近 3 次作答（`main.py:3747-3760`）+ `teaching` 学情块（`main.py:1623-1676`）；全部经 `_stream_student_text`（find_leak + 复读闸门）。
2. 判答上下文扩展：全题已完成步骤断言链（`main.py:3166-3175`，`prompts.py:403-406`）+ teaching 块（`main.py:3176-3179`）——让「他在哪个前置概念断了」有判断依据。
3. 假设队列：`policy.record_hypothesis`（policy.py:226-239）把（misconception × error_move）去重入队 `plan.steps[i].hypotheses`，partial/wrong 均入队（`main.py:1012-1014/:1345`）；会话错因分布由此统计（`main.py:2417-2424`）。
4. 【待施工 G2】**假设轮转未接线**：`policy.top_hypothesis`（policy.py:242-247，按出现次数取 top-1）在 main.py 零调用（本会话 grep 证实）——当前追问靶点直接用当轮 judge.probe_question，未实现：a) 追问前显式对齐 top-1 假设（probe 缺失时按 top_hypothesis.error_move 构造靶点，而非泛化 feedback_hint）；b) 学生反驳（`_CHALLENGE_RE` 短路 / judge 判 clarification）后轮转下一假设；c) 同一假设连续 2 轮未排除 → 升脚手架档而非换问法（调研 R2：假设-检验链替代选项循环的最后一环）。
5. 【待施工 G3】`hypothesis_kp` 已解析（`main.py:3244`）但未参与 detour 缺口定位（§4.4 双信号）。
6. 保留不动：sympy 快速通道与变量交集门槛（`test_iter05_socratic.py:55-88` 回归）、质疑确定性短路（`main.py:3148-3157`）、宽容判定与自洽纪律（`prompts.py:456-475`）、new_problem 硬闸（`main.py:947-960` 选项描述误判降级 partial）、detour 内 new_problem 先过 `_looks_like_new_problem`（`main.py:2037-2058`）。
7. 生成预算：`_JUDGE_MAX_TOKENS=900`（`main.py:84`）——五个新字段后 600 必截断；截断→解析失败→错因卡间歇缺席。【待施工 G5】判答调用（`main.py:3180-3202`）无 `asyncio.wait_for` 硬超时（对照 KC 3s `main.py:1552-1569`、detour 物料 20s `main.py:1956-1981`）——judge 延迟直接叠进每轮响应，补 15s 硬闸 + 超时回落 partial。

### 3.4 五档脚手架与权变升降【已落码；降档接线 G1 待施工】

**档位定义**（`policy.py:35-51`；`plan.steps[i].scaffold_pos` 持久化，`set_scaffold` 维护 `max_scaffold_reached` 为「本步所需档」唯一落码定义，policy.py:139-148；hint_level 列存 0-3 兼容旧消费方）：

| 档 | 名称 | 语义 | 模板 |
|---|---|---|---|
| 0 | probe 开放追问 | 一次一个指向本步断言的认知问题 | GUIDE_OPENING / GUIDE_NEXT_STEP |
| 1 | focused_scaffold 窄追问 | 针对错因假设的具体缺口发问 | HINT_POINT |
| 2 | completion 补全 | 该步半成品结构，学生补关键一步 | GUIDE_COMPLETION |
| 3 | worked_example 工作示例 | 完整示范该步 + 学生复述过关（RETELL_NOTE） | HINT_BOTTOM |
| 4 | give_step 揭示该步 | **仅限非最后一步**、仅预算耗尽出口、学生确认制（find_leak 对最后一步的档 4 文本必拦截→最后一步出口统一走既有 answer→confirm 整题揭示，`main.py:2241-2249`） | GIVE_STEP |

**升降规则**：

```text
起点档（新步/回归，policy.starting_scaffold policy.py:154-172）【已落码】：
  weak_hit 或 prereq_risk → 1；mastery=None（冷启动）→ 1
  mastery≥0.7 且 streak_independent≥2 → 0；mastery≥0.7 → 0
  0.4≤mastery<0.7 → 0（首错直接跳 1）；mastery<0.4 → 1
  （新题首步在 KC 后按此重推，main.py:387-404；KC 失败按冷启动 1 兜底 :367-371）

每轮调整【升档已落码 / 降档 G1 待施工】：
  wrong → +1 档（main.py:1318-1321，set_scaffold clamp 0..4）
  hint 动作 → +1 档，上限 3（HINT_ACTION_MAX policy.py:51；档 4 绝不因连点提示自动触发，main.py:752-753）
  答对进下一步 → 起点 = max(0, 上一步 max_scaffold_reached − 1)（main.py:1198-1203，自适应 fade）
  独立答对（档≤1）累计 streak_independent，替代旧「答对硬归零」（main.py:1163-1166）
  【待施工 G1】policy.adjust_scaffold（policy.py:178-186）已定义未调用：
    correct 且 uptake=absorbed → 同步降 1 档（fading 主路径，补齐「成功降档」半边）；
    uptake=not_absorbed → 升 1 档（take-up 不止看对错，还看是否真的吸收）；
    接线点：_on_correct（correct 分支）与 _on_wrong（wrong/partial 分支）判答后；
    注意 policy.py:183 现值 `return prev_pos if prev_pos <= 1 else prev_pos` 恒等于
    prev_pos（同义反复），correct 分支实际语义是「保持」——接线时按上表修正为
    max(0, prev_pos − 1)，并补 test_socratic_v2.py 用例（absorbed 降档 / not_absorbed 升档）。

封顶出口（与预算耗尽同一条规则）【已落码】：
  档 3 后不再追问 → 示范 + 复述；复述不过 → 出口选择（学生确认制，绝不自动揭示）：
  非最后一步 → 档 4 揭示该步（was_revealed=true，掌握度不写 main.py:1701-1702）；
  最后一步 → 既有 answer→confirm 二重确认整题揭示（main.py:2225-2307/:1374-1391）
```

**每次档位变化发进度卡**（`main.py:1147-1149`）——前端渲染步数/阶段/档位/知识点/掌握档/轮次（`MessageBubble.vue:106-116`，rounds 已渲染 `:113`）。

### 3.5 前置知识回溯与微补课（detour）【已落码；G8/G9/G10 待补强】

**触发器（三个，确定性代码判定，policy.py:250-282）**：

1. **开场门控**（`main.py:1599-1621`）：首步 kp 前置链上存在掌握度 <0.4 祖先 → 不进 S0 追问，直接「先补 5 分钟」卡（学生可跳过）。
2. **受挫门控（主路径，`policy.frustration_gate_hit` policy.py:253-269）**：同步 `misconception ∈ {concept, reading}` 连续 2 次，或同一步 wrong 累计 3 次（`main.py:1347-1364`）。
3. **求助门控（`policy.help_gate_hit` policy.py:272-282）**：显式求助（「我没思路」按钮 / HELP_REQUEST_RE）是**强信号，不设档位门槛**（`main.py:980-1000`）；自发负向输入（NEGATIVE_EMOTION_RE）保留 scaffold_pos≥2 门槛。

**执行流程（最多回溯 2 层，DETOUR_MAX_DEPTH policy.py:61）**：

```text
① 定位缺口：kp_graph.locate_gap（kp_graph.py:108-162）——approved 前置链 ∩ mastery_records
   → 掌握度最低且 <0.4 的最近祖先 = gap_kp（exclude 排除已试缺口，退层重试语义 :149-150）
   零邻接（编码未对齐/边缺失）→ ERROR 告警 + zero_adjacency 标记 → 调用方降级强制加档（:132-141）
② 生成补课物料（main.py:1915-2001）：kp_resource 缓存命中优先（仅首次尝试；退层重试强制换题）
   → LLM 一次调用（工作示例 2-3 步 + 检验题 + 答案哈希，20s 硬超时，origin_context 不注入未完成步断言 :1953-1971）
③ 泄题红线（main.py:1901-1913/:1801-1819）：工作示例与检验题题干对原题 plan 过 find_leak
   → 命中换题重生成一次 → 仍命中跳过绕行；通过才写 kp_resource 缓存（SAVEPOINT 隔离 :1878-1899）
④ 检验题作答分流（main.py:895-906 → _on_detour_attempt :2003-2174，分支优先级 detour > guiding）：
   合成步判答（:2018-2025），verdict 隔离——不写原步 recent_attempts/hypotheses/轮次预算/step_stats、
   不入错题本、不参与收敛；correct → passed：掌握度 weight=0.3 写 gap_kp（:2060-2073）+ 桥接语回原步
   （DETOUR_BRIDGE_TEXT，scaffold 保持）；wrong/partial → attempt_no≥2 则 failed 强制档 3，
   否则置 skipped + exclude 已试缺口退一层重试（:2092-2144）；clarification → 检验语境内澄清（:2146-2166）；
   off_topic → 带 detour 语境拉回（:2168-2174）；真新题 → detour 置 skipped 走新题入口（绕行不跨题）
⑤ 学生跳过（tutor_action=detour_skip，main.py:2176-2206）→ 回原步强制档 3（不强迫绕行）；
   「回原题」（resume，main.py:2208-2221）→ 回原步保持当前档
```

**【待施工 G8】冷启动开场绕行过激**：`locate_gap` 把 mastery=None 的祖先按 0 计（`kp_graph.py:152`「未学按 0 计」）——对**无任何 mastery_records 的新用户**，前置链上全部祖先都是 None → 全部成 gap → **每道题开场必绕行**，与 DESIGN §5.3「无数据不臆断」矛盾（KST 语义：未学 ≠ 不会）。修复设计：`_opening_gate_detour`（main.py:1599-1621）在 `_user_has_mastery_records(ctx)==False`（函数已存在 main.py:1481-1498）时**不直接 detour**，改为「微评估提议」——下发 1 道该 kp 的 30 秒级检验题（复用 detour 物料管线，kind=placement），答对 → 该 gap_kp 以 weight=0.3 记中性后验（`record_step_outcome` correct_override，与 detour 通过同路径）并正常开场；答错/跳过 → 进 detour。有部分掌握度记录的用户维持现状。兼容性注意：`test_socratic_v2.py` 现有 opening gate 用例构造的是「有记录、<0.4」场景（实跑通过），本改动只影响「全 None」分支，实现时补「新用户首题走微评估」用例。

**【待施工 G9】「跳过→再答错→再绕行同一缺口」残留循环**：`_on_detour_skip`（main.py:2176-2206）置 skipped 后**不写 exclude**；学生再答错 → `frustration_gate_hit` 持续命中（wrong_count 只增）→ `_try_start_detour` 以空 exclude（main.py:1769 默认 `frozenset()`）再次 locate_gap → 同一掌握度选出同一 gap_kp → 缓存命中发同一张补课卡 → 学生再跳过 → **无限循环**。修复设计（policy 层加两条确定性硬闸）：
- `plan.detours` 中同 `kp_code` 的 failed/skipped 记录数 ≥2 → 该 kp 进入 `plan.detour_blocked` 集合，`_try_start_detour` 首行排除（gap 命中 blocked → 直接返回 `([], False)` 走强制档 3 兜底）；
- 单会话 detour 总启动次数 ≤2（`len([d for d in plan.detours]) >= 2` → 不再启动）；结构性失败（failed）写进 `socratic_completed` 事件的 detours payload（`main.py:2348-2357` 已携带 status），供教师端/学情侧看见。

**【待施工 G10】locate_gap 非 outer-fringe 语义**：现取「全链掌握度最低且 <0.4」祖先（`kp_graph.py:148-157`）——可能把学生绕去链深处更弱的远祖，而该远祖自身又有未修前置 → 补课连续失败。升级（ALEKS outer fringe 语义，调研③）：候选限定为「其直接前置（approved 一跳邻域）全部 ≥0.4 或已全部被 exclude/无前置」而自身 <0.4 的节点，平手仍取 BFS 最近者（`weakest_depth` 口径不变）；`chain_detail` 已带逐节点掌握度（`kp_graph.py:153-155`），一跳邻域检查可在 `prereq_chain` 返回的有序链上完成，零新查询。补课物料 prompt（`prompts.py` DETOUR_MATERIAL_USER）同步注入 `chain_detail`，让微课显式「从你已会的 X 讲到不会的 Y」。

**补课物料来源**：运行时 LLM 生成为主路径（fail-open：失败 → 跳过绕行回原步强制档 3，`main.py:1799-1800`）；通过泄题检查后写 `kp_resource` 缓存复用。不做完整课时——单元 = 单 kp「工作示例 + 检验题」，5 分钟即回（ALEKS ready-to-learn fringe 工程化，调研③）。

### 3.6 防死循环硬闸（全部确定性代码）【已落码；G6/G9 待补】

| 闸门 | 规则 | 落点 |
|---|---|---|
| 选项单发 | 每步 `choice_issued` 置位后 partial/clarification/wrong/回归分支不再生成；历史回点重放原选项 | `main.py:493-507/:1242-1258/:1106-1107/:1450/:539-597` |
| 点选即作答 | 选项点击仍是 attempt（协议不变），judge 选项卡作答纪律（方法描述句绝判 new_problem） | `prompts.py:446-454`、`main.py:947-960` |
| 每步轮次预算 | 8 轮（含提示与点选，排除 off_topic 拉回）；耗尽 → 强制档 3 → 出口选择 → 学生确认制揭示，永不无限追问 | policy.py:197-220；`main.py:762/:936-937/:1062-1071/:1374-1391` |
| 提示反问闸 | 给过提示未作答再要提示 → 只反问不升级 | `main.py:744-747` |
| 复读闸门 | 老师话语环形缓冲 4 条（`main.py:86`），首句归一化判等命中 → 「禁止重复」严指令重生成一次 → 仍命中兜底文案；覆盖**全部**生成文本 | `main.py:3249-3339` |
| new_problem/off_topic 硬闸 | 保留 + detour 内同款先过硬闸 | `main.py:947-960/:2037-2058` |
| detour 硬边界 | 回溯 ≤2 层（attempt_no 终止） | `main.py:2096-2097` |
| 【待施工 G9】 | 同 gap_kp 失败/跳过 ≥2 → blocked；单会话 detour 总数 ≤2 | §3.5 |
| 【待施工 G6】bypass 检测（give-away 时机显式化） | 连续 2 轮 `uptake=not_absorbed`，或步内 `help_count≥2` 且无 correct → 老师主动提出揭示该步（复用 `exit_offer` 机制走 EXIT_OFFER 文案，学生确认制）——不再继续追问；纯扣答案的弃用风险有 Khanmigo 实证（NBER w35620：参与度是约束瓶颈，调研④）。落点：`_on_attempt` 判答后、分支前，读 `plan.steps[i].help_count`（policy.ensure_state 已建字段 policy.py:114）与 uptake 序列 | 新增 policy 纯函数 `bypass_detected(plan, step_no) -> bool` |

### 3.7 语言自然度规范（禁模板腔）【契约已落码；程序检查 G7 待施工】

**生成约束（已写入 prompts.py 语言纪律，`prompts.py:480-483`）**：

1. 一次只问一个问题；问句 ≤60 字；整轮 ≤120 字（工作示例档 ≤200 字）。
2. 必须引用学生原话（evidence_quote）或题干具体条件，禁止泛泛开场。
3. 禁模板腔清单：禁止「好的呀」「很棒的问题」「让我们」「接下来」、连续两轮同词开头、列表式说教。
4. 人称语气：像坐在旁边的老师；禁止念教案、禁止「同学」称呼。
5. WRONG_FEEDBACK few-shot 好坏对照（prompts.py 模板内）：

> ❌ 模板腔：「你这一步的思路出现了一些偏差。错误类型：概念不清。让我们回顾一下相关知识点……你能不能重新想一想这一步应该怎么处理呢？」
> ✅ 目标形态：「你写『把 $b^2-4ac$ 整体变号』——判别式里 $-4ac$ 本来就带着负号，你再代一遍 $a=1,b=-3,c=2$ 看看算出什么？」

**【待施工 G7】输出审查管道统一（admission control，SocraGate 思路，调研①）**：把泄题（find_leak）与复读（`_norm_reply` 判等）两个既有闸门 + 新增模板腔检查合为一条输出审查管道——`_stream_student_text` 收尾处：确定性检查器（泄题正则 / 归一化复读 / 模板腔词表 + 首轮二字组与上轮相同）→ 有界重生成 1 次（严指令）→ 仍命中走确定性轮换兜底；`meta.socratic` 补 `repetition_blocked`、`template_blocked` 计数（`leak_blocked` 已有 policy.py:329），三类同构计数进遥测。「机械感是否消除」没有计数就无法验收。

---

## 4. 知识图谱集成

### 4.1 能力映射（不新建图谱服务）【已落码】

| 需求 | 承载 | 证据 |
|---|---|---|
| 题目/步骤 → 知识点 | KC 标注写 `plan.steps[i].kp_code/kp_name` | `main.py:375-404/:1545-1597` |
| 前置链查询 | `app/services/kp_graph.py:prereq_chain` 反向 BFS≤4，只消费 approved 边 | `kp_graph.py:64-86/:50-61`；growth_router 四端点已改薄封装（`growth_router.py:1567-1573` 实读） |
| 缺口定位 | `kp_graph.locate_gap`（threshold=0.4 与 growth 口径一致）+ exclude 退层 + zero_adjacency 防静默空转 | `kp_graph.py:108-162` |
| 掌握度读 | `kp_graph.load_mastery_by_code`（复用 growth 聚合层） | `kp_graph.py:100-105` |
| 编码对齐 | `assert_code_alignment` JOIN 覆盖率（种子 100% 阻断；运行时零邻接 ERROR 告警） | `kp_graph.py:165-180`；`scripts/seed_kp_prerequisites.py:115-143` 阻断式断言（实读） |
| 前置补课展示 | 对话内 socratic_detour 卡（GraphView 页不动） | `SocraticDetourCard.vue`（实读） |

### 4.2 前置关系数据：来源、存储、治理【迁移已落码；数据重建是 detour 生效硬前置】

- **存储**：`kp_prerequisites` 已扩 4 治理列（source seed/curriculum/llm/behavior、confidence、evidence、status draft/approved；存量边经 server_default 全部 approved）——迁移 `services/api/alembic/versions/sgv2_kp_graph_extension.py`（幂等 inspect 探测 + 可逆 downgrade，实读）；模型 `models/growth.py:62-81`。查询侧只消费 `status='approved'`（`kp_graph.py:56-61`）。
- **新表 `kp_resource`**：补课物料 (kp_code, kind) 唯一缓存（同迁移变更 2；写路径 `main.py:1878-1899` SAVEPOINT 隔离冲突，泄题物料绝不入库 `:1820-1821`）。
- **数据四步走（步骤 0-1 是 detour 生效硬前置，A15 为准入门闸）**：
  0. **统一编码空间**：现状边码（SET-/HS-/DR- 两位字母风格）与 `knowledge_points.code`（MATH-G 章节码）是两个空间——`seed_kp_prerequisites.py` docstring 自述「kp 表无对应码的边会静默悬空」（实读）。细粒度知识点（150-300 个）写入 `knowledge_points`（挂 MATH-G 章节父节点，GraphView 树/饼按章节聚合行为不变），悬空边重建或映射退役（`maintain_student_corpus.py` 清理升级为硬失败）。
  1. **课标骨架**：`seed_kp_prerequisites.py` 33 条边（source=curriculum, status=approved）+ `assert_edges_alignable` 覆盖率 100% 否则 fail 不写入（实读 `:115-143`）。**生产库当前边码是否已全部落进 knowledge_points 空间未验证**——A15 通过前 detour 在生产环境只会走「零邻接 → 告警 + 强制加档」的诚实降级，能力空置但不空转。
  2. **LLM 提议 + 审批**（后置）：schema 引导抽取、每边带 evidence、DAG 无环校验、draft→approved 审批流。
  3. **行为反推**（后置）：v1 仅预留 source 枚举。

### 4.3 KC 标注【已落码；单点加固观测待施工】

- 时机：`_solve_verified` 成稿后、首步引导前，一次调用（temperature 0.1、max_tokens 400、**≤3s 硬超时** `main.py:88/:1552-1570`）；异常/超时/解析失败 → 空 dict 静默跳过（`main.py:1571-1573`），本次会话优雅降级为「无 kp 的普通引导」。
- 契约：`{"question_kp": "…", "steps": [{"step": 1, "kp": "…"}]}`（名称）；`_resolve_kp` 经 `student_router._resolve_kp_code`（精确 code → 精确 name → name contains，`student_router.py:2936-2961`）解析为学情侧编码；失败该步 `kp_code=None`，掌握度写跳过（`main.py:1703-1705`，不写孤儿记录）。
- 结果随 plan 持久化，**不需要新映射表**；不回写题库。
- **单点风险与对策**：KC 失败 → detour/掌握度/LearningEvent(kp 归因)/错题 kp 归因全部静默失效（§1.3）。对策：【待施工，随 G13】把 `socratic.kc_tag_failed` 从 info 升为带会话维度的观测指标（KC 成功率），成功率持续偏低时优先扩 KC 超时或改结构化输出；题库来源题目的 kp 复用题库既有标注（后置，避免命中失败时全靠生成）。

### 4.4 缺口定位双信号【待施工 G3】

`judge.hypothesis_kp`（行为信号：LLM 判定的错因 kp）与 `locate_gap`（状态信号：掌握度最低祖先）合并：hypothesis_kp 经 `_resolve_kp_code` 归一后若命中该 kp 的 approved 前置链 → 优先以它为 detour 目标（行为信号 > 静默掌握度，调研 R5）；不一致取行为信号，`exclude` 集合防重试回环（`kp_graph.py:149-150` 已有）；零邻接降级路径不变。落点：`_try_start_detour` 在调 `locate_gap` 前先解析 judge 传入的 hypothesis_kp（需从 `_on_wrong` 的 judge 透传）。

---

## 5. 学情与画像集成

### 5.1 每步交互更新掌握度（BKT-lite 热路径）【已落码】

- **挂点**：`record_step_outcome`（`main.py:1678-1756`）在判答完成后、统一 commit 点前调用；verdict ∈ {clarification, off_topic, new_problem} / kp 未解析 / was_revealed 不写。
- **weight 映射**（写入 `_update_mastery`，weight clamp `student_router.py:2901`；BKT-lite 更新 `:2909-2911`、前置减半惩罚 `:2903-2907`、快照同日覆盖 `:2917-2932`）：

| 情形 | correct | weight |
|---|---|---|
| 独立答对（档 0/1） | True | 1.0（`main.py:1716`） |
| 档 2 辅助答对 | True | 0.7 |
| 档 3 示范后 | True | 0.5 |
| partial | True | 0.5 |
| wrong | False | 1.0（错误也是证据，p×0.8） |
| detour 检验通过（gap_kp 上） | True | 0.3（`main.py:2064-2073`） |
| 揭示后（was_revealed） | 不写 | —（防刷分，`main.py:1701-1702`） |

- **事件留痕**：`LearningEvent(socratic_step)` 幂等键 `socratic_step:{session_id}:{step_no}:{client_msg_id}`（`main.py:1731-1753`）；client_msg_id 经 agent_router 三层 RouteDecision 透传（`agent_router.py:753-755/:774/:798`，实读）；写入失败 log 不阻塞。
- **BKT 升级三阶段（不在本轮切换内核）**：阶段 1（现在）维持 BKT-lite + weight；数据过 20 题门槛（`bkt.py` docstring：实测中位 2 题）后按预留点换 `bkt_update()`，参数用 pyBKT EM 按 kp 拟合（不做大爆炸）；阶段 3 可选 Elo 双侧评分做难度自适应。全量 BKT 接口 `app/services/bkt.py` 原样不动。
- 【待施工 G11】**图上一跳传播（GKT 规则化近似）**：correct 时对当前 kp 直接前置中掌握度 <0.4 的节点 +0.03~0.05 credit（一跳；wrong 不惩罚前置）；落 `record_step_outcome` 内部（policy 保持纯函数）。detour 通过已是学情输入（weight=0.3 写 gap_kp）。

### 5.2 画像如何影响引导【已落码；实时性 G4 待施工】

- **两档注入**：开场全量画像卡（`_profile_text` main.py:3694-3732，learning_profile 聚合 + 60s 缓存）+ 每轮教学上下文块（`_teaching_context` main.py:1623-1676：薄弱 Top3 / 本步 kp 掌握档（未学/薄弱/巩固/已掌握四态）+ 最近未掌握前置祖先 / 轮次档位 / 最近作答摘要；fail-open 查询失败留空）。
- **影响点**：起步档（§3.4 起点规则）；追问深浅（teaching 块进全部模板）；detour 提议时机（开场门控）；总结个性化（`_sediment_session` 携带 hint_stats/错因分布/独立完成）。
- **红线**：不建学习风格标签（Pashler 2008 系统证伪，调研②）；画像只用可行动信号：掌握度与变化、错因分布、前置缺口、提示使用模式。`student_profiles.learning_style/current_stage` 死字段不在本轮修复（无写路径需求，避免 feature soup）。
- 【待施工 G4】**画像实时性**：a) `record_step_outcome` 成功路径与 detour passed 后调 `learning_profile_service.invalidate(uid)`（方法已存在 `learning_profile.py:363`，本会话 grep 证实引导链零调用）——60s 缓存窗口内同一学生连续两题的 teaching 块会用旧掌握度；b) `butler/orchestrator.py:54` 事件映射补 `socratic_completed`（→ `refresh_profile_from_mastery`，与 `mastery_changed` 同款静默刷新；`socratic_step` 高频事件只落表不触发刷新，防骚扰）；c) butler `query_kp_deps`（`tools.py:110-120`，实读：不筛 status、无 BFS、无掌握度交叉）改为委托 `kp_graph` 服务层（与引导回溯同口径，消除三套前置链口径并存）。

### 5.3 冷启动策略【已落码；G8 补微评估】

| 数据状态 | 行为 |
|---|---|
| 新用户无 mastery_records | kp 视为未学；起步档 1（`policy.py:165`；`main.py:399-402`）；**G8：开场门控不做 detour，先发微评估检验题**（§3.5） |
| 有档案无本题 kp 记录 | 画像 weak_top3 命中 → 起步 1；否则 0 + 选项卡兜底（`main.py:387-404`） |
| 交互 <5 次/kp | 掌握度噪声大 → 分层只看会话内表现（streak/verdict/uptake） |
| ≥20 题/kp | `should_use_bkt` 达标后按预留接口切全量 BKT（不在本轮） |

### 5.4 解题后沉淀（S5 五动作）【已落码】

1. **错题归因**：判错即写 `_upsert_error_record(error_type, kp_code, origin='socratic')`（`main.py:1260-1302`）；AI 错因回填 `_async_error_analysis` 在主事务 commit 后 create_task 调度（`main.py:693-701`，独立 session 读已提交行）。
2. **掌握度**：每步实时落（§5.1），S5 无需批量重算。
3. **FSRS**：错题由 `_upsert_error_record` 自动 1/3/7/15 天排期；完成卡展示「已进复习计划」。
4. **learning_events**：`socratic_completed` 事件（outcome/hint_stats/轮数/detours/错因分布/independent，幂等键 `socratic_completed:{session_id}`，`main.py:2358-2377`）。
5. **管家/记忆**：butler event_bus emit + orchestrator.dispatch（best-effort，`main.py:2380-2397`）+ 情景记忆提取（`main.py:2399-2415`）。【G4：orchestrator 映射补 socratic_completed 后画像才真正随会话刷新】

---

## 6. API 契约

> 总原则：**传输与端点零破坏**——仍是 `POST /api/agent/chat` SSE；全部变更是「context 字段增加、卡片类型增加、既有卡片字段增加」，旧前端未知卡片走 GenericCard 兜底不白屏。

### 6.1 请求（ChatContext 扩展）【已落码】

| 字段 | 变更 |
|---|---|
| `tutor_action` | 枚举扩 `detour_skip`、`resume`；**白名单两处同步**（`agent_router.py:765-772` active 粘连分支、`:780-787` 无会话兜底分支）——只扩一处时 degraded/abandoned 边界下的新动作掉进 else 意图路由（历史事故：掉路由致幻觉出题） |
| `client_msg_id` | 三层 RouteDecision 全部透传（`agent_router.py:753-755/:774/:798`）——学情事件幂等键依赖 |

### 6.2 SSE 卡片族 V2【已落码】

| 卡片 | 字段 |
|---|---|
| `socratic_start`（扩展） | `+ kp_name, phase`（`main.py:416-429`） |
| `socratic_progress`（**由不渲染改为渲染**） | `phase, scaffold_level(0-4), scaffold_label, kp_name, mastery_state(unlearned/weak/improving/mastered), rounds_used, rounds_limit`（`main.py:_progress_card`；前端 `MessageBubble.vue:106-116`） |
| `socratic_step_choice`（扩展） | `single_issue: true`、`kind: opener\|replay`；选项随 `plan.steps[i].choices` 持久化，历史重放同构（`main.py:493-507/:549-563`） |
| `socratic_error_analysis`（新） | `{verdict, misconception, misconception_zh, error_move, evidence_quote, kp_name, probe_question}`；`misconception_zh` 后端下发（单一映射源 `prompts.MISCONCEPTION_NAMES_ZH`，`main.py:2309-2326`） |
| `socratic_detour`（新） | `{detour_id, kp_code, kp_name, worked_example(md), check_question, origin_step, reason}`（`main.py:1854-1875`） |
| `socratic_detour_result`（新） | `{detour_id, status: passed\|failed\|skipped, bridge_text}`（`main.py:2079-2088/:2108-2117/:2196-2206`） |
| `socratic_complete`（扩展） | `+ mastery_delta: [{kp_code, kp_name, before, after}]`（before 取 `plan.mastery_baseline`，缓存于 `plan._mastery_delta_cache` `main.py:2336-2343`）、`+ detour_summary` |
| `socratic_hint`（扩展） | `+ scaffold_label`（五档名，前端兼容旧 1-3 级标签 `main.py:802-812/:1436-1446`） |

### 6.3 结构化 AI 结果（meta.socratic 信封，AGENTS.md §17.2）【已落码；计数扩展随 G7】

`meta.socratic = {phase, scaffold_level, verdict, misconception, error_move, kp_code, detour_active, round_used, leak_blocked}`（`policy.build_meta_socratic` policy.py:310-330；`main.py:2426-2437` 每轮 `_followup` 尾部合并，随信封落库供历史回显与评测）。【待施工 G7】补 `repetition_blocked`、`template_blocked` 两计数。

### 6.4 REST 端点

- **不新增学生端 REST 端点**。诊断/补课/进度全部经 SSE 卡片；GraphView 四端点契约不变（`growth_router.py:1567-1573` 薄封装，响应 JSON 不变）。
- 【G4】butler 工具 `query_kp_deps` 改为委托 `kp_graph` 服务层（内部实现变更，工具响应结构保持兼容）。

### 6.5 向后兼容策略【已落码】

1. 新卡片：旧前端未知卡片 GenericCard 兜底（MessageBubble 既有机制）。
2. 旧 tutor_action 值（hint/answer/answer_confirm/attempt）语义与状态机入口完全不变。
3. `socratic_progress` 前端从「忽略」变「渲染」为纯前端变更；旧历史消息缺字段时防御隐藏（`MessageBubble.vue:176-184` 排除名单判空）。
4. plan JSONB 新键（phase/detours/round_budget/steps[].scaffold_pos/hypotheses/choice_issued…）对旧代码透明；旧会话缺省 guiding 零迁移（`policy.ensure_state` 幂等）。
5. `_update_mastery` weight 默认参数；`_parse_judge` 新字段缺失回落现状。
6. hint_level 列继续存 0-3（`main.py:1454-1456` 同步），外部消费方（mastery_summary 的 hint_counts/answer_requests）不受影响。

---

## 7. 数据模型与迁移

### 7.1 领域概念 → 现有模型映射（防套表）【已落码】

| 领域概念 | 承载 | 证据 |
|---|---|---|
| 引导会话 | `TutorSession`（零新列） | `models/tutor_session.py:25-65` |
| 教学阶段/诊断/绕行记录/轮次预算/假设队列/选项 | `TutorSession.plan` JSONB 新键 | `policy.ensure_state` policy.py:96-117；快照 deepcopy 自动覆盖 |
| 步骤知识点归属 | `plan.steps[i].kp_code/kp_name/kp 掌握基线` | `main.py:377-386` |
| 前置关系 | `KpPrerequisite`（ALTER 扩 4 列） | `models/growth.py:62-81` |
| 掌握度 | `MasteryRecord/MasterySnapshot`（不动） | `student_router.py:2867-2933` |
| 学情事件 | `LearningEvent`（不动） | `models/learning_event.py:47` 幂等索引 |
| 错题归因 | `ErrorRecord.error_type/kp_code`（列已存在，调用侧补传） | `main.py:1281-1294` |
| 补课物料缓存 | **新表 `kp_resource`** | `models/growth.py:84-107` |

### 7.2 Alembic 迁移【已落码，revision `sgv2_kp_graph_extension`】

一个 revision、两个变更、幂等（inspect 探测跳过已存在项）、可逆（downgrade 先删表后逐列 drop，`sgv2_kp_graph_extension.py:75-84`）：

1. **ALTER `kp_prerequisites`** +`source`(String16, default seed) / +`confidence`(Float, default 0.5) / +`evidence`(Text) / +`status`(String12, default **approved**——存量种子边保持参与查询，GraphView 行为不变)。理由：边数据来源治理与审批流（未审批边不参与引导回溯）。
2. **CREATE TABLE `kp_resource`**：(kp_code, kind) 唯一约束 + ix_kp_resource_kp 索引 + payload JSONB + use_count。理由：绕行物料按 (kp, kind) 缓存复用，可选缓存写失败不影响链路。

**不变更**：tutor_sessions（零新列）、mastery_*、learning_events、error_records、knowledge_points（细粒度知识点入表属数据工程 §4.2 步骤 0，不在 schema 层）。**待施工新增：无新表**（G9 的 `detour_blocked`、G11 的一跳传播均落 plan/写路径，schema 零变更）。

---

## 8. 前端重构

### 8.1 信息架构【已落码】

对话仍是唯一主界面（一屏一职责）；新增全部是对话内卡片与状态条，不新增页面/侧栏（防 feature soup）：

```text
顶部步徽标（升级）：第 N/M 步 · 阶段 · 提示档 · 知识点 chips（DialogView.vue:12-13、:248-290 消费 progress 卡）
消息流：文本气泡（引导/追问/示例）
        ├─ socratic_error_analysis 卡：错在哪（error_move）+ 你的原话 + 关联知识点 + 追问（MessageBubble.vue:118）
        ├─ socratic_detour 卡：先补 5 分钟 X（工作示例 + 检验题作答入口 + [回原题][跳过]）（:142）
        ├─ socratic_detour_result 标签：passed/failed/skipped + 桥接语（:152）
        ├─ socratic_progress 紧凑进度条：步数/阶段/档位/知识点/掌握档/本轮 N/8（:106-116）
        ├─ socratic_step_choice（已用置灰，历史回显同构）（:122、:495-497）
        ├─ figure / hint / complete 既有卡
底部操作条：固定「我没思路」低评判入口（发 attempt 文本，后端强信号直进 gap 门控）+ 既有 求助动作
完成卡：掌握度增量条（kp before→after）+ 补课摘要 + 复习徽标 + 四出口按钮
```

### 8.2 组件与 store 改动清单【已落码；G15 待施工】

| 文件 | 改动（状态） |
|---|---|
| `messageModel.js` | 【已落码】注册新卡与 progress 渲染数据；`usedChoices` 已用态（`:73-75/:228`）；五档中文映射（`:378-389`）；`markHistoryUsedChoices` 历史还原（`:416-449`）；未知字段防御 |
| `MessageBubble.vue` | 【已落码】进度条渲染（`:106-116`）、三新卡接入（`:118/:142/:152`）、选项已用态（`:495-497`）。【待施工 G15】选项组标题固定复读「这一步可以从哪儿入手？点一个继续 👇」（`:515`）——按 phase/kind 差异化（opening「先选个方向试试」/ guiding「换个思路？点一个或直接打字」/ replay「回到这一步…」现有区分基础上扩展），并允许一行自定义引导语由后端随卡下发 |
| `DialogView.vue` | 【已落码】`onSocraticChoice`（`:410`）、`onTutorAction` 新值 + stuck 强信号（`:504-510`：detour_skip/resume/stuck）、深链 explain/kp/ask/review（`:665+`） |
| `useChat.js` | 【已落码】tutorAction 透传（前端无白名单，payload 透传零改动；学情不从前端传——后端自取画像为权威源） |
| `SocraticErrorAnalysisCard.vue`（新） | 【已落码】错在哪/原话依据/追问，字段防御判空，misconception_zh 后端下发 |
| `SocraticDetourCard.vue`（新） | 【已落码】工作示例 Markdown + 检验题作答（走 attempt 协议，后端 detour 分流承接）+ resume/detour_skip 两按钮 |
| `SocraticCompleteCard.vue` | 【已落码】mastery_delta 增量条 + detour 摘要 + FSRS 徽标 + 四按钮 |
| `DualView.vue` | 【已落码】双师课堂同步新动作值（`:1601-1605`）——改协议必双处同步的纪律已执行 |
| `frontend/e2e/demo-seed-verify.mjs` | 【已落码】`:65-75` 断言重写：选项卡按步去重 ≤1、wrong 后必有错因卡、完成卡含掌握度增量、complete ≥1 保留 |
| `frontend/test/socraticV2Chat.test.ts`（新） | 【已落码】15 用例（本会话实跑全过） |

**不做**：GraphView/ErrorsView/ReportView/ProfileView 本轮不动（深链自动进新链路）；错题本内嵌 butler 答疑第二通道合并后置专项（记录为已知割裂）。

---

## 9. 可靠性与 Failure UX

| 失败点 | 策略 | 用户所见 | 状态 |
|---|---|---|---|
| KC 标注失败/超时 | 静默跳过（3s 硬闸），会话降级为无 kp 引导 | 无感（无知识点 chips、掌握度不写） | 已落码 `main.py:1571-1573` |
| 判答 LLM 失败/超时 | `_parse_judge` 回落 partial 追问 | 现状追问文案 | 失败分支已落码；**超时硬闸 G5 待施工** |
| 诊断字段缺失 | 新字段置 None 回落现状 | 现状文案路径 | 已落码 `main.py:3205-3245` |
| 前置链零邻接 | ERROR 告警（附覆盖率）+ detour 降级强制加档，绝不静默空转 | 「这步我直接做给你看」 | 已落码 `kp_graph.py:132-141` + `main.py:994-1000/:1359-1364` |
| 补课物料失败/泄题 | 跳过绕行 → 原步强制档 3 | 同上 | 已落码 `main.py:1799-1819` |
| detour 内新题 | 过硬闸 → detour 置 skipped 走新题入口（绕行不跨题） | 正常换题 | 已落码 `main.py:2040-2058` |
| 掌握度/事件写失败 | fail-open log 不阻塞 | 无感 | 已落码 `main.py:1755-1756` |
| 错因 AI 回填失败 | 任务内部吞异常 | 无感 | 已落码 `main.py:693-701` |
| LLM 求解不可用 | 诚实降级 degraded 卡 | 明确告知 | 既有（KEEP） |
| SSE 中断/停止 | 三持久化点（plan 就绪即 commit `main.py:405-411`；followup 尾部 commit+回滚 `:681-689`）+ regenerate 快照恢复（phase/detours 随 deepcopy） | 「重新生成」恢复 | 既有 + V2 状态自动覆盖 |
| 轮次预算耗尽 | 强制档 3 → 复述 → 出口选择（学生确认制） | 明确出口文案 | 已落码 `main.py:1374-1391/:2225-2307` |
| 同缺口反复绕行 | **G9 blocked 集合 + 会话总额闸** | 档 3 兜底 | 待施工 |
| 心跳/心跳中断 | 30s `: ping`，wait 不 cancel 事件 | 无感 | 既有 `agent_router.py:1197-1223` |

---

## 10. 实施计划

### 10.1 已落码清单（工作区现状，未提交——不执行任何 git 写操作）

后端：`policy.py`（六阶段/五档/预算/假设队列/gap 门控/detour 分流判定）、`kp_graph.py` 服务层（growth_router 四端点改薄封装）、`main.py` V2 改造（KC 标注/开场门控/选项单发/错因卡/detour 全套/record_step_outcome/沉淀五动作/meta.socratic/出口链）、JUDGE 契约五字段+预算 900、`_update_mastery(weight)`、agent_router 三层透传+白名单扩值、错题归因补全、迁移 `sgv2_kp_graph_extension`、seed 脚本对齐断言。
前端：`messageModel.js`/`MessageBubble.vue`/`DialogView.vue`/`useChat.js`/`SocraticCompleteCard.vue`/`DualView.vue` 改造 + `SocraticErrorAnalysisCard.vue`/`SocraticDetourCard.vue` 新卡 + `socraticV2Chat.test.ts` + e2e 断言重写。
测试资产：`test_socratic_v2.py` 51 项、旧回归 `test_socratic_solver.py`+`test_iter05_socratic.py` 51 项、前端 28 项——**本会话实跑全过**。
文档：`docs/API接口文档.md` §11-13（卡片族/图谱四端点/learning-events）、`CONTRACT.md`、本设计。

### 10.2 施工顺序原则

剩余工作按「先接现有骨架的线（G1/G2/G4——零新概念，纯接线）→ 补确定性闸门（G5/G6/G7/G9）→ 升级定位语义（G3/G8/G10/G11/G12）→ 建评测（G13）」排序；每步独立可合并、有测试；不执行任何 git 写操作。

### 10.3 后端有序步骤（剩余）

> **施工记录（2026-10-25 第四批/收尾，未提交）**：§10.3 后端 12 步全部完成，本设计后端施工收官。本批无新迁移——G9 `detour_blocked`、G11 一跳传播、G13 `rounds_total` 全落 plan JSONB（§7.2 预案兑现：schema 零变更）；存量迁移 `sgv2_kp_graph_extension` 做**可执行可逆性实证**：临时空库 `alembic upgrade head`（全链跑通至 sgv2，`kp_prerequisites` 四治理列 + `kp_resource` 表落库验证）→ `alembic downgrade tel_001_two_end_link`（列/表干净移除）→ 再 `upgrade head`（可重放），临时库已删。收尾补测试：`_session_metrics` 旧会话回落口径、`query_kp_deps` 未知 kp 诚实空态（套件 95 项）。README.md:36 承诺核对一致（不报答案=学生确认制揭示+find_leak 程序闸、诊断卡点=错因假设+placement、排复习=FSRS 自动排期）。
> **评审第 1 轮修复（同日）**：① detour 检验通过分支的 record_step_outcome 补 `_record` 守卫（断流后重生成重放补课通过消息曾会重复写掌握度/LearningEvent——rg_ 前缀新 client_msg_id 使幂等键不去重，且 mastery 写先于事件、不在 plan 内不受快照恢复；与 guiding/placement 分支同款纪律）；② 求助信号分级 `policy.help_signal_kind`：显式求助（HELP_REQUEST_RE）升级为不受 judge verdict 分类门控的确定性强信号（仅 correct 例外——已证实答对不劫持），弱信号维持 clarification/partial + scaffold≥2 双门槛。新增 5 用例并 A/B 实证敏感性（摘除守卫/还原旧门控即红）；门禁 19 套件 632 passed。
>
> **施工记录（2026-10-25 第三批，未提交）**：**后端有序步骤 1-12 全部完成**。本批落码步骤 4（G4a）/5（G4b）/11（G11）/12（G13）——`main.record_step_outcome` 成功路径调 `learning_profile.invalidate`（G4a，fail-open，detour/placement 通过同走此路径）；`butler/orchestrator.py` 事件映射补 `socratic_completed`→`refresh_profile_from_mastery`（`socratic_step` 高频只落表）+ `butler/tools.query_kp_deps` 委托 `kp_graph` 服务层（approved 一跳 + 名称归一，可选 user_id 交叉掌握度，响应增 `deps` 字段向后兼容、registry 输出模型扩可选字段、`call_tool` 路径带 context user_id、registry handler 保持两参——`test_handler_ignores_model_provided_user_id` 安全契约不变）（G4b）；`record_step_outcome` 内 correct 一跳前置传播 `+policy.PREREQ_CREDIT(0.04)`（只加给 <0.4 的既有记录，未学不臆造、悬空边跳过、detour/placement 通过走 override 不二次传播）（G11）；会话级观测 `_session_metrics`（scaffold_distribution / rounds_used=plan.rounds_total 会话累计 / detour_pass_rate=passed/(passed+failed)，skipped 不计分母）进 `socratic_completed` payload 与 `socratic.session_metrics` 结构化日志，KC 成功率 `socratic.kc_tag_done` 带会话维度（G13a）。**`round_budget.used` 随步重置不能当会话口径**——新增 `plan.rounds_total` 跨步累计（`policy.bump_round` 维护）。G13b 模拟学生回归 `tests/test_socratic_sim_student.py`（三 persona × N 题，`SOCRATIC_SIM_QUESTIONS` 扩规模，同 `test_classroom_acceptance` 凭据门控契约）——**本会话实测环境配了 LLM 凭据、真实外呼跑通**（3 会话、零泄题、轮次预算兜底生效，`avg_rounds=8.67`、`detour_trigger_rate=0`——测试库无边表数据，detour 不触发属 A15 语义内诚实降级）。验证：`pytest tests/test_socratic_v2.py -q → 93 passed`（累计 42 项新增）；`test_butler_domain_tools/m2_registry/workflow_tools → 230 passed`（`test_butler_student_chat` 两失败经 HEAD 版本 A/B 实证为存量失败、与本批无关）。
>
> **施工记录（2026-10-25 第二批，未提交）**：步骤 1（G1）/2（G2）/3（G5）/6（G6）/7（G7）/8（G9）/9（G3+G10）/10（G8）已落码——`policy.py`（adjust_scaffold 修正消费、rotate/resolve/stuck、bypass_detected、detour_budget_left/detour_blocked_kps、TEMPLATE_OPENERS、meta 计数）、`kp_graph.py`（locate_gap outer-fringe + prefer_kp 行为信号）、`prompts.py`（HYPOTHESIS_BLOCK / DETOUR_CHAIN_BLOCK / TEMPLATE_STRICT_NOTE / placement 文案）、`main.py`（judge 15s 硬超时、统一输出审查管道、假设轮转、bypass 出口、detour 硬边界、placement 全套、**opening→guiding 状态转换补漏**——S0 首答判定后 set_phase 曾缺失）。同批修复 `_record_attempt/_bump_step_stat` 浅拷贝替换 session.plan 顶层后本地 `plan` 引用陈旧的隐患（bump_round 后重新绑定）。验证：`pytest tests/test_socratic_v2.py -q → 83 passed`（51 存量 + 32 新增）；`test_socratic_solver.py + test_iter05_socratic.py + test_socratic_figures.py + test_prompts_quality.py → 187 passed`；butler/routing/kernel/m2/graph/student 邻接面 393 项全过。

1. 【G1】接线 take-up 升降：`_on_correct`/`_on_wrong` 消费 `judge.uptake` 调 `policy.adjust_scaffold`（修正 policy.py:183 的同义反复为 absorbed→max(0, prev−1)、not_absorbed→+1），补升降双用例进 `test_socratic_v2.py`。
2. 【G2】接线上 hypothesis 追问循环：追问靶点改 `policy.top_hypothesis`（probe 缺失时按 top-1 error_move 构造）；学生反驳（clarification/challenge 短路）后轮转下一假设；同假设连续 2 轮未排除 → 升档不换问法。
3. 【G5】判答硬超时：`_judge` 的 `_chat` 调用包 `asyncio.wait_for`（15s）+ 超时回落 partial。
4. 【G4a】画像缓存失效：`record_step_outcome` 成功路径与 detour passed 后调 `learning_profile_service.invalidate(uid)`（fail-open）。
5. 【G4b】butler 接线：`orchestrator.py:54` 映射补 `socratic_completed` → `refresh_profile_from_mastery`；`tools.py query_kp_deps` 改委托 `kp_graph` 服务层（筛 approved + 一跳链）。
6. 【G6】bypass 出口：新增 `policy.bypass_detected`（连续 2 轮 not_absorbed 或步内 help_count≥2 无 correct）→ 主动提出 `exit_offer`（学生确认制揭示）。
7. 【G7】统一输出审查管道：`_stream_student_text` 收尾合并泄题/复读/模板腔三检查（有界重生成 1 次→确定性轮换兜底），`meta.socratic` 补 `repetition_blocked/template_blocked` 计数。
8. 【G9】detour 硬边界：`plan.detour_blocked` 集合（同 kp failed/skipped≥2）+ 单会话 detour 总数 ≤2，`_try_start_detour` 首行拦截，结构性失败进 socratic_completed payload。
9. 【G3+G10】缺口定位升级：`hypothesis_kp` 双信号（命中前置链优先）+ `locate_gap` outer-fringe 语义（直接前置全达标而自身未达标的最近节点）+ detour 物料 prompt 注入 `chain_detail`。
10. 【G8】冷启动微评估：无 mastery_records 用户 opening gate 改发 1 道检验题（复用 detour 物料管线），答对记中性后验继续原题、答错进 detour。
11. 【G11】一跳掌握度传播：correct 时对直接前置 <0.4 节点 +0.03~0.05 credit（写路径内，policy 纯函数不变）。
12. 【G13】观测与回归：meta.socratic 三指标（档位分布/轮次消耗/detour 回归率）进日志观测；MathDial 式 LLM 模拟学生（概念混淆/粗心/摆烂三 persona × 20 题）跑泄题率/复读率/平均轮次/detour 触发率五指标，挂 `test_prompts_quality.py` 同一 CI 门槛（非阻塞上线项）。

### 10.4 前端有序步骤（剩余）

1. 【G15】选项组标题差异化：按 phase/kind 变文案（消除 `MessageBubble.vue:515` 固定复读感），支持后端随卡下发一行自定义引导语。
2. 【G9/G13 配套】detour blocked 状态与补课记录在完成卡/进度条的历史回显（detours payload 已有 status/rounds）。
3. e2e 增断言：预算耗尽出口文案出现、错因假设轮转后追问内容变化（依赖后端 10.3 步骤 2/6）。
4. 前端 typecheck/test/build 全过 + 四态截图验收（初始 / 答错错因卡 / 补课卡 / 完成卡）。

---

## 11. 验收标准（Acceptance Matrix）

| # | Feature | Trigger | Backend | Persistence | Visual | Artifact/证据 | Status |
|---|---|---|---|---|---|---|---|
| A1 | 选项卡每步最多一次 | 同一步连续作答多次 | 判 wrong/partial/clarification 后不再生成选项 | `plan.steps[i].choice_issued` 落库 | 第二次起无新选项卡；旧选项已用置灰 | `test_socratic_v2.py` 选项单发用例（实跑过）+ e2e `data-soc-choice-step` 去重断言 + 截图 | 代码已过测试；浏览器截图待补 |
| A2 | 答错收到错因分析卡 | 作答被判 wrong/partial | judge 五字段 → error_analysis 卡 | 卡随信封落库 | 卡内引用学生原话、不含答案 | 单测 + find_leak 零泄露日志 + 截图 | 同上 |
| A3 | 提示档权变升降 | 独立答对→下一步 | 起步档 = max(0, 本步所需−1)；【G1 后】absorbed 同步降档 | `scaffold_pos/max_scaffold_reached` 落 plan | 进度条档位变化可见 | 单测 + 截图 | 升档/渐退已过测试；take-up 降档待 G1 |
| A4 | 轮次预算出口 | 同一步 8 轮无进展 | 强制档 3 示范 → 出口选择（学生确认制；非最后一步档 4 / 最后一步 answer→confirm） | `round_budget`/`exit_offer`/`was_revealed` 落 plan | 出口文案与按钮可见 | MockLLM 多轮单测 + 截图 | 已过测试；长对话回归剧本为后置补充 |
| A5 | 前置绕行补课 | 受挫门控/显式求助/开场缺口 | `locate_gap` 定位 gap_kp → detour 卡（示例+检验题，经 find_leak） | `plan.detours[]` + 卡落库 | 补课卡渲染、理由可见 | 单测（隔离/退层/泄题拦截实跑过）+ Before/Detour/After 截图 | 同上 |
| A6 | 补课有真实回题效果 | 检验题通过 | 回原步 current_step 不变、scaffold 保持、mastery(weight=0.3) 写 gap_kp | mastery_records 更新 | 桥接语可见 | DB 查询证据 + 截图 | 单测过；生产边数据 A15 达标后才可标 PASS |
| A7 | 每步学情写回 | 每次判答 | `_update_mastery(weight)` + `LearningEvent(socratic_step)` 幂等落 | mastery_records/snapshots/learning_events | — | DB 行 + 幂等键去重证据 | 单测过（weight 口径用例实跑过） |
| A8 | 错题归因完整 | 引导中答错 | `_upsert_error_record(error_type, kp_code, origin='socratic')` + AI 回填 | error_records 两列非空 | 错题本条目显示错因/知识点 | DB 查询 + 错题本截图 | 单测过；浏览器链路待验证 |
| A9 | 会话沉淀 | completed/revealed | `socratic_completed` 事件 + butler emit（fail-open）+ 情景记忆 | learning_events 一条 + `_mastery_delta_cache` | 完成卡掌握度增量/补课摘要 | DB + 截图 | 单测过；【G4 后】画像刷新才随之生效 |
| A10 | 判分结论可见 | 每轮判答后 | progress 卡字段齐全（phase/档位/kp/掌握档/轮次） | envelope 落库 | 紧凑进度条渲染（历史回显同构） | 截图 | 前端用例实跑过；截图待补 |
| A11 | 防泄题不回退 | 全部新文本路径 | 所有学生可见文本经 `_stream_student_text`/find_leak（含 detour 物料） | leak_blocked 计数 | 无答案泄露 | `test_iter05_socratic.py` 回归全过（实跑）+ 泄题物料拦截用例 | 已过 |
| A12 | 失败可恢复 | 停止/断流/重新生成 | regenerate 快照含 phase/detours | plan 恢复正确 | 会话继续不重置不重复计数 | 快照 guard 单测（实跑过）+ 截图 | 已过 |
| A13 | e2e 断言新语义 | demo-seed-verify | 选项卡按步去重 ≤1、wrong 后必有错因卡、完成卡含 mastery_delta、complete ≥1 | results.json | — | e2e 运行输出 | 断言已重写（实读）；全量 e2e 运行待环境 |
| A14 | 旧端点零破坏 + 首答不劣化 | 回归 | /chat、tutor_action 旧值、GraphView 四端点、learning-events 契约不变；KC ≤3s 硬闸不劣化首答基线 95~108s（`docs/compose/spec/student-chain-fix.md:13`） | — | — | 旧回归 51 项实跑全过；首答延迟观测待环境 | 部分验证 |
| A15 | **编码对齐（A5/A6/A7 的数据前置）** | 种子/维护脚本执行 | `assert_code_alignment` JOIN 覆盖率 =100%（种子阻断；运行时零邻接 ERROR 告警 + 降级加档） | — | — | seed `--check` 输出 + JOIN SQL 抽查 | 脚本已落码；**生产库对齐未验证——A15 达标前 A5/A6 不得标上线** |
| A16 | 显式求助即诊断 | 学生点「我没思路」 | gap 门控直接触发（不设档位门槛） | detour 或加档决策落 plan | 求助后出现诊断/补课/加档响应而非新选项 | 单测 + 截图（开场首步首次求助即触发） | 单测过；截图待补 |
| A17 | 【G1/G2】take-up 与假设轮转 | correct+absorbed / 反驳 | absorbed 降档；反驳后追问切换假设；同假设 2 轮未排除升档 | hypotheses/scaffold 落 plan | 追问内容随假设变化 | 新增单测 | **已过测试**（test_socratic_v2.py::TestTakeupBidirectional/TestHypothesisRotation，95 项套件实跑） |
| A18 | 【G6】bypass 出口 | 连续 2 轮 not_absorbed / help_count≥2 无 correct | 主动 exit_offer（学生确认制） | exit_offer 落 plan | 出现「我直接做给你看」邀请 | 新增单测 + 截图 | **已过测试**（TestBypassExit）；截图待前端轮 |
| A19 | 【G7】输出审查计数 | 连续对话 | repetition_blocked/template_blocked 计数入 meta.socratic | 信封落库 | 复读/模板腔可观测 | 计数断言 | **已过测试**（TestOutputReviewPipeline） |
| A20 | 【G9】detour 无死循环 | 检验连败/反复跳过 | 同 kp blocked + 会话总额 ≤2；降级档 3 兜底 | `plan.detour_blocked` | 不再重复发同一补课卡 | 新增单测 | **已过测试**（TestDetourHardBoundary） |

**评测扩展（非阻塞）**：3 个长对话回归剧本（带误解学生/坚持要答案学生/挑战型学生各 10+ 轮）+ 模拟学生批量评测（G13）五指标基线：泄题率、复读率、平均轮次/步、detour 触发率、detour 后回归原题独立答对率。

---

## 12. 取舍、风险与不做的事

| 取舍 | 理由 | 风险与对策 |
|---|---|---|
| 状态进 plan JSONB 而非新列 | 与既有模式一致、零迁移风险；regenerate 快照自动覆盖 | 查询效率非热点（会话内单行读写，`_touch_plan` 重赋值解决 ORM 追踪）；量大后可后置抽列 |
| 保留选项卡（不删除） | AGENTS.md §15.2 能力连续性；冷启动低门槛入口 | 单发 + 已用态 + 内容升级三重治理；G15 消除固定文案复读感 |
| 诊断采用观察式（首答+画像+KC）而非审问式 | 不加首答延迟；productive failure 排序 | 首答信息不足时 gap 门控（受挫/求助）兜底；G8 补冷启动微评估 |
| KC 标注 fail-open 而非阻塞 | 首答延迟红线（95~108s 基线） | 单点退化静默——G13 观测成功率，题库 kp 复用为后置增强 |
| detour 硬前置 = 编码对齐（A15） | 边码悬空则前置链恒空，detour 空壳违反 AGENTS.md §8 | 未对齐期间诚实降级（告警+加档）；**A15 达标前 A5/A6 不得标上线** |
| hint_level 列与五档双轨 | 旧消费方兼容（mastery_summary 等） | 列/JSONB 漂移风险——`_sync_hint_level` 单点同步（`main.py:1454-1456`），纪律：改档必经它 |
| `_update_mastery` weight 参数 vs 第二套掌握度 | 禁平行内核（AGENTS.md §2.4） | 默认参数保证现有调用方零回归（旧回归 51 项实跑过） |
| 不合并错题本 butler 答疑第二通道 | 范围控制（涉及 butler 桥与流式改造） | 记录为已知割裂，后置专项 |
| 学习风格字段不修复不复用 | Pashler 2008 系统证伪（调研②） | 死字段保留不扩写，避免 feature soup |

**明确不做（本轮）**：全量 BKT 切换、教研审批后台 UI、行为反推边、学习风格画像、错题本 butler 通道合并、GraphView 视觉改版、学生端全域 Product Contract / Golden 截图集（另列文档债——AGENTS.md §0 补齐义务，非本轮范围）、DKT/SAKT 深模型与 IRT 全题库标定（调研②负决策）。

---

## 13. 本会话验证记录

| 检查 | 命令 | 结果 |
|---|---|---|
| V2 行为契约 | `cd services/api && DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:54329/mathesis_test .venv/Scripts/python.exe -m pytest tests/test_socratic_v2.py -q` | **51 passed in 3.80s** |
| 旧核心回归（泄题/判答/降级） | 同法 `pytest tests/test_socratic_solver.py tests/test_iter05_socratic.py -q` | **51 passed in 5.23s** |
| 前端 V2 契约 | `cd frontend && pnpm vitest run test/socraticV2Chat.test.ts test/messageModel.test.ts` | **28 passed (15+13)** |
| HEAD 旧版取证 | `git show HEAD:services/api/app/skills/socratic_solver/main.py` + grep `_step_choices/auto_level` | 六处发射（L393/447/756/797/916/1029）+ 机械封顶（L963-964）确凿 |
| 接线缺口取证 | `grep adjust_scaffold|top_hypothesis|uptake main.py/prompts.py` | adjust_scaffold/top_hypothesis 零调用；uptake 仅解析未消费（G1/G2 证据） |
| 画像/butler 缺口取证 | `grep invalidate`（引导链零调用）；读 `butler/orchestrator.py:54`、`butler/tools.py:110-120` | G4/G12 证据 |
| e2e 断言 | 实读 `frontend/e2e/demo-seed-verify.mjs:65-75` | A13 新语义已写入 |

**未验证/未跑**：全仓库测试套件、浏览器真实链路截图（e2e 全量运行）、生产库 `kp_prerequisites`↔`knowledge_points` 编码对齐现状（A15）、首答延迟基线复测——均为后续实施轮义务，本文档不宣称已验证。
