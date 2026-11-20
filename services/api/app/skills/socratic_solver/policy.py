"""socratic_solver V2 确定性对话策略层（student-guided-solving-v2 DESIGN §3）

教育设计落码：全部是**确定性规则**，不依赖模型自觉——
- 六阶段状态机 phase（DESIGN §3.2）：opening → guiding ⇄ detour → converging → wrapped。
  phase 与 TutorSession.status（会话生命周期）正交，状态全部落 plan JSONB；
- 五档脚手架 take-up 权变升降（DESIGN §3.4）：支持强度是学生即时表现的函数
  （Wood & Wood 权变原则），替换旧的「按错误次数机械封顶 + 答对硬归零」；
- 每步轮次预算硬闸（DESIGN §3.6）：PEARL 证据——无轮数预算的辅导系统内生拖到 16+ 轮；
- 错因假设队列与轮转（DESIGN §3.3）：wrong/partial 后老师追问针对 top-1 错因假设，
  学生反驳时轮转下一假设，替代「答错→新一批选项」循环；
- gap 门控三触发器（DESIGN §3.5）：受挫门控 / 显式求助强信号 / 开场前置缺口；
- detour 分流判定：detour active 时检验题作答先于 guiding 分支（DESIGN §3.5 分流规格）。

本模块是纯函数层：不碰 DB、不发 LLM、不改 session 列——只读写 plan dict。
DB 写（掌握度/事件）与 LLM 生成留在 main.py，便于对 policy 做无 IO 单测。
"""

from __future__ import annotations

import re

# ========== 阶段常量（DESIGN §3.2 六阶段，S1 为隐式诊断不设停等阶段） ==========

PHASE_OPENING = "opening"  # S0 诊断开场
PHASE_GUIDING = "guiding"  # S3 分层引导
PHASE_DETOUR = "detour"  # S2 前置补课
PHASE_CONVERGING = "converging"  # S4 收敛确认（自我解释轮）
PHASE_WRAPPED = "wrapped"  # S5 总结沉淀（终态）

# 旧会话（plan 无 phase）进入多轮时的缺省阶段（DESIGN §6.5.6：缺省=guiding）
DEFAULT_PHASE = PHASE_GUIDING

# ========== 五档脚手架（DESIGN §3.4） ==========

SCAFFOLD_LABELS = {
    0: "probe",  # 开放追问（GUIDE_OPENING / GUIDE_NEXT_STEP）
    1: "focused_scaffold",  # 窄追问（HINT_POINT 语义）
    2: "completion",  # 补全（GUIDE_COMPLETION，新增）
    3: "worked_example",  # 工作示例（HINT_BOTTOM 升级）
    4: "give_step",  # 揭示该步（仅限非最后一步，学生确认制）
}
SCAFFOLD_LABELS_ZH = {
    0: "开放追问",
    1: "窄追问",
    2: "补全",
    3: "工作示例",
    4: "揭示该步",
}
SCAFFOLD_MAX = 4
# hint 动作升级上限：档 3 后不再追问，进入「示范 + 复述」；档 4 只作预算耗尽出口
HINT_ACTION_MAX = 3

# ========== 轮次预算（DESIGN §3.6） ==========

ROUND_BUDGET_LIMIT = 8  # 含提示与点选，排除 off_topic 拉回

# ========== gap 门控阈值（DESIGN §3.5） ==========

GAP_CONCEPT_STREAK = 2  # 同步 misconception ∈ {concept, reading} 连续 2 次
# V4（DESIGN §5.3 口径前提）：受挫门控 wrong 累计 3→2——GAP_WRONG_COUNT 保留 wrong
# 口径（frustration_gate/回放卡消费）；路由阈值一律用新计数器 stall_count
# （无效轮，wrong/partial/skipped 均计，routing.record_stall 维护）——
# 「引导 2 次无效即停」挂 stall_count，连续 partial 的学生也进得去溯源。
GAP_WRONG_COUNT = 2
DETOUR_MAX_DEPTH = 2  # 最多回溯 2 层前置，杜绝无限回溯
MASTERY_LOW = 0.4  # 与 growth_router._MASTERY_LOW 同口径
# G11（DESIGN §5.1）：correct 一跳前置掌握度传播 credit（0.03~0.05 取中；
# 只加给掌握度 <MASTERY_LOW 的既有记录，policy 只出常量，写路径在 main.record_step_outcome）
PREREQ_CREDIT = 0.04

# 掌握度起步档口径（DESIGN §3.4 / §5.3 冷启动）
_START_MASTERY_OK = 0.7
_START_MASTERY_MID = 0.4

# 负向情绪措辞（原 main._NEGATIVE_EMOTION_RE 迁移至此，main 以别名引用保持旧属性可查）；
# 受挫信号源之一（迭代05 C-P2-11），触发安抚降负 + 自发负向输入的 gap 门控弱信号
NEGATIVE_EMOTION_RE = re.compile(
    r"太难|好难|不会|不会做|做不出|想不到|放弃|不想|烦死|崩溃|算了|看不懂|完全没思路|一点思路都没"
)

# 显式求助强信号（「我没思路」按钮等低门槛求助措辞）——直接触发 gap 门控，不设档位门槛
# （DESIGN §3.5 触发器 3：显式求助是强信号；自发负向输入保留 scaffold_pos≥2 门槛）
HELP_REQUEST_RE = re.compile(
    r"我没思路|没思路|完全没思路|无从下手|不知道从|不会做|完全不会|一点都不会|"
    r"不知道怎么写|不知道咋写|不知道怎么做|不知道如何|不知道咋做|不知道该怎么|"
    r"不知道怎么拼|不知道拼|没头绪|不会写|写不出|不敢写|从哪下手|从哪开始|没有头绪|"
    r"看不出来|不找了|跳过这一步|跳过这步"
)

