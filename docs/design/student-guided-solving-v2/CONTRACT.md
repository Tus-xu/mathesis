# 学生端引导式解题 V2 · 产品与协议契约（CONTRACT）

| 项 | 值 |
|---|---|
| 文档 | `docs/design/student-guided-solving-v2/CONTRACT.md` |
| 上位文档 | `AGENTS.md` §15（学生端规则）、§8（UI Reality）、§17（Agent 结构化结果） |
| 关联设计 | 同目录 `DESIGN.md`（实现方案；冲突时以本契约的产品行为定义 + 真实运行行为为准，AGENTS.md §0 优先级） |
| 范围 | 引导式解题（socratic_solver 技能链路）的产品行为与前后端协议。**不是**学生端全域契约——学生端全域 Product Contract / Golden 仍是 AGENTS.md §15 声明的补齐义务，另行立项 |
| 状态 | **后端施工完成（2026-10-25）**——DESIGN §10.3 后端有序步骤 1-12（G1-G13）全部落码并实跑验证：`test_socratic_v2.py` 95 项、旧回归与邻接面 585+40 项全过、模拟学生回归真实外呼跑通、迁移 `sgv2_kp_graph_extension` 临时库实证可逆；剩余为 §10.4 前端步骤与 A13/A14/A15 实测义务（DESIGN 状态字段为准） |

---

## 1. 产品定位与用户目标

引导式解题是学生的 AI 苏格拉底老师：**不报答案，先诊断卡点，必要时沿知识图谱回溯补齐前置知识，再按学生状态分层引导，最后把每一步变成学情**。与 README.md:36 对外承诺（「AI 不报答案，先诊断卡点、推变式、排复习」）对齐——本契约即该承诺的可验收化。

一次引导会话必须能回答学生的三个真实问题：

1. 「我为什么卡住？」→ 错因分析（引用我的原话，指出错在哪一步）。
2. 「我不懂的知识点怎么办？」→ 沿前置链定位缺口，给 5 分钟微补课，补完**回到原题**继续。
3. 「我这次解题让我变强了吗？」→ 完成卡展示掌握度变化、错因分布、复习计划与下一步建议。

## 2. 能力连续性（不可消失项，AGENTS.md §15.2）

以下既有能力在本重构后必须仍然可用，任何一条失效即验收 FAIL：

| 能力 | 现状锚点 | V2 后形态 |
|---|---|---|
| 引导式解题主链路 | POST /api/agent/chat SSE；题库底稿→求解→分步引导 | 不变，引导策略升级 |
| 每步思路选项卡 | `socratic_step_choice` | 保留，每步最多一次 + 已用态 |
| 三级提示 + 二次确认看答案 | hint / answer / answer_confirm | 保留（语义映射进五档脚手架） |
| 防泄题 | find_leak 滑窗 + 严指令重生成 + 零泄露兜底 | 原样，全部新文本路径必须经过 |
| 判答粘连 / 断流保护 / regenerate | agent_router:722-774、三 commit 点、快照恢复 | 原样（快照自动覆盖新状态） |
| 错题本 / FSRS 复习排期 | `_upsert_error_record` 自动排期 | 保留，新增错因与知识点归因 |
| 动态数学图形 | figure SSE 帧 + 防泄题限帧策略 | 原样 |
| 举一反三变式链 | QuizSetCard + 变式放行（agent_router.py:733） | 原样 |
| 深链入口 | ErrorsView 引导重解 / GraphView `/dialog?explain=` | 保留并自动获得新链路 |
| 后台通道 socratic.autosolve | task_handlers_socratic.py:101-275 | 消费新事件流，行为同步升级 |

## 3. 教学阶段（产品语义）

会话内 `phase` 的**学生可见语义**（顶部进度条展示，历史回显同构）：

| phase | 学生看到 | 进入 | 退出 |
|---|---|---|---|
| opening | 开场引导 + 「先试一步」邀请 + 起手选项卡 | 发题后求解成稿 | 第一次真实作答被判定 |
| guiding | 逐层追问/提示/示例；答错先给错因卡再追问 | opening 退出或补课回归 | 最后一步答对 / 触发补课 / 揭示 |
| detour | 「先补 5 分钟 X」卡：工作示例 + 检验题 | gap 门控（连错 / **显式求助（「我没思路」按钮，强信号不设档位门槛）** / 开场前置缺口） | 检验通过回原步；跳过；连败 2 层转示范 |
| converging | 一句自我解释的邀请（不计分） | 最后一步答对 | 任何回应 / 跳过 |
| wrapped | 总结 + 完成卡（掌握度增量/复习徽标/出口按钮） | 收尾或揭示 | 终态 |

