# 教师端备课中心 · 学生端视觉统一与真工具重构设计

- 日期：2026-12-03
- 状态：待人工批准
- 基线：`main@0f1e59f`（PR #4 / #5 已合并）
- 目标分支：`feat/teacher-prep-student-aligned`（批准后从 `main` 新建，独立 worktree）

## 1. 意图与为什么

教师端备课中心已经有真实的备课、课件、教案、证据与发布链路，但前端呈现仍然是旧的后台式首页：平白底、顶部单行输入、四张白卡、右侧蓝色高饱和侧栏；进入会话后的 Studio 又混用三套色板，出现“当前范围”漂浮错位、AI 头像不统一、右下浮动件遮挡面板等问题。与此同时，右下角的绘图台是真实能力却被路由矩阵隐藏、新版 Studio 也不接插入事件；教材库在生产环境直接是 mock 被关闭后的空壳；两个 AI 入口与 Studio 对话语义重复。

学生端已经是“轻、软、彩、圆”的消费级学习产品：ambient 光斑渐变、34px 问候、柔彩入口卡、底部大 composer、白色胶囊 chips、统一 π 品牌。教师端需要向这套视觉语言靠拢，但不能复制学生端的 Shell、导航、身份与对话状态机。

本次重构要同时解决“看起来像两个产品”和“右下工具是空壳/插不进 PPT”两类问题：视觉统一不是换色，而是把首页、工作台、AI 对话、绘图、教材库串成一条真实的备课路径。

## 2. 目标、非目标、反目标

### 目标

1. 教师端首页改成学生端式入口：问候 + 大标题 + 柔彩入口卡 + 真实最近备课 + 底部大 composer + 建议 chips；提交后平滑进入 Studio，保留首条消息、班级与附件。
2. 统一教师端视觉语言：品牌 π、indigo/violet/cyan token、ambient 光斑、白色卡片、20–22px 圆角、统一 AI 头像、统一消息/页签/按钮层级；修复“当前范围”错位与双层头带。
3. 右下只保留两个真实工具：数学绘图、教材库；删除首页“AI 备课助手”胶囊与 Dock 的 AI 主球（备课域），AI 只保留 Studio 对话。
4. 绘图台真正可用：函数/自由/几何/几何导演/手绘模式；在 Studio 的 PPT 页与新版 PPT 编辑器中常驻入口；画完可插入当前页，也可作为图片发给 AI 对话；插入刷新后仍在。
5. 教材库真正接入：教师 768 教材切片只读 + 8000 的 1024 知识库/知识图谱（883 curriculum topics、1484 先修边）；显示真实 citation/locator；可引用到对话、查看原文与先修路径。
6. 全链路真实浏览器验收：1440/1280/800；无 console error / 无 HTTP≥400；关键操作有截图与状态变化。

### 非目标

- 不复制学生端 `V4Layout`、学生导航、学生对话历史、学生身份守卫或 `useChat` 状态机。
- 不新建第二套知识库、第二套 RAG、第二套知识图谱；不跨 768/1024 写索引。
- 不把 PPT 改成自由画布；本轮仍使用语义化 `SlideElement` + `slide.assets`，不做任意多图叠层编辑器。
- 不接入 8000 两阶段课堂审批、不做移动端原生、不做多用户协作。
- 不修改学生端正在开发的分支或未提交现场；不复用 `--ma-*` / `--re-*` 旧 token。
- 不用 mock 数据填充教材库、不用假进度或假引用。

### 反目标

- “只换颜色，工具还是空壳”——不满足本次目标。
- “为了像学生端，把教师导航/课堂/身份全部搬到学生壳”——破坏三端边界。
- “给绘图加一个按钮，但插入仍靠暂存”——不满足真实使用。
- “教材库再接一套静态 JSON 或前端自造 citation”——违反知识地基规则。

## 3. 约束

### 仓库与协作

