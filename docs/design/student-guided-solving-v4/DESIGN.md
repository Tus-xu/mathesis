# 学生端引导式解题 V4 总体设计（DESIGN）——诊断路由引擎 × 全回合交互形式 × 教材溯源补课

> **文档地位**：本文件是 V4 轮唯一权威设计文档。上游输入：用户 2026-10-27 两次最终裁决（依据 5 张真实会话截图）、V3 断裂审计（五张截图 × 代码双向证实）、三轮外部调研（交互形式 / 诊断路由 / 内容与检验，来源嵌于各节）。V2 `docs/design/student-guided-solving-v2/DESIGN.md` 与 V3 `CHAIN-DESIGN.md` 中未被本文修改的条款继续有效。
>
> **基线约束**：当前工作树含 v2+v3 两轮未提交改动（基线，禁止回滚）；第三轮清零 run（dwfrun-aef37357）已完成、定向门禁全绿，V4 在其上施工。本轮禁止任何 git 写操作。
>
> **一句话**：把「披着引导外衣的问答机器人」改造成**由诊断路由引擎驱动的结构化交互引导系统**——每一回合的学生应答都是低输入成本的结构化交互（后端下发 form 载荷），每回合作答都更新 BKT 掌握概率并触发规则路由，连续失败溯源到知识图谱最弱前置、用**真实教材内容**（带出处）补课、补完必过结构化检验、检验过必走平行迁移再回归原题；引导恰到好处（2 次无效即停、转真实内容讲授），既不放水也不无限追问。

---

## 0. 一页纸结论

| # | 用户裁决 | V4 对症 | 落点 |
|---|---|---|---|
| 1 | 「取正/取负」天然二元判断被渲染成文本输入框 | 新增 `binary` 形式（二元/三元按钮组）+「R-二元必二元」决策规则；wrong 后允许 binary（修 R17 锁死） | §4.2 / §5.3 T-规则 |
| 2 | v3 的 9 种组件只在设计时刻生效，追问回合仍发纯文本 | 三处 free_text 直返分支（main.py:1419、2348-2349、2380-2381）改造为「每回合必发 form 载荷」+ **六类零卡回合补齐（澄清/off_topic/示范预告/检验澄清/selfex 答错追问/揭示续接下一步首答，§3.4b）**；free_text 降级为 last_resort 例外 | §3 per-turn 协议 |
| 3 | KG/学情不参与路由，LLM 顺着学生的话即兴出题 | 诊断路由引擎（routing.py 纯函数层）：每回合 解析→BKT→规则路由；≥2 连败→`kp_graph.locate_gap` 溯源→微补救状态机 | §5 路由引擎 |
| 4 | 提示阶梯缺失，连败只会文字追问后「回复好」 | L1-L4 阶梯与五档脚手架对齐并绑定形式；出口确认改按钮卡；连续失败自动升级 | §5.5 阶梯 |
| 5 | bkt.py/kp_graph.py/learning_profile.py 是装饰 | bkt.py 真内核接进 `_update_mastery`（docstring 预留点落地）+ 会话内 BKT 在线更新 + learner_snapshot 步间刷新 | §5.2 |
| 6 | KG 补课不能凭空讲 | `_detour_material` 从 LLM 即兴改为 kb/RAG 检索→LLM 仅组织→讲解卡带出处（doc_title/chunk_id）；拿不到内容显式降级 | §6 内容供给 |
| 7 | 学后必须有引导性检验 | 检验强制结构化交互（删 `_detour_check_interaction` 的 T2+ free_text 直返）；通过→平行迁移→回归；未通过→换形式再讲或升阶梯 | §7 检验闭环 |
| 8 | 恰到好处：引导 2 次无效即停、转真实内容讲授；讲完必检验 | 决策表硬规则：**无效轮 stall_count≥2（wrong/partial/skipped 均计）**才触发微补救（先探测）；禁止 0 引导就讲解（首错 T5 无条件命中必引导）；检验不放水 | §5.3 / §7 |

**不做的事**（防 feature soup）：不加新一级页面、不加新数据库表（全部落 plan JSONB / 既有表扩 JSONB 键）、不动教师平台 textbook_v2 索引域（AGENTS §14.11）、不动无题门禁/举一反三/错题本/双师课堂/上传题目讲解等既有能力（R6 保护清单见 §11）。

---

## 1. 问题诊断（用户裁决 → 机制本体，全部亲读代码证实）

V4 断裂审计已逐条给出证据链，本轮设计者对关键断点逐一复读确认。摘录与本设计直接相关的机制本体：

1. **追问回合零载荷**：wrong/partial 出口经 `_probe_interaction_events`（main.py:2267）走 `choose_form`，但 main.py:2348-2349 `if decision.form in (FORM_FREE_TEXT, FORM_CHOICE): return events`——free_text 时零卡下发；概念类卡壳在 R15（需 hypothesis_stuck）/R16（需 misconception==formula 且 tier≤1）双不命中时落 R21 默认 free_text（interactions.py:297-298），学生只看到 LLM 文字追问。
2. **形式目录无二元判断**：interactions.py:33-57 的 11 种形式中没有 binary/符号判断形式；R17（interactions.py:161 `choice_banned = ... or last_verdict == "wrong"`）还在 wrong 后禁发 choice——「x=-1 左边 f'(x) 取正还是取负」结构性不可能渲染成按钮。
3. **决策输入缺口**：`_last_perf_of`（main.py:846-858）不含 `wrong_count`、不含 `latency_ms`（D5 契约注释 interactions.py:141-142 已声明 latency_ms，调用侧没传）——形式选择器看不到「已连续 3 轮答错」。
4. **detour 检验题 free_text 例外**：`_detour_check_interaction`（main.py:4426-4432）tier>TIER_EMERGING 直接 `return "free_text", None`——截图 2 学生被迫打 `(x-4)(x+4)` 即此路径。
5. **补课内容纯 LLM 即兴**：`_detour_material`（main.py:4539-4632）缓存 miss 后单次 LLM 生成，prompt（prompts.py:570-595）输入只有 kp_name/掌握度/origin_context/chain_block，零检索零出处；缓存写 `source="llm"`（main.py:4483-4484）。RAG 管线（kb_router.py:396 `kb_retrieve` 原生支持 `kp_codes` 过滤 + scope 端隔离 + top1_score 0.35 门槛）与 socratic 补课链零接线（socratic 侧检索仅开场解题草稿 `_retrieve_draft`）。
6. **检验通过直桥回归、失败只换数字**：main.py:4692-4734 `verdict=="correct"` → `DETOUR_BRIDGE_TEXT` 直接回原步（无迁移题轮）；失败重试仅 DETOUR_RETRY_NOTE（prompts.py:606-609）「换一组数字、换一个背景」，不改交互形式；且检验失败分支不写学情（仅 correct 写 record_step_outcome）。
7. **bkt.py 真内核未接线**：`_update_mastery`（student_router.py:2913-2914）是手写 BKT-lite（`p+(1-p)*0.2w / p*0.8`）；`bkt_update`（bkt.py:57）全仓库无主链调用方（`should_use_bkt`/`tier_of` 只在开场分层读快照）。learner_snapshot 仅开场（main.py:731）与回放卡（main.py:3118）两处调用。
8. **出口靠正则打字**：EXIT_OFFER 文案「（回复『好』我就讲这一步）」（policy.py:89-92）+ `EXIT_CONFIRM_RE` 正则消费（main.py:2641）；「我没思路/直接看答案」按钮实为 `chat.doSend('我没思路')` 发文本（DialogView.vue:551/554）。
9. **前端兜底掩盖断裂**：SocraticInteractionCard.vue:27 未知 form → 降级提示+打字回退；ChatInput 常驻（DialogView.vue:99）——后端不发卡时一切退化为底部自由文本框。
10. **遗留断点（第三轮收尾必带项）**：回放卡 FSRS 排期后端下发 dict `{"days_until":...}`（ix_materials.py:728）而前端 SocraticReplayCard.vue:172-193 `schedule` computed 只认数组——「📅 复习排期」在真实 UI 永不渲染；V4 前端向后兼容工作顺手修。

**好消息（复用地基）**：统一交互信封（main.py:775-821）、九字段同构判定器注册表（ix_judge.py:520-530）、程序化物料构建（ix_materials.py:392-485）、五档脚手架权变升降（policy.py:206-220）、`locate_gap` KG 溯源（kp_graph.py:110-207，含 G3 行为信号/outer-fringe/零邻接降级）、泄题红线（main.py:4490-4500）、RAG 管线（kernel/rag.py + kb_router.py:396）、jsxgraph 前端（MathFigure.vue）全部 KEEP/ADAPT。

---

## 2. 总策略：KEEP / ADAPT / CREATE 决策表

| 能力 | 决策 | 依据（亲读） |
|---|---|---|
| socratic_interaction 统一信封 + 前端分发壳 | **KEEP**（扩字段） | main.py:775-821 / SocraticInteractionCard.vue 信封同构，新形式即插即用 |
| v3 九种交互形式组件 + 判定器 | **KEEP** | ix_judge.py 九判定器九字段同构；前端 9 组件全链路已通 |
| choice / free_text | **ADAPT** | choice 保留四语境；free_text 降级为 last_resort 专用形式（§3.3） |
| choose_form 规则引擎 | **ADAPT** | interactions.py:119-298：R17 开 binary 例外；R21 重写为决策表；D5 输入扩列 |
| 五档脚手架 + adjust_scaffold/band_shift | **KEEP**（语义对齐 L 阶梯） | policy.py:35-51/206-220/685-741 权变状态机即「连续失败自动升级」现成实现 |
| GAP_WRONG_COUNT=3 | **ADAPT → 2** | policy.py:60（受挫门控 wrong 口径）；**路由阈值另用新计数器 stall_count≥2（无效轮，partial 也计），见 §5.3 口径前提——对齐用户裁决「2 次无效即停」的准确语义** |
| bkt.py 四参数 BKT | **ADAPT（接线）** | bkt.py:57 `bkt_update` 按 docstring 预留点替换 `_update_mastery` 内核（数据达标分支） |
| kp_graph.locate_gap | **KEEP** | 根因=最弱前置的现成实现（outer-frringe/行为信号/退层 exclude 全有） |
| detour 状态机 + 泄题红线 + G9 硬闸 | **ADAPT** | 保留单会话 ≤2 与 blocked 集合；状态机内插 probe/transfer 段 |
| RAG 管线（kernel/rag.py，kb_router 同款调用） | **ADAPT（接线）** | kb_router.py:410/422 已示范服务内直调 pipeline；禁止平行内核 |
| KpResource 缓存表 | **ADAPT** | growth.py:84-107：payload 扩 citations/degraded 键；source 扩枚举 `kb`/`llm_fallback`；无迁移 |
| LearningEvent / mastery_records | **KEEP** | 事件 payload 扩 spent_ms/edit_count/fragile/routing_reason 键；零 schema 变更 |
| MathFigure.vue（jsxgraph） | **ADAPT** | 从教师单侧演示升级为学生可交互探针（figure_probe/figure_slider 的渲染底座） |
| ExprAssembler 符号面板 | **ADAPT（抽出）** | 点选面板抽为 SymbolPalette 复用于 expr_input 与文本回退 |
| EXIT_OFFER/EXIT_CONFIRM 正则 | **ADAPT** | 出口改 binary 按钮卡；正则文本路径保留（旧会话兼容） |
| 三处 free_text 直返点 | **REPLACE（仅该分支行为）** | main.py:1419/2348-2349/2380-2381——「无载荷」行为被 R1 废除，其余逻辑不动 |
| 新建 routing.py 路由引擎 | **CREATE** | 与 policy.py 同层同纪律的纯函数层（现有代码无此职责，重复能力检查通过） |
| 新建 kp_content.py 内容供给 | **CREATE（薄）** | kb/RAG 已有检索能力，缺的是「KP→讲解内容+出处归一」的 30 行服务函数 |