# 预算耗尽出口的确认措辞（学生确认制，绝不自动揭示）
EXIT_CONFIRM_RE = re.compile(
    r"^(好|好的|好吧|可以|行|嗯|哦|要|想看|看看|直接看|给我看|揭示|做给我看|直接做|先做给我看|看这步|看吧|ok|OK|okay)[吧呢啊吗嘛！!。~\s]*$"
)

# 出口选择的确定性轮换文案（防连续重复；两档对应非最后一步/最后一步）
EXIT_OFFER_STEP_TEXT = (
    "这步咱们试了好几轮了，我先完整做一遍给你看，你看了告诉我为什么这么做，行吗？"
    "（回复「好」我就讲这一步）"
)
EXIT_OFFER_LAST_STEP_TEXT = (
    "这步咱们试了好几轮了。你可以点「直接看答案」，我把整道题完整讲给你——或者你想再自己试一次也行。"
)

# ---- V4（DESIGN §3.4b Z4 / T-DEMO / T10）按钮卡常量 ----
# 出口/示范确认按钮卡（socratic_exit_offer / socratic_confirm）的动作按钮组；
# 文本「好」正则路径（EXIT_CONFIRM_RE）兼容保留（旧会话/打字习惯）。
# 动作经 tutor_action 白名单透传（answer_confirm 既有；demo_retry V4 新增）。
EXIT_OFFER_BUTTONS = [
    {"label": "好，看这一步的完整做法", "action": "answer_confirm"},
    {"label": "我再试试", "action": "demo_retry"},
]
DEMO_CONFIRM_BUTTONS = [
    {"label": "好，做给我看", "action": "demo_confirm"},
    {"label": "我再试试", "action": "demo_retry"},
]
DEMO_CONFIRM_LEAD = "这几轮下来这步还差一口气——我直接完整做一遍给你看，你看完说说为什么这么做。"
NUDGE_RESUME_BUTTONS = [
    {"label": "好的，回到这一步", "action": "nudge_resume"},
    {"label": "给我点提示", "action": "nudge_hint"},
]
# RC4/A7（迁移段显式跳过）：迁移物料构建失败时的「迁移跳过」确认卡按钮组——
# resume 动作既有白名单内（_on_detour_resume），不扩 gateway 协议
TRANSFER_SKIP_BUTTONS = [
    {"label": "好，回原题继续", "action": "resume"},
]
HELP_ACTION = "help"  # 「我没思路」按钮结构化求助（tutor_action="help"，强信号等价）
# V4 决策表动作白名单（agent_router tutor_action 白名单同源扩展，两处同步扩值）
V4_TUTOR_ACTIONS = ("help", "demo_confirm", "demo_retry", "nudge_resume", "nudge_hint")

# G7（DESIGN §3.7 / CONTRACT §4.4.3）：模板腔词表——确定性检查只盯回复开头（首句），
# 病灶是「模板腔开场」；正文中段出现同词不拦（防误伤正常讲解）
TEMPLATE_OPENERS = ("好的呀", "很棒的问题", "让我们", "接下来")


# ========== plan 状态初始化（DESIGN §6.5.4：plan JSONB 新键对旧代码透明） ==========


def ensure_state(plan: dict) -> dict:
    """幂等初始化策略状态（phase/diagnosis/detours/round_budget/mastery_baseline）。

    旧会话（无 phase）缺省 guiding，无需数据迁移（DESIGN §6.5.6）。
    V3（CHAIN-DESIGN §2.3）：stage/tier_state/interaction_history/wager/reading/
    replay/form_features_disabled 幂等新键——旧会话缺省 = 现状行为（stage=""），
    零迁移零回退。
    """
    plan.setdefault("phase", DEFAULT_PHASE)
    plan.setdefault("detours", [])
    plan.setdefault("detour_blocked", [])  # G9：同缺口 failed/skipped≥2 的禁绕行集合
    plan.setdefault("mastery_baseline", {})
    plan.setdefault("diagnosis", None)
    plan.setdefault("streak_independent", 0)
    plan.setdefault("rounds_total", 0)  # G13：会话累计有效轮次（round_budget 随步重置）
    plan.setdefault("repetition_blocked", 0)  # G7：复读拦截计数（meta.socratic 观测）
    plan.setdefault("template_blocked", 0)  # G7：模板腔拦截计数（meta.socratic 观测）
    # ---- V3 新键（CHAIN-DESIGN §2.3 / §11.3 防套表：全部落 plan JSONB） ----
    plan.setdefault("stage", "")  # opening 子阶段 reading/planning；guiding 中段 ""
    plan.setdefault("tier_state", {"current": 1, "history": []})  # §7.3 换挡状态
    plan.setdefault("interaction_history", [])  # §4.3 本会话已用形式序列（防疲劳）
    plan.setdefault("wager", None)  # §3.2 planning 押注记录
    plan.setdefault("reading", {})  # §3.2 读题三幕状态 {act, quality, targets, no_flaw}
    plan.setdefault("replay", {})  # §7.2 reflecting 轨迹回放缓存
    plan.setdefault("form_features_disabled", [])  # §12.3 单形态熔断开关
    # ---- V4 新键（DESIGN §5.1/§5.3：诊断路由状态落 plan JSONB，零迁移）----
    plan.setdefault(
        "routing_state", {}
    )  # 会话内 BKT 在线状态 {s{n}: {p_known, fragile, stall_count, ladder}}
    for d in plan.get("detours") or []:
        if isinstance(d, dict):
            # 五段状态机（§7.1）：stage 为 V4 新键，旧 detour 记录缺省 = 已在检验段
            d.setdefault("stage", "checking")
            d.setdefault("check_rounds", 0)
    if not isinstance(plan.get("round_budget"), dict) or plan["round_budget"].get("limit") is None:
        plan["round_budget"] = {"step_no": 0, "used": 0, "limit": ROUND_BUDGET_LIMIT}
    for step in plan.get("steps") or []:
        if isinstance(step, dict):
            step.setdefault("scaffold_pos", 0)
            step.setdefault("max_scaffold_reached", step.get("scaffold_pos", 0))
            step.setdefault("choice_issued", False)
            step.setdefault("hypotheses", [])
            step.setdefault("help_count", 0)
            step.setdefault("wrong_count", 0)
            step.setdefault("was_revealed", False)
            step.setdefault("uptakes", [])  # G6：本步最近 uptake 序列（bypass 检测数据源）
            step.setdefault("correct_count", 0)  # G6：本步答对次数（bypass 判据「无 correct」）
            step.setdefault("interaction_log", [])  # V3 §4.3：{form, rule, dims} 逐次决策
            step.setdefault("last_move", "")  # V3 §4.1：本步最近教学动作
            # ---- V4 新键（DESIGN §5.3 口径前提 / T-DEMO 有限拒绝）----
            step.setdefault("stall_count", 0)  # 无效轮计数（wrong/partial/skipped 均计；路由阈值）
            step.setdefault("demo_deferrals", 0)  # 示范拒绝计数（demo_retry 限 1 次）
    return plan


