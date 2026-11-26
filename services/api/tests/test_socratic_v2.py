"""socratic_solver V2 对话策略引擎测试（student-guided-solving-v2 DESIGN §10.1 步骤 15）

覆盖：
1. 选项单发（DESIGN §3.6）：wrong/partial/clarification 后不再生成选项；历史回点重放原选项
2. 轮次预算硬闸：8 轮耗尽 → 强制档 3 示范 → 复述不过 → 出口选择（学生确认制）；
   非最后一步确认 → 档 4 揭示该步；最后一步出口走 answer→confirm 指引（档 4 禁用）
3. detour 分流隔离（DESIGN §3.5 分流规格，评审关键项）：检验题答对不得推进原步、
   不入错题本、原步轮次预算不动；通过 → mastery(weight=0.3) 写 gap_kp + 桥接回原步；
   跳过 → 强制工作示例档
4. JUDGE V2 契约：新字段（error_move/evidence_quote/probe_question/uptake）解析与缺字段回落
5. _update_mastery(weight) 兼容：默认 1.0 零改动、weight 缩放增益、wrong p*0.8 不受 weight 影响
6. 错题归因补全：error_type/kp_code 落库 + LearningEvent(socratic_step) 幂等键
7. KC 标注失败降级；meta.socratic 结构化信封；编码对齐断言
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from app.models.coursework import ErrorRecord, MasteryRecord
from app.models.growth import KpPrerequisite
from app.models.knowledge_point import KnowledgePoint
from app.models.learning_event import LearningEvent
from app.models.tutor_session import TutorSession
from app.services.kp_graph import GapResult, assert_code_alignment
from app.skills.socratic_solver import policy
from app.skills.socratic_solver.main import SocraticSolverExecutor
from tests.test_socratic_solver import (
    QUESTION,
    SOL_A,
    MockLLM,
    _cards,
    _ctx,
    _db,
    _judge_json,
    _make_conv,
    _make_tutor_session,
    _make_user,
    _meta,
    _plan,
    _run,
    _tokens,
)

V2_JUDGE_WRONG = (
    '{"verdict": "wrong", "misconception": "formula", '
    '"feedback_hint": "检查公式使用", '
    '"error_move": "把判别式算成了相反数", '
    '"evidence_quote": "b^2-4ac 取负", '
    '"probe_question": "判别式里 $-4ac$ 本来带着什么符号？", '
    '"uptake": "unclear", "hypothesis_kp": "一元二次方程判别式"}'
)

V2_JUDGE_CONCEPT = (
    '{"verdict": "wrong", "misconception": "concept", '
    '"feedback_hint": "概念混淆", '
    '"error_move": "把判别式当成了根", '
    '"evidence_quote": "判别式就是根", '
    '"probe_question": "判别式和根是一回事吗？", '
    '"uptake": "unclear", "hypothesis_kp": "一元二次方程判别式"}'
)


class _MsgStreamLLM(MockLLM):
    """记录 chat_stream 的 messages（追问 prompt 内容断言用）"""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.stream_messages: list[list[dict]] = []

    def chat_stream(self, messages, **kwargs):
        self.stream_messages.append(messages)
        return super().chat_stream(messages, **kwargs)


async def _make_kp(session, code: str = "MATH-TST-V2-001", name: str = "判别式") -> KnowledgePoint:
    """get-or-create：socratic _followup 尾部会 commit（断流保护），kp 行会留库——
    测试必须可重入（重复执行不撞 code 唯一约束）"""
    from sqlalchemy import select as _select

    existing = (
        await session.execute(_select(KnowledgePoint).where(KnowledgePoint.code == code))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    kp = KnowledgePoint(code=code, name=name)
    session.add(kp)
    await session.flush()
    return kp


def _v2_plan(steps=None, final_answer="x=3"):
    plan = _plan(steps=steps, final_answer=final_answer)
    policy.ensure_state(plan)
    plan["phase"] = policy.PHASE_GUIDING
    plan["steps"][0]["kp_code"] = "MATH-TST-V2-001"
    plan["steps"][0]["kp_name"] = "判别式"
    return plan


# ========== V3（CHAIN-DESIGN §3.1/§3.2）：reading 三幕推进 helper ==========


async def _latest_tutor_session(db, ctx):
    return (
        await db.execute(
            select(TutorSession)
            .where(
                TutorSession.conversation_id == ctx.conversation_id,
                TutorSession.user_id == ctx.user_id,
            )
            .order_by(TutorSession.updated_at.desc())
            .limit(1)
        )
    ).scalar_one()


def _perfect_payload(form: str, spec: dict) -> dict:
    """按后端留存的答案键构造「全对」interact payload（annotate/triage/restate 三形式）"""
    if form == "annotate":
        if spec.get("mode") == "figure":
            return {"picked_regions": [t["id"] for t in spec.get("_targets") or []]}
        return {"selected_tokens": spec.get("_targets") or []}
    if form == "triage":
        return {"assignment": spec.get("_truth") or {}}
    if form == "restate_check":
        flaw = spec.get("_flaw_index")
        return {"bad_sentence": flaw} if flaw is not None else {"all_correct": True}
    return {}


async def _drive_reading(db, ctx, *, rounds: int = 2) -> list[dict]:
    """推进 reading 两幕（全对 interact 应答）——V3 开场换血后，placement/detour
    门控在 planning 门槛（求解就绪后），测试需先走完读题两幕。返回事件流。"""
    from app.skills.socratic_solver.main import SocraticSolverExecutor

    ex = SocraticSolverExecutor()
    events: list[dict] = []
    for _ in range(rounds):
        ts = await _latest_tutor_session(db, ctx)
        plan = ts.plan or {}
        inter = plan.get("interactions") or {}
        if (
            not inter
            or not (plan.get("reading") or {}).get("act", 1)
            or plan["reading"].get("act", 1) >= 3
        ):
            break
        iid = list(inter.keys())[-1]
        entry = inter[iid]
        payload = _perfect_payload(entry["form"], entry.get("spec") or {})
        async for ev in ex.run(
            {
                "question": "[作答] 阅读完成",
                "tutor_action": "interact",
                "tutor_session_id": str(ts.id),
                "tutor_interaction": {
                    "interaction_id": iid,
                    "form": entry["form"],
                    "payload": payload,
                },
            },
            ctx,
        ):
            events.append(ev)
        await ex.drain_background_solves()
    return events


# ========== 1. 选项单发（DESIGN §3.6） ==========


class TestChoiceSingleIssue:
    async def test_wrong_does_not_reissue_choices(self):
        """答错后不再生成/补发选项卡（杀死「选错→换一批」循环的直接断言）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "formula", "检查公式")]},
                stream_text="看看移项时的符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "x=2 吧"}, _ctx(db, llm, user, conv))
            assert len(_cards(events, "socratic_step_choice")) == 0, "wrong 后不得重发选项卡"
            assert _cards(events, "socratic_error_analysis"), "wrong 后应下发错因分析卡"
            await db.refresh(ts)
            assert ts.plan["steps"][0]["choice_issued"] is False  # 首步从未发过（回点重放为空）

    async def test_first_issue_then_never_again(self):
        """首步发过选项（choice_issued）后 partial/clarification 均不再发"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["choice_issued"] = True
            plan["steps"][0]["choices"] = ["方向A", "方向B", "方向C"]
            _ts = await _make_tutor_session(
                db, user, conv, plan=plan
            )  # partial → 追问，不再补发选项
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("partial", None, "表述不完整")]},
                stream_text="方向对了一半，说得再具体一点？",
            )
            events = await _run({"question": "我想先移项"}, _ctx(db, llm, user, conv))
            assert len(_cards(events, "socratic_step_choice")) == 0

    async def test_history_refocus_replays_choices(self):
        """活跃会话回点历史步骤：重放当前步已用过的选项，绝不新生成"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"].append({"assertion": "$x=3$ 或 $x=-1$", "reason": "零乘积性质"})
            policy.ensure_state(plan)
            plan["steps"][1]["choice_issued"] = True
            plan["steps"][1]["choices"] = ["方向A", "方向B"]
            _ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=2)
            llm = MockLLM()
            events = await _run(
                {"question": "看看方向A", "tutor_action": "attempt", "tutor_step_no": 1},
                _ctx(db, llm, user, conv),
            )
            cards = _cards(events, "socratic_step_choice")
            assert len(cards) == 1
            assert cards[0]["options"] == ["方向A", "方向B"], "必须重放当前步的原选项"
            assert cards[0]["kind"] == "replay" and cards[0]["single_issue"] is True
            assert not llm.scenes("socratic_step_choices")  # 未调用选项生成
            assert not llm.stream_scenes("socratic_step_choices")


# ========== 2. 轮次预算硬闸（DESIGN §3.6） ==========


class TestRoundBudgetExit:
    async def test_budget_exhausted_forces_demo_then_exit_offer(self):
        """V4（Z4/T-DEMO/T10）：8 轮耗尽 → 首次 wrong 收示范确认按钮卡（学生确认制，
        不再无卡自动预告/置 demo_issued）；已确认前再 wrong → 出口选择（T10）；
        出口确认卡（socratic_exit_offer）下发；绝不自动揭示"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["round_budget"] = {"step_no": 0, "used": 0, "limit": 8}
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "calculation", "算错")] * 4},
                stream_by_scene={
                    "socratic_hint": ["我先把这一步完整做一遍。", "这步我直接做给你看。"]
                },
                stream_text="示范文本。",
            )
            ctx = _ctx(db, llm, user, conv)
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                # 耗尽前的最后一轮 wrong（used 7→8）：V4 → 示范确认按钮卡（非自动示范）
                plan_obj = (await db.get(TutorSession, ts.id)).plan
                plan_obj["round_budget"]["step_no"] = 1
                plan_obj["round_budget"]["used"] = 7
                await db.flush()
                _ev1 = await _run({"question": "又错了"}, ctx)
                await db.refresh(ts)
                assert (
                    ts.plan["steps"][0].get("demo_issued") is not True
                ), "V4 Z4：首耗尽不再无卡自动置 demo_issued（等待学生确认）"
                confirm1 = _cards(_ev1, "socratic_confirm")
                assert confirm1, "V4：首耗尽必发 socratic_confirm 确认卡"
                assert any(
                    b.get("action") == "demo_confirm" for b in confirm1[0].get("buttons", [])
                ), "确认卡含 demo_confirm 按钮"

                # 确认卡后仍 wrong → 出口选择（V4 T10 出口按钮卡）
                ev2 = await _run({"question": "还是不对"}, ctx)
                await db.refresh(ts)
                assert ts.plan["steps"][0].get("exit_offer") is True
                assert "完整做一遍" in _tokens(ev2) or "直接看答案" in _tokens(ev2)
                assert _cards(ev2, "socratic_exit_offer"), "V4：出口确认按钮卡"
                # 出口选择后不再有新追问生成（dedup/feedback 场景不再被调用）
                assert len(_cards(ev2, "socratic_step_choice")) == 0

    async def test_exit_confirm_reveals_step_not_last(self):
        """非最后一步：学生确认出口 → 档 4 揭示该步（was_revealed）→ 推进到下一步"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["exit_offer"] = True
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(stream_text="这一步这样做：先算判别式 $b^2-4ac$。")
            events = await _run({"question": "好"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["steps"][0]["was_revealed"] is True
            assert ts.current_step == 2, "揭示视同该步完成，推进"
            # 揭示后下一步引导可见
            assert "第 2 步" in _tokens(events) or len(_tokens(events)) > 0

    async def test_exit_confirm_last_step_points_to_answer_flow(self):
        """最后一步：出口确认不揭示（档 4 对最后一步必被 find_leak 拦截），
        指引走既有 answer→confirm 整题揭示"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            one_step = [{"assertion": "$x=3$", "reason": "直接求解", "exit_offer": True}]
            ts = await _make_tutor_session(
                db, user, conv, plan=_v2_plan(steps=one_step), current_step=1
            )
            llm = MockLLM(stream_text="不应被下发")
            events = await _run({"question": "好"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.current_step == 1, "最后一步不得经档 4 揭示推进"
            assert ts.status == "active"
            assert "直接看答案" in _tokens(events), "应指引 answer→confirm 整题揭示"
            assert "不应被下发" not in _tokens(events)


# ========== 3. detour 分流隔离（DESIGN §3.5，评审关键项） ==========


def _detour_gap():
    return GapResult(
        kp_code="MATH-TST-V2-001",
        chain=["MATH-TST-V2-PRE"],
        gap_kp="MATH-TST-V2-PRE",
        gap_name="因式分解",
        gap_mastery=0.2,
    )


def _plan_with_active_detour():
    plan = _v2_plan()
    plan["phase"] = policy.PHASE_DETOUR
    plan["detours"] = [
        {
            "detour_id": "dt1",
            "kp_code": "MATH-TST-V2-PRE",
            "kp_name": "因式分解",
            "origin_step": 1,
            "status": "active",
            "rounds": 0,
            "attempt_no": 1,
            "tried_kps": ["MATH-TST-V2-PRE"],
            "check_question": "分解 $x^2-5x+6$",
            "check_answer": "$(x-2)(x-6)$",
            "check_answer_hash": "abc",
            "worked_example": "示例：提取公因式…",
        }
    ]
    return plan


class TestDetourIsolation:
    async def test_check_answer_correct_isolated_from_original_step(self):
        """检验题答对：detour passed + 桥接回原步；原步 current_step/轮次预算/step_stats
        不动、不入错题本（分流规格必测断言）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _plan_with_active_detour()
            plan["round_budget"] = {"step_no": 1, "used": 3, "limit": 8}
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            kp = await _make_kp(db, "MATH-TST-V2-PRE", "因式分解")
            llm = MockLLM(stream_text="不应出现")
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=AsyncMock(return_value=_detour_gap()),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=True),
                ),
            ):
                events = await _run({"question": "$(x-2)(x-6)$"}, _ctx(db, llm, user, conv))

            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert detour["status"] == "passed"
            assert ts.plan["phase"] == "guiding", "检验通过回原步（guiding）"
            assert ts.current_step == 1, "原题进度冻结：current_step 不动"
            assert ts.plan["round_budget"]["used"] == 3, "检验题作答不得计入原步轮次预算"
            assert not (ts.plan.get("step_stats") or {}), "step_stats 不动（检验隔离）"
            assert ts.attempts_on_step == 0
            # 桥接语 + detour_result 卡
            assert "回到原题第 1 步" in _tokens(events)
            results = _cards(events, "socratic_detour_result")
            assert results and results[0]["status"] == "passed"
            # 掌握度 weight=0.3 写 gap_kp
            mr = await db.get(MasteryRecord, (user.id, kp.id))
            assert mr is not None, "补课检验通过应写 gap_kp 掌握度"
            # 不入错题本
            from app.models.coursework import ErrorRecord

            errs = (
                await db.execute(select(ErrorRecord).where(ErrorRecord.user_id == user.id))
            ).all()
            assert errs == [], "检验题答对（或答错）都不入错题本"

    async def test_check_fail_then_skip_forces_worked_example(self):
        """detour_skip：detour=skipped → 回原步强制档 3（工作示例），不强迫绕行"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts = await _make_tutor_session(db, user, conv, plan=_plan_with_active_detour())
            llm = MockLLM(stream_text="不应出现")
            events = await _run(
                {"question": "不补了", "tutor_action": "detour_skip"}, _ctx(db, llm, user, conv)
            )
            await db.refresh(ts)
            assert ts.plan["detours"][0]["status"] == "skipped"
            assert ts.plan["phase"] == "guiding"
            assert ts.plan["steps"][0]["scaffold_pos"] == 3, "跳过补课 → 强制工作示例档"
            results = _cards(events, "socratic_detour_result")
            assert results and results[0]["status"] == "skipped"

    async def test_frustration_gate_starts_detour(self):
        """受挫门控（触发器 2）：同一步 concept 连错 2 次 → 启动 detour（补课卡下发）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["concept_streak"] = 1  # 已连错 1 次 concept
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [V2_JUDGE_CONCEPT],
                    "socratic_detour": [
                        '{"worked_example": "示例：十字相乘…", "check_question": "分解 $x^2-5x+6$", "check_answer": "$(x-2)(x-3)$"}'
                    ],
                },
                stream_text="看看这个概念。",
            )
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=AsyncMock(return_value=_detour_gap()),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "判别式就是根"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            detours = ts.plan.get("detours") or []
            assert detours and detours[-1]["status"] == "active"
            assert ts.plan["phase"] == "detour"
            detour_cards = _cards(events, "socratic_detour")
            assert detour_cards, "补课卡应下发"
            assert detour_cards[0]["kp_name"] == "因式分解"
            assert detour_cards[0]["check_question"]

    async def test_explicit_help_button_triggers_gap_gate(self):
        """A16 显式求助即诊断：「我没思路」强信号直接触发 gap 门控，
        不设 scaffold_pos 门槛（开场首步 scaffold_pos=0 也必须得到诊断）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["scaffold_pos"] = 0  # 开场首步：低档位
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [_judge_json("clarification")],
                    "socratic_detour": [
                        '{"worked_example": "示例…", "check_question": "分解 $x^2-5x+6$", '
                        '"check_answer": "$(x-2)(x-3)$"}'
                    ],
                },
                stream_text="不应出现",
            )
            with patch(
                "app.skills.socratic_solver.main.kp_graph_locate_gap",
                new=AsyncMock(return_value=_detour_gap()),
            ):
                events = await _run({"question": "我没思路"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["phase"] == "detour", "显式求助（首步低档）必须直接进补课诊断"
            assert (ts.plan.get("detours") or [{}])[-1]["status"] == "active"
            assert len(_cards(events, "socratic_detour")) == 1

    async def test_zero_adjacency_downgrades_to_scaffold(self):
        """前置链零邻接（编码未对齐）：不冒充绕行，降级为强制加档兜底"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["concept_streak"] = 1
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "concept", "概念混淆")]},
                stream_text="我换个讲法。",
            )
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=AsyncMock(
                        return_value=GapResult(
                            kp_code="MATH-TST-V2-001", chain=[], zero_adjacency=True
                        )
                    ),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "不懂"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan.get("detours") in (None, []), "零邻接不得伪造 detour"
            assert ts.plan["phase"] == "guiding"
            assert ts.plan["steps"][0]["scaffold_pos"] >= 1, "降级为加档兜底"
            assert len(_cards(events, "socratic_detour")) == 0


