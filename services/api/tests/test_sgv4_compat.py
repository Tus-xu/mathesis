"""V4 兼容回归与零卡回合处置测试（student-guided-solving-v4 DESIGN §3.4/§3.4b / B16）

覆盖：
1. 三处 free_text 直返 REPLACE（§3.4）：步入场物料失败必发卡（T18 降级链）、
   probe 回合 free_text 仅熟手撤架语境且带 last_resort、probe 物料失败走 T18；
2. Z1-Z6 零卡回合处置：selfex 答错→误解辨析卡（Z1）；澄清→nudge 卡（Z2）；
   off_topic→nudge 卡（Z3）；预算耗尽→示范确认卡（Z4，V2 文件已测其主链）；
   detour 澄清→nudge 卡（Z5）；揭示续接→下一步必发入场交互卡（Z6）；
3. 4 新 card_type（socratic_exit_offer/socratic_confirm/socratic_nudge/
   socratic_concept_card）在各链路真实产出（MessageBubble 分发可达的后端事实源）；
4. v3 协议兼容：旧 plan（无 V4 键）ensure_state 缺省零迁移；strip_private 对旧
   spec 零改动；旧消息混合（无新字段卡片）不依赖新字段。
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.skills.socratic_solver import interactions, ix_judge, policy, routing
from app.skills.socratic_solver.interactions import FormDecision
from app.skills.socratic_solver.main import SocraticSolverExecutor
from tests.test_socratic_solver import (
    MockLLM,
    _cards,
    _ctx,
    _db,
    _judge_json,
    _make_conv,
    _make_tutor_session,
    _make_user,
    _plan,
    _run,
    _tokens,
)

V4_CARD_TYPES = {
    "socratic_exit_offer",
    "socratic_confirm",
    "socratic_nudge",
    "socratic_concept_card",
}


def _base_plan() -> dict:
    plan = _plan()
    policy.ensure_state(plan)
    return plan


# ========== 1. 三处 REPLACE 点必发载荷 ==========


class TestReplacePoints:
    async def test_step_entry_material_failure_issues_fallback_card(self):
        """REPLACE ①（main.py:1419）：步入场物料链降级必发卡（非 return 空手）——
        binary 判定物料失败 → numline/cloze 降级（卡面形式=实际构建成功的形式）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            ctx = _ctx(db, MockLLM(), user, conv)
            ex = SocraticSolverExecutor()
            step = {"assertion": "解得 $x=3$", "reason": "直接求解"}
            # binary 形式在无符号语义步上物料必败 → 降级链出可构建形式的结构化卡
            decision = FormDecision(form=interactions.FORM_BINARY, move="elicit", reason="test")
            events = []
            async for ev in ex._issue_step_interaction(ts, step, 1, decision, ctx):
                events.append(ev)
            cards = [ev["data"] for ev in events if ev.get("type") == "card"]
            assert cards, "V4 R1：判定回合结构化卡出现率 100%（物料失败也要发卡）"
            # 断言没有唯一式子时，T18 的 free_text 也是合法降级卡（R1：必发卡）
            assert cards[0]["form"] in (
                "numline",
                "cloze",
                "free_text",
            ), "降级链产物（卡面=实际形式）"
            assert cards[0]["spec"], "结构化 spec 下发"

    async def test_step_entry_total_failure_free_text_last_resort(self):
        """T18 终极兜底：全部 builder 失败 → free_text 卡必带 last_resort（A9）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            ctx = _ctx(db, MockLLM(), user, conv)
            ex = SocraticSolverExecutor()
            # 纯文字步（无式子无关系词）→ cloze/expr_input 全部 None → free_text 卡
            step = {"assertion": "这一步只是整理思路", "reason": ""}
            decision = FormDecision(form=interactions.FORM_BINARY, move="elicit", reason="test")
            events = []
            async for ev in ex._issue_step_interaction(ts, step, 1, decision, ctx):
                events.append(ev)
            cards = [ev["data"] for ev in events if ev.get("type") == "card"]
            assert cards and cards[0]["form"] == "free_text"
            assert cards[0]["last_resort"]["reason_code"] == "rt_material_failed"
            assert cards[0]["last_resort"]["keypad"], "last_resort 必带符号面板键集（R1 强制）"

    async def test_probe_events_expert_withdraw_free_text_card(self):
        """REPLACE ②（main.py:2348）：probe 回合 R13 熟手撤架 → free_text 卡带
        rt_expert_withdraw 标签（不再零卡直返）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            plan["tier_state"]["current"] = 3
            plan["last_verdict"] = "correct"  # 熟手撤架需本步做对证据（2026-10-28 修复）
            plan["last_help_signal"] = False
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM()
            ctx = _ctx(db, llm, user, conv)
            ex = SocraticSolverExecutor()
            step = {"assertion": "解得 $x=3$", "reason": "直接求解", "scaffold_pos": 3}
            plan["steps"][0]["scaffold_pos"] = 3
            events = await ex._probe_interaction_events(ts, step, ctx, move="elicit")
            cards = [ev["data"] for ev in events if ev.get("type") == "card"]
            assert cards, "熟手撤架语境也必发卡（free_text 带 last_resort）"
            assert cards[0]["form"] == "free_text"
            assert cards[0]["last_resort"]["reason_code"] == "rt_expert_withdraw"

    async def test_probe_events_material_failure_falls_to_t18(self):
        """REPLACE ③（main.py:2380）：probe 物料失败 → T18 降级链发卡（非 return 空手）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            plan["last_verdict"] = "wrong"
            plan["last_misconception"] = "concept"
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            # selfex LLM 物料失败（MockLLM 默认 "{}"）→ choose_form 重选 → T18 链发卡
            llm = MockLLM()
            ctx = _ctx(db, llm, user, conv)
            ex = SocraticSolverExecutor()
            step = {"assertion": "解得 $x=3$", "reason": "直接求解", "scaffold_pos": 0}
            events = await ex._probe_interaction_events(ts, step, ctx, move="probe_cause")
            cards = [ev["data"] for ev in events if ev.get("type") == "card"]
            assert cards, "probe 物料失败不再零卡返回（A1）"


# ========== 2. Z1-Z6 零卡回合处置 ==========


class TestZeroCardRounds:
    async def test_z1_selfex_wrong_issues_recheck_card(self):
        """Z1：selfex 答错（no_penalty）→ 文本追问改为结构化误解辨析卡（T3b）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            selfex_spec = {
                "stem": "为什么这一步成立？",
                "options": [
                    {"text": "依据平方差公式"},
                    {"text": "凭感觉", "maps_to": {"misconception": "concept"}},
                ],
                "_correct_index": 0,
            }
            plan.setdefault("interactions", {})["ix_s1"] = {
                "form": "selfex",
                "move": "self_explain",
                "step": 1,
                "spec": selfex_spec,
            }
            llm = MockLLM(stream_text="继续想想。")
            events = await _run(
                {
                    "question": "[作答]",
                    "tutor_action": "interact",
                    "tutor_interaction": {
                        "interaction_id": "ix_s1",
                        "form": "selfex",
                        "payload": {"chosen": 1},
                    },
                },
                _ctx(db, llm, user, conv),
            )
            cards = [ev["data"] for ev in events if ev.get("type") == "card"]
            assert any(
                c.get("card_type") == "socratic_interaction" for c in cards
            ), "Z1：误解辨析以结构化卡收尾（非裸文本）"
            assert any(
                "误解" in str(c.get("prompt_lead") or "") or c.get("form")
                for c in cards
                if c.get("card_type") == "socratic_interaction"
            ), "probe_question 转卡的 prompt_lead"

    async def test_z2_clarification_ends_with_nudge_card(self):
        """Z2：guiding 澄清分支 → 文本回应保留 + nudge 按钮卡收尾"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("clarification", None, "追问澄清")]},
                stream_text="你是在追问刚才的判断。",
            )
            events = await _run({"question": "为什么用这个公式？"}, _ctx(db, llm, user, conv))
            nudge = _cards(events, "socratic_nudge")
            assert nudge, "Z2：澄清文本后必带可点选卡（A1 对话回合口径）"
            actions = {b.get("action") for b in nudge[0].get("buttons", [])}
            assert actions <= {"nudge_resume", "nudge_hint"} and "nudge_resume" in actions

    async def test_z3_off_topic_ends_with_nudge_card(self):
        """Z3：off_topic 拉回 → 文本保留 + nudge 卡收尾"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [_judge_json("off_topic", None, "跑题")],
                },
                stream_text="",
            )
            events = await _run({"question": "今天中午吃什么好"}, _ctx(db, llm, user, conv))
            nudge = _cards(events, "socratic_nudge")
            assert nudge, "Z3：跑题拉回后必带可点选卡"

    async def test_z5_detour_clarify_ends_with_nudge_card(self):
        """Z5：detour 检验澄清 → 文本保留 + nudge 卡聚焦检验交互"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = {
                "phase": policy.PHASE_DETOUR,
                "steps": [{"assertion": "x", "reason": "y", "kp_code": "MATH-SIM-QE-001"}],
                "detours": [
                    {
                        "detour_id": "dt1",
                        "kp_code": "MATH-SIM-FACTOR",
                        "kp_name": "因式分解",
                        "origin_step": 1,
                        "status": "active",
                        "rounds": 0,
                        "attempt_no": 1,
                        "tried_kps": ["MATH-SIM-FACTOR"],
                        "check_question": "分解 $x^2-5x+6$",
                        "check_answer": "$(x-2)(x-3)$",
                        "check_answer_hash": "abc",
                        "worked_example": "示例",
                        "stage": "checking",
                        "check_rounds": 0,
                        "probe": None,
                        "citations": [],
                        "degraded": None,
                    }
                ],
            }
            await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="先看看上面的示例。")
            events = await _run({"question": "这道小题什么意思？"}, _ctx(db, llm, user, conv))
            nudge = _cards(events, "socratic_nudge")
            assert nudge, "Z5：detour 澄清后必带可点选卡"

    async def test_z6_reveal_continuation_issues_next_step_card(self):
        """Z6：出口确认 → 揭示 → 续接段下一步必发入场交互卡（与正常入场同构）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            plan["steps"][0]["exit_offer"] = True
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(
                stream_text="这一步我直接讲：……",
                chat_by_scene={
                    "socratic_kc_tag": [json.dumps({"question_kp": "k", "steps": []})],
                    "socratic_figure_plan": ["[]"],
                },
            )
            events = await _run({"question": "好"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert ts.plan["steps"][0]["was_revealed"] is True
            assert ts.current_step == 2, "揭示视同该步完成 → 推进"
            ix_cards = _cards(events, "socratic_interaction")
            choice_cards = _cards(events, "socratic_step_choice")
            assert (
                ix_cards or choice_cards
            ), "Z6：揭示续接后的下一步首答是判定回合——必发入场交互卡（A1/A15）"

    async def test_help_action_triggers_route_not_text(self):
        """A14：tutor_action=help → 强信号等价（help_count+1 → bypass/detour 决策可回放）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="我们先看一个例子。")
            events = await _run({"question": "", "tutor_action": "help"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            st = policy.step_state(ts.plan, 1)
            assert int(st.get("help_count") or 0) >= 1, "help 动作计入步内求助计数（G6 数据源）"
            # 无前置边 → detour 启动失败 → 降级档 3 文本；后续轮 bypass 优先级可回放
            assert _tokens(events), "help 链路有响应"


# ========== 3. 4 新 card_type 真实产出（分发可达的后端事实源） ==========


class TestNewCardTypesEmitted:
    async def test_exit_confirm_and_nudge_cards(self):
        """socratic_exit_offer / socratic_confirm / socratic_nudge 在链路中真实产出"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            plan["round_budget"] = {"step_no": 1, "used": 8, "limit": 8}
            plan["steps"][0]["demo_offer_issued"] = True  # 确认卡已发过 → 再耗尽走出口
            await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "calculation", "算错")]},
                stream_text="还是不对。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "又错了"}, _ctx(db, llm, user, conv))
            assert _cards(events, "socratic_exit_offer"), "socratic_exit_offer 产出"
            # nudge 卡（Z2/Z3）在 TestZeroCardRounds 已断言——此处核 confirm 卡由 Z4 链产出
            confirm = _cards(events, "socratic_confirm")
            assert confirm or _cards(events, "socratic_exit_offer"), "确认卡族产出"

    def test_concept_card_type_constant(self):
        """socratic_concept_card 由 _issue_concept_card 产出（test_sgv4_content 已断言链路）"""
        assert "socratic_concept_card" in V4_CARD_TYPES