def get_phase(plan: dict) -> str:
    return str((plan or {}).get("phase") or DEFAULT_PHASE)


def set_phase(plan: dict, phase: str) -> None:
    plan["phase"] = phase


# ========== 步内策略状态（plan.steps[i] 新键） ==========


def step_state(plan: dict, step_no: int) -> dict:
    """取 1 基步骤的 dict（ensure_state 已保证缺省键）。越界返回空 dict（调用方防御）。"""
    steps = plan.get("steps") or []
    if not 1 <= step_no <= len(steps):
        return {}
    return steps[step_no - 1]


def set_scaffold(plan: dict, step_no: int, pos: int) -> int:
    """写入脚手架档位（clamp 0..4）并维护 max_scaffold_reached（DESIGN §3.4：
    「本步所需档」的唯一落码定义——A3 断言据此写）。返回实际生效档位。"""
    st = step_state(plan, step_no)
    if not st:
        return 0
    pos = max(0, min(int(pos), SCAFFOLD_MAX))
    st["scaffold_pos"] = pos
    st["max_scaffold_reached"] = max(int(st.get("max_scaffold_reached") or 0), pos)
    return pos


# ========== 起步档推导（DESIGN §3.4 起点规则 / §5.3 冷启动） ==========


def starting_scaffold(
    *,
    mastery: float | None,
    weak_hit: bool,
    prereq_risk: bool,
    streak_independent: int,
) -> int:
    """新步/回归后的起步档。mastery=None 视为未学（冷启动起步 1，不臆断 0）。"""
    if weak_hit or prereq_risk:
        return 1
    if mastery is None:
        return 1  # §5.3：新用户/kp 无记录 → 冷启动起步 1
    if mastery >= _START_MASTERY_OK and streak_independent >= 2:
        return 0
    if mastery >= _START_MASTERY_OK:
        return 0
    if mastery >= _START_MASTERY_MID:
        return 0  # 首次答错会由权变规则直接跳 1
    return 1  # mastery < 0.4


# ========== take-up 权变升降（DESIGN §3.4，替换按次数升级与硬归零） ==========


def adjust_scaffold(prev_pos: int, *, verdict: str, uptake: str | None) -> int:
    """每轮档位调整（take-up 驱动，非次数驱动）。返回新档位（不落库）。

    G1（DESIGN §3.4 / A17 take-up 双向权变）：correct 且 uptake=absorbed → 同步降 1 档
    （fading 主路径，补齐「成功降档」半边；此前的同义反复实现恒等于「保持」）；
    wrong 或 uptake=not_absorbed → 升 1 档（take-up 不止看对错，还看是否真的吸收）；
    partial / unclear / correct+unclear → 持平（微调追问角度）。
    """
    if verdict == "correct":
        if uptake == "absorbed":
            return max(0, prev_pos - 1)  # 同题内自适应渐退
        return prev_pos  # 独立答对保持（跨步起点由 starting_scaffold / next_step_start_pos 决定）
    if verdict == "wrong" or uptake == "not_absorbed":
        return min(prev_pos + 1, SCAFFOLD_MAX)
    return prev_pos


def next_step_start_pos(prev_max_scaffold: int) -> int:
    """答对进下一步的起点 = max(0, 上一步实际到达的最高档 − 1)（自适应 fade）。"""
    return max(0, int(prev_max_scaffold or 0) - 1)


# ========== 轮次预算（DESIGN §3.6） ==========


def bump_round(plan: dict, step_no: int) -> int:
    """有效轮次 +1（含提示与点选，排除 off_topic/new_problem；clarification 计入）。
    步骤切换时自动重置；plan.rounds_total 累计全会话轮次（G13 观测口径）。
    返回当前 used。"""
    rb = plan.get("round_budget")
    if not isinstance(rb, dict) or int(rb.get("limit") or 0) <= 0:
        rb = {"step_no": 0, "used": 0, "limit": ROUND_BUDGET_LIMIT}
        plan["round_budget"] = rb
    if int(rb.get("step_no") or 0) != step_no:
        rb["step_no"] = step_no
        rb["used"] = 0
    rb["used"] = int(rb.get("used") or 0) + 1
    plan["rounds_total"] = int(plan.get("rounds_total") or 0) + 1
    return int(rb["used"])


