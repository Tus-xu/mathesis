# API 接口文档（学生端 M2）

> 基于 OpenAPI + 实测整理。信封约定：{code, message, data}，code=0 成功；HTTP 40001 参数错、40400 不存在、42901 限流、50301 服务不可用。
> 鉴权：登录后携带 Authorization: Bearer {token}。

## 0. 认证

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | /api/auth/sms-code | 发送验证码 {phone}（60s 限流，dev 环境 code=123456） |
| POST | /api/auth/login | 登录 {phone, code} → data.token / data.user（新手机号自动注册） |

## 1. 练题中心

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | /api/student/practice/start | 开练。body {mode: special/retry/daily, kp_code?, count?}。special 支持 count 5~30；题库优先（真题标注 source + ai_generated），缺口才走 LLM（四闸+日限） |
| GET | /api/student/practice/group-recommend | 今日训练组 {count=5, kp_code?}。新用户空态返回摸底知识点（集合），3:2:1 配比 + BKT 外推 |
| GET | /api/student/practice/difficulty-mix | 难度配比展示 |
| POST | /api/student/practice/submit | 提交判分（choice/blank/solution 三题型，SymPy 校验） |

## 2. 模拟考试

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | /api/student/exam/generate | 组卷 {type: full_mock/topic, kp_module?, title?}。full_mock 150分/120分钟（8选择×5 + 3填空×5 + 5解答×19），bank+AI 混排，返回 bank_count/ai_count/items |
| GET | /api/student/exam/history | 试卷历史 + 成绩聚合 |

## 3. 错题本 + FSRS

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | /api/student/error-records | 收录错题 {question_text, answer_text, source_channel(manual_photo/auto_judge/chat_command), error_type?, kp_code?}。**迭代19 去重语义**：同用户同题干（去空白后一致）只保留一条活动记录，重复收录 wrong_count+1、补全缺失字段；返回 data.created 表示是否新建（唯一索引兜底并发） |
| GET | /api/student/error-records | 三视图列表（view=time/kp/error_type） |
| GET | /api/student/error-records/{id}/detail | 详情 + FSRS 字段（memory_stability/retrievability/fsrs_level） |
| POST | /api/student/error-records/{id}/review | 复习 {result: remembered/forgotten}。remembered 推进 1/3/7/15 档；forgotten 重置并 wrong_count+1。返回 fsrs_stability/memory_level |
| GET | /api/student/error-records/filter | 多维筛选（error_type/kp_code/date_from/date_to/stability=stable/decaying/critical） |
| GET | /api/student/error-records/memory-heatmap | 4周×7天记忆热力图（格子按稳定度 S 分级：lv4~lv1/new，见 §8） |
| GET | /api/student/error-records/due-queue | 到期队列（R 升序） |

## 4. 学情报告

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/student/growth/overview | 全域聚合（综合分/到期错题/掌握点数） |
| GET | /api/student/growth/panel | 右栏面板（黄金窗口/今日行动/周简报/鼓励语/高考倒计时；鼓励语带 24h 缓存） |
| GET | /api/student/report/weak-points | 薄弱点 Top4（含 ai_reason 与 primary_action 跳转） |
| GET | /api/student/report/highlights | 高光（日缓存） |
| GET | /api/student/report/error-distribution | 12 类思维漏洞分布 |
| GET | /api/student/report/trend | 掌握度趋势 + FSRS 7 日预测 |