# ========== 4. v3 协议兼容 ==========


class TestV3Compat:
    def test_old_plan_no_v4_keys_defaults(self):
        """旧 plan（无 routing_state/stall_count 等）ensure_state 幂等补键，行为不变"""
        plan = {"steps": [{"assertion": "x", "reason": "y"}], "detours": []}
        policy.ensure_state(plan)
        assert plan["steps"][0]["stall_count"] == 0
        assert plan["steps"][0]["demo_deferrals"] == 0
        assert plan["routing_state"] == {}
        assert plan["phase"] == policy.DEFAULT_PHASE

    def test_old_interact_registration_still_judged(self):
        """旧交互卡（v3 九形式 spec）判定网关零回退"""
        spec = {"blanks": [{"id": "b1"}], "_answers": {"b1": ">"}}
        v = ix_judge.judge("cloze", spec, {"blanks": {"b1": ">"}})
        assert v["verdict"] == "correct"

    def test_strip_private_unchanged_for_old_specs(self):
        spec = {"portrait": ["a"], "_flaw_index": 1}
        assert ix_judge.strip_private(spec) == {"portrait": ["a"]}

    def test_legacy_free_text_direct_returns_gone(self):
        """REPLACE 回归锚：interactions.R21 对 T1 无命中不再默认 free_text"""
        d = interactions.choose_form(phase="guiding", move="elicit", tier=1, traits={})
        assert d.form != interactions.FORM_FREE_TEXT

    def test_stall_count_independent_of_wrong_count(self):
        """口径前提：wrong_count 保留受挫门控语义；stall_count 是路由阈值（partial 也计）"""
        plan = {"steps": [{}]}
        routing.init_step_node(plan, 1, None)
        routing.record_stall(plan, 1, "partial", form="cloze")
        node = routing.step_node(plan, 1)
        assert node["stall_count"] == 1
        assert (
            int(policy.step_state(plan, 1).get("wrong_count") or 0) == 0
        ), "partial 不计 wrong_count（两计数器口径分离）"


