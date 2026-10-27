# V4 运行证据清单（清场演练员 · 2026-10-27）

环境：旧服务已杀（8000/PID35524、5176/PID37744 taskkill 确认端口清空），以当前工作树重启：
后端 `services/api/.venv/Scripts/python.exe run_server.py`（127.0.0.1:8000，/docs 200，socratic_solver 技能注册）；
前端 `pnpm dev`（127.0.0.1:5176，vite.config.js devPort 缺省 5176，/api 代理 → 8000）。
依赖容器：zxsy-postgres(54329)/zxsy-redis(6379)/teacher-postgres(54330) 均在跑。

## 一、种子（DB 指向对齐 54329，与根 .env DATABASE_URL 一致）
- 种子执行：`uv run --no-project --with psycopg2-binary --with requests --with reportlab --with paramiko python tmp/seed_v4_run_54329.py`
  （tmp/seed_v4_run_54329.py：不改 tools/seed_demo_accounts.py，运行时覆盖 PROFILES.local.math_db→54329/math_arena；
  原样直跑 tools/seed_demo_accounts.py --profile local 会因 math_db 硬编码 54330 与 .env 54329 不一致在 teacher 用户处外键失败。）
- 结果：7 账号就位（student=692008ca/teacher=05db9c08/researcher=58227ad6/4 classmates）、
  班级 039bcfc5、作业 a9107e51、12 KP 学情/错题/会话/展示会话/练习/知识库全部写入 54329。
- 补跑：tmp/seed_v4_courseware_54329.py（ensure_courseware 走 8000 网关 teacher 路由，双师课件 6baf153d 就位）。
- 前置边：`python -m scripts.seed_kp_prerequisites`（幂等，46 条边，对齐断言 100%）。

## 二、e2e 回归（frontend 下 node e2e/demo-seed-verify.mjs）
最终 29/32 PASS（截图 → artifacts/demo-seed-verify/）：
- 学生端 22 项全 PASS（学情脉搏/导数追问对话/引导选项卡单发/错因分析×2/完成卡掌握度增量/
  预算出口文案/错因追问轮转/已选置灰/补课卡+通过结果条/举一反三变式+真实判分/
  W1 首交互 2453ms/开场 annotate 非选项卡/出题回流/无题门禁/图形帧/错题本/知识库/课堂/双师课件+讲稿/学情报告）
- 教师端 3 项 PASS（班级/批改工作台/双师课件）
- 2 FAIL 归因：sgv3-tier-shift-visible=种子展示会话无 tier_shift 轮（渲染类 .soc-tier-shift 存在于 MessageBubble.vue:170）；
  research 段=8300 未启动且 research_vnext 库为空（超出本次启动范围）。

## 三、真实会话取证（frontend/e2e/sgv4-runtime-evidence.mjs，15+ 次迭代）
发题→首交互卡延迟（真实 LLM 链路，多次实测）：2419/2420/2434/2436/2438/2444/2448/2453/2462/2959 ms（目标 <10s 全部达标）
→ v4-delay-record.json

### 已取证（真实浏览器 DOM + 截图）
- b. ≥3 种结构化形式真实出现（第六/九/十五/十六次运行合并 formsSeen）：
  annotate(R3 tokens) / restate_check(R4) / free_text(撤架 last_resort) / expr_input(T18 last_resort) /
  numline(R-judge，第九次运行 observe round5) / assemble(R9/R20) / errorhunt(R15) —— 截图：
  v4-opening-first-card.png(annotate)、v4-b-expr-input-symbol-palette.png(expr_input 符号面板 14 键+
  KP 徽标「导数符号与函数单调性的关系」+老师对乱拼式子的真实纠偏)、v4-e-last-resort-symbol-palette.png(free_text)
- e. last_resort 文本回合带显式理由标签+符号面板：v4-e-last-resort-symbol-palette.png +
  v4-e-last-resort-dom.json（撤架语境理由标签原文「⌨️ 你已经连续独立做对几步——这次直接用自己的话说思路」，
  paletteKeys=2；T18 物料链全败语境 expr_input SymbolPalette paletteKeys=14 + data-soc-expr-input，
  见 v4-b-expr-input-symbol-palette.png）
