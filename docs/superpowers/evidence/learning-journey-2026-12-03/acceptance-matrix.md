# 学习旅程 Acceptance Matrix（2026-12-03）

判定口径：PASS 必须有真实浏览器截图/DB/network/测试证据；未执行或覆盖不足记 PARTIAL/BLOCKED，不记 PASS。
证据目录：`final/`（逐图）、`run/`（原始截图+JSON）、`verification-report*.md`、`visual-review.md`。

| ID | 需求 | 证据 | 状态 |
|---|---|---|---|
| PR-01 | 旅程开关默认关、单题生效、与 guided 互斥 | V01/V02、V19、journeyPayload/journeyDialogSend 测试 | PASS |
| PR-02 | 文字/图片原题完整保存 | 文字题完整题面；图片 `problem_image_ref={file_ids,sha256}`；V02/V14 | PASS |
| PR-03 | 真实学情/错题参与诊断 | 现有 TA 诊断链复用；本次未构造有/无学情两账号对照 | PARTIAL |
| PR-04 | 保护原引导/图形/圈画/回溯 | 旅程内外引导均为 teaching_agent_v1；V03–V06、V19；回归测试 44 项 | PASS |
| PR-05 | 合法多解/快答/真实纠错 | 自然作答被接受；本盲题未构造合法替代解法 | PARTIAL |
| PR-06 | 中途追问/另问/回原题 | 未在本次盲测中执行同题追问/异题 | BLOCKED |
| PR-07 | 暂停/退出/看答案/换题自愿 | V16–V18；暂停可恢复、退出不写完成；看答案/换题未单独执行 | PARTIAL |
| PR-08 | 课堂基于真实原题与证据 | 8 页全部围绕原题；gate citations 4 条；V09-1..8 | PASS |
| PR-09 | 课堂后台不阻塞，成功后才入口 | V07 generating、V08 ready；失败/重试有端点与测试，未在盲测注入失败 | PASS |
| PR-10 | 真实课堂 slides/讲稿/图/互动 | 8 页逐页视觉；讲稿/白板/练习可见；TTS/互动未逐项播放 | PARTIAL |
| PR-11 | 返回原对话；离开≠完成 | V10 完成返回；V18 退出不写完成；刷新恢复卡多次复验 | PASS |
| PR-12 | 变式针对原题、答案不提前泄露 | V11；DB variant.answer 仅在服务端；network/前端无答案 | PASS |
| PR-13 | 服务端判答、多解、待复核 | V12 错答判错、解析后置、错题入库；正确答案/待复核未在盲测覆盖 | PARTIAL |
| PR-14 | 只记真实错误、不重复 | DB 1 条 error_record / 1 条 attempt；事件键幂等；重放测试 | PASS |
| PR-15 | 真实事件/BKT/FSRS/报告 | V13 报告真实阶段/证据/事件；变式 kp=custom 未更新 mastery，BKT/FSRS 未产生变化 | PARTIAL |
| KB-01/02 | 授权检索与 ACL | RAG viewer ACL + fallback 测试；教材 shared 修复；B 读 A journey 404 | PASS |
| KB-03/04/05/06 | scope 收紧/降级/来源/缺证 | kb scope 交集、fallback 过滤、citations、drift 门测试 | PASS |
| KB-07/08 | 缓存与旧 topic 语义 | 未执行缓存跨用户/撤权实测；旧 union 测试通过 | PARTIAL |
| AG-01 | 不包原引导工具循环 | 复用 teaching_agent；测试 + 真实对话 | PASS |
| AG-02/03 | provider 能力矩阵/提示词版本 | 未逐 provider 建矩阵；DeepSeek 实测；提示词版本未登记 | PARTIAL |
| AG-04/05 | 不泄题/上下文保全 | 变式答案后置；原题完整传入；长上下文未专项压测 | PASS（泄题）/PARTIAL（长上下文） |
| AS-01/02/03/04 | 任务幂等/归属/状态 | 复合唯一约束、owner 校验、journey 绑定；多 worker lease 未做 | PASS（本期范围）/BLOCKED（多 worker） |
| AS-05/06 | 取消/重连/就绪门 | 就绪门与 drift 门已验；取消/断线重连未专项 | PARTIAL |
| LE-01/02 | 判答/事件幂等 | V12；并发/重放测试；退出后 409 | PASS |
| LE-03 | BKT/FSRS 可追溯变化 | 变式 kp=custom，无 mastery 变化；未构造带 kp 的作答 | PARTIAL |
| UI-01 | V01–V13 视觉统一与真实基线 | 逐图审查；V00 基线；P2 排版项见 visual-review | PASS（P2 非阻断） |
| UI-02 | 响应式/键盘/读屏/缩放 | 桌面 1440×900；390×844、键盘/读屏未执行 | PARTIAL |
| WF-03 | 权限/附件/注入/最小日志 | 双账号 journey/classroom/attempt 404；附件安全未渗透 | PARTIAL |
| T-01 | 独立盲题真实全链路 | 1 道未见文字题完整链 + 1 道图片题引导链；未达 12 题矩阵 | PARTIAL |
| T-02 | 每张截图逐图审查 | visual-review.md 30 张逐图记录 | PASS |
| T-03 | 全分支/安全/性能回归 | 分支/安全部分；性能/SLO 未测 | PARTIAL |
| T-04 | 全部模块与 P0 门通过 | P0 已清零（本轮发现并修复 D1）；M1–M5 全量门未完成 | BLOCKED |