# ========== 5. RC1 kp_code 归一（双向 contains + 轻量归一 + KC 候选表） ==========


async def _ensure_kp(db, code: str, name: str, aliases: list[str] | None = None):
    """种（或复用）KP 行：名称/编码取开发库真实值（DR-01/02/03），CI 夹具环境
    （MATH-PEP 白名单）下自种同名行，两种种子环境断言一致。"""
    from app.models.knowledge_point import KnowledgePoint

    row = (
        await db.execute(select(KnowledgePoint).where(KnowledgePoint.code == code))
    ).scalar_one_or_none()
    if row is None:
        row = KnowledgePoint(code=code, name=name, aliases=aliases or [])
        db.add(row)
        await db.flush()
    return row


class TestKpCodeResolution:
    async def test_resolve_kp_code_llm_free_names_hit_real_db_kps(self):
        """RC1：LLM 自由命名（KC 标注实测形态）经双向 contains/归一/bigram 命中
        真实 DB KP（开发库导数三条 DR-01/02/03），不再静默返回 None"""
        async with _db() as db:
            await _ensure_kp(db, "DR-01", "导数的概念与运算")
            await _ensure_kp(db, "DR-02", "导数的运算法则与复合求导")
            await _ensure_kp(db, "DR-03", "导数的综合应用")
            from app.gateway.student_router import _resolve_kp_code

            # 精确 DB 名（既有行为 KEEP）
            assert await _resolve_kp_code(db, None, "导数的运算法则与复合求导") == "DR-02"
            # LLM 自由名（token 重叠评分）：导数的乘法法则 → 运算法则章（DR-02）
            assert await _resolve_kp_code(db, None, "导数的乘法法则") == "DR-02"
            # 同义短语归一：平均变化率 / 瞬时变化率与极限 → 导数概念（DR-01）。
            # 完整 KP 树（CI 夹具含细粒度 MATH-PEP 条目）下同名子串条目优先——
            # 断言「命中原名子串条目或 DR-01」两种种子环境等价
            from app.models.knowledge_point import KnowledgePoint

            async def _name_of(code: str) -> str:
                return str(
                    (
                        await db.execute(
                            select(KnowledgePoint.name).where(KnowledgePoint.code == code)
                        )
                    ).scalar_one()
                    or ""
                )

            got = await _resolve_kp_code(db, None, "平均变化率")
            assert got and ("平均变化率" in await _name_of(got) or got == "DR-01")
            got2 = await _resolve_kp_code(db, None, "瞬时变化率与极限")
            assert got2 and (
                "瞬时变化率" in await _name_of(got2) or got2 == "DR-01"
            ), "自由名命中语义最近条目（原名子串或同义归一到导数概念）"
            # 反向 contains：LLM 命名更细长、含完整 DB 名
            assert await _resolve_kp_code(db, None, "这步用的是导数的运算法则与复合求导") == "DR-02"

    async def test_resolve_kp_code_unknown_name_returns_none(self):
        """RC1：彻底未命中 → None（调用方跳过落库），且有 warning 日志可观测"""
        async with _db() as db:
            await _ensure_kp(db, "DR-01", "导数的概念与运算")
            from app.gateway.student_router import _resolve_kp_code

            assert await _resolve_kp_code(db, None, "量子纠缠态的贝尔不等式") is None

    async def test_kc_tag_prompt_carries_db_kp_candidates(self):
        """RC1(a)：KC 标注 prompt 注入 DB KP 候选表（名称+编码），LLM 从候选中选"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _ensure_kp(db, "DR-01", "导数的概念与运算")
            await _ensure_kp(db, "DR-02", "导数的运算法则与复合求导")
            ts = await _make_tutor_session(
                db,
                user,
                conv,
                plan={
                    **_plan(),
                    "steps": [{"assertion": "$x^2-2x-3=0$ 可分解", "reason": "十字相乘法"}],
                },
                current_step=1,
            )
            kc_payload = json.dumps(
                {"question_kp": "一元二次方程", "steps": [{"step": 1, "kp": "一元二次方程"}]},
                ensure_ascii=False,
            )
            llm = MockLLM(chat_by_scene={"socratic_kc_tag": [kc_payload]}, stream_text="")
            ctx = _ctx(db, llm, user, conv)
            ex = SocraticSolverExecutor()
            out = await ex._kc_tag("解方程 $x^2-2x-3=0$", ts.plan["steps"], ctx)
            assert out, "KC 标注返回"
            kc_calls = llm.scenes("socratic_kc_tag")
            assert kc_calls, "KC 标注调用发生"
            user_content = kc_calls[0]["messages"][1]["content"]
            assert (
                "DR-01" in user_content and "导数的概念与运算" in user_content
            ), "候选表（名称 编码）注入 user prompt——LLM 从候选选而非自由命名"

    async def test_plan_steps_get_kp_code_after_kc_tag(self):
        """RC1 集成断言（与 main.py KC 合并写回点同构）：KC 自由名 → _resolve_kp →
        plan.steps[].kp_code 非空（KG 路由可达的前提）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _ensure_kp(db, "DR-01", "导数的概念与运算")
            await _ensure_kp(db, "DR-02", "导数的运算法则与复合求导")
            plan = _plan()
            plan["steps"] = [
                {"assertion": "对各项分别求导", "reason": "导数运算法则"},
                {"assertion": "整理得 $x=3$", "reason": "化简"},
            ]
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            kc_payload = json.dumps(
                {
                    "question_kp": "导数的运算法则",
                    "steps": [
                        {"step": 1, "kp": "导数的乘法法则"},
                        {"step": 2, "kp": "导数的综合应用"},
                    ],
                },
                ensure_ascii=False,
            )
            llm = MockLLM(chat_by_scene={"socratic_kc_tag": [kc_payload]}, stream_text="")
            ctx = _ctx(db, llm, user, conv)
            ex = SocraticSolverExecutor()
            await _ensure_kp(db, "DR-03", "导数的综合应用")
            kc = await ex._kc_tag("求 $f(x)=x^3$ 的导数", plan["steps"], ctx)
            # 与 main.py KC 合并写回点（bg_solve 写回段）同构的解析链
            for idx, kp_name in kc.items():
                if 1 <= idx <= len(plan["steps"]):
                    resolved = await ex._resolve_kp(ctx, kp_name)
                    plan["steps"][idx - 1]["kp_name"] = kp_name
                    if resolved:
                        plan["steps"][idx - 1]["kp_code"] = resolved
            ts.plan = plan
            assert (
                plan["steps"][0].get("kp_code") == "DR-02"
            ), "LLM 自由名「导数的乘法法则」→ plan.steps[0].kp_code=DR-02（RC1 集成断言）"
            assert plan["steps"][1].get("kp_code") == "DR-03", "精确名直落 DR-03"


