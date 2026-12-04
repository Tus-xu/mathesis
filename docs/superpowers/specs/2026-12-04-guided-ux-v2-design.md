# 引导式精学 UX 修复设计（2026-12-04）

## 目标

把当前“完整学习旅程”改造成学生能感知的**知识点精学**闭环：每一步都有可作答的引导卡，关键概念有真实教材知识卡，开始即结合学情，课堂准备过程可见，结束有本题总结。所有卡片与进度必须来自真实后端/教材/RAG，不做假进度、假知识卡。

## 六个问题与根因

1. **公式乱码**
   - 完成卡里程碑 label 由 `_fallback_milestones` 的 `assertion[:40]` / `_validated_proposal` 的 `label[:80]` 截断，可能切断 `$...$`，前端 `safeLabel` 只处理奇数 `$`，不处理未闭合 `$$` 或尾部 `^`。
   - ExprInput 是裸文本输入，`\3` 这类非法 LaTeX 会原样显示；预览虽能修，但输入区仍难看。
2. **【式子】前缀**
   - `messageModel.summarizeInteraction()` 对所有 `expr_input` 固定加 `[式子]`；用户提交卡后气泡显得像系统日志。
3. **引导卡/知识卡缺失**
   - `_design_interaction()` 失败时只在 `output is None` 分支有 `_fallback_interaction`；正常回复但设计器失败/返回不可用 JSON 时直接无卡。
   - 知识卡完全依赖模型 `knowledge_request`；TA 从未自动请求，快照里 `knowledge_cards=0`，即使 `knowledge_pack` 有真实教材切片。
4. **课堂准备不明显**
   - `JourneyStatusCard` 只有“正在为你准备个性化课堂”一行文字，没有消费课堂 SSE 的真实 `outlines/slide/status` 事件。
5. **学情未注入**
   - `learning_profile` 服务已存在且被 v4/butler 使用，但 `teaching_agent_v1` 的 `context.py` 从未注入；旅程卡也不展示。
6. **本题总结**
   - 报告只有阶段/证据/事件，没有“这道题到底学了什么”的题目、方法、关键步骤与最终结论汇总。

## 方案

### 1. 公式与消息展示

- 后端里程碑 label 增加 `_display_label()`：去掉 `$...$`/`$$...$$` 数学片段与未闭合 TeX，保留中文短名；无可用中文时回退“第 N 步”。`_fallback_milestones` 与 `_validated_proposal` 共用。
- 前端 `safeLabel()` 对旧数据兜底：丢弃未闭合的尾部 `$`/`$$` 数学片段与尾部 `^`、`\`。
- ExprInput 输入值做轻量归一：`\3` → `√3`；预览把 `√3` 转成 `\sqrt{3}` 再交给 KaTeX。保留现有 input 选择器与可测试性。
- `summarizeInteraction('expr_input')` 去掉 `[式子]` 前缀，只显示公式；其他卡型保持不变。

### 2. 每步都有卡 + 真实知识卡

- 在 `_design_interaction()` 之后增加正常路径兜底：若本轮没有可用卡、没有待作答卡、未结束且回复含明确动作/问句，则用 `_fallback_interaction()` 生成 `expr_input`；首回合 `record_student=False` 也允许。
- 自动知识卡：每会话最多一次自动尝试（与显式请求共用 `knowledge_cards<2` 预算）。首回合在回复后以当前 focus（空则题面）调用 `build_knowledge_card`；没有真实教材内容就返回 None，不发空壳。记录 `knowledge_auto_tried` 防止重复。
- 显式知识卡请求逻辑保持不变。

### 3. 学情注入与可见

- `_create_journey_for_problem()` 创建/复用旅程时调用 `learning_profile.build_profile_card()`，把安全摘要写入 `journey.evidence.learning_profile`：
  `mastery_avg/weak_top3/error_total/error_recent/streak_current/error_items(前 3 条 brief)`。
- TA 首回合懒加载 `build_profile_card_text()`，存入 `st.learning_profile_text`；`context._context_payload` 注入“学情画像（服务端真实数据）”段，模型据此调整步子/提示，但不得机械念画像。
- `JourneyStatusCard` 顶部显示“已结合学情”chip：薄弱点、近 7 天错题、掌握度；无数据不显示。

### 4. 课堂准备动画

- `JourneyStatusCard` 在 `classroom_status=generating` 时订阅 `streamClassroomEvents(sessionId)`：
  - `status.outline` → 规划课堂结构
  - `outlines` → 显示总页数
  - `status.content` → 生成课堂页面
  - `slide` → `已生成 completed/total 页` + 真实进度条
  - `status.ready` → 质量校验中，刷新快照
  - `status.failed` → 失败原因
- 组件卸载/离开生成态时 abort；SSE 不可用时只显示不确定动画，不伪造百分比。

### 5. 名称与本题总结

- 产品名：**知识点精学**（推荐），副标题“引导 · 课堂 · 变式 · 报告”。备选“知识点通关”（更游戏化）、“知识点闭环”（更内部分析感，不采用）。
- 所有用户可见“完整学习旅程/学习旅程”改为“知识点精学”；内部 `LearningJourney` 代码不改。
- 报告新增 `question_summary`：题干、核心方法、关键步骤（清洗后的里程碑 label）、最终答案（仅 guided completed 且可报告时）、知识点。前端在报告顶部渲染“本题回顾”。

## 验收

- 单元/组件测试：公式 label 清洗、expr_input 无前缀、设计器失败兜底卡、自动知识卡只发真实卡、学情快照、准备 SSE 事件映射。
- 真实浏览器：用天津卷重跑引导 → 每一步有卡；至少一张知识卡；课堂准备动画显示真实页数；课堂/报告正常；截图与 console/network 证据。
- 不改变课堂金标门、判答、变式、权限与既有 v4 兼容链路。

## 实现状态（2026-12-04）

- 已完成：公式/label/前缀、每步交互卡兜底、自动知识卡与主题相关性闸门、学情注入与卡片展示、课堂 SSE 准备动画、名称统一为“知识点精学”、报告“本题回顾”。
- 真实浏览器复核：`docs/superpowers/evidence/learning-journey-2026-12-03/ux-audit-2026-12-04-r6/`。
- 未完成：课堂第 6 页仍可能被单页数学校验拦下；这是生成质量问题，金标门/重试入口按真实状态展示，未在本次整改中保证 100% 一次通过。
