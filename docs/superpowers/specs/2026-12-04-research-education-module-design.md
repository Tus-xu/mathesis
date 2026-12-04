# 科研端「教育科研」模块设计（原型基线）

- 日期：2026-12-04
- 状态：**原型基线已批准（2026-12-04）**；生产接入未开始
- 范围：科研端新增第三个一级模块「教育科研」，先交付可交互 HTML 原型与注入数据；生产接入另立计划。
- 生产接入计划：`docs/superpowers/plans/2026-12-04-education-research-integration.md`

## 1. 为什么做

科研端现在只有阅读、写作两个 LaTeX/论文工作台，缺少“数学教育垂直平台”的科研身份，也没有把平台学情变成可审阅教学知识的闭环。本模块只做三件事：**数据集快照、AI 辅助分析看板、科研成果反哺**；不重构 READ/WRITE。

## 2. 目标 / 非目标

**目标**

- 在同一个 Research Project 内完成：选数据 → 分析 → AI 解读 → 形成发现 → 知识包 → 审核 → 发布 → 消费预览。
- 复用科研端壳、项目上下文和同一个 Research Agent，不新建第二套 Agent。
- 视觉与科研端一致，吸收学生端靛蓝渐变；原型可离线双击打开。

**非目标**

- 不做通用 BI、Notebook、流程引擎、会议/经费/绩效等 §77 明确禁止的领域。
- 不写学生端/教师端业务库，不直接写知识库，不自动发布。
- 原型不显示“模拟数据”标识（按产品要求），但原型文件与本文档必须标明数据为注入数据；生产验收不得把原型数据当作真实证据。

**反目标**

- 伪造成真实统计、真实引用或教材出处。
- 无样本量、无方法说明、把相关性说成因果、把 BKT-lite 说成标准 BKT。

## 3. 已核实事实（决定设计）

### 3.1 数据家底

| 来源 | 真实数据 | 空表/不可用 |
|---|---|---|
| `math_arena`（学生主库） | 21 用户、305 知识点、883 课标概念、1484 条课标先修边、793 教材切片、64 个引导会话、1907 条消息、797 条情景记忆 | `mastery_records`、`mastery_snapshots`、`error_records`、`quizzes`、`submissions`、`assignments`、`learning_events`、`events` 全为 0 |
| `math_arena_journey`（Journey 验收库） | 20 条 journey、4 条作答、3 条错题、8 条学习事件、980 道题库 | 属于验收/演示数据，不是长期真实学情 |
| `teacher_platform` | 16 个备课会话、831 个事件、14 份教案、14 份 PPT、206 次 AI 调用 | 班级只有 3 条种子（无学生名册）；课堂、作业、批改、学情画像全为 0；不能作为学情数据源 |

结论：**当前无法做真实匿名学情统计**。原型用注入数据展示完整产品形态；生产接入前必须先补齐 `mastery/error/submission/learning_events` 的真实写入与跨周积累，并新增 `user_id → 匿名 subject_id` 映射与自由文本脱敏。

### 3.2 知识库与反哺

- 可检索内容只来自 `knowledge_docs + chunks`；`chunks.embedding` 固定 **1024 维**，教师端 768 维索引禁止交叉写。
- `knowledge_docs.status` 是入库生命周期（`pending→parsing→ready|failed`），不是审核态；RAG 不按它过滤。**不能用 `status=pending` 当草稿门。**
- 没有“候选成果 → 审核 → 发布”的现成服务；`chunk_topic_links` 有 `candidate/approved/rejected`，只有 `approved` 被 RAG 消费，但无审核接口/审核人/审计表。
- 科研成果必须经 **8000** 写入知识库；8300 没有 KB 写入口。禁止伪造 `source_type=textbook`、`source_kind=TEXTBOOK`、`book_name/volume/section`。
- 学生/教师消费链路目前只吃 `TEXTBOOK,CURRICULUM_STANDARD`，引用标签默认“教材”；接入科研成果必须同步扩展 `source_kind`、标签和 RAG 过滤。

### 3.3 契约与视觉冲突（需定向修订）

