# 科研端验收矩阵（ACCEPTANCE-MATRIX）

> 每个功能必须有**真实体验链路的截图 + 命令输出**双重证据。编码者与验收者必须是不同主体（交叉验证）。
> 证据落盘：`deliverables/research-workspace/<round>/`
> 视觉类证据：**viewport 1672×941、DPR=1** 的真实浏览器截图，命名 `feature-<name>.png`。

---

## A. 视觉还原（与 GOLDEN 1:1）

| # | 验收项 | 证据 | 判定 |
|---|---|---|---|
| A1 | READ 整页与 `golden/READ-GOLDEN.png` 并排 | `read-full.png` + 并排对比图 | 栏宽比例 20/44/36 ±2%；无可禁元素 |
| A2 | WRITE 整页与 `golden/WRITE-GOLDEN.png` 并排 | `write-full.png` + 并排对比图 | Agent 栏必须窄于 READ（≈27%）；Editor/Preview 并排 |
| A3 | Global Header 两种形态 | `header-read.png` / `header-write.png` | READ 中槽=项目胶囊；WRITE 中槽=编译控制条 |
| A4 | 左栏 READ 完整（项目卡/概览卡/导航/文献列表/最近笔记） | `read-left.png` | 五项俱全，层级与黄金一致 |
| A5 | 左栏 WRITE 完整（项目条/图标轨/文件树/论文结构） | `write-left.png` | 图标轨 64px；文件树真实多文件；Outline 带层级 |
| A6 | Research Agent 面板（两页） | `agent-read.png` / `agent-write.png` | 头/上下文 chips/Accordion/Composer 俱全；**无任何参数表单** |
| A7 | 展开态结果卡（推导校验）与 WRITE 错误解释卡 | `card-derivation.png` / `card-latexerror.png` | 状态药丸/关键信息块/证据来源/动作行/Diff 全部到位 |
| A8 | 编译日志栏 | `compile-log.png` | 四个 Tab + 计数药丸 + 彩色分级 + 时间戳等宽 |
| A9 | 主色与 token 一致 | 取色报告 | 运行时主蓝 `#4F46E5`（`research-tokens.css:15`）；`#0A6CFE` 为历史文档漂移；无字面色值（除 token 文件） |
| A10 | 无禁止元素 | 代码扫描 + 截图 | 壳层无渐变/玻璃/大圆角/Emoji 装饰/Hero；教育科研区按 VISUAL-SPEC §7.1 判定 |

> **A 区适用范围**：A1–A10 只针对 READ / WRITE / Research Agent 壳层。教育科研的视觉由 `VISUAL-SPEC §7.1` 与下方 G 区 E1–E6 判定；A10 的「无渐变」不得用于打回教育科研区已允许的品牌渐变 / 图表。

## B. READ 真实能力（宪法 §71）

| # | 验收项 | 证据 | 判定 |
|---|---|---|---|
| B1 | 建立科研项目 | `curl` 创建 + 前端刷新后仍在 | DB 有 `research_project` 行 |
| B2 | 导入 PDF 到项目 | 上传截图 + `GET /papers` 返回条目 | 元数据（标题/作者/年份）尽力而为；解析失败仍可读 |
| B3 | 打开 PDF 阅读 | `read-pdf.png` | 真实 PDF 渲染（非图片），可翻页 |
| B4 | 缩放 / 页码 / 适宽 | `read-zoom.png` | 数值真实变化 |
| B5 | 全文搜索 | `read-search.png` | 命中数真实 |
| B6 | 选中文本 → 浮动工具条 | `read-selection.png` | 仅选中时出现；`Esc` 关闭 |
| B7 | 点「问 AI」自动带上下文 | `read-ask-ai.png` + 网络请求截图 | 请求体含 paper/page/section/selected_text；**用户未复制原文** |
| B8 | 获得证据并可「定位原文」 | `read-evidence.png` → 点击后 `read-locate.png` | 阅读器跳回真实页码/位置 |
| B9 | 形成笔记并回跳 | `note-created.png` → 点击 `note-reopen.png` | 回到 paper/page/selection |
| B10 | 切换 WRITE 后仍是同项目、上下文不丢 | `switch-write.png` | 项目名一致；Agent 上下文保留 |