- 从 `main@0f1e59f` 新建分支，在独立 worktree 开发；不切换、不提交学生端正在使用的分支。
- 不覆盖 `services/api/**`、`frontend/src/components/chat/**` 等学生端未提交改动；本设计只改教师端命名空间、教师 Shell 与必要的共享基础能力。
- 原子提交，禁止 `git add .`；提交前做 secret scan。

### 前端

- 备课中心样式只使用 `--pc-*` 命名空间；不在备课域引用 `--ma-*` / `--re-*` / `--tv3-*`（Shell 的 `--tv3-*` 仍由外框维护，备课内容不直接消费）。
- 保留真实能力与 e2e 选择器：`.pc-home__nl-input`、`.pc-home__nl-send`、`.pc-home__class-btn`、`.pc-home__row`、四页签、发布/导出、附件/语音/引用、SSE。
- `SlidesView.vue`、`SlideCanvasV3.vue`、`types/teacherV3.ts` 等 FROZEN 兼容域不改；新版 PPT 只改 `features/teacher-prep-center/**` 与 `ppt_v2` 服务。
- 所有可见控件必须有真实 Trigger → State → Result → Persistence；失败要可见、可重试。

### 知识与绘图

- 教师 768 `textbook_chunks` 只读；8000 1024 `chunks/curriculum_topics/knowledge_points` 通过 BFF 读取；禁止跨库写向量。
- 教材事实只能来自授权切片；无命中显示“AI 概念解释（未匹配教材出处）”，禁止伪造 citation/page/chunk_id。
- 绘图复用 `DrawBoard`/`drawCore`，不建第二套绘图内核；PPT 插入复用 `slide.assets`、`add_asset`/`set_slide` patch 与 `teacher-assets` 存储。

### 验证

- `pnpm typecheck`、相关 `pnpm test`、`pnpm build`；教师平台/8200 相关 pytest。
- 真实浏览器 1440/1280/800 截图；至少覆盖首页、Studio、绘图插入、教材库引用、失败/空态；console/network 无新增错误。

## 4. 调研事实（设计依据）

### 视觉与运行时

- 学生端：body `#F8FAFC` + 三 ambient 光斑（indigo 10% / cyan 8% / violet 7%）；首页标题 34px/800，`.text-gradient` 三色；入口卡 150px、r22、180° 淡彩→白；composer 860px、r18、白底阴影。
- 教师首页：`.pc-home` 不透明 `#F6F8FB` 把外框 radial 渐变完全盖住；输入条 1176×56、r999、顶部；四卡固定四列，800 下卡片 122×364，标题单字竖排/截断。
- 教师 Studio：`.pc-studio` `#F4F7FA` 无渐变；列宽 703/477（1440）、600/420（1280）、552/0（800）；“当前范围”116×25 @ (232,783)，在白色输入条外；Dock 在 1440/1280 覆盖右栏底部约 60×118。
- 三套色板：`--pc-primary #2563eb`、`.pc-studio #5041e8`、组件写死 hex；学生端是 `#4f46e5/#7c3aed/#06b6d4`。
- “当前范围”由 `ChatComposer.vue` 渲染在 composer 卡外，`is-scope` 底色 `--pc-bg` 与页底相同；`×` line-height 偏上；未选页也显示“当前引用”。
- Studio 左侧对话头在卡外、右页签在卡内；AI 头像/空态/composer 星火四套形象；消息时间戳贴在助手气泡右下角。

### 浮动工具

- `TeacherCompanionDock` 有 AI 主球、📚资源、📐绘图；`prep/w/**` 未命中路由矩阵，工作台内绘图被隐藏；`TeacherV3Layout` 的 `drawTargetCtx` 只认精确 `/teacher-v3/prep`。
- 绘图 `DrawBoard` 是真实能力（fx/free/geom/hand/director），但新版 Studio 无 `tv3-companion-insert` 监听，插入只走 600ms 兜底暂存；旧 `SlidesView` 才接图。
- `ResourceCompanionPanel` 生产候选被 `VITE_USE_MOCK` 门控关闭，收藏/历史仅内存，B 站 iframe 为空；它是空壳。
- PrepHome 的“AI 备课助手”胶囊只聚焦输入；Dock AI 打开 Butler；两者重复。