- `RESEARCH_PRODUCT_CONTRACT.md` §3 规定一级工作空间只有阅读/写作；§77 禁止“复杂数据分析工作台”。
- `VISUAL-SPEC.md` §7 禁止大渐变、彩色 Dashboard 首页、>10px 通用圆角。
- 运行时代码主色已是 `#4F46E5`（`research-tokens.css:15`），文档里的 `#0A6CFE` 是漂移值；学生端渐变为 `#4F46E5 → #7C3AED → #06B6D4`。

**本设计主张的定向修订**：把「教育科研」定义为一个**有边界的教育研究工作区**（三件事：数据集、分析、成果），不是通用 BI；视觉上只允许教育科研区使用低饱和靛蓝渐变背景与紧凑图表，仍禁止彩色 Dashboard 首页/玻璃拟态/大圆角。该修订需要产品负责人明确批准。

## 4. 方案选择

| 方案 | 判断 |
|---|---|
| A. 直接在 `ResearchWorkspaceShell` 加第三个 `v-if` 分支 | 否决：现有壳是 `read / else(write)` 二元结构，第三值会落入 WRITE 分支；要改路径判定、body class、grid、panel store、Agent 子组件等十余处，回归风险高 |
| **B. 独立 `EducationWorkspace` 路由与组件，复用 `GlobalHeader`、`ResearchAgentPanel`、tokens** | **采用**：不碰 READ/WRITE 内部；仍是一个一级模块；项目上下文和 Agent 复用；路由 `/research-workspace/:projectId/education` |
| C. 挂在 READ 右栏/项目页的轻量面板 | 否决：撑不起“第三个一级模块”，也无法承载数据集/审核/发布流程 |

实现口径：新增 `research-workspace/education/` 组件树；`GlobalHeader` 的三段切换加第三项；`WorkspaceMode` 扩展第三值（后端 recent 用短 slug `edu`，避开 `String(8)` 限制）；landing 增加第三入口卡与项目卡动作。

## 5. 信息架构与三条链路

```
项目
└─ 教育科研
   ├─ 研究概览（默认）
   ├─ 数据集（快照 / 数据字典 / 预览）
   ├─ 数据分析（分析构建器 / 图表 / AI 解读 / 保存为发现）
   └─ 科研成果（发现 / 知识包 / 审核 / 发布 / 消费预览）
```

1. **数据集**：选择快照 → 看样本量、时间窗、变量字典 → “用此快照创建分析”。
2. **分析**：选分析类型（掌握度 / 错误分布 / 学习轨迹 / 前置缺口）→ 运行 → 图表 + AI 解读 + 局限说明 → “保存为发现”。
3. **反哺**：发现 → 知识包（结论/证据/适用范围/教学建议/局限）→ 审核清单 → 发布 → 学生/教师消费预览。

## 6. 页面与原型交互

- **概览**：研究问题输入、快照统计（学生数/作答数/知识点/发现数）、4 个紧凑图表（掌握度条形、错误类型环形/堆叠、12 周趋势、前置缺口列表）、Agent 观察卡。
- **数据集**：快照列表、当前快照详情、变量字典表、聚合预览表、“创建分析”。
- **分析**：分析类型切换、筛选（年级/知识模块/时间）、运行按钮（分阶段进度）、图表、AI 解读卡、“保存为发现”。
- **成果**：发现列表（草稿/审核中/已发布）、知识包详情、审核清单（真实性/数学正确性/教学适用性）、发布按钮、消费预览（学生知识卡/教师备课参考）。
- **右栏 Agent**：预设「解读当前分析」「提出研究假设」「检查样本与偏差」「整理为成果知识包」；自由输入；回复为结构化卡片，不展示 chain-of-thought。

原型所有交互必须真实改变界面状态（切换、筛选、运行、保存、审核、发布、toast），不做“点了没反应”的装饰。

## 7. 数据与接口（原型注入 / 生产提案）

**原型**：单文件 HTML 内注入一套结构对齐真实字段的数据（匿名快照、`kp_code`、`error_type`、时间、样本量）；界面不出现“模拟数据”字样，按产品要求保持真实观感；文件头/README 标注 prototype + injected data。

**生产提案**（不在本阶段实现）：