## C. WRITE 真实能力

| # | 验收项 | 证据 | 判定 |
|---|---|---|---|
| C1 | 多文件项目树可增删改移 | `files-crud.png` + `GET /files` | 不再只有 main.tex |
| C2 | 编辑 LaTeX（高亮/行号/撤销/搜索） | `editor.png` | 非 textarea；CodeMirror 级 |
| C3 | 自动保存与保存态 | `save-states.png` | 显示 未保存/保存中/已保存 |
| C4 | Outline 点击定位 | `outline-nav.png` | Editor 跳到对应行 |
| C5 | **真实编译** | `compile-run.png` + `POST /compile` 200 + 产物 id | 产出真实 PDF（非模拟图），用时与页数真实 |
| C6 | Preview 显示真实编译产物 | `preview.png` | Editor↔Preview 常驻并排 |
| C7 | **制造编译错误**→日志定位 | `compile-error.png` | 错误分级；点击错误 Editor 跳到 file+line |
| C8 | 编译失败 Preview 不清空 | `compile-fail-preview.png` | 仍显示上次成功产物 |
| C9 | Agent 解释编译错误 + 生成 diff | `agent-latex-error.png` | 错误类型/文件/行号/原因/建议/diff 全有 |
| C10 | 应用修复 → 重新编译成功 | `apply-fix.png` → `recompile-ok.png` | 确认后写入；重编译成功 |
| C11 | 引用补全 → 插入 `\cite{}` + 更新 bib | `citation-insert.png` + `refs.bib` 内容 | 复用已有 key，**不重复造条目** |
| C12 | 语言润色/翻译保护 LaTeX | `polish.png` | `\cite{}`/`\ref{}`/`\label{}`/math 未被破坏 |

## D. Research Agent 与证据

| # | 验收项 | 证据 | 判定 |
|---|---|---|---|
| D1 | 普通对话（不点能力，直接说话） | `agent-chat.png` | 真实 LLM 回答 |
| D2 | 上下文自动装载（非手选 Filter） | `agent-context.png` | chips 与实际阅读/编辑位置一致 |
| D3 | 点能力**不弹表单**，直接跑 | `agent-preset-run.png` | 出现 activity 状态→结果卡 |
| D4 | 任务状态可见且不神秘消失 | `agent-task-states.png` | queued/running/completed/failed/cancelled |
| D5 | 置信状态用中文（已验证/基本成立/需补充条件/证据不足/存在冲突） | `agent-status.png` | 无绝对化措辞 |
| D6 | 引用不伪造 | `citation-unverified.png` | 无法核验时明确标「未验证引用」 |
| D7 | Evidence 可回溯（Paper/Page/Section/位置） | `evidence-detail.png` | 点击可达来源 |
| D8 | 修改论文必须确认 | `diff-confirm.png` | 有接受/拒绝；无静默写入 |

## E. 可靠性 / 安全 / 持久化

| # | 验收项 | 证据 | 判定 |
|---|---|---|---|
| E1 | AI 不可用时人话降级 | `ai-down.png` | 如「AI 服务暂时不可用。你的论文已保存。[重新尝试]」；**无** traceback/JSON |
| E2 | 分区域 loading（无整页 spinner） | `loading-pdf.png` / `loading-agent.png` | 各区域独立 |
| E3 | Empty state 齐全 | `empty-*.png` | 无项目/无文献/无笔记/无草稿 均给出下一步 |
| E4 | 刷新/重登不丢数据 | `reload-persist.png` | 项目/文献/草稿/笔记/会话仍在 |
| E5 | 状态恢复 | `resume-state.png` | 回到上次 READ/WRITE、页码、tex 文件 |
| E6 | 项目隔离（跨用户不可读） | 两个账号 curl 互访 → 403/404 | **不泄露他人论文** |
| E7 | 密钥不泄露 | 全仓扫描 + 截图检查 | 无 key/token/presigned URL 出现在 UI 或日志 |
| E8 | 一键链路健康 | `health.json` | 54329/6380/9002/8000/8300 全绿 |

