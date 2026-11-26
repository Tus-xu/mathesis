"""T05 P1-3/P1-4/P1-8 回归：预览剥答案元数据、socratic_step 幂等、graded_form 遥测。

覆盖：
- 同 client_msg_id 重放 → 恰好一条 socratic_step 事件、一次掌握度写回；
- cmid 缺失 → 判定内容确定性回退键（同判定同键、重放不新增）；
- kp 未解析 → 事件照写 mastery_skipped=true，不调 _update_mastery；
- 事件插入撞唯一键（IntegrityError）→ 只回滚 savepoint，不抛出，session 仍可用；
- figure 预览载荷剥离帧 1 隐藏的答案性字段（function/triangle/sphere/conic），
  良性键保留，源对象不变；
- cloze 卡文本作答 → graded_form=free_text（不是最后下发的 cloze 卡）；
- _merge_meta_socratic 消费后 pop 内部下划线键，done.meta 不再泄漏。
"""

import uuid
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.exc import IntegrityError

from app.skills.socratic_solver.main import SocraticSolverExecutor

STEP = {
    "assertion": "$x=1$",
    "reason": "代入验证",
    "kp_code": "MATH-T05-KP",
    "scaffold_pos": 0,
}


# ---------------------------------------------------------------------------
# 轻量 fake AsyncSession：只用 record_step_outcome 触及的接口
# （no_autoflush / execute / add / flush / begin_nested）
# ---------------------------------------------------------------------------


class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _NoAutoflush:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeSavepoint:
    """模拟 SAVEPOINT：异常时只还原本 savepoint 覆盖的写集。"""

    def __init__(self, db):
        self.db = db
        self.snapshot = None

    async def __aenter__(self):
        self.db.savepoints_entered += 1
        self.snapshot = list(self.db.state)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.db.state = self.snapshot
            self.db.savepoints_rolled_back += 1
        else:
            self.db.savepoints_committed += 1
        return False


class _FakeDB:
    def __init__(self):
        # 事务内写集：("event", LearningEvent) / ("mastery", kp_code)
        self.state = []
        self.savepoints_entered = 0
        self.savepoints_committed = 0
        self.savepoints_rolled_back = 0
        self.mastery_calls = 0
        self.fail_next_flush = False
        self.executes = 0

    @property
    def no_autoflush(self):
        return _NoAutoflush()

    @property
    def events(self):
        return [obj for kind, obj in self.state if kind == "event"]

    @property
    def mastery_writes(self):
        return [obj for kind, obj in self.state if kind == "mastery"]

    def add(self, obj):
        self.state.append(("event", obj))

    async def flush(self):
        if self.fail_next_flush:
            self.fail_next_flush = False
            raise IntegrityError("INSERT learning_events", {}, Exception("duplicate key"))

    async def execute(self, stmt):
        self.executes += 1
        events = self.events
        return _FakeResult(events[0] if events else None)

    def begin_nested(self):
        return _FakeSavepoint(self)


def _session(*, plan_extra: dict | None = None) -> SimpleNamespace:
    plan = {
        "phase": "guiding",
        "steps": [dict(STEP)],
        "round_budget": {"step_no": 1, "used": 0, "limit": 8},
    }
    if plan_extra:
        plan.update(plan_extra)
    return SimpleNamespace(
        id=uuid.uuid4(),
        current_step=1,
        plan=plan,
        attempts_on_step=1,
    )


def _ctx(db: _FakeDB) -> SimpleNamespace:
    return SimpleNamespace(
        user_id=str(uuid.uuid4()),
        conversation_id=str(uuid.uuid4()),
        request_id="req-t05",
        db=db,
        rag=None,
    )


def _outcome_patches(db: _FakeDB, *, updated: bool = True):
    """record_step_outcome 的依赖挂点：掌握度 fake（可观测 savepoint 回滚）+ 画像失效。"""

    async def _fake_mastery(db_arg, user_id, kp_code, *, correct, hint_count=0, weight=1.0):
        db.mastery_calls += 1
        db.state.append(("mastery", kp_code))
        return updated

    return (
        patch("app.gateway.student_router._update_mastery", new=_fake_mastery),
        patch.object(SocraticSolverExecutor, "_invalidate_profile_cache", new=AsyncMock()),
    )