### 知识与后端

- 教师 768：`textbook_sources` 6、`sections` 115、`chunks` 793 真实；`knowledge_chunks`/`kp_nodes` 为空；`textbook_v2` 检索仍以 lexical 为主。
- 8000 1024：`curriculum_topics` 883、`curriculum_prerequisites` 1484、`curriculum_topic_links` 408、`knowledge_points` 305；已有 `POST /api/kb/retrieve` 允许 teacher scope；`curriculum_prereq_paths`/`kp_graph.prereq_paths` 已实现但无教师 HTTP 端点。
- 教师端当前无 KG/课标链路；`teacher_evidence.py` 只用 768 Retriever 的 `kp_graph/curriculum/...` 集合，且部分集合为空。
- 新 deck 支持 `slide.assets`、`add_asset` + `set_slide` patch、`teacher-assets`、`_inline_assets`；缺 `画布 PNG → teacher-assets → AssetRef` 上传接口，缺 `DeckPane` 绘图入口与插入监听。
- 旧 V3 image/draw_recipe 只存在 FROZEN `SlidesView`；新版 deck 的 `SlideElement` 无 image role，本轮不改渲染契约。

## 5. 方案比较

### A. 只换皮

改 token/Logo/背景/composer，保留旧首页结构与空壳资源台。风险最低，但第 3 点（绘图/教材库真实使用）无法满足，且“当前范围”/Dock 遮挡仍存在。放弃。

### B. 学生化备课中心 + 真工具（采用）

保持教师 Shell 的 DOM/导航/路由，只统一品牌、token、背景与页面视觉；首页重排为学生式 hero + 底部 composer；Studio 统一卡片/头像/页签；右下只保留绘图/教材库并接真实数据；新增最小后端适配（deck 资产上传、KB/KG BFF）。它同时满足视觉统一和真实能力，风险集中在 Shell 全局样式与知识/绘图接口。

### C. 全盘复用学生 Shell

直接使用 `V4Layout`/学生首页/`useChat`，视觉最快一致，但会把学生导航、身份、对话历史与状态机带进教师端，违反单 Shell、三端边界与权限规则。放弃。

## 6. 设计

### 6.1 视觉系统

在 `features/teacher-prep-center/tokens/prep.css` 增加并收敛：

```text
--pc-page-bg: #F7F9FF
--pc-primary: #4F46E5
--pc-primary-bright: #6366F1
--pc-primary-hover: #4338CA
--pc-accent: #06B6D4
--pc-violet: #7C3AED
--pc-text: #0F172A
--pc-text-muted: #64748B
--pc-text-faint: #94A3B8
--pc-line: #E2E8F0
--pc-surface: #FFFFFF
--pc-surface-glass: rgba(255,255,255,.86)
--pc-radius-card: 18px
--pc-radius-panel: 20px
--pc-radius-full: 999px
--pc-shadow-card: 0 1px 3px rgba(15,23,42,.06)
--pc-shadow-float: 0 10px 30px rgba(16,24,40,.06)
--pc-ambient-indigo: rgba(99,102,241,.10)
--pc-ambient-cyan: rgba(6,182,212,.08)
--pc-ambient-violet: rgba(124,58,237,.07)
```