# ========== 4. JUDGE V2 契约 ==========


class TestJudgeV2Contract:
    def test_parse_new_fields(self):
        ex = SocraticSolverExecutor()
        verdict, judge = ex._parse_judge(V2_JUDGE_WRONG)
        assert verdict == "wrong"
        assert judge["error_move"] == "把判别式算成了相反数"
        assert judge["evidence_quote"] == "b^2-4ac 取负"
        assert judge["probe_question"].startswith("判别式")
        assert judge["uptake"] == "unclear"
        assert judge["hypothesis_kp"] == "一元二次方程判别式"

    def test_parse_missing_fields_falls_back(self):
        """旧格式 judge JSON（无 V2 字段）→ 新字段为 None，走现状文案路径"""
        ex = SocraticSolverExecutor()
        verdict, judge = ex._parse_judge(_judge_json("wrong", "formula", "检查公式"))
        assert verdict == "wrong" and judge["misconception"] == "formula"
        assert judge["error_move"] is None
        assert judge["evidence_quote"] is None
        assert judge["probe_question"] is None
        assert judge["uptake"] is None

    def test_parse_null_strings(self):
        ex = SocraticSolverExecutor()
        verdict, judge = ex._parse_judge(
            '{"verdict": "partial", "error_move": "null", "probe_question": ""}'
        )
        assert judge["error_move"] is None and judge["probe_question"] is None

    async def test_judge_budget_raised_to_900(self):
        """_judge max_tokens 600→900（DESIGN §3.3.5：新五字段后 600 大概率截断）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "formula", "检查公式")]},
                stream_text="追问文本。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "x=2 吧"}, _ctx(db, llm, user, conv))
            call = llm.scenes("socratic_judge")[0]
            assert call["max_tokens"] == 900


# ========== 5. _update_mastery(weight) 兼容（DESIGN §5.1） ==========


class TestMasteryWeight:
    async def test_weight_scales_gain_and_default_unchanged(self):
        """weight 缩放正确增益；默认 1.0 与原行为一致；wrong 分支 p*0.8 不受 weight 影响"""
        from app.gateway.student_router import _update_mastery

        async with _db() as db:
            kp_def = await _make_kp(db, "MATH-TST-V2-WD", "权重默认")
            kp_half = await _make_kp(db, "MATH-TST-V2-WH", "权重一半")
            kp_wrong = await _make_kp(db, "MATH-TST-V2-WR", "权重错误")
            user = await _make_user(db)
            # 初始 mastery 0.5：correct weight=1.0 → 0.5+0.5*0.2 = 0.6；weight=0.5 → 0.55；
            # wrong weight=0.3 → 0.5*0.8 = 0.4（p*0.8 分支不受 weight 影响）
            assert await _update_mastery(db, user.id, kp_def.code, correct=True) is True
            assert (
                await _update_mastery(db, user.id, kp_half.code, correct=True, weight=0.5) is True
            )
            assert (
                await _update_mastery(db, user.id, kp_wrong.code, correct=False, weight=0.3) is True
            )
            mr_def = await db.get(MasteryRecord, (user.id, kp_def.id))
            mr_half = await db.get(MasteryRecord, (user.id, kp_half.id))
            mr_wrong = await db.get(MasteryRecord, (user.id, kp_wrong.id))
            assert abs(float(mr_def.mastery) - 0.6) < 1e-9
            assert abs(float(mr_half.mastery) - 0.55) < 1e-9, "weight=0.5 增益减半"
            assert abs(float(mr_wrong.mastery) - 0.4) < 1e-9, "wrong → p*0.8 不受 weight 影响"

    async def test_weight_clamped(self):
        from app.gateway.student_router import _update_mastery

        async with _db() as db:
            kp = await _make_kp(db, "MATH-TST-V2-CLAMP", "夹紧")
            user = await _make_user(db)
            await _update_mastery(db, user.id, kp.code, correct=True, weight=5.0)
            mr = await db.get(MasteryRecord, (user.id, kp.id))
            assert abs(float(mr.mastery) - 0.6) < 1e-9, "weight clamp 到 1.0（gain=0.2）"


# ========== 6. 错题归因补全 + 学情事件（DESIGN §5.1/§5.3.1） ==========


class TestAttributionAndEvents:
    async def test_wrong_writes_error_type_kp_code_and_learning_event(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _make_kp(db)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="看看判别式的符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run(
                    {"question": "b^2-4ac 取负", "client_msg_id": "cm-v2-1"},
                    _ctx(db, llm, user, conv),
                )
            # 掌握度写回（wrong → correct=False）
            kp = (
                await db.execute(
                    select(KnowledgePoint).where(KnowledgePoint.code == "MATH-TST-V2-001")
                )
            ).scalar_one()
            mr = await db.get(MasteryRecord, (user.id, kp.id))
            assert mr is not None and mr.practice_count == 1
            # 学习事件幂等键
            le = (
                await db.execute(
                    select(LearningEvent).where(
                        LearningEvent.user_id == user.id,
                        LearningEvent.event_type == "socratic_step",
                    )
                )
            ).scalar_one()
            assert le.idempotency_key.endswith(":cm-v2-1")
            assert le.payload["verdict"] == "wrong"
            assert le.payload["kp_code"] == "MATH-TST-V2-001"
            # meta.socratic 结构化信封
            meta = _meta(events)
            socr = meta.get("socratic") or {}
            assert socr.get("phase") == "guiding"
            assert socr.get("verdict") == "wrong"
            assert socr.get("kp_code") == "MATH-TST-V2-001"
            assert "round_used" in socr and "leak_blocked" in socr

    async def test_error_analysis_card_fields(self):
        """错因分析卡字段齐全：misconception_zh 由后端下发（单一映射源）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = _MsgStreamLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="看看判别式的符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            card = _cards(events, "socratic_error_analysis")[0]
            assert card["misconception"] == "formula"
            assert card["misconception_zh"] == "公式用错"
            assert card["error_move"] == "把判别式算成了相反数"
            assert card["evidence_quote"] == "b^2-4ac 取负"
            assert card["probe_question"]
            assert card["kp_name"] == "判别式"
            # 追问 prompt 必须带错因定位与原话（错因假设驱动的追问）
            hint_call = llm.stream_messages[-1]
            content = hint_call[0]["content"]
            assert "把判别式算成了相反数" in content
            assert "b^2-4ac 取负" in content


# ========== 7. KC 标注降级 + 编码对齐 ==========