禁止：在 opening 阶段问「你几年级」「你想学什么」式审问；在 detour 阶段泄露原题答案；在 guiding 阶段同一步连续给出两批选项。

## 4. 交互协议

### 4.1 tutor_action（context 字段）

| 值 | 触发 | 行为 |
|---|---|---|
| `attempt`（含空） | 学生作答 / 点选项 / 答检验题 | 按当前 phase 进入对应判答 |
| `hint` | 「来点提示」 | 脚手架 +1 档（awaiting_attempt 时反问不升级，现状保留） |
| `answer` / `answer_confirm` | 看答案（二重确认） | 现状保留 |
| `detour_skip`（新） | 补课卡「跳过，看这步怎么做」 | detour=skipped → 原步强制工作示例档 |
| `resume`（新） | 补课卡「回原题」 | detour 结束回原步 |

> **路由实现注意**：tutor_action 白名单在 `agent_router.py:758`（active 粘连分支）与 `:765`（无 active 会话动作兜底分支）**两处**，扩值必须同步——只扩一处时，新动作在会话 degraded/abandoned 边界会掉进 else 意图路由（历史上掉路由曾致幻觉出题，`:765-774` 注释即该事故补丁）；技能侧对无会话动作已有诚实兜底（`main.py:173-176`）。

### 4.2 SSE 卡片协议（增量定义，未列字段同现状）

- `socratic_progress`（**V2 起渲染**）：`{session_id, current_step, steps_count, hint_level, attempts_on_step, verdict, phase, scaffold_level(0-4), scaffold_label, kp_name?, mastery_state?, rounds_used, rounds_limit}`。
- `socratic_step_choice`：新增 `single_issue: true`；前端维护已用态（点击即置灰，历史回显同构）。
- `socratic_error_analysis`（新）：`{verdict, misconception, misconception_zh, error_move, evidence_quote, kp_name?, probe_question}`；**`misconception_zh` 由后端下发时带**（单一映射源：prompts.py 新增 `MISCONCEPTION_NAMES_ZH` 常量，五分类中文名），前端不自建映射。
- `socratic_detour`（新）：`{detour_id, kp_code, kp_name, worked_example(md), check_question, origin_step, reason}`。
- `socratic_detour_result`（新）：`{detour_id, status: passed|failed|skipped, bridge_text}`。
- `socratic_complete`：新增 `mastery_delta: [{kp_code, kp_name, before, after}]`、`detour_summary`；`outcome` 语义不变。
- 未知卡片：前端 GenericCard 兜底，不白屏（现状机制延续）。

### 4.3 结构化信封（meta.socratic）

每轮 `_result_meta` 携带 `{phase, scaffold_level, verdict, misconception, error_move, kp_code, detour_active, round_used, leak_blocked}`，随信封落库——评测与历史回显的事实源。

### 4.4 语言纪律（对生成文本的可验收约束）

1. 一次只问一个问题，问句 ≤60 字、整轮 ≤120 字（工作示例档 ≤200 字）。
2. wrong/partial 的反馈必须引用学生原话或题干具体条件（evidence_quote 驱动）。
3. 禁止模板腔：「好的呀」「很棒的问题」「让我们」「接下来」、连续两轮同词开头、列表式说教。
4. 反复读：任何老师话语不得与最近 4 句老师话语归一化重复。
5. 反谄媚：学生质疑 → 仅当 sympy/judge 复核其推导有效才改判；否则坚持并出示复算依据。
6. 泄题红线：最终答案与后续步骤结论不得出现在任何学生可见文本（find_leak 程序保证，非 prompt 自觉）。

## 5. 数据与学情契约

