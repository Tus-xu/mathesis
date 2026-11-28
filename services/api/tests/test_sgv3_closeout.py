"""第三轮清零收口测试（W3/W4/W6/W7/A9——独立验收官点名缺口的逐项落测）。

覆盖（全部确定性桩，零真实外呼）：
- W3 押注：route_commit 通过必含 plan.wager；reason 错选/干扰卡误选入 hypotheses；
  押错者实走失败（guiding 首次 wrong）收到「回看你的押注」话术（一次性）；
- W4 教师卡壳：_stuck_material_valid 三分支；CHALLENGE_STUCK prompt 契约；
  build_errorhunt_spec(teacher_stuck) 合格物料 / 不合格降级普通 errorhunt；
- W6 回放：build_replay_data 与 plan 实录逐字段一致；FSRS 排期
  （learner_snapshot.fsrs_days = days_until）接入 review_schedule 同值；
  无数据 build_replay_data 返回 None 时链路不发 socratic_replay 卡；
- W7 出题反转：transfer 入口发改条件点选卡；改条件提交真实重解（_solve_verified）
  并记 plan.transfer_solution；errorhunt 批改回流 completed + socratic_transfer 事件；
- A9 物料级泄题：portrait / sequence 干扰卡 / errorhunt 错解 / selfex 选项 /
  教师卡壳物料逐类 find_leak 拦截专项。
"""

from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.models.coursework import ErrorRecord
from app.models.learning_event import LearningEvent
from app.skills.socratic_solver import ix_materials, policy, prompts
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
    _plan,
    _run,
    _tokens,
)

V3_JUDGE_WRONG = (
    '{"verdict": "wrong", "misconception": "formula", '
    '"feedback_hint": "检查公式使用", '
    '"error_move": "把判别式算成了相反数", '
    '"evidence_quote": "b^2-4ac 取负", '
    '"probe_question": "判别式里 $-4ac$ 本来带着什么符号？", '
    '"uptake": "unclear", "hypothesis_kp": null}'
)


def _perfect_ix_payload(form: str, spec: dict) -> dict:
    """按后端留存的答案键构造「全对」interact payload（九形式通用）"""
    if form == "annotate":
        if spec.get("mode") == "figure":
            return {"picked_regions": [t["id"] for t in spec.get("_targets") or []]}
        return {"selected_tokens": spec.get("_targets") or []}
    if form == "triage":
        return {"assignment": spec.get("_truth") or {}}
    if form == "restate_check":
        flaw = spec.get("_flaw_index")
        return {"bad_sentence": flaw} if flaw is not None else {"all_correct": True}
    if form == "sequence":
        return {"order": spec.get("_truth_order") or [], "excluded": spec.get("_distractors") or []}
    if form == "route_commit":
        routes = spec.get("routes") or []
        wager = str(routes[0].get("id")) if routes else "A"
        reason = next(
            (
                i
                for i, o in enumerate(spec.get("_reason_truth") or [])
                if isinstance(o, dict) and o.get("correct")
            ),
            0,
        )
        return {"wager": wager, "reason": reason}
    if form == "assemble":
        ans = (spec.get("_answers") or {}).get("s1")
        return {"s1": {"tokens": [], "latex": ans}} if ans else {}
    if form == "cloze":
        answers = spec.get("_answers") or {}
        return {"blanks": dict(answers)}
    if form == "errorhunt":
        return {"bad_line": spec.get("_bad_line"), "cause_choice": spec.get("_cause_correct_index")}
    if form == "selfex":
        return {"chosen": spec.get("_correct_index")}
    return {}


def _closeout_plan(**extra) -> dict:
    plan = _plan()
    policy.ensure_state(plan)
    plan["steps"][0]["kp_code"] = "MATH-TST-V2-001"
    plan["steps"][0]["kp_name"] = "判别式"
    plan.update(extra)
    return plan


def _route_spec() -> dict:
    """route_commit 物料（含 _reason_truth：选项 0 错并带 maps_to）"""
    return {
        "routes": [
            {"id": "A", "text": "先画草图看对称轴位置"},
            {"id": "B", "text": "直接分三类代端点与顶点"},
        ],
        "require_reason": True,
        "reason_options": [
            {"text": "端点一定取到最值"},
            {"text": "对称轴位置决定最值在端点还是顶点取得"},
        ],
        "_reason_truth": [
            {"text": "端点一定取到最值", "correct": False, "maps_to": {"misconception": "concept"}},
            {"text": "对称轴位置决定最值在端点还是顶点取得", "correct": True},
        ],
    }


async def _interact(db, user, conv, llm, ts, interaction_id, form, payload):
    """交互应答便捷驱动"""
    return await _run(
        {
            "question": "[作答]",
            "tutor_action": "interact",
            "tutor_session_id": str(ts.id),
            "tutor_interaction": {
                "interaction_id": interaction_id,
                "form": form,
                "payload": payload,
            },
        },
        _ctx(db, llm, user, conv),
    )


