# 学习旅程盲测逐图视觉审查（2026-12-03）

执行者：Claude Code（实现者兼测试执行者；角色合并已在报告中披露）。
环境：Chrome 1440×900、DPR 1、zh-CN；前端 `127.0.0.1:5176`（真实后端），API `8000`，隔离库 `math_arena_journey`，DeepSeek `deepseek-flash`。
图片目录：`final/`。所有图片均已用原始 PNG 逐张打开检查；交互中的 DOM/network/DB 证据见 `run/*.json` 与 `verification-report*.md`。

## 逐图记录

| 图 ID | 阶段/对象 | 实际观察 | 判断 |
|---|---|---|---|
| V00-baseline-entry | 改造前基线的 /dialog | 左导航、顶部栏、聊天主区、底部三开关；无旅程卡 | PASS（基线） |
| V01-entry | 开启旅程前 | “完整学习旅程 关”，引导/深度思考并列；无新增主色或侧栏 | PASS |
| V02-journey-start | 提交盲题后 | 旅程卡显示题目、阶段“AI 正在一步步引导”，引导/课堂/变式/报告四步；开关与引导开关受控选中；AI 发 `socratic_interaction` 求导式子 | PASS |
| V03-derivative | 输入 f'(x)=3x²−6x 后 | AI 确认求导并给因式分解与符号选择题；无泄题 | PASS |
| V04-sign-choice | 选择正确符号区间后 | 进入“分别写出单调区间”式子输入；数学符号渲染正常 | PASS |
| V04b-intervals | 提交区间后 | AI 确认并追问极值；卡片滚动可见 | PASS |
| V05-extremes | 提交 f(0)=2、f(2)=−2 后 | AI 确认极值，继续二元判断；无答案泄露 | PASS |
| V06-guided-complete | 完成引导 | 完成卡“独立完成/已验证”，目标 4/4；旅程卡升级为 guided_completed，出现“准备课堂” | PASS（修复后） |
| V06b-final-answer | 最终答案 | `\begin{aligned}` 已剥离，四行公式正常渲染；不再显示原始 TeX | PASS（修复后） |
| V07-classroom-pending | 点“准备课堂”后 | 旅程卡 classroom_pending，文案“正在为你准备个性化课堂”，无可用入口；聊天可继续 | PASS |
| V08-classroom-ready | 金标门通过 | 旅程卡“课堂已就绪”，按钮 进入课堂/完成本课/暂停/退出；四步指示课堂高亮 | PASS |
| V09-classroom-page1 | 课堂第 1 页 | 标题、目标、AI 讲稿、白板、分层练习齐全；教材关联可见 | PASS（P2 见 D7） |
| V09-classroom-page2 | 第 2 页 | 求导/因式分解步骤完整，数学正确；无换题 | PASS |
| V09-classroom-page3 | 第 3 页 | 列表判号、结论、表格；表格 tbody 初始在可视区下方，可在页内滚动查看 | PASS（P2 D6） |
| V09b-page3-table-bottom | 第 3 页滚动到底 | 表格两行（f'(x) + 0 − 0 +；f(x) 增/极大/减/极小/增）完整可见 | PASS |
| V09-classroom-page4 | 第 4 页 | 三次函数图象与符号表；图象形状、极大/极小点与结论一致 | PASS（P2 D8） |
| V09-classroom-page5 | 第 5 页 | 极值计算 ①②③④ 完整，f(0)=2、f(2)=−2 正确；表格首行可见，第二行需滚动 | PASS（P2 D6） |
| V09-classroom-page6 | 第 6 页 | 规范解答六步完整，定义域/求导/列表/结论齐全；表格需滚动 | PASS（P2 D6） |
| V09-classroom-page7 | 第 7 页 | 易错辨析：单调区间不并、极值点需变号；数学正确 | PASS |
| V09-classroom-page8 | 第 8 页 | 小结五步流程、易错提醒、课后练习 f(x)=x³−3x | PASS |
| V10-complete-return | 课堂完成返回 | Toast“课堂已完成 · 服务端时间”；旅程卡 classroom_completed，出现 生成变式/查看报告 | PASS |
| V11-variant | 生成变式 | 题干/选项 A–D 完整；作答前无答案/解析；提交按钮未选择时禁用 | PASS |
| V12-wrong-feedback | 选择 B 提交 | 选择 B 高亮，“回答有误”，提交后才出现分步解析与“已收录到错题本”；解析较长需滚动 | PASS（P2 D10） |
| V13-report | 查看报告 | 四阶段真实状态、作答错误、课堂状态 ready、金标门通过+4 条教材证据、2 条学习事件、BKT-lite/完成≠掌握 caveat | PASS（修复后） |
| V14-image-journey | 图片题上传 | 图片被真实 OCR 识别为 f(x)=x²−4x+3；旅程卡创建并进入引导；原图附件存 file_id | PASS（修复后） |
| V15-image-guided-complete | 图片题完成引导 | 完成卡 3/3，最终答案 (2,−1)、最小值 −1 正常渲染；旅程卡 guided_completed | PASS |
| V16-paused | 暂停 | 阶段“旅程已暂停（进度已保存）”，按钮 继续旅程/退出旅程 | PASS |
| V17-resumed | 继续 | 恢复 guided_completed，出现准备课堂；不伪造完成 | PASS |
| V18-exited | 退出 | 阶段“旅程已退出”，无任何推进按钮；完成卡仍在但状态未变成 completed | PASS |
| V19-nonjourney-regression | 关闭旅程发普通问题 | 无 journey 卡、无额外请求；正常知识问答与公式渲染 | PASS |