def rounds_used(plan: dict, step_no: int) -> int:
    rb = (plan or {}).get("round_budget") or {}
    return int(rb.get("used") or 0) if int(rb.get("step_no") or 0) == step_no else 0


def round_exhausted(plan: dict, step_no: int) -> bool:
    rb = (plan or {}).get("round_budget") or {}
    if int(rb.get("step_no") or 0) != step_no:
        return False
    return int(rb.get("used") or 0) >= int(rb.get("limit") or ROUND_BUDGET_LIMIT)


# ========== 简单题快速通道 / 超分解标记（V5 P4 §8.4/8.6） ==========

FAST_PATH_MIN_TIER = 2
STEP_CAP_BY_DIFFICULTY = {"easy": 4, "medium": 6, "hard": 9}


def should_fast_path(plan: dict, tier: int) -> bool:
    """简单题快速通道：easy ∧ tier≥2 ∧ 非求解中 ∧ 至少 2 步。
    跳过读题第二幕与 planning，直接进入 guiding 首步；答对不追加 selfex 寒暄。
    首步失败由调用方清除 fast_path，回正常阶梯（不惩罚）。"""
    if str((plan or {}).get("difficulty") or "") != "easy":
        return False
    if int(tier or 0) < FAST_PATH_MIN_TIER:
        return False
    if (plan or {}).get("solve_pending") or (plan or {}).get("solve_failed"):
        return False
    return len((plan or {}).get("steps") or []) >= 2


def step_cap_for(difficulty: str | None) -> int:
    return STEP_CAP_BY_DIFFICULTY.get(str(difficulty or "medium"), 9)


def is_oversplit(plan: dict) -> bool:
    steps_n = len((plan or {}).get("steps") or [])
    return steps_n > step_cap_for((plan or {}).get("difficulty"))


# ========== 错因假设队列与轮转（DESIGN §3.3） ==========

# 同一 top-1 假设连续 2 轮未被学生作答排除 → 升脚手架档而非继续换问法（DESIGN §3.3.4c）
HYPOTHESIS_STUCK_ROUNDS = 2


def record_hypothesis(
    plan: dict, step_no: int, misconception: str | None, error_move: str | None
) -> bool:
    """把本轮判答的（misconception × error_move）去重入队。返回是否新增假设。"""
    st = step_state(plan, step_no)
    if not st:
        return False
    key_m = misconception or "null"
    key_e = (error_move or "").strip()
    hyps = st.setdefault("hypotheses", [])
    for h in hyps:
        if h.get("misconception") == key_m and (h.get("error_move") or "") == key_e:
            h["count"] = int(h.get("count") or 0) + 1
            return False
    hyps.append({"misconception": key_m, "error_move": key_e, "count": 1})
    return True


def top_hypothesis(plan: dict, step_no: int) -> dict | None:
    """当前 top-1 错因假设（按出现次数）——追问生成的靶点。
    G2：跳过已被学生反驳挂起（held）的假设（轮转语义）；全部挂起时回退全池
    （rotate_hypothesis 负责解挂重置）。"""
    hyps = step_state(plan, step_no).get("hypotheses") or []
    if not hyps:
        return None
    pool = [h for h in hyps if not h.get("held")] or hyps
    return max(pool, key=lambda h: (int(h.get("count") or 0), -pool.index(h)))


def rotate_hypothesis(plan: dict, step_no: int) -> dict | None:
    """G2：学生反驳（clarification / challenge 短路）当前 top-1 假设 → 挂起并轮转
    到下一假设（DESIGN §10.3 步骤 2b）。多个假设全部轮转过一轮 → 解挂重置未排除
    计数，重新从次数最高的假设开始；仅一个假设时保持挂起标记（无可轮转，
    top_hypothesis 回退全池仍指向它）。返回轮转后的新 top-1（无假设时 None）。"""
    st = step_state(plan, step_no)
    hyps = st.get("hypotheses") or []
    cur = top_hypothesis(plan, step_no)
    if cur is None:
        return None
    cur["held"] = True
    if len(hyps) >= 2 and all(h.get("held") for h in hyps):
        for h in hyps:
            h["held"] = False
            h["unresolved"] = 0
    return top_hypothesis(plan, step_no)


def mark_probe_unresolved(plan: dict, step_no: int) -> dict | None:
    """G2：本轮 wrong/partial 追问后假设未被排除 → 当前 top-1 的未排除轮数 +1。
    返回该假设（供 stuck 判定）。"""
    cur = top_hypothesis(plan, step_no)
    if cur is None:
        return None
    cur["unresolved"] = int(cur.get("unresolved") or 0) + 1
    return cur


def resolve_hypotheses(plan: dict, step_no: int) -> None:
    """学生答对 → 当前假设视为被排除：清未排除计数与挂起标记（G2 状态归位）。"""
    st = step_state(plan, step_no)
    for h in st.get("hypotheses") or []:
        h["unresolved"] = 0
        h["held"] = False


def hypothesis_stuck(plan: dict, step_no: int) -> bool:
    """G2：同一 top-1 假设连续 N 轮未被排除 → 升脚手架档而非换问法（DESIGN §3.3.4c）"""
    cur = top_hypothesis(plan, step_no)
    return bool(cur) and int(cur.get("unresolved") or 0) >= HYPOTHESIS_STUCK_ROUNDS


# ========== gap 门控三触发器（DESIGN §3.5） ==========


def frustration_gate_hit(
    plan: dict, step_no: int, *, verdict: str, misconception: str | None
) -> bool:
    """触发器 2（主路径）：同步 concept/reading 连续 2 次，或 wrong 累计 3 次。"""
    st = step_state(plan, step_no)
    if not st:
        return False
    if verdict == "wrong":
        st["wrong_count"] = int(st.get("wrong_count") or 0) + 1
        if misconception in {"concept", "reading"}:
            st["concept_streak"] = int(st.get("concept_streak") or 0) + 1
        else:
            st["concept_streak"] = 0
    else:
        st["concept_streak"] = 0
    return (
        int(st.get("concept_streak") or 0) >= GAP_CONCEPT_STREAK
        or int(st.get("wrong_count") or 0) >= GAP_WRONG_COUNT
    )