class TestKCAndAlignment:
    async def test_kc_tag_failure_degrades(self):
        """KC 标注失败/超时 → 步骤无 kp、无 baseline，会话优雅降级为现状行为"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                chat_by_scene={"socratic_kc_tag": ["不是 JSON 的垃圾输出"]},
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=0$ 可分解\n原因：十字相乘\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="你觉得这题考什么？",
            )
            events = await _run({"question": QUESTION}, _ctx(db, llm, user, conv))
            assert len(_cards(events, "socratic_start")) == 1
            meta = _meta(events)
            assert meta.get("session_id")
            ts = (
                await db.execute(select(TutorSession).where(TutorSession.user_id == user.id))
            ).scalar_one()
            assert not ts.plan["steps"][0].get("kp_code"), "KC 失败 → 无 kp_code"
            assert ts.plan.get("mastery_baseline") in (None, {}), "无 baseline"

    async def test_assert_code_alignment_empty_db(self):
        """空库（零边）→ 报告 total=0、coverage=1.0。

        前提自建：全量跑时 test_socratic_sim_student 等已 commit 的 MATH-SIM-* 边
        留库（_cleanup_pb_test_data 只清 pb%/TST%/BK-hex/MX-hex 前缀，MATH-SIM-*
        不在白名单）——本测试显式清空 kp_prerequisites 并 commit 后再断言。"""
        from sqlalchemy import delete as _delete

        async with _db() as db:
            await db.execute(_delete(KpPrerequisite))
            await db.commit()
            report = await assert_code_alignment(db)
            assert report["total"] == 0 and report["coverage"] == 1.0

    async def test_assert_code_alignment_with_dangling_edge(self):
        """悬空边（码不在 knowledge_points）→ 覆盖率 <100%（A15 断言可检出）。

        同样前提自建清空 kp_prerequisites（防全量跑残留边计入 total/coverage）；
        本测试插入的行随 _db() 收尾 rollback 自动清理，不污染后续测试。"""
        from sqlalchemy import delete as _delete

        async with _db() as db:
            await db.execute(_delete(KpPrerequisite))
            await db.commit()
            await _make_kp(db, "MATH-TST-V2-AL-1", "对齐A")
            db.add(KpPrerequisite(kp_code="MATH-TST-V2-AL-1", prereq_code="MATH-GHOST-404"))
            await db.flush()
            report = await assert_code_alignment(db)
            assert report["total"] == 2
            assert "MATH-GHOST-404" in report["missing"]
            assert report["coverage"] == 0.5


# ========== 7b. sgv2 第二批：前置祖先注入 / 冷启动 / 总结学情 / 脚本对齐 ==========


class TestTeachingPrereqLine:
    async def test_teaching_context_includes_weak_prereq_ancestor(self):
        """§5.2 完整版：teaching 块带【前置】最近未掌握祖先（与 detour 同口径）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            pre_kp = await _make_kp(db, "MATH-TST-V2-PRE2", "因式分解")
            await _make_kp(db)  # 本步 kp（MATH-TST-V2-001）
            db.add(
                KpPrerequisite(
                    kp_code="MATH-TST-V2-001",
                    prereq_code="MATH-TST-V2-PRE2",
                    source="curriculum",
                    status="approved",
                )
            )
            await db.flush()
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = _MsgStreamLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="看看判别式的符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            assert _cards(events, "socratic_error_analysis")
            content = llm.stream_messages[-1][0]["content"]
            assert (
                "【前置】" in content or "前置「因式分解」" in content
            ), "teaching 块必须携带最近未掌握的前置祖先（§5.2）"
            assert pre_kp.name in content

    async def test_teaching_context_empty_when_no_prereq(self):
        """全链达标/零邻接 → 前置行留空（不臆断，DESIGN §5.3 无数据不臆断）。
        用全新 kp 码（无边）——上一用例经 _followup commit 留库的边不影响本用例前提"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["kp_code"] = "MATH-TST-V2-NOPRE"
            plan["steps"][0]["kp_name"] = "无前置考点"
            _ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = _MsgStreamLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="看看判别式的符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            content = llm.stream_messages[-1][0]["content"]
            assert "前置「" not in content, "零邻接时不得伪造前置祖先"


class TestColdStartProfile:
    def _kc_payload(self, name="全新考点甲"):
        return f'{{"question_kp": "{name}", "steps": [{{"step": 1, "kp": "{name}"}}]}}'

    async def test_profiled_user_new_kp_starts_at_0(self):
        """§5.3：有档案（存在其它 kp 的掌握记录）+ 本题新 kp 未命中薄弱 → 起步 0"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            other = await _make_kp(db, "MATH-TST-CS-OTHER", "旧考点")
            db.add(MasteryRecord(user_id=user.id, kp_id=other.id, mastery=0.8))
            new_kp = await _make_kp(db, "MATH-TST-CS-NEW", "全新考点甲")
            await db.flush()
            llm = MockLLM(
                chat_by_scene={"socratic_kc_tag": [self._kc_payload()]},
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=0$ 可分解\n原因：十字相乘\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="你觉得这题考什么？",
            )
            events = await _run({"question": QUESTION}, _ctx(db, llm, user, conv))
            assert len(_cards(events, "socratic_start")) == 1
            ts = (
                await db.execute(select(TutorSession).where(TutorSession.user_id == user.id))
            ).scalar_one()
            assert ts.plan["steps"][0].get("kp_code") == new_kp.code
            assert ts.plan["steps"][0]["scaffold_pos"] == 0, "有档案新 kp 未命中薄弱起步 0"

    async def test_fresh_user_starts_at_1(self):
        """§5.3：新用户（无任何 mastery_records）→ 冷启动起步 1"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _make_kp(db, "MATH-TST-CS-NEW", "全新考点甲")
            llm = MockLLM(
                chat_by_scene={"socratic_kc_tag": [self._kc_payload()]},
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=0$ 可分解\n原因：十字相乘\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="你觉得这题考什么？",
            )
            events = await _run({"question": QUESTION}, _ctx(db, llm, user, conv))
            assert len(_cards(events, "socratic_start")) == 1
            ts = (
                await db.execute(select(TutorSession).where(TutorSession.user_id == user.id))
            ).scalar_one()
            assert ts.plan["steps"][0]["scaffold_pos"] == 1, "新用户冷启动起步 1"


class TestSummarySessionStats:
    async def test_summary_includes_hint_stats_and_misconceptions(self):
        """§5.2 影响点：COMPLETE_SUMMARY 注入本会话 hint_stats + 错因分布"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = _MsgStreamLLM(
                chat_by_scene={
                    "socratic_judge": [
                        V2_JUDGE_WRONG,
                        _judge_json("correct"),
                        _judge_json("correct"),
                    ]
                },
                stream_text="继续想想？",
            )
            ctx = _ctx(db, llm, user, conv)
            with patch(
                "app.skills.socratic_solver.main.check_equivalence",
                new=AsyncMock(return_value={"verdict": "pending_review", "method": "parse_error"}),
            ):
                await _run({"question": "x=2 吧"}, ctx)  # wrong → point×1
                await _run({"question": "分解为 (x-3)(x+1)=0"}, ctx)  # 答对第 1 步
                await _run({"question": "x=3 或 x=-1"}, ctx)  # 答对最后一步 → converging
                await _run({"question": "关键是先分解再令因式为零"}, ctx)  # wrapped 总结
            summary_calls = [
                m
                for i, m in enumerate(llm.stream_messages)
                if llm.stream_calls[i].get("scene") == "socratic_summary"
            ]
            assert summary_calls, "wrapped 应调用总结"
            content = summary_calls[-1][0]["content"]
            assert "本会话学情" in content and "提示使用" in content, "hint_stats 注入总结"
            assert "公式用错×1" in content, "错因分布注入总结"


class TestSeedAlignmentGuard:
    async def test_assert_edges_alignable_blocks_dangling(self):
        """§4.2 步骤 2（A15）：待插入边码不在 knowledge_points → RuntimeError 阻断"""
        from scripts.seed_kp_prerequisites import assert_edges_alignable

        async with _db() as db:
            with pytest.raises(RuntimeError, match="编码对齐断言失败"):
                await assert_edges_alignable(db, [("MATH-GHOST-X", "MATH-GHOST-Y")])

    async def test_assert_edges_alignable_passes_when_aligned(self):
        from scripts.seed_kp_prerequisites import assert_edges_alignable

        async with _db() as db:
            await _make_kp(db, "MATH-TST-SEED-A", "种子A")
            await _make_kp(db, "MATH-TST-SEED-B", "种子B")
            report = await assert_edges_alignable(db, [("MATH-TST-SEED-A", "MATH-TST-SEED-B")])
            assert report["coverage"] == 1.0 and report["missing"] == []


# ========== 8. 策略层纯函数（policy.py） ==========


class TestPolicyUnit:
    def test_scaffold_adjust_contingency(self):
        """take-up 权变：wrong 升档、correct absorbed 降档、partial 持平"""
        assert policy.adjust_scaffold(1, verdict="wrong", uptake=None) == 2
        assert policy.adjust_scaffold(2, verdict="correct", uptake="absorbed") == 1
        assert policy.adjust_scaffold(2, verdict="partial", uptake="unclear") == 2
        assert policy.adjust_scaffold(0, verdict="wrong", uptake="not_absorbed") == 1

    def test_next_step_start_pos_fade(self):
        """自适应渐退：下一步起点 = max(0, prev_max − 1)（A3）"""
        assert policy.next_step_start_pos(0) == 0
        assert policy.next_step_start_pos(2) == 1
        assert policy.next_step_start_pos(4) == 3

    def test_starting_scaffold_cold_start(self):
        """冷启动（无记录）起步 1；薄弱命中 1；已掌握 + 连对 2 步起步 0"""
        assert (
            policy.starting_scaffold(
                mastery=None, weak_hit=False, prereq_risk=False, streak_independent=0
            )
            == 1
        )
        assert (
            policy.starting_scaffold(
                mastery=0.9, weak_hit=True, prereq_risk=False, streak_independent=0
            )
            == 1
        )
        assert (
            policy.starting_scaffold(
                mastery=0.9, weak_hit=False, prereq_risk=False, streak_independent=2
            )
            == 0
        )
        assert (
            policy.starting_scaffold(
                mastery=0.3, weak_hit=False, prereq_risk=False, streak_independent=0
            )
            == 1
        )

    def test_round_budget_resets_on_step_change(self):
        plan: dict = {"round_budget": {"step_no": 1, "used": 8, "limit": 8}}
        assert policy.round_exhausted(plan, 1) is True
        assert policy.round_exhausted(plan, 2) is False
        used = policy.bump_round(plan, 2)
        assert used == 1 and plan["round_budget"]["step_no"] == 2

    def test_hypothesis_queue_dedup_and_top(self):
        plan: dict = {"steps": [{"assertion": "a", "reason": "r"}]}
        policy.ensure_state(plan)
        assert policy.record_hypothesis(plan, 1, "formula", "算反了") is True
        assert policy.record_hypothesis(plan, 1, "formula", "算反了") is False  # 去重
        assert policy.record_hypothesis(plan, 1, "concept", None) is True
        top = policy.top_hypothesis(plan, 1)
        assert top["misconception"] == "formula" and top["count"] == 2

    def test_frustration_gate(self):
        plan: dict = {"steps": [{"assertion": "a", "reason": "r"}]}
        policy.ensure_state(plan)
        assert (
            policy.frustration_gate_hit(plan, 1, verdict="wrong", misconception="concept") is False
        )
        assert (
            policy.frustration_gate_hit(plan, 1, verdict="wrong", misconception="concept") is True
        )
        plan2: dict = {"steps": [{"assertion": "a", "reason": "r"}]}
        policy.ensure_state(plan2)
        for _ in range(3):
            hit = policy.frustration_gate_hit(
                plan2, 1, verdict="wrong", misconception="calculation"
            )
        assert hit is True, "wrong 累计 3 次触发"

    def test_help_gate_strong_vs_weak(self):
        """显式求助强信号不设档位门槛；自发负向输入保留 scaffold_pos≥2 门槛"""
        assert policy.help_gate_hit("我没思路", scaffold_pos=0) is True
        assert policy.help_gate_hit("太难了吧", scaffold_pos=0) is False
        assert policy.help_gate_hit("太难了吧", scaffold_pos=2) is True

    def test_exit_confirm_regex(self):
        assert policy.EXIT_CONFIRM_RE.match("好")
        assert policy.EXIT_CONFIRM_RE.match("可以吧")
        assert not policy.EXIT_CONFIRM_RE.match("我想再试试")

    def test_old_session_defaults_to_guiding(self):
        """旧会话（无 phase）缺省 guiding，零迁移（DESIGN §6.5.6）"""
        plan: dict = {"steps": [{"assertion": "a", "reason": "r"}], "recent_attempts": []}
        policy.ensure_state(plan)
        assert plan["phase"] == policy.PHASE_GUIDING
        assert plan["round_budget"]["limit"] == policy.ROUND_BUDGET_LIMIT
        assert plan["steps"][0]["scaffold_pos"] == 0


# ========== 9b. 评审修复回归：泄题守卫 / new_problem 过闸 / regenerate 幂等 / 信封字段 ==========


class TestDetourMaterialLeakGuard:
    async def test_leaky_material_blocks_detour(self):
        """评审2：物料含原题终答 → find_leak 程序拦截（重生成一次仍泄 → fail-open
        跳过绕行）——泄题红线由程序保证，不得仅靠 prompt 自觉"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["concept_streak"] = 1
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            # 隔离：清掉同 gap kp 的缓存行（前序用例 commit 留库）
            from sqlalchemy import delete as _delete

            from app.models.growth import KpResource as _KpRes

            await db.execute(_delete(_KpRes).where(_KpRes.kp_code == "MATH-TST-V2-PRE"))
            await db.flush()
            # 两次物料都复述原题终答 x=3（plan.final_answer="x=3"）
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [V2_JUDGE_CONCEPT],
                    "socratic_detour": [
                        '{"worked_example": "比如解 $x^2-2x-3=0$ 得 x=3", '
                        '"check_question": "那 $x^2-2x-3=0$ 的根是", "check_answer": "x=3"}',
                        '{"worked_example": "答案是 x=3 的题", "check_question": "x=3 对吗", "check_answer": "x=3"}',
                    ],
                },
                stream_text="不应出现",
            )
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=AsyncMock(return_value=_detour_gap()),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "判别式就是根"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert "x=3" not in _tokens(events), "泄题物料不得下发"
            assert len(_cards(events, "socratic_detour")) == 0, "两次物料均泄题 → 绕行不启动"
            assert ts.plan["phase"] == "guiding", "fail-open 降级回原步"
            assert ts.plan["steps"][0]["scaffold_pos"] >= 3, "降级为强制加档兜底"

    async def test_material_prompt_hides_current_step_assertion(self):
        """评审2：物料生成 prompt 不得注入未完成步的隐藏断言（此前注入 80 字断言原文）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["concept_streak"] = 1
            _ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [V2_JUDGE_CONCEPT],
                    "socratic_detour": [
                        '{"worked_example": "标准示例：十字相乘 $x^2-5x+6$。", '
                        '"check_question": "分解 $x^2+7x+12$", "check_answer": "$(x+3)(x+4)$"}'
                    ],
                },
                stream_text="不应出现",
            )
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=AsyncMock(return_value=_detour_gap()),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                await _run({"question": "判别式就是根"}, _ctx(db, llm, user, conv))
            detour_calls = [c for c in llm.chat_calls if c.get("scene") == "socratic_detour"]
            assert detour_calls, "物料生成应被调用"
            user_content = detour_calls[0]["messages"][-1]["content"]
            assert "可分解为" not in user_content, "不得注入当前步隐藏断言"
            assert "对他隐藏" in user_content, "仅给无结论的步号语境"


