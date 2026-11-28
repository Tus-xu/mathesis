# Mathesis 引导式解题 · 市场与架构调研

日期 2026-11-27。技术决策见[架构与产品契约 v3](2026-11-27-guided-agent-platform-design-v3.md)，实施范围与验收见[实施与视觉验收工作流](2026-11-27-guided-execution-visual-acceptance.md)。

## 1. 决策摘要

1. **首卡与数学准备并行。** 学生能操作第一张读题卡时，后台已开始源确认、检索或数学求解。前台拿到目标所需的可验证证据即可推进，剩余计算继续执行。没有证据时，阻塞推进，学生仍可留言或问概念。
2. **两个逻辑场景先跑通。** 前台配置短、低延迟，引导与插问优先。后台按题目实际难度分配较强推理和验证。同一模型先做对照。第二型号用于可证的速度/准确性收益，第二供应商用于验证过的故障或配额隔离。
3. **保持一个教学内核。** 同一学生动作在文字、照片和高难度大题中遵循相同的状态与检索规则。可分段、可预测数学依赖、可提前准备证据。后续教学动作由每轮实际学生反应产生。
4. **正确性、交互和视觉分别验证。** 教材片段与批准图关系提供可追溯的依据。数学断言由可执行检查和独立审查给出置信边界。圈画与动态图在真实浏览器中证明可操作，视觉模型补查图像理解、排版和图形关系。

### 检索与证据范围