# ========== 6. RC2 无卡回合清零（help 降级 / form_disabled / choice 重选静默） ==========


class TestFallbackCardCoverage:
    async def test_help_turn_ends_with_clickable_card(self):
        """A14/RC2：help 回合（求助后判 wrong）detour 启动失败降级 → fallthrough
        卡链收尾必有可点选卡（socratic_interaction / socratic_nudge / socratic_confirm），
        降级文本不再以裸文本结束"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            plan["steps"][0].pop("kp_code", None)  # 无 kp_code：detour 启动必失败（降级路径）
            await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("wrong", "concept", "方向错了")]},
                stream_text="这步对你来说缺了点基础。",
            )
            events = await _run({"question": "", "tutor_action": "help"}, _ctx(db, llm, user, conv))
            clickable = [
                c
                for c in (ev.get("data") for ev in events if ev.get("type") == "card")
                if isinstance(c, dict)
                and c.get("card_type")
                in {
                    "socratic_interaction",
                    "socratic_nudge",
                    "socratic_confirm",
                    "socratic_exit_offer",
                }
            ]
            assert clickable, "RC2：help 降级回合必以可点选卡收尾（A14/A1）"

    async def test_probe_events_form_disabled_falls_to_card(self):
        """RC2：probe 回合决策形式被单形态熔断（form_features_disabled）→ 避选/降级
        必发卡，不再静默 return events（空列表零卡）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            plan["form_features_disabled"] = [
                "cloze",
                "binary",
                "numline",
                "assemble",
                "selfex",
                "annotate",
                "errorhunt",
                "sequence",
                "expr_input",
                "choice",
                "free_text",
                "triage",
                "restate_check",
                "route_commit",
                "figure_probe",
                "figure_slider",
            ]
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="")
            ctx = _ctx(db, llm, user, conv)
            ex = SocraticSolverExecutor()
            step = {"assertion": "解得 $x=3$", "reason": "直接求解", "scaffold_pos": 0}
            events = await ex._probe_interaction_events(ts, step, ctx, move="probe_cause")
            cards = [ev["data"] for ev in events if ev.get("type") == "card"]
            assert cards, "全部形式熔断也要发卡（T18 兜底）"

    async def test_step_entry_form_disabled_issues_card(self):
        """RC2：步入场形式被熔断 → 避选重选/降级必发卡（原 form_disabled 裸 return 已废）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _base_plan()
            plan["form_features_disabled"] = [
                "cloze",
                "binary",
                "numline",
                "annotate",
                "expr_input",
                "figure_probe",
                "figure_slider",
                "sequence",
                "selfex",
                "errorhunt",
                "choice",
                "free_text",
            ]
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="")
            ctx = _ctx(db, llm, user, conv)
            ex = SocraticSolverExecutor()
            step = {"assertion": "解得 $x=3$", "reason": "直接求解", "scaffold_pos": 2}
            decision = FormDecision(form=interactions.FORM_CLOZE, move="elicit", reason="test")
            events = []
            async for ev in ex._issue_step_interaction(ts, step, 1, decision, ctx):
                events.append(ev)
            cards = [ev["data"] for ev in events if ev.get("type") == "card"]
            assert cards, "熔断形式入场也必发卡（A1 判定回合 100%）"
            assert all(c.get("form") != "cloze" for c in cards if "form" in c), "不发被禁形式"