## 2026-12-04 补充（天津卷课堂链路）

| ID | 需求 | 证据 | 状态 |
|---|---|---|---|
| PR-16 | 举一反三优先真实真题（含官方答案/解析/图片） | `tianjin/40-journeySubmit.json`：2024 全国甲卷（文科）真实选择题，官方答案 C，错答后出现详解；`_find_real_exam_variant` 单测 | PASS |
| PR-17 | 课堂每页围绕唯一原题、最终答案与权威解答一致 | 8 页全部 `problem_drift=None`；`solution_mismatch` 门发现并修复 `\frac{4}{3}` 规范形误判；run2 课堂 gate 通过 | PASS |
| PR-18 | 课堂音色固定为清晰女声，不可再漂移 | 后端仅 Edge `zh-CN-XiaoxiaoNeural`，前端固定「晓晓（清纯女声·已固定）」；真实点击播放请求 `voice=xiaoxiao`，200 audio/mpeg 21,024 bytes；无音色下拉 | PASS |
| PR-19 | 课堂/知识卡圆锥曲线图形准确、可拖动 | `FigureConicInteractive` 左右支分离测试；`video/stills/05-classroom-conic.png` 第 3 页双支双曲线、渐近线、焦点、焦半径、定义式读数 | PASS |
| PR-20 | 完整学习旅程录屏（无配音） | `video/journey-full-chain.mp4` 3:14.88，1440×900；标题→引导 4/4→课堂 8 页→变式→判答→报告；无课堂重试卡 | PASS |


## 2026-12-04 引导式精学 UX 整改

| ID | 需求 | 证据 | 状态 |
|---|---|---|---|
| UX-01 | 公式不再显示截断 TeX / `【式子】` 前缀 | `ux-audit-2026-12-04-r6/step-06.png` 用户气泡只显示公式；完成卡/报告 final answer 渲染；`test_display_milestone_label...`、`latexCompact.test.ts` | PASS |
| UX-02 | 每个引导步骤都有可作答卡 | r6 step-01–14 均有式子/选择卡；step-06 完整示范后仍出现“化简 x_P”卡；重复失败不再清空卡 | PASS |
| UX-03 | 知识卡可见且主题正确 | r6 step-01 首屏折叠知识卡「从双曲线定义接离心率」+ 教材引用；相关性闸门阻断“抛物线定义”误召回 | PASS |
| UX-04 | 产品名称改为“知识点精学” | ChatInput/JourneyStatusCard/后端 API 文案；r6 step-01 与报告截图 | PASS |
| UX-05 | 准备课堂有真实动画/阶段 | r6 prep samples：规划课堂结构 → 生成课堂页面 3/8 → 生成课堂练习；`prep-early.png`、`prep-late.png` | PASS |
| UX-06 | 学情注入并可见 | r6 卡显示“已结合学情 · 近7天错题3道”；TA state `learning_profile_text` 落库；r6 报告 | PASS |
| UX-07 | 报告有本题回顾 | `report-completed.png`：题干、核心方法、关键步骤、最终答案、知识点 chips | PASS |
| UX-08 | 整改后课堂整链路可进入完成 | r6 第 6 页被 `failed_pages:1` 金标门拦下，仅显示重试课堂；未在本次整改后完成一次干净课堂 | PARTIAL |

## 已知限制

- 课堂内容密集页需页内滚动（D6）；教材标签重复（D7）；plot2d 图例原始表达式（D8）；图片会话标题泛化（D9）。
- 向量检索快照 1024 维与查询 1024 维一致；不同部署需复测。
- 多 worker lease/fencing、跨设备实时同步、SLO 压测、12 题多领域盲测矩阵未在本轮执行。
- 报告为 BKT-lite 说明；变式 kp=custom 时不写 mastery，符合“无证据不造掌握”。