---

## 3. per_turn_protocol：每一回合的 form 载荷协议（R1）

### 3.1 铁律

**每一回合的学生应答通道必须是后端下发的结构化 form 载荷。**「回合」分两类（口径经评审修订，全文统一）：**判定回合**——系统等待学生作答以推进状态的时刻（opening 读题三幕、planning、guiding 每步首答——含揭示续接后的下一步首答 Z6、wrong/partial/误解辨析追问、提示阶梯每级、detour 探测/检验/迁移、出口/示范确认、reflecting/transfer）；**对话回合**——学生打字求助/跑题/提问触发的文本回应（§3.4b Z1-Z5）。判定标准（可测）：**判定回合的结构化卡出现率 100%；对话回合文本后收尾必带可点选卡**——即 SSE 流中每个「等待输入」状态结束时，必然已下发一个 `card_type ∈ {socratic_interaction, socratic_step_choice, socratic_detour, socratic_detour_result(带迁移卡), socratic_exit_offer, socratic_confirm, socratic_nudge, socratic_concept_card}` 的卡片，**无任何可交互卡片的回合=0**。

### 3.2 下行信封（v3 信封 KEEP + V4 扩展字段）

在 v3 信封（main.py:807-821：card_type/session_id/step_no/interaction_id/form/move/stage/prompt_lead/spec/allow_text_fallback/allow_skip/skip_label/interaction_reason）上新增**全部 optional** 字段：

```jsonc
{
  // ...v3 全部字段不动...
  "form_source": "router",            // router=路由引擎决策 | fallback=降级兜底（可观测）
  "last_resort": null,                // 非 null 仅当 form ∈ {free_text, expr_input}：
    // { "reason_code": "rt_traits_missing|rt_material_failed|rt_expert_withdraw|...",
    //   "reason_zh": "这一步需要你写出完整式子，其他点选形式都不适用",
    //   "keypad": ["x","^2","(",")","/","√","π"] }   // 按题裁剪的符号键集（R1 强制）
  "hints": { "level": 1, "text": "注意 f'(x) 在 x<-1 时三个因式都取负" }  // L1 高亮线索随卡下发
  "citations": [ { "doc_title": "...", "chunk_id": "...", "kp_codes": ["..."], "quote": "..." } ],
                                      // 教材溯源出处（detour 讲解卡 / L2 概念卡必带，见 §6）
  "degraded": null,                   // 非 null = 内容降级声明 { "why": "kb_no_hit", "zh": "未找到教材原文，本讲解由 AI 生成，仅供参考" }
  "routing_reason": "rt_gap_detour→probe(binary)"  // 决策表 reason（遥测面，前端 tooltip 展示）
}
```

- **spec 仍由 `ix_judge.strip_private` 剥离 `_` 前缀答案键**（main.py:792，防作弊纪律不变）。
- **v3 历史消息兼容**：新字段全 optional，旧卡片（无新字段）渲染零改动；旧前端收到新 form（binary/numline/…）走既有未知 form 分支（SocraticInteractionCard.vue:27 降级提示+打字回退，永不白屏）——升级与回滚均单向安全。

### 3.3 last_resort 例外路径（R1 唯一合法的「打字」）

`free_text` 不再是默认形式（R21 废除），仅**四条路径**可下发（口径全文统一，A9 同此），且除防伪兜底外**必须携带 `last_resort`（理由标签）**：

| 语境 | reason_code | keypad | 说明 |
|---|---|---|---|
| T18 物料链全败（终极兜底） | `rt_material_failed` / `rt_traits_missing` | 必带 | 应发 `expr_input`（见下）仍失败才落 free_text |
| T3 熟手撤架 | `rt_expert_withdraw` | 空 | R13/R14 保留：tier=3 连续独立吸收后的深追 |
| T0 interact 防伪失败 | `rt_anti_fake` | 空 | 既有文本判答兜底（main.py:1788-1795 KEEP）——防伪失败按普通文本走 `_judge`，本就不产交互卡，补 reason 标记仅为遥测口径完整 |
| 判定器 clarification 兜底 | `rt_judge_fallback` | 空 | ix_judge 异常退文本通道（ix_judge.py:14/538-549 兜底线，永不白屏） |

**`expr_input`（新形式）**：确需产出完整数学表达式、且所有低输入形式不适用时（决策表 T18 前置）。前端渲染 SymbolPalette 点选面板 + 骨架模板（可选 `skeleton: "(□-4)(□+4)"`），输入经归一化 + sympy 等价判定（§4.2）——**不是裸 LaTeX 文本框**。free_text 各语境的 keypad 为空但理由标签必带（防伪兜底语境在后端遥测补记 reason_code，不向前端补发卡）。

前端呈现纪律：结构化形式的 `allow_text_fallback` 保留 true（可及性/语音 LaTeX 回填，SocraticInteractionCard.vue:33 现状），但视觉降级为卡底小字「改用打字」；仅 last_resort 卡的文本输入是主通道且必挂 SymbolPalette。底部常驻 ChatInput（DialogView.vue:99）保留（自由求助入口，help_gate 强信号语义不变），它不是引导回合的应答通道。

### 3.4 必发载荷的施工点（三处直返 REPLACE）

| 位置 | 现状 | V4 行为 |
|---|---|---|
| main.py:1419（`_issue_step_interaction` spec is None） | `return` 不发卡 | 物料失败 → 依序降级重试 `build_*` 链 → 终极兜底 `build_expr_input_spec(step)`（程序化，从断言提目标式）→ 仍失败才发 free_text 卡（带 last_resort.reason_code=rt_material_failed + keypad） |
| main.py:2348-2349（`_probe_interaction_events` free_text/choice 直返） | return events | 决策表（§5.3）必然给出可下发形式（binary/numline/cloze/sequence/…）；free_text 仅 §3.3 四语境允许且带 last_resort 载荷 |
| main.py:2380-2381（spec is None 直返） | return events | 同 1419 降级链 |

配套：`_detour_check_interaction`（main.py:4431-4432）删除 `tier > TIER_EMERGING → free_text` 直返，检验形式一律走 §7.2 形式选择。

### 3.4b 其余零卡回合盘点（评审补充，全部亲读证实；A1 口径的另一半）

除三处直返点外，代码中还有 5 类「等待学生输入却零卡片」的高频回合——这正是用户三轮裁决的「还是文字问答」的组成部分，V4 全部给出处置：

| # | 回合 | 现状证据 | V4 处置 |
|---|---|---|---|
| Z1 | selfex/误解映射答错后的文本追问 | main.py:2656-2676：`no_penalty` 分支 yield `probe_question` 文本（或「再想想：这一步成立的真正依据是什么？」）后 return，无卡 | 改经 `_probe_interaction_events` 下发**结构化误解辨析卡**（binary 形式，选项=对 `maps_to` 误解的反例辨析，干扰项同款误解映射）；文本 probe_question 转为卡的 prompt_lead（决策表 T3b） |
| Z2 | guiding 澄清分支 | main.py:2979-3018：`CLARIFICATION_FOLLOWUP` 流式文本后无卡收尾（3017 注释「澄清后不再补发选项」） | 澄清文本回答保留（对话语义），收尾追加 **socratic_nudge 按钮卡**（[回到这一步]→focus 未答交互卡 / [给我点提示]→既有 hint 通道），决策表 T3c |
| Z3 | off_topic 拉回 | main.py:3019-3046+：纯文本拉回（streak 文案轮换），无卡 | 同 Z2：文本+nudge 卡收尾（[好的，回到这一步] / [我想换道题]→既有 new_problem 通道），决策表 T3d |
| Z4 | 预算耗尽示范预告 | main.py:2953-2964（partial）/3445-3448（wrong）：`demo_issued` 置位 + 「我直接完整做一遍给你看，你看完说说为什么这么做」纯文本，无卡 | **REPLACE**：文本预告改「示范确认按钮卡」（socratic_confirm：[好，做给我看] / [我再试试]）——对齐既有两段式出口（3438-3458）：首耗尽→确认卡，学生确认后进示范交互链（L3 子交互形式），示范后仍未过→T10 exit_offer 卡。消灭无卡自动预告，也消除与 T10「绝不自动揭示」的表述冲突（见 §5.3 T-DEMO 行） |
| Z5 | detour 检验题澄清子环 | main.py:4812-4832：LLM 文本（「…请他给出检验题的答案」）后 return 无卡 | 澄清文本保留，收尾追加 nudge 卡（[继续作答]→聚焦检验交互），决策表 T3e |
| Z6 | **揭示后下一步首答（V4 一级路径 T10 的续接段）** | main.py:4942-4971：`_reveal_step_exit` 置 `current_step += 1` 后只流 `GUIDE_NEXT_STEP` 文本即结束，**无任何发卡调用**（对照正常入场发卡点 main.py:1362 `_enter_guiding_first_step→_issue_step_interaction` 与 main.py:3254 `_on_correct→_issue_step_interaction`）——学生只能从 ChatInput 打字作答 | **REPLACE（仅补发卡）**：续接段在文本后调用 `_issue_step_interaction`（走 choose_form 入场选型，与正常步入场同构）——揭示后的下一步首答是判定回合，必须发卡；B6 施工项 ⑬ |

**socratic_nudge / socratic_confirm 卡协议**：复用 binary 按钮卡视觉（同一 F1 组件族），`card_type` 独立、无对错判定（动作经 tutor_action 白名单透传：nudge_resume 聚焦未答交互卡 / nudge_hint / demo_confirm / demo_retry），不计轮次预算。A1 的可测口径由此统一为：**判定回合（首答/追问/阶梯/检验/probe/迁移/出口/揭示续接后的下一步首答——Z6 修复后归此类）结构化卡出现率 100%；对话回合（Z1-Z5）文本后收尾必带可点选卡——「无任何可交互卡片的回合=0」**。ChatInput 常驻保留（学生打字求助/跑题仍会触发 Z2/Z3 类回合），但每个此类回合不再以裸文本结束。