- 删除 `.pc-studio` 独立紫蓝子色板；`--pc-studio-*` 改为 `--pc-*` 别名，组件禁止写死 hex。
- 页面底：`--pc-page-bg` + 三个 fixed/absolute 光斑（420/380/460px，blur 70–80），不遮挡交互；卡片使用 `--pc-surface`，不再用不透明页面底盖住光斑。
- 品牌：π 标 32–34px、r9–10、135° `#4F46E5 → #7C3AED → #06B6D4`；文字“智学数研”，副标“教师端”用浅靛胶囊；删除“教师工作台/智学数研·AI 备课教学”双行副标题。
- AI 形象：统一 32px 圆角方标（π 或简洁 spark SVG）+ 品牌渐变；消息头像、空态、composer、Dock 共用同一组件；不再用蓝底白星/紫青渐变/紫方三套。
- 字号：34（hero）/26（页标题）/18（区标题）/14（正文）/12（元信息）；8px 栅格；消息正文 ≥13.5px。

### 6.2 教师 Shell

- 仅改 `TeacherV3Layout.vue` 的品牌区、顶栏、侧栏视觉与 `teacher-v3.css` 的 token；不改 DOM 结构、导航项、路由、任务/用户菜单。
- 侧栏：背景 `rgba(255,255,255,.72)` + 右侧发丝线；active 从高饱和蓝青渐变改为 `--tv3-primary-soft` 底 + `--tv3-primary` 字，左侧 3px 靛蓝指示条；宽度保持 216，图标/字号不变。
- 顶栏：背景 `rgba(255,255,255,.78)` + blur；品牌 π；任务/用户保留。备课首页进入后顶栏不再重复首页大标题（以 `isPrepHome` 作用域隐藏重复标题），Studio 仍显示“备课工作台 + 课程”。
- 背景：Shell 增加 ambient 光斑层（pointer-events:none），备课内容透明；其他教师页面只获得品牌/token/光斑的轻量统一，不做布局重排。
- 视觉回归：1440/1280/800 抽检题库、课堂、资源页，确认没有可读性回归。

### 6.3 首页

目标结构：

```text
[平台 Shell：π 智学数研 | 教师端]
  [内容区 1180，透明]
    下午好，林老师 👋
    今天想准备什么数学课？        ← “数学课”三色渐变
    描述主题/选教材/传资料，AI 帮你把备课、课件、教案串起来   ← 副标题
    [从教材开始] [从已有教案] [从已有 PPT] [备课历史]   ← 2×2/4 列柔彩卡
    最近备课 [N]                                       ← 真实 sessions
    [建议 chips：按当前班级/最近教材/常青问题]
    ┌ 大 composer：班级 · 附件 · 数学图形 · 发送 ┐ ← 底部固定
```

> 首页 composer 支持文本、班级与附件；教材引用/知识库引用在 Studio 输入框提供（首页尚无会话上下文）。

- 首页最大宽 1180；hero 34px/800；入口卡 150–220px、r22、180° 淡彩→白；最近列表最多 3–5 条，保留“查看全部”。
- 入口卡 800 下改 2×2（或单列），禁止固定四列；卡片标题/描述必须换行，不竖排。
- **“从教材开始”不是 prefill 空按钮**：打开真实 `TextbookPicker`（`GET /textbooks` → `/textbooks/{id}/sections`，并显示知识点/KG 入口）；选中章节后创建会话并调用既有 `pickSection` 结构化选择（`textbook_id/section_id`），进入 Studio；与教材库面板共用同一数据源。
- Composer：860px 最大宽、r18、白底、`--pc-shadow-float`；首行 scope/班级 chip，第二行 textarea（15px/min 52），底部附件/数学图形/引用/发送；建议 chips 置于 composer 上方。
- 保留 `.pc-home__nl-input`、`.pc-home__nl-send`、`.pc-home__class-btn`、`.pc-home__row` 选择器，仅改布局/样式，保证既有 e2e 可用。
- 提交：沿用 `createFromMessage`；提交后显示“正在建立备课会话”轻量过渡，成功 `router.push('/prep/w/{id}/classroom')`；首条消息由服务端快照渲染，不在客户端重复注入；附件/班级/输入内容随请求保存。
- 删除 PrepHome 右下“AI 备课助手”胶囊；不再提供第二个 AI 入口。