# ---------------------------------------------------------------------------
# P1-4：socratic_step 幂等 / savepoint 隔离
# ---------------------------------------------------------------------------


class TestStepOutcomeIdempotency:
    @pytest.mark.asyncio
    async def test_same_client_msg_id_replay_writes_one_event_and_one_mastery(self):
        db = _FakeDB()
        session = _session()
        ex = SocraticSolverExecutor()
        judge = {"error_move": "移项没变号", "evidence_quote": "x-1=2"}
        p1, p2 = _outcome_patches(db)
        with p1, p2:
            await ex.record_step_outcome(
                session, STEP, "wrong", judge, _ctx(db), client_msg_id="cmid-1"
            )
            await ex.record_step_outcome(
                session, STEP, "wrong", judge, _ctx(db), client_msg_id="cmid-1"
            )
        assert len(db.events) == 1, "同 cmid 重放不得新增第二条 socratic_step"
        ev = db.events[0]
        assert ev.event_type == "socratic_step"
        assert ev.idempotency_key == f"socratic_step:{session.id}:1:cmid-1"
        assert db.mastery_calls == 1, "重放不得二次写掌握度"
        assert db.savepoints_committed == 1

    @pytest.mark.asyncio
    async def test_missing_cmid_uses_deterministic_fallback_key(self):
        db = _FakeDB()
        session = _session()
        ex = SocraticSolverExecutor()
        judge = {"error_move": "漏了负号", "evidence_quote": "= -1"}
        p1, p2 = _outcome_patches(db)
        with p1, p2:
            await ex.record_step_outcome(session, STEP, "wrong", judge, _ctx(db))
            first_key = db.events[0].idempotency_key
            await ex.record_step_outcome(session, STEP, "wrong", judge, _ctx(db))
        assert "auto:" in first_key and "None" not in first_key
        assert len(db.events) == 1, "同判定的无 cmid 重放必须命中同键"
        assert db.events[0].idempotency_key == first_key
        assert db.mastery_calls == 1

    def test_deterministic_key_depends_on_verdict_and_evidence(self):
        session = _session()
        key = SocraticSolverExecutor._step_outcome_idempotency_key
        base = key(
            session,
            verdict="wrong",
            judge={"error_move": "e1"},
            interaction_form="free_text",
            client_msg_id=None,
        )
        same = key(
            session,
            verdict="wrong",
            judge={"error_move": "e1"},
            interaction_form="free_text",
            client_msg_id=None,
        )
        other_verdict = key(
            session,
            verdict="partial",
            judge={"error_move": "e1"},
            interaction_form="free_text",
            client_msg_id=None,
        )
        other_form = key(
            session,
            verdict="wrong",
            judge={"error_move": "e1"},
            interaction_form="cloze",
            client_msg_id=None,
        )
        assert base == same
        assert base != other_verdict
        assert base != other_form

    @pytest.mark.asyncio
    async def test_kp_less_outcome_still_writes_event_without_mastery(self):
        db = _FakeDB()
        session = _session()
        ex = SocraticSolverExecutor()
        step = {"assertion": "$x=1$", "reason": "代入验证", "scaffold_pos": 0}
        p1, p2 = _outcome_patches(db)
        with p1, p2:
            await ex.record_step_outcome(session, step, "partial", {}, _ctx(db))
        assert len(db.events) == 1, "kp 未解析也必须留 socratic_step（T05 P0-2）"
        ev = db.events[0]
        assert ev.payload["kp_code"] is None
        assert ev.payload["mastery_skipped"] is True
        assert db.mastery_calls == 0
        assert db.mastery_writes == []

    @pytest.mark.asyncio
    async def test_kp_resolved_but_missing_in_db_marks_mastery_skipped(self):
        db = _FakeDB()
        session = _session()
        ex = SocraticSolverExecutor()
        p1, p2 = _outcome_patches(db, updated=False)
        with p1, p2:
            await ex.record_step_outcome(session, STEP, "wrong", {}, _ctx(db))
        assert len(db.events) == 1
        # P2-3：kp_code 非空但 _update_mastery=False → 如实 mastery_skipped
        assert db.events[0].payload["mastery_skipped"] is True

    @pytest.mark.asyncio
    async def test_duplicate_insert_rolls_back_savepoint_and_session_stays_usable(self):
        db = _FakeDB()
        db.fail_next_flush = True
        session = _session()
        ex = SocraticSolverExecutor()
        p1, p2 = _outcome_patches(db)
        with p1, p2:
            # 不得抛出 IntegrityError（外层请求事务不能被一个重复事件拖垮）
            await ex.record_step_outcome(
                session, STEP, "wrong", {}, _ctx(db), client_msg_id="race"
            )
            assert db.savepoints_entered == 1
            assert db.savepoints_rolled_back == 1
            assert db.events == []
            # 掌握度写回与事件同 savepoint：回滚后写集为空
            assert db.mastery_writes == []
            assert db.mastery_calls == 1  # 调用发生过，但写回被 savepoint 回滚
            # savepoint 回滚后 session 未被污染，后续事件照常写入
            await ex.record_step_outcome(
                session, STEP, "wrong", {}, _ctx(db), client_msg_id="after-race"
            )
        assert len(db.events) == 1
        assert db.events[0].idempotency_key.endswith("after-race")