def help_gate_hit(message: str, *, scaffold_pos: int) -> bool:
    """触发器 3：显式求助（「我没思路」按钮/措辞）是强信号，不设档位门槛；
    其它自发负向输入保留 scaffold_pos ≥ 2 门槛（防随口抱怨即绕行）。"""
    msg = (message or "").strip()
    if not msg:
        return False
    if HELP_REQUEST_RE.search(msg):
        return True
    if NEGATIVE_EMOTION_RE.search(msg):
        return scaffold_pos >= 2
    return False


def help_signal_kind(message: str) -> str | None:
    """评审2（DESIGN §3.5 触发器 3 / §8.1）：求助信号强度分级——
    - "strong"：显式求助措辞（「我没思路」按钮 / HELP_REQUEST_RE）。**确定性判定，
      不设档位门槛、也不受 judge verdict 分类门控**——LLM 把求助文本误判成
      wrong/off_topic 时强信号不能丢失（此前 main 只在 clarification/partial 分支
      检查门控，分类一偏信号即丢）；
    - "weak"：自发负向情绪（NEGATIVE_EMOTION_RE）。维持原判定：
      clarification/partial 分类 + scaffold_pos ≥ 2 门槛（防随口抱怨即绕行）；
    - None：非求助。
    """
    msg = (message or "").strip()
    if not msg:
        return None
    if HELP_REQUEST_RE.search(msg):
        return "strong"
    if NEGATIVE_EMOTION_RE.search(msg):
        return "weak"
    return None


# ========== bypass 检测（DESIGN §3.6 G6：摆烂式要答案的主动出口） ==========

BYPASS_NOT_ABSORBED_ROUNDS = 2  # 连续 2 轮 uptake=not_absorbed
BYPASS_HELP_COUNT = 2  # 步内求助（hint 动作 + 显式求助）≥2 次且从未答对


def bypass_detected(plan: dict, step_no: int) -> bool:
    """G6（A18）：bypass 检测——连续 2 轮 uptake=not_absorbed，或步内求助 ≥2 次
    且从未答对 → 老师应主动提出揭示该步（复用 exit_offer 机制，学生确认制），
    不再继续追问。纯禁答有 Khanmigo 弃用实证（NBER w35620），给确认制出口而非绝对禁答。"""
    st = step_state(plan, step_no)
    if not st:
        return False
    uptakes = [str(u) for u in (st.get("uptakes") or [])]
    if len(uptakes) >= BYPASS_NOT_ABSORBED_ROUNDS and all(
        u == "not_absorbed" for u in uptakes[-BYPASS_NOT_ABSORBED_ROUNDS:]
    ):
        return True
    return bool(
        int(st.get("help_count") or 0) >= BYPASS_HELP_COUNT
        and int(st.get("correct_count") or 0) == 0
    )


# ========== detour 状态（DESIGN §3.5） ==========

# G9：单会话 detour 启动总额闸（plan.detours 每一次启动占一个名额）
DETOUR_SESSION_LIMIT = 2


def detour_budget_left(plan: dict) -> bool:
    """G9（A20）：单会话 detour 总启动次数 ≤2——超出后不再启动，调用方走强制档 3 兜底
    （结构性失败进 socratic_completed payload 供学情侧可见）。"""
    started = [d for d in (plan or {}).get("detours") or [] if isinstance(d, dict)]
    return len(started) < DETOUR_SESSION_LIMIT


def detour_blocked_kps(plan: dict) -> set[str]:
    """G9（A20）：同 kp 的 failed/skipped 记录 ≥2 → 该缺口进入 blocked 集合。
    防的是「跳过→再答错→再绕行同一缺口」残留循环：wrong_count 只增使受挫门控持续命中，
    而 locate_gap 每次取最低掌握度祖先、不带 exclude 时会再次选出同一缺口。"""
    counts: dict[str, int] = {}
    for d in (plan or {}).get("detours") or []:
        if isinstance(d, dict) and d.get("status") in ("failed", "skipped"):
            code = str(d.get("kp_code") or "")
            if code:
                counts[code] = counts.get(code, 0) + 1
    return {c for c, n in counts.items() if n >= 2}


def active_detour(plan: dict) -> dict | None:
    for d in plan.get("detours") or []:
        if isinstance(d, dict) and d.get("status") == "active":
            return d
    return None


def detour_by_id(plan: dict, detour_id: str) -> dict | None:
    for d in plan.get("detours") or []:
        if isinstance(d, dict) and str(d.get("detour_id")) == str(detour_id):
            return d
    return None


def is_last_step(plan: dict, step_no: int) -> bool:
    steps = plan.get("steps") or []
    return bool(steps) and step_no >= len(steps)


# ========== 结构化结果模型（DESIGN §6.3 meta.socratic / CONTRACT §4.3） ==========