### 3.5 上行协议（v3 KEEP + 修改次数）

v3 上行（useChat.js:379-391：`tutor_interaction: {interaction_id, form, payload, spent_ms}` + `tutor_action:"interact"`）**零破坏**，V4 扩一个信封级字段：

```jsonc
"tutor_interaction": { "interaction_id": "...", "form": "binary", "payload": {...},
                        "spent_ms": 8200, "edit_count": 3 }   // V4 新增：子组件上报的修改/改选次数合计
```

子组件（BinaryJudge/SelfexPick 的改选、ClozeFill/ExprAssembler/ExprInput 的编辑操作、NumLineMark 的拖放次数）`emit('edit')`，SocraticInteractionCard.vue 汇总计入 `edit_count`。旧组件不 emit → edit_count 缺省 0，向后兼容。R5 数据飞轮以 `spent_ms`（已有）+ `edit_count`（新）为脆弱掌握判据。

---

## 4. form_catalog：V4 最终形式清单（R2）

### 4.1 总表（五类认知动作 × 16 种）

判定一律**结构化、不经 LLM 兜底**（判定异常才退 clarification 文本通道，ix_judge.py:538-549 网关纪律 KEEP）。「判定逻辑」列即验收契约。

| 形式 | 认知动作 | 来源 | spec（下发）→ payload（回传）→ 判定逻辑 | guess 率 p_g | 证据权重 |
|---|---|---|---|---|---|
| `annotate`（tokens/figure/lasso） | 标注 | v3 KEEP | 不变（区间 F1 / 区域召回，ix_judge.py:64-116） | 0.10 | 1.0 |
| `triage` | 选择 | v3 KEEP | 不变（truth 查表 + 目标栏/干扰卡定位，ix_judge.py:122-173） | 0.10 | 0.9 |
| `restate_check` | 选择 | v3 KEEP | 不变（flaw_index 查表，ix_judge.py:179-205） | 0.15 | 0.8 |
| `sequence` | 排序 | v3 KEEP | 不变（拓扑合法 + 最长正确前缀，ix_judge.py:239-299） | 0.05 | 0.9 |
| `route_commit` | 选择 | v3 KEEP | 不变（押注不判分，ix_judge.py:305-331） | —（不判分） | 0.5 |
| `assemble` | 构造 | v3 KEEP | 不变（归一化比对 + sympy 升级，ix_judge.py:337-386） | 0.05 | 1.0 |
| `cloze` | 构造 | v3 KEEP | 不变（空级比对，ix_judge.py:392-427） | 0.08 | 0.7 |
| `errorhunt` | 选择 | v3 KEEP | 不变（错行+错因双查表，ix_judge.py:433-485） | 0.10 | 1.0 |
| `selfex` | 选择 | v3 KEEP | 不变（正确项查表 + 误解映射，ix_judge.py:491-515） | 0.20 | 0.5 |
| `choice` | 选择 | v3 KEEP（四语境受限） | 不变（既有选项比对协议） | 0.20 | 0.5 |
| **`binary`** | **判断** | **V4 新增** | spec `{question, options:[{id,label,maps_to?}], _correct}` → payload `{choice}` → 查表：命中 `_correct`→correct+absorbed；命中 `maps_to` 项→wrong+该误解（hinge 干扰项）；否则 wrong+concept。支持二元/三元（正/负/为零） | **0.35**（二元天然猜中 0.5，打折校准） | 0.55 |
| **`numline`**（mode=sign/drag） | **标注** | **V4 新增** | mode=sign：spec `{axis:{min,max,points}, prompt, _segments:[{from,to,sign}]}` → payload `{segments:[{from,to,sign}]}` → 按 tick 粒度比对符号段集合：全中→correct；漏段/错段→partial（回传定位）。mode=drag：spec `{axis, targets:[{id,x,tol}]}` → payload `{drops:[{id,x}]}` → `\|x-t\|≤tol` 判定（驻点/零点定位估值） | 0.10 / 0.08 | 0.8 |
| **`figure_probe`** | **标注** | **V4 新增** | spec `{figure(现有 MathFigure plan JSON), mode:point\|glider, prompt, targets:[{id,x,y,tol}]}` → payload `{picked:[{x,y}]}` → 最近目标距离 ≤tol（glider 约束在曲线上滑动，点选不滑出图外） | 0.08 | 0.8 |
| **`figure_slider`** | 构造 | **V4 新增** | spec `{figure, sliders:[{id,min,max,step,value}], prompt, _answer:{id: {value, tol}}}` → payload `{values:{...}, trials:n}` → 数值容差判定；`trials` 试探次数入数据飞轮 | 0.05 | 0.6 |
| **`expr_input`** | 构造 | **V4 新增（last_resort 专用）** | spec `{prompt, keypad:[...], skeleton?, _answers:{expr}}` → payload `{latex}` → `normalize_for_compare` 全角/×÷−/^2 归一化→相等即对；不等→`mathcheck.exprs_equivalent` sympy 等价升级（复用 `_symbolic_upgrade` 通道 main.py:1904） | 0.05 | 1.0 |
| `free_text` | 构造 | v3 收窄 | 不变（`_judge` 九字段）；仅 §3.3 四语境 + last_resort 标签 | 0.10 | 1.0 |

### 4.2 认知动作映射表（决策表的形式选择内核，「写进 policy」的实体）

新常量表（routing.py，`choose_form` 与决策表共用；规则号进 reason 遥测）：

```python
# R-认知动作映射：判断→按钮组；选择→单/多选卡；排序→卡片拖拽；
# 标注→数轴/图上交互；构造→受限填空（COGNITIVE_ACTION_MAP）
COGNITIVE_ACTION_MAP = {
    "judge":    [FORM_BINARY, FORM_NUMLINE],          # 判断时刻必按钮/数轴——禁文本框（R-二元必二元）
    "select":   [FORM_SELFEX, FORM_TRIAGE, FORM_CHOICE, FORM_ERRORHUNT],
    "order":    [FORM_SEQUENCE],
    "annotate": [FORM_NUMLINE, FORM_FIGURE_PROBE, FORM_ANNOTATE],
    "construct":[FORM_CLOZE, FORM_ASSEMBLE, FORM_EXPR_INPUT],
}
# R-图象对象优先：问题含几何/图象对应物（极值/交点/区间）时顺序 figure_probe > numline > binary > cloze
# R-区间答案不让学生打字：解集/符号表一律 numline(mode=sign)
# R-构造输入最小化：先拆单空 cloze；完整表达式不可避免才 expr_input（按题裁剪 keypad）
# R-等价判分不比字符串：归一化 + CAS 等价同一判定服务（expr_input/assemble/cloze 共用 mathcheck）
```

**R-二元必二元的识别与落点**（何时判定「这是判断时刻」；含评审修正的三项归属声明）：

1. **特征 owner**：`traits.is_sign_judgment` 新特征，由 `_traits_of`（main.py:823-844）构建——步断言/reason 命中符号判断关键词（`单调|递增|递减|符号|正负|取正|取负|大于零|小于零|充要|充分|必要|奇偶`）；施工项在 B6（`_traits_of` 增列），B2 同步扩 choose_form 的 traits 契约注释。
2. **入场选型归属**：截图场景「x=-1 左边 f'(x) 取正还是取负」是 guiding 步**首答**——入场选型走 `_issue_step_interaction → choose_form`（main.py:1362-1367），不经过 §5.3 决策表（该表管应答反应轮）。两套协同的分工声明：**步骤入场/回归的形式由重写后的 `choose_form` 决定；应答之后（verdict 已知）的形式由 `route_turn` 决策表决定**；两条路径共享 COGNITIVE_ACTION_MAP 与同一套形式目录。
3. **规则插序（RC3 收敛修正，2026-10-27）**：choose_form 现有规则链中 R15（误概念剧本，interactions.py conflict 幕）与 R10/R9 会抢走符号判断步的形式分发（实测：主环符号判断步被 guiding×counter_example→errorhunt[R15] 抢走）——**R-judge（`move ∈ {elicit, probe_cause}` ∧ `is_sign_judgment` → binary；断言含区间语义→numline）最终插在 R15 之前**（误概念剧本让位：判断时刻必按钮/数轴优先；R15 对非符号判断步仍生效），同时保持先于 R10/R9；规则顺序单测锁定（test_sgv4_routing.TestRJudgeOrder）。施工项在 B6（`_traits_of` 增列），B2 同步扩 choose_form 的 traits 契约注释。

命中即进 COGNITIVE_ACTION_MAP["judge"]，**两条路径都禁止对判断时刻下发文本框**；R17 的 choice 禁令保留但对 binary 开例外：wrong 后允许 binary——「再判一次」正是低成本的 slip 检查。

### 4.3 判定器与物料构建（程序化，零 LLM 可单测）

- 判定器：新文件 `ix_judge_v4.py`（judge_binary/judge_numline/judge_figure_probe/judge_figure_slider/judge_expr_input，与 ix_judge 同构九字段 `_base` 产物，自含避免循环导入）；注册表合并：`interactions.JUDGE_FNS = dict(ix_judge.JUDGES, **ix_judge_v4.JUDGES_V4)`；判定网关 `ix_judge.judge` 改查合并表（`_on_interact` main.py:1801 调用点不变）。
- 物料构建：`ix_materials.py` 新增 `build_binary_spec / build_numline_spec / build_figure_probe_spec / build_figure_slider_spec / build_expr_input_spec`，沿 build_assemble_spec/build_cloze_spec（ix_materials.py:392-485）的**程序化样板**：从步断言提取式子/区间/图 plan（复用 `extract_math_expr`/`tokenize_expr`/`plan.steps[].figure`），正确项+干扰项+`_answers`，全部过 `_leak_check` 泄题检查。binary 干扰项带 `maps_to` 误解映射（hinge question：每个错误选项绑定一个前置误解，答错即定位该节点）。
- BKT 参数按形式校准：`FORM_BKT_GUESS`（上表 p_g 列）以 `BKTParams(p_g=...)` 传入 `bkt_update`（bkt.py:57 已支持 params 参数）；`FORM_EVIDENCE_WEIGHT`（main.py:4076-4088）扩 5 新形式列。

---

## 5. routing_engine：每回合 解析 → BKT 更新 → 规则路由（R3/R4/R5）

### 5.1 回合管线（挂点）