# ---------------------------------------------------------------------------
# P1-3：figure 预览剥答案元数据（copy-on-write）
# ---------------------------------------------------------------------------


class TestFigurePreviewStrip:
    def _safe(self, payload):
        return SocraticSolverExecutor._strip_figure_answer_metadata(payload)

    def test_function_preview_hides_asymptotes_keeps_ticks(self):
        payload = {
            "caption": "函数图像",
            "frames": [{"data_uri": "data:image/svg+xml;base64,AAA", "label": "坐标系与曲线"}],
            "figure_params": {
                "type": "function",
                "params": {
                    "curves": [{"expr": "x**2-2*x-3"}],
                    "x_range": [-3, 5],
                    "y_range": [-5, 6],
                    "ticks": {"x": 1, "y": 1},
                    "asymptotes": {"x": [1], "y": [0]},
                    "points": [{"x": -1, "y": 0, "label": "(-1,0)"}],
                },
            },
        }
        snapshot = deepcopy(payload)
        safe = self._safe(payload)
        params = safe["figure_params"]["params"]
        assert "asymptotes" not in params
        assert "points" not in params
        assert params["ticks"] == {"x": 1, "y": 1}
        assert safe["caption"] == "函数图像"
        assert safe["frames"] == payload["frames"]
        assert payload == snapshot, "源对象必须保持不变（copy-on-write）"

    def test_triangle_preview_hides_circumcircle_and_right_angle(self):
        payload = {
            "figure_params": {
                "type": "triangle2d",
                "size": [400, 300],
                "params": {
                    "points": {"A": [0, 0], "B": [3, 0], "C": [0, 4]},
                    "right_angle": "A",
                    "circumcircle": True,
                },
            }
        }
        snapshot = deepcopy(payload)
        safe = self._safe(payload)
        params = safe["figure_params"]["params"]
        assert "circumcircle" not in params
        assert "right_angle" not in params
        assert safe["figure_params"]["size"] == [400, 300]
        assert payload == snapshot

    def test_sphere_preview_hides_radius_and_scene_sphere_radius(self):
        payload = {
            "figure_params": {
                "type": "sphere",
                "params": {
                    "r": 2.598,
                    "center": [0, 0, 0],
                    "center_label": "O",
                    "solid": {"type": "cuboid", "params": {"a": 2, "b": 1, "h": 1}},
                },
            },
            "solid": {
                "solids": [
                    {
                        "kind": "polyhedron",
                        "vertices": [{"name": "A", "pos": [0, 0, 0]}],
                        "edges": [["A", "B"]],
                    },
                    {"kind": "sphere", "center": [0, 0, 0], "radius": 2.598},
                ]
            },
        }
        snapshot = deepcopy(payload)
        safe = self._safe(payload)
        params = safe["figure_params"]["params"]
        assert "r" not in params
        assert "center" not in params
        assert params["center_label"] == "O"
        # 内接几何体边长是题干已知信息，保留
        assert params["solid"]["params"] == {"a": 2, "b": 1, "h": 1}
        sphere_scene = safe["solid"]["solids"][1]
        assert sphere_scene["kind"] == "sphere"
        assert "radius" not in sphere_scene and "center" not in sphere_scene
        # 多面体场景不动
        assert safe["solid"]["solids"][0] == payload["solid"]["solids"][0]
        assert payload == snapshot

    def test_conic_preview_hides_aux_flags_keeps_curve(self):
        payload = {
            "figure_params": {
                "type": "conic",
                "params": {
                    "curve": "ellipse",
                    "a": 5,
                    "b": 3,
                    "show_aux": True,
                    "show_focal_radii": True,
                    "points": [{"t": 50, "label": "M"}],
                },
            }
        }
        snapshot = deepcopy(payload)
        safe = self._safe(payload)
        params = safe["figure_params"]["params"]
        assert "show_aux" not in params
        assert "show_focal_radii" not in params
        assert "points" not in params
        assert params["curve"] == "ellipse" and params["a"] == 5
        assert payload == snapshot

    def test_non_figure_payload_passes_through_unchanged(self):
        payload = {"frames": [], "caption": "无图元数据"}
        safe = self._safe(payload)
        assert safe == payload and safe is not payload


