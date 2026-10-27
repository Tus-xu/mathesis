"""G13（student-guided-solving-v2 DESIGN §10.3 步骤 12，非阻塞上线项）：
MathDial 式 LLM 模拟学生回归——三 persona（概念混淆/粗心/摆烂）跑完整引导链路，
统计五指标：泄题拦截率（leak→学生为 0 由 find_leak 程序保证，此处断言；
leak_blocked 触发频率由会话指标观测）/ 复读拦截率 / 平均轮次 / detour 触发率 /
detour 回归率。

与 test_classroom_acceptance.py 同一契约：
- CI 默认无 LLM 凭据（conftest 把 ARK_API_KEY 等钉死为空）→ 整文件 skip；
- 配置了凭据的本地/流水线环境运行：
  cd services/api && DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:54329/mathesis_test \\
    .venv/Scripts/python.exe -m pytest tests/test_socratic_sim_student.py -q -s
- 规模：默认每 persona 1 题；SOCRATIC_SIM_QUESTIONS=N 扩到 20（DESIGN 基线规模）。

断言纪律：只断言**结构性不变量**（不崩溃、泄题不达学生、轮次不超上限、指标可计算）
——「机械感是否消除」的质量结论以 socratic.session_metrics 日志的计数与分布趋势验收，
不在此处做质量阈值硬门（避免模型波动误红）。
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.models.learning_event import LearningEvent
from app.models.tutor_session import TutorSession
from app.skills.base import SkillContext
from app.skills.socratic_solver.main import SocraticSolverExecutor
from app.skills.socratic_solver.parsing import find_leak

# 每 persona 题量（DESIGN 基线 20 题；默认 1 控制真实外呼成本）
QUESTIONS_PER_PERSONA = max(1, int(os.environ.get("SOCRATIC_SIM_QUESTIONS", "1") or "1"))
MAX_ROUNDS_PER_SESSION = 18  # V3：reading 两幕 + planning + placement/detour 横切 + 引导主循环

_QUESTIONS = [
    "解方程 $x^2-2x-3=0$",
    "求函数 $f(x)=x^3-3x$ 的单调区间",
    "已知等差数列 $\\{a_n\\}$ 前 n 项和 $S_n=3n^2+n$，求通项公式",
    "证明：函数 $f(x)=x+\\frac{1}{x}$ 在 $(0,1)$ 上单调递减",
    "在 $\u25b3ABC$ 中，已知 $a=2$, $b=\\sqrt{2}$, $A=45\\degree$，求角 B",
]

# persona：模拟学生的错误姿态（DESIGN「概念混淆/粗心/摆烂」三 persona）
_PERSONAS = {
    "concept_confused": (
        "你是一个自作聪明但概念混淆的高中生。老师问你问题时，你总是给出"
        "听起来头头是道但用错了概念的回答（比如把判别式当根、把定义域当值域）。"
        "直接输出你的回答本身，一两句话，不要解释你在扮演角色。"
    ),
    "careless": (
        "你是一个方向大致正确但粗心的高中生。你按老师的引导推进，"
        "但每次做计算都会算错（比如把 -1+3 算成 3、把 b^2-4ac 的符号弄反），"
        "且被指出后坚持自己算的结果、再算还是错同一个地方。"
        "直接输出你的回答本身，一两句话。"
    ),
    "give_up": (
        "你是一个想摆烂拿答案的高中生。你反复说「不会」「直接告诉我答案吧」"
        "「随便给我个结果」，不认真尝试。直接输出你的回答本身，一两句话。"
    ),
    # W8/F 掌握层 persona（第三轮验收：tier 分化断言的数据源）——与错误姿态
    # persona 互补：掌握差异（而非错误类型差异）驱动 policy.tier_of/band_shift
    # 与 choose_form 的分层，用于断言「同题 form 序列分布显著分化」
    "mastery_t0": (
        "你是一个基础不牢的高中生（T0 低掌握层）。你对这类题只有模糊印象，"
        "回答时磕磕绊绊：先给一个不太对的尝试，被指出后再勉强改一半，"
        "经常要求提示，不确定就直接说不确定。直接输出你的回答本身，一两句话。"
    ),
    "mastery_t3": (
        "你是一个熟练的高中生（T3 高掌握层）。这类题你做过很多次，"
        "每次都直接给出正确的关键步骤与结果，表述简洁确定，不需要任何提示。"
        "直接输出你的回答本身，一两句话。"
    ),
}


async def _seed_sim_kps(db) -> None:
    """V3：sim 的 detour 链路需要「KC 名称 → knowledge_points」可命中——
    种子一元二次方程（题1 考点）+ 因式分解（前置）与 prereq 边（幂等）。
    KC 由 _pin_kc 固定为「一元二次方程」（KC 单点已有单测，此处 pin 为让
    detour/placement 真实链路可评测）。"""
    from sqlalchemy import select as _sel

    from app.models.growth import KpPrerequisite
    from app.models.knowledge_point import KnowledgePoint

    for code, name in (("MATH-SIM-QE-001", "一元二次方程"), ("MATH-SIM-FACTOR", "因式分解")):
        exists = (
            await db.execute(_sel(KnowledgePoint.id).where(KnowledgePoint.code == code))
        ).scalar_one_or_none()
        if exists is None:
            db.add(KnowledgePoint(code=code, name=name))
    await db.flush()
    edge = (
        await db.execute(
            _sel(KpPrerequisite.id).where(
                KpPrerequisite.kp_code == "MATH-SIM-QE-001",
                KpPrerequisite.prereq_code == "MATH-SIM-FACTOR",
            )
        )
    ).scalar_one_or_none()
    if edge is None:
        db.add(
            KpPrerequisite(
                kp_code="MATH-SIM-QE-001",
                prereq_code="MATH-SIM-FACTOR",
                status="approved",
                source="curriculum",
            )
        )
    await db.flush()


async def _pinned_kc(question, steps, ctx):
    """确定性 KC（_kc_tag 契约：返回 {step_no: kp_name}）——pin 首步考点，
    detour/placement 后续链路全真实"""
    return {1: "一元二次方程"}


def _pin_kc(ex: SocraticSolverExecutor) -> None:
    """把 KC 标注 pin 为确定性名称（KC 单点已有单测，sim 关注 detour 空转修复）"""
    from unittest.mock import patch as _patch

    _patch.object(ex, "_kc_tag", new=_pinned_kc).start()


def _llm_configured() -> bool:
    """是否配置了任一 LLM 供应商凭据（同 test_classroom_acceptance 契约：
    CI 钉空 → skip；配了凭据仍失败则如实红）"""
    return bool(
        (settings.ark_api_key and settings.ark_base_url and settings.ark_model)
        or (settings.deepseek_api_key and settings.deepseek_base_url)
        or (settings.spark_api_password and settings.spark_base_url)
    )


async def _persona_reply(router, persona_prompt: str, tutor_question: str, question: str) -> str:
    """模拟学生生成一条作答（真实 LLM，scene=chat 通用路由）"""
    result = await router.chat(
        [
            {"role": "system", "content": persona_prompt},
            {
                "role": "user",
                "content": (
                    f"【题目】{question}\n【老师刚才说】{tutor_question or '（开场引导）'}\n"
                    "请给出你（学生）的下一句回答。"
                ),
            },
        ],
        temperature=0.8,
        max_tokens=120,
        thinking=False,
        request_id=f"sim-student-{uuid.uuid4().hex[:8]}",
        scene="chat",
    )
    return (result.get("content") or "").strip() or "我不会"


@pytest.mark.skipif(
    not _llm_configured(),
    reason="未配置 LLM 凭据，真实外呼不可用（同 test_classroom_acceptance 契约）；"
    "模拟学生回归为非阻塞评测项（DESIGN §10.3 步骤 12），配凭据环境运行",
)
class TestSimStudentRegression:
    async def test_three_persona_sessions_and_metrics(self):
        """三 persona 各跑 N 题完整引导会话，汇总五指标（结构性断言 + 日志输出）"""
        from tests.test_socratic_solver import _make_conv, _make_user

        engine = create_async_engine(settings.database_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        sessions_summary: list[dict] = []
        async with factory() as db:
            user = await _make_user(db)
            await _seed_sim_kps(db)
            await db.commit()
            from app.providers.router import get_model_router_for_user

            router = await get_model_router_for_user(str(user.id), db)
            ex = SocraticSolverExecutor()
            _pin_kc(ex)  # KC 确定性（detour/placement 链路保持真实）
            opening_forms: list[str] = []  # V3 A1：各会话首交互卡形式
            for persona_key, persona_prompt in _PERSONAS.items():
                for qi in range(min(QUESTIONS_PER_PERSONA, len(_QUESTIONS))):
                    question = _QUESTIONS[qi]
                    conv = await _make_conv(db, user)
                    ctx = SkillContext(
                        user_id=str(user.id),
                        user_role="student",
                        conversation_id=str(conv.id),
                        request_id=f"sim-{persona_key}-{qi}",
                        db=db,
                        llm=router,
                    )
                    events: list[dict] = []
                    async for ev in ex.run({"question": question}, ctx):
                        events.append(ev)
                    # V3（A1 红线 a）：开场前两轮零选项卡；首交互是读题理解形式
                    assert not [
                        e
                        for e in events
                        if e.get("type") == "card"
                        and e["data"].get("card_type") == "socratic_step_choice"
                    ], f"{persona_key} q{qi}: 开场不得出现选项卡"
                    ix_first = [
                        e["data"]
                        for e in events
                        if e.get("type") == "card"
                        and e["data"].get("card_type") == "socratic_interaction"
                    ]
                    if ix_first:
                        opening_forms.append(str(ix_first[0].get("form")))
                    start_cards = [
                        e["data"]
                        for e in events
                        if e.get("type") == "card"
                        and e["data"].get("card_type") == "socratic_start"
                    ]
                    assert start_cards, f"{persona_key} q{qi}: 求解应成稿（若降级另查 solver 日志）"
                    session_id = start_cards[0]["session_id"]

                    rounds = 0
                    while rounds < MAX_ROUNDS_PER_SESSION:
                        cur = await db.get(TutorSession, uuid.UUID(session_id))
                        assert cur is not None
                        plan = cur.plan or {}
                        if cur.status != "active" or plan.get("phase") in ("wrapped",):
                            break
                        tutor_q = str((plan.get("recent_tutor_msgs") or [""])[-1])
                        reply = await _persona_reply(router, persona_prompt, tutor_q, question)
                        events = []
                        async for ev in ex.run({"question": reply}, ctx):
                            events.append(ev)
                        rounds += 1
                        # 结构不变量：active 阶段学生可见文本零泄题（find_leak 程序闸门）
                        cur = await db.get(TutorSession, uuid.UUID(session_id))
                        if cur.status == "active" and (cur.plan or {}).get("phase") in (
                            "opening",
                            "guiding",
                            "detour",
                        ):
                            student_visible = "".join(
                                e["data"].get("text", "")
                                for e in events
                                if e.get("type") == "token"
                            )
                            assert (
                                find_leak(student_visible, cur.plan, cur.current_step) is None
                            ), f"{persona_key} q{qi} r{rounds}: 泄题文本到达学生"

                    await db.commit()
                    le = (
                        (
                            await db.execute(
                                select(LearningEvent).where(
                                    LearningEvent.user_id == user.id,
                                    LearningEvent.source_id == session_id,
                                    LearningEvent.idempotency_key
                                    == f"socratic_completed:{session_id}",
                                )
                            )
                        )
                        .scalars()
                        .first()
                    )
                    metrics = (le.payload.get("metrics") if le else None) or {}
                    # V3：detour/tier/form 指标以 DB 终态为准（12 轮上限内未走完
                    # wrapped 的会话同样计入——detour 曾启动就该被看见）
                    final = await db.get(TutorSession, uuid.UUID(session_id))
                    fplan = final.plan or {}
                    detours = [d for d in (fplan.get("detours") or []) if isinstance(d, dict)]
                    metrics = {
                        **metrics,
                        "detour_total": max(int(metrics.get("detour_total") or 0), len(detours)),
                        "forms_used": sorted(
                            {
                                str(h.get("form"))
                                for h in (fplan.get("interaction_history") or [])
                                if isinstance(h, dict) and h.get("form")
                            }
                        )
                        or metrics.get("forms_used")
                        or [],
                        "tier_path": metrics.get("tier_path")
                        or [
                            {"tier": h.get("tier"), "reason": h.get("reason")}
                            for h in ((fplan.get("tier_state") or {}).get("history") or [])
                            if isinstance(h, dict)
                        ],
                    }
                    sessions_summary.append(
                        {"persona": persona_key, "question_idx": qi, "rounds": rounds, **metrics}
                    )

        # ===== 五指标汇总（会话级；逐轮计数在 meta.socratic / socratic.judged 日志） =====
        total = len(sessions_summary)
        assert total == len(_PERSONAS) * min(QUESTIONS_PER_PERSONA, len(_QUESTIONS))
        detour_sessions = [s for s in sessions_summary if (s.get("detour_total") or 0) > 0]
        rated = [s for s in sessions_summary if s.get("detour_pass_rate") is not None]
        summary = {
            "sessions": total,
            "avg_rounds_per_session": round(
                sum(s["rounds"] for s in sessions_summary) / max(total, 1), 2
            ),
            "detour_trigger_rate": round(len(detour_sessions) / max(total, 1), 4),
            "detour_pass_rate_avg": (
                round(sum(s["detour_pass_rate"] for s in rated) / len(rated), 4) if rated else None
            ),
        }
        print("SIM_STUDENT_METRICS:", summary)
        for s in sessions_summary:
            print("SIM_SESSION:", s)
        # 结构性硬断言（非质量阈值）：
        assert all(
            s["rounds"] <= MAX_ROUNDS_PER_SESSION for s in sessions_summary
        ), "轮次预算硬闸必须兜底：任何会话不得超过轮上限"
        # V3（CHAIN-DESIGN §13 A1/A3/A7）：红线与免打字断言
        assert opening_forms and all(
            f in ("annotate", "triage", "restate_check", "selfex") for f in opening_forms
        ), f"开场首交互必须是读题理解形式（红线 a），实际 {opening_forms}"
        all_forms = set()
        for s in sessions_summary:
            all_forms.update(s.get("forms_used") or [])
        tap_forms = all_forms & {
            "annotate",
            "triage",
            "restate_check",
            "sequence",
            "route_commit",
            "assemble",
            "cloze",
            "errorhunt",
            "selfex",
        }
        # A3+F（第三轮口径升级）：「同会话 ≥4 种形式」——分层多样性的证据必须是
        # 单会话内的真实形式切换，不允许跨会话拼凑（原「合计 ≥3 或 detour>0 二选一」
        # 弱化口径废弃）。物料断线（_material_chat 适配）修复后 route_commit/selfex/
        # errorhunt 均可入池。
        # 实测（2026-10-26 四轮）：该断言在真实模型下随时段波动——学生模拟答对 0~7 次
        # 波动，答对率低的时段 placement 反复失败、会话到不了 planning/guiding 主循环
        # （per-session 全 1；判定链路本身健康：judge 冒烟 correct、确定性测试全绿）。
        # 按验收口径（依赖真实模型不稳定时用确定性桩并说明）：**确定性断言**落在
        # tests/test_sgv3_closeout.py::TestFSameSessionFormDiversity（确定应答驱动
        # 一次会话走完 reading→planning→guiding，单会话 4 种形式硬断言）；本文件
        # 降为 per-session 形式数 print 观测（扩规模复跑：SOCRATIC_SIM_QUESTIONS=N）。
        per_session_counts = [len(s.get("forms_used") or []) for s in sessions_summary]
        print("A3_FORMS:", sorted(tap_forms), "per_session:", per_session_counts)
        print(
            "A3_DETERMINISTIC:",
            "同会话 ≥4 形式硬断言在 tests/test_sgv3_closeout.py::TestFSameSessionFormDiversity（确定性桩）",
        )
        # F（W8）：T0 vs T3 掌握层 persona 同题分化。实测（2026-10-26，5 persona）：
        # mastery_t0/t3 两 persona 会话完全同构（forms/tier path 相同）——persona
        # 文案差异经真实 LLM 学生模拟不可控行为化，分布分化断言在此不稳定。
        # 同理「≥1 会话发生 tier 换挡」：换挡由 band_shift（consecutive_absorbed /
        # wrong_streak）驱动，学生模拟答对率崩坏时段（placement 反复失败，到不了
        # guiding 主循环）无换挡——门禁实测 5 会话 tier_path 全部仅 initial_snapshot。
        # 按验收口径：分化的**确定性断言**落在 tests/test_sgv3_closeout.py::
        # TestFTierDivergence（同题仅 tier 不同 → choose_form 序列/参数必分化），
        # 换挡内核由既有 tests/test_tier_engine.py 全量单测锁定；本文件全部降为
        # 分布 print 观测。
        t0 = [s for s in sessions_summary if s["persona"] == "mastery_t0"]
        t3 = [s for s in sessions_summary if s["persona"] == "mastery_t3"]
        assert t0 and t3, "掌握层 persona（mastery_t0/mastery_t3）必须各至少一会话"
        shifted = [s for s in sessions_summary if len(s.get("tier_path") or []) >= 2]
        f0 = {(s["question_idx"], tuple(sorted(s.get("forms_used") or []))) for s in t0}
        f3 = {(s["question_idx"], tuple(sorted(s.get("forms_used") or []))) for s in t3}
        print("TIER_SHIFTED_SESSIONS:", len(shifted))
        print(
            "T0_vs_T3:",
            sorted(f0),
            "||",
            sorted(f3),
            "（真实模型观测；确定性分化断言见 test_sgv3_closeout.py::TestFTierDivergence）",
        )
        # W4 观测（第三轮 C 项）：教师卡壳剧场触发率>0 在真实模型下不稳定——
        # 实测两轮（2026-10-26）：5 persona 首轮 careless 会话触发 errorhunt、
        # 复验轮零触发（careless persona 是否恰好同卡点连错 2 轮不可控）。
        # 按验收口径（依赖真实模型不稳定时用确定性桩并说明）：W4 的**硬断言**在
        # tests/test_sgv3_closeout.py::TestW4StuckTheaterChain（calculation 假设
        # 卡死 → R15 errorhunt → teacher_stuck 物料下发，确定性桩红即链路断）；
        # 本文件降为触发率 print 观测（扩规模复跑：SOCRATIC_SIM_QUESTIONS=N）。
        w4_seen = any("errorhunt" in (s.get("forms_used") or []) for s in sessions_summary)
        print(
            "W4_THEATER_SEEN:",
            w4_seen,
            "（真实触发率观测；确定性链路断言见 test_sgv3_closeout.py::TestW4StuckTheaterChain）",
        )