def build_meta_socratic(
    plan: dict,
    *,
    verdict: str | None = None,
    scaffold_level: int | None = None,
    step_no: int = 0,
) -> dict:
    """每轮 _result_meta 的 meta.socratic 块：阶段/脚手架/判分/错因/kp/绕行/轮次/泄题计数。

    V3（CHAIN-DESIGN §4.3 KEEP 语义扩展）：新增 form / form_reason / move / tier /
    stage 五字段——「形式是策略决策」的验收面（interaction_reason 规则号可回放）。
    """
    st = step_state(plan, step_no) if step_no else {}
    kp_code = st.get("kp_code") if isinstance(st, dict) else None
    last_ix = (
        ((plan or {}).get("interaction_history") or [{}])[-1]
        if (plan or {}).get("interaction_history")
        else {}
    )
    tier_state = (plan or {}).get("tier_state") or {}
    return {
        "phase": get_phase(plan),
        "scaffold_level": (
            int(scaffold_level if scaffold_level is not None else (st.get("scaffold_pos") or 0))
            if isinstance(st, dict)
            else 0
        ),
        "verdict": verdict,
        "misconception": None,  # 由调用方按 judge 覆写
        "error_move": None,
        "kp_code": kp_code,
        "detour_active": active_detour(plan) is not None,
        "round_used": rounds_used(plan, step_no) if step_no else 0,
        "leak_blocked": int((plan or {}).get("leak_blocked") or 0),
        # G7（A19）：三类输出审查计数同构进遥测——「机械感是否消除」以计数验收
        "repetition_blocked": int((plan or {}).get("repetition_blocked") or 0),
        "template_blocked": int((plan or {}).get("template_blocked") or 0),
        # ---- V3 五遥测字段（§4.3）----
        "form": (last_ix or {}).get("form") if isinstance(last_ix, dict) else None,
        "form_reason": (last_ix or {}).get("reason") if isinstance(last_ix, dict) else None,
        "move": (st.get("last_move") if isinstance(st, dict) else None) or None,
        "tier": (
            int(1 if tier_state.get("current") is None else tier_state.get("current"))
            if isinstance(tier_state, dict)
            else 1
        ),
        "stage": (plan or {}).get("stage") or "",
    }


# ===================================================================== #
#  V3（CHAIN-DESIGN §2/§7/§8）：阶段子键 / tier 分层引擎 / 误概念剧本推进
#  —— 全部纯函数读写 plan dict，零 DB 零 LLM（与上文同纪律）
# ===================================================================== #

# ========== §2.3 阶段子键（phase 值不动，stage 是教学子阶段） ==========

STAGE_READING = "reading"  # 开场第一二幕（opening 内）
STAGE_PLANNING = "planning"  # 开场第三幕（opening 内）
STAGE_REFLECTING = "reflecting"  # converging 内的复盘插入段
STAGE_TRANSFER = "transfer"  # 完成卡 opt-in 出口


def get_stage(plan: dict) -> str:
    """当前教学子阶段；缺省 ""（guiding 中段无 stage = 现状行为）"""
    return str((plan or {}).get("stage") or "")


def set_stage(plan: dict, stage: str) -> None:
    plan["stage"] = str(stage or "")


# ========== §3.2 reading 三幕推进 ==========


def advance_reading_stage(plan: dict, quality: str) -> str:
    """读题理解推进规则（quality ∈ {complete, partial, miss}）。

    返回推进结果："act2"（进第二幕复述反转）/ "retry_act1"（miss 重来第一幕，
    取消掺错不惩罚）/ "planning"（第二幕通过 → planning 门）。
    """
    reading = plan.setdefault("reading", {})
    act = int(reading.get("act") or 1)
    reading["quality"] = str(quality or "miss")
    if act == 1:
        if quality == "miss":
            # §3.2：miss → 取消掺错，诚实复述 + 补标，重来第一幕（读题不设门槛惩罚）
            reading["no_flaw"] = True
            reading["act"] = 1
            return "retry_act1"
        reading["act"] = 2
        return "act2"
    # 第二幕完成（挑错判定由判定器给出，此处只按结果推进）
    reading["act"] = 3
    return "planning"


def reading_passed(plan: dict) -> bool:
    """读题两幕是否已过（planning 进入门：F1≥0.6 ∧ 复述挑错✓ 的状态机表达）"""
    reading = (plan or {}).get("reading") or {}
    return int(reading.get("act") or 1) >= 3


# ========== §7.2 掌握度四档分层（TIER_RULES 即规格；透明可单测） ==========

TIER_COLD, TIER_EMERGING, TIER_DEVELOPING, TIER_PROFICIENT = 0, 1, 2, 3

TIER_LABELS = {0: "cold", 1: "emerging", 2: "developing", 3: "proficient"}

# 四档规则卡（§7.2 表逐项落码——验收即对比此表）：
#   starting_scaffold：起步档 1/1/0/0；worked_example：必须/例题对/卡住才给/禁止；
#   hint_depth：提示阶梯深度 5/4/3/2；assemble_palette：面板宽度 6/8/10/12；
#   cloze_blanks：空位数 2/3/4/None(T3 不用)；detour_offer：开场即提议/受挫门控/仅显式求助/不提议
TIER_RULES: dict[int, dict] = {
    0: {
        "label": "cold",
        "start_scaffold": 1,
        "reading": "full_three_acts_with_demo_card",
        "planning": "worked_example_then_cloze",
        "worked_example": "required",
        "hint_depth": 5,
        "assemble_palette": 6,
        "cloze_blanks": 2,
        "detour_offer": "opening_always",
        "explain_grain": "analogy_first",
    },
    1: {
        "label": "emerging",
        "start_scaffold": 1,
        "reading": "full_three_acts",
        "planning": "sequence_no_distractor",
        "worked_example": "example_problem_pair",
        "hint_depth": 4,
        "assemble_palette": 8,
        "cloze_blanks": 3,
        "detour_offer": "frustration_gate",
        "explain_grain": "bridge_to_known",
    },
    2: {
        "label": "developing",
        "start_scaffold": 0,
        "reading": "three_acts_optional_discriminate",
        "planning": "sequence_with_distractor",
        "worked_example": "on_demand",
        "hint_depth": 3,
        "assemble_palette": 10,
        "cloze_blanks": 4,
        "detour_offer": "explicit_help_only",
        "explain_grain": "standard",
    },
    3: {
        "label": "proficient",
        "start_scaffold": 0,
        "reading": "quick_mark_then_planning",
        "planning": "route_commit_direct",
        "worked_example": "forbidden",  # expertise reversal：例题对熟手是噪声
        "hint_depth": 2,
        "assemble_palette": 12,
        "cloze_blanks": None,
        "detour_offer": "never",
        "explain_grain": "withdraw_scaffold",
    },
}

