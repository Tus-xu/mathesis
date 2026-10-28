# P2 当前平台结构诊断（学生端引导式解题）

> 诊断日期：2026-10-28。
> 证据来源：① 当前代码（services/api/app/skills/socratic_solver、frontend/src/components/chat）逐段亲读；② 两段真实会话记录 `docs/design/student-guided-solving-v4/evidence/v4-runtime-log.json`、`docs/design/student-guided-solving-v2/evidence/session1-socratic-dom.json`；③ 用户 2026-10-27 08:54 的 7 张真实会话截图；④ kb 覆盖实测 `docs/design/student-guided-solving-v4/evidence/kb-coverage.md`。
> 诊断原则：只写可复现的行为/代码事实；没有运行证据的能力一律标「未证实」，不以测试存在代替真实链路。

---

## 0. 一句话结论

V4 已经把「诊断路由引擎 / 16 种交互形式 / KG 溯源 / 教材出处」写进代码与设计，但真实会话仍在复现五类结构性错位：**卡壳时输入税回流、形式目录丰富但实际形式单调、KG 补救链在真实环境未触发、题目分解与轮次失控、画像只进分层不进策略**。此外有四个直接破坏体验的交付层缺陷：公式 `\[...\]` 裸奔、复述卡把「猜测」混入可挑错句、last_resort 文案重复、轮次显示 27/8。

---

## 1. D1 输入税审计

### D1.1 判定口径

一个节点构成输入税，当且仅当：**学生不会输入该符号/不会组织这句话时，他无法继续当前数学思考**。选择题/拖拽/点选/数轴/图形操作不算输入税；自由文本或 LaTeX 是唯一通道时算输入税；结构化卡下仍保留的「改用打字」是可选通道，不计税。

### D1.2 节点清单与判定

| # | 节点（真实入口） | 主输入通道 | 不会打字时能否继续 | 判定 |
|---|---|---|---|---|
| 1 | reading act1「读题动笔」 | annotate / triage 点选 | 能 | 无税 |
| 2 | reading act2「复述批改」 | restate_check 点选 | 能 | 无税（但见 D6 交付缺陷） |
| 3 | planning「思路地图」 | sequence / route_commit / cloze | 能 | 无税 |
| 4 | guiding 首答/追问 | choose_form：binary/numline/assemble/cloze/annotate/errorhunt/selfex | 多数能 | 低税 |
| 5 | **卡壳求助后的追问** | **free_text（last_resort）** | **不能** | **有税——本次实测回流点** |
| 6 | detour 检验 | 已扩全形式集合（interactions.py:125-127） | 能 | 无税 |
| 7 | 出口/示范确认 | 按钮卡（socratic_confirm / exit_offer） | 能 | 无税 |
| 8 | 打字回退（所有结构化卡底部） | 可选文本 | 不影响主通道 | 无税 |

**结论：唯一系统性输入税在 #5。** 它不是「设计允许的四种 last_resort 例外」之一，而是被错误触发的：

- 新截图 3：学生输入「不知道怎么写」→ 系统先给「错因分析」卡（标签：概念不清；文案：未尝试因式分解，直接放弃），再给 **自由作答卡**，卡头理由写着「你已经连续独立做对几步——这次直接用自己的话说思路」。学生的实际状态是**卡住**，系统却按「熟手撤架」处理，这是语义反向。
- 新截图 5：同一会话后续仍以自由作答卡收尾，占位符与卡头理由重复同一句话。

### D1.3 代码根因（亲读）

1. **求助措辞未被识别**：`policy.HELP_REQUEST_RE`（policy.py:83-85）不含「不知道怎么写 / 不知道怎么做 / 没头绪 / 写不出」；`NEGATIVE_EMOTION_RE`（policy.py:77-79）也不含这些词。于是「不知道怎么写」被 LLM 判成 partial/wrong，走错因分支。
2. **R13 熟手撤架的条件不含「本步是否真的做对过」**：`scaffold_pos >= 3 and tier == 3 → free_text`（interactions.py:285-287）。只要画像档高、脚手架被抬到 3，任何卡壳学生都会拿到最高输入税的文本框；`tier` 是全局画像，不是本步表现。
3. **卡壳分支仍会先建错因记录与错因卡**：partial 分支 `main.py:3438-3443` 写错题、`main.py:3484` 发 `socratic_error_analysis`；wrong 分支 `main.py:4108` 同样。求助语句被当成「错误作答」污染错题本与画像。
4. **free_text 的两个出口复用同一文案**：`main.py:1527-1554`（步骤入场）与 `main.py:2615-2641`（追问出口）都写死 `rt_expert_withdraw` 的 reason_zh，且 `frontend/src/components/chat/SocraticInteractionCard.vue:56-62` 同时把该文案用作 `placeholder`，造成卡头与输入框重复（截图 3/5）。

### D1.4 真实会话佐证