```
学生应答（interact 结构化 / attempt 文本）
 → ① 交互解析：ix_judge 网关判定（KEEP）→ 九字段 verdict dict + form_detail
     + 事件 enrich：{form, spent_ms, edit_count, hint_level(=scaffold_pos), interaction_id}
 → ② BKT 更新（routing.bkt_turn，纯函数）：
     routing_state["s{step}"].p_known ← bkt_update(p_known, correct,
         params=BKTParams(p_g=FORM_BKT_GUESS[form]), evidence_weight=档位w×FORM_EVIDENCE_WEIGHT[form])
     脆弱判定：correct ∧ (spent_ms > 2×FORM_BASE_MS[form] ∨ edit_count ≥ 2) → fragile=True
     （p_known 首值 = plan.tier_snapshot 的 mastery/bkt_p，开场已有；无记录 → 0.3 保守先验，与 policy.tier_of 同口径）
 → ③ 持久回写（record_step_outcome 扩列，KEEP 挂点 main.py:4090）：
     _update_mastery（内核见 §5.4）+ LearningEvent(payload 扩 spent_ms/edit_count/fragile/p_before/p_after/routing_reason)
 → ④ 规则路由（routing.route_turn，纯函数决策表 §5.3）→ RoutingDirective
     {action: advance|probe|teach|check|transfer|bridge|ladder_up|twin|exit_offer|recard|retry,
      form, ladder, reason_code, gap_kp?}
 → ⑤ 下发消费：_issue_step_interaction / _probe_interaction_events / detour 状态机按 directive 出卡
```

会话内 BKT 状态落 `plan.routing_state`（plan JSONB 新键，ensure_state 幂等初始化，零迁移）；**learner_snapshot 步间刷新**：不在每回合调用（5 源 SQL 过重），在三个时机刷新 tier——步切换、detour 终态、检验/迁移终态（复用 `_invalidate_profile_cache` G4a 已有纪律，main.py:4180）。

### 5.2 新模块 routing.py（与 policy.py 同层同纪律：纯函数、零 DB、零 LLM、可无 IO 单测）

```
app/skills/socratic_solver/routing.py
  RoutingInputs（dataclass）：verdict/form/p_known/stall_count/same_form_fail_streak/
    help_signal/help_count(消费既有 step.help_count 键)/bypass_detected/fragile/
    hypothesis_stuck/misconception/budget_used/ladder/detour_available/traits/kb_available/
    demo_issued/demo_deferrals(示范拒绝次数，step 状态键)
  bkt_turn(state, event) → (p_new, fragile_flag)     # §5.1②
  route_turn(inputs) → RoutingDirective              # §5.3 决策表
  COGNITIVE_ACTION_MAP / REPRESENTATION_CYCLE / FORM_BASE_MS / FORM_BKT_GUESS
```

main.py 只做 IO：读写 `plan.routing_state`、查 kp_graph/ kb、发卡。决策表规则号（rt_*）进 `meta.socratic.routing_reason` 与 LearningEvent payload——「形式与路由是策略决策」的验收面（沿 V3 §4.3 交互遥测同款纪律）。

### 5.3 完整决策表（每回合顺序匹配，首条命中即出）

> **口径前提**：无效轮计数 `stall_count`（V4 新键，`step.stall_count`）= 连续未推进轮——`verdict ∈ {wrong, partial}` 或跳过均 +1，`correct` 清零。现网 `wrong_count` 只在 verdict=="wrong" 时递增（policy.py:346-347，frustration_gate_hit 内），partial 恒不计——「引导 2 次无效即停」若挂在它上面，连续 partial（方向对一半但未推进）的学生永远进不了溯源。故路由阈值一律用 `stall_count`；`wrong_count` 保留既有语义（frustration_gate/回放卡消费），GAP_WRONG_COUNT 3→2 仅作受挫门控口径。

| # | 触发条件 | 动作 | 形式 | reason |
|---|---|---|---|---|
| T0 | interact 防伪失败 | 文本判答兜底（KEEP main.py:1788-1795），遥测补记 reason_code | free_text（rt_anti_fake，§3.3） | fallback_anti_fake |
| T0b | `bypass_detected`（help_count≥2 ∧ correct_count==0，或连续 2 轮 not_absorbed）∧ ¬exit_offer | **bypass 出口优先于一切诊断/补课**（KEEP main.py:2762-2774「求助 ≥2 次时出口优先于再次诊断」）——本行先于 T4，消除与 T4 的抢点冲突 | exit 确认按钮卡（§3.4b Z4 同款协议） | rt_bypass_exit |
| T1 | correct ∧ p_known≥0.95 ∧ ¬fragile | **退出该节点补救练习**，推进下一步/回归 | 下一步按认知动作表 | rt_mastered_exit |
| T2 | correct ∧ fragile | 正常推进 + 脆弱标记回流（画像 weak 因子 + FSRS 复现提频 §5.6） + tier 不升档 | R18 selfex 快检（KEEP） | rt_fragile_pass |
| T3 | correct（普通） | R18 答对必追问自我解释（KEEP interactions.py:226-232）→ 下一步 | selfex | rt_confirm |
| T3b | selfex/误解映射答错（`no_penalty`，main.py:2656-2676 现为文本收尾） | **Z1 REPLACE**：结构化误解辨析卡（反例辨析，干扰项=同款误解映射），文本 probe_question 转卡的 prompt_lead | binary / triage | rt_misconception_recheck |
| T3c | clarification（guiding） | 文本回应保留（G2 假设轮转 KEEP main.py:2982）+ 收尾 nudge 卡（Z2） | socratic_nudge | rt_clarify_nudge |
| T3d | off_topic | 文本拉回保留（streak 轮换 KEEP）+ 收尾 nudge 卡（Z3） | socratic_nudge | rt_offtopic_nudge |
| T3e | clarification（detour 检验子环） | 文本回应保留（main.py:4812-4832）+ 收尾 nudge 卡聚焦检验交互（Z5）。注：detour 分流在 _on_attempt 之前（main.py:2612-2619），本行在 detour 判答函数内独立生效 | socratic_nudge | rt_detour_clarify_nudge |
| T4 | wrong/partial ∧ help 强信号 ∧ ¬T0b | **先探测不放水**：help_count==1（step.help_count 既有键）→ probe；help_count≥2 且未命中 bypass（即 correct_count>0，有真实进展）→ 直接 teach | probe→binary；teach→讲解卡 | rt_help_detour |
| T5 | wrong/partial ∧ **stall_count==1（首错，无条件命中——本行保证首错永不落 T18）** | **必引导，禁止 0 引导就讲解**：slip 疑似（misconception∈{calculation} 或前步已对）→ 同形式重试 + L1 高亮线索；概念性（concept/reading 等）→ **换认知动作形式**追问 + L1（不回溯不讲解） | 按 COGNITIVE_ACTION_MAP 换档 | rt_first_fail_guide |
| T6 | wrong/partial ∧ **stall_count≥2** ∧ 本步未做 detour ∧ detour 预算可用（G9 KEEP） | **KG 溯源微补救**：`locate_gap(prefer_kp=judge.hypothesis_kp)` → 根因=最弱前置 → probe | probe→binary/numline | rt_gap_detour |
| T7 | stall_count≥2 ∧ detour 不可用（零邻接/blocked/预算尽）∧ locate_gap 全链达标 | **换表征重练**（结构性不会先换形式不回溯）：判断→排序→标注 轮换 | REPRESENTATION_CYCLE | rt_recard |
| T8 | 同形式连败≥2 ∧ ladder<3 | **阶梯升级一级**（§5.5） | L2 概念卡 / L3 拆步 | rt_ladder_up |
| T9 | ladder≥3 ∧ 同形式连败≥2 | **L4 换数孪生题**（交互式走完整流程） | cloze→binary→assemble 链 | rt_twin |
| T-DEMO | 预算耗尽 ∧ ¬demo_issued ∧ **demo_deferrals==0**（**Z4 REPLACE**：替代 main.py:2953-2964/3445-3448 的无卡文本预告） | **示范确认按钮卡**（[好，做给我看] / [我再试试]，学生确认制）；确认后进 L3 示范交互链；**选「我再试试」→ demo_deferrals=1 允许再试 1 轮（有限拒绝，防确认卡上无限循环——评审修正：不设限则 demo_retry 后 demo_issued 仍未置位、顺序匹配回到本行，T10 在拒绝分支不可达）** | socratic_confirm | rt_demo_confirm |
| T-DEMO2 | 预算耗尽 ∧ ¬demo_issued ∧ **demo_deferrals≥1**（拒绝示范后再耗尽） | 强制出口确认卡（拒绝示范的权利用尽，转入口确认） | exit 确认按钮卡 | rt_demo_declined_exit |
| T10 | 已示范（demo_issued）∧ 仍未过 ∨ 预算再耗尽 | **出口确认按钮卡**（学生确认制，绝不自动揭示；对齐既有两段式 main.py:3438-3458 的第二段） | exit 确认按钮卡 | rt_exit_offer |
| T11 | probe 通过（根因证伪） | 回原步继续引导（档位 +1 收窄） | 按认知动作表 | rt_probe_pass |
| T12 | probe 失败（根因证实） | **teach：教材溯源讲解卡**（§6） | 讲解卡（无作答，continue 收尾） | rt_teach |
| T13 | teach 完成（学生点继续） | **强制结构化检验**（§7，不得跳过） | 检验形式 §7.2 | rt_check |
| T14 | 检验通过 | **transfer：平行迁移题**（同构不同数） | 按认知动作表 | rt_transfer |
| T15 | 检验失败（check_rounds==1） | **换形式再讲**：检验形式轮换 + 关键段重讲（不换 kp 不放水） | FEEDBACK_CYCLE：cloze→binary→numline→assemble | rt_check_retry |
| T16 | 检验失败（check_rounds≥2） | 阶梯升级（L2/L3 再讲）；attempt_no≥DETOUR_MAX_DEPTH → failed（KEEP main.py:4741 语义） | — | rt_check_fail |
| T17 | 迁移通过 | **bridge 回原步断步继续**（非整题重做，KEEP scaffold 保持） | 下一步按认知动作表 | rt_bridge |
| T18 | 以上无可下发形式（traits 缺失/物料链全败） | expr_input，**必带 last_resort 理由 + keypad**；expr_input 也失败才落 free_text（§3.3 表） | expr_input | rt_last_resort |

**步骤入场行（T-ENTRY，非 verdict 反应）**：新步首答/回归的选型**不在本表**——由重写后 `choose_form` 决定（分工声明见 §4.2 第 2 条）：R-judge（is_sign_judgment→binary/numline，插在 R15/R9/R10 之前——RC3 修正见 §4.2）与既有 R1-R21 规则链承接入场；本表承接每轮应答之后的反应。probe/teach/check/transfer 五段（T11-T17）运行在 detour 分流内（main.py:2612-2619 优先级 KEEP）。

**预算线次序（RC2 收敛修正，2026-10-27）**：T-DEMO/T-DEMO2/T10 的实现在 T5-T9 **之后**消费（本表原序即如此：T5→T6→T7→T8→T9→T-DEMO→T-DEMO2→T10）——回合预算（round_budget）与 detour 名额（G9）是两个独立预算，stall≥2 触发的 T6/T7 补救路由**不得被回合预算线短路**（故障形态：budget_used 检查插在 T5 与 T6 之间，stall_count 累积到 12 仍每轮返回 rt_demo_confirm，KG 溯源不可达）。预算耗尽对补救线之外的回合（T8/T9 未命中/未知 verdict 安全网）仍必有 demo/exit 确认归宿。