## F. 工程门禁

| # | 验收项 | 命令 |
|---|---|---|
| F1 | 前端类型检查 | `pnpm typecheck` |
| F2 | 前端构建 | `pnpm build` |
| F3 | 前端单测 | `pnpm test` |
| F4 | 后端单测（8300） | `uv run pytest tests/unit -q` 或 venv 等价命令 |
| F5 | 反模式扫描 | `test/platform/p01AntiPatternScan.test.ts` 不退化 |
| F6 | 无 key 提交 | 提交前 masked secret 扫描 |

## G. 教育科研（Education Research，有边界第三工作区；验收编号 E1–E6）

> 本节沿用计划 `2026-12-04-education-research-integration` 的 E1–E6 编号；与上文 E 区（可靠性）编号独立，引用时写「教育科研 E1」。
> 真实数据只允许匿名聚合；`N < 30` 必须抑制；不得出现学生标识、手机号、姓名、学校或题干原文。
> 所有端点经 8000 网关，前缀 `/api/research-vnext/*`；前端禁止直连 8300、禁止自造签名头。

| # | 验收项 | 证据 | 判定 |
|---|---|---|---|
| E1 | 数据集快照 | `edu-dataset.png` + `GET /api/research-vnext/projects/{id}/edu/datasets` 响应 | 快照来自 8000 真实聚合（或演示环境明确 `source=demo_fixture`）；含样本量/时间窗/变量字典；无 PII；`N<30` 抑制；不足时 `insufficient=true` |
| E2 | 分析运行 | `edu-analysis.png` + `POST /api/research-vnext/projects/{id}/edu/analyses` 200 + 结果 JSON | 选快照 → 运行 → 真实计算与图表；分阶段进度可见；非固定图/固定文案；AI 解读带局限说明 |
| E3 | 发现保存 | `edu-finding-saved.png` + 刷新后仍在 + DB `research_education_finding` 行 + `POST /api/research-vnext/projects/{id}/edu/findings` | 分析结果保存为发现（`draft`）；挂当前 project/tenant；刷新/重登仍在 |
| E4 | 审核门 | `edu-review-gate.png` + `POST /api/research-vnext/projects/{id}/edu/knowledge-packs/{pack_id}/review` / `.../publish` 的 4xx 响应 | 真实性/数学正确性/教学适用性三项任一 false 不可发布；审核记录落库；重复提交幂等；不可绕过 |
| E5 | 发布来源 | `edu-publish.png` + `POST /api/research-vnext/projects/{id}/edu/knowledge-packs/{pack_id}/publish` 响应 `{knowledge_doc_id, pack_id}` + 紧随其后 `GET /api/research-vnext/projects/{id}/edu/knowledge-packs/{pack_id}` 返回 `status="published"` 与同一 `knowledge_doc_id` + 8000 知识库写入 | 发布写入 8000 知识库；`source_kind=RESEARCH_OUTPUT`，非 textbook；带 evidence 与审核记录可回溯；无教材字段；幂等 |
| E6 | 诚实空态 | `edu-empty.png` | 真实库 `mastery/error/submission` 为空时显示 `insufficient` 空态与下一步；不伪造数字、不把注入数据当真实证据 |

---

## 判定规则

- **A 区（仅 READ / WRITE / Research Agent 壳层）任一项不过 → 直接打回**（视觉是用户第一诉求）；教育科研视觉按 VISUAL-SPEC §7.1 + G 区判定。
- **B/C 区任一项无真实证据 → 判为未完成**（不得用"代码看着对"替代）。
- 出现 §7 明令禁止项 → 打回并记录。
- **G 区（教育科研）任一项无真实证据 → 判为未完成**；出现伪造统计、伪造引用或教材出处 → 打回。
- 每轮验收输出：通过项 / 打回项（附截图路径与差异描述）/ 下轮修复清单。