| 数据 | 契约 |
|---|---|
| 掌握度 | 每次判答（correct/partial/wrong）按软正确权重写 `_update_mastery(weight)`：独立 1.0 / 档2 辅助 0.7 / 档3 示范后 0.5 / partial 0.5 / **wrong 以 correct=False、weight=1.0 写入（错误也是证据，p 向 0 收敛——不是 weight=0）** / reveal 不计（was_revealed 不写）/ 补课检验通过 0.3；kp 未解析则跳过（不写孤儿）。权威表见 DESIGN §5.1 |
| 学情事件 | 每判答一条 `LearningEvent(socratic_step)`，幂等键 `socratic_step:{session_id}:{step_no}:{client_msg_id}`；会话结束一条 `socratic_completed`；写入失败不阻塞引导 |
| 错题 | 判错自动收录补 `error_type`（misconception 五分类）与 `kp_code`；触发 AI 错因回填；FSRS 排期自动 |
| 前置边 | 查询只消费 `kp_prerequisites.status='approved'`；**边码与 `knowledge_points.code` 必须同一编码空间（JOIN 覆盖率 100%，种子脚本断言；不对齐时 detour 自动降级为加档兜底并告警）**；绕行最多回溯 2 层前置；全链路（引导回溯/GraphView/管家建议）共用 `kp_graph` 服务层同一口径 |
| 画像 | 每轮教学上下文块 fail-open 注入；每步学情写入与 detour 通过后失效画像缓存（`learning_profile.invalidate`）；`socratic_completed` 进 butler 事件映射触发画像刷新——引导过程中的学情变化实时进入画像，不等下一次登录（DESIGN §5.2，G4） |
| 隔离 | 全部读写按 user_id 过滤（现状模型与查询纪律延续）；会话/错题/掌握度不跨用户 |

## 6. 验收基线（Minimum Bar）

1. **循环消失**：同一引导步内，选项卡出现次数 ≤1（e2e 与单测双重断言）。
2. **答错必有解释**：wrong 判定后必有错因分析卡或针对性追问（引用原话），不得只发新选项。
3. **轮次出口**：任一步 8 轮内无进展必然出现「示范/看答案」出口，不存在无出口追问路径；**揭示均为学生确认制（绝不自动揭示）**，且「揭示该步」仅用于非最后一步——最后一步统一走既有 answer→confirm 二重确认整题揭示（find_leak 对最后一步的档 4 文本必拦截，绕行为泄题红线）。
4. **补课回题**：detour 通过后回到原题当前步（current_step 不变、进度不重置、桥接语可见）。
5. **学情落库**：一次完整引导会话后，mastery_records（若 kp 解析成功）、learning_events ≥1 条、error_records（若答错）带归因三处至少两处有新数据。
6. **防泄题回归**：`test_iter05_socratic.py` 与 find_leak 相关测试全过；真机抽查零泄露。
7. **旧端点零破坏**：后端全量测试过；GraphView/learning-events/practice 契约不变。
8. **失败可恢复**：停止生成、断流、重新生成三种场景下会话状态一致，无重复计数、无幻影会话。
9. **编码对齐（绕行功能的前置）**：`kp_prerequisites` 全部边码存在于 `knowledge_points.code`（覆盖率断言通过，A15）；未达标期间绕行功能不得标记上线——此时系统降级为「强制加档」并告警，**不得出现「看起来在绕行、实际链为空」的静默空壳**（AGENTS.md §8）。
10. **take-up 双向权变**：脚手架档位既升也降——独立答对/uptake=absorbed 后降档或渐退起步（不存在「只升不降」的梯子）；错因假设驱动的追问在学生反驳后轮转假设，同假设连续 2 轮未排除改为升档而非换问法（DESIGN §3.3/§3.4，A17）。
11. **摆烂出口**：学生连续 bypass（连续 2 轮 uptake=not_absorbed，或步内求助 ≥2 次无独立答对）时老师主动提出揭示（学生确认制），不无限追问也不绝对禁答（DESIGN §3.6，A18）。
12. **绕行无死循环**：同一缺口 kp 补课失败/被跳过累计 ≥2 次进入 blocked 不再绕行；单会话绕行启动 ≤2 次；结构性失败写入 socratic_completed 事件供学情侧可见（DESIGN §3.5，A20）。
13. **机械感可观测**：`meta.socratic` 携带 `leak_blocked/repetition_blocked/template_blocked` 三计数与档位分布、轮次消耗观测；「机械模板感是否消除」以计数与模拟学生回归五指标验收，不凭手感（DESIGN §3.7/§10.3 步骤 12，A19/评测扩展）。

## 7. 文档义务（实施时同步）

1. `docs/API接口文档.md`：补 socratic 卡片族 V2、tutor_action 新值、meta.socratic 语义；补 knowledge-graph 四端点与 learning-events 总线（现状缺失）。
2. `frontend/e2e/demo-seed-verify.mjs:67` 断言重写为新语义（A13）。
3. `docs/LIVE_LEGACY_REGISTER.md`：若实施中触碰 `v1_compat_router.py` 须先按登记表评估——其三个消费者为**学生错题本、资料上传、`student_kb_router`**（`docs/LIVE_LEGACY_REGISTER.md:31`），退役条件覆盖三者，不能只看错题收录入口；本设计默认不触碰。
4. README.md:36 承诺在验收后核对与真实行为一致。