**「恰到好处」平衡规则（裁决 8）写死在决策表里**：

- **引导 2 次无效即停**：T6 阈值 `stall_count≥2`（无效轮计数，wrong/partial/skipped 均计——修正现网 partial 不计数的口径缺陷，见本节口径前提）——连续 2 轮无推进不再文字追问，进入「探测→教材讲解」；
- **禁止 0 引导就讲解**：被动失败路径首错必命中 T5（无条件行，保证首错永不直接讲解或落裸输入兜底）；仅学生主动求助（T4）可跳过等待——且第 1 次求助仍先 probe（30 秒结构化探测），help_count≥2 时优先命中 T0b bypass 出口（出口先于再次诊断，G6 语义），未命中 bypass（有真实进展）才直接 teach（防 hint-hunting 滥用）；
- **禁止无限追问**：T5→T6→T8→T9→T-DEMO→T10 构成有限阶梯，终点是「教材内容讲解 + 检验」或「学生确认的示范/揭示」，不存在第三次同类文字追问（R-提示阶梯有终点）；
- **讲完必检验**：T12→T13 无旁路（teach 卡只有「继续」按钮通向检验卡）；检验未通过不得 bridge（T15/T16 与 T17 互斥）；
- **出口不与补课抢点**：求助触发的诊断（T4）与 bypass 出口（T0b）在同一触发点按「出口优先」排序，实施者无二选一空间。

### 5.4 BKT 真内核接线（R3/R5 学情底座）

1. **持久层**（bkt.py docstring 预留点落地）：`_update_mastery`（student_router.py:2871-2937）内部——`should_use_bkt(practice_count)` 达标（≥20 题，bkt.py:23）时内核从 BKT-lite 换为 `bkt_update(p, correct, params, evidence_weight=weight)`；未达标保持 BKT-lite（中位数 2 题的现实不回退）。`policy.tier_of`（policy.py:631-660）已在读 `bkt_p`（learning_profile.py:457-461 块式重建）——**换内核后零上游改动**。
2. **会话层**：`routing_state["s{n}"].p_known` 每回合在线两步更新（条件后验→学习转移，bkt_update 已合并实现），p_g 按形式校准（§4.3）；`p_known≥0.95` 即 T1 退出补救练习判据（Corbett & Anderson 1995 同口径）。
3. **BKT+ 行为特征**（反应时/尝试次数并入似然的简化版）：慢答-对不改变 BKT 数值，只追加 fragile 标记（学习增益打折的观测近似）——全量 BKT+ 似然建模不做（无拟合数据，防止噪声参数；如实声明为简化）。

### 5.5 提示阶梯 L1-L4 与形式绑定（R4）

阶梯**与五档脚手架对齐**（R6 KEEP adjust_scaffold/band_shift 权变状态机，不造第二套升降逻辑）：

| L 级 | 档位 | 内容 | 形式绑定 | 现状改造 |
|---|---|---|---|---|
| L1 高亮线索 | 档1（focused_scaffold） | 窄追问 + 高亮线索文本，**不改交互形式** | 当前形式不变，线索经信封 `hints` 字段随卡下发（不再单独发 socratic_hint 文本卡） | socratic_hint 卡保留兼容；新链路走 hints 字段 |
| L2 概念卡 | 档2（completion） | **概念卡=教材溯源讲解**（§6 同链路：kb_retrieve+出处；配 MathFigure 可视化小工具）+ 原 completion 交互 | 概念卡（continue 按钮）+ cloze completion | 档2 从纯 completion 扩为先卡后练；内容接 kb（原 R12 worked_example 语币保留为 L2 无 kb 内容时的降级）。**交付物**：新 `card_type: "socratic_concept_card"`（后端 `_issue_concept_card`，B6；前端 `SocraticConceptCard.vue`，F7b——复用 SocraticDetourCard 骨架：讲解区+citations 徽标+continue 按钮，无检验题无 resume/skip；与 detour 卡区分：concept 无检验段，teach 段复用 detour 卡不新造） |
| L3 当前步拆解 | 档3（worked_example） | 示例展示（教材溯源）+ **当前步拆 2-3 个结构化子交互**（做选择而非写答案：binary→cloze→numline 子步链，程序化 build_step_substeps 从断言提取中间量） | 子交互全部低输入形式 | R12「示例+cloze 模仿」扩为显式子步链（choose_form move=probe_cause 机制 KEEP） |
| L4 换数孪生 | 档3→预算耗尽前的自动轮（ladder_level=4 标记，不占新档位） | **同构不同数孪生题**，学生交互式走完整 cloze→binary→assemble 流程后回归原步 | 全程结构化 | 复用 detour 换数生成管线（LLM+泄题检查）；档4 give_step 保留为预算耗尽出口（T10 按钮化） |

升级触发：同形式连败≥2 自动升一级（T8/T9）；主动求助可跳级（T4）；同一级不重复下发相同提示内容（提示内容带轮换序号）。渐隐：L2/L3 示例先完整后挖空（completion 挖空即 L3 的既有原型，Renkl fading）。

### 5.6 数据飞轮（R5）

- **采集**：`spent_ms`（已有，useChat.js:388）+ `edit_count`（新增 §3.5）+ `trials`（figure_slider 试探次数）随 tutor_interaction 上行；后端随 LearningEvent payload 落库（§5.1③）。
- **脆弱掌握判定**：`correct ∧ (spent_ms > 2×FORM_BASE_MS[form] ∨ edit_count≥2)` → `routing_state.fragile=True` + LearningEvent payload.fragile=true。FORM_BASE_MS 初值表（binary 8s / choice 10s / cloze 20s / numline 25s / assemble 25s / figure_* 30s / expr_input 40s / free_text 45s）——**行业基准常数，声明需后续数据校准，非学术标准**。
- **回流画像**：`learner_snapshot` 增第 6 源 `fragile_hit`（近 7 天该 kp fragile LearningEvent 存在）→ `policy.tier_of` 消费：fragile_hit 时 tier 封顶不升（防「慢而对」被当熟练撤架）→ 画像 weak 因子 → smart_quiz/复习推荐复现频率提高（既有 weak_top3 消费链，learning_profile.py:485-490 同管道）。
- **FSRS 复现提频**：该 kp 存在关联错题记录时 `_upsert_error_record` 既有排期收紧（estimate_stability 降 stability → days_until 变短，fsrs.py:28-47 现成函数）；无错题记录时仅画像因子生效（**如实声明**：无错题的 kp 无 FSRS 载体，不做新表）。
- **可见性**：回放卡（reflecting）新增「脆弱点」行（fragile kp 列表）+ 顺手修 §1.10 的 review_schedule dict 兼容断点。

---

## 6. content_sourcing：教材溯源内容供给链（R6→R7）

### 6.1 原则（裁决 6）

KG 回溯定位薄弱前置后，**讲解内容必须来自学生端可达的真实内容源**（kb/RAG/教材切片，优先与 kp_graph 节点关联的内容），LLM 只围绕检索到的真实内容组织讲解，不凭空编造知识；卡片展示出处；拿不到真实内容时显式降级标注，绝不静默编造。

### 6.2 链路（全部 ADAPT 现有能力，禁平行内核）

```
gap_kp（locate_gap 根因）
 → ① 检索：kp_content.get_kp_teaching_content(db, kp_codes=[gap_kp], query=kp_name+前置链名)
     ── 服务内直调 RAGPipeline.retrieve（kernel/rag.py get_rag_pipeline；kb_router.py:410/422 同款调用，
        同一管线非第二套）；kp_codes 过滤参数现成（kb_router.py:391/426），chunk 自带 kp_ids/doc_title/chunk_id
 → ② 门槛：top1_score ≥ 0.35（kb_router.py:449 同口径 gate）∧ scope=student（端隔离）
 → ③ 组织：DETOUR_MATERIAL_GROUNDED prompt——注入检索 chunks（带 [出处n] 标号），
     LLM 硬约束：讲解仅基于给定内容组织、输出 citations_used:[n]、不得引入给定内容之外的新知识声明；
     check_question 仍要求同构检验题（既有 JSON 契约扩 citations_used 字段）
 → ④ 泄题红线 KEEP：worked_example/check_question 过 find_leak（main.py:4490-4500 程序保证不变）
 → ⑤ 缓存：KpResource.payload 扩 {"citations":[...], "degraded":bool} 键；source 扩枚举：
     "kb"（有真实出处）/ "llm_fallback"（降级）/ "llm"（存量，保留）——无 schema 迁移
 → ⑥ 下发：detour 讲解卡带 citations（doc_title/chunk_id/kp_codes/quote），
     前端渲染「来源：《doc_title》」出处徽标（点击可看 quote 原文）
```

**L2 概念卡同源**（§5.5）：同一 `kp_content` 服务供货，概念卡=MATHia 式 JIT 讲解的第二消费方——一处检索、两处消费。

### 6.3 降级策略（显式，逐级）

| 场景 | 行为 | 用户可见 |
|---|---|---|
| 检索 0 命中 / gate 不达 | 走既有 LLM 生成 + 缓存 `source="llm_fallback"`、`degraded=true` | 卡顶琥珀色标签「⚠ 未关联到教材原文，本讲解由 AI 生成，仅供参考」 |
| 零邻接（编码未对齐） | locate_gap 已 ERROR 告警（kp_graph.py:139-148），detour 不启动 → 强制档位兜底 + 教材讲解兜底（对当前 kp 自身检索，而非前置） | 「本次未找到可回溯的前置内容，直接把这步讲给你」 |
| kb 服务异常 | fail-open：跳过 citations 字段直接 LLM 生成（现有超时/失败路径 main.py:4630-4632），日志 `kp_content_failed` | 同降级标签 |
| 语料基线漂移（开发库 30→4 docs） | **环境数据操作，留给用户**（第三轮收尾基线②；数据来源为上游工作流材料，非本轮实测，见 §12.1）：语料重导入（30 docs/3506 chunks）是内容供给有效性的前提；降级路径保证语料不足时链路不阻塞 | 降级标签如实可见 |

**不做**：不直连教师平台 textbook_v2（embedding 域隔离 768/1024，AGENTS §14.11）；D:\知识库\AC切片 本机不可见（目录空/不可见，断裂审计已如实记录）——学生端内容以通用 API kb 索引（scope=student）为唯一事实源，教师侧切片经既有导入管线进入 kb 后天然可达。

---

## 7. check_loop：学后检验闭环（R8）

### 7.1 状态机（detour 状态机 ADAPT 扩段）

