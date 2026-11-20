"""诊断路由引擎纯函数层（student-guided-solving-v4 DESIGN §5 / B1）

每回合的学生应答 → 交互解析（main 层）→ BKT 掌握概率更新（bkt_turn）→
规则路由（route_turn 决策表 T0-T18）→ main 层按 RoutingDirective 出卡。
与 policy.py 同层同纪律：**纯函数、零 DB、零 LLM、可无 IO 单测**；main.py 只做
IO（读写 plan.routing_state、查 kp_graph/kb、发卡）。

决策表 T0-T18（DESIGN §5.3，顺序匹配首条命中即出）承接**每轮应答之后**的反应轮；
步骤入场/回归的选型由 interactions.choose_form 决定（分工声明见 DESIGN §4.2 第 2 条）。
「恰到好处」平衡规则（裁决 8）写死在决策表里：
- 引导 2 次无效即停：T6 阈值 stall_count≥2（无效轮，wrong/partial/skipped 均计）；
- 禁止 0 引导就讲解：首错 T5 无条件命中，永不落 T18；
- 禁止无限追问：T5→T6→T8→T9→T-DEMO→T10 有限阶梯；
- 讲完必检验：T12→T13 无旁路；检验未通过不得 bridge（T15/T16 与 T17 互斥）；
- 出口不与补课抢点：T0b bypass 出口先于 T4 求助诊断（对齐 G6 语义）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.bkt import BKTParams, bkt_update

# ========== 常量表（DESIGN §4.2 / §4.3 / §5.6；行业基准常数，声明需后续数据校准） ==========

# R-认知动作映射：判断→按钮组；选择→单/多选卡；排序→卡片拖拽；
# 标注→数轴/图上交互；构造→受限填空。判断时刻必按钮/数轴——禁文本框（R-二元必二元）。
COGNITIVE_ACTION_MAP: dict[str, list[str]] = {
    "judge": ["binary", "numline"],
    "select": ["selfex", "triage", "choice", "errorhunt"],
    "order": ["sequence"],
    "annotate": ["numline", "figure_probe", "annotate"],
    "construct": ["cloze", "assemble", "expr_input"],
}

# R-图象对象优先（判断/标注候选内部排序：几何/图象对应物时 figure_probe 前置）
FIGURE_FIRST_CYCLE: dict[str, list[str]] = {
    "judge": ["binary", "numline"],
    "annotate": ["figure_probe", "numline", "annotate"],
}

# 换表征重练轮换（T7）：判断→排序→标注
REPRESENTATION_CYCLE: list[str] = ["binary", "sequence", "numline"]

# 检验失败换形式轮换（T15，FEEDBACK_CYCLE）
FEEDBACK_CYCLE: list[str] = ["cloze", "binary", "numline", "assemble"]

# 形式基准作答时长 ms（脆弱判定「慢而对」基线；行业基准常数，需后续数据校准）
FORM_BASE_MS: dict[str, int] = {
    "binary": 8_000,
    "choice": 10_000,
    "cloze": 20_000,
    "numline": 25_000,
    "assemble": 25_000,
    "figure_probe": 30_000,
    "figure_slider": 30_000,
    "annotate": 30_000,
    "expr_input": 40_000,
    "free_text": 45_000,
}

# 形式猜测率（p_g 按 BKTParams 校准传参；DESIGN §4.1 表 p_g 列）
FORM_BKT_GUESS: dict[str, float] = {
    "binary": 0.35,
    "choice": 0.20,
    "selfex": 0.20,
    "cloze": 0.08,
    "numline": 0.10,
    "figure_probe": 0.08,
    "figure_slider": 0.05,
    "annotate": 0.10,
    "assemble": 0.05,
    "expr_input": 0.05,
    "sequence": 0.05,
    "free_text": 0.10,
}

# 脆弱掌握判据（R5）：correct ∧ (spent_ms > 2×基准 ∨ edit_count≥2)
FRAGILE_MS_FACTOR = 2.0
FRAGILE_EDIT_COUNT = 2

# T1 退出补救练习判据（Corbett & Anderson 1995 同口径）
P_KNOWN_EXIT = 0.95

# 默认先验（p_known 首值：plan.tier_snapshot 无记录时保守先验，与 policy.tier_of 同口径）
DEFAULT_PRIOR = 0.3

# 同形式连败阶梯升级阈值（T8/T9）
SAME_FORM_FAIL_STREAK_LADDER = 2
LADDER_MAX = 3  # L1-L3 阶梯档位；L4 孪生题为 ladder≥3 后的换数轮


# ========== 数据结构 ==========


@dataclass
class RoutingInputs:
    """route_turn 决策表输入（全部由 main 层从 plan/session 组装）"""

    verdict: str = ""  # correct/partial/wrong/skipped
    form: str = ""  # 本轮交互形式
    p_known: float = DEFAULT_PRIOR  # 本步节点 BKT 后验（更新前）
    stall_count: int = 0  # 无效轮计数（wrong/partial/skipped 均计；correct 清零）
    same_form_fail_streak: int = 0  # 同形式连续失败次数
    help_signal: bool = False  # 本轮是否显式求助
    help_count: int = 0  # step.help_count（消费既有键）
    bypass_detected: bool = False  # G6 bypass 判定（policy.bypass_detected）
    fragile: bool = False  # 慢而对/多改选 → 脆弱掌握
    hypothesis_stuck: bool = False
    misconception: str | None = None
    budget_used: bool = False  # 轮次预算耗尽（policy.round_exhausted）
    ladder: int = 1  # 当前阶梯级（1=L1 … 3=L3；4=L4 孪生）
    detour_available: bool = True  # G9 预算 ∧ 非 blocked ∧ 非零邻接
    detour_done: bool = False  # 本步已做过 detour
    demo_issued: bool = False  # 已示范
    demo_deferrals: int = 0  # 示范拒绝次数（demo_retry 计数）
    exit_offer: bool = False  # 出口已提出
    was_revealed: bool = False
    traits: dict = field(default_factory=dict)  # is_sign_judgment/has_figure/is_algebraic…
    kb_available: bool = True  # kb 内容源可用（降级声明用）
    check_rounds: int = 0  # detour 检验内失败轮次
    attempt_no: int = 1  # detour 绕行尝试序号


@dataclass(frozen=True)
class RoutingDirective:
    """决策表产物：action + 形式/阶梯/理由（rt_* 进 meta.socratic.routing_reason
    与 LearningEvent payload——「形式与路由是策略决策」的验收面）"""

    action: str  # advance|probe|teach|check|transfer|bridge|ladder_up|twin|exit_offer|recard|retry|guide|nudge|demo_confirm|check_retry
    form: str | None = None
    ladder: int = 1
    reason_code: str = ""
    gap_kp: str | None = None
    hint_level: int = 0  # L1 线索级（0=不带 hints）


# ========== routing_state 读写 helper（plan JSONB 新键，零迁移） ==========


def ensure_routing_state(plan: dict) -> dict:
    """幂等取 plan.routing_state（缺省 {}）；步节点键 s{n} 按需惰性建。"""
    rs = plan.setdefault("routing_state", {})
    if not isinstance(rs, dict):
        plan["routing_state"] = {}
        rs = plan["routing_state"]
    return rs


def step_node(plan: dict, step_no: int, *, create: bool = False) -> dict:
    """取（或建）步节点 {p_known, fragile, stall_count, ladder, form_fail_streak, last_form}。"""
    rs = ensure_routing_state(plan)
    key = f"s{int(step_no or 0)}"
    node = rs.get(key)
    if not isinstance(node, dict):
        node = {}
        if create:
            rs[key] = node
    return node


def init_step_node(plan: dict, step_no: int, p_known: float | None) -> dict:
    """步切换/入场时初始化（p_known 首值 = plan.tier_snapshot 的 mastery/bkt_p；
    无记录 → DEFAULT_PRIOR 保守先验）。幂等：已有节点不覆盖既有值。"""
    node = step_node(plan, step_no, create=True)
    node.setdefault("p_known", DEFAULT_PRIOR if p_known is None else float(p_known))
    node.setdefault("fragile", False)
    node.setdefault("stall_count", 0)
    node.setdefault("ladder", 1)
    node.setdefault("form_fail_streak", 0)
    node.setdefault("last_form", "")
    return node


# ========== ② BKT 在线更新（DESIGN §5.1② / §5.4） ==========


def bkt_turn(
    state: dict,
    *,
    step_no: int,
    verdict: str,
    form: str,
    spent_ms: int = 0,
    edit_count: int = 0,
) -> tuple[float, bool]:
    """会话内 BKT 在线更新（纯函数）：
    state = plan.routing_state（就地更新 s{n} 节点）；
    返回 (p_after, fragile_flag)。
    - p_g 按形式校准（FORM_BKT_GUESS），evidence_weight 由调用方按档位×形式权重折算后传入不适用——
      此处只做会话内在线口径：evidence_weight=1.0（持久层 _update_mastery 才乘档位权重）；
    - 脆弱判定：correct ∧ (spent_ms > 2×FORM_BASE_MS[form] ∨ edit_count ≥ 2) → fragile=True；
    - skipped（跳过语义折半证据）按 wrong 口径更新但另记 skipped 键（不判 fragile）。"""
    node = step_node(state, step_no, create=True)
    node.setdefault("p_known", DEFAULT_PRIOR)
    p = float(node.get("p_known") or DEFAULT_PRIOR)
    correct = verdict == "correct"
    skipped = verdict == "skipped"  # 跳过语义折半证据：按未掌握口径更新，不判 fragile
    p_g = FORM_BKT_GUESS.get(str(form or ""), 0.15)
    params = BKTParams(p_g=p_g)
    p_new = bkt_update(p, correct and not skipped, params=params, evidence_weight=1.0)
    fragile = False
    if correct and not skipped:
        base_ms = FORM_BASE_MS.get(str(form or ""), 30_000)
        fragile = (spent_ms > FRAGILE_MS_FACTOR * base_ms) or (
            int(edit_count or 0) >= FRAGILE_EDIT_COUNT
        )
        if fragile:
            node["fragile"] = True
    node["p_known"] = p_new
    node["last_form"] = str(form or "")
    return p_new, bool(node.get("fragile"))


# ========== ④ 规则路由决策表（DESIGN §5.3 T0-T18，顺序匹配首条命中即出） ==========


def route_turn(inputs: RoutingInputs) -> RoutingDirective:
    """每回合应答之后的规则路由（T0-T18）。顺序即规格，规则号进 reason_code。"""
    v = inputs.verdict
    stall = int(inputs.stall_count or 0)
    ladder = max(1, min(int(inputs.ladder or 1), LADDER_MAX))

    # T0 interact 防伪失败：文本判答兜底（main 层 KEEP），遥测补记 reason_code
    if v == "anti_fake":
        return RoutingDirective(
            "retry", form="free_text", ladder=ladder, reason_code="fallback_anti_fake"
        )
    # T0b bypass 出口优先于一切诊断/补课（G6 语义：求助 ≥2 次时出口先于再次诊断）
    if inputs.bypass_detected and not inputs.exit_offer and not inputs.was_revealed:
        return RoutingDirective("exit_offer", ladder=ladder, reason_code="rt_bypass_exit")
    # T1 correct ∧ p_known≥0.95 ∧ ¬fragile → 退出补救练习，推进
    if v == "correct" and not inputs.fragile and inputs.p_known >= P_KNOWN_EXIT:
        return RoutingDirective("advance", ladder=ladder, reason_code="rt_mastered_exit")
    # T2 correct ∧ fragile → 正常推进 + 脆弱标记回流，tier 不升档
    if v == "correct" and inputs.fragile:
        return RoutingDirective(
            "advance", form="selfex", ladder=ladder, reason_code="rt_fragile_pass"
        )
    # T3 correct（普通）→ selfex 快检后推进
    if v == "correct":
        return RoutingDirective("advance", form="selfex", ladder=ladder, reason_code="rt_confirm")
    # T3b selfex/误解映射答错（no_penalty）→ 结构化误解辨析卡（Z1）
    if v == "misconception_recheck":
        return RoutingDirective(
            "guide",
            form=_pick(inputs.traits, "select", "binary"),
            ladder=ladder,
            reason_code="rt_misconception_recheck",
        )
    # T3c clarification（guiding）→ nudge 卡收尾（Z2）
    if v == "clarify":
        return RoutingDirective("nudge", ladder=ladder, reason_code="rt_clarify_nudge")
    # T3d off_topic → nudge 卡收尾（Z3）
    if v == "off_topic":
        return RoutingDirective("nudge", ladder=ladder, reason_code="rt_offtopic_nudge")
    # T3e detour 检验子环 clarification → nudge 卡（Z5）
    if v == "detour_clarify":
        return RoutingDirective("nudge", ladder=ladder, reason_code="rt_detour_clarify_nudge")
    # T4 wrong/partial ∧ help 强信号 ∧ ¬T0b：先探测不放水（help_count==1 → probe；
    # ≥2 且未命中 bypass（有真实进展）→ 直接 teach）
    if v in ("wrong", "partial") and inputs.help_signal:
        if int(inputs.help_count or 0) >= 2 and inputs.detour_available:
            return RoutingDirective(
                "teach",
                ladder=ladder,
                reason_code="rt_help_detour",
            )
        return RoutingDirective(
            "probe",
            form=_pick(inputs.traits, "judge", "binary"),
            ladder=ladder,
            reason_code="rt_help_detour",
        )

    if v in ("wrong", "partial", "skipped"):
        # T5 首错无条件命中（stall_count==1）：必引导，禁止 0 引导就讲解
        if stall <= 1:
            slip = inputs.misconception in {"calculation"} or inputs.misconception is None
            if slip:
                # 同形式重试 + L1 高亮线索（不改形式）
                return RoutingDirective(
                    "guide",
                    form=inputs.form or None,
                    ladder=ladder,
                    hint_level=1,
                    reason_code="rt_first_fail_guide",
                )
            # 概念性 → 换认知动作形式追问 + L1（不回溯不讲解）
            return RoutingDirective(
                "guide",
                form=_switch_action_form(inputs.traits, inputs.form),
                ladder=ladder,
                hint_level=1,
                reason_code="rt_first_fail_guide",
            )
        # T6 stall≥2 ∧ 本步未做 detour ∧ 预算可用 → KG 溯源微补救
        if stall >= 2 and not inputs.detour_done and inputs.detour_available:
            return RoutingDirective(
                "probe",
                form=_pick(inputs.traits, "judge", "binary"),
                ladder=ladder,
                reason_code="rt_gap_detour",
            )
        # T7 stall≥2 ∧ detour 不可用（零邻接/blocked/预算尽）→ 换表征重练
        # （判断→排序→标注轮换；结构性不会先换形式不回溯）
        if stall >= 2 and not inputs.detour_available:
            return RoutingDirective(
                "recard",
                form=_representation_next(inputs.form),
                ladder=ladder,
                reason_code="rt_recard",
            )
        # T8 同形式连败≥2 ∧ ladder<3 → 阶梯升级一级（L2 概念卡 / L3 拆步）
        if inputs.same_form_fail_streak >= SAME_FORM_FAIL_STREAK_LADDER and ladder < LADDER_MAX:
            return RoutingDirective(
                "ladder_up",
                form=_pick(inputs.traits, "construct", "cloze"),
                ladder=ladder + 1,
                reason_code="rt_ladder_up",
            )
        # T9 ladder≥3 ∧ 同形式连败≥2 → L4 换数孪生题（复用 detour 换数生成管线）
        if (
            ladder >= LADDER_MAX
            and inputs.same_form_fail_streak >= SAME_FORM_FAIL_STREAK_LADDER
            and inputs.detour_available
        ):
            return RoutingDirective("twin", ladder=LADDER_MAX, reason_code="rt_twin")
        # T-DEMO / T-DEMO2 / T10：预算耗尽线（RC2 次序修正：置于 T6/T7 KG 溯源补救线
        # 之后——DESIGN §5.3 表序 T5→T6→T7→T8→T9→T-DEMO→T-DEMO2→T10。stall 触发的
        # 补救路由不得被回合预算线短路：预算耗尽 ∧ stall≥2 ∧ detour 尚可用时先溯源
        # 补课（detour 有独立 G9 名额，与回合预算两回事），demo/exit 确认制只接管
        # 补救线之外的回合；demo_retry 限 1 次，防确认卡无限循环）
        if inputs.budget_used:
            directive = _budget_directive(inputs, ladder)
            if directive is not None:
                return directive
        # 兜底：换形式继续引导（有限阶梯内）
        return RoutingDirective(
            "guide",
            form=_switch_action_form(inputs.traits, inputs.form),
            ladder=ladder,
            reason_code="rt_first_fail_guide",
        )

    # T11-T17（detour 五段）由 detour 分流内独立消费（main._on_detour_attempt）；
    # route_turn 对 detour 内语境的裁决如下（stage 经 verdict 别名传入）：
    if v == "probe_pass":
        return RoutingDirective("teach", ladder=ladder, reason_code="rt_probe_pass")
    if v == "probe_fail":
        return RoutingDirective("teach", ladder=ladder, reason_code="rt_teach")
    if v == "teach_done":
        return RoutingDirective("check", ladder=ladder, reason_code="rt_check")
    if v == "check_pass":
        return RoutingDirective("transfer", ladder=ladder, reason_code="rt_transfer")
    if v == "check_fail_first":
        return RoutingDirective(
            "check_retry",
            form=_feedback_next(inputs.form),
            ladder=ladder,
            reason_code="rt_check_retry",
        )
    if v == "check_fail_repeat":
        if inputs.attempt_no >= 2:
            return RoutingDirective("bridge", ladder=ladder, reason_code="rt_check_fail")
        return RoutingDirective("ladder_up", ladder=ladder + 1, reason_code="rt_check_fail")
    if v == "transfer_pass":
        return RoutingDirective("bridge", ladder=ladder, reason_code="rt_bridge")
    if v == "transfer_fail":
        return RoutingDirective("bridge", ladder=ladder, reason_code="rt_bridge")

    # 预算安全网（RC2）：预算耗尽对任何流到此处 verdict（未知/空 verdict）都必须有
    # demo/exit 确认归宿——「预算耗尽必有出口」的旧保证不因次序调整丢失
    if inputs.budget_used:
        directive = _budget_directive(inputs, ladder)
        if directive is not None:
            return directive

    # T18 以上无可下发形式（traits 缺失/物料链全败）→ expr_input（必带 last_resort）
    return RoutingDirective(
        "guide",
        form="expr_input",
        ladder=ladder,
        reason_code="rt_last_resort",
    )


def _budget_directive(inputs: RoutingInputs, ladder: int) -> RoutingDirective | None:
    """T-DEMO / T-DEMO2 / T10 预算耗尽线（demo_retry 限 1 次防确认卡无限循环）。"""
    if not inputs.demo_issued and int(inputs.demo_deferrals or 0) == 0:
        return RoutingDirective("demo_confirm", ladder=ladder, reason_code="rt_demo_confirm")
    if not inputs.demo_issued and int(inputs.demo_deferrals or 0) >= 1:
        return RoutingDirective("exit_offer", ladder=ladder, reason_code="rt_demo_declined_exit")
    return RoutingDirective("exit_offer", ladder=ladder, reason_code="rt_exit_offer")


# ========== 认知动作选择 helpers ==========


def _pick(traits: dict, action: str, default: str) -> str:
    """按认知动作候选链选第一个可行形式（R-图象对象优先：annotate 动作下有图前置 figure_probe）。"""
    candidates = list(COGNITIVE_ACTION_MAP.get(action, [default]))
    if traits.get("has_figure") and action in FIGURE_FIRST_CYCLE:
        candidates = list(FIGURE_FIRST_CYCLE[action]) + [
            c for c in candidates if c not in FIGURE_FIRST_CYCLE[action]
        ]
    # 区间语义 → numline 优先（R-区间答案不让学生打字）
    if (
        traits.get("is_sign_judgment")
        and action == "judge"
        and traits.get("has_interval_semantics")
    ):
        candidates = ["numline", "binary"]
    for c in candidates:
        return c
    return default


def _switch_action_form(traits: dict, current_form: str | None) -> str:
    """T5 概念性首错：换认知动作形式（当前形式的动作类别之外的最近邻）。"""
    cur = str(current_form or "")
    cur_action = next((a for a, forms in COGNITIVE_ACTION_MAP.items() if cur in forms), None)
    order = ["judge", "select", "order", "annotate", "construct"]
    for action in order:
        if action == cur_action:
            continue
        form = _pick(traits, action, COGNITIVE_ACTION_MAP[action][0])
        if form and form != cur:
            return form
    return "cloze"


def _representation_next(current_form: str | None) -> str:
    """T7 换表征重练：REPRESENTATION_CYCLE 轮换取下一形式。"""
    cur = str(current_form or "")
    if cur in REPRESENTATION_CYCLE:
        idx = REPRESENTATION_CYCLE.index(cur)
        return REPRESENTATION_CYCLE[(idx + 1) % len(REPRESENTATION_CYCLE)]
    return REPRESENTATION_CYCLE[0]


def _feedback_next(current_form: str | None) -> str:
    """T15 检验失败换形式：FEEDBACK_CYCLE 轮换取下一形式。"""
    cur = str(current_form or "")
    if cur in FEEDBACK_CYCLE:
        idx = FEEDBACK_CYCLE.index(cur)
        return FEEDBACK_CYCLE[(idx + 1) % len(FEEDBACK_CYCLE)]
    return FEEDBACK_CYCLE[0]


# ========== stall/deferral 计数维护（B6 ⑫ 的纯函数半边；main 层调用） ==========


def record_stall(plan: dict, step_no: int, verdict: str, *, form: str | None = None) -> int:
    """无效轮计数：wrong/partial/skipped → +1；correct → 清零。返回当前值。
    同形式连败（form_fail_streak）：本次失败形式与上一次失败形式相同 → +1，否则重置 1。
    （口径前提 DESIGN §5.3：wrong_count 只在 wrong 递增且仅受挫门控消费；
    路由阈值一律用 stall_count。）"""
    node = step_node(plan, step_no, create=True)
    if verdict == "correct":
        node["stall_count"] = 0
        node["form_fail_streak"] = 0
        node["last_failed_form"] = ""
        return 0
    node["stall_count"] = int(node.get("stall_count") or 0) + 1
    cur = str(form or "")
    if cur and cur == str(node.get("last_failed_form") or ""):
        node["form_fail_streak"] = int(node.get("form_fail_streak") or 0) + 1
    else:
        node["form_fail_streak"] = 1
    node["last_failed_form"] = cur
    return int(node.get("stall_count") or 0)


def bump_demo_deferral(plan: dict, step_no: int) -> int:
    """示范拒绝计数（Z4/T-DEMO：demo_retry +1，限 1 次后走 T-DEMO2 强制出口）。"""
    st = plan.get("steps") or []
    if 1 <= int(step_no or 0) <= len(st):
        step = st[int(step_no) - 1]
        step["demo_deferrals"] = int(step.get("demo_deferrals") or 0) + 1
        return int(step["demo_deferrals"])
    return 0


def routing_inputs_from_plan(
    plan: dict,
    step_no: int,
    *,
    verdict: str,
    form: str | None,
    bypass: bool,
    help_signal: bool = False,
    budget_used: bool = False,
    detour_available: bool = True,
    detour_done: bool = False,
    misconception: str | None = None,
    hypothesis_stuck: bool = False,
    attempt_no: int = 1,
    traits: dict | None = None,
) -> RoutingInputs:
    """main 层组装 RoutingInputs 的标准入口（读 plan 内既有状态键，零额外 IO）。
    traits 由调用方传 _traits_of 产物（is_sign_judgment/has_figure/…）。"""
    node = step_node(plan, step_no)
    steps = plan.get("steps") or []
    step = steps[step_no - 1] if 1 <= step_no <= len(steps) else {}
    tier_snap = (
        (plan.get("tier_snapshot") or {}) if isinstance(plan.get("tier_snapshot"), dict) else {}
    )
    prior = tier_snap.get("bkt_p") or tier_snap.get("mastery")
    return RoutingInputs(
        verdict=verdict,
        form=str(form or ""),
        p_known=float(
            node.get("p_known")
            if node.get("p_known") is not None
            else (prior if prior is not None else DEFAULT_PRIOR)
        ),
        stall_count=int(node.get("stall_count") or 0),
        same_form_fail_streak=int(node.get("form_fail_streak") or 0),
        help_signal=help_signal,
        help_count=int(step.get("help_count") or 0),
        bypass_detected=bypass,
        fragile=bool(node.get("fragile")),
        hypothesis_stuck=hypothesis_stuck,
        misconception=misconception,
        budget_used=budget_used,
        ladder=int(node.get("ladder") or 1),
        detour_available=detour_available,
        detour_done=detour_done,
        demo_issued=bool(step.get("demo_issued")),
        demo_deferrals=int(step.get("demo_deferrals") or 0),
        exit_offer=bool(step.get("exit_offer")),
        was_revealed=bool(step.get("was_revealed")),
        traits=dict(traits or {}),
        attempt_no=attempt_no,
    )