# tier_of 输入口径（learner_snapshot 产出；缺项 fail-open 保守）
_PRIOR_UNLEARNED = 0.3  # 无记录保守先验（bkt.py pL0=0.4 同口径域，读题侧更保守取 0.3）
_FSRS_FORGET_PENALTY = 0.15  # §7.1：R<0.6 → tier 强制降（旧掌握≠当前掌握）
_WEAK_HIT_PENALTY = 0.15  # §7.1 表：画像 weak_top3 命中 → 降一档


def tier_of(snapshot: dict | None) -> int:
    """四源分层（§7.2 规则，透明可单测）：

    p = bkt 后验（答题量达标时）否则 mastery；无记录 → 0.3 保守先验；
    FSRS R<0.6 → p-0.15；weak_top3 命中 → p-0.15；prereq_gap → 直接 T0；
    p<0.4→T0 / <0.7→T1 / <0.85→T2 / 其余→T3。
    V4（§5.6 数据飞轮）：fragile_hit（近 7 天该 kp 存在「慢而对」fragile 事件）
    → tier 封顶 TIER_DEVELOPING（防「慢而对」被当熟练撤架——T3 撤架对脆弱
    掌握是 expertise reversal；learner_snapshot 第 6 源供货）。
    """
    snap = snapshot or {}
    from app.services.bkt import should_use_bkt

    bkt_p = snap.get("bkt_p")
    answer_count = int(snap.get("answer_count") or 0)
    p = bkt_p if (bkt_p is not None and should_use_bkt(answer_count)) else snap.get("mastery")
    if p is None:
        p = _PRIOR_UNLEARNED
    p = float(p)
    r = snap.get("fsrs_r")
    if r is not None and float(r) < 0.6:
        p -= _FSRS_FORGET_PENALTY
    if snap.get("weak_hit"):
        p -= _WEAK_HIT_PENALTY
    if snap.get("prereq_gap"):
        return TIER_COLD
    if p < 0.4:
        return TIER_COLD
    if p < 0.7:
        return TIER_EMERGING
    if p < 0.85:
        return TIER_DEVELOPING
    if snap.get("fragile_hit"):
        return TIER_DEVELOPING  # fragile 封顶：不升 proficient（不撤架）
    return TIER_PROFICIENT


def current_tier(plan: dict) -> int:
    ts = (plan or {}).get("tier_state") or {}
    cur = ts.get("current")
    # TIER_COLD=0 是合法档位——不能用 `or 1` 缺省（0 会被吞成 1，升档基线跳档）
    return max(0, min(int(1 if cur is None else cur), 3))


def transition_tier(plan: dict, tier: int, reason: str = "", *, round_no: int = 0) -> int:
    """tier 换挡唯一入口（§7.3：禁止散落 ad-hoc 改动）——夹逼 0..3 + 写 history。"""
    tier = max(0, min(int(tier), 3))
    ts = plan.setdefault("tier_state", {"current": 1, "history": []})
    cur = ts.get("current")
    # TIER_COLD=0 是合法档位——不能用 `or 1` 缺省（0 会被吞成 1，0→0 被误判有变化重复记 history）
    prev = int(1 if cur is None else cur)
    if prev == tier:
        return tier
    ts["current"] = tier
    ts.setdefault("history", []).append(
        {"tier": tier, "reason": str(reason or "")[:80], "round": int(round_no or 0)}
    )
    return tier


# ========== §7.3 会话中动态升降级（显式换挡） ==========


def band_shift(
    plan: dict,
    *,
    verdict: str,
    uptake: str | None,
    hint_used: bool,
    elapsed_ms: int | None = None,
    form: str | None = None,
    step_no: int = 0,
) -> str | None:
    """升降档判定（纯函数，沿 adjust_scaffold 纪律）：

    - "up"：连续 2 次 correct ∧ absorbed ∧ 零提示 ∧ 形式为生成式；
    - "down"：同卡点 2 错（wrong_count）∨ hypothesis_stuck ∨ help_gate strong（由调用方
      传 help_signal="strong"——保持纯函数，不在此识别文本）；
    - None：不换挡（另维护 guess_flag / gaming_flag 供 R18/R19 消费）。
    先更新 streak 状态再判定；返回动作字符串，实际换挡走 transition_tier（调用方）。
    """
    ts = plan.setdefault("tier_state", {"current": 1, "history": []})
    st = ts.setdefault("streak", {"count": 0, "all_absorbed": True, "hint_free": True})
    if verdict == "correct":
        st["count"] = int(st.get("count") or 0) + 1
        st["all_absorbed"] = bool(st.get("all_absorbed")) and uptake == "absorbed"
        st["hint_free"] = bool(st.get("hint_free")) and not hint_used
    else:
        st.update({"count": 0, "all_absorbed": True, "hint_free": True})
    # 猜对识别（§7.3 表）：choice/selfex 答对 ∧ latency<2s 或依据缺失 → 不升反记 guess_flag
    if (
        verdict == "correct"
        and form in {"choice", "selfex"}
        and (elapsed_ms is not None and elapsed_ms < 2000)
    ):
        ts["guess_flag"] = True
    # gaming 检测：hint 连续 ≥3 未 take-up → 记 flag（R19 改形式不供提示的数据源）
    if hint_used and uptake != "absorbed":
        ts["hint_unabsorbed"] = int(ts.get("hint_unabsorbed") or 0) + 1
        if int(ts["hint_unabsorbed"]) >= 3:
            ts["gaming_flag"] = True
    else:
        ts["hint_unabsorbed"] = 0
    generative = form in {"assemble", "cloze", "annotate", "errorhunt", "sequence"}
    if (
        verdict == "correct"
        and int(st.get("count") or 0) >= 2
        and bool(st.get("all_absorbed"))
        and bool(st.get("hint_free"))
        and (generative or form is None)
        and not ts.get("guess_flag")
    ):
        return "up"
    # 降档信号：同卡点 2 错 / 假设卡死
    stp = step_state(plan, step_no) if step_no else {}
    if verdict == "wrong" and int((stp or {}).get("wrong_count") or 0) >= 2:
        return "down"
    if verdict == "wrong" and hypothesis_stuck(plan, step_no):
        return "down"
    return None