```
plan.detours[i].stage: probing → teaching → checking → transferring → (bridge|failed|skipped)
status: probing/active/passed/failed/skipped（status 枚举不变，stage 为 V4 新键）
新增键：check_rounds（检验内失败轮次）、probe_verdict、transfer_done、form_used_cycle[]
```

五段与决策表对应：probe(T4/T6→T11/T12) → teach(T12) → check(T13/T15/T16) → transfer(T14→T17) → bridge 回原步**断步继续**（current_step 不动、scaffold 保持——沿现有「原题进度冻结」纪律 main.py:4644-4647）。同一步内五段合计占一次 G9 detour 启动名额（单会话 ≤2 保留，policy.py:420）。

**probe 段物料与泄题（评审补充，T6/T4 的探测题来源）**：probe 发生在 teach 之前（kb 检索尚未发生），题不能来自 kb，且 gap KP 不在原题 plan 内、无可程序化提取的断言——故 probe 题由 **LLM 单题生成**（`build_probe_spec`，B5：输入 gap_kp 名称+命中的误解/掌握度描述，输出一道 ~30 秒可答的判断/快筛题 + 2-3 选项含 `maps_to`，包装为 binary spec；prompt 见 B11）。**泄题红线覆盖 probe**：`_detour_material_leak`（main.py:4491-4499）现只查 worked_example/check_question 两字段，V4 扩列 `probe_question`——probe 题干对原题 plan 过 find_leak，命中即弃用（fail-open：生成失败或泄题 → **跳过 probe 直接 teach**，probe 是证实根因的手段不是闸门，不得因 probe 阻塞补课）。probe 判答走 binary 查表判定器，不落原步 recent_attempts（检验隔离纪律同款）。

### 7.2 检验交互的形式选择（不放水的机制面）

- **形式**：按认知动作表（§4.2）由检验内容定——因式分解/求值→cloze（程序化挖空，main.py:4433-4460 现有样板 KEEP）；符号/单调判断→binary/numline；求解→assemble；几何→figure_probe。**删除 tier>TIER_EMERGING→free_text 直返**（main.py:4431-4432 REPLACE，唯一 replace 理由：R1 违例）。SocraticDetourCard 前端 check_interaction 现仅认 cloze/assemble（SocraticDetourCard.vue:102-105），V4 扩全形式集合（复用 SocraticInteractionCard 分发壳渲染）。
- **干扰项映射误解**（hinge question）：binary/selfex 每个错误选项 `maps_to` 一个前置误解——答错即定位到具体节点（probe 同款机制，检验本身即诊断）。
- **通过判定**：结构化判定器 correct（不经 LLM）；两道判据分离——**检验题答对 = 进入 transfer 的门票**（即时事件）；**p_known≥0.95 = 退出该 kp 补救练习的出口判据**（T1，BKT 口径）。
- **未通过**：check_rounds==1 → T15 换形式再讲（FEEDBACK_CYCLE cloze→binary→numline→assemble 轮换 + 关键段重讲，替代现行「只换数字」DETOUR_RETRY_NOTE）；check_rounds≥2 → T16 阶梯升级（L2 概念卡/L3 拆步再讲）；attempt_no≥2 → detour failed（KEEP main.py:4741-4759：blocked 集合 + 强制档3 + 教材讲解兜底）。
- **结果回流**：检验**失败也写学情**（现状仅 correct 写 main.py:4701-4711，V4 补 wrong/partial 分支 `record_step_outcome(correct_override=False, weight_override=0.3)` + LearningEvent）；transfer 题结果同口径回流（weight=0.5）；BKT/画像即时更新，掌握可掉级（p_known 下降 → tier 下次刷新自然降档，Khan mastery 可掉级同构）。**权重口径声明**：检验/迁移语境统一 0.3（与既有 detour 通过 `weight_override=0.3` 对称，main.py:4710——合成步低 stakes，答对答错同权重，靠 correct 布尔而非 weight 区分方向）；主环 wrong=1.0 口径（main.py:4100-4110 docstring「错误也是证据」）**不变**——它是原题步的口径，两语境由 `correct_override/weight_override` 显式参数区分，`record_step_outcome` docstring 同步补注（B6）。
- **防「看完即会」**：teach 卡唯一按钮是「继续」→ 直达检验卡（无跳过按钮；「跳过补课」仅 probe 前的 detour 卡保留，KEEP 学生主权）。

### 7.3 平行迁移题（T14/T17，新增段）

`ix_materials.build_transfer_check_spec`：以 check_question 为模板**同构不同数**（程序化换数优先：extract_math_expr 提取参数→值域内重采样→重算答案；结构复杂时 LLM 生成 + 既有泄题检查管线兜底）。迁移通过 → T17 bridge；迁移失败 → 记录 partial 证据回 BKT，直接 bridge（迁移题是巩固不是第二道门——避免双门卡死；如实声明该取舍）。

**迁移物料构建失败路径（RC4/A7 收敛修正，2026-10-27）**：LLM 迁移物料构建失败或 cloze 包装失败时，**不再静默 fail-open 直接 bridge**（原实现 bridge 事件前无任何 transfer 段交互/声明事件）——改为：① `detour.transfer_skipped=true` + `meta.routing_reason=rt_transfer_skipped`（显式 transfer_skipped 事件，LearningEvent/遥测可回放）；② 「迁移跳过」确认卡（`socratic_confirm`，kind=transfer_skip，按钮 [好，回原题继续]→既有 resume 动作，policy.TRANSFER_SKIP_BUTTONS）随 bridge 前下发（bridge 结果卡之前必有 transfer 段显式声明）；③ detour 终态仍为 passed（检验已通过，迁移是巩固不是第二道门）。A7 的可测口径更新为：**bridge 事件前存在 transfer 段显式声明卡（迁移题卡或迁移跳过卡二选一）**。

**T9/L4 换数孪生题（RC4/A8 收敛修正，2026-10-27）**：rt_twin 不再复用完整 detour 状态机（LLM 补课→检验→迁移全链），落地为**确定性程序化换数孪生题**（`ix_materials.build_twin_check_spec`，零 LLM）：以本步最近 detour 的检验题为源（已下发给学生的公开物料，无泄题面），对「函数定义式 f(x)=… + 求值点 f(a)」形态做**代入求值型换数**——采样点 t 由 md5(seed) 确定性选出（避开原题全部数字），函数式经受限 LaTeX→Python 转换后 sympy 沙箱程序化重算答案（同构=同一函数式/同一方法，不同数=t 与重算答案均 ≠ 原值，确定性=零 LLM）。题干过 find_leak 泄题检查（main 层 _detour_material_leak 双保险），以 cloze 卡下发（plan.twin 记录、interaction kind=twin，_on_interact 分流 _on_twin_attempt 隔离判答），通过 → 回归原步重发交互卡；失败 → 换采样点重试 1 轮（≤2），仍失败 → nudge 卡回原步（孪生是巩固不是第二道门）。不可换数形态（无函数定义式/多变量/沙箱求值失败）→ 诚实降级文本 + nudge 卡收尾（绝不静默冒充换数）。集成测试 test_sgv4_check_loop.TestTransferSkippedAndTwin（下发→交互→回归 + 「与原题不同数」断言）。

### 7.4 kp_code 归一（RC1 收敛修正，2026-10-27）

KC 标注的 LLM 自由命名（如「导数符号与函数单调性的关系」「平均变化率」「瞬时变化率与极限」「导数的乘法法则」）与 DB KP 名称（DR-01「导数的概念与运算」等）子串永不互含 → `steps[].kp_code` 全空 → `_try_start_detour` 对空 kp_code 静默 return → detour/教材讲解链全不可达——KG 路由全链在真实环境失效的总根源。双侧修：**(a) 规划/KC 提示词附 DB KP 候选表**（`_kp_candidates_block`：全量「名称 编码」行集注入 KC_TAG_USER，LLM 优先从候选中选名称而非自由命名；查询失败 fail-open 空表）；**(b) `_resolve_kp_code` 解析链扩为六层**（精确 code → 精确 name/aliases（含归一相等）→ 原名双向 contains（≥2 字护栏，取编码最小）→ 归一（同义短语「瞬时变化率/平均变化率/变化率/导函数/求导→导数」+ 去停用词）双向 contains → 字符 bigram 重叠评分 ≥0.34 兜底），全部未命中 → `student_router.kp_code_unresolved` warning 日志（不再静默）。`_try_start_detour` 空 kp_code 分支同步修：先记 warning + 按 kp_name 走归一兜底（无 KG 依赖），仍失败才放弃（调用方降级路径带卡）。

---

## 8. backend_tasks：文件级施工清单（services/api）