# ========== W3 押注（§5.5） ==========


class TestW3Wager:
    async def test_route_commit_records_wager_and_enters_guiding(self):
        """planning 通过（route_commit 应答）必含 plan.wager 记录（W3 验收第一条）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _closeout_plan(
                phase=policy.PHASE_OPENING,
                stage=policy.STAGE_PLANNING,
            )
            plan["interactions"] = {
                "ix_route_t1": {
                    "form": "route_commit",
                    "move": "commit",
                    "step": 0,
                    "spec": _route_spec(),
                    "issued_at": "2026-10-26T00:00:00",
                }
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(stream_text="开始第一步。")
            events = await _interact(
                db,
                user,
                conv,
                llm,
                ts,
                "ix_route_t1",
                "route_commit",
                {"wager": "A", "reason": 1},
            )
            await db.refresh(ts)
            wager = (ts.plan or {}).get("wager")
            assert isinstance(wager, dict), "route_commit 通过后 plan.wager 必有记录"
            assert wager["wager"] == "A"
            assert wager["reason"] == 1
            # 押注本身不判分：wager 无对错字段；进入 guiding（stage 复位）
            assert "correct" not in wager and "wrong" not in wager
            assert policy.get_stage(ts.plan) == ""
            assert "押注记下了" in _tokens(events)

    async def test_route_reason_wrong_records_hypothesis(self):
        """reason 错选（reason_ok=False 且 maps_to）→ 心智模型入 hypotheses（§5.5）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _closeout_plan(
                phase=policy.PHASE_OPENING,
                stage=policy.STAGE_PLANNING,
            )
            plan["interactions"] = {
                "ix_route_t2": {
                    "form": "route_commit",
                    "move": "commit",
                    "step": 0,
                    "spec": _route_spec(),
                    "issued_at": "2026-10-26T00:00:00",
                }
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(stream_text="开始第一步。")
            await _interact(
                db,
                user,
                conv,
                llm,
                ts,
                "ix_route_t2",
                "route_commit",
                {"wager": "B", "reason": 0},  # 选项 0 = 错理由（maps_to concept）
            )
            await db.refresh(ts)
            hyps = ((ts.plan or {}).get("steps") or [{}])[0].get("hypotheses") or []
            assert any(
                h.get("misconception") == "concept"
                and "押注理由选偏" in (h.get("error_move") or "")
                for h in hyps
            ), f"reason 错选应入 hypotheses，实际 {hyps}"

    async def test_sequence_distractor_picked_records_hypothesis(self):
        """干扰卡排进推理链（partial + picked_distractors）→ hypotheses 入列（§5.4）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _closeout_plan(
                phase=policy.PHASE_OPENING,
                stage=policy.STAGE_PLANNING,
            )
            plan["interactions"] = {
                "ix_seq_t1": {
                    "form": "sequence",
                    "move": "plan",
                    "step": 0,
                    "spec": {
                        "cards": [
                            {"id": "k1", "text": "先讨论对称轴位置"},
                            {"id": "k2", "text": "分情况比较端点与顶点"},
                            {"id": "d1", "text": "直接套顶点公式"},
                        ],
                        "slots": 2,
                        "_truth_order": ["k1", "k2"],
                        "_distractors": ["d1"],
                        "_groups": [],
                    },
                    "issued_at": "2026-10-26T00:00:00",
                }
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(stream_text="")
            events = await _interact(
                db,
                user,
                conv,
                llm,
                ts,
                "ix_seq_t1",
                "sequence",
                {"order": ["k1", "d1", "k2"], "excluded": []},  # 干扰卡排进链
            )
            await db.refresh(ts)
            hyps = ((ts.plan or {}).get("steps") or [{}])[0].get("hypotheses") or []
            assert any(
                h.get("misconception") == "logic" for h in hyps
            ), f"误选干扰卡应入 hypotheses，实际 {hyps}"
            assert "弯路卡" in _tokens(events) or "推理链" in _tokens(events)

    async def test_wager_review_on_first_wrong_then_once(self):
        """押错者实走失败：guiding 首次 wrong 触发「回看你的押注」话术，且只一次"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _closeout_plan(
                phase=policy.PHASE_GUIDING,
                stage="",
                wager={"wager": "B", "reason": 0, "round": 0},
            )
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V3_JUDGE_WRONG, V3_JUDGE_WRONG]},
                stream_text="再想想。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events1 = await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            tokens1 = _tokens(events1)
            assert "回看" in tokens1 and "押" in tokens1, "首次 wrong 应回看押注"
            assert (ts.plan or {})["wager"].get("reviewed") is True

            events2 = await _run({"question": "还是取负"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert "回看" not in _tokens(events2), "回看话术只发一次"

    async def test_no_wager_no_review_text(self):
        """无押注会话 wrong 不出现回看话术（防误挂）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _closeout_plan(phase=policy.PHASE_GUIDING, stage="")
            await _make_tutor_session(db, user, conv, plan=plan)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [V3_JUDGE_WRONG]},
                stream_text="再想想。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            assert "回看你的押注" not in _tokens(events)


# ========== W4 教师卡壳（§5.8 teacher_stuck / CHALLENGE_STUCK） ==========


def _stuck_payload(first_line_latex: str, *, cause_correct=0) -> dict:
    return {
        "lines": [
            {"latex": first_line_latex, "text": "从你的原式接着算"},
            {"latex": "x^2 = 9 + 3", "text": "移项"},
            {"latex": "x = \\sqrt{12}", "text": "开方"},
        ],
        "bad_line_index": 0,
        "cause_options": [
            {"text": "移项时符号反了", "misconception": "calculation", "correct": True},
            {"text": "公式记错了", "misconception": "formula", "correct": False},
        ][: 2 - cause_correct]
        + (
            [{"text": "移项时符号反了", "misconception": "calculation", "correct": True}]
            * cause_correct
        ),
    }


class TestW4TeacherStuck:
    def test_stuck_material_valid_by_error_move_prefix(self):
        """error_move 前 6 字出现在首行 → 合格"""
        spec = {"lines": [{"latex": "把 b^2-4ac 符号弄反了得 16", "text": "续算"}]}
        assert ix_materials._stuck_material_valid(spec, "把 b^2-4ac 符号弄反", None) is True

    def test_stuck_material_valid_by_student_answer_tail(self):
        """原式尾部（去空白后 8 字）出现在首行 → 合格"""
        spec = {"lines": [{"latex": "从 2x^2-3=7 出发两边加 3", "text": "续算"}]}
        assert ix_materials._stuck_material_valid(spec, "不相关的话", "2x^2 - 3 = 7") is True

    def test_stuck_material_invalid_rejects(self):
        """既不含 error_move 片段也不含原式尾部 → 不合格（降级重生成）"""
        spec = {"lines": [{"latex": "y = 2x + 1", "text": "无关推导"}]}
        assert ix_materials._stuck_material_valid(spec, "把判别式算成相反数", "x^2-2x-3=0") is False

    def test_challenge_stuck_prompt_contract(self):
        """CHALLENGE_STUCK 关键要素：不指出错误、引用原式、2 项错因、3~4 行"""
        p = prompts.CHALLENGE_STUCK
        assert "不指出错误" in p or "假装顺着" in p
        assert "原式" in p  # 第一行必须从学生原式出发
        assert "bad_line_index" in p and "cause_options" in p
        assert "2 项" in p or "两项" in p
        assert "{error_move}" in p and "{misconception_zh}" in p

    async def test_teacher_stuck_build_ok_and_fallback(self):
        """卡壳物料合格 → mode=teacher_stuck；两次不合格 → 降级普通 errorhunt"""
        plan = _closeout_plan()
        good = json.dumps(_stuck_payload("由 2x^2 - 3 = 7 接着两边加 3"), ensure_ascii=False)
        plain = json.dumps(_stuck_payload("y=2x+1 与本题无关"), ensure_ascii=False)

        async def chat_ok(messages, **kw):
            return good

        spec = await ix_materials.build_errorhunt_spec(
            chat_ok,
            question=QUESTION,
            plan=plan,
            current_step=1,
            mode="teacher_stuck",
            misconception="calculation",
            error_move="移项时符号弄反 2x^2 - 3 = 7 得 2x^2=4",
            student_answer="2x^2 - 3 = 7",
        )
        assert spec is not None and spec.get("mode") == "teacher_stuck"
        assert spec["lines"] and spec["_bad_line"] and spec["_cause_correct_index"] == 0

        calls = {"n": 0}

        async def chat_bad_then_plain(messages, **kw):
            calls["n"] += 1
            # 前两次卡壳不合格，第三次普通 errorhunt（含学生常见错解，不含泄题）
            if calls["n"] <= 2:
                return plain
            return json.dumps(
                {
                    "lines": [
                        {"latex": "2x^2 = 7 + 3", "text": "移项（错：漏乘）"},
                        {"latex": "x^2 = 5", "text": "两边除以 2"},
                        {"latex": "x = \\sqrt{5}", "text": "开方"},
                    ],
                    "bad_line_index": 0,
                    "cause_options": [
                        {"text": "移项漏乘系数", "misconception": "calculation", "correct": True},
                        {"text": "开方漏负根", "misconception": "concept", "correct": False},
                    ],
                },
                ensure_ascii=False,
            )

        spec2 = await ix_materials.build_errorhunt_spec(
            chat_bad_then_plain,
            question=QUESTION,
            plan=plan,
            current_step=1,
            mode="teacher_stuck",
            misconception="calculation",
            error_move="把判别式算成了相反数",
            student_answer="x^2-2x-3=0",
        )
        assert (
            spec2 is not None and spec2.get("mode") == "conflict"
        ), "卡壳不合格两次应降级普通 errorhunt（conflict）"
        assert calls["n"] == 3, "卡壳重生成 1 次（共 2 次）后走普通路径（第 3 次调用）"


# ========== W6 回放（§ reflecting / FSRS 排期收口） ==========


class TestW6Replay:
    def test_replay_matches_plan_fields(self):
        """回放卡数据与 plan 实录逐字段一致"""
        plan = _closeout_plan()
        plan["steps"][0]["wrong_count"] = 2
        plan["steps"][0]["correct_count"] = 1
        plan["steps"][0]["hypotheses"] = [{"misconception": "formula", "count": 2}]
        plan["steps"][0]["max_scaffold_reached"] = 3
        plan["step_stats"] = {"1": {"hints": 4, "attempts": 3}}
        plan["rounds_total"] = 6
        plan["interaction_history"] = [
            {"form": "annotate"},
            {"form": "sequence"},
            {"form": "annotate"},
        ]
        plan["tier_state"] = {"history": [{"tier": 0, "reason": "initial_snapshot"}]}

        class _S:
            pass

        replay = ix_materials.build_replay_data(plan, _S(), fsrs_days=5.0)
        assert replay is not None
        row = replay["steps"][0]
        assert row["no"] == 1
        assert row["wrong_count"] == 2 and row["correct_count"] == 1
        assert row["hints"] == 4 and row["attempts"] == 3
        assert row["scaffold_max"] == 3
        assert row["misconceptions"] == ["formula"]
        assert replay["totals"] == {
            "rounds": 6,
            "wrong_total": 2,
            "hint_total": 4,
            "hypo_events": 2,
            "detours": 0,
        }
        assert replay["forms_used"] == ["annotate", "sequence"]
        assert replay["tier_path"] == [{"tier": 0, "reason": "initial_snapshot"}]
        # W6 排期：与传入 fsrs_days 同值
        assert replay["review_schedule"] == {"days_until": 5.0}

    def test_replay_no_fsrs_no_schedule_key(self):
        """无 FSRS 数据不带 review_schedule 键（前端不渲染排期行）"""
        plan = _closeout_plan()
        plan["steps"][0]["wrong_count"] = 1

        class _S:
            pass

        replay = ix_materials.build_replay_data(plan, _S(), fsrs_days=None)
        assert replay is not None and "review_schedule" not in replay

    def test_replay_zero_activity_returns_none(self):
        """零作答零提示零错因零绕行 → None（禁套话）"""

        class _S:
            pass

        assert ix_materials.build_replay_data(_closeout_plan(), _S()) is None

    async def test_replay_none_no_card_and_with_fsrs_card(self):
        """链路：最后一步 correct——无数据不发回放卡；有数据（含 FSRS 错题）发卡且
        排期与 fsrs.days_until 同源同值"""
        from tests.test_socratic_v2 import _make_kp

        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _make_kp(db)
            plan = _closeout_plan(phase=policy.PHASE_GUIDING, stage="")
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=2)
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("correct")]},
                stream_text="很好，进入复盘。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "x=3 或 x=-1"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            assert (ts.plan or {}).get("phase") == policy.PHASE_CONVERGING
            assert not _cards(events, "socratic_replay"), "零数据不得发回放卡（禁套话）"

        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            await _make_kp(db)
            plan = _closeout_plan(phase=policy.PHASE_GUIDING, stage="")
            plan["steps"][0]["wrong_count"] = 1
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=2)
            db.add(
                ErrorRecord(
                    user_id=user.id,
                    question_text=QUESTION,
                    answer_text="x=5",
                    source_channel="auto_judge",
                    kp_code="MATH-TST-V2-001",
                    fsrs_stability=5.0,
                    fsrs_retrievability=0.9,
                )
            )
            await db.flush()
            llm = MockLLM(
                chat_by_scene={"socratic_judge": [_judge_json("correct")]},
                stream_text="很好，进入复盘。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "x=3 或 x=-1"}, _ctx(db, llm, user, conv))
            replay_cards = _cards(events, "socratic_replay")
            assert replay_cards, "有实录数据应发回放卡"
            from app.services.fsrs import days_until

            expect_days = round(days_until(5.0), 1)
            assert (
                replay_cards[0]["replay"]["review_schedule"]["days_until"] == expect_days
            ), "回放卡排期必须与 fsrs.days_until 同源同值"


# ========== W7 出题反转（transfer） ==========


class TestW7Transfer:
    async def test_transfer_start_issues_pose_card(self):
        """完成卡出口 → 会话复活 → 改条件点选卡（choice）下发"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _closeout_plan(phase=policy.PHASE_WRAPPED)
            ts = await _make_tutor_session(db, user, conv, plan=plan, status="completed")
            llm = MockLLM(
                chat_by_scene={
                    "socratic_ix_material": [
                        json.dumps(
                            {"mods": [{"target": "常数项", "options": ["改为 -5", "改为 +5"]}]},
                            ensure_ascii=False,
                        )
                    ]
                },
                stream_text="",
            )
            events = await _run(
                {
                    "question": "出一道考考你",
                    "tutor_action": "transfer",
                    "tutor_session_id": str(ts.id),
                },
                _ctx(db, llm, user, conv),
            )
            await db.refresh(ts)
            assert ts.status == "active", "transfer 复活会话"
            assert policy.get_stage(ts.plan) == policy.STAGE_TRANSFER
            ix_cards = _cards(events, "socratic_interaction")
            assert ix_cards and ix_cards[0]["form"] == "choice", "改条件点选卡应为 choice 形式"

    async def test_transfer_solution_recorded_then_errorhunt_completes(self):
        """改条件提交 → 真实重解 + plan.transfer_solution + AI 解法文本 + 批改卡；
        批改应答 → completed + socratic_transfer 事件（W7 验收全链）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _closeout_plan(phase=policy.PHASE_WRAPPED)
            plan["interactions"] = {
                "ix_pose_t1": {
                    "form": "choice",
                    "move": "problem_pose",
                    "step": 0,
                    "spec": {"mods": [{"target": "常数项", "options": ["改为 -5", "改为 +5"]}]},
                    "issued_at": "2026-10-26T00:00:00",
                }
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan, status="active")
            plan["stage"] = policy.STAGE_TRANSFER
            llm = MockLLM(
                stream_by_scene={"socratic_solver": [SOL_A, SOL_A, SOL_A, SOL_A]},
                stream_text="",
            )
            events = await _interact(
                db,
                user,
                conv,
                llm,
                ts,
                "ix_pose_t1",
                "choice",
                {"mod_index": 0, "option_index": 0},
            )
            await db.refresh(ts)
            sol = (ts.plan or {}).get("transfer_solution")
            assert isinstance(sol, dict), "改条件提交后必须记录 plan.transfer_solution"
            assert "改为 -5" in sol["modification"]
            assert sol["steps_count"] >= 1 and sol["final_answer"]
            tokens = _tokens(events)
            assert "我按你的改编做了一遍" in tokens
            hunt_cards = [
                c for c in _cards(events, "socratic_interaction") if c["form"] == "errorhunt"
            ]
            assert hunt_cards, "批改卡（errorhunt）应下发"

            # 批改应答：定位坏行 + 选对错因 → completed + socratic_transfer 事件
            hunt_entry = None
            for entry in ((ts.plan or {}).get("interactions") or {}).values():
                if entry.get("form") == "errorhunt":
                    hunt_entry = entry
            assert hunt_entry is not None
            iid = [k for k, v in (ts.plan["interactions"]).items() if v is hunt_entry][0]
            bad = hunt_entry["spec"]["_bad_line"]
            ci = hunt_entry["spec"]["_cause_correct_index"]
            events2 = await _interact(
                db,
                user,
                conv,
                MockLLM(stream_text=""),
                ts,
                iid,
                "errorhunt",
                {"bad_line": bad, "cause_choice": ci},
            )
            await db.refresh(ts)
            assert ts.status == "completed", "批改完成应回流 completed"
            assert "批改收工" in _tokens(events2)
            le = (
                (
                    await db.execute(
                        select(LearningEvent).where(
                            LearningEvent.user_id == user.id,
                            LearningEvent.event_type == "socratic_transfer",
                        )
                    )
                )
                .scalars()
                .first()
            )
            assert le is not None, "socratic_transfer 判分事件必须落库"
            assert le.idempotency_key == f"socratic_transfer:{ts.id}"
            assert le.payload["session_id"] == str(ts.id)
            assert le.payload["critique_verdict"] in ("correct", "partial", "wrong")


# ========== W4 教师卡壳触发链路（确定性桩——替代 sim 中真实模型的触发率观测） ==========


class TestW4StuckTheaterChain:
    async def test_wrong_stuck_calculation_issues_teacher_stuck_errorhunt(self):
        """calculation 假设卡死（连续 2 轮未排除）→ wrong 追问出口挂 R15 errorhunt
        教师卡壳剧场：物料 mode=teacher_stuck 的交互卡真实下发。

        说明：sim（test_socratic_sim_student）里 W4 触发率受真实模型行为影响
        （careless persona 是否恰好同卡点连错 2 轮），仅作 print 观测；本测试以
        确定性桩锁定触发链路（决策 + 物料 + 校验），触发率为 0 时此处必红。"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _closeout_plan(phase=policy.PHASE_GUIDING, stage="")
            plan["steps"][0]["hypotheses"] = [
                {
                    "misconception": "calculation",
                    "error_move": "把 b^2-4ac 算成了相反数",
                    "count": 1,
                    "unresolved": 1,  # 本轮 wrong 后 mark → 2 → stuck
                }
            ]
            plan["recent_attempts"] = [{"step": 1, "text": "b^2-4ac 取负", "verdict": "wrong"}]
            ts = await _make_tutor_session(db, user, conv, plan=plan)
            stuck_material = json.dumps(
                {
                    "lines": [
                        {"latex": "把 b^2-4ac 算成了相反数得 16", "text": "按你的结果接着算"},
                        {"latex": "x^2 = 3 + 16", "text": "移项"},
                        {"latex": "x^2 = 19", "text": "合并"},
                    ],
                    "bad_line_index": 0,
                    "cause_options": [
                        {"text": "判别式符号取反", "misconception": "calculation", "correct": True},
                        {"text": "公式记错", "misconception": "formula", "correct": False},
                    ],
                },
                ensure_ascii=False,
            )
            llm = MockLLM(
                chat_by_scene={
                    "socratic_judge": [V3_JUDGE_WRONG],
                    "socratic_ix_material": [stuck_material],
                },
                stream_text="我们看看你的原式。",
            )
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "b^2-4ac 取负"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            hunt = [
                c for c in _cards(events, "socratic_interaction") if c.get("form") == "errorhunt"
            ]
            assert hunt, "calculation 假设卡死的 wrong 出口必须发 errorhunt 卡（R15/W4）"
            entries = (ts.plan or {}).get("interactions") or {}
            modes = [
                e.get("spec", {}).get("mode")
                for e in entries.values()
                if e.get("form") == "errorhunt"
            ]
            assert "teacher_stuck" in modes, f"物料必须是教师卡壳剧场，实际 {modes}"
            # LLM 物料真实调通（scene=socratic_ix_material）
            assert llm.scenes("socratic_ix_material"), "卡壳物料必须经真实 LLM 物料链路"


# ========== F（W8/W1/A3）：T0 vs T3 掌握层同题 form 序列分化——确定性桩 ==========


class TestFTierDivergence:
    """sim（test_socratic_sim_student）里 mastery_t0/t3 persona 的行为差异经真实
    LLM 不可控（实测两 persona 会话完全同构），按验收口径以确定性桩锁定：
    同题（同 phase/stage/move/traits）仅 tier 不同 → choose_form 输出的 form 序列
    与参数分布必须显著分化（掌握层分层是决策表/tier 旋钮的确定性函数）。"""

    _MOVES = [
        ("opening", "reading", "mark"),
        ("opening", "reading", "clarify"),
        ("opening", "planning", "externalize"),
        ("opening", "planning", "commit"),
        ("guiding", "", "elicit"),
        ("guiding", "", "counter_example"),
        ("wrapped", "transfer", "problem_pose"),
    ]

    @staticmethod
    def _sequence(tier: int):
        from app.skills.socratic_solver.interactions import choose_form

        out = []
        for phase, stage, move in TestFTierDivergence._MOVES:
            d = choose_form(
                phase=phase,
                stage=stage,
                move=move,
                tier=tier,
                traits={"has_figure": False, "is_wordy": True, "is_algebra": True},
                scaffold_pos=0,
                last_perf={},
            )
            out.append((d.form, tuple(sorted((d.params or {}).items()))))
        return out

    def test_t0_vs_t3_form_sequence_diverges(self):
        seq0 = self._sequence(0)
        seq3 = self._sequence(3)
        forms0 = [f for f, _ in seq0]
        forms3 = [f for f, _ in seq3]
        # 显著分化：form 序列不同，或同 form 处 tier 旋钮参数不同（面板宽度/空位数/
        # 干扰数随 tier 单调放宽——TIER_RULES §7.2 表）
        diverged_moves = [
            (m, f0, f3)
            for m, (f0, _), (f3, _) in zip(self._MOVES, seq0, seq3, strict=True)
            if f0 != f3
        ]
        param_diverged = [
            (m, p0, p3)
            for m, (_, p0), (_, p3) in zip(self._MOVES, seq0, seq3, strict=True)
            if p0 != p3
        ]
        assert (
            diverged_moves or param_diverged
        ), f"T0 与 T3 的 form 序列与参数完全同构：{forms0} vs {forms3}"
        # 分化方向性：存在参数分化时，T3 的生成式支撑必须 ≥ T0（tier 越高越自主——
        # 至少一处 T3 参数规模大于 T0，如 palette/blanks/distractors）
        bigger = any(
            (p3 and p0)
            and any(
                (isinstance(v3, (int, float)) and isinstance(v0, (int, float)) and v3 > v0)
                for (_, v0), (_, v3) in zip(p0, p3, strict=False)
            )
            for _, p0, p3 in param_diverged
        )
        assert (
            diverged_moves or bigger
        ), f"分化必须体现分层方向（T3 更自主/面板更宽），实际 param 分化 {param_diverged}"


# ========== F（W1/A3）：同会话 ≥4 种形式——确定性驱动（替代 sim 真实模型断言） ==========

# T05：T05 唯一式守卫会把**多结论断言**（如 `$x=3$ 或 $x=-1$`）降级为
# free_text——这是教学正确性要求（不能只拼一个根就推进整步）。形式多样性
# 验收必须用「每步一个可拼装结论」的解法物料，否则断言形式本身不适用。
SOL_FORMS = (
    "[[STEP]]\n断言：$f'(x)=3x^2-3$\n原因：逐项求导\n"
    "[[STEP]]\n断言：$x=1$\n原因：令导数为零\n"
    "最终答案：\\boxed{1}"
)


class TestFSameSessionFormDiversity:
    """A3+F 口径「同会话 ≥4 种免打字形式」的确定性证明。

    sim（test_socratic_sim_student）里同一断言依赖学生模拟 LLM 的作答质量：
    实测（2026-10-26 四轮）学生模拟答对 0~7 次随服务时段波动，答对率低时
    placement 反复失败、会话到不了 planning/guiding 主循环 → forms 只有
    restate_check。判定链路本身健康（judge 冒烟 correct、184 确定性测试全绿）。
    按验收口径（依赖真实模型不稳定时用确定性桩并说明）：此处以确定应答驱动
    一次真实会话走完 reading→planning→guiding，锁定单会话内形式切换能力；
    sim 保留同口径观测输出。"""

    async def test_single_session_reaches_four_forms(self):
        from app.models.tutor_session import TutorSession

        # 长题干（含已知/求/分句）走 R2 triage——短题干 act1 物料不足会按设计降级
        # 直接进第二幕（main.py 物料全失败分支），单会话形式上限只有 3 种
        wordy_question = (
            "已知函数 $f(x)=x^3-3x$，其中定义域为 $\\mathbb{R}$，且图像处处连续；"
            "求 $f(x)$ 的单调区间，并说明在每个区间上单调性如何变化。"
        )
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            llm = MockLLM(
                # 12 轮作答每轮都可能再调用求解器；队列耗尽后空文本会让流程
                # 提前收束，导致全量套件下形式数不足（单文件跑不触发）。
                stream_by_scene={"socratic_solver": [SOL_FORMS] * 24},
                stream_text=SOL_FORMS,
            )
            ctx = _ctx(db, llm, user, conv)
            events = await _run({"question": wordy_question}, ctx)
            start_cards = _cards(events, "socratic_start")
            assert start_cards, "求解应成稿（新题入口）"
            # 固定首轮创建的会话 id，避免多会话/updated_at 并列时取错对象
            session_id = uuid.UUID(str(start_cards[0]["session_id"]))

            forms_seen: set[str] = set()
            stop = "loop_exhausted"
            last_phase = ""
            last_stage = ""
            trace: list[tuple] = []
            for round_no in range(12):
                # _run 用独立 session 提交；本 session 的 identity map 会缓存旧
                # plan，必须过期后重读，否则会反复看到同一张交互卡。
                db.expire_all()
                ts = (
                    await db.execute(select(TutorSession).where(TutorSession.id == session_id))
                ).scalar_one()
                plan = ts.plan or {}
                last_phase = str(plan.get("phase") or "")
                last_stage = str(plan.get("stage") or "")
                forms_seen = {
                    str(h.get("form"))
                    for h in (plan.get("interaction_history") or [])
                    if isinstance(h, dict) and h.get("form")
                }
                if len(forms_seen) >= 4:
                    stop = "four_forms"
                    break
                if plan.get("phase") in ("wrapped", "detour"):
                    stop = f"phase:{plan.get('phase')}"
                    break
                inter = plan.get("interactions") or {}
                if not inter:
                    stop = f"no_interactions@round{round_no}"
                    break
                # JSONB 读回后 key 顺序不是插入顺序；按 issued_at 取最新一张卡，
                # 否则会重复作答旧交互，形式数卡在 3 并随 UUID 随机波动。
                iid, entry = max(
                    inter.items(),
                    key=lambda kv: str((kv[1] or {}).get("issued_at") or ""),
                )
                trace.append(
                    (
                        round_no,
                        entry["form"],
                        last_phase,
                        last_stage,
                        len(forms_seen),
                        len(plan.get("steps") or []),
                        len((entry.get("spec") or {}).get("_truth") or {}),
                    )
                )
                payload = _perfect_ix_payload(entry["form"], entry.get("spec") or {})
                await _run(
                    {
                        "question": "[作答]",
                        "tutor_action": "interact",
                        "tutor_session_id": str(ts.id),
                        "tutor_interaction": {
                            "interaction_id": iid,
                            "form": entry["form"],
                            "payload": payload,
                        },
                    },
                    ctx,
                )
            assert len(forms_seen) >= 4, (
                f"同会话免打字形式不足 4 种，实际 {sorted(forms_seen)}；"
                f"stop={stop} phase={last_phase} stage={last_stage} "
                f"trace={trace[-6:]}——"
                "reading/planning/guiding 全程确定应答下决策表应至少切换 4 种形式"
            )


# ========== A9 物料级泄题拦截（find_leak 专项，逐物料） ==========


def _leak_chat(payload) -> object:
    raw = json.dumps(payload, ensure_ascii=False)

    async def _fn(messages, **kw):
        return raw

    return _fn


class TestA9MaterialLeakGuard:
    async def test_portrait_leak_blocks_restate(self):
        """portrait 画像含终答 → build_restate_spec 弃料（None）"""
        plan = _closeout_plan()
        chat = _leak_chat(
            {
                "known": "方程 x^2-2x-3=0",
                "goal": "求出最终结果 x=3",  # 含终答 x=3
                "first_move_guess": "先因式分解",
            }
        )
        spec = await ix_materials.build_restate_spec(
            chat, QUESTION, None, plan=plan, current_step=1
        )
        assert spec is None, "portrait 泄终答必须整体弃料"

    async def test_sequence_distractor_leak_dropped(self):
        """干扰卡文本泄题 → 单卡弃置（步骤卡保留）；步骤卡本身泄题 → 整体 None"""
        plan = _closeout_plan()
        steps = [
            {"assertion": "方程可分解为 $(x-3)(x+1)=0$", "reason": "十字相乘"},
            {"assertion": "两根为 $x=3$ 与 $x=-1$", "reason": "零乘积"},
        ]
        # 干扰卡泄终答（x=3 归一化后命中），步骤卡已剥公式不泄
        chat = _leak_chat(["其实最终答案就是 x=3，直接写上去"])
        spec = await ix_materials.build_sequence_spec(
            chat, QUESTION, steps, plan=plan, current_step=1, distractors=1
        )
        assert spec is not None
        ids = [c["id"] for c in spec["cards"]]
        assert ids == ["k1", "k2"], f"泄题干扰卡必须弃置，实际卡 {ids}"
        assert spec["_distractors"] == []

        # 整体泄题（终答命中步骤卡文本「零乘积」方法名）→ None
        # 三轮复审：公式型步骤卡改用 reason 方法名，卡面不再含断言原文
        chat2 = _leak_chat(["无关弯路"])
        spec2 = await ix_materials.build_sequence_spec(
            chat2,
            QUESTION,
            steps,
            plan={**plan, "final_answer": "零乘积"},
            current_step=1,
            distractors=1,
        )
        assert spec2 is None, "步骤卡含终答 → 整体弃料"

    async def test_errorhunt_wrong_solution_leak_blocks(self):
        """errorhunt 错解行含终答 → 弃料（None）"""
        plan = _closeout_plan()
        chat = _leak_chat(
            {
                "lines": [
                    {"latex": "2x^2 = 10", "text": "移项"},
                    {"latex": "x^2 = 5", "text": "两边除以 2，所以答案是 x=3"},  # 泄终答
                    {"latex": "x = \\sqrt{5}", "text": "开方"},
                ],
                "bad_line_index": 1,
                "cause_options": [
                    {"text": "除法漏乘", "misconception": "calculation", "correct": True},
                    {"text": "开方漏负", "correct": False},
                ],
            }
        )
        spec = await ix_materials.build_errorhunt_spec(
            chat, question=QUESTION, plan=plan, current_step=1
        )
        assert spec is None, "错解行泄终答必须弃料"

    async def test_selfex_options_leak_blocks(self):
        """selfex 选项含终答 → 弃料（None）"""
        plan = _closeout_plan()
        chat = _leak_chat(
            {
                "stem": "为什么这一步要讨论符号？",
                "options": [
                    {"text": "因为答案是 x=3", "correct": True},  # 泄终答
                    {"text": "没有为什么", "correct": False},
                ],
            }
        )
        spec = await ix_materials.build_selfex_spec(
            chat, question_stem=QUESTION, plan=plan, current_step=1
        )
        assert spec is None, "selfex 选项泄终答必须弃料"

    async def test_teacher_stuck_material_leak_blocks(self):
        """教师卡壳物料泄题（错因选项带终答）→ _parse_errorhunt 拦截 → 降级链路"""
        plan = _closeout_plan()
        leaky = _stuck_payload("从 2x^2 - 3 = 7 接着算")
        # 把终答塞进 cause_options 文本（blob 检查覆盖 lines+causes）
        leaky["cause_options"][0]["text"] = "因为最终答案 x=3 才对"
        calls = {"n": 0}

        async def chat(messages, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return json.dumps(leaky, ensure_ascii=False)
            # 降级普通 errorhunt 返回干净物料
            return json.dumps(
                {
                    "lines": [
                        {"latex": "2x^2 = 10", "text": "移项"},
                        {"latex": "x^2 = 5", "text": "两边除以 2"},
                        {"latex": "x = \\sqrt{5}", "text": "开方"},
                    ],
                    "bad_line_index": 0,
                    "cause_options": [
                        {"text": "移项漏乘系数", "misconception": "calculation", "correct": True},
                        {"text": "开方漏负根", "correct": False},
                    ],
                },
                ensure_ascii=False,
            )

        spec = await ix_materials.build_errorhunt_spec(
            chat,
            question=QUESTION,
            plan=plan,
            current_step=1,
            mode="teacher_stuck",
            misconception="calculation",
            error_move="移项时符号弄反 2x^2 - 3 = 7",
            student_answer="2x^2 - 3 = 7",
        )
        # 卡壳物料泄题被拦 → 不返回 teacher_stuck；降级普通 errorhunt 干净成料
        assert spec is not None and spec.get("mode") == "conflict"