`v4-runtime-log.json`：17 张交互卡、14 张错因卡、最终卡 `form=free_text`，`last_resort` 文案正是「你已经连续独立做对几步」。这不是偶发，而是当前默认路径的终点。

---

## 2. D2 引导形式单调性审计

### 2.1 目录 vs 实际

- 形式目录 16 种（interactions.py:33-57；V4 新增 binary/numline/figure_probe/figure_slider/expr_input）。
- 两段真实会话实际出现的形式：
  - `v4-runtime-log.json`：`annotate, restate_check, free_text, assemble, errorhunt`（5 种，其中 free_text 17 张卡里反复出现；binary/numline/figure_* 均为 0）。
  - `session1-socratic-dom.json`：只有 `annotate`（且连续两张同形式）。
- 错因卡数量：17 张交互卡中 14 张错因卡（超过交互卡数量级），说明「判定—追问」主干被错因卡占据。

### 2.2 解释与风险

- 目录不是能力；**能力要看真实会话命中率**。当前证据只能支持「目录已实现」，不能支持「多源引导已落地」。
- 形式单调的直接后果：学生反复看到同一种交互（或自由文本），交互新鲜感与认知动作切换都失效；同时错因卡高频出现，形成「每错一次就贴标签」的压迫感。
- `annotate` 连续出现（session1）说明「形式去重」只对 choice/selfex 生效（interactions.py:197-204），对 annotate 没有疲劳约束。

---

## 3. D3 前置知识运行时化审计

### 3.1 代码层：有完整链路

`_try_start_detour` → `locate_gap` → probe→teach→check→transfer→bridge 的状态机与测试均存在（services/api/tests/test_sgv4_check_loop.py / test_sgv4_routing.py 全绿）。设计上满足「卡住→溯源→补课→回原题」。

### 3.2 真实层：未证实，且有数据前提缺口

- `v4-runtime-log.json`：14 张错因卡、27 轮耗在同一步，但 `detourCount=0`、`citations=[]`、`checkRetry=false`、`transfer=false`、`bridge=false`——真实会话没有走通一次补课闭环。
- `kb-coverage.md` 实测：`kp_codes` 定向检索命中率 **0/4**；全部 chunk 的 `kp_ids` 为空、无 `scope`；因式分解主题检索被 0.35 gate 拒绝。也就是说，即使 detour 触发，teach 段在现库也只能走 `llm_fallback`，带不出真实教材出处。
- 结论：**知识图谱目前主要在存储/规则层，没有在真实教学状态层形成可观测闭环**。产品能力应标记为「代码具备、运行未证实、内容数据阻塞」，不能按 V4 设计宣称已交付。

### 3.3 触发阈值与盲区

- `stall_count` 只在 wrong/partial/skipped 累加（routing.py:413-428），但真实会话里学生通过 free_text 反复提交、错因卡不断出现，却没有触发 detour。需要把「detour 是否被 `kp_code` 解析失败/预算/物料失败吞掉」作为可观测字段落库；当前日志只看到结果，看不到原因。
- `locate_gap` 的图谱只有 29 节点/45 边（P1-D 实测），接近一条主干链；即使触发，根因定位的区分度也有限。

---

## 4. D4 复杂度—题目难度匹配审计

### 4.1 真实证据：21 步与 27/8 轮

- 新截图 4/5：一道「集合 A/B 交集中恰有 2 个整数元素，求 a 范围」的题，头部显示 **第 1 步 / 共 21 步**。这是一道典型的中档综合题，合理步数 4–7；21 步是过度分解。
- `v4-runtime-log.json`：进度卡显示 **本轮 27/8**，同一步耗了 27 轮，最终才走到示范确认。设计上限是每步 8 轮，说明预算硬闸没有在所有分支生效（见 D6.5）。

### 4.2 代码层：只有下限，没有上限/快速通道

- solver prompt 要求「简单 2~4，中档 3~6，难题 5~9」（prompts.py:69），但没有程序化校验/压缩；`main.py` 只在 `len(steps) < 2` 时跳过 planning（main.py:1223-1226），没有任何「简单题快速通道」。
- `difficulty` 只用于 `GUIDE_HARD_NOTE` 与难度校准（main.py:7353-7365），没有参与**交互预算/是否跳过读题仪式/每步追问上限**的决策。
- 结果：简单题也要走 reading act1 + act2 + planning + 每步多轮追问；复杂题反而被分解成 21 个微步，对话轮次彻底失控。

### 4.3 判定

**复杂度与引导策略没有匹配机制**：既没有「简单题少对话」的快速通道，也没有「步数过多时合并/压缩」的上限。对话轮次被当成过程指标，而不是成本。

---

## 5. D5 画像策略渗透审计

### 5.1 现状