# ========== §8 误概念剧本推进（expose → conflict → transfer） ==========

PLAY_EXPOSE = "expose"
PLAY_CONFLICT = "conflict"
PLAY_TRANSFER = "transfer"


def play_next(plan: dict, step_no: int, *, commit: bool = True) -> dict | None:
    """当前 top-1 假设的剧本推进（消费现有假设队列状态，§8 推进规则）：

    - 同一假设第 1 轮 → expose（mark_probe_unresolved 计数 KEEP）；
    - 第 2 轮仍未排除（hypothesis_stuck）→ conflict（教师卡壳/反例）；
    - 排除后（答对且曾 conflict）→ transfer 快检一次（transfer_done 守卫）。
    返回 {"phase": expose|conflict|transfer, "misconception": ..., "error_move": ...}
    或 None（无假设/剧本完结）。form 由调用方查 prompts.MISCONCEPTION_PLAYS。
    commit=False 为只读探测（_teaching_context 注入剧本语境用，不翻推进标记）。
    """
    top = top_hypothesis(plan, step_no)
    if not top:
        return None
    m = top.get("misconception")
    m = None if m in (None, "null", "") else str(m)
    base = {
        "misconception": m or "concept",
        "error_move": (top.get("error_move") or "").strip(),
    }
    stuck = hypothesis_stuck(plan, step_no)
    if stuck and not top.get("play_conflict_done"):
        if commit:
            top["play_conflict_done"] = True
        return {"phase": PLAY_CONFLICT, **base}
    if not stuck:
        # 未卡死：已被答对排除（resolve_hypotheses 清零 unresolved）且曾 conflict → transfer 快检
        if top.get("play_conflict_done") and not top.get("transfer_done"):
            if commit:
                top["transfer_done"] = True
            return {"phase": PLAY_TRANSFER, **base}
        return {"phase": PLAY_EXPOSE, **base}
    return {"phase": PLAY_CONFLICT, **base}


def record_wager(plan: dict, wager: str, reason_index: int | None = None) -> None:
    """§5.5 押注记录（无对错；实走后验证「回看你的押注」话术的数据源）"""
    plan["wager"] = {
        "wager": str(wager),
        "reason": reason_index,
        "round": int(plan.get("rounds_total") or 0),
    }


def wager_review_due(plan: dict) -> dict | None:
    """§5.5 W3 押注读消费：实走失败（wrong 判定）时该押注是否待回看。

    押注本身不判分；guiding 实走中首次 wrong 视为「被押路线走不通」信号，
    返回 wager 记录供「回看你的押注」话术引用（一次性——reviewed 置位后
    不再重复，后续 wrong 走常规错因路径）。无押注/已回看返回 None。
    """
    wager = (plan or {}).get("wager")
    if not isinstance(wager, dict) or not str(wager.get("wager") or ""):
        return None
    if wager.get("reviewed"):
        return None
    return wager


def mark_wager_reviewed(plan: dict) -> None:
    """押注回看话术已发（与 wager_review_due 配对；幂等）"""
    wager = (plan or {}).get("wager")
    if isinstance(wager, dict):
        wager["reviewed"] = True


# ========== §4.3 形式历史（防疲劳/遥测） ==========


def record_interaction(plan: dict, step_no: int, decision: dict) -> None:
    """每次 choose_form 后登记：plan.interaction_history（防疲劳窗口）+
    plan.steps[i].interaction_log（逐次决策回放）+ last_move。"""
    form = str((decision or {}).get("form") or "")
    if not form:
        return
    hist = plan.setdefault("interaction_history", [])
    hist.append(
        {
            "form": form,
            "reason": str((decision or {}).get("reason") or ""),
            "move": str((decision or {}).get("move") or ""),
            "step": int(step_no or 0),
        }
    )
    del hist[:-24]  # 环形 24 条（防膨胀；R20 查重窗口远小于此）
    st = step_state(plan, step_no)
    if st:
        log = st.setdefault("interaction_log", [])
        log.append({"form": form, "reason": str((decision or {}).get("reason") or "")})
        del log[:-12]
        if decision.get("move"):
            st["last_move"] = str(decision["move"])


def consecutive_same_form(plan: dict) -> int:
    """当前形式连击数（R20 反疲劳输入）"""
    hist = [
        h.get("form") for h in (plan or {}).get("interaction_history") or [] if isinstance(h, dict)
    ]
    if not hist:
        return 0
    last = hist[-1]
    n = 0
    for f in reversed(hist):
        if f == last:
            n += 1
        else:
            break
    return n


def form_disabled(plan: dict, form: str) -> bool:
    """§12.3 单形态熔断开关（plan.form_features_disabled）"""
    return str(form) in set((plan or {}).get("form_features_disabled") or [])