## 5. AI 管家

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | /api/agent/chat | SSE 对话主入口。body {conversation_id?, message, context{workspace, client_msg_id}}。事件流：meta→status→token/card/action/**figure**→title→done。figure 为 F13 可视化讲解图形事件（见 §10），可多次出现，未知事件旧前端忽略（向后兼容） |
| POST | /api/agent/chat/regenerate | 重生成 {conversation_id, message_id} |
| GET | /api/agent/conversations | 会话列表 |
| GET | /api/butler/dashboard | 管家面板（开场白/今日3件事/到期错题/薄弱点/鼓励语） |
| GET | /api/butler/weekly-report | 周报（小婷的话） |
| GET | /api/butler/error-diagnosis/{record_id} | 错题 AI 错因诊断（根因/记忆口诀/补救建议） |
| GET | /api/butler/error-detail/{record_id} | 错题 AI 正解（generated_answer） |
| POST | /api/butler/error-tutor | 错题苏格拉底答疑 {record_id, student_message, history?} |
| GET | /api/butler/actions | 管家动作轮询 |

## 6. 文件（拍照题）

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | /api/files/upload | 元数据 {filename, mime, size_bytes, sha256, multipart} → presigned PUT URL + file_id |
| PUT | {upload_url} | 直传对象存储（MinIO/S3） |
| POST | /api/files/{id}/complete | 完成回调。非分片（upload_id 空）幂等确认；分片传 {upload_id, parts} |
| POST | /api/files/{id}/parse | 触发解析 {engine_hint: auto, purpose: chat_attach/question_photo/kb_ingest}。question_photo 优先 wf_doc_understand 云轨（LaTeX+confidence），RapidOCR 兜底。**迭代19**：云轨图片经 data URI 直传（星辰文件服务已下线，不再依赖 /workflow/v1/files） |
| GET | /api/files/{id} | 轮询状态（status/parse_engine/parse_quality.confidence/assets） |

## 7. 意图路由与页面直达

- 对话内「打开错题本/去学情报告」等：动作词+平台页面名 → precheck page_intent 阶段确定性拦截 → SSE action 事件 {kind: open_page, to, label, params}（零 LLM）。
- 「来一套全真模拟/做套卷/练薄弱」→ practice_intent 拦截 → open_page 练题中心。
- 对话内「出几道/变式」明确除外，仍走 smart_quiz。
- 影子评测：每次路由旁路 wf_intent_router 落 router_eval_logs（utterance/local_decision/xc_decision/agree）。

## 8. FSRS 字段与等级契约（迭代18）

- 稳定度 S（天）= 按复习次数分段（0.4/1/3/7/15）× 答错惩罚（每多错一次 -15%，最低 40%）。
- 可提取性 R(t) = (1 + t/(9S))^-1；到期判定 R < 0.85；衰减红阈值 0.6。
- 记忆等级（稳定度 S 分级）：

| 等级 | 含义 | S 范围 | 筛选档位 |
|------|------|--------|----------|
| new | 刚收录/待复习 | S < 1 | critical |
| lv1 | 偏弱（复习 1 次） | 1 ≤ S < 3 | decaying |
| lv2 | 一般（复习 2 次） | 3 ≤ S < 7 | decaying |
| lv3 | 稳定（复习 3 次） | 7 ≤ S < 15 | stable |
| lv4 | 非常稳（复习 4 次+） | S ≥ 15 | stable |

- 热力图格子等级取该格错题的最小稳定度；record_ids 全收。

## 9. 性能基线（实测 2026-08-15）| 接口 | P50 | P95 |
|------|-----|-----|
| error-records/filter | 60ms | 134ms |
| memory-heatmap | 46ms | 54ms |
| due-queue | 82ms | 98ms |
| practice/start(5题真题) | 121ms | 138ms |
| group-recommend | 74ms | 94ms |
| growth/panel | 76ms（缓存后） | — |
| weak-points | 60ms | 3016ms（缓存过期回填） |
| weekly-report | 103ms | 2307ms（缓存过期回填） |

## 10. figure 事件协议（F13 可视化讲解，迭代19）

引导式解题（socratic_solver）中，AI 图形规划器为相关讲解步骤生成结构化图形参数，
由 figure_renderer 确定性渲染为多帧 SVG 后，经 SSE `figure` 事件随讲解流下发：

```json
event: figure
data: {
  "step_no": 2,
  "caption": "观察抛物线的开口与顶点",
  "frames": [
    {"data_uri": "data:image/svg+xml;base64,…", "label": "坐标系与曲线"},
    {"data_uri": "data:image/svg+xml;base64,…", "label": "标注关键点"}
  ],
  "figure_params": {"type": "function", "params": {...}}
}
```

- 契约校验：`app/kernel/figure_block.py`（frames 1~6、data_uri ≤200KB、step_no 正整数；非法丢弃不 500）；
- 帧语义：累计式渐进揭示，第 1 帧恒不含答案性标注（零点/极值点/顶点字母）；
- 发射策略（防泄题）：开场/引导/提示/纠错只发第 1 帧；学生答对后发完成步全帧（视觉确认）；
  揭示/总结时发全部步骤全帧；
- 历史：envelope 落 `figure` block，幂等重放与 fromHistory 还原；旧前端未知事件忽略（双向兼容）；
- 图形类型优先级：函数图像 > 立体几何 > 解析几何 > 平面几何（figure_renderer 支持
  function/cube/cuboid/棱柱/棱锥/棱台/球(含外接组合)/polyhedron/triangle2d）。

## 11. 引导式解题 V2（student-guided-solving-v2，2026-10-25 落地）

> 契约源：`docs/design/student-guided-solving-v2/CONTRACT.md`。传输与端点零破坏——仍是
> `POST /api/agent/chat` SSE；全部变更是「context 字段增加、卡片类型增加、既有卡片字段增加」，
> 旧前端未知卡片走 GenericCard 兜底不白屏。

### 11.1 教学阶段（context.phase 语义）

会话内 `phase` 与会话 `status`（active/completed/revealed/degraded/abandoned）正交：
opening（诊断开场）→ guiding（分层引导）⇄ detour（前置补课）→ converging（收敛确认）→ wrapped（终态）。
`plan.phase` 随信封 `meta.socratic.phase` 下发；旧会话（无 phase）缺省 guiding，零迁移。

### 11.2 tutor_action（context 字段，白名单在 agent_router 两处同步）

| 值 | 触发 | 行为 |
|---|---|---|
| `attempt`（含空） | 学生作答 / 点选项 / 答检验题 | 按当前 phase 进入对应判答（detour active 时优先分流检验题） |
| `hint` | 「来点提示」 | 脚手架 +1 档（上限档 3 示范；awaiting_attempt 时反问不升级） |
| `answer` / `answer_confirm` | 看答案（二重确认） | 现状保留 |
| `detour_skip`（V2 新） | 补课卡「跳过，看这步怎么做」 | detour=skipped → 原步强制工作示例档 |
| `resume`（V2 新） | 补课卡「回原题」 | detour 结束回原步（保持当前档） |

### 11.3 SSE 卡片族（增量定义，未列字段同现状）

- `socratic_start`：新增 `kp_name`、`phase`。
- `socratic_progress`（**V2 起渲染为顶部进度条**）：新增 `phase, scaffold_level(0-4), scaffold_label,
  kp_name?, mastery_state?, rounds_used, rounds_limit`；旧历史消息无新字段时前端判空隐藏。
- `socratic_step_choice`：新增 `single_issue: true, kind: "opener"|"replay"`；每步最多下发一次
  （choice_issued 单发纪律），前端维护已用态，回点重放 `kind=replay`。
- `socratic_error_analysis`（新）：`{step_no, verdict, misconception, misconception_zh,
  error_move, evidence_quote, kp_name?, probe_question}`——`misconception_zh` 由后端下发
  （五分类中文名，单一映射源 prompts.MISCONCEPTION_NAMES_ZH），前端不自建映射。
- `socratic_detour`（新）：`{detour_id, kp_code, kp_name, worked_example(md), check_question,
  origin_step, reason}`——前置缺口微补课卡（工作示例 + 检验题，防泄题约束不变）。
  冷启动开前测（G8）复用本卡：`kind: "placement"` 且 `worked_example` 为空串
  （只下发检验题，工作示例不下发防看答案；答对记中性后验正常开场，答错/跳过转正式补课）。
- `socratic_detour_result`（新）：`{detour_id, status: passed|failed|skipped, bridge_text}`。
- `socratic_hint`：新增 `scaffold_label`（五档名：probe/focused_scaffold/completion/worked_example/give_step）。
- `socratic_complete`：新增 `mastery_delta: [{kp_code, kp_name, before, after}]`
  （before 取会话开始时的 mastery_baseline）、`detour_summary: [{kp_name, status, rounds}]`、
  `misconceptions`（错因分布）。

### 11.4 结构化信封（meta.socratic，随 done.meta 落库）

每轮 `{phase, scaffold_level, verdict, misconception, error_move, kp_code, detour_active,
round_used, leak_blocked, repetition_blocked, template_blocked}`——历史回显与评测的事实源。
三类输出审查计数（泄题/复读/模板腔）同构进遥测，「机械感是否消除」以计数验收（A19）。

### 11.5 对话策略引擎硬规则（G1-G10 落码后语义）

- **take-up 双向权变（G1）**：correct 且 judge.uptake=absorbed → 同步降 1 档；wrong 或
  uptake=not_absorbed → 升 1 档；答对进下一步起点 = max(0, 本步到达最高档 − 1)。
- **错因假设轮转（G2）**：追问靶点对齐 top-1 错因假设（probe 缺失时按其 error_move 构造）；
  学生反驳（clarification/challenge 短路）后轮转下一假设；同假设连续 2 轮未排除 → 升档而非换问法。
- **判答硬超时（G5）**：judge LLM 15s 超时回落 partial（现状追问文案），绝不无限等待。
- **摆烂出口（G6）**：连续 2 轮 uptake=not_absorbed，或步内求助 ≥2 次且从未答对 →
  主动提出揭示该步（学生确认制 exit_offer），不再继续追问。
- **detour 硬边界（G9）**：单会话 detour 启动 ≤2 次；同缺口 failed/skipped ≥2 进入
  `plan.detour_blocked` 不再绕行，降级强制档 3 兜底。
- **缺口定位双信号 + outer-fringe（G3/G10）**：judge.hypothesis_kp 命中 approved 前置链时
  优先作为绕行目标（行为信号 > 静默掌握度）；缺口限定「直接前置全达标而自身未达标」的
  ready 节点（无 ready 候选退回最低掌握度口径），微课物料 prompt 注入前置链衔接块。
- **冷启动微评估（G8）**：无任何 mastery_records 的新用户开场缺口不做 detour（未学 ≠ 不会），
  先发 1 道 30 秒级开前测（placement），答对以 weight=0.3 记中性后验并正常开场，答错/跳过转补课。

### 11.6 学情契约

- 掌握度：每次判答（correct/partial/wrong）按软正确权重写 mastery_records：独立答对 1.0 /
  档 2 辅助 0.7 / 档 3 示范后 0.5 / partial 0.5 / wrong 以 correct=False（错误也是证据）/
  揭示后不计 / 补课检验通过 0.3（写 gap_kp）；kp 未解析跳过。
- 学情事件：每判答一条 `LearningEvent(socratic_step)`，幂等键
  `socratic_step:{session_id}:{step_no}:{client_msg_id}`；会话结束一条 `socratic_completed`
  （payload 含 outcome/hint_stats/轮数/detour 摘要/错因分布）；写入失败不阻塞引导。
- 错题：判错自动收录带 `error_type`（misconception 五分类）与 `kp_code`，触发 AI 错因回填，
  FSRS 排期自动。

## 12. 知识图谱四端点（growth_router，GraphView 契约不变）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/student/knowledge-graph/pie | ALEKS 学习版图（四态分级 + ETA 外推） |
| GET | /api/student/knowledge-graph/tree | 知识树（章节聚合） |
| GET | /api/student/knowledge-graph/nodes/{kp_code}/deps | 追根溯源依赖链 `{kp_code, chain:[{kp_code,kp_name,mastery,state}], weakest_prereq}`（反向 BFS 深度≤4） |
| GET | /api/student/knowledge-graph/nodes/{kp_code}/recommend | 节点学习推荐 `{strategy: prereq_first\|direct_practice, reason, action_label, route, minutes}` |
| GET | /api/student/knowledge-graph/nodes/{kp_code}/errors | 节点关联错题 |

- 前置边查询只消费 `kp_prerequisites.status='approved'`（source: seed/curriculum/llm/behavior；
  draft 边不参与回溯与展示）；服务层 `app/services/kp_graph.py` 与引导式解题 detour、butler 管家工具 `query_kp_deps`（G4b/G12 委托：approved 一跳 + 掌握度交叉，响应增 deps 字段向后兼容）共用。
- **编码对齐（A15）**：全部边码必须存在于 `knowledge_points.code`（JOIN 覆盖率 100%）；
  维护脚本 `scripts.maintain_student_corpus check-code-alignment` 供流水线前置校验（<100% 非零退出）。
  未对齐期间引导链 detour 自动降级为强制加档并告警，不得标记上线。

## 13. 学习事件总线（learning-events）

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | /api/student/learning-events | 判分事件总线 {kind:"quiz_judge", source:"chat_quiz"/"practice"/"exam", correct, question_text, answer?, kp_code?, kp_name?, error_type?, conversation_id?, message_id?, image?}。一入口五消费者：错题收录（去重 upsert）→ BKT 掌握度 → 打卡 → 连错计数（Redis）→ 管家中枢（best-effort）。返回 `{error_recorded, record_id, mastery_updated, next_review_at}` |
| — | （内部）`socratic_step` / `socratic_completed` | 引导链事件由技能直接落 learning_events（不经 REST 入口），幂等键见 §11.6；`socratic_completed` 经 butler orchestrator 触发画像静默刷新（G4b，DESIGN §5.2），高频 `socratic_step` 只落表不触发刷新 |