`learner_snapshot` 输出 mastery/bkt_p/answer_count/fsrs_r/fsrs_days/weak_hit/prereq_gap/prereq_unavailable/fragile_hit（learning_profile.py:409-437）。消费方只有 `policy.tier_of`（policy.py:675-709）与回放卡；`tier` 再影响 choose_form 与脚手架。

也就是说：**画像 → tier → 形式/脚手架** 这条链是通的；但用户要求的四个策略维度只落实了一个：

| 维度 | 当前是否有可执行策略参数 | 证据 |
|---|---|---|
| 前置掌握度 | 有：tier / scaffold / detour | policy.py:675-709 |
| 表征偏好（图形/符号/实例） | **无**：choose_form 不看历史形式偏好，REPRESENTATION_CYCLE 固定 binary→sequence→numline（routing.py:43） | interactions.py / routing.py |
| 挫折阈值 | **部分**：help/bypass 有计数，但阈值固定 2（policy.py:436-454），不因学生历史受挫调整 | policy.py:413-454 |
| 独立倾向 | **无**：只看 tier，不区分「高掌握但依赖提示」与「高掌握且独立」 | main.py `_traits_of` / choose_form |

### 5.2 判定

**画像目前主要进入分层与推荐，尚未进入引导策略层**。特别是「表征偏好」与「独立倾向」没有任何参数化落点；「挫折阈值」有计数但没有个性化阈值。

---

## 6. D6 交付层缺陷（直接破坏体验，需本轮修复）

| # | 缺陷 | 证据 | 代码落点 |
|---|---|---|---|
| 1 | `\[ ... \]` 公式不渲染，显示为浅色代码块里的 `[ x^2... ]` | 新截图 4/5；`v4-runtime-log.json` 的 `bodyTail` 出现 `\\lim\\limits...` 原文 | `frontend/src/utils/markdown.js:97-104` 只归一 `\(...\)`，未处理 `\[...\]`；代码围栏 ```` ```latex ```` 也未转数学 |
| 2 | last_resort 卡文案重复（横幅 + 输入框占位符） | 新截图 3/5 | `SocraticInteractionCard.vue:56-62` |
| 3 | 复述卡把「你想先动」的猜测混入可挑错句，学生挑它必错 | 新截图 1（第 3 句被选中） | `ix_materials.py:235-239` portrait 三句；`ix_judge.py:179-205` 只认 `_flaw_index` |
| 4 | 复述卡「掺错」是元评论（「同时漏掉定义域/取值范围限制」），不是可判定的数学误读 | 新截图 1 第 1 句 | `ix_materials.py:252-264` + `prompts.RESTATE_ERROR_KINDS`（prompts.py:1064-1070） |
| 5 | 轮次显示 27/8：进度卡用 `rounds_used` 但真实会话可超过 limit；预算硬闸在 partial 分支/路由 directive 未消费 | `v4-runtime-log.json`；新截图 4/5 | `main.py:3496` 只处理 `not demo_issued`；`main.py:4005-4032` 在 wrong 分支；`main.py:3331-3362` 未处理 `rt_demo_confirm/rt_exit_offer` |
| 6 | 「不知道怎么写」被当作错误作答，写错题本 + 贴「概念不清」标签 | 新截图 3 | `policy.py:83-85` 未收录该措辞；`main.py:3438-3443/3484/4108` |
| 7 | 提示/复述邀请把「为什么这么做」和下一小问一次抛出（一次问两个问题） | 新截图 5 底部 | `prompts.GIVE_STEP`（prompts.py:555-570）与 `RETELL_NOTE`（prompts.py:755-758）拼接 |

---

## 7. 五类结构性错位（P2 最终结论）

1. **输入税回流**：卡壳点被 R13/自由文本接管，低输入通道没有覆盖「不会写」这一最高频状态。
2. **形式单调**：16 种目录在真实会话只命中 5 种，binary/numline/figure_* 为 0；错因卡通胀（14/17）。
3. **前置补救未闭环**：KG 链路代码在、真实会话 detour=0；kb 定向覆盖 0/4，内容出处不可达。
4. **复杂度—难度错配**：21 步微分解、27 轮同一步、无简单题快速通道、无步数上限。
5. **画像不进策略**：只有 tier；表征偏好/独立倾向无参数，挫折阈值固定。

## 8. 对下一阶段的约束（供 P3/P4 使用）

- P3 的发散必须优先解决「卡壳但不写作答」的状态，而不是再加选择题皮肤。
- P4 的决策表必须给「不知道怎么写」一个明确的低输入分支，且明确「何时不追问」。
- P5 必须回答：手写/语音/图形滑杆分别能替代哪些输入税节点，不能替代哪些。
- 任何新形式进入 MVP 前，必须能回答「它绑定哪个认知动作、如何判对、如何防伪理解、如何回到原题」。
- 本轮实施必须先修 D6 的 7 个交付缺陷，再谈新形式；否则新形式也会被渲染/判定/预算缺陷吞掉。