class TestDetourNewProblemGate:
    async def test_real_new_problem_during_detour_skips_and_opens(self):
        """评审3：补课中发过闸的真新题 → detour=skipped + 旧会话 abandoned + 新题入口
        （DESIGN §3.5 分流规格：绕行不跨题）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts = await _make_tutor_session(db, user, conv, plan=_plan_with_active_detour())
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("new_problem")]},
                stream_by_scene={"socratic_solver": [SOL_A]},
                stream_text="新题引导？",
            )
            events = await _run(
                {"question": "改做这题：已知 $x+y=3$ 且 $xy=2$，求 $x^2+y^2$"},
                _ctx(db, llm, user, conv),
            )
            await db.refresh(ts)
            assert ts.plan["detours"][0]["status"] == "skipped", "绕行不跨题：detour 置 skipped"
            assert ts.status == "abandoned"
            assert len(_cards(events, "socratic_start")) == 1, "走新题入口（绕行不跨题）"


class TestRegenerateSedimentGuard:
    async def test_regenerate_on_converging_does_not_advance(self):
        """评审4：converging 会话 regenerate 回应——只重放总结，不推进 status/phase、
        不写 socratic_completed（否则快照恢复后 active 会话带 completed 事件）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["phase"] = policy.PHASE_CONVERGING
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(stream_text="总结：这题的关键是先分解。")
            events = await _run(
                {
                    "question": "关键是先分解",
                    "tutor_session_id": str(ts.id),
                    "_regenerate": True,
                },
                _ctx(db, llm, user, conv),
            )
            assert _cards(events, "socratic_complete"), "regenerate 仍重放完成卡"
            await db.refresh(ts)
            assert ts.status == "active", "regenerate 不得推进会话状态"
            assert ts.plan["phase"] == "converging"
            les = (
                (
                    await db.execute(
                        select(LearningEvent).where(
                            LearningEvent.user_id == user.id,
                            LearningEvent.event_type == "socratic_completed",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert les == [], "regenerate 不得写沉淀事件"

    async def test_regenerate_active_answer_confirm_does_not_advance(self):
        """评审4：active 会话上 regenerate answer_confirm——不揭示、不推进、不沉淀
        （此前会写 socratic_completed 后被快照恢复成 active，且幂等键冲突可致整轮失败）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = MockLLM(stream_text="完整解答，对照看看。")
            events = await _run(
                {
                    "question": "确认，给我看",
                    "tutor_session_id": str(ts.id),
                    "tutor_action": "answer_confirm",
                    "_regenerate": True,
                },
                _ctx(db, llm, user, conv),
            )
            assert _cards(events, "socratic_complete"), "重放总结与完成卡"
            await db.refresh(ts)
            assert ts.status == "active", "regenerate 不得置 revealed"
            les = (
                (
                    await db.execute(
                        select(LearningEvent).where(
                            LearningEvent.user_id == user.id,
                            LearningEvent.event_type == "socratic_completed",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert les == []


# ========== 10. sgv2 第三批：take-up 双向 / 假设轮转 / 判答超时 / bypass / detour 边界 ==========


class TestTakeupBidirectional:
    """G1（A17 take-up 双向权变）：correct+absorbed 降档；partial+not_absorbed 升档"""

    def test_adjust_scaffold_fix_no_tautology(self):
        """policy.adjust_scaffold correct 分支不得再是同义反复：absorbed → max(0, prev−1)"""
        assert policy.adjust_scaffold(3, verdict="correct", uptake="absorbed") == 2
        assert policy.adjust_scaffold(1, verdict="correct", uptake="absorbed") == 0
        assert policy.adjust_scaffold(0, verdict="correct", uptake="absorbed") == 0
        assert policy.adjust_scaffold(2, verdict="correct", uptake=None) == 2, "无 uptake 保持"
        assert policy.adjust_scaffold(2, verdict="wrong", uptake="absorbed") == 3, "wrong 恒升档"

    async def test_absorbed_correct_lowers_scaffold(self):
        """最后一步 correct+absorbed → 同步降 1 档（fading），converging 可见"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            one_step = [
                {
                    "assertion": "$x=3$",
                    "reason": "直接求解",
                    "scaffold_pos": 2,
                    "max_scaffold_reached": 2,
                }
            ]
            plan = _v2_plan(steps=one_step)
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            judge_json = json.dumps(
                {"verdict": "correct", "misconception": None, "uptake": "absorbed"},
                ensure_ascii=False,
            )
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [judge_json]},
                stream_text="关键一步说得很好。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "x=3"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["phase"] == "converging"
            assert ts.plan["steps"][0]["scaffold_pos"] == 1, "absorbed 答对应同步降 1 档（2→1）"

    async def test_partial_not_absorbed_raises_scaffold(self):
        """partial 且 uptake=not_absorbed → 升 1 档（take-up 不止看对错，还看是否吸收）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            judge_json = json.dumps(
                {
                    "verdict": "partial",
                    "misconception": None,
                    "feedback_hint": "表述不完整",
                    "uptake": "not_absorbed",
                },
                ensure_ascii=False,
            )
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [judge_json]},
                stream_text="说得再具体一点？",
            )
            events = await _run({"question": "我想先移项"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["steps"][0]["scaffold_pos"] == 1, "partial+not_absorbed → 升 1 档"
            assert _meta(events).get("socratic", {}).get("scaffold_level") == 1


class TestHypothesisRotation:
    """G2（A17）：错因假设轮转——反驳切假设、stuck 升档、靶点对齐 top-1"""

    def test_policy_rotate_and_reset(self):
        plan: dict = {"steps": [{"assertion": "a", "reason": "r"}]}
        policy.ensure_state(plan)
        policy.record_hypothesis(plan, 1, "formula", "算反了")
        policy.record_hypothesis(plan, 1, "formula", "算反了")
        policy.record_hypothesis(plan, 1, "concept", "混淆对象")
        assert policy.top_hypothesis(plan, 1)["error_move"] == "算反了"
        nxt = policy.rotate_hypothesis(plan, 1)
        assert nxt["error_move"] == "混淆对象", "反驳后轮转到下一假设"
        assert policy.top_hypothesis(plan, 1)["error_move"] == "混淆对象"
        nxt2 = policy.rotate_hypothesis(plan, 1)
        assert nxt2["error_move"] == "算反了", "全部轮转过一轮 → 解挂重置回 top-1"

    def test_policy_stuck_after_two_unresolved(self):
        plan: dict = {"steps": [{"assertion": "a", "reason": "r"}]}
        policy.ensure_state(plan)
        policy.record_hypothesis(plan, 1, "formula", "算反了")
        policy.mark_probe_unresolved(plan, 1)
        assert policy.hypothesis_stuck(plan, 1) is False
        policy.mark_probe_unresolved(plan, 1)
        assert policy.hypothesis_stuck(plan, 1) is True, "同假设连续 2 轮未排除 → stuck"

    async def test_probe_targets_top_hypothesis_when_probe_missing(self):
        """probe_question 缺失 → 按 top-1 假设的 error_move 构造追问靶点（非泛化 hint），
        且 prompt 注入显式主假设块"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            judge_no_probe = json.dumps(
                {
                    "verdict": "wrong",
                    "misconception": "formula",
                    "feedback_hint": "检查公式使用",
                    "error_move": "把判别式算成了相反数",
                },
                ensure_ascii=False,
            )
            llm = _MsgStreamLLM(
                chat_by_scene={"socratic_judge": [judge_no_probe]},
                stream_text="看看符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            content = llm.stream_messages[-1][0]["content"]
            assert (
                "围绕「把判别式算成了相反数」" in content
            ), "probe 缺失按 top-1 error_move 构造靶点"
            assert "当前主假设" in content, "追问前显式对齐 top-1 假设"

    async def test_challenge_rotates_hypothesis(self):
        """学生反驳（challenge 短路 → clarification）→ 当前假设挂起轮转"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [
                        V2_JUDGE_WRONG,
                        _judge_json("clarification"),
                    ]
                },
                stream_text="我们再看一遍你的推导。",
            )
            ctx = _ctx(db, llm, user, conv)
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "b^2-4ac 取负"}, ctx)
                await _run({"question": "难道不对吗"}, ctx)
            await db.refresh(ts)
            hyps = ts.plan["steps"][0]["hypotheses"]
            assert hyps and hyps[0].get("held") is True, "反驳后 top-1 假设挂起（轮转）"

    async def test_same_hypothesis_two_rounds_raises_scaffold_on_partial(self):
        """同一假设连续 2 轮未排除 → partial 分支升档而非换问法（0→wrong→1→partial stuck→2）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            same_error = json.dumps(
                {
                    "verdict": "wrong",
                    "misconception": "formula",
                    "feedback_hint": "检查公式",
                    "error_move": "把判别式算成了相反数",
                },
                ensure_ascii=False,
            )
            same_error_partial = same_error.replace('"wrong"', '"partial"')
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [same_error, same_error_partial]},
                stream_text="再想想符号。",
            )
            ctx = _ctx(db, llm, user, conv)
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "b^2-4ac 取负"}, ctx)  # wrong：0→1，unresolved=1
                await _run({"question": "还是取负"}, ctx)  # partial：unresolved=2 → stuck 升档
            await db.refresh(ts)
            assert ts.plan["steps"][0]["scaffold_pos"] == 2, "同假设 2 轮未排除 → partial 分支升档"


class TestJudgeHardTimeout:
    """G5：判答 LLM 硬超时（15s）→ 回落 partial，绝不无限等待"""

    async def test_judge_timeout_falls_back_to_partial(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())

            class _SlowJudgeLLM(MockLLM):
                async def chat(self, messages, **kwargs):
                    if kwargs.get("scene") == "socratic_judge":
                        import asyncio as _aio

                        _aio_sleep = _aio.sleep
                        await _aio_sleep(0.3)
                    return await super().chat(messages, **kwargs)

            llm = _SlowJudgeLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "formula", "不会到达")]},
                stream_text="先把这一步的想法说说？",
            )
            with (
                patch(
                    "app.skills.socratic_solver.main._JUDGE_TIMEOUT_S",
                    0.05,
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "x=2 吧"}, _ctx(db, llm, user, conv))
            meta = _meta(events)
            assert meta.get("verdict") == "partial", "判答超时回落 partial"
            assert meta.get("socratic", {}).get("verdict") == "partial"
            assert len(_tokens(events)) > 0, "超时后仍有现状追问文案下发"


class TestBypassExit:
    """G6（A18 摆烂出口）：连续 2 轮 not_absorbed / help≥2 无 correct → 主动 exit_offer"""

    async def test_two_not_absorbed_rounds_offer_exit(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            judge_na = json.dumps(
                {
                    "verdict": "wrong",
                    "misconception": "formula",
                    "feedback_hint": "检查公式",
                    "error_move": "把判别式算成了相反数",
                    "uptake": "not_absorbed",
                },
                ensure_ascii=False,
            )
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [judge_na, judge_na]},
                stream_text="再看一遍符号。",
            )
            ctx = _ctx(db, llm, user, conv)
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                ev1 = await _run({"question": "不知道"}, ctx)  # 第 1 轮 not_absorbed：正常纠偏
                assert _cards(ev1, "socratic_error_analysis"), "第 1 轮仍走正常错因纠偏"
                ev2 = await _run({"question": "还是不会"}, ctx)  # 第 2 轮：bypass → 出口
            await db.refresh(ts)
            assert (
                ts.plan["steps"][0].get("exit_offer") is True
            ), "连续 2 轮 not_absorbed → 主动出口"
            assert "完整做一遍" in _tokens(ev2) or "直接看答案" in _tokens(ev2)
            assert not _cards(ev2, "socratic_error_analysis"), "出口轮不再继续追问纠偏"

    async def test_help_twice_without_correct_offers_exit(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["help_count"] = 1  # 已求助过 1 次（hint 动作/首求助）
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("clarification")]},
                stream_text="不应出现",
            )
            with patch(
                "app.skills.socratic_solver.main.kp_graph_locate_gap",
                new=AsyncMock(
                    return_value=GapResult(kp_code="MATH-TST-V2-001", chain=[], zero_adjacency=True)
                ),
            ):
                events = await _run({"question": "我没思路"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["steps"][0]["help_count"] == 2
            assert ts.plan["steps"][0].get("exit_offer") is True, "求助 ≥2 无 correct → 主动出口"
            assert "完整做一遍" in _tokens(events) or "直接看答案" in _tokens(events)
            assert len(_cards(events, "socratic_detour")) == 0, "零邻接时不绕行，走出口"

    def test_policy_bypass_detected(self):
        plan: dict = {"steps": [{"assertion": "a", "reason": "r"}]}
        policy.ensure_state(plan)
        assert policy.bypass_detected(plan, 1) is False
        st = policy.step_state(plan, 1)
        st["uptakes"] = ["not_absorbed", "absorbed", "not_absorbed"]
        assert policy.bypass_detected(plan, 1) is False, "连续判定看最后 2 条"
        st["uptakes"] = ["absorbed", "not_absorbed", "not_absorbed"]
        assert policy.bypass_detected(plan, 1) is True
        st2_plan: dict = {"steps": [{"assertion": "a", "reason": "r"}]}
        policy.ensure_state(st2_plan)
        st2 = policy.step_state(st2_plan, 1)
        st2["help_count"] = 2
        assert policy.bypass_detected(st2_plan, 1) is True, "help≥2 无 correct"
        st2["correct_count"] = 1
        assert policy.bypass_detected(st2_plan, 1) is False, "答对过则不判 bypass"


class TestDetourHardBoundary:
    """G9（A20）：detour 无死循环——会话总额 ≤2 + blocked 缺口不再绕行"""

    def test_policy_budget_and_blocked(self):
        plan: dict = {
            "steps": [{"assertion": "a", "reason": "r"}],
            "detours": [
                {"kp_code": "A", "status": "skipped"},
                {"kp_code": "B", "status": "failed"},
            ],
        }
        assert policy.detour_budget_left(plan) is False, "已启动 2 次 → 总额闸关闭"
        assert policy.detour_blocked_kps(plan) == set(), "各只失败/跳过 1 次不 blocked"
        plan["detours"].append({"kp_code": "A", "status": "skipped"})
        assert policy.detour_blocked_kps(plan) == {"A"}, "同 kp failed/skipped ≥2 → blocked"

    async def test_session_budget_exhausted_falls_back_to_scaffold(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["detours"] = [
                {
                    "detour_id": "d1",
                    "kp_code": "MATH-TST-V2-PRE",
                    "kp_name": "因式分解",
                    "status": "skipped",
                },
                {
                    "detour_id": "d2",
                    "kp_code": "MATH-TST-V2-PRE2",
                    "kp_name": "另一缺口",
                    "status": "passed",
                },
            ]
            plan["steps"][0]["concept_streak"] = 1
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_CONCEPT]},
                stream_text="我直接换个讲法。",
            )
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=AsyncMock(return_value=_detour_gap()),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "判别式就是根"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert len(ts.plan["detours"]) == 2, "会话总额 ≤2：不再启动新 detour"
            assert ts.plan["phase"] == "guiding"
            assert ts.plan["steps"][0]["scaffold_pos"] >= 3, "降级为强制档 3 兜底"
            assert len(_cards(events, "socratic_detour")) == 0

    async def test_blocked_gap_not_detoured_again(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["detours"] = [
                {
                    "detour_id": "d1",
                    "kp_code": "MATH-TST-V2-PRE",
                    "kp_name": "因式分解",
                    "status": "skipped",
                }
            ]
            plan["detour_blocked"] = ["MATH-TST-V2-PRE"]
            plan["steps"][0]["concept_streak"] = 1
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_CONCEPT]},
                stream_text="我直接换个讲法。",
            )
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=AsyncMock(return_value=_detour_gap()),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "判别式就是根"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert len(ts.plan["detours"]) == 1, "blocked 缺口不再绕行（不重发同一补课卡）"
            assert len(_cards(events, "socratic_detour")) == 0
            assert ts.plan["steps"][0]["scaffold_pos"] >= 3