- 8000 负责匿名聚合与脱敏（只读学生库，返回聚合数字），8300 只存研究快照/分析/成果；科研成果发布由 8000 写入 `knowledge_docs + chunks`。
- 建议表：`edu_dataset_snapshot`、`edu_analysis_run`、`edu_finding`、`edu_knowledge_pack`、`edu_review_record`（均挂 project/tenant）。
- 建议端点（经 8000 网关）：`/projects/{id}/edu/datasets`、`/edu/analyses`、`/edu/findings`、`/edu/knowledge-packs`、`/edu/knowledge-packs/{id}/submit-review`、`/publish`、`/consumption-preview`。
- 硬约束：只返回聚合值；小样本抑制；不返回手机号/昵称/姓名/学校；不写原始学生行；embedding 1024；发布需审核记录。

## 8. AI Agent 行为

- 上下文：数据集 schema、聚合统计、样本量、当前项目/论文/笔记；不含原始 PII。
- 输出：`kind / status / summary / findings / evidence / limitations / actions` 结构化结果；图表引用真实分析结果；不伪造 citation。
- 用户确认后才创建发现或知识包；不静默写入。

## 9. 反哺与审核

知识包必须包含：结论、证据（分析运行/引用）、适用范围、教学建议、局限。审核清单三项：真实性、数学正确性、教学适用性。发布走 8000 的知识库写入通道，带 `source_type` 非 textbook、`source_kind=RESEARCH_OUTPUT`、可回溯 evidence；消费侧先只对科研/管理检索台开放，学生/教师消费作为第二阶段，需扩展 `source_kind` 映射与标签。

## 10. 视觉基线

- 继承科研端：`--rw-primary #4F46E5`、`#F8FAFC` 底、`#0F172A/#334155/#94A3B8` 文本、`#E2E8F0` 边框、13px 正文、12/16px 圆角、轻阴影。
- 教育科研区：低饱和靛蓝渐变氛围底（学生端 `#4F46E5→#7C3AED→#06B6D4` 的低透明度版本）+ 白色数据卡 + 紧凑 SVG 图表；渐变只用于氛围、主 CTA、品牌标，不做彩色 Dashboard 首页。
- 不复制学生端首页的大 Hero/彩色卡片；不出现参数表单、模型名、top-k、embedding 等内部词。

## 11. 原型交付与验收

- 交付：`docs/research-workspace/prototypes/education-research-v1.html`，单文件、无 CDN、hash 路由、双击可开。
- 验收：四个视图可切换；数据集选择改变统计；运行分析有真实阶段进度并产出图表；保存发现/提交审核/发布有状态变化；Agent 预设与自由输入有结构化回复；视觉与科研壳一致；控制台无错误。
- 诚实性：原型数据为注入数据，文件头/本文档标注；生产接入前不得把原型数据当真实证据；发布链路必须保留审核门与来源。

### 11.1 原型基线 v1（已批准 2026-12-04）

- 文件：`docs/research-workspace/prototypes/education-research-v1.html`
- SHA256：`7efcc0cd33efaf37fddc398cc4fcc9589f9afa59362d4b31bdb2217adb33b8e1`
- 大小：115,340 bytes；单文件、无外部网络依赖、双击可开。
- 验证：真实 Chrome，1672×941 与 1440×900；研究概览 / 数据集 / 数据分析 / 科研成果 / 研究设置切换正常；快照切换、分析运行、保存发现、提交审核、发布、消费预览、Agent 预设与自由输入均能改变状态；console 0 error。
- 冻结规则：后续视觉/交互改动需新增版本号（v2）或在本节记录明确的变更说明；本文件作为当前视觉与交互基线。
- 数据：注入数据；界面按产品要求不显示“模拟数据”标识；来源记录在 HTML 文件头、`prototypes/README.md` 与本文档。生产接入前不得把原型数字当作真实学情或研究证据。

## 12. 需要批准

1. 批准新增第三个一级模块「教育科研」，并按 §3.3 对产品契约与视觉规范做定向修订。
2. 批准本阶段只做 HTML 原型 + 注入数据；界面不显示“模拟数据”标识，但原型文件与设计文档标注数据来源。
3. 批准原型范围就按四个视图 + 右栏 Agent 做，不扩展成通用 BI。
