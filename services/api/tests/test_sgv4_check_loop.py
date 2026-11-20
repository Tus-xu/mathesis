"""V4 学后检验闭环测试（student-guided-solving-v4 DESIGN §7 / B15）

五段状态机（probe→teach→check→transfer→bridge）全链路：
1. probe 通过（根因证伪）→ detour passed + 回原步（T11）；
2. probe 失败 → teach 卡（citations/degraded + 注册 check_interaction，T12）；
3. 检验通过 → 平行迁移题下发（T14）；迁移前 current_step 冻结（A7）；
4. 迁移通过 → bridge 回原步 + 学情回流（T17）；迁移失败 → partial 证据回流 + bridge；
5. **检验未通过不放行**：无 DETOUR_BRIDGE_TEXT、detour.status≠passed、检验失败也写
   学情（correct_override=False, weight 0.3）（A6/§7.2）；
6. attempt_no≥2 检验再败 → detour failed（T16 KEEP 语义）。
交互作答统一走 tutor_action=interact（结构化判定通道）。
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.models.learning_event import LearningEvent
from app.skills.socratic_solver import ix_judge, policy, routing
from tests.test_socratic_solver import (
    MockLLM,
    _cards,
    _ctx,
    _db,
    _make_conv,
    _make_tutor_session,
    _make_user,
    _run,
    _tokens,
)


def _detour_plan(*, stage: str = "probing", attempt_no: int = 1, probe: bool = True) -> dict:
    """V4 五段 fixture：probe spec（binary）+ 检验物料 + 迁移段前置状态"""
    plan = {
        "phase": policy.PHASE_DETOUR,
        "steps": [
            {"assertion": "解得 $x=3$", "reason": "由因式分解", "kp_code": "MATH-SIM-QE-001"},
            {"assertion": "下一步", "reason": "r", "kp_code": "MATH-SIM-QE-001"},
        ],
        "round_budget": {"step_no": 1, "used": 2, "limit": 8},
        "detours": [
            {
                "detour_id": "dtv4",
                "kp_code": "MATH-SIM-FACTOR",
                "kp_name": "因式分解",
                "origin_step": 1,
                "status": "active",
                "rounds": 0,
                "attempt_no": attempt_no,
                "tried_kps": ["MATH-SIM-FACTOR"],
                "check_question": "分解 $x^2-5x+6$",
                "check_answer": "$(x-2)(x-3)$",
                "check_answer_hash": "abc",
                "worked_example": "示例：十字相乘……",
                "stage": stage,
                "check_rounds": 0,
                "form_used_cycle": [],
                "citations": [],
                "degraded": None,
                "probe": (
                    {
                        "form": "binary",
                        "question": "完全平方公式展开中间项是 $2ab$ 吗？",
                        "spec": {
                            "question": "完全平方公式展开中间项是 $2ab$ 吗？",
                            "options": [
                                {
                                    "id": "o1",
                                    "label": "是",
                                    "maps_to": {"misconception": "formula"},
                                },
                                {"id": "o2", "label": "不是"},
                            ],
                            "_correct": "o2",
                        },
                    }
                    if probe
                    else None
                ),
            }
        ],
        "interactions": {},
    }
    return plan


def _interact(interaction_id: str, form: str, payload: dict) -> dict:
    return {
        "question": "[作答]",
        "tutor_action": "interact",
        "tutor_interaction": {"interaction_id": interaction_id, "form": form, "payload": payload},
    }


class TestProbeSegment:
    async def test_probe_pass_bridges_back(self):
        """T11：probe 通过（根因证伪）→ detour passed + 回原步 + 档位收窄"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _detour_plan(stage="probing")
            plan["steps"][0]["scaffold_pos"] = 1
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="不应出现")
            # probe spec 注册（_issue_interaction 的登记键）；直接手动登记防伪窗口
            spec = plan["detours"][0]["probe"]["spec"]
            plan["interactions"]["ix_probe1"] = {
                "form": "binary",
                "move": "probe",
                "step": 0,
                "spec": spec,
            }
            events = await _run(
                _interact("ix_probe1", "binary", {"choice": "o2"}), _ctx(db, llm, user, conv)
            )
            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert (
                detour["status"] == "passed" and detour["probe_verdict"] == "pass"
            ), "probe 通过 → 根因证伪 → detour 终态 passed"
            assert ts.plan["phase"] == "guiding", "回原步继续引导"
            assert ts.plan["steps"][0]["scaffold_pos"] == 2, "档位 +1 收窄（T11）"
            assert ts.current_step == 1, "原题进度冻结（current_step 不动）"
            results = _cards(events, "socratic_detour_result")
            assert results and results[0]["status"] == "passed"

    async def test_probe_fail_issues_teach_card(self):
        """T12：probe 失败（根因证实）→ teach 卡（讲解+结构化检验），stage→checking"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _detour_plan(stage="probing")
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="不应出现")
            spec = plan["detours"][0]["probe"]["spec"]
            plan["interactions"]["ix_probe1"] = {
                "form": "binary",
                "move": "probe",
                "step": 0,
                "spec": spec,
            }
            events = await _run(
                _interact("ix_probe1", "binary", {"choice": "o1"}), _ctx(db, llm, user, conv)
            )
            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert (
                detour["probe_verdict"] == "fail" and detour["stage"] == "checking"
            ), "probe 失败 → 根因证实 → 进检验段"
            assert detour["status"] == "active", "probe 失败不结束 detour（继续 teach）"
            detour_cards = _cards(events, "socratic_detour")
            assert detour_cards, "teach 卡下发（worked_example + 检验交互）"
            assert detour_cards[0].get("worked_example"), "teach 内容（讲解区）"
            assert (
                detour_cards[0].get("check_interaction", {}).get("interaction_id")
            ), "检验交互注册 interaction_id（interact 结构化判定通道）"
            assert detour_cards[0].get("check_form") in (
                "cloze",
                "binary",
                "numline",
                "assemble",
            ), "检验形式一律结构化（free_text 已废除——A6 回归项）"


class TestCheckSegment:
    def _checking_plan(self) -> dict:
        plan = _detour_plan(stage="checking", probe=False)
        return plan

    async def test_check_wrong_no_bridge_and_writes_outcome(self):
        """A6：检验 wrong 后无 DETOUR_BRIDGE_TEXT、detour.status≠passed；
        §7.2：检验失败也写学情（correct_override=False, weight 0.3）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = self._checking_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            # 文本作答走 _judge（MockLLM 默认判 wrong——judge_fastpath False）
            llm = MockLLM(stream_text="不应出现")
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "不知道"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert detour["status"] == "active", "检验失败不放行（detour 仍 active）"
            assert detour["check_rounds"] == 1
            assert "回到原题" not in _tokens(events), "无 bridge 语（不放水）"
            assert not _cards(events, "socratic_detour_result"), "无 detour_result passed 卡"
            # 检验失败也写学情
            ev_rows = (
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
            assert ev_rows, "V4：检验失败分支也写 LearningEvent"
            payload = ev_rows[-1].payload or {}
            assert payload.get("kp_code") == "MATH-SIM-FACTOR"
            assert (
                payload.get("weight") is not None and abs(payload["weight"] - 0.3) < 0.05
            ), "检验语境权重 0.3（与通过对称——docstring 口径注）"

    async def test_check_correct_issues_transfer(self):
        """T14：检验通过 → 平行迁移题（同构不同数）；迁移前 current_step 冻结（A7）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = self._checking_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            transfer_payload = json.dumps(
                {"question": "分解 $x^2-7x+12$", "answer": "$(x-3)(x-4)$"}, ensure_ascii=False
            )
            llm = MockLLM(
                chat_by_scene={"socratic_judge": ["不应对检验题调用 LLM 判答"]},
                stream_text="不应出现",
            )
            with (
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=True),  # 检验题文本答对快速通道
                ),
                patch(
                    "app.skills.socratic_solver.ix_materials.build_transfer_check_spec",
                    new=AsyncMock(return_value=json.loads(transfer_payload)),
                ),
            ):
                events = await _run({"question": "$(x-2)(x-3)$"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert detour["stage"] == "transferring", "检验通过 → 进迁移段"
            assert detour["status"] == "active", "迁移完成前 detour 不终态"
            assert ts.current_step == 1, "A7：迁移通过前 current_step 不变"
            ix_cards = _cards(events, "socratic_interaction")
            assert ix_cards and ix_cards[0]["form"] in (
                "cloze",
                "binary",
                "assemble",
                "numline",
            ), "迁移题为结构化交互（认知动作表选型）"
            assert not _cards(events, "socratic_detour_result"), "迁移前不发 bridge 卡"

    async def test_transfer_correct_bridges(self):
        """T17：迁移通过 → bridge 回原步断步继续 + 学情回流"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = self._checking_plan()
            plan["detours"][0]["stage"] = "transferring"
            plan["interactions"]["ix_tr1"] = {
                "form": "cloze",
                "move": "transfer",
                "step": 0,
                "spec": {
                    "body": "分解 $x^2-7x+12$",
                    "blanks": [{"id": "b1", "answer_kind": "expr"}],
                    "_answers": {"b1": "$(x-3)(x-4)$"},
                },
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="不应出现")
            events = await _run(
                _interact("ix_tr1", "cloze", {"blanks": {"b1": "$(x-3)(x-4)$"}}),
                _ctx(db, llm, user, conv),
            )
            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert (
                detour["status"] == "passed" and detour.get("transfer_done") is True
            ), "迁移通过 → detour passed + transfer_done"
            assert (
                ts.plan["phase"] == "guiding" and ts.current_step == 1
            ), "T17：bridge 回原步断步继续（current_step 不动、非整题重做）"
            assert "回到原题" in _tokens(events)
            ev_rows = (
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
            assert ev_rows and (ev_rows[-1].payload or {}).get("kp_code") == "MATH-SIM-FACTOR"

    async def test_transfer_fail_partial_evidence_then_bridge(self):
        """迁移失败 → partial 证据回 BKT（correct_override=False），直接 bridge
        （迁移是巩固不是第二道门——DESIGN §12.3 取舍如实声明）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = self._checking_plan()
            plan["detours"][0]["stage"] = "transferring"
            plan["interactions"]["ix_tr1"] = {
                "form": "cloze",
                "move": "transfer",
                "step": 0,
                "spec": {
                    "body": "分解 $x^2-7x+12$",
                    "blanks": [{"id": "b1", "answer_kind": "expr"}],
                    "_answers": {"b1": "$(x-3)(x-4)$"},
                },
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="不应出现")
            events = await _run(
                _interact("ix_tr1", "cloze", {"blanks": {"b1": "写错"}}),
                _ctx(db, llm, user, conv),
            )
            await db.refresh(ts)
            assert ts.plan["detours"][0]["status"] == "passed", "迁移失败也 bridge（防双门卡死）"
            assert "回到原题" in _tokens(events)
            ev_rows = (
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
            assert ev_rows and ev_rows[-1].payload.get("verdict") == "partial", "partial 证据回 BKT"


class TestCheckTerminal:
    async def test_bottom_attempt_no_fails_detour(self):
        """T16 KEEP：attempt_no≥2 检验再败 → detour failed + 强制档 3"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _detour_plan(stage="checking", attempt_no=2, probe=False)
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="不应出现")
            with patch(
                "app.skills.socratic_solver.mathcheck.judge_fastpath",
                new=AsyncMock(return_value=False),
            ):
                events = await _run({"question": "还是不会"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert detour["status"] == "failed"
            assert ts.plan["phase"] == "guiding"
            assert ts.plan["steps"][0]["scaffold_pos"] == 3, "链底失败 → 强制工作示例档"
            results = _cards(events, "socratic_detour_result")
            assert results and results[0]["status"] == "failed"

    async def test_check_rounds_two_ladder_up_reteach(self):
        """T16：check_rounds≥2（attempt_no=1）→ 阶梯升级（概念卡）+ 换形式再讲"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = _detour_plan(stage="checking", probe=False)
            plan["detours"][0]["check_rounds"] = 1  # 本轮失败后 =2
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            concept_payload = json.dumps(
                {"content_md": "十字相乘要点……", "citations_used": []}, ensure_ascii=False
            )
            llm = MockLLM(
                chat_by_scene={"socratic_concept": [concept_payload]}, stream_text="不应出现"
            )
            with (
                patch(
                    "app.services.kp_content.get_kp_teaching_content",
                    AsyncMock(
                        return_value={
                            "chunks": [],
                            "citations": [],
                            "chunks_block": "",
                            "degraded": True,
                            "why": "kb_no_hit",
                        }
                    ),
                ),
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=False),
                ),
            ):
                events = await _run({"question": "又错了"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert (
                detour["status"] == "active" and detour["check_rounds"] == 2
            ), "attempt_no=1 → 不 failed，阶梯升级后继续"
            concept_cards = _cards(events, "socratic_concept_card")
            assert concept_cards, "T16：L2 概念卡再讲"
            assert any(c.get("degraded") for c in concept_cards), "kb 未命中 → 降级声明显式"
            detour_cards = _cards(events, "socratic_detour")
            assert detour_cards, "换形式再讲（teach 卡重发）"


class TestJudgeIntegration:
    def test_binary_judge_via_gateway(self):
        """检验/probe 的 binary 判答走合并注册表（九字段同构进既有分流）"""
        spec = _detour_plan()["detours"][0]["probe"]["spec"]
        v = ix_judge.judge("binary", spec, {"choice": "o2"})
        assert v["verdict"] == "correct" and v["uptake"] == "absorbed"


class TestTransferSkippedAndTwin:
    """RC4 收口：A7 迁移段显式跳过 + A8 T9 同构不同数孪生题全流程"""

    async def test_transfer_build_fail_emits_transfer_skipped_card(self):
        """A7：迁移物料构建失败 → 显式 transfer_skipped 事件 +「迁移跳过」确认卡
        （kind=transfer_skip）→ 再 bridge（不再静默 fail-open 直桥；bridge 结果卡
        之前必有 transfer 段的显式声明卡；detour 终态仍 passed）"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = TestCheckSegment()._checking_plan()
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="不应出现")
            with (
                patch(
                    "app.skills.socratic_solver.mathcheck.judge_fastpath",
                    new=AsyncMock(return_value=True),
                ),
                patch(
                    "app.skills.socratic_solver.ix_materials.build_transfer_check_spec",
                    new=AsyncMock(return_value=None),  # LLM 迁移物料构建失败
                ),
            ):
                events = await _run({"question": "$(x-2)(x-3)$"}, _ctx(db, llm, user, conv))
            await db.refresh(ts)
            detour = ts.plan["detours"][0]
            assert detour["status"] == "passed", "检验已通过 → detour 终态 passed"
            assert detour.get("transfer_skipped") is True, "迁移段显式跳过声明落 detour"
            card_types = [
                ev["data"].get("card_type")
                for ev in events
                if ev.get("type") == "card" and isinstance(ev.get("data"), dict)
            ]
            confirms = _cards(events, "socratic_confirm")
            assert any(
                c.get("kind") == "transfer_skip" for c in confirms
            ), "A7：迁移跳过以 socratic_confirm 卡显式呈现（可点选）"
            assert "socratic_detour_result" in card_types, "bridge 结果卡存在"
            assert card_types.index("socratic_confirm") < card_types.index(
                "socratic_detour_result"
            ), "bridge 事件前存在 transfer 段显式声明卡（A7 事件序）"

    async def test_twin_full_flow_issues_deterministic_twin_and_returns(self):
        """A8：rt_twin → 确定性程序化换数孪生题下发（与原题不同数、过泄题检查）→
        结构化交互答对 → 回归原步重发交互卡（plan.twin.status=passed，不复用
        detour 状态机）。sympy 重算走 run_sandbox 真实沙箱（生产路径）；单测 patch
        其子进程（pytest 环境子进程沙箱不可用，sandbox 失败时生产路径诚实降级），
        patch 侧按采样点真实重算 3t²-2t+1 保持数学一致性。"""

        async def _fake_run_sandbox(code: str, timeout_ms: int | None = None) -> dict:
            import re as _re

            m = _re.search(r"\.subs\(x, (\d+)\)", code)
            t = int(m.group(1)) if m else 0
            return {"exec_status": "pass", "stdout": f"{3 * t * t - 2 * t + 1}\n"}

        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = {
                "phase": policy.PHASE_GUIDING,
                "steps": [
                    {
                        "assertion": "解得 $x=3$",
                        "reason": "由因式分解",
                        "kp_code": "MATH-SIM-QE-001",
                        "scaffold_pos": 2,
                    }
                ],
                "round_budget": {"step_no": 1, "used": 4, "limit": 8},
                "detours": [
                    {
                        "detour_id": "dtsrc",
                        "kp_code": "MATH-SIM-FACTOR",
                        "kp_name": "因式分解",
                        "origin_step": 1,
                        "status": "passed",
                        "check_question": "已知 $f(x)=3x^2-2x+1$，求 $f(2)$ 的值。",
                        "check_answer": "9",
                        "worked_example": "示例",
                        "stage": "bridged",
                        "check_rounds": 0,
                        "citations": [],
                        "degraded": None,
                        "probe": None,
                    }
                ],
                "interactions": {},
            }
            policy.ensure_state(plan)
            # 前置失败状态：stall=2（本轮 wrong 后 3）、ladder=3、同形式连败 2、本步已做过 detour
            node = routing.init_step_node(plan, 1, 0.3)
            node["stall_count"] = 2
            node["ladder"] = 3
            node["form_fail_streak"] = 2
            node["last_failed_form"] = "binary"  # 本轮 binary 再败 → streak 3，T9 命中
            # 注册一张 binary 交互卡并答错 → verdict=wrong 触发 route_turn
            # （错误选项不带 maps_to——no_penalty 的 Z1 误解辨析分支会短路 route_turn）
            wrong_spec = {
                "question": "这一步的方向对吗？",
                "options": [
                    {"id": "o1", "label": "对"},
                    {"id": "o2", "label": "不对"},
                ],
                "_correct": "o2",
            }
            plan["interactions"]["ix_w0"] = {
                "form": "binary",
                "move": "probe_cause",
                "step": 1,
                "spec": wrong_spec,
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="不应出现")
            with patch(
                "app.providers.sandbox.run_sandbox",
                new=AsyncMock(side_effect=_fake_run_sandbox),
            ):
                events = await _run(
                    _interact("ix_w0", "binary", {"choice": "o1"}), _ctx(db, llm, user, conv)
                )
            await db.refresh(ts)
            twin = (ts.plan or {}).get("twin")
            assert twin and twin.get("status") == "active", "rt_twin → 孪生题下发并激活"
            assert ts.plan["phase"] == "guiding", "孪生题不复用 detour 状态机（不进 detour phase）"
            # 「与原题不同数」断言：采样点不在原题数字集合；答案 ≠ 原答案
            src_nums = {"3", "2", "1", "9", "-2"}
            assert str(twin.get("sample_point")) not in src_nums, "换数采样点避开原题全部数字"
            assert str(twin.get("answer")) != "9", "孪生题答案与原题不同"
            twin_cards = _cards(events, "socratic_interaction")
            assert twin_cards and twin_cards[0]["form"] == "cloze", "孪生题以结构化 cloze 卡下发"
            # ---- 第二步：交互答对孪生题 → 回归原步重发交互卡 ----
            twin_answer = str(twin["answer"])
            llm2 = MockLLM(stream_text="不应出现")
            events2 = await _run(
                _interact(str(twin["interaction_id"]), "cloze", {"blanks": {"b1": twin_answer}}),
                _ctx(db, llm2, user, conv),
            )
            await db.refresh(ts)
            twin = (ts.plan or {}).get("twin")
            assert twin and twin.get("status") == "passed", "孪生题答对 → passed"
            assert ts.current_step == 1, "回归原步（current_step 不动）"
            back_cards = _cards(events2, "socratic_interaction")
            assert back_cards, "回归后重发原步交互卡（完整交互后回归）"

    async def test_twin_unavailable_degrades_with_nudge_card(self):
        """A8 降级：detour 检验题不可换数（非求值形态）→ 诚实降级文本 + nudge 卡，
        绝不静默冒充换数、也不回落完整 detour 状态机"""
        async with _db() as db:
            user = await _make_user(db)
            conv = await _make_conv(db, user)
            plan = {
                "phase": policy.PHASE_GUIDING,
                "steps": [{"assertion": "解得 $x=3$", "reason": "r", "kp_code": "MATH-SIM-QE-001"}],
                "detours": [
                    {
                        "detour_id": "dtsrc",
                        "kp_code": "MATH-SIM-FACTOR",
                        "kp_name": "因式分解",
                        "origin_step": 1,
                        "status": "passed",
                        "check_question": "分解 $x^2-5x+6$",
                        "check_answer": "$(x-2)(x-3)$",
                        "worked_example": "示例",
                        "stage": "bridged",
                        "check_rounds": 0,
                        "citations": [],
                        "degraded": None,
                        "probe": None,
                    }
                ],
                "interactions": {},
            }
            policy.ensure_state(plan)
            node = routing.init_step_node(plan, 1, 0.3)
            node["stall_count"] = 2
            node["ladder"] = 3
            node["form_fail_streak"] = 2
            node["last_failed_form"] = "binary"  # 本轮 binary 再败 → streak 3，T9 命中
            wrong_spec = {
                "question": "这一步的方向对吗？",
                "options": [{"id": "o1", "label": "对"}, {"id": "o2", "label": "不对"}],
                "_correct": "o2",
            }
            plan["interactions"]["ix_w0"] = {
                "form": "binary",
                "move": "probe_cause",
                "step": 1,
                "spec": wrong_spec,
            }
            ts = await _make_tutor_session(db, user, conv, plan=plan, current_step=1)
            llm = MockLLM(stream_text="不应出现")
            events = await _run(
                _interact("ix_w0", "binary", {"choice": "o1"}), _ctx(db, llm, user, conv)
            )
            await db.refresh(ts)
            twin = (ts.plan or {}).get("twin")
            assert not (twin and twin.get("status") == "active"), "不可换数形态不下发孪生题"
            nudges = _cards(events, "socratic_nudge")
            assert nudges, "降级回合以 nudge 卡收尾（无卡回合=0）"