class TestHypothesisKpDualSignal:
    """G3（§4.4）：judge.hypothesis_kp 行为信号——命中前置链时优先作为绕行目标"""

    async def test_frustration_detour_prefers_hypothesis_kp(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["concept_streak"] = 1
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            # 独立命名空间：_resolve_kp_code 精确名匹配在同名行 >1 时会 MultipleResultsFound
            # （MATH-TST-V2-PRE2 等用例也叫「因式分解」且已 commit 留库）
            await _make_kp(db, "MATH-TST-V2-HYP", "假设信号前置")
            judge_with_kp = json.dumps(
                {
                    "verdict": "wrong",
                    "misconception": "concept",
                    "feedback_hint": "概念混淆",
                    "error_move": "把判别式当成了根",
                    "hypothesis_kp": "假设信号前置",
                },
                ensure_ascii=False,
            )
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [judge_with_kp],
                    "socratic_detour": [
                        '{"worked_example": "示例：十字相乘…", "check_question": "分解 $x^2+7x+12$", '
                        '"check_answer": "$(x+3)(x+4)$"}'
                    ],
                },
                stream_text="不应出现",
            )
            locate_mock = AsyncMock(
                return_value=GapResult(
                    kp_code="MATH-TST-V2-001",
                    chain=["MATH-TST-V2-HYP"],
                    gap_kp="MATH-TST-V2-HYP",
                    gap_name="假设信号前置",
                    gap_mastery=0.2,
                    behavior_signal=True,
                )
            )
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=locate_mock,
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "判别式就是根"}, _ctx(db, llm, user, conv))
            call = locate_mock.call_args_list[0]
            assert (
                call.kwargs.get("prefer_kp") == "MATH-TST-V2-HYP"
            ), "hypothesis_kp 应归一为编码并作为行为信号传入 locate_gap"
            await db.refresh(ts)
            assert ts.plan["detours"][-1]["status"] == "active"
            assert (
                ts.plan["detours"][-1].get("behavior_signal") is True
            ), "行为信号缺口随 detour 落 plan"
            assert _cards(events, "socratic_detour")


class TestOuterFringeLocateGap:
    """G10（§3.5）：outer-fringe 语义——候选限定「直接前置全达标/无前置」而自身未达标"""

    async def _setup_chain(self, db, user):
        """TARGET → B → C（B 依赖 C）：B 掌握 0.1、C 掌握 0.2（都薄弱）
        旧口径取掌握度最低的 B；outer-fringe 应取「无前置且自身未达标」的 C"""
        target = await _make_kp(db, "MATH-OF-TARGET", "目标点")
        kp_b = await _make_kp(db, "MATH-OF-B", "中间前置")
        kp_c = await _make_kp(db, "MATH-OF-C", "根前置")
        db.add(KpPrerequisite(kp_code="MATH-OF-TARGET", prereq_code="MATH-OF-B", status="approved"))
        db.add(KpPrerequisite(kp_code="MATH-OF-B", prereq_code="MATH-OF-C", status="approved"))
        db.add(MasteryRecord(user_id=user.id, kp_id=kp_b.id, mastery=0.1))
        db.add(MasteryRecord(user_id=user.id, kp_id=kp_c.id, mastery=0.2))
        await db.flush()
        return target, kp_b, kp_c

    async def test_prefers_ready_to_learn_node(self):
        from app.services.kp_graph import locate_gap

        async with _db() as db:
            user = await _make_user(db)
            target, kp_b, kp_c = await self._setup_chain(db, user)
            gap = await locate_gap(db, user.id, target.code)
            assert (
                gap.gap_kp == kp_c.code
            ), "outer-fringe：B 的直接前置 C 自身薄弱（补 B 会再断），应选 ready 的 C"
            assert gap.gap_mastery == 0.2

    async def test_behavior_signal_prefers_chain_member(self):
        from app.services.kp_graph import locate_gap

        async with _db() as db:
            user = await _make_user(db)
            target, kp_b, kp_c = await self._setup_chain(db, user)
            gap = await locate_gap(db, user.id, target.code, prefer_kp=kp_b.code)
            assert gap.gap_kp == kp_b.code, "行为信号命中链上节点 → 优先（行为信号 > 静默掌握度）"
            assert gap.behavior_signal is True
            assert gap.gap_mastery == 0.1

    async def test_behavior_signal_ignored_when_not_in_chain(self):
        from app.services.kp_graph import locate_gap

        async with _db() as db:
            user = await _make_user(db)
            target, kp_b, kp_c = await self._setup_chain(db, user)
            outsider = await _make_kp(db, "MATH-OF-OUT", "链外点")
            gap = await locate_gap(db, user.id, target.code, prefer_kp=outsider.code)
            assert gap.behavior_signal is False
            assert gap.gap_kp == kp_c.code, "链外行为信号回落静默掌握度口径（outer-fringe）"

    async def test_no_ready_candidate_falls_back_to_weakest(self):
        """BFS ≤4 截断导致真根不在链内 → 无 ready 候选，退回旧口径（仍可绕行，不空转）"""
        from app.services.kp_graph import locate_gap

        async with _db() as db:
            user = await _make_user(db)
            codes = [f"MATH-OF-D{i}" for i in range(1, 7)]  # TARGET→D1→…→D6（链深 6，BFS≤4 截断）
            kps = [await _make_kp(db, c, f"层{i}") for i, c in enumerate(codes, start=1)]
            for child, parent in zip(codes, codes[1:], strict=False):
                db.add(KpPrerequisite(kp_code=child, prereq_code=parent, status="approved"))
            for kp in kps[1:]:
                db.add(MasteryRecord(user_id=user.id, kp_id=kp.id, mastery=0.1))
            await db.flush()
            gap = await locate_gap(db, user.id, codes[0])
            assert gap.gap_kp == codes[1], "无 ready 候选 → 退回最低掌握度 + BFS 最近（不静默空转）"

    async def test_detour_material_prompt_carries_chain_context(self):
        """G10：补课物料 prompt 注入 chain_detail 衔接块（从已会讲到不会）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["concept_streak"] = 1
            _ts = await _make_tutor_session(db, user, conv, plan=plan)
            # 隔离：清掉同 gap kp 的缓存行（前序用例经 _followup commit 留库会缓存命中）
            from sqlalchemy import delete as _delete

            from app.models.growth import KpResource as _KpRes

            await db.execute(_delete(_KpRes).where(_KpRes.kp_code == "MATH-TST-V2-PRE"))
            await db.flush()
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [V2_JUDGE_CONCEPT],
                    "socratic_detour": [
                        '{"worked_example": "标准示例：十字相乘 $x^2-5x+6$。", '
                        '"check_question": "分解 $x^2+7x+12$", "check_answer": "$(x+3)(x+4)$"}'
                    ],
                },
                stream_text="不应出现",
            )
            gap_with_chain = GapResult(
                kp_code="MATH-TST-V2-001",
                chain=["MATH-TST-V2-PRE"],
                chain_detail=[
                    {
                        "kp_code": "MATH-TST-V2-PRE-K",
                        "kp_name": "提公因式",
                        "mastery": 0.8,
                        "depth": 1,
                    },
                    {
                        "kp_code": "MATH-TST-V2-PRE",
                        "kp_name": "因式分解",
                        "mastery": 0.2,
                        "depth": 2,
                    },
                ],
                gap_kp="MATH-TST-V2-PRE",
                gap_name="因式分解",
                gap_mastery=0.2,
            )
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=AsyncMock(return_value=gap_with_chain),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                await _run({"question": "判别式就是根"}, _ctx(db, llm, user, conv))
            detour_calls = [c for c in llm.chat_calls if c.get("scene") == "socratic_detour"]
            assert detour_calls, "物料生成应被调用"
            user_content = detour_calls[0]["messages"][-1]["content"]
            assert (
                "提公因式" in user_content and "因式分解" in user_content
            ), "chain_detail 注入物料 prompt（从已会的讲到不会的）"


class TestOutputReviewPipeline:
    """G7（A19）：统一输出审查管道——模板腔/复读确定性检查 + 三计数进 meta.socratic"""

    async def test_template_opener_blocked_and_counted(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="好的呀，我们来看看这道题怎么做。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            tokens = _tokens(events)
            assert "好的呀" not in tokens, "模板腔开场不得下发"
            assert "再看看题目里给出的条件" in tokens, "重生成失败走确定性兜底"
            meta = _meta(events).get("socratic") or {}
            assert meta.get("template_blocked") == 1, "模板腔计数进 meta.socratic"

    async def test_same_head_as_last_round_blocked(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["recent_tutor_msgs"] = ["这道题我们先看已知条件。"]
            _ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="这道题你再想想判别式。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "还是不会"}, _ctx(db, llm, user, conv))
            assert "再看看题目里给出的条件" in _tokens(events), "连续两轮同词开头 → 拦截兜底"
            assert (_meta(events).get("socratic") or {}).get("template_blocked") == 1

    async def test_repetition_counted_in_meta(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["recent_tutor_msgs"] = ["看看判别式的符号。"]
            _ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="看看判别式的符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "还是不会"}, _ctx(db, llm, user, conv))
            meta = _meta(events).get("socratic") or {}
            assert meta.get("repetition_blocked") == 1, "复读拦截计数进 meta.socratic"

    async def test_clean_text_passes_without_regen(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["recent_tutor_msgs"] = ["上一句是完全不同的话。"]
            _ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="你把 $b^2-4ac$ 再代一遍，注意负号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "还是不会"}, _ctx(db, llm, user, conv))
            assert "注意负号" in _tokens(events)
            meta = _meta(events).get("socratic") or {}
            assert meta.get("template_blocked") == 0 and meta.get("repetition_blocked") == 0
            assert not llm.scenes("socratic_hint"), "干净文本不触发重生成"


class TestPlacementColdStart:
    """G8（§3.5 冷启动微评估）：无 mastery_records 新用户开场缺口 → placement 而非直接 detour

    kp 用独立命名空间（开前测考点/开前测前置）：_resolve_kp_code 精确名匹配在同名行 >1
    时会 MultipleResultsFound——不复用其它用例的「判别式/因式分解」名。
    """

    def _kc_payload(self, name="开前测考点"):
        return f'{{"question_kp": "{name}", "steps": [{{"step": 1, "kp": "{name}"}}]}}'

    def _material(self):
        return (
            '{"worked_example": "比如 $x^2-5x+6=(x-2)(x-3)$，十字相乘。", '
            '"check_question": "分解 $x^2+7x+12$", "check_answer": "$(x+3)(x+4)$"}'
        )

    async def _make_chain_kps(self, db):
        """get-or-create：首个 placement 用例经 _new_problem 的断流保护 commit 留库，
        后续用例必须可重入（重复执行不撞 kp code / (kp_code, prereq_code) 唯一约束）"""
        kp = await _make_kp(db, "MATH-TST-PLC-001", "开前测考点")
        pre = await _make_kp(db, "MATH-TST-PLC-PRE", "开前测前置")
        existing = (
            await db.execute(
                select(KpPrerequisite).where(
                    KpPrerequisite.kp_code == "MATH-TST-PLC-001",
                    KpPrerequisite.prereq_code == "MATH-TST-PLC-PRE",
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(
                KpPrerequisite(
                    kp_code="MATH-TST-PLC-001",
                    prereq_code="MATH-TST-PLC-PRE",
                    status="approved",
                )
            )
        await db.flush()
        return kp, pre

    async def test_fresh_user_gets_placement_not_detour(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await self._make_chain_kps(db)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_kc_tag": [self._kc_payload()],
                    "socratic_detour": [self._material()],
                },
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=0$ 可分解\n原因：十字相乘\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="不应出现",
            )
            ctx = _ctx(db, llm, user, conv)
            events = await _run({"question": QUESTION}, ctx)
            # V3（CHAIN-DESIGN §3.1/§3.2）：开场=reading 第一幕（零选项，红线 a）；
            # placement 门控挪到 planning 门槛（求解就绪后）——推进两幕后断言
            first_cards = _cards(events, "socratic_interaction")
            # A1 验收口径（CHAIN-DESIGN §13）：开场首卡 form ∈ 读题理解族，零选项卡；
            # 题干过短时第一幕自动降级直发第二幕 restate_check（设计内行为）
            assert first_cards and first_cards[0]["form"] in (
                "annotate",
                "triage",
                "restate_check",
                "selfex",
            ), "开场首卡必须是读题理解交互（红线 a：开场不是选择题）"
            assert not _cards(events, "socratic_step_choice"), "开场不得出现选项卡"
            events2 = await _drive_reading(db, ctx)
            all_events = events + events2
            cards = _cards(all_events, "socratic_detour")
            assert (
                len(cards) == 1 and cards[0].get("kind") == "placement"
            ), "冷启动发 placement 开前测卡"
            assert cards[0]["worked_example"] == "", "开前测不得先给工作示例（防看答案）"
            assert "30 秒" in _tokens(all_events)
            ts = await _latest_tutor_session(db, ctx)
            await db.refresh(ts)
            assert ts.plan["placement"]["status"] == "active"
            assert ts.plan["phase"] == "opening", "placement 属诊断开场（S0），不进 detour 阶段"
            assert not _cards(all_events, "socratic_step_choice"), "placement 期间不发选项卡"
            assert len(ts.plan.get("detours") or []) == 0, "placement 不占 detour 名额"

    async def _make_active_placement_session(self, db, user, conv):
        kp, pre = await self._make_chain_kps(db)
        plan = _v2_plan()
        plan["phase"] = policy.PHASE_OPENING
        plan["steps"][0]["kp_code"] = pre.code
        plan["steps"][0]["kp_name"] = pre.name
        plan["placement"] = {
            "status": "active",
            "kp_code": pre.code,
            "kp_name": pre.name,
            "check_question": "分解 $x^2+7x+12$",
            "check_answer": "$(x+3)(x+4)$",
            "check_answer_hash": "abc",
            "worked_example": "示例：十字相乘 $x^2-5x+6$。",
        }
        ts = await _make_tutor_session(db, user, conv, plan=plan)
        return ts, pre

    async def test_placement_pass_records_neutral_mastery_and_opens(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts, pre = await self._make_active_placement_session(db, user, conv)
            judge_correct = json.dumps(
                {"verdict": "correct", "misconception": None, "uptake": "unclear"},
                ensure_ascii=False,
            )
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [judge_correct]},
                stream_text="你觉得这题考什么？",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "$(x+3)(x+4)$"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["placement"]["status"] == "passed"
            assert ts.plan["phase"] == "opening", "placement 通过回 S0 正常开场"
            # V3（§3.2 第三幕）：placement 通过 → planning 门槛 → T1 发 sequence
            # 思路地图卡（免打字；两步题可排）；不再是固定选项卡（红线 b）
            ix_cards = _cards(events, "socratic_interaction")
            assert ix_cards, "通过后下发 planning 交互卡"
            assert ix_cards[0]["form"] in ("sequence", "route_commit", "cloze", "assemble")
            mr = await db.get(MasteryRecord, (user.id, pre.id))
            assert mr is not None, "placement 通过以 weight=0.3 记中性后验"
            assert abs(float(mr.mastery) - 0.53) < 1e-9, "0.5 + 0.2×0.3 = 0.53"

    async def test_placement_fail_converts_to_detour_with_stored_material(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts, pre = await self._make_active_placement_session(db, user, conv)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "formula", "分解错了")]},
                stream_text="不应出现",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "不知道"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["placement"]["status"] == "skipped"
            assert ts.plan["phase"] == "detour"
            detours = ts.plan["detours"]
            assert len(detours) == 1 and detours[0]["origin"] == "placement_failed"
            assert detours[0]["kp_code"] == pre.code, "placement 答错 → 同缺口转正式补课"
            card = _cards(events, "socratic_detour")[0]
            assert card["worked_example"], "转补课时下发留存的工件示例（零二次生成）"
            assert "补上" in _tokens(events)

    async def test_placement_skip_starts_detour(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts, pre = await self._make_active_placement_session(db, user, conv)
            llm = MockLLM(stream_text="不应出现")
            await _run(
                {"question": "不测了", "tutor_action": "detour_skip"}, _ctx(db, llm, user, conv)
            )
            await db.refresh(ts)
            assert ts.plan["placement"]["status"] == "skipped"
            assert ts.plan["phase"] == "detour"
            assert ts.plan["detours"][-1]["origin"] == "placement_skip", "跳过微评估 → 进 detour"

    async def test_placement_resume_opens_directly(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts, pre = await self._make_active_placement_session(db, user, conv)
            llm = MockLLM(stream_text="你觉得这题考什么？")
            events = await _run(
                {"question": "直接做题", "tutor_action": "resume"}, _ctx(db, llm, user, conv)
            )
            await db.refresh(ts)
            assert ts.plan["placement"]["status"] == "skipped"
            assert ts.plan["phase"] == "opening", "回原题 → 不补课直接开场（学生主权）"
            assert len(ts.plan.get("detours") or []) == 0
            # V3：resume → planning 门槛 → sequence 思路地图卡（choose_form 决定）
            ix_cards = _cards(events, "socratic_interaction")
            assert ix_cards and ix_cards[0]["form"] in (
                "sequence",
                "route_commit",
                "cloze",
                "assemble",
            )

    async def test_first_real_attempt_moves_opening_to_guiding(self):
        """§3.2 状态机补漏：S0 第一次真实作答被判定 → phase 进入 guiding"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["phase"] = policy.PHASE_OPENING
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "formula", "检查公式")]},
                stream_text="看看判别式的符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["phase"] == "guiding", "opening 首答判定后必须进入 guiding"

    async def test_placement_attempt_isolated_from_step_budget(self):
        """placement 作答隔离：原步轮次预算/step_stats/recent_attempts 不动（分流规格同款）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["phase"] = policy.PHASE_OPENING
            plan["round_budget"] = {"step_no": 1, "used": 2, "limit": 8}
            plan["steps"][0]["kp_code"] = "MATH-TST-PLC-PRE"
            plan["steps"][0]["kp_name"] = "因式分解"
            plan["placement"] = {
                "status": "active",
                "kp_code": "MATH-TST-PLC-PRE",
                "kp_name": "因式分解",
                "check_question": "分解 $x^2+7x+12$",
                "check_answer": "$(x+3)(x+4)$",
                "check_answer_hash": "abc",
                "worked_example": "示例。",
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            judge_correct = json.dumps(
                {"verdict": "correct", "misconception": None}, ensure_ascii=False
            )
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [judge_correct]},
                stream_text="你觉得这题考什么？",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "$(x+3)(x+4)$"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["round_budget"]["used"] == 2, "placement 作答不计原步轮次预算"
            assert not (ts.plan.get("step_stats") or {})
            assert not (ts.plan.get("recent_attempts") or [])

    async def test_misconception_and_error_move_reach_envelope(self):
        """评审5：meta.socratic 的 misconception / error_move 来自 judge（此前恒 None）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="看看判别式的符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            socr = _meta(events).get("socratic") or {}
            assert socr.get("misconception") == "formula"
            assert socr.get("error_move") == "把判别式算成了相反数"