### 6.4 Studio

```text
[备课工作台 + 课程 · 任务/用户]
[对话 2] [资料] [历史]                  ← 单行工具带
┌ 左对话卡（单头带） ─────────────┐  ┌ 右成果卡（4 页签） ─────┐
│ AI 备课对话 / 当前课程          │  │ PPT 课件 教案 教学设计 教材依据 │
│ 消息流（统一头像/气泡/时间）     │  │ 真实页/教案/流程/证据          │
│ ┌ scope chip + 输入卡 ───────┐ │  │                              │
│ └────────────────────────────┘ │  └──────────────────────────────┘
└────────────────────────────────┘
```

- 左右栏统一 16–18px 白卡、同 48px 头带、同 1px 发丝线；右栏 `clamp(380px, 36%, 520px)`；≤1280 drawer，≤900 全宽抽屉。
- 左列“头 + 流 + composer”同卡；删除卡外 slim 头；右页签在卡内但首行基线与左头对齐。
- “当前范围/当前引用”移入 composer 首行 context row：高 24px、12px、`--pc-primary` on `--pc-primary-soft`、r999、带 chevron；未选页不显示“当前引用”；`×` 用 flex 对齐，line-height 1；删除重复 placeholder 规则。
- 页签 14px，正文 ≥13px，卡 padding 12–14；右侧内容不再挤在 468px 内。
- 用户气泡用柔和靛蓝（不是高饱和渐变）；助手白底 + 1px 线；时间戳与名称统一；AI 头像统一为 32px 品牌标。
- 清理死 CSS、重复阴影/边框；发布主按钮回归主色；footer/Dock 安全区按实际 Dock 宽度重算。

### 6.5 右下工具层

- 备课域只保留两个常驻工具：数学绘图、教材库；删除 PrepHome AI 胶囊；Dock 的 AI 主球在 `/prep/**` 隐藏（其他教师页保留既有 Butler，避免影响非备课业务）。
- 两个按钮：44px 白底圆钮、1px `#E6EAF3`、品牌色线性图标、hover 显示 12px label；间距 10px；右下 24px；Studio 右栏预留 64px 轨道，禁止覆盖面板/composer。
- 路由矩阵改为前缀匹配：`/teacher-v3/prep`、`/teacher-v3/prep/w/**`、`/teacher-v3/slides` 等都显示绘图；教材库在所有教师页可用（真实教材/知识库）。
- 800px：两个工具收为可展开的 44px 组，不遮挡 composer；必要时移到内容区右上，不压发送键。

### 6.6 绘图工作台

- 复用 `DrawBoard` 五模式与 `drawCore`；不新建绘图内核。
- 入口：
  - Dock 绘图按钮；
  - 新版 `DeckPane` 工具条的“绘图”按钮；
  - 目标上下文：当前 Studio PPT 页 / 当前编辑器页；未定位时显示“暂存”，不假装能插入。
- 完成动作：
  1. **插入当前页**：把画布导出为 PNG（SVG/dataURL → canvas rasterize）；上传 `POST /api/teacher-v3/artifacts/decks/{deck_id}/assets`；返回 `AssetRef`（TEACHER_UPLOAD、ACTIVE、`image/png`、sha256、≤4MB）；用 `add_asset` + `set_slide.assets` patch 直接插入当前页（替换该页首图资产，保留撤销）；刷新后 `fetchDeckAssetUrl` 仍可见。
  2. **发给 AI**：导出 PNG 作为聊天附件，附带预填“请把这张图插入第 N 页，并说明放置位置”；发送到 Studio 唯一 AI 对话；AI 回复后，附件卡提供“插入当前页”一键动作（复用同一资产/补丁），不伪造 AI 自动写入。
  3. **暂存/重开**：画一半关闭时存 stash；`draw_library` 保存记录（thumb 用短 key/缩略图，不塞 dataURL）；可从教材库/绘图台重开。