## 缺陷与处置

| ID | 严重度 | 发现 | 处置 |
|---|---|---|---|
| D1 | P0（已修） | 首次课堂第 3–5 页换成 `1/3x³−1/2x²−2x+1`，金标门仍放行 | 每页 prompt 强制“本课唯一题目”；新增 `problem_drift` 检测与门禁；重生成后 8 页全部围绕原题 |
| D2 | P1（已修） | 完成卡最终答案显示原始 `\begin{aligned}` TeX | 剥离 aligned/array/& 后交 KaTeX；单测 + 截图复验 |
| D3 | P1（已修） | 旅程卡被输入条挡住，准备课堂按钮不可见 | 旅程卡事件滚到列表底部；截图复验 |
| D4 | P1（已修） | “准备课堂”422：前端 slide_count=6 < 后端最小 8 | 前端改 8；重试成功 |
| D5 | P1（已修） | 图片首题被意图路由判成 chat，不创建 journey；原图 file id 未传入 | journey 模式+题目附件强制 socratic；注入 image_file_ids；problem_image_ref 已落库 |
| D6 | P2（未修） | 内容密集的课堂页（3/5/6）表格第二行初始不可见，需页内滚动 | 已允许页内滚动；建议后续紧凑排版/自动缩放 |
| D7 | P2（未修） | 教材关联标签重复书名/册次（如“数学选择性必修第二册·选择性必修第二册”） | 真实 citation，不伪造；建议去重展示 |
| D8 | P2（未修） | plot2d 图例显示 `x^3 - 3*x^2 + 2` 原始表达式 | 建议图例用 caption/KaTeX |
| D9 | P2（未修） | 图片题会话标题为“文件分析请求”而非题目摘要 | 建议标题生成使用 OCR 题干 |
| D10 | P2（未修） | 变式反馈解析较长时被输入区截断，需滚动 | 可滚动；建议结果区自适应高度 |
| D11 | P3（未复现） | 个别驱动运行控制台出现一次 404 静态资源提示；独立复测 /dialog 无 4xx | 记录为噪声，后续用 response 监听定位 |

## 结论

- 文字题完整链（旅程→引导→课堂→完成→返回→变式→判答→报告）与图片题识别/引导链均有真实浏览器截图与 DB 证据。
- 视觉上未发现空白页、元素重叠、假进度、假完成或提前泄题；发现的 P0/P1 已修复并复验。
- 剩余 P2 为排版/展示优化，不阻断当前链路；移动端 390×844、键盘/读屏、TTS 逐页与 12 题覆盖矩阵尚未执行，不能宣称 M5 全量发布门通过。

## 2026-12-04 天津卷课堂链路复核

| 画面 | 观察 | 结论 |
|---|---|---|
| `video/stills/05-classroom-conic.png`（第 3 页） | 2D 双曲线左右两支完整，渐近线、F₁/F₂、P、焦半径与定义式读数同屏；无坐标退化、无只剩三角形 | PASS |
| `classroom-runtime/03-conic-page-2..5.png` | 第 2–5 页均渲染 2 条曲线路径，首点 x=48.3 / 397.7，左右支分离；console error 0 | PASS |
| `classroom-runtime/01-voice-fixed.png` | 设置菜单显示「晓晓（清纯女声·已固定）」，无音色下拉；只剩语速下拉 | PASS |
| `video/stills/04-classroom-entry.png` | 课堂第 1 页，标题/大纲/讲稿/白板/练习层级清晰，无空白页 | PASS |
| `video/stills/03-variant-real-exam.png` | 变式卡标注「高考真题 · 2024全国甲卷（文科）」，选项与官方详解完整；错答后显示“回答有误” | PASS |
| `video/stills/02-report.png` | 报告含真实阶段、课堂金标门、4 条教材证据、2 条学习事件；完成≠掌握 caveat 明确 | PASS |

### 新发现与处置

| ID | 严重度 | 发现 | 处置 |
|---|---|---|---|
| D12 | P0（已修） | 金标门把 `\frac{4}{3}` 规范成 `((4)/(3))` 后再去掉括号得 `4/3`，与课堂文本的带括号规范形永远不相等，合法答案被误判 `solution_mismatch` | 同时比较完整规范形与去括号形；新增回归测试 |
| D13 | P1（已修） | 单页 LLM 空返回导致 `failed_pages:1`，旅程课堂被金标门卡在 pending，学生又无法进课堂点“重新生成本页” | 旅程课堂失败页生成后自动重试一次，再评估金标门 |
| D14 | P1（已修） | 最终答案写作 `\frac43`（无花括号）时完成闸门无法识别，学生已写完整推导仍无法收口 | `normalize_claim` 兼容紧凑 `\frac43`；最终答案 + 完整推导可跨过模型播种的中间等式差异 |

### 剩余视觉项

- 第 1 页与非 conic 几何页仍使用 3D 引擎；本轮未把它们统一改为 2D，但未发现坐标退化或空白页。
- 第 1 页验证为 `needs_review`（缺结构化数学断言），金标门允许 `needs_review`；后续应补断言。