本轮实际使用 Exa 做 17 次分主题搜索，返回 129 条候选，按 URL 尾斜杠归一去重后为 123 个链接。正文引用经匹配且复核的产品文档、论文、技术规范和工程经验。公开材料用于比较做法，Mathesis 的运行时、当前数据与延迟另由现有代码调查及未来隔离实测确定。当前会话工具和插件检索未找到可调用的 DeepSeek 搜索 MCP。DeepSeek API 能力由 Exa 检索并阅读其官方文档，原稿中的“MCP 已实测”类结论不在本轮证据范围。[DeepSeek Search & Fetch](https://api-docs.deepseek.com/guides/search/) · [DeepSeek Web Tools](https://api-docs.deepseek.com/guides/web_tools/)

## 2. 产品和教学研究

| 参照 | 可核实的行为或研究设计 | 对 Mathesis 的影响 | 来源 |
|---|---|---|---|
| ChatGPT Study Mode | 连续问答、分层提示、反思和按需使用上传材料。发布文档同时提到早期提示驱动可能产生不一致 | 前台一次聚焦一个认知任务。系统需有真实目标状态、披露校验及可恢复的原题位置 | [产品发布](https://openai.com/index/chatgpt-study-mode/) · [使用说明](https://help.openai.com/en/articles/11780217-using-study-mode-in-chatgpt) |
| Khanmigo | 可用于辅导式交互，数学图示、图像或具体题目进入学生问答。该资料是功能/教学设计说明 | 上传图片和主动追问纳入验收，教学评审关心学生是否获得适时帮助与思考空间 | [工程与教学介绍](https://blog.khanacademy.org/how-we-built-ai-tutoring-tools/) · [上传图片说明](https://support.khanacademy.org/hc/en-us/articles/36868912022541-What-kind-of-images-can-I-upload-to-Khanmigo) |
| Photomath | 手机拍摄、识别公式并给机器生成的分步解法 | 拍照、题面校正和步骤可读性是输入侧参照。Mathesis 还需证明同一道题的下一步会随实际学生回应而变化 | [官方功能说明](https://support.google.com/photomath/answer/14328660?hl=en) |
| LearnLM | 按学生角色、学习内容与具体场景进行专家配对评价 | 设计“同题不同学生反应”的反事实对照，追踪模型是否诊断了当前误解、处理了插问和显式恢复 | [研究报告](https://arxiv.org/html/2412.16429v3/) |
| MathDial 与 MRBench | 有真实教学属性的对话题集与人标注的教学评价维度，便于评价误解识别、教学支架和后续策略 | 把判对、提供可用引导、避免泄题和恢复原目标分别打分。中文高中原题、教材和视觉行为使用本地金标 | [MathDial](https://aclanthology.org/2023.findings-emnlp.372/) · [MRBench](https://aclanthology.org/2025.naacl-long.57/) |
| 高中数学 AI 辅导现场实验与 Tutor CoPilot | 高中研究比较有不同教学约束的生成式辅导。Tutor CoPilot 评估 AI 给真人辅导员建议的效果 | 评价目标覆盖学生实际完成和理解数学，避免把答案显得丰富当教学成功。研究条件与当前独立 AI 导师有差异 | [Bastani 等](https://www.pnas.org/doi/10.1073/pnas.2422633122) · [Tutor CoPilot](https://arxiv.org/abs/2410.03017v2) |
| GeoGebra | 椭圆、焦点、切线等数学对象可以保持关系，动态图可随参数更新 | 把数学规格与可视对象绑定，浏览器检查拖动时的几何与读数，不只看截图是否像一道题 | [椭圆](https://geogebra.github.io/docs/manual/en/commands/Ellipse/) · [圆锥曲线命令](https://geogebra.github.io/docs/manual/en/Conic_Commands/) |

### 最接近的异步架构

**Ello** 的公开工程资料把实时 converser 和后台 planner 分开。在学生想或说的空档做慢推理，并记录不可变交互事件。它也对闭合题猜测响应后预生成分支。工程报告自己指出，猜测增加成本，可能出现教育判断失误。本项目采用空档并行和明确事件，预准备仅用于数学证据、检索和安全素材，在线决定学生动作。Ello 的目标场景是儿童语音实时辅导，报告中的亚秒数据不可用来设定项目当前延迟。[Ello 工程报告](https://www.ello.com/blog/teaching-a-child-in-1000-ms)

**DeepTutor** 的公开工作可参考个性化学习、不同内容来源与专门求解能力的组合。公开研究与仓库不足以为 Mathesis 的 SSR/SSE、断线重放和任务唯一性背书。**Asynchronous Reasoning** 指的是模型推理侧并行 token 流及计算缓存机制。现有 HTTP 模型 API 下上述实现依靠应用层的独立调用与持久状态，服务侧研究数字不进入本地性能报告。[DeepTutor](https://arxiv.org/html/2604.26962v1) · [开源仓库](https://github.com/HKUDS/DeepTutor/) · [Asynchronous Reasoning](https://arxiv.org/abs/2512.10931)

**路由与动作约束**可以借鉴常见 routing、parallelization 和 orchestrator-worker 结构。Mathesis 的动作空间小，且学生状态、泄题、权限和预算要求明确，用确定性状态提交器约束单轮模型决策，能让失败位置和测试边界可观察。[Anthropic 工程指南](https://www.anthropic.com/research/building-effective-agents)

## 3. 要不要两套 API 或两个解题模型

区分逻辑角色、型号、供应商和计费配额。使用一个供应商的快慢两个型号，仍可能共享限流与故障域。用同一个模型发两个并行请求，仍需要预留前台容量。变更 API 数量本身不改变读题后所需证据的准备速度。

| 架构 | 对用户等待的作用 | 代价和适用条件 | 结论 |
|---|---|---|---|
| 顺序求完整题，再发读题或引导 | 整题求解仍是首个动作的前置依赖 | 状态少，复杂题与速答冲突，学生插问给同步回合增加负担。仓库 A0 已有部分并行雏形，应按现状单独实测 | 此拓扑用于辨别首卡瓶颈 |
| A 同一型号，前台低思考、后台可升档，分任务预算与并发 | 首卡与后台重叠，优先发布当前目标证据 | 场景共同争用供应商配额，需要本地优先级、真实限流验证、依赖截止时间 | v3 起始基线 |
| B 快型号＋强推理型号 | 前台结构化动作和后台验证可各选更适合的模型 | 路由、输出协议、分发与观测多一维。需要同题对照检查成本及泄题、判答、证据正确性 | 以真实对照决定是否启用 |
| C 在 B 上采用独立供应商或配额 | 在限流、故障时保护可用的前台和后台能力 | 有网络、协议、数据许可、运维和结算开销，只有隔离实测才确定收益 | 供实验证明后的备选 |
| 每题两个模型并行解整题，或再引入第三裁判 | 可尝试提高难题外部一致性，慢候选、聚合和裁判增加尾延迟 | 重复支付输入输出，错误可能相关，第三模型仍需外部证据。仓库已有一次双全题失败案例 | 常规主路径采用数学验证。仅对难例有限验证确有需要的断言 |

在需要等待下一条数学证据时，任务造成的等待近似为 `max(0, t_当前目标证据就绪 - t_读题提交) + t_下一步校验和渲染`。优化顺序为去掉挡首卡的依赖，减少串行模型请求，缩短结构化动作，给前台预留资源，再针对后台升档。已有可核对的题干锚点时，可以直接生成安全的读题任务。记录 TTFT、可操作首卡和有效推进时间，分别测量状态提示和真实教学操作。[OpenAI 延迟指南](https://developers.openai.com/api/docs/guides/latency-optimization)

基线选择不表示性能已提高。用同一批文字/图题和同一教学 rubric 比较 A/B，背景知识与视觉入口固定。DAG 中单独记录失效任务、空答、provider 限流、语义校验失败、长输出和误推进。至少到验证过候选质量、实际成本与尾延迟后，才将 B/C 纳入默认配置。阈值、样本和 WIP 状态见[实施与视觉验收工作流](2026-11-27-guided-execution-visual-acceptance.md#5-模型选择与速度质量验收)。

### DeepSeek 与其他模型的真实能力约束

- DeepSeek 官方文档当前列出 `deepseek-flash` 与 `deepseek-v4-pro`。官方 Vision 文档明确 Flash 支持图像输入。配置在代理网关的旧模型别名、账户和协议兼容性需要单独实测。图题输入试印刷、手写、标注截图及坏图。长复杂题对比不同 thinking 档与输出上限时固定输入。模型资料与价格会更新，实验留 model ID、实际版本及响应字段。[模型与价格](https://api-docs.deepseek.com/quick_start/pricing/) · [Vision](https://api-docs.deepseek.com/guides/vision/)
- Chat Completions、Anthropic 兼容和 Responses 的思考参数不同。DeepSeek 兼容层可有独立 `reasoning_content`，携带工具的思考调用可能要求在该次会话的工具回合回送其内容。留在服务端协议处理的临时内存，在前台状态中只展示真实的工作阶段。部分代理端点可能忽略 thinking 选项或换用其他模型，能力探针必须先于路由配置调整。[Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/) · [Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/)
- JSON mode 有空内容或 token 上限中途止出的可能，strict function schema 另有 Beta 协议/结构要求。确认字段格式只是第一层。还要验证题面来源、变量、依赖、答案范围和阶段披露，所有修复共享已有的绝对期限。上下文缓存可降低重复前缀成本，缓存命中需要从真实 usage 判断。[JSON Output](https://api-docs.deepseek.com/guides/json_mode/) · [Tool Calls](https://api-docs.deepseek.com/guides/tool_calls/) · [Context Caching](https://api-docs.deepseek.com/guides/kv_cache/)
- OpenAI Responses 的 `max_output_tokens` 同时覆盖推理与可见输出。Gemini 的思考控制也依模型世代有不同参数。前台动作的字数/字段上限、provider 总 token、业务总时长分别治理，按各协议做映射，不假定“思考 3000 + 正文 4000”通用可设。[OpenAI Reasoning](https://developers.openai.com/api/docs/guides/reasoning) · [Gemini Thinking](https://aistudio.google.com/docs/thinking)

## 4. 执行持久性与知识取证

| 问题 | 外部可复用机制 | 本项目落法 | 来源 |
|---|---|---|---|
| 建 session 后任务丢失 | 事务内记录业务和待处理任务；队列可能重复投递，需幂等消费 | 现有 DB Task 同事务登记。原子 claim、租约、取消和发布代际共用持久存储。保持通用任务路由内的底稿隔离 | [Transactional Outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html) · [PostgreSQL SELECT](https://www.postgresql.org/docs/current/sql-select.html) |
| 用户在后台运行时插入或恢复 | Temporal 的更新/信号和 durable execution，LangGraph 的 thread checkpoints/interrupts | 借鉴稳定 checkpoint、幂等与恢复语义。当前优先对现有 TutorSession/Task 建立归属、读写版本、短事务与前台状态转换。已有队列基线失效问题可用窄改动验证 | [Temporal 消息机制](https://docs.temporal.io/handling-messages) · [LangGraph 中断](https://docs.langchain.com/oss/python/langgraph/interrupts) |
| 断线重连 | SSE 的 Last-Event-ID 是恢复游标；Redis Streams 提供可持久/消费组的事件存储接口 | 首版用真实快照恢复，保留现有聊天 SSE。若采用事件增量重放，持久化 event ID、处理断档和去重。Redis 流/通知是可选传输层 | [WHATWG SSE](https://html.spec.whatwg.org/multipage/server-sent-events.html) · [Redis Streams](https://redis.io/docs/latest/develop/data-types/streams/) |
| 每步知识且延迟可控 | 混合检索结合词法与向量，GraphRAG 局部检索结合图实体和源文档 | 保留现有 lexical/vector 和 approved KG。按当前目标、学生意图和资料权限取局部上下文。缓存结构化证据，日志明确刷新/命中/不足 | [Azure Hybrid Search](https://learn.microsoft.com/en-us/azure/search/hybrid-search-overview) · [GraphRAG Local Search](https://microsoft.github.io/graphrag/query/local_search/) |
| 知识图与推理互动 | KG-RAR 等研究探查多跳推理中的局部图检索和筛选 | 借鉴按决策取局部关系。每个真正知识动作做证据准入，缓存可复用，问题变化要重新评估。用实库检验中文学段词汇与路径覆盖 | [KG-RAR](https://arxiv.org/abs/2503.01642) |
| 图形正确与视觉可靠 | Playwright 隔离上下文及比较快照，可用 trace 回看交互。视觉模型有空间定位、图表理解限制 | 截图、真实交互、事件、独立几何真值四证合看。视觉模型复核标注/遮挡，不能批准数学命题 | [Playwright 隔离](https://playwright.dev/docs/browser-contexts) · [视觉比较](https://playwright.dev/docs/test-snapshots) · [Trace](https://playwright.dev/docs/trace-viewer) · [视觉能力限制](https://developers.openai.com/api/docs/guides/images-vision) · [SymPy 椭圆](https://docs.sympy.org/latest/modules/geometry/ellipses.html) |

## 5. 对两篇旧方案与当前代码的审查

旧方案为[底层 v2](2026-11-27-guided-agent-platform-design-v2.md)和[scaling](2026-11-27-guided-scaling-design.md)。下表按改变产品行为的优先级呈现。代码行号来自本轮本地工作面，实施前按目标符号复核。Git 基线为 `fa4aed6e7879619d6c343f767166f9c9474fb330`，学生工作区含其他未提交改动。仓库事实来源为源码和历史证据，当前 DB 资源与运行结果另需采证。

| 优先级 | 原稿及工作面证据 | v3 修订 |
|---|---|---|
| P0 | scaling §4.1–4.3 生成 PartPlan 与全程 `plan.steps`，与 v2 §2–3 的动态决策冲突。既有 `socratic_solver/main.py` 多处按 `current_step` 读取预写断言和动作材料 | Keep 现入口、已发生的交互历史与工具。Adapt 为在线单次 Move，目标和内部数学证据有结构，严禁索引预写教学 |
| P0 | scaling 只检查分段 JSON 格式；v2 只说下段继承。不核验是否遗漏某一小问、错误定义域或未消费的 carry_context | 按题面锚点、源/目标 ID、依赖和真实使用审计。分段语义错误将阻断桥接。两问不能被预算或格式失败随意缩成一问 |
| P0 | solver `main.py:306–362,479–486,548–595` 已有前台读题安排。题意解析和一次 RAG 会挡首卡。进程内任务在输出 reading 之后才启动，断流有孤儿窗口 | 首个安全可操作材料与后台任务错开耗时，同库事务登记，可重启恢复，至少一次认领与至多一次有效结果提交 |
| P0 | `main.py:608–628,674–698,853–873` 写回缺少代际谓词，后台失败可能污染前台，等待截止可能重复 | 前台回合版本独立于后台代际。真实并发、取消、重试及旧 worker 迟到写必须负测 |
| P0 | `main.py:2001–2054,3417–3677` 自由输入可能先等求解、判答和写计数。`useChat.js:440` 流中早退。原稿未覆盖持续问题与 ready 同时到达 | 插问先受理，混合和低置信分流，checkpoint 冻结后只可显式恢复。后台工作期间输入仍可发，等待与暂停真实可恢复 |
| P0 | `main.py:2553–2593` 圈画判定只将选区数量交给视觉模型。`AnnotateCanvas.vue:193–253` 已产出 bbox，但相对容器，仍需校验与图像内容坐标映射 | 保留圈画，规范输入坐标、实际传图与位置，按同图同框数的正负对照验收 |
| P0 | `agent_router.py:1503–1506,1591–1596` 可透传思考/附加字段；`task_router.py:47–63,120–193` 可公开 Task 内容。图形新字段若只靠 CSS 控制会泄题 | 公开快照和历史、任务范围及图层协议白名单。核对网络载荷、快照、持久化和 UI |
| P1 | v2 和 scaling 同时混用“步、回合、每段”预算。`policy.py` 与 `main.py:8216–8217` 只对超拆分做记录 | 一个计费单位与配置表，前置预留桥接和结尾，未证事项明确标出。按目标终止非生产性重复教学 |
| P1 | v2 每步检索缺少缓存预算。`main.py:5097–5155` 现有引用按步号缓存并容许空；`backtrack.py:425–506` 可能只有两层或中间缺来源 | 使用本轮实时目标/学生概念做有界检索。验证路径真实连续，记录命中及低覆盖。能力不足的例子按降级评估 |
| P1 | `main.py:8134–8141` 历史注释记录一个双模型全题＋裁判方案的慢例，简单题 217.8 秒且降级。`main.py:8196–8217` 当前单路的可解析产物也显式标为未验证 | 将旧慢例作为设计反证，实模仍用统一 workload 重新测。后台按目标验证关键公式和定义域 |
| P1 | `providers/router.py` 已支持 guided 场景、备选端点和错误审计，`providers/deepseek.py` 存在兼容代理协议和思考内容处理分支 | 用既有网关新增场景预算。探测实际 endpoint，确保新引导链严格丢弃任何原始推理，避免兼容回退将其当正文 |
| P1 | 两原稿同登录上下文多页验收。`frontend/playwright.config.ts` 默认 mock，部分 V4 证据重复。图形合格缺数值与域的可靠 oracle | 每 lane 隔离账户、context 与 session，真实 Playwright 模式与独立截图/trace。最终原题最后手动实测。公开镜像对照第一象限与取等条件 |

## 6. 可追踪的决策和未核实项

- 继续沿用现有产品与任务基座。数据是否充足、实际可用配额、当前 UI 性能和新的最优配置都是待测项。任务生命周期改动包含不重跑已提交学习记录的约束。
- 已逐张核实同期归档的三道图片题，内容为双曲线、正三棱柱和有放回抽球，可用于回归。两份方案未附用户最后指定大题的原件。已定位公开的 2014 浙江理科数学第 21 题，题面含第一象限条件。G0 需确认用户原题资产，同题公共镜像用于数学诊断。[三道图片题档案](../plans/2026-11-21-guided-solving-cases.md) · [公开真题归档](https://gaokaowiki.com/math/%E7%9C%9F%E9%A2%98/%E6%B5%99%E6%B1%9F/2014/q21/)
- 本轮审查结果用于方案与实施指令。所有用户链路、浏览器验收、模型 A/B、知识覆盖以及目标模型可用性仍按[验收工作流](2026-11-27-guided-execution-visual-acceptance.md)实测。