- 插入失败必须显式提示（权限/大小/格式/网络），保留画布；不静默丢弃。
- `math_object` 冲突：`SlideElements` 中 `mathObject` 优先于 `slide.assets`；若当前页已有参数化数学图，插入前必须提示“本页已有数学图形，插入绘图将替换本页图形（可撤销）”。确认后清空该页 `math_object` 并写入绘图资产；撤销恢复原 `math_object`/原 assets 引用。禁止静默清空或插入后不可见。
- 本轮限制：一页一个图片资产槽（`slide.assets` 首图），不做多图叠层/自由坐标；替换前显示确认/可撤销。

### 6.7 教材库

- 用新的 `TextbookLibraryPanel` 替换生产空壳 `ResourceCompanionPanel`（所有教师页统一使用真实教材库；删除 mock POOL）。
- 数据：
  - 教师 768 教材：`GET /textbooks`、`/textbooks/{id}/sections`、`/prep/conversations/{id}/textbook/view`；新增 8100 `GET /api/teacher-v3/textbook/search?q=`，复用 `textbook_v2.retrieval.provider` 的 `locate_sections` / lexical+768 能力，返回 section/locator/snippet；展示书名/版本/章节/页码/原文片段/真实 locator，不建第二索引。
  - 8000 1024 KB：8100 BFF `GET /api/teacher-v3/knowledge/search?q=&scope=` → 8000 `POST /api/kb/retrieve`（teacher scope），返回 chunk/text/locator/content_hash/来源；不跨库写。
  - KG：8100 BFF `GET /api/teacher-v3/knowledge/kg?topic_code=` → 8000 新增教师端点，复用 `kp_graph.prereq_paths` / `curriculum_prereq_paths`（只走 approved 边，带 `has_material`），返回知识点/先修路径/课标 code。
- 面板结构：搜索框 + 三个视图“教材 / 知识点 / 先修”；结果卡显示来源、章节、页码、引用；无命中显示“未匹配教材出处”，不生成假 citation。
- 动作：
  - “引用到对话”：把 citation 作为 composer 的引用 chip，发送后 AI 上下文带真实出处；
  - “查看原文”：打开教材切片阅读器（需要 session 时跳转当前会话，无 session 时使用 8100 教材阅读端点）；
  - “问 AI”：把 citation 摘要作为消息发送；
  - **不提供“加入备课依据”写按钮**：现有 evidence 是 context + blueprint 派生只读列表，没有安全的写入端点；本轮以“引用到对话/问 AI”落真实引用，禁止假写入。
- 首页/Studio 的教材引用入口复用同一面板；教材库不是独立知识库，只是知识地基的教师视图。

### 6.8 后端契约

#### Deck 绘图资产

`POST /api/teacher-v3/artifacts/decks/{deck_id}/assets`

- multipart `file`（PNG，≤4MB，magic bytes 校验，拒绝 SVG/HTML）；可选 `target_slide_id`、`source_ref`（`drawlib:<id>`）。
- 校验 deck 归属；`put_bytes("teacher-assets", "teacher-drawings/<deck>/<sha256>.png")`；创建 `ppt_v2_assets` 行（kind `TEACHER_UPLOAD`，rights `ACTIVE`，mime `image/png`，sha，size，source_ref）；返回 `AssetRef`。
- 前端随后调用既有 `/patches`：`add_asset` + `set_slide`（`assets: [asset_id]`），提案/直接 apply；保持 revision 乐观并发。
- 不在附件桶 `teacher-photos` 与 deck 桶之间混用；不把 presigned URL 回显到日志/响应。

#### 创建会话首条消息附件

