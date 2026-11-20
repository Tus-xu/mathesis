"""交互形式选择器（CHAIN-DESIGN §4 / B1）——「任何步骤不得硬编码选择题」的机制保证

move-first 铁律：每一步先由主循环显式确定**教学动作 move**（probe_cause/elicit/
confirm/…），交互**形式**才由本规则引擎按五维算出：
    D1 阶段（phase×stage）→ D2 move → D3 tier 掌握层 → D4 题目特征 → D5 上步表现
代码中不存在「此处固定发选项」的下发点（main.py 的旧硬编码路径已删除）。

决策顺序（docstring 即规格，单测锁定）：
  ① 按 (phase, stage) 收缩合法集 LEGAL_FORMS_BY_STAGE
  ② 按 move 收缩（elicit 偏生成式、commit 类可选）
  ③ 按 traits 过滤（几何无图不发 annotate.figure、代数步优先 assemble）
  ④ 按 tier 定参数（面板规模/空位数/example 取舍——tier 的旋钮作用点）
  ⑤ 反疲劳与 choice 硬约束（R17/R19/R20）；无命中默认 free_text（R21，永不默认 choice）

【选择题恰当边界（成文纪律，单测锁定）】choice 只在四语境出现：
  ① 概念辨析/易混区分（R5）；② 误概念快筛（Eedi 模式）；
  ③ 低代价押注承诺且必追问理由（R8 route_commit）；④ 低代价出口（transfer 改条件点选）。
永不恰当：开场（R1-R4 保证零选项）；连续步骤作答；默认形式（R21）；
wrong 后的「再选一次」（R17）。choice 连续出现被 R20 硬禁止。

本模块纯函数、零 IO（与 policy.py 同层同纪律，VirtualME「transparent and
verifiable」）：可无 DB 单测；JUDGE_FNS 判定器注册表从 ix_judge 汇入（单一事实源）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.skills.socratic_solver import ix_judge

# ========== 形式枚举（§5 总表；V4 新增 5 形式 DESIGN §4） ==========

FORM_ANNOTATE = "annotate"  # 圈点标注（tokens/figure/lasso）
FORM_TRIAGE = "triage"  # 条件分拣三栏
FORM_RESTATE = "restate_check"  # 复述-批改反转
FORM_SEQUENCE = "sequence"  # 步骤排序/思路地图
FORM_ROUTE = "route_commit"  # 押注路线
FORM_ASSEMBLE = "assemble"  # 表达式拼装
FORM_CLOZE = "cloze"  # 填空模板（faded worked example）
FORM_ERRORHUNT = "errorhunt"  # 找错批注（含教师卡壳剧场）
FORM_SELFEX = "selfex"  # 自我解释选择
FORM_CHOICE = "choice"  # 思路选项（受限：socratic_step_choice 协议 KEEP）
FORM_FREE_TEXT = "free_text"  # 自由文本（V4 收窄为 last_resort 专用，§3.3 四语境）
# ---- V4 新增（DESIGN §4）----
FORM_BINARY = "binary"  # 二元/三元判断按钮组（R-二元必二元：判断时刻禁文本框）
FORM_NUMLINE = "numline"  # 数轴符号段染色/拖放定位（mode=sign/drag）
FORM_FIGURE_PROBE = "figure_probe"  # 图上点选/glider 探针
FORM_FIGURE_SLIDER = "figure_slider"  # 滑块参数试探
FORM_EXPR_INPUT = "expr_input"  # last_resort 结构化表达式输入（SymbolPalette+骨架，非裸文本框）

ALL_FORMS = (
    FORM_ANNOTATE,
    FORM_TRIAGE,
    FORM_RESTATE,
    FORM_SEQUENCE,
    FORM_ROUTE,
    FORM_ASSEMBLE,
    FORM_CLOZE,
    FORM_ERRORHUNT,
    FORM_SELFEX,
    FORM_CHOICE,
    FORM_FREE_TEXT,
    FORM_BINARY,
    FORM_NUMLINE,
    FORM_FIGURE_PROBE,
    FORM_FIGURE_SLIDER,
    FORM_EXPR_INPUT,
)

# 生成式（学生产出而非选择）——R14/R18 升档判据用
GENERATIVE_FORMS = frozenset(
    {FORM_ASSEMBLE, FORM_CLOZE, FORM_ANNOTATE, FORM_ERRORHUNT, FORM_SEQUENCE, FORM_EXPR_INPUT}
)
# 免打字形式（红线 2 验收口径）
TAP_FORMS = frozenset(
    {
        FORM_ANNOTATE,
        FORM_TRIAGE,
        FORM_RESTATE,
        FORM_SEQUENCE,
        FORM_ROUTE,
        FORM_ASSEMBLE,
        FORM_CLOZE,
        FORM_ERRORHUNT,
        FORM_SELFEX,
        FORM_BINARY,
        FORM_NUMLINE,
        FORM_FIGURE_PROBE,
        FORM_FIGURE_SLIDER,
    }
)
# 判断类形式（R-二元必二元验收锚点：「取正/取负」类时刻只允许这组渲染）
JUDGE_FORMS = frozenset({FORM_BINARY, FORM_NUMLINE})

# ========== 阶段 × 合法形式（§2.2 表；stage="" = guiding/detour 主循环） ==========

STAGE_READING = "reading"
STAGE_PLANNING = "planning"
STAGE_REFLECTING = "reflecting"
STAGE_TRANSFER = "transfer"

LEGAL_FORMS_BY_STAGE: dict[str, frozenset[str]] = {
    STAGE_READING: frozenset({FORM_ANNOTATE, FORM_TRIAGE, FORM_RESTATE, FORM_SELFEX}),
    STAGE_PLANNING: frozenset({FORM_SEQUENCE, FORM_ROUTE, FORM_ASSEMBLE, FORM_CLOZE, FORM_SELFEX}),
    "": frozenset(  # guiding 主循环（V4：+binary/numline/figure_probe/figure_slider/expr_input）
        {
            FORM_ASSEMBLE,
            FORM_CLOZE,
            FORM_ANNOTATE,
            FORM_ERRORHUNT,
            FORM_SELFEX,
            FORM_FREE_TEXT,
            FORM_CHOICE,
            FORM_BINARY,
            FORM_NUMLINE,
            FORM_FIGURE_PROBE,
            FORM_FIGURE_SLIDER,
            FORM_EXPR_INPUT,
        }
    ),
    STAGE_REFLECTING: frozenset({FORM_SELFEX, FORM_FREE_TEXT}),
    STAGE_TRANSFER: frozenset(
        {
            FORM_CHOICE,
            FORM_ERRORHUNT,
            FORM_FREE_TEXT,
            FORM_BINARY,
            FORM_CLOZE,
            FORM_NUMLINE,
            FORM_ASSEMBLE,
        }
    ),
    "detour": frozenset(  # V4：检验形式全集合（§7.2：删 tier>EMERGING free_text 直返）
        {FORM_CLOZE, FORM_ASSEMBLE, FORM_FREE_TEXT, FORM_BINARY, FORM_NUMLINE, FORM_EXPR_INPUT}
    ),
}

# last_resort 例外（§3.3 四语境）：free_text 仅在以下 reason_code 下可下发
LAST_RESORT_CONTEXTS = frozenset(
    {"rt_material_failed", "rt_expert_withdraw", "rt_anti_fake", "rt_judge_fallback"}
)


@dataclass(frozen=True)
class FormDecision:
    """形式决策产物：form + move + reason（规则号+维度快照）+ params（tier 旋钮）"""

    form: str
    move: str
    reason: str
    params: dict = field(default_factory=dict)


def _decision(form: str, move: str, rule: str, dims: str, **params) -> FormDecision:
    return FormDecision(form=form, move=move, reason=f"{dims}→{form}[{rule}]", params=params)


def choose_form(
    *,
    phase: str,
    stage: str = "",
    move: str,
    tier: int = 1,
    traits: dict | None = None,
    last_perf: dict | None = None,
    scaffold_pos: int = 0,
    history: list[str] | None = None,
) -> FormDecision:
    """交互形式决策（R1-R21 顺序匹配；规则号进 reason 与遥测）。

    参数：
      phase/stage：D1 阶段（stage 子键，guiding 中段为 ""）
      move：D2 教学动作（第一输入——move-first 铁律）：
        mark/clarify/discriminate | sequence/commit/demonstrate |
        elicit/probe_cause/counter_example/hint_ladder/confirm |
        check | self_explain/metacog | problem_pose/critique
      tier：D3 掌握层 0-3（§7 输出）
      traits：D4 题目特征 {has_figure, is_algebraic, is_geometric, is_wordy,
        multi_solution, steps_count, is_sign_judgment(V4), has_interval_semantics(V4)}
      last_perf：D5 上一步表现 {verdict, uptake, latency_ms, form_used,
        consecutive_same_form, hint_count, hypothesis_stuck, misconception,
        stall_count(V4 无效轮计数，routing.record_stall 维护)}
      scaffold_pos：现状五档档位（选择器输入维，不替代档位）
      history：本会话已用形式序列（防疲劳）
    """
    traits = traits or {}
    perf = last_perf or {}
    tier = max(0, min(int(tier), 3))
    stage_key = stage if stage else ("" if phase != "detour" else "detour")
    dims = f"{phase}{'×' + stage if stage else ''}×{move}×T{tier}"

    consecutive = int(perf.get("consecutive_same_form") or 0)
    last_form = str(perf.get("form_used") or "")
    last_verdict = str(perf.get("verdict") or "")
    hint_count = int(perf.get("hint_count") or 0)
    stuck = bool(perf.get("hypothesis_stuck"))
    # V4 D5：无效轮计数（wrong/partial/skipped 均计）——判断时刻升格输入
    stall_count = int(perf.get("stall_count") or 0)

    # ---------- ① 阶段收缩 ----------
    legal = set(LEGAL_FORMS_BY_STAGE.get(stage_key, LEGAL_FORMS_BY_STAGE[""]))
    # R20 硬约束：choice 永不在 opening 出现；wrong 后禁 choice（R17）。
    # V4 R17 例外（DESIGN §4.2）：禁令只针对 choice——binary 不在禁列：
    # wrong 后允许 binary，「再判一次」正是低成本的 slip 检查（单测锁定）。
    choice_banned = phase == "opening" or last_verdict == "wrong"
    if consecutive >= 1 and last_form in {FORM_CHOICE, FORM_SELFEX}:
        choice_banned = True  # choice/selfex 永不连续
    if choice_banned:
        legal.discard(FORM_CHOICE)
    selfex_banned = consecutive >= 1 and last_form == FORM_SELFEX
    if selfex_banned:
        legal.discard(FORM_SELFEX)

    # ---------- ②③④⑤ 规则顺序匹配 ----------
    # R4 reading 第二幕：复述-批改反转
    if stage_key == STAGE_READING and move == "clarify" and FORM_RESTATE in legal:
        return _decision(FORM_RESTATE, move, "R4", dims)
    # R5 reading 题型辨析（KC 命中易混对）
    if stage_key == STAGE_READING and move == "discriminate" and FORM_SELFEX in legal:
        return _decision(FORM_SELFEX, move, "R5", dims, require_evidence=True)
    # R1-R3 reading 第一幕（mark）：图/长题/短题三选一
    if stage_key == STAGE_READING and move == "mark":
        if traits.get("has_figure") and FORM_ANNOTATE in legal:
            return _decision(FORM_ANNOTATE, move, "R1", dims, mode="figure")
        if traits.get("is_wordy") and FORM_TRIAGE in legal:
            return _decision(
                FORM_TRIAGE,
                move,
                "R2",
                dims,
                pre_sorted=1 if tier == 0 else 0,
                distractors=1 + (1 if tier >= 2 else 0),
            )
        if FORM_ANNOTATE in legal:
            return _decision(FORM_ANNOTATE, move, "R3", dims, mode="tokens")

    # R6 planning T0 首见题型：worked example 导览 → cloze 骨架
    if stage_key == STAGE_PLANNING and move == "demonstrate" and FORM_CLOZE in legal:
        return _decision(
            FORM_CLOZE, move, "R6", dims, mode="worked_example", blanks=1 + min(tier, 1)
        )
    # R7 planning 思路地图
    if stage_key == STAGE_PLANNING and move == "sequence" and FORM_SEQUENCE in legal:
        return _decision(FORM_SEQUENCE, move, "R7", dims, distractors=1 + (1 if tier >= 2 else 0))
    # R8 planning 押注（多解法且 tier≥T1）
    if (
        stage_key == STAGE_PLANNING
        and move == "commit"
        and traits.get("multi_solution")
        and tier >= 1
        and FORM_ROUTE in legal
    ):
        return _decision(FORM_ROUTE, move, "R8", dims, require_reason=True)

    # guiding / detour 主循环
    if stage_key in ("", "detour"):
        # ---- V4 R-judge（DESIGN §4.2，RC3 修正：置于 R15/R16 之前——「判断时刻必
        # 按钮/数轴」优先级高于误概念剧本，防 R15 errorhunt 抢走符号判断步的形式分发；
        # 同时仍先于 R9/R10，防代数/图象规则截胡。规则顺序单测锁定）：
        # D5 stall_count 消费：同形式连败 ≥2 升格数轴表征（与 T7 换表征口径一致）
        if move in ("elicit", "probe_cause") and traits.get("is_sign_judgment"):
            escalate_numline = traits.get("has_interval_semantics") or stall_count >= 2
            if escalate_numline and FORM_NUMLINE in legal:
                return _decision(FORM_NUMLINE, move, "R-judge", dims, mode="sign")
            if FORM_BINARY in legal:
                return _decision(FORM_BINARY, move, "R-judge", dims)
        # R15 wrong 且假设卡死 → 误概念剧本 conflict 幕（禁止同形式文本追问）
        if last_verdict == "wrong" and stuck and FORM_ERRORHUNT in legal:
            mode = "teacher_stuck" if perf.get("misconception") == "calculation" else "conflict"
            return _decision(FORM_ERRORHUNT, "counter_example", "R15", dims, mode=mode)
        # R16 wrong 且公式类误概念且低 tier → cloze 补公式空位
        if (
            last_verdict == "wrong"
            and perf.get("misconception") == "formula"
            and tier <= 1
            and FORM_CLOZE in legal
        ):
            return _decision(FORM_CLOZE, "probe_cause", "R16", dims, blanks=2)
        # R18 上步生成式答对 → 下一步前先 selfex（答对必追问理由，防猜对即通过）
        if (
            last_verdict == "correct"
            and last_form in GENERATIVE_FORMS
            and move == "confirm"
            and not perf.get("fast_path")
            and FORM_SELFEX in legal
        ):
            return _decision(FORM_SELFEX, move, "R18", dims)
        # R19 hint 已发 2 次仍未 take-up → 改形式不供提示（gaming 防御）
        if move == "hint_ladder" and hint_count >= 2:
            if FORM_ASSEMBLE in legal and traits.get("is_algebraic"):
                return _decision(FORM_ASSEMBLE, "elicit", "R19", dims, palette_size=6 + 2 * tier)
            if FORM_CLOZE in legal and tier < 3:
                return _decision(FORM_CLOZE, "elicit", "R19", dims, blanks=4 - tier)
        # R13 档位≥3 且熟手 → 不发 example，free_text 深追
        # 2026-10-28 修复：熟手撤架必须有「本步刚刚做对」的证据，且学生不是求助状态——
        # 否则卡壳学生被抬到档 3 后会拿到最高输入税的文本框（真实会话实测）。
        if (
            scaffold_pos >= 3
            and tier == 3
            and last_verdict == "correct"
            and not perf.get("help_signal")
        ):
            return _decision(FORM_FREE_TEXT, move, "R13", dims)
        # R12 档3 且 tier≤T1 → worked example 展示 + cloze 模仿（Renkl fading）
        if scaffold_pos == 3 and tier <= 1 and FORM_CLOZE in legal:
            return _decision(FORM_CLOZE, move, "R12", dims, mode="imitate", blanks=4 - tier)
        # R11 补全档（档2=cloze 天然同构）
        if scaffold_pos == 2 and tier < 3 and FORM_CLOZE in legal:
            return _decision(FORM_CLOZE, move, "R11", dims, blanks=max(1, 4 - tier))
        # R-figure（V5 P0-3）：function 图 + 有可点目标 → figure_probe 优先于 annotate。
        # 位置在 R11/R12 之后（低档先沿用 cloze 模仿），R10 之前；符号判断仍由 R-judge 先截胡。
        if (
            move in ("elicit", "probe_cause")
            and traits.get("figure_probe_ready")
            and FORM_FIGURE_PROBE in legal
        ):
            return _decision(FORM_FIGURE_PROBE, move, "R-figure", dims, mode="point")
        # R10 几何/图像步有图 → 图上点选
        if move == "elicit" and traits.get("has_figure") and FORM_ANNOTATE in legal:
            return _decision(FORM_ANNOTATE, move, "R10", dims, mode="figure")
        # R9 代数步 → 表达式拼装（面板=tier 旋钮；T3 撤面板）
        if move == "elicit" and traits.get("is_algebraic") and tier < 3 and FORM_ASSEMBLE in legal:
            return _decision(
                FORM_ASSEMBLE, move, "R9", dims, palette_size=6 + 2 * tier, distractor_symbols=2
            )
        # R14 T3 连续 2 步独立吸收 → 撤架升格 free_text
        if (
            tier == 3
            and perf.get("uptake") == "absorbed"
            and consecutive >= 1
            and last_form in GENERATIVE_FORMS
        ):
            return _decision(FORM_FREE_TEXT, move, "R14", dims)
        # detour 检验题：跟随 tier
        if stage_key == "detour" and move in ("check", "elicit"):
            if tier <= 1 and FORM_CLOZE in legal:
                return _decision(FORM_CLOZE, move, "R7d", dims, blanks=2)
            if FORM_ASSEMBLE in legal and traits.get("is_algebraic"):
                return _decision(FORM_ASSEMBLE, move, "R9d", dims, palette_size=6 + 2 * tier)

    # reflecting：self_explain
    if (
        stage_key == STAGE_REFLECTING
        and move in ("self_explain", "metacog")
        and FORM_SELFEX in legal
    ):
        return _decision(FORM_SELFEX, move, "R-selfex", dims, options=2 + min(tier, 2))

    # transfer：problem_pose（改条件点选）/ critique（找错批改 AI）
    if stage_key == STAGE_TRANSFER:
        if move == "problem_pose" and FORM_CHOICE in legal:
            return _decision(FORM_CHOICE, move, "R-pose", dims, mode="pose")
        if move == "critique" and FORM_ERRORHUNT in legal:
            return _decision(FORM_ERRORHUNT, move, "R-critique", dims)

    # R20 反疲劳硬闸：连续同形式 ≥2 → 强制换邻档形式
    if consecutive >= 2 and last_form:
        alt = [
            f
            for f in (
                FORM_ASSEMBLE,
                FORM_CLOZE,
                FORM_ERRORHUNT,
                FORM_SEQUENCE,
                FORM_BINARY,
                FORM_NUMLINE,
            )
            if f in legal and f != last_form
        ]
        if alt:
            pick = alt[0]
            return _decision(pick, move, "R20", dims, rotated_from=last_form)

    # R21 默认与降级（V4 重写，DESIGN §4.2/§3.3）：free_text 不再是默认形式——
    # 按 COGNITIVE_ACTION_MAP 认知动作映射决策（routing.py 常量表，两路径共享），
    # free_text 仅 §3.3 四语境可下发（熟手撤架 R13/R14 已在前序规则返回）：
    # 判断→binary/numline；选择→selfex 等；排序→sequence；标注→numline/figure_probe/annotate；
    # 构造→cloze/assemble/expr_input（tier 旋钮：T3 不用 cloze——TIER_RULES.cloze_blanks=None 口径）。
    # 物料链全败的终极兜底（rt_material_failed→expr_input→free_text 卡带 last_resort
    # 标签）在 main 下发层处置，不经本规则。
    from app.skills.socratic_solver.routing import COGNITIVE_ACTION_MAP

    # T3 熟手撤架（§3.3 四语境之一，R-撤架语义 KEEP）：tier=3 撤面板/撤例题，
    # free_text 深追（下发层带 rt_expert_withdraw last_resort 标签）——
    # 与 R13（scaffold≥3）/R14（连续独立吸收）共同构成 T3 撤架路径族
    if tier >= 3 and last_verdict == "correct" and not perf.get("help_signal"):
        return _decision(FORM_FREE_TEXT, move, "R21", dims, expert_withdraw=True)
    if traits.get("is_sign_judgment") and FORM_BINARY in legal:
        return _decision(FORM_BINARY, move, "R21", dims)
    construct_chain = (
        [FORM_ASSEMBLE, FORM_CLOZE, FORM_EXPR_INPUT]
        if tier >= 3
        else COGNITIVE_ACTION_MAP["construct"]
    )
    action_chain = [
        ("construct", construct_chain),
        ("annotate", COGNITIVE_ACTION_MAP["annotate"]),
        ("judge", COGNITIVE_ACTION_MAP["judge"]),
        ("select", COGNITIVE_ACTION_MAP["select"]),
        ("order", COGNITIVE_ACTION_MAP["order"]),
    ]
    # V5 P4 §8.5：表征偏好只调整等价候选顺序；不覆盖 R-judge/R15/R17 等安全规则
    pref = str(traits.get("pref_family") or "")
    if pref == "visual":
        action_chain.sort(key=lambda x: 0 if x[0] == "annotate" else 1)
    elif pref == "verbal":
        action_chain.sort(key=lambda x: 0 if x[0] == "select" else 1)
    for _action, chain in action_chain:
        for candidate in chain:
            if candidate in legal and candidate != FORM_FREE_TEXT:
                return _decision(candidate, move, "R21", dims)
    return _decision(FORM_FREE_TEXT, move, "R21", dims)


# ========== 判定器注册表（§5.10 判定网关消费；choice 走既有选项比对不在此） ==========
# V4（DESIGN §4.3）：合并注册表 JUDGES ∪ JUDGES_V4——ix_judge_v4 自含（避免循环导入），
# judge 网关（ix_judge.judge）改查本合并表。此处函数内导入防环。

JUDGE_FNS: dict = dict(ix_judge.JUDGES)


def _merged_judges() -> dict:
    """JUDGES ∪ JUDGES_V4（惰性合并；ix_judge_v4 不反向依赖本模块的注册表）。"""
    from app.skills.socratic_solver import ix_judge_v4

    merged = dict(ix_judge.JUDGES)
    merged.update(ix_judge_v4.JUDGES_V4)
    return merged