# ---------------------------------------------------------------------------
# P1-8：graded_form 指“实际判定形式”，不是最后下发的卡
# ---------------------------------------------------------------------------


class TestGradedFormTelemetry:
    @pytest.mark.asyncio
    async def test_cloze_card_answered_via_text_grades_as_free_text(self):
        """cloze 卡在面板外以 ChatInput 文本作答：interaction_form=None →
        判定形式 free_text，而不是 interaction_history[-1] 的 cloze。"""
        session = _session(
            plan_extra={
                "interaction_history": [
                    {
                        "form": "cloze",
                        "reason": "T14→transfer[cloze]",
                        "move": "transfer",
                        "step": 1,
                    }
                ]
            }
        )
        meta: dict = {}
        ex = SocraticSolverExecutor()

        async def _stub_on_wrong(*args, **kwargs):
            if False:  # pragma: no cover —— 仅作为空异步生成器
                yield {}

        async def _fake_progress_card(self, *args, **kwargs):
            return {"card_type": "socratic_progress"}

        with (
            patch.object(
                SocraticSolverExecutor,
                "_judge",
                new=AsyncMock(return_value=("wrong", {"misconception": "concept"})),
            ),
            patch.object(SocraticSolverExecutor, "_on_wrong", new=_stub_on_wrong),
            patch.object(SocraticSolverExecutor, "_progress_card", new=_fake_progress_card),
            patch("app.skills.socratic_solver.routing.route_turn", return_value=None),
        ):
            async for _ev in ex._on_attempt(session, "x=2", _ctx(_FakeDB()), meta):
                pass

        assert meta["_graded_form"] == "free_text"
        assert meta["graded_step_no"] == 1

    def test_merge_meta_pops_internal_keys_and_keeps_graded_step(self):
        ex = SocraticSolverExecutor()
        plan = {"steps": [dict(STEP)], "phase": "guiding"}
        meta = {
            "current_step": 2,
            "graded_step_no": 1,
            "_graded_form": "free_text",
            "_graded_form_reason": None,
            "verdict": "wrong",
        }
        ex._merge_meta_socratic(meta, plan, verdict="wrong")
        assert "_graded_form" not in meta, "内部下划线键不得进 done.meta（P2-6）"
        assert "_graded_form_reason" not in meta
        assert "graded_step_no" not in meta
        block = meta["socratic"]
        assert block["graded_step_no"] == 1
        assert block["graded_form"] == "free_text"
        assert block["form"] == "free_text"

    def test_merge_meta_omits_graded_fields_when_no_verdict_graded(self):
        ex = SocraticSolverExecutor()
        plan = {"steps": [dict(STEP)], "phase": "guiding"}
        meta = {"current_step": 1}
        ex._merge_meta_socratic(meta, plan, verdict=None)
        block = meta["socratic"]
        assert "graded_step_no" not in block
        assert "graded_form" not in block