- 扩展 `POST /api/teacher-v3/prep/conversations` 请求：在 `message/class_id/title` 之外接收 `attachments: [{object_key, mime_type, size_bytes, sha256, kind?}]`（前端先用既有 `POST /api/teacher-v3/upload/file` 上传，拿 object_key；也可 multipart）。
- 8100 复用 `conversation/attachments.py` 的归属/魔数/大小/图片分析校验；首条 user message 写入 `attachments`，workspace snapshot 的消息读取返回它们，AI 上下文包含图片分析摘要；不复制第二套附件表。
- 附件失败：创建会话仍可继续（文本），但消息/提交回执明确“附件未上传/未解析”，不假装存在；若选择阻止提交，则整次创建失败并保留 draft 与已上传 key。

#### Knowledge BFF

`GET /api/teacher-v3/knowledge/search?q=&scope=...`（8100）→ 8000 `/api/kb/retrieve`；教师 JWT 透传，返回规范化 DTO（title/text/locator/content_hash/kp_codes/topic_codes）。

- **8000 `/api/kb/retrieve` 只做 additive 扩展**：保留现有 `chunk_id/content/score/kp_ids/doc_title/scope` 字段，新增 `locator/content_hash/kp_codes/topic_codes`（缺失时为空，不伪造）；学生/科研现有消费者不受影响。若评估认为共享契约不能动，则改走 8000 新增教师专用 `/api/teacher/knowledge/search`，但仍复用 `RAGPipeline`，不建第二套 RAG。

`GET /api/teacher-v3/knowledge/topics?q=`（8100）→ 8000 新增 `GET /api/teacher/knowledge/topics`，复用 `curriculum_topics`/`curriculum_topic_links`；返回 topic_code/name/课标路径，供“知识点/先修”选择入口。

`GET /api/teacher-v3/knowledge/kg?topic_code=|kp_code=&layer=internal|curriculum|both`（8100）→ 8000 新教师端点（`/api/teacher/knowledge/kg`），复用 `kp_graph.prereq_paths` 与 `curriculum_prereq_paths`；只读、approved 边、带 `has_material`，不生成新图。先修视图同时提供内部/课标两层切换，默认 `both`。

- 失败：返回结构化错误；前端显示“知识库暂不可用/未命中”，不伪造。
- 不在 8100 复制 1024 向量表；不把 768/1024 混写。

### 6.9 失败与恢复

- 上传失败：保留画布，提示真实原因，可重试；不把“暂存”伪装成“已插入”。
- patch 冲突：按 revision 重新读取，提示“课件已更新，是否重试”；不覆盖。
- KB 超时/空：显示“未命中/暂不可用”，允许重试或改用教材切片。
- AI 超时/429：保留用户消息/附件，显示可重试；不显示假“已插入”。
- 刷新恢复：deck assets/patch 持久化；绘图 stash 本机；教材引用来自服务端证据。

## 7. 验证与验收

### 代码门

- `pnpm typecheck`、`pnpm test`（至少 teacher-prep-center、teacher、draw 相关）、`pnpm build`。
- 8100 相关 pytest：teacher_prep、ppt_v2 assets/patch、knowledge BFF；8200 相关测试若改 schema。
- 新 API 测试：资产上传归属/大小/类型/幂等；KB BFF 鉴权与 DTO；KG 端点 approved 边。

### 真实浏览器门

- 1440/1280/800 三档：首页、Studio、绘图插入、教材库引用。
- 截图证据：`docs/superpowers/evidence/teacher-prep-student-aligned/`（新建）。
- 操作链路：
  1. 登录 → 首页 → 输入主题 → 进入 Studio（首条消息在）。
  2. Studio → 绘图 → 画函数/自由图 → 插入当前页 → 刷新 → 页内仍显示。
  3. 绘图 → 发给 AI → 消息带附件 → 一键插入。
  4. 教材库 → 搜索 → 打开切片 → 引用到对话 → composer chip → 发送 → AI 上下文含真实 locator。
  5. 教材库 → 知识点/先修 → 真实路径 → 引用到对话/查看原文。
  6. 发布审阅/导出仍可用，页数口径不变。
- console/network 无新增 error；失败态有真实提示和重试。