class TestErrorAnalysisDispatch:
    async def test_backfill_dispatched_after_commit(self):
        """评审6：错因回填在主事务 commit 之后调度（此前 commit 前同步 await，
        独立 session read committed 读不到未提交行 → 静默失效）"""
        import asyncio as _asyncio

        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _make_kp(db)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            # judge 无 misconception（error_type 未传 → 需要回填）
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", None, "看看符号")]},
                stream_text="看看移项时的符号。",
            )
            dispatched = AsyncMock(return_value=None)
            ctx = _ctx(db, llm, user, conv)
            with (
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
                patch(
                    "app.gateway.student_router._async_error_analysis",
                    new=dispatched,
                ),
            ):
                events = await _run({"question": "x=2 吧", "client_msg_id": "cm-disp-1"}, ctx)
                meta = _meta(events)
                assert not meta.get("pending_error_analysis"), "commit 后清空待回填列表"
                await _asyncio.sleep(0.05)  # 让 create_task 的回填任务实际运行

            assert dispatched.await_count == 1, "commit 后应调度恰好一次错因回填"
            assert dispatched.await_args.args[0]
            # 回填依赖的行已随主事务提交，独立 session 可见
            errs = (
                (await db.execute(select(ErrorRecord).where(ErrorRecord.user_id == user.id)))
                .scalars()
                .all()
            )
            assert (
                len(errs) == 1 and errs[0].error_type is None
            ), "judge 未给 misconception → 落库为空、由回填任务补"


# ========== 9. 收尾补强：regenerate 学情守卫 / detour 退层重试 / 迁移契约 ==========