| # | 文件 | 决策 | 内容 |
|---|---|---|---|
| B1 | `app/skills/socratic_solver/routing.py` | **新增** | 路由引擎纯函数层：RoutingInputs/bkt_turn/route_turn 决策表（T0-T18）/COGNITIVE_ACTION_MAP/REPRESENTATION_CYCLE/FORM_BASE_MS/FORM_BKT_GUESS/routing_state 读写 helper |
| B2 | `app/skills/socratic_solver/interactions.py` | ADAPT | 新形式枚举（FORM_BINARY/NUMLINE/FIGURE_PROBE/FIGURE_SLIDER/EXPR_INPUT）；LEGAL_FORMS_BY_STAGE 各 stage 扩列（guiding 主循环加 binary/numline/figure_probe/expr_input；detour 加 binary/numline；transfer 加 binary）；**新增规则 R-judge（`move∈{elicit,probe_cause}` ∧ `is_sign_judgment`→binary/numline，插在 R10 之前 interactions.py:249——规则顺序单测锁定，防 R9/R10 截胡符号判断步）**；R17 对 binary 开例外（interactions.py:161）；R21 重写为 COGNITIVE_ACTION_MAP 决策 + free_text 仅 §3.3 四语境；D5 输入契约补 stall_count/latency_ms（interactions.py:141-142 声明落实现）；JUDGE_FNS 合并 v4 注册表 |
| B3 | `app/skills/socratic_solver/ix_judge_v4.py` | **新增** | 5 个新判定器（binary/numline/figure_probe/figure_slider/expr_input），九字段同构、确定性、异常退 clarification |
| B4 | `app/skills/socratic_solver/ix_judge.py` | ADAPT | `judge` 网关改查合并注册表（JUDGES ∪ JUDGES_V4，import 放函数内避免环） |
| B5 | `app/skills/socratic_solver/ix_materials.py` | ADAPT | build_binary_spec（含 maps_to 误解映射干扰项）/build_numline_spec（sign/drag 双模）/build_figure_probe_spec（消费 plan.steps[].figure 现有 jsxgraph plan）/build_figure_slider_spec/build_expr_input_spec/build_step_substeps（L3 拆步）/build_transfer_check_spec（§7.3 换数）/**build_probe_spec（LLM 单题生成+binary 查表包装，§7.1 probe 物料——输入 gap_kp+误解描述，输出含 maps_to 选项；生成失败/泄题 fail-open 跳过 probe 直接 teach）**；replay 数据扩 fragile 行 |
| B6 | `app/skills/socratic_solver/main.py` | ADAPT | ①三处 free_text 直返 REPLACE（§3.4 表）+ **六类零卡回合处置（§3.4b Z1-Z6：selfex 答错→T3b 结构化辨析卡；澄清/off_topic/detour 澄清→nudge 卡收尾；预算耗尽文本预告→socratic_confirm 确认卡；揭示续接段 main.py:4942-4971 补调 `_issue_step_interaction`——Z6，与正常入场 main.py:1362/3254 同构）**；②`_last_perf_of` 补 stall_count/latency_ms/fragile；**`_traits_of` 增 `is_sign_judgment` 特征（main.py:823-844）**；③`_on_interact`/`_on_attempt` 判定后挂 bkt_turn+route_turn（§5.1）；④record_step_outcome 扩 payload 键 + 检验/迁移失败分支也写学情 + **docstring 补两语境权重口径注（检验合成步 0.3 / 主环 wrong 1.0）**；⑤`_detour_check_interaction` 删 tier 直返 + 形式走决策表；⑥`_try_start_detour` 前插 probe 段、detour dict 扩 stage/check_rounds、**`_detour_material_leak` 检查字段扩 probe_question**；⑦`_on_detour_attempt` 接 T14-T17（transfer 轮 + 换形式循环）；⑧`_open_detour` 卡扩 citations/degraded + **新增 `_issue_concept_card`（L2 概念卡 socratic_concept_card）**；⑨EXIT_OFFER 改按钮卡（socratic_exit_offer）；⑩「我没思路」tutor_action="help" 强信号等价接线；⑪learner_snapshot 步间刷新三时机；⑫**stall_count/demo_deferrals 维护（stall：wrong/partial/skipped +1，correct 清零；deferrals：demo_retry +1）**；⑬**`_reveal_step_exit` 续接段补发下一步入场交互卡（Z6）** |
| B7 | `app/gateway/student_router.py` | ADAPT | `_update_mastery` 内核切换：should_use_bkt 达标 → `bkt_update`（bkt.py docstring 预留点）；未达标 BKT-lite 不动 |
| B8 | `app/services/kp_content.py` | **新增** | get_kp_teaching_content：RAGPipeline.retrieve(kp_codes, scope=student) + top1_score gate + citations 归一；fail-open 降级声明 |
| B9 | `app/services/learning_profile.py` | ADAPT | learner_snapshot 增第 6 源 fragile_hit（近 7 天 fragile LearningEvent，fail-open） |
| B10 | `app/skills/socratic_solver/policy.py` | ADAPT | ensure_state 增 routing_state/detours[].stage/check_rounds/**step.stall_count（无效轮计数）/step.demo_deferrals（示范拒绝计数）**幂等键；frustration_gate GAP_WRONG_COUNT 3→2（wrong 口径保留，路由阈值用 stall_count 见 §5.3 口径前提）；EXIT_OFFER/示范确认卡常量；HELP_ACTION 常量；tier_of 消费 fragile_hit 封顶 |
| B11 | `app/skills/socratic_solver/prompts.py` | ADAPT | DETOUR_MATERIAL_GROUNDED（注入教材内容+citations_used 契约+「仅基于给定内容」硬约束）；L2 概念卡 prompt；**PROBE_MATERIAL prompt（probe 探测题唯一生成路径——gap KP 无断言可程序化提取，故 LLM 单题生成 + build_probe_spec 包装 + find_leak 硬拦，见 §7.1；失败/泄题 fail-open 跳 probe 直接 teach）**；last_resort 理由文案表；WRONG_FEEDBACK probe_hint 补「判断类问题由路由下发按钮组，文案改写为选择题干」 |
| B12 | `tests/test_sgv4_routing.py` | **新增** | 决策表全规则逐条断言：T0b bypass 出口优先于 T4（求助 ≥2 抢点协调）；T5 首错无条件命中（概念性首错必引导、永不落 T18——评审缺口回归项）；T6 stall_count≥2 触发溯源（**partial 也计无效轮**：wrong→partial→partial 两轮即触发）；根因=最弱前置；T4 首次求助先 probe、help_count≥2 未命中 bypass 才 teach；**T-DEMO 确认卡 + demo_retry 限 1 次（拒绝后再耗尽→T-DEMO2 强制出口卡，确认卡无无限循环——评审修正回归项）**；T10 出口按钮化；T3b/T3c/T3d/T3e 零卡回合收尾卡；bkt_turn 数值断言（p_g 按形式校准/fragile 判定/0.95 出口）；R-judge 规则顺序（先于 R9/R10） |
| B13 | `tests/test_sgv4_forms.py` | **新增** | 5 新判定器九字段同构 + spec 构建程序化 + 泄题检查过门 + normalize/sympy 等价链 + LEGAL_FORMS/R17 例外/R21 决策单测 |
| B14 | `tests/test_sgv4_content.py` | **新增** | grounded 生成链（检索→prompt 注入→citations_used→缓存 source=kb）；降级三场景（0 命中/零邻接/服务异常）→ degraded 标签 + source=llm_fallback；**不得静默编造**断言。**前置基线（评审补充）**：施工首日运行 kb_retrieve 抽样实测（按种子 kp_codes 抽样），实测结果落盘 `docs/design/student-guided-solving-v4/evidence/kb-coverage.md`——未落盘前内容链集成测试显式 skip 并注明理由（kb 覆盖率未实测，防假绿） |
| B15 | `tests/test_sgv4_check_loop.py` | **新增** | 五段状态机（probe→teach→check→transfer→bridge）；检验未通过不放行（无 bridge 事件）；换形式轮换序列；迁移通过才 bridge；检验失败学情回流 |
| B16 | `tests/test_sgv4_compat.py` | **新增** | v3 兼容回归：旧消息混合回放、test_sgv3_interactions 全绿、三处 REPLACE 点必发载荷断言 + **Z1-Z6 零卡回合处置断言（含打字求助/跑题注入用例 + 揭示续接链路：出口确认→揭示→下一步必发入场交互卡，A1/A15 口径——判定回合结构化卡 100% + 对话回合必带可点选卡，不走只测理想路径的假绿）+ 4 新 card_type 经 MessageBubble 分发可达（F16 联动，防 GenericCard 死卡兜底）** |

## 9. frontend_tasks：文件级施工清单（frontend）

| # | 文件 | 决策 | 内容 |
|---|---|---|---|
| F1 | `src/components/chat/interaction/BinaryJudge.vue` | **新增** | 二元/三元按钮组（大按钮、单选高亮、提交即抛）；改选 emit('edit')；**选项按钮统一带 `data-sbj-option` 属性（A2 DOM 断言锚点，不依赖样式类）** |
| F2 | `src/components/chat/interaction/NumLineMark.vue` | **新增** | 数轴符号段染色（mode=sign：点选区间+正负）与拖放定位（mode=drag：驻点拖放+吸附）；操作数 emit('edit') |
| F3 | `src/components/chat/interaction/FigureProbe.vue` | **新增** | jsxgraph 图上点选/glider（渲染底座复用 MathFigure.vue 的 plan JSON；glider 约束在曲线上；坐标容差提交） |
| F4 | `src/components/chat/interaction/FigureSlider.vue` | **新增** | 滑块参数试探（slider 拖动 + 试探次数 trials 统计 + 提交） |
| F5 | `src/components/chat/interaction/ExprInput.vue` + `src/components/chat/SymbolPalette.vue` | **新增** | last_resort 结构化表达式输入：SymbolPalette 从 ExprAssembler.vue 抽出（x/^2/√/分数模板点选，按键集按 spec.keypad 裁剪）+ 可选 skeleton 模板点空位；输出 latex |
| F6 | `src/components/chat/SocraticInteractionCard.vue` | ADAPT | 注册 5 新 form 分发；last_resort 徽标（reason_zh 展示）；degraded 琥珀标签；citations 出处徽标；edit_count 汇总上行；打字回退视觉降级为小字入口 |
| F7 | `src/components/chat/SocraticDetourCard.vue` | ADAPT | check_interaction 支持全形式集合（抽 SocraticInteractionCard 分发壳）；citations 出处展示；probe 段卡复用；degraded 标签 |
| F8 | `src/components/chat/SocraticConfirmCard.vue` | **新增** | 确认/引导按钮卡族（同一组件三语境：socratic_exit_offer 出口确认、socratic_confirm 示范确认（Z4）、socratic_nudge 对话回合收尾（Z2/Z3/Z5））——按钮动作经 tutor_action 白名单透传（nudge_resume/nudge_hint/demo_confirm/demo_retry），无对错判定不计轮次；文本「好」正则兼容保留 |
| F7b | `src/components/chat/SocraticConceptCard.vue` | **新增** | L2 概念卡（socratic_concept_card）：复用 SocraticDetourCard 骨架——讲解区（Markdown+KaTeX）+citations 出处徽标+degraded 降级标签+MathFigure 可视化小工具+continue 按钮（唯一出口→检验/练习交互）；无检验题无 resume/skip |
| F9 | `src/components/chat/messageModel.js` | ADAPT | FORM_ZH 扩 5 新形式中文名；summarizeInteraction 扩 5 新 case；mergeCardInto 对新 optional 字段透明（验证零改动） |
| F10 | `src/composables/useChat.js` | ADAPT | tutor_interaction 上行补 edit_count；tutor_action="help" 新值透传（DialogView「我没思路」按钮改走该 action，不再发文本） |
| F11 | `src/components/chat/SocraticReplayCard.vue` | ADAPT | **遗留断点顺手修**：schedule 兼容 dict 形态 `{"days_until":n}`（ix_materials.py:728 下发 dict vs :172-193 只认数组）；新增「脆弱点」行 |
| F12 | `src/components/chat/SocraticErrorAnalysisCard.vue` | ADAPT | 错因卡「想一想」区改为指向追问交互卡的引导条（不再渲染虚线文本框占位）；追问的结构化交互由 socratic_interaction 卡承载 |
| F13 | `src/pages/student/DialogView.vue` | ADAPT | 「我没思路/直接看答案」按钮改结构化 action（help/answer_confirm 已有，补 help）；ChatInput 保留为自由求助入口（非应答通道） |
| F14 | `frontend/test/sgv4-forms.test.ts` + `frontend/test/sgv4-protocol.test.ts` | **新增** | 组件挂载/提交 payload 契约/信封新字段渲染/summarize 扩列/ReplayCard dict 兼容 |
| F15 | `frontend/e2e/sgv4-full-turn-form.e2e.mjs` | **新增** | DOM 级验收（§10 A1/A2/A9/A15）：判定回合结构化卡出现率 100% + 对话回合收尾卡断言（含打字求助/跑题注入 + **出口确认→揭示→下一步入场交互卡的完整链路 Z6**）；binary 渲染为按钮组（`[data-soc-ix-form="binary"] [data-sbj-option]` ≥2）截图证据 |
| F16 | `src/components/chat/MessageBubble.vue` | ADAPT | **卡片分发链接线（评审补充，缺此任务则新卡全为死卡）**：在 cardType 分发链（MessageBubble.vue:90-234）注册 4 个新 card_type——`socratic_exit_offer`/`socratic_confirm`/`socratic_nudge` → SocraticConfirmCard（F8 三语境）、`socratic_concept_card` → SocraticConceptCard（F7b）；未知类型落 :234 通用分支只渲染无按钮空壳（违 AGENTS §8 UI Reality Contract），故分发可达断言入 B16/F15 |

## 10. acceptance_criteria（验收标准，逐条可独立验收）

| # | 标准 | 验收方式 |
|---|---|---|
| A1 | **真实会话中每个回合都以可交互卡收尾**：判定回合（首答——含揭示续接后的下一步首答 Z6/追问/阶梯/检验/probe/迁移/出口）结构化卡出现率 100%；对话回合（§3.4b Z1-Z5：澄清/off_topic/示范预告/检验澄清/selfex 答错追问）文本后必带可点选卡（nudge/confirm）——「无任何可交互卡片的回合=0」（含 Z2-Z6 既有零卡路径的回归断言；4 新 card_type 经 MessageBubble 分发可达，不落 GenericCard 死卡兜底） | B16 集成测试逐回合断言 + F15/F16 e2e 全流程跑通（含打字求助/跑题注入用例） |
| A2 | **「取正取负」类判断渲染为按钮组（DOM 级证据）**：`[data-soc-ix-form="binary"]` 内 `[data-sbj-option]` 元素 ≥2（F1 声明的 data 属性锚点，不依赖样式类），主答渠道非文本框 | F15 Playwright 截图 + DOM 断言（五张截图中的原场景复现：f'(x) 符号判断步） |
| A3 | **连续失败触发 KG 溯源微补救且根因=最弱前置**：无效轮 stall_count≥2（wrong/partial 均计）→ detour 启动，`detour.kp_code == locate_gap 根因`（掌握度最低/outer-fringe ready），非 LLM 即兴选择 | B12 单测（mock mastery 表造最弱前置；含 partial 计入无效轮的序列断言）+ B15 集成 |
| A4 | **微补救讲解卡展示真实教材引用出处**：citations[].doc_title/chunk_id 非空且可回溯到 kb_chunks 记录，卡面渲染「来源：」徽标 | B14 断言 + F15 截图 |
| A5 | **拿不到真实内容时显式降级不静默**：0 命中 → degraded 标签可见 + KpResource.source="llm_fallback"，绝无无出处却伪装有出道的路径 | B14 三降级场景断言 |
| A6 | **学后检验为结构化交互、未通过不放行回归原题**：check_form ∈ 结构化集合；检验 wrong 后无 DETOUR_BRIDGE_TEXT、detour.status ≠ passed | B15 断言（含 T2+ tier 不再 free_text 直返的回归项） |
| A7 | **检验通过后必须先完成平行迁移题才回归原步**：bridge 事件前存在 transfer 交互事件；迁移通过前 current_step 不变 | B15 状态机断言 |
| A8 | **L4 换数孪生题可触发**：同形式连败至 ladder≥3 → 孪生题下发（与原题不同数、过泄题检查），交互式完整走 cloze→binary→assemble 后回归 | B12/B15 断言 + 截图 |
| A9 | **纯文本回合仅带 last_resort 理由**：free_text 仅 §3.3 四语境（T18 物料链全败 / T3 熟手撤架 / T0 防伪兜底 / 判定器 clarification 兜底），除 T0 外必带 last_resort.reason_code；无标签纯文本追问回合数=0 | B16 逐卡断言（四语境各自 reason_code 覆盖） |
| A10 | **BKT 每回合生效**：LearningEvent payload 带 p_before/p_after；p_known≥0.95 触发 rt_mastered_exit；数据达标后 `_update_mastery` 走 bkt_update 内核 | B12 数值断言 + B16 内核切换断言 |
| A11 | **慢而对标记脆弱掌握并回流**：spent_ms>2×基准 或 edit_count≥2 且答对 → payload.fragile=true → learner_snapshot.fragile_hit=true → tier 封顶不升 + 回放卡可见 | B12/B15 断言 |
| A12 | **wrong 后允许 binary（R17 例外生效）**：wrong 追问回合可下发 binary 卡；choice 禁令对其不适用 | B13 choose_form 单测 + B16 集成 |
| A13 | **v3 消息与链路零回退**：新旧 form 混合历史会话渲染不报错；test_sgv3_interactions / test_sgv3_closeout 全绿 | B16 回归运行（实跑命令记录） |
| A14 | **「我没思路」按钮触发路由而非纯文本**：tutor_action="help" → 决策表 reason 可回放（首次求助=probe，二次=teach） | B12 + F15 点击链路截图 |
| A15 | **出口与示范确认按钮化**：预算耗尽先示范确认卡（替代无卡文本预告），demo_retry 限 1 次（拒绝后再耗尽→强制出口卡，无确认卡无限循环）；示范后仍未过才出口确认卡；出口确认→揭示→下一步必发入场交互卡（Z6 链路）；「好」正则文本路径兼容保留；绝不自动揭示 | B12/B15 + F15 点击链路截图 |
| A16 | **门禁**：新增 sgv4 测试 5 文件全绿；前端 vitest/vue-tsc 全绿；e2e sgv4 场景通过；已知环境基线（corpus_integrity×2、classroom_acceptance C-v2、research 8300 缺凭证）按第三轮基线处理不硬修 | **施工期动作**：设计轮未运行任何测试/门禁（纯设计变更，无代码改动，本轮仅核验了引用的测试文件命名先例 test_sgv3_interactions.py/test_sgv3_closeout.py 存在）；A16 的实跑在施工期执行，遇 test_socratic_sim_student 失败先单独重跑该文件判定归属 |

## 11. Brownfield 保护清单（R6，硬约束）

以下既有能力 V4 **只增强不破坏**，改动不得触碰其入口与协议：无题门禁 `_problem_gate`（CHAIN-DESIGN §9）；举一反三（quiz_streak/smart_quiz 链）；错题本（error_records/_upsert_error_record——V4 仅新增 fragile 复用其 FSRS 排期函数）；双师课堂；学生上传题目讲解；S0 求解并行与 A14 时长基线；G6 bypass 确认制出口、G7 模板腔拦截、G9 detour 硬闸；`socratic_step_choice` 旧协议（F13 历史回点）。**G6 优先级协调（评审裁决项）**：决策表 T0b 显式声明 bypass 出口先于 T4 求助诊断（对齐现网 main.py:2762-2774「先于 gap 门控：求助 ≥2 次时出口优先于再次诊断」）——第 2 次求助且无一次答对（bypass 命中）→ 出口确认卡，不进补课；仅 bypass 未命中（correct_count>0，有真实进展）时 T4 才走到 teach。V4 不改 G6 判定函数与执行顺序，只在决策表中复刻其优先级。交互协议扩展全部收敛在 socratic 卡片族（card_type ∈ socratic_*）内，gateway 层零协议变更（tutor_action 仅新增 "help"/"nudge_resume"/"nudge_hint"/"demo_confirm"/"demo_retry" 取值，agent_router 白名单同步）。

## 12. 风险与取舍（如实声明）

1. **kb 语料覆盖度未知**：§6.3「开发库 30→4 docs 漂移」的数据来源是**第三轮清零 run 的收尾交代（上游工作流材料），非本轮实测——本设计环境无 DB 访问，无法核实**；kp_codes 索引覆盖率同样未实测。V4 施工首日先跑一次 `kb_retrieve(kp_codes=种子kp)` 抽样实测并记录命中率，结果落盘 `docs/design/student-guided-solving-v4/evidence/kb-coverage.md` 作为内容链有效性的基线证据；**该落盘是 B14 内容链集成测试解除 skip 的前置条件**（未落盘前显式 skip 注明理由，防假绿）。
2. **FORM_BASE_MS/p_g 初值是行业常数**，需数据校准；第一版不做 EM 拟合（样本不足，bkt.py 同款决策逻辑：宁可用保守常数不出噪声参数）。
3. **迁移失败直接 bridge** 是取舍（防双门卡死）；若验收发现「迁移失败也应再讲」，决策表 T17 可单点收紧为再讲一轮，改动局部。
4. **figure_probe/figure_slider 依赖题目有 figure plan**；无图题自动不命中（traits.has_figure 门控，现 `_traits_of` main.py:823-844 口径）。
5. **probe 段为新增交互**，占用会话轮次预算；probe 设计为 ~30 秒单题且不占 round_budget（detour 隔离判答纪律 KEEP）。
6. **不做**：全量 BKT+ 似然建模、EM 参数拟合、教师平台教材直连、新数据库表、新一级页面。

## 13. 附：本设计证据索引（设计者本轮亲读）

核心证据均已在正文以 path:line 标注。亲读清单：interactions.py 全文；policy.py 全文；ix_judge.py 全文；bkt.py 全文；kp_graph.py 全文；ix_materials.py:330-570/655-788；main.py:700-875/1330-1460/1455-1630/1767-1930/2260-2430/2610-2680/2656-2676/2740-2784/2928-3050/3425-3469/3470-3600/4050-4200/4240-4760/4795-4840/4990-5030/3105-3130；prompts.py:565-624；student_router.py:2860-2937；kb_router.py:380-455；learning_profile.py:396-510；growth.py:60-107；SocraticInteractionCard.vue 全文；SocraticDetourCard.vue 全文；SocraticReplayCard.vue:150-209；useChat.js:330-410；DialogView.vue:99/547-562（grep 定位）；ExprAssembler.vue:1-60；fsrs.py 接口 grep；mathcheck.py/parsing.py 接口 grep；v2 DESIGN.md 与 v3 CHAIN-DESIGN.md 章节结构。

**上游材料存放声明（评审裁决项）**：本设计引用的「V4 断裂审计」（五张截图 × 代码双向证实）与「内容资产盘点」是**上游动态工作流的交付物，原文未落仓**（`docs/design/` 下仅有 v2/v3/v4 目录）——本设计不依赖审计原件：正文已将全部依赖的代码面断言以 path:line 形式内嵌（§1/§6.3/各施工点），设计者已对其中每一处亲读复核；评审轮追加追读并证实了 §3.4b 的五段零卡回合（main.py:2656-2676/2740-2784/2928-3050/3425-3469/4795-4840）。若需审计原件归档，属上游工作流的输出管理决定，非本设计任务范围。五张截图（C:/Users/徐超/Pictures/Screenshots/屏幕截图 2026-10-27 00*.png）为用户提供的会话证据，审计员亲读，本设计经代码面交叉复核引用其结论。