### 视觉门

- 与 `restart-prep-home.png`、`restart-studio-new-session.png`、学生端 `4.png` 逐区域对照：Logo、背景、圆角、字号、输入框、卡片、AI 头像、Dock。
- 独立视觉 Reviewer 审核；不接受“看起来差不多”。

## 8. 实施阶段（设计层面的顺序，详细任务在实施计划）

1. **视觉骨架**：tokens、Shell 品牌/背景、首页重排、Studio 卡片/头带/scope chip/头像；先做静态真实数据页面。
2. **交互转场**：首页 composer → 创建会话 → Studio；保留首条消息/附件；800/1280 响应式。
3. **工具层**：Dock 两项、删除 AI 胶囊/Dock AI（备课域）、绘图路由矩阵/目标上下文。
4. **绘图闭环**：资产上传 + patch + DeckPane 入口 + 发给 AI + 撤销/刷新。
5. **教材库**：真实教材切片 + 8000 KB/KG BFF + 引用/依据 + 无命中诚实态。
6. **视觉与功能验收**：三档截图、真实链路、独立 Reviewer、修复回归。

## 9. 风险与回滚

- Shell 全局样式影响其他教师页：只改品牌/token/光斑，结构不动；三档抽检题库/课堂/资源；有回归则回滚 `teacher-v3.css` 相关 commit。
- 三套 token 收口可能影响既有备课页：保留 `--pc-*` 别名，逐步替换，组件不改 class 名；用截图回归。
- deck 资产/补丁：新端点独立、失败不写；保留旧 `ensureDeckFigures`；出现数据问题可禁用入口并回滚后端 commit。
- KB BFF/8000 端点：只读、鉴权、超时降级；不写索引；失败只显示未命中/暂不可用。
- 回滚单位：每个 phase 独立 commit；设计文档与实施计划分开；不 force push，不改学生分支。

## 10. Builder check 决策（已定）

1. **8000 KB 返回体不足**：采用 additive 扩展 `/api/kb/retrieve`，保留旧字段，新增 `locator/content_hash/kp_codes/topic_codes`；如共享契约评审拒绝，再走 8000 教师专用端点，但仍复用 `RAGPipeline`，不建第二套。
2. **教师 768 教材缺搜索/阅读端点**：新增 8100 `GET /api/teacher-v3/textbook/search` 与无会话阅读端点，复用 `textbook_v2` provider/sections；教材库在所有教师页可用，不再依赖 `session_id` 才能看原文。
3. **首页首条消息附件**：扩展 `POST /prep/conversations` 接收附件 descriptors；首条消息写入附件并进入快照/AI 上下文；教材引用仍只在 Studio（首页无会话上下文）。
4. **“加入备课依据”**：删除该写按钮。evidence 是只读派生列表；本轮只做“引用到对话 / 问 AI / 查看原文”，禁止假写入。
5. **先修视图入口**：新增 8000 topic 搜索端点 + 8100 BFF；先修同时展示内部 `kp_graph` 与课标 `curriculum_prereq_paths`，默认 `both`，可切层。
6. **绘图与 `math_object` 冲突**：有参数图时先确认“替换本页图形（可撤销）”，确认后清空 `math_object` 并写资产；撤销恢复原图。禁止静默覆盖或插入后不可见。

## 11. 留给 Builder 的决策

- 四入口卡“从已有 PPT 开始”保持真实 prefill 行为，不新增假入口；是否在本轮打开教材/文件选择器由 Builder 按现有能力决定。
- Shell ambient 光斑的最终范围：本设计选择“Shell 轻量全局 + 备课内容透明”，Builder 可按其他教师页视觉回归收窄到 `/prep/**`。
- 教材库默认视图选择“教材”（教师先看原文/出处），知识点/先修作为第二层。
- 绘图插入撤销粒度：单页替换的上一资产引用可恢复；Builder 在数据层确认可支持后实现。