class TestRegenerateNoLearningWrites:
    async def test_regenerate_does_not_double_write_learning(self):
        """regenerate（_record=False）不得重复写学情三表（快照语义：不得重复计数）——
        mastery_records 不加 practice_count、error_records 不加 wrong_count、
        learning_events(socratic_step) 不新增行；hint_counts 等内存状态由快照恢复"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _make_kp(db)
            ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            judge_payload = [V2_JUDGE_WRONG, V2_JUDGE_WRONG]
            llm = _MsgStreamLLM(
                chat_by_scene={"socratic_judge": judge_payload},
                stream_text="看看判别式的符号。",
            )
            ctx = _ctx(db, llm, user, conv)

            async def _counts():
                mrs = (
                    (
                        await db.execute(
                            select(MasteryRecord).where(MasteryRecord.user_id == user.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                les = (
                    (
                        await db.execute(
                            select(LearningEvent).where(
                                LearningEvent.user_id == user.id,
                                LearningEvent.event_type == "socratic_step",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                return mrs, les

            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                ev1 = await _run({"question": "b^2-4ac 取负", "client_msg_id": "cm-r1"}, ctx)
                assert _cards(ev1, "socratic_error_analysis"), "首次判错应有错因卡"
                mrs1, les1 = await _counts()
                assert len(mrs1) == 1 and mrs1[0].practice_count == 1, "首次判错写掌握度"
                assert len(les1) == 1, "首次判错写一条学情事件"

                # regenerate：同一会话同一输入重放（_regenerate=True → _record=False）
                ev2 = await _run(
                    {
                        "question": "b^2-4ac 取负",
                        "tutor_session_id": str(ts.id),
                        "_regenerate": True,
                        "client_msg_id": "cm-r1",
                    },
                    ctx,
                )
                mrs2, les2 = await _counts()
                assert len(mrs2) == 1 and mrs2[0].practice_count == 1, "regenerate 不得重复写掌握度"
                assert len(les2) == 1, "regenerate 不得新增学情事件行"
                assert len(_cards(ev2, "socratic_error_analysis")) == 1, "regenerate 仍应产出错因卡"

                # 错题本同样不重复累计（_upsert_error_record 的 wrong_count 由快照外写库守卫挡住）
                from app.models.coursework import ErrorRecord

                errs = (
                    (await db.execute(select(ErrorRecord).where(ErrorRecord.user_id == user.id)))
                    .scalars()
                    .all()
                )
                assert len(errs) <= 1 and (
                    not errs or errs[0].wrong_count == 1
                ), "regenerate 不得重复累计错题 wrong_count"
                await db.refresh(ts)
                assert ts.hint_counts.get("point") == 1, "快照恢复：提示计数不被 regenerate 推进"


class TestDetourRetryPath:
    async def test_check_fail_first_rotates_form_same_detour(self):
        """V4（T15 换形式再讲）：检验首败（check_rounds=1，attempt_no=1）→ 同一
        detour 内换检验形式重发 teach 卡（FEEDBACK_CYCLE），**不再沿链退层**（V4
        五段状态机：probe→teach→check→transfer→bridge 合计占一次 G9 名额）；
        phase 保持 detour、原步进度冻结、不重复 locate_gap"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _plan_with_active_detour()
            plan["detours"][0]["rounds"] = 0
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(stream_text="不应出现")
            locate_mock = AsyncMock()  # V4：检验首败不退层 → locate_gap 不应被调用
            with (
                patch(
                    "app.skills.socratic_solver.main.kp_graph_locate_gap",
                    new=locate_mock,
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "不知道"}, _ctx(db, llm, user, conv))
            locate_mock.assert_not_called(), "V4 T15：同 kp 换形式再讲，不退层不换 kp"

            await db.refresh(ts)
            detours = ts.plan["detours"]
            assert (
                len(detours) == 1 and detours[0]["status"] == "active"
            ), "V4：检验首败不结束旧绕行（同一 detour 内循环）"
            assert detours[0]["check_rounds"] == 1, "检验失败轮次计数"
            assert ts.plan["phase"] == "detour"
            assert ts.current_step == 1, "原题进度始终冻结"
            # T15：teach 卡重发（worked_example + 结构化 check_interaction）
            detour_cards = _cards(events, "socratic_detour")
            assert detour_cards, "重发 teach 卡"
            assert (
                detour_cards[0].get("check_interaction", {}).get("interaction_id")
            ), "V4：检验交互必须注册 interaction_id（结构化判定）"
            assert detour_cards[0].get("check_form") in (
                "binary",
                "cloze",
                "numline",
                "assemble",
            ), "检验形式一律结构化（free_text 已废除）"
            # 退层重试不得动原步脚手架（不升原步档位）
            assert ts.plan["steps"][0]["scaffold_pos"] == 0

    async def test_check_fail_to_bottom_falls_back_to_scaffold3(self):
        """rounds≥2 或链底 → detour=failed → 回原步强制档 3（工作示例）+ phase 回 guiding"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _plan_with_active_detour()
            plan["detours"][0]["attempt_no"] = 2  # 已退层重试过一轮（到链底）
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(stream_text="不应出现")
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "还是不会"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["detours"][0]["status"] == "failed"
            assert ts.plan["phase"] == "guiding"
            assert ts.plan["steps"][0]["scaffold_pos"] == 3, "链底失败 → 强制工作示例档"
            results = _cards(events, "socratic_detour_result")
            assert results and results[0]["status"] == "failed"


class TestMigrationContract:
    """sgv2 迁移契约：revision 链、模型映射与迁移列一致（DESIGN §7.2）"""

    def test_revision_chain(self):
        import re
        from pathlib import Path

        path = Path(__file__).parent.parent / "alembic" / "versions" / "sgv2_kp_graph_extension.py"
        src = path.read_text(encoding="utf-8")
        assert re.search(r'^revision = "sgv2_kp_graph_extension"$', src, re.M)
        assert re.search(
            r'^down_revision = "tel_001_two_end_link"$', src, re.M
        ), "sgv2 必须接在既有唯一 head tel_001 之后（保持单线性链）"
        assert "def upgrade" in src and "def downgrade" in src, "迁移必须可逆"
        assert "sa.inspect(bind)" in src, "幂等探测（create_all 库已带列时 noop）"

    def test_model_columns_match_migration_scope(self):
        from app.models.growth import KpPrerequisite, KpResource

        pre_cols = {c.name for c in KpPrerequisite.__table__.columns}
        assert {"source", "confidence", "evidence", "status"} <= pre_cols
        res_cols = {c.name for c in KpResource.__table__.columns}
        assert {
            "id",
            "kp_code",
            "kind",
            "payload",
            "source",
            "status",
            "use_count",
            "created_at",
            "updated_at",
        } <= res_cols
        uq = {u.name for u in KpResource.__table__.constraints if u.name}
        assert "uq_kp_resource_kp_kind" in uq

    def test_live_tables_carry_v2_columns(self):
        """测试库（create_all 建表）与新模型一致：存量表带 sgv2 新列（A15 查询前提）"""
        from sqlalchemy import text

        from app.models.database import async_session_factory

        async def _check():
            async with async_session_factory() as db:
                cols = {
                    r[0]
                    for r in (
                        await db.execute(
                            text(
                                "SELECT column_name FROM information_schema.columns "
                                "WHERE table_name='kp_prerequisites'"
                            )
                        )
                    ).all()
                }
                assert {"source", "confidence", "evidence", "status"} <= cols
                tables = {
                    r[0]
                    for r in (
                        await db.execute(
                            text(
                                "SELECT table_name FROM information_schema.tables "
                                "WHERE table_name='kp_resource'"
                            )
                        )
                    ).all()
                }
                assert "kp_resource" in tables

        import asyncio

        asyncio.run(_check())


# ========== 11. sgv2 第四批：画像缓存失效 / 一跳传播 / butler 接线 / 会话观测 ==========


class TestProfileInvalidateAndPrereqCredit:
    """G4a（§5.2 画像缓存失效）+ G11（§5.1 一跳掌握度传播）"""

    async def _setup_chain(self, db, user):
        """TARGET ←(approved)─ PRE(0.3) / PRE2(0.5) / GHOST(悬空无边表 kp)。
        get-or-create：同类首个用例经 _followup commit 留库，边必须可重入（uq_kp_prereq）"""
        target = await _make_kp(db, "MATH-PC-T", "传播目标")
        pre = await _make_kp(db, "MATH-PC-PRE", "传播前置")
        pre2 = await _make_kp(db, "MATH-PC-PRE2", "已达标前置")
        existing = {
            (r[0], r[1])
            for r in (
                await db.execute(
                    select(KpPrerequisite.kp_code, KpPrerequisite.prereq_code).where(
                        KpPrerequisite.kp_code == "MATH-PC-T"
                    )
                )
            ).all()
        }
        for pre_code in ("MATH-PC-PRE", "MATH-PC-PRE2", "MATH-PC-GHOST"):
            if ("MATH-PC-T", pre_code) not in existing:
                db.add(KpPrerequisite(kp_code="MATH-PC-T", prereq_code=pre_code, status="approved"))
        for kp, mastery in ((pre, 0.3), (pre2, 0.5)):
            if await db.get(MasteryRecord, (user.id, kp.id)) is None:
                db.add(MasteryRecord(user_id=user.id, kp_id=kp.id, mastery=mastery))
        await db.flush()
        return target, pre, pre2

    def _plan_with(self, kp_code: str):
        plan = _v2_plan()
        plan["steps"][0]["kp_code"] = kp_code
        return plan

    async def test_wrong_no_credit_then_correct_propagates_one_hop(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            target, pre, pre2 = await self._setup_chain(db, user)
            ts = await _make_tutor_session(db, user, conv, plan=self._plan_with(target.code))
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [
                        _judge_json("wrong", "formula", "算错"),
                        _judge_json("correct"),
                    ]
                },
                stream_text="看看符号。",
            )
            ctx = _ctx(db, llm, user, conv)
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "b^2-4ac 取负", "client_msg_id": "cm-pc-1"}, ctx)
                await db.refresh(ts)
                mr_pre = await db.get(MasteryRecord, (user.id, pre.id))
                assert abs(float(mr_pre.mastery) - 0.3) < 1e-9, "wrong 不惩罚前置（一跳只奖不罚）"

                await _run({"question": "(x-3)(x+1)=0", "client_msg_id": "cm-pc-2"}, ctx)
            await db.refresh(ts)
            mr_pre = await db.get(MasteryRecord, (user.id, pre.id))
            assert abs(float(mr_pre.mastery) - 0.34) < 1e-9, "correct → 薄弱直接前置 +0.04 credit"
            mr_pre2 = await db.get(MasteryRecord, (user.id, pre2.id))
            assert abs(float(mr_pre2.mastery) - 0.5) < 1e-9, "≥0.4 的前置不加 credit"

    async def test_prereq_credit_skips_unlearned_and_dangling(self):
        """无记录（未学）不臆造记录（G8 同语义）；悬空边（无 kp 行）跳过"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            target, pre, pre2 = await self._setup_chain(db, user)
            # 删掉 PRE 的掌握记录 → 未学
            mr = await db.get(MasteryRecord, (user.id, pre.id))
            await db.delete(mr)
            await db.flush()
            ts = await _make_tutor_session(db, user, conv, plan=self._plan_with(target.code))
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("correct")]},
                stream_text="很好。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                await _run({"question": "(x-3)(x+1)=0"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert await db.get(MasteryRecord, (user.id, pre.id)) is None, "未学前置不臆造记录"

    async def test_detour_pass_does_not_double_propagate(self):
        """detour 通过（correct_override 路径）→ gap_kp 直写 weight=0.3，不再一跳传播"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _plan_with_active_detour()
            plan["detours"][0]["rounds"] = 1
            plan["detours"][0]["attempt_no"] = 2  # 链底：passed 前终态走 record_step_outcome
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            pre_kp = await _make_kp(db, "MATH-TST-V2-PRE", "因式分解")
            db.add(MasteryRecord(user_id=user.id, kp_id=pre_kp.id, mastery=0.3))
            await db.flush()
            llm = MockLLM(stream_text="不应出现")
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=True),
            ):
                await _run({"question": "$(x-2)(x-6)$"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            mr = await db.get(MasteryRecord, (user.id, pre_kp.id))
            # _update_mastery BKT-lite：p += weight×gain×(1-p) = 0.3 + 0.3×0.2×0.7 = 0.342；
            # 只写这一次——若再叠加一跳 credit 会是 0.382
            assert (
                abs(float(mr.mastery) - 0.342) < 1e-9
            ), "detour 通过按 weight=0.3 直写 gap_kp，不再叠加 +0.04 credit"

    async def test_profile_cache_invalidated_on_learning_write(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _make_kp(db)
            _ts = await _make_tutor_session(db, user, conv, plan=_v2_plan())
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V2_JUDGE_WRONG]},
                stream_text="看看符号。",
            )
            svc = MagicMock()
            svc.invalidate = AsyncMock(return_value=None)
            with (
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
                patch(
                    "app.services.learning_profile.get_learning_profile_service",
                    return_value=svc,
                ),
            ):
                await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            svc.invalidate.assert_awaited_once_with(str(user.id))  # G4a：学情写入后失效画像缓存


class TestButlerWiring:
    """G4b（§5.2/§6.4）：orchestrator 补 socratic_completed 映射 + query_kp_deps 委托 kp_graph"""

    async def test_socratic_completed_triggers_profile_refresh(self):
        from app.butler.orchestrator import ButlerOrchestrator

        async with _db() as db:
            user = await _make_user(db)
            refreshed = AsyncMock(return_value=None)
            with patch("app.butler.state.refresh_profile_from_mastery", new=refreshed):
                orch = ButlerOrchestrator()
                for event_type in ("socratic_completed", "socratic_step"):
                    await orch.dispatch(
                        db,
                        LearningEvent(
                            user_id=user.id,
                            event_type=event_type,
                            source_type="chat",
                            source_id="sim",
                            payload={},
                            idempotency_key=f"sim-{event_type}",
                        ),
                    )
            assert (
                refreshed.await_count == 1
            ), "socratic_completed 触发画像刷新；socratic_step 高频不触发"

    async def test_query_kp_deps_approved_only_with_mastery_cross(self):
        from app.butler.tools import query_kp_deps

        async with _db() as db:
            user = await _make_user(db)
            await _make_kp(db, "MATH-QD-A", "查询点")
            kp_b = await _make_kp(db, "MATH-QD-B", "已审批前置")
            await _make_kp(db, "MATH-QD-C", "草稿前置")
            db.add(KpPrerequisite(kp_code="MATH-QD-A", prereq_code="MATH-QD-B", status="approved"))
            db.add(KpPrerequisite(kp_code="MATH-QD-A", prereq_code="MATH-QD-C", status="draft"))
            db.add(MasteryRecord(user_id=user.id, kp_id=kp_b.id, mastery=0.2))
            await db.flush()
            out = await query_kp_deps(db, "MATH-QD-A")
            assert out["prereqs"] == ["MATH-QD-B"], "draft 边不参与（与引导回溯同口径）"
            assert out["kp_name"] == "查询点"
            assert out["deps"][0]["mastery"] is None, "无 user_id → 不交叉掌握度"
            out2 = await query_kp_deps(db, "MATH-QD-A", user.id)
            assert out2["deps"][0]["kp_code"] == "MATH-QD-B"
            assert abs(out2["deps"][0]["mastery"] - 0.2) < 1e-9, "带 user_id → 掌握度交叉"

    async def test_query_kp_deps_registry_output_model_accepts_deps(self):
        """registry 输出模型扩 deps 可选字段后，旧形状（无 deps）仍可校验（向后兼容）"""
        from app.butler.registry import build_m2_registry

        reg = build_m2_registry()
        validated = reg.validate_output(
            "knowledge.prerequisites.read",
            {"kp_code": "MATH-1", "kp_name": "函数", "prereqs": ["MATH-0"]},
        )
        assert validated["prereqs"] == ["MATH-0"] and validated["deps"] == []

    async def test_query_kp_deps_unknown_kp_degrades(self):
        """kp 不存在 → kp_name 回落 code、prereqs/deps 空（诚实空态，不臆造）"""
        from app.butler.tools import query_kp_deps

        async with _db() as db:
            out = await query_kp_deps(db, "MATH-QD-NOPE")
            assert out["kp_code"] == "MATH-QD-NOPE"
            assert out["kp_name"] == "MATH-QD-NOPE"
            assert out["prereqs"] == [] and out["deps"] == []


class TestSessionMetricsObservability:
    """G13（§10.3 步骤 12）：会话级教学观测进 socratic_completed payload 与结构化日志"""

    async def test_metrics_reach_sediment_event_single_write(self):
        """T05 P1-6：按 source_id 统计全部 socratic_completed 行（不按幂等键过滤）——
        旧「键控行 + 无键短事件行」双写在该断言下必须失败。"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["detours"] = [
                {"kp_code": "P1", "kp_name": "缺口甲", "status": "passed", "rounds": 1},
                {"kp_code": "P2", "kp_name": "缺口乙", "status": "failed", "rounds": 2},
                {"kp_code": "P3", "kp_name": "缺口丙", "status": "skipped", "rounds": 0},
            ]
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [
                        _judge_json("correct"),
                        _judge_json("correct"),
                    ]
                },
                stream_text="继续想想？",
            )
            ctx = _ctx(db, llm, user, conv)
            with patch(
                "app.skills.socratic_solver.main.check_equivalence",
                new=AsyncMock(return_value={"verdict": "pending_review", "method": "parse_error"}),
            ):
                await _run({"question": "分解为 (x-3)(x+1)=0"}, ctx)  # 答对第 1 步
                await _run({"question": "x=3 或 x=-1"}, ctx)  # 答对最后一步 → converging
                await _run({"question": "关键是先分解"}, ctx)  # wrapped
            le_rows = (
                (
                    await db.execute(
                        select(LearningEvent).where(
                            LearningEvent.user_id == user.id,
                            LearningEvent.event_type == "socratic_completed",
                            # P1-6：不按 idempotency_key 过滤——一次会话只允许一条
                            # socratic_completed（旧双写 bug 的「键控行+无键行」会在此暴露）
                            LearningEvent.source_id == str(ts.id),
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(le_rows) == 1, "一次会话只写一条 socratic_completed（按 source_id 总数=1）"
            metrics = le_rows[0].payload["metrics"]
            assert set(metrics) >= {
                "scaffold_distribution",
                "rounds_used",
                "rounds_limit",
                "detour_total",
                "detour_passed",
                "detour_pass_rate",
            }
            assert metrics["detour_total"] == 3 and metrics["detour_passed"] == 1
            assert (
                abs(metrics["detour_pass_rate"] - 0.5) < 1e-9
            ), "回归率=passed/(passed+failed)，skipped 是学生主动放弃不计入分母"
            assert metrics["scaffold_distribution"], "档位分布非空"
            assert ts.plan["detour_blocked"] == [], "终态刷新不误伤 passed"

    def test_session_metrics_unit(self):
        plan = {
            "steps": [
                {"assertion": "a", "reason": "r", "max_scaffold_reached": 0},
                {"assertion": "b", "reason": "r", "max_scaffold_reached": 3},
            ],
            "round_budget": {"step_no": 2, "used": 3, "limit": 8},
            "rounds_total": 11,  # 会话累计（round_budget.used 随步重置，不能当会话口径）
            "detours": [
                {"kp_code": "A", "status": "passed"},
                {"kp_code": "B", "status": "failed"},
                {"kp_code": "C", "status": "skipped"},
            ],
        }
        ex = SocraticSolverExecutor()
        m = ex._session_metrics(plan)
        assert m["scaffold_distribution"] == {"0": 1, "3": 1}
        assert m["rounds_used"] == 11 and m["rounds_limit"] == 8
        assert m["detour_total"] == 3 and m["detour_passed"] == 1
        assert abs(m["detour_pass_rate"] - 0.5) < 1e-9

    def test_bump_round_accumulates_session_total(self):
        """rounds_total 跨步累计（round_budget 随步重置；G13 会话口径）"""
        plan: dict = {"steps": [{"assertion": "a", "reason": "r"}]}
        policy.ensure_state(plan)
        for _ in range(3):
            policy.bump_round(plan, 1)
        policy.bump_round(plan, 2)
        assert plan["round_budget"]["used"] == 1, "换步重置"
        assert plan["rounds_total"] == 4, "会话累计不随步重置"

    def test_session_metrics_legacy_plan_falls_back(self):
        """旧会话（无 rounds_total 键）→ rounds_used 回落 round_budget.used（保守不臆测）"""
        plan = {
            "steps": [{"assertion": "a", "reason": "r"}],
            "round_budget": {"step_no": 1, "used": 5, "limit": 8},
        }
        ex = SocraticSolverExecutor()
        m = ex._session_metrics(plan)
        assert m["rounds_used"] == 5, "旧会话回落当前步 used"
        assert m["detour_pass_rate"] is None and m["detour_total"] == 0


# ========== 12. 评审第 1 轮修复回归：detour 学情守卫 / 求助强信号分级 ==========


class TestRegenerateDetourPassGuard:
    """评审1（DESIGN §7 regenerate 快照语义）：detour 检验通过分支的学情写必须有
    _record 守卫——断流场景（detour 启动已提交、通过轮未及 commit）下重放补课
    通过消息会以 active detour 进入 _on_detour_attempt(_record=False)，rg_ 前缀
    新 client_msg_id 使幂等键不去重、_update_mastery 先于事件写且不在 plan 内
    不受快照恢复 → 重复写掌握度与 LearningEvent。"""

    async def test_regenerate_detour_pass_writes_no_learning(self):
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            ts = await _make_tutor_session(db, user, conv, plan=_plan_with_active_detour())
            await _make_kp(db, "MATH-TST-V2-PRE", "因式分解")
            llm = MockLLM(stream_text="不应出现")
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=True),
            ):
                events = await _run(
                    {
                        "question": "$(x-2)(x-6)$",
                        "tutor_session_id": str(ts.id),
                        "_regenerate": True,
                        "client_msg_id": "rg_fresh_id",
                    },
                    _ctx(db, llm, user, conv),
                )
            # 学情零写入（regenerate 快照语义）
            mr = (
                (await db.execute(select(MasteryRecord).where(MasteryRecord.user_id == user.id)))
                .scalars()
                .all()
            )
            assert mr == [], "regenerate 重放补课通过不得写掌握度"
            les = (
                (
                    await db.execute(
                        select(LearningEvent).where(
                            LearningEvent.user_id == user.id,
                            LearningEvent.event_type == "socratic_step",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert les == [], "regenerate 重放补课通过不得写 LearningEvent"
            # 桥接语与结果卡仍重放（regenerate 应产出对等回复）
            assert "回到原题第 1 步" in _tokens(events)
            assert _cards(events, "socratic_detour_result")
            # 快照恢复：内存中 passed 的终态不得持久化
            await db.refresh(ts)
            assert ts.plan["detours"][0]["status"] == "active", "快照恢复 active detour"
            assert ts.plan["phase"] == "detour"


class TestExplicitHelpStrongSignal:
    """评审2（DESIGN §3.5 触发器 3 / §8.1）：显式求助是**确定性**强信号——
    不设档位门槛，也不受 judge verdict 分类门控（LLM 把「我没思路」误判成
    wrong/off_topic 时门控必须照样触发）；弱信号维持分类 + 档位双门槛。"""

    def test_help_signal_kind_strong_weak_none(self):
        assert policy.help_signal_kind("我没思路") == "strong"
        assert policy.help_signal_kind("这题无从下手") == "strong"
        assert policy.help_signal_kind("太难了吧") == "weak"
        assert policy.help_signal_kind("你好") is None
        assert policy.help_signal_kind("") is None

    async def test_strong_help_with_wrong_verdict_triggers_gate(self):
        """judge 判 wrong：强信号仍进 gap 门控（此前 verdict 门控直接吞掉强信号）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["scaffold_pos"] = 0  # 低于弱信号门槛——强信号不受限
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [_judge_json("wrong", "concept", "不会做")],
                    "socratic_detour": [
                        '{"worked_example": "示例…", "check_question": "分解 $x^2+7x+12$", '
                        '"check_answer": "$(x+3)(x+4)$"}'
                    ],
                },
                stream_text="不应出现",
            )
            with patch(
                "app.skills.socratic_solver.main.kp_graph_locate_gap",
                new=AsyncMock(return_value=_detour_gap()),
            ):
                events = await _run({"question": "我没思路"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["phase"] == "detour", "强信号 + wrong 分类必须进补课诊断"
            assert (ts.plan.get("detours") or [{}])[-1]["status"] == "active"
            assert len(_cards(events, "socratic_detour")) == 1
            assert ts.plan["steps"][0]["help_count"] == 1, "求助计数（bypass 判据）"

    async def test_strong_help_with_off_topic_verdict_triggers_gate(self):
        """judge 误判 off_topic：强信号照样触发（此前掉进跑题拉回分支）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["scaffold_pos"] = 0
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [_judge_json("off_topic")],
                    "socratic_detour": [
                        '{"worked_example": "示例…", "check_question": "分解 $x^2+7x+12$", '
                        '"check_answer": "$(x+3)(x+4)$"}'
                    ],
                },
                stream_text="不应出现",
            )
            with patch(
                "app.skills.socratic_solver.main.kp_graph_locate_gap",
                new=AsyncMock(return_value=_detour_gap()),
            ):
                events = await _run(
                    {"question": "没思路，不知道从哪下手"}, _ctx(db, llm, user, conv)
                )
            await db.refresh(ts)
            assert ts.plan["phase"] == "detour", "强信号 + off_topic 误判必须进补课诊断"
            assert len(_cards(events, "socratic_detour")) == 1
            # off_topic 不计轮次/不作答记录（既有语义不变）
            assert policy.rounds_used(ts.plan, 1) == 0
            assert not (ts.plan.get("recent_attempts") or [])

    async def test_weak_help_with_wrong_verdict_does_not_trigger(self):
        """弱信号（自发负向情绪）边界锁定：wrong 分类 + 低档位 → 不绕行（双门槛维持）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan["steps"][0]["scaffold_pos"] = 0
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "concept", "太难")]},
                stream_text="咱们换个角度看。",
            )
            with patch(
                "app.skills.socratic_solver.main.kp_graph_locate_gap",
                new=AsyncMock(return_value=_detour_gap()),
            ):
                events = await _run({"question": "太难了吧"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["phase"] == "guiding", "弱信号 wrong 分类不绕行"
            assert len(_cards(events, "socratic_detour")) == 0
            assert ts.plan["steps"][0]["help_count"] in (0, None), "弱信号未过门槛不计求助"


# ========== 9. V3（CHAIN-DESIGN）：reading 流 / 遥测五字段 / 旧会话门禁兼容 ==========


class TestSgv3ReadingFlow:
    async def test_reading_acts_to_planning_state_machine(self):
        """reading 三幕状态机：第一幕 → 第二幕挑错 → planning 门槛（无选项卡，红线 a/b）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=(x-3)(x+1)=0$\n原因：十字相乘\n"
                        "[[STEP]]\n断言：$x=3$ 或 $x=-1$\n原因：零乘积性质\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="好。",
            )
            ctx = _ctx(db, llm, user, conv)
            events = await _run({"question": QUESTION}, ctx)
            assert not _cards(events, "socratic_step_choice"), "开场零选项（红线 a）"
            events2 = await _drive_reading(db, ctx)
            all_cards = _cards(events + events2, "socratic_interaction")
            forms = [c.get("form") for c in all_cards]
            assert any(
                f in ("annotate", "triage", "restate_check") for f in forms
            ), f"读题理解形式必须出现，实际 {forms}"
            ts = await _latest_tutor_session(db, ctx)
            await db.refresh(ts)
            plan = ts.plan or {}
            assert policy.get_stage(plan) in ("planning", "") or policy.reading_passed(plan)
            assert not _cards(events + events2, "socratic_step_choice"), "全程零选项卡（红线 b）"

    async def test_reading_miss_no_penalty(self):
        """第一幕 miss → 取消掺错重来（不惩罚）；读题阶段零 socratic_step 学情事件"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=(x-3)(x+1)=0$\n原因：十字相乘\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="再读一遍。",
            )
            ctx = _ctx(db, llm, user, conv)
            await _run({"question": QUESTION}, ctx)
            ts = await _latest_tutor_session(db, ctx)
            plan = ts.plan or {}
            inter = plan.get("interactions") or {}
            assert inter, "开场应有登记的读题交互"
            iid = list(inter.keys())[-1]
            entry = inter[iid]
            spec = entry.get("spec") or {}
            if entry["form"] == "annotate":
                bad_payload = {"selected_tokens": [[999, 1020]]}
            elif entry["form"] == "triage":
                bad_payload = {"assignment": {c["id"]: "无关" for c in spec.get("cards", [])}}
            else:
                bad_payload = {"all_correct": True}
            ex = SocraticSolverExecutor()
            async for _ev in ex.run(
                {
                    "question": "[作答] 全错",
                    "tutor_action": "interact",
                    "tutor_session_id": str(ts.id),
                    "tutor_interaction": {
                        "interaction_id": iid,
                        "form": entry["form"],
                        "payload": bad_payload,
                    },
                },
                ctx,
            ):
                pass
            await ex.drain_background_solves()
            await db.refresh(ts)
            reading = (ts.plan or {}).get("reading") or {}
            if entry["form"] in ("annotate", "triage"):
                assert reading.get("no_flaw") is True, "miss → 取消掺错"
            le = (
                (
                    await db.execute(
                        select(LearningEvent).where(
                            LearningEvent.user_id == user.id,
                            LearningEvent.event_type == "socratic_step",
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert le == [], "读题阶段不计 wrong 惩罚（零 socratic_step 事件）"


class TestSgv3MetaTelemetry:
    async def test_meta_socratic_has_five_v3_fields(self):
        """§4.3 五遥测字段：form / form_reason / move / tier / stage"""
        plan = _v2_plan()
        plan["interaction_history"] = [
            {
                "form": "assemble",
                "reason": "guiding×elicit×T1×algebra→assemble[R9]",
                "move": "elicit",
            }
        ]
        plan["steps"][0]["last_move"] = "elicit"
        plan["tier_state"] = {"current": 1, "history": []}
        plan["stage"] = ""
        block = policy.build_meta_socratic(plan, verdict="correct", step_no=1)
        assert block["form"] == "assemble"
        assert "[R9]" in block["form_reason"]
        assert block["move"] == "elicit"
        assert block["tier"] == 1
        assert block["stage"] == ""
        # 旧会话缺省键 → None/1/""（行为=现状，A11）
        old_plan = policy.ensure_state({"steps": [{}]})
        old_block = policy.build_meta_socratic(old_plan, step_no=1)
        assert old_block["form"] is None and old_block["tier"] == 1 and old_block["stage"] == ""


class TestSgv3LegacyCompat:
    async def test_old_session_without_stage_judged_directly(self):
        """旧会话（无 stage 键）发文本 → 直接判答（零 reading 劫持，A11）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _v2_plan()
            plan.pop("stage", None)
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "formula", "检查")]},
                stream_text="看看符号。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "x=2 吧"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["phase"] == policy.PHASE_GUIDING, "旧会话状态机不受 V3 影响"
            assert _cards(events, "socratic_error_analysis"), "判答路径照常"

    async def test_reading_long_text_enters_planning_gate(self):
        """reading 中长文本（解题意图）→ planning 门槛（placement/detour 门控不被绕过）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=(x-3)(x+1)=0$\n原因：十字相乘\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="好。",
            )
            ctx = _ctx(db, llm, user, conv)
            await _run({"question": QUESTION}, ctx)
            ts = await _latest_tutor_session(db, ctx)
            await _run({"question": "我想先因式分解这个方程，把常数项拆开试试看"}, ctx)
            await db.refresh(ts)
            assert policy.get_stage(ts.plan or {}) in ("planning", ""), "长文本进 planning 门槛"

    async def test_reading_short_ack_nudge(self):
        """reading 中极短确认（「好」）→ 温和提醒，不判答不推进"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                stream_by_scene={
                    "socratic_solver": [
                        "[[STEP]]\n断言：$x^2-2x-3=(x-3)(x+1)=0$\n原因：十字相乘\n最终答案：\\boxed{x=3}"
                    ]
                },
                stream_text="嗯。",
            )
            ctx = _ctx(db, llm, user, conv)
            await _run({"question": QUESTION}, ctx)
            ts = await _latest_tutor_session(db, ctx)
            events = await _run({"question": "好"}, ctx)
            await db.refresh(ts)
            assert policy.get_stage(ts.plan or {}) == "reading", "短确认不改变阶段"
            assert _tokens(events), "发出温和提醒文本"