- d. 阶梯升级可见：v4-d2-tier-shift.png（换挡宣告卡「🧗 换挡 当裁判 → 递工具 …proficient → developing」，
  单会话累计 3 次换挡宣告；.soc-tier-shift DOM 锚点 MessageBubble.vue:170-171；
  同帧另见预算耗尽出口 rt_demo_confirm 的学生确认制按钮组「好，讲这一步吧 / 我再试试」——非文本框）
- 判答/路由真实工作：socratic.judged step=2 连续 wrong（后端日志）、s2.stall_count 累积 12、
  wrong→同形式重试→换形式（free_text→assemble→errorhunt 轮转，err 卡累计 14 张）
- BKT：routing_state.s1.p_known 从先验更新（bkt_turn 挂点 main.py:3077-3117）

### 受阻（如实记录，含根因证据链）
- a.「取正还是取负」按钮组（form=binary）未在真实会话出现。
  代码与规则存在且单测通过：R-judge 规则 interactions.py:267-274（is_sign_judgment→binary/numline、
  stall≥2 升格 numline）、BinaryJudge.vue:2-24（A2 DOM 锚点 data-sbj-option）、test_sgv4_forms 45 passed；
  但 binary 的两个真实分发位（detour probe=T6、主环符号判断步）被下方 kp_code 断点级联阻塞
  （主环错误步被 R15 errorhunt 剧本抢占，R-judge 无从命中）。
- c. 连错→KG 溯源微补救（讲解卡教材出处→学后检验→不放行回归）未在新会话触发。
  根因链（全部 path:line 实证）：
  1) `_try_start_detour` 首行 `step.get("kp_code")` 为空即静默 return ([], False)（main.py，无日志）；
     `_opening_gate_detour` 同（`if not kp_code: return None`）；
  2) kp_code 唯一写入点 KC 标注归一 `_resolve_kp_code`（student_router.py）匹配方向为
     `KnowledgePoint.name.contains(LLM名)`——LLM 自由长名（「导数符号与函数单调性的关系」
     「平均变化率」「瞬时变化率与极限」「导数的乘法法则」…）均非 DB 名（仅 DR-01/02/03 三条导数 KP）子串 → 必 None；
  3) 实测该会话 steps 全部只有 kp_name 无 kp_code（DB plan 查证）；stall_count=12、detours=[]、
     last_routing_reason="rt_demo_confirm"（预算耗尽线 routing.py:269-280 先于 T6 stall 阶梯）；
  4) interaction_log 记录每轮 reason：`T18→expr_input[rt_material_failed]`、
     `guiding×counter_example×T0→errorhunt[R15]` —— R15 误概念剧本+物料链全败兜底接管，KG 溯源被跳过。
  既有渲染证据（历史会话）：种子演示会话中补课卡/检验/回归放行链路真实渲染（e2e student-socratic-detour-card
  PASS：补课卡=1、通过结果条=1；detour 卡出处徽标 SocraticCitations.vue 挂点 SocraticDetourCard.vue:31），
  但「讲解卡带教材出处引用」的 v4 新链路（kb_retrieve+citations）因上述断点未能在新会话复现。

### 运行方法学发现（读题幕 annotate tokens 判定）
- `_interval_f1`（ix_judge.py）为区间 tuple 精确集合匹配；前端闭区间 [i,i] vs 后端半开 target [i,i+1)
  tuple 永不相等 → 单点必错；相邻拖选合并 [i,i+1] 恰可命中词表兜底 target；
  LLM 标注（deepseek-v4.1-flash, temp0.2）稳定输出整句三大块 [[0,11),[11,14),[14,30)]，
  相邻段因前端重叠互删（toggleRange）无法同时提交——只有「拖选第一段」F1=1/3→0.5 过 partial 线。
  复算工具：tmp/diag_annotate_targets.py（只读调用 ModelRouter）。取证脚本以此实现 act1 稳定推进。
