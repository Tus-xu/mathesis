"""学生端工具协议与注册表（计划 Task 3）。

覆盖：

- 未知工具 ``get`` 返回 ``None``（不是异常）；
- 注册 / 重复注册；
- ``all_schemas`` 输出 OpenAI function schema，且 ``kind="internal"`` 不暴露；
- 复用 :class:`app.butler.policy.PolicyGate` 做角色 / 场景 / 风险检查；
- ``kind="write"`` 且需要确认、未确认时被拒绝（稳定错误码 + 原因）。
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from pydantic import BaseModel

from app.agent.contracts import ActorContext
from app.agent.tools.base import StudentToolRegistry, ToolResult
from app.agent.tools.catalog import build_default_registry
from app.butler.policy import (
    ERROR_CONFIRMATION_REQUIRED,
    ERROR_ROLE_DENIED,
    ERROR_UNKNOWN_TOOL,
)


class EchoArgs(BaseModel):
    query: str = "x"


def _ctx(role: str = "student", workspace: str = "solve") -> ActorContext:
    return ActorContext(
        user_id="u-1",
        role=role,
        workspace=workspace,
        conversation_id="c-1",
        engine="student_agent",
        trace_id="t-1",
    )


class ReadTool:
    name = "problem.inspect"
    kind = "read"
    requires_confirmation = False
    description = "Inspect the current problem."
    input_schema = EchoArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        return ToolResult(status="completed", data={"query": getattr(args, "query", "")})


class WriteTool:
    name = "error.save"
    kind = "write"
    requires_confirmation = True
    description = "Save an error record (needs confirmation)."
    input_schema = EchoArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        return ToolResult(status="pending", data={})


class InternalTool:
    name = "learning.record_evidence"
    kind = "internal"
    requires_confirmation = False
    description = "Emit one learning evidence event."
    input_schema = EchoArgs

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        return ToolResult(status="completed", data={})


class TeacherOnlyTool:
    name = "teacher.only"
    kind = "read"
    requires_confirmation = False
    description = "Only teachers may use this."
    input_schema = EchoArgs
    allowed_roles = frozenset({"teacher"})

    async def run(self, ctx: ActorContext, args: BaseModel, db: object) -> ToolResult:
        return ToolResult(status="completed", data={})


def test_tool_result_shape():
    result = ToolResult(status="completed", data={"a": 1}, citation=[{"id": "c"}])
    assert result.status == "completed"
    assert result.data == {"a": 1}
    assert result.cards == []
    assert result.citation == [{"id": "c"}]
    assert result.error is None
    assert result.object_ref is None


def test_registry_get_unknown_returns_none():
    registry = StudentToolRegistry()
    assert registry.get("nope") is None


def test_registry_register_get_and_duplicate():
    registry = StudentToolRegistry()
    tool = ReadTool()
    registry.register(tool)
    assert registry.get("problem.inspect") is tool
    assert registry.names() == frozenset({"problem.inspect"})
    with pytest.raises(ValueError):
        registry.register(ReadTool())


def test_all_schemas_is_openai_function_schema_and_hides_internal():
    registry = StudentToolRegistry()
    registry.register(ReadTool())
    registry.register(WriteTool())
    registry.register(InternalTool())

    schemas = registry.all_schemas()
    by_name = {item["function"]["name"]: item for item in schemas}

    assert set(by_name) == {"problem.inspect", "error.save"}
    assert "learning.record_evidence" not in by_name
    for item in schemas:
        assert item["type"] == "function"
        assert item["function"]["description"]
        params = item["function"]["parameters"]
        assert params["type"] == "object"
        assert "query" in params["properties"]


def test_all_schemas_is_sorted_by_name():
    registry = StudentToolRegistry()
    registry.register(WriteTool())
    registry.register(ReadTool())
    assert [s["function"]["name"] for s in registry.all_schemas()] == [
        "error.save",
        "problem.inspect",
    ]


def test_policy_denies_unconfirmed_write_with_reason():
    registry = StudentToolRegistry()
    registry.register(WriteTool())

    decision = registry.evaluate("error.save", _ctx(), args=None, confirmed=False)

    assert decision.allowed is False
    assert decision.error_code == ERROR_CONFIRMATION_REQUIRED
    assert decision.blocked_tool == "error.save"
    assert decision.message


def test_policy_allows_confirmed_write():
    registry = StudentToolRegistry()
    registry.register(WriteTool())

    decision = registry.evaluate("error.save", _ctx(), args=None, confirmed=True)

    assert decision.allowed is True
    assert decision.error_code is None


def test_policy_allows_read_without_confirmation():
    registry = StudentToolRegistry()
    registry.register(ReadTool())

    decision = registry.evaluate("problem.inspect", _ctx(), args=None)

    assert decision.allowed is True


def test_write_kind_always_requires_confirmation_even_if_misdeclared():
    class ForgotConfirmationTool(WriteTool):
        name = "error.save.forgot"
        requires_confirmation = False

    registry = StudentToolRegistry()
    registry.register(ForgotConfirmationTool())

    decision = registry.evaluate("error.save.forgot", _ctx(), args=None, confirmed=False)

    assert decision.allowed is False
    assert decision.error_code == ERROR_CONFIRMATION_REQUIRED


def test_policy_denies_disallowed_risk():
    class ExternalTool(ReadTool):
        name = "remote.search"
        risk = "external"

    registry = StudentToolRegistry()
    registry.register(ExternalTool())

    decision = registry.evaluate("remote.search", _ctx(), args=None)

    assert decision.allowed is False
    assert decision.error_code == "risk_denied"


def test_policy_denies_role_not_allowed():
    registry = StudentToolRegistry()
    registry.register(TeacherOnlyTool())

    decision = registry.evaluate("teacher.only", _ctx(role="student"))

    assert decision.allowed is False
    assert decision.error_code == ERROR_ROLE_DENIED


def test_policy_unknown_tool_is_denied():
    registry = StudentToolRegistry()
    decision = registry.evaluate("nope", _ctx())
    assert decision.allowed is False
    assert decision.error_code == ERROR_UNKNOWN_TOOL


def test_policy_invalid_arguments_are_denied():
    class StrictArgs(BaseModel):
        query: str

    class StrictTool(ReadTool):
        name = "strict.tool"
        input_schema = StrictArgs

    registry = StudentToolRegistry()
    registry.register(StrictTool())

    decision = registry.evaluate("strict.tool", _ctx(), args={})

    assert decision.allowed is False
    assert decision.error_code == "invalid_arguments"


def test_default_registry_builder_accepts_tools_and_hides_internal():
    registry = build_default_registry(tools=[ReadTool(), InternalTool()])
    assert isinstance(registry, StudentToolRegistry)
    assert registry.get("problem.inspect") is not None
    assert [s["function"]["name"] for s in registry.all_schemas()] == ["problem.inspect"]


def test_default_registry_builder_without_tools_uses_default_catalog():
    # Task 5 起 DEFAULT_TOOLS 内置三个只读工具；Task 6 追加写工具 error.save；
    # Task 7 追加 internal 工具 learning.record_evidence（模型不可见）；
    # Task 8 追加委托工具 tutor.start / tutor.continue（kind=read）；
    # Task 14 追加任务工具 classroom.create（kind=task）与占位 lesson.deck.generate。
    registry = build_default_registry()
    assert isinstance(registry, StudentToolRegistry)
    assert registry.names() == frozenset(
        {
            "error.save",
            "learner.get_profile",
            "knowledge.retrieve",
            "knowledge.prerequisites",
            "problem.inspect",
            "practice.generate_variant",
            "learning.record_evidence",
            "tutor.start",
            "tutor.continue",
            "classroom.create",
            "lesson.deck.generate",
            "platform.open_page",
            "video.recommend",
        }
    )


def test_tool_run_is_async_callable():
    registry = StudentToolRegistry()
    tool = ReadTool()
    registry.register(tool)
    result = asyncio.run(tool.run(_ctx(), EchoArgs(), object()))  # type: ignore[arg-type]
    assert result.status == "completed"


# ===================================================================== #
#  Task 5：只读工具（learner / knowledge / problem）
# ===================================================================== #


def test_default_catalog_registers_readonly_tools():
    """默认目录注册三个只读工具（kind=read）+ 写工具 error.save（kind=write），按名排序。

    另含 Task 7 的 internal 工具 learning.record_evidence：注册到目录但**不出现在**
    模型工具目录（``all_schemas``）中。
    """
    registry = build_default_registry()

    assert registry.names() == frozenset(
        {
            "error.save",
            "learner.get_profile",
            "knowledge.retrieve",
            "knowledge.prerequisites",
            "problem.inspect",
            "practice.generate_variant",
            "learning.record_evidence",
            "tutor.start",
            "tutor.continue",
            "classroom.create",
            "lesson.deck.generate",
            "platform.open_page",
            "video.recommend",
        }
    )
    schemas = registry.all_schemas()
    assert [s["function"]["name"] for s in schemas] == [
        "classroom.create",
        "error.save",
        "knowledge.prerequisites",
        "knowledge.retrieve",
        "learner.get_profile",
        "lesson.deck.generate",
        "platform.open_page",
        "practice.generate_variant",
        "problem.inspect",
        "tutor.continue",
        "tutor.start",
        "video.recommend",
    ]
    for name in ("learner.get_profile", "knowledge.retrieve", "problem.inspect"):
        tool = registry.get(name)
        assert tool is not None
        assert tool.kind == "read"
        assert tool.requires_confirmation is False

    write_tool = registry.get("error.save")
    assert write_tool is not None
    assert write_tool.kind == "write"
    assert write_tool.requires_confirmation is True

    internal_tool = registry.get("learning.record_evidence")
    assert internal_tool is not None
    assert internal_tool.kind == "internal"
    assert "learning.record_evidence" not in {s["function"]["name"] for s in schemas}


class _FakeRAGResult:
    def __init__(self, chunks, *, answerable=True, refuse_reason=""):
        self.chunks = chunks
        self.answerable = answerable
        self.refuse_reason = refuse_reason


class _FakePipeline:
    def __init__(self, result):
        self.result = result
        self.calls: list[dict] = []

    async def retrieve(self, query, **kwargs):
        self.calls.append({"query": query, **kwargs})
        return self.result


def test_knowledge_retrieve_passes_user_allowlist_and_scope(monkeypatch):
    """knowledge.retrieve 调 RAGPipeline.retrieve 时必须带 user_id allowlist + scope=student。"""
    from app.agent.tools import knowledge as knowledge_mod
    from app.kernel.rag import ScoredChunk

    chunk = ScoredChunk(
        chunk_id="c1",
        doc_id="d1",
        content="集合的概念",
        doc_title="必修一",
        score=0.9,
        raw_score=0.9,
        meta={"section": "1.1"},
    )
    fake = _FakePipeline(_FakeRAGResult([chunk]))
    monkeypatch.setattr(knowledge_mod, "get_rag_pipeline", lambda: fake)

    tool = knowledge_mod.KnowledgeRetrieve()
    result = asyncio.run(
        tool.run(_ctx(), knowledge_mod.KnowledgeRetrieveArgs(query="集合"), object())  # type: ignore[arg-type]
    )

    assert fake.calls, "pipeline.retrieve 必须被调用"
    call = fake.calls[0]
    assert "集合" in call["query"]  # 经 guided_v4 组装（题意/学生问题前缀）
    assert call["scope"] == "student"
    assert call["uploader_allowlist"] == ["u-1"]
    assert result.status == "completed"
    assert result.data["answerable"] is True
    assert result.data["chunks"][0]["chunk_id"] == "c1"
    assert result.data["sources"][0]["doc_id"] == "d1"
    assert result.citation[0]["chunk_id"] == "c1"


def test_knowledge_retrieve_not_answerable_returns_empty_chunks(monkeypatch):
    from app.agent.tools import knowledge as knowledge_mod

    fake = _FakePipeline(_FakeRAGResult([], answerable=False, refuse_reason="no_knowledge"))
    monkeypatch.setattr(knowledge_mod, "get_rag_pipeline", lambda: fake)

    tool = knowledge_mod.KnowledgeRetrieve()
    result = asyncio.run(
        tool.run(_ctx(), knowledge_mod.KnowledgeRetrieveArgs(query="不存在"), object())  # type: ignore[arg-type]
    )

    assert result.status == "completed"
    assert result.data["chunks"] == []
    assert result.data["answerable"] is False
    assert result.citation == []


def test_learner_get_profile_returns_snapshot(monkeypatch):
    from app.agent.tools import learner as learner_mod

    class _FakeSvc:
        async def build_profile_card(self, db, user_id, *, role="student", **kwargs):
            assert user_id == "u-1"
            assert role == "student"
            return {
                "grade": "高二",
                "level": "L3",
                "mastery_avg": 0.62,
                "weak_top3": [{"name": "函数", "mastery": 0.4, "error_count": 2}],
                "error_total": 5,
            }

    monkeypatch.setattr(learner_mod, "get_learning_profile_service", lambda: _FakeSvc())

    tool = learner_mod.LearnerGetProfile()
    result = asyncio.run(
        tool.run(_ctx(), learner_mod.LearnerGetProfileArgs(), object())  # type: ignore[arg-type]
    )

    assert result.status == "completed"
    assert result.data["available"] is True
    assert result.data["mastery_avg"] == 0.62
    assert result.data["weak_top3"][0]["name"] == "函数"


def test_learner_get_profile_no_data_is_explicit(monkeypatch):
    from app.agent.tools import learner as learner_mod

    class _EmptySvc:
        async def build_profile_card(self, db, user_id, *, role="student", **kwargs):
            return None

    monkeypatch.setattr(learner_mod, "get_learning_profile_service", lambda: _EmptySvc())

    tool = learner_mod.LearnerGetProfile()
    result = asyncio.run(
        tool.run(_ctx(), learner_mod.LearnerGetProfileArgs(), object())  # type: ignore[arg-type]
    )

    assert result.status == "completed"
    assert result.data == {"available": False}


def test_problem_inspect_invalid_id_is_not_found():
    """非法 problem_id 不查库、不抛异常，明确返回 found=False（不回显任何题干）。"""
    from app.agent.tools import problem as problem_mod

    tool = problem_mod.ProblemInspect()
    result = asyncio.run(
        tool.run(_ctx(), problem_mod.ProblemInspectArgs(problem_id="not-a-uuid"), object())  # type: ignore[arg-type]
    )

    assert result.status == "completed"
    assert result.data["found"] is False
    assert result.data["problem_text"] == ""
    assert result.data["image_ids"] == []


# ===================================================================== #
#  Task 7：internal 工具 learning.record_evidence
#  （仅经 LearningEventBus.emit 单一入口写；kind=internal 不进模型目录）
# ===================================================================== #


def _evidence_ctx(user_id: str, conversation_id: str = "c-evidence") -> ActorContext:
    return ActorContext(
        user_id=user_id,
        role="student",
        workspace="solve",
        conversation_id=conversation_id,
        engine="student_agent",
        trace_id="t-evidence",
    )


async def _make_user() -> uuid.UUID:
    from app.models.database import async_session_factory
    from app.models.user import User

    async with async_session_factory() as s:
        u = User(phone=f"13{uuid.uuid4().int % 100000000:08d}", nickname="")
        s.add(u)
        await s.commit()
        return u.id


async def _count_learning_events(user_id: uuid.UUID, idempotency_key: str | None = None) -> int:
    from sqlalchemy import func, select

    from app.models.database import async_session_factory
    from app.models.learning_event import LearningEvent

    async with async_session_factory() as s:
        stmt = (
            select(func.count()).select_from(LearningEvent).where(LearningEvent.user_id == user_id)
        )
        if idempotency_key is not None:
            stmt = stmt.where(LearningEvent.idempotency_key == idempotency_key)
        return int(await s.scalar(stmt))


def test_learning_record_evidence_is_internal_and_declared():
    """工具声明契约：kind=internal、无需确认、有输入模型。"""
    from app.agent.tools import learning as learning_mod

    tool = learning_mod.LearningRecordEvidence()
    assert tool.name == "learning.record_evidence"
    assert tool.kind == "internal"
    assert tool.requires_confirmation is False
    assert issubclass(tool.input_schema, BaseModel)


def test_evidence_idempotency_key_is_stable_and_content_sensitive():
    """同一证据 → 幂等键稳定；不同证据 → 不同键。"""
    from app.agent.tools import learning as learning_mod

    ctx = _evidence_ctx("11111111-1111-1111-1111-111111111111")
    same_a = learning_mod.LearningRecordEvidenceArgs(
        event_type="agent_evidence", source_id="p-1", payload={"x": 1}, client_msg_id="m-1"
    )
    same_b = learning_mod.LearningRecordEvidenceArgs(
        event_type="agent_evidence", source_id="p-1", payload={"x": 1}, client_msg_id="m-1"
    )
    other = learning_mod.LearningRecordEvidenceArgs(
        event_type="agent_evidence", source_id="p-1", payload={"x": 2}, client_msg_id="m-1"
    )

    k1 = learning_mod.build_evidence_idempotency_key(ctx, same_a)
    k2 = learning_mod.build_evidence_idempotency_key(ctx, same_b)
    k3 = learning_mod.build_evidence_idempotency_key(ctx, other)

    assert k1 == k2  # 稳定
    assert len(k1) == 64  # sha256 hex
    assert k1 != k3  # 内容不同 → 不同证据


async def test_learning_record_evidence_emits_exactly_once_via_event_bus(monkeypatch):
    """单次提交只经 LearningEventBus.emit 写一次，落一条 learning_events。"""
    from app.agent.tools import learning as learning_mod
    from app.butler.event_bus import LearningEventBus

    uid = await _make_user()
    ctx = _evidence_ctx(str(uid), "conv-emit-once")
    tool = learning_mod.LearningRecordEvidence()
    args = learning_mod.LearningRecordEvidenceArgs(
        event_type="agent_evidence",
        source_type="student_agent",
        source_id="p-emit",
        payload={"hint_level": 2, "kp_code": "BK-001"},
        client_msg_id="msg-emit-once",
    )

    calls: list[dict] = []
    orig_emit = LearningEventBus.emit

    async def _spy(self, db, **kwargs):
        calls.append(kwargs)
        return await orig_emit(self, db, **kwargs)

    monkeypatch.setattr(LearningEventBus, "emit", _spy)

    result = await tool.run(ctx, args, None)  # type: ignore[arg-type]

    # 单一入口：只 emit 一次，且参数正确
    assert len(calls) == 1
    assert calls[0]["event_type"] == "agent_evidence"
    assert calls[0]["source_type"] == "student_agent"
    assert calls[0]["user_id"] == uid
    assert calls[0]["idempotency_key"] == learning_mod.build_evidence_idempotency_key(ctx, args)

    assert result.status == "completed"
    assert result.data["deduped"] is False
    assert result.data["event_id"]
    assert await _count_learning_events(uid) == 1


async def test_learning_record_evidence_is_idempotent_for_same_evidence(monkeypatch):
    """同一证据重复提交不新增：第二次 emit 命中幂等键 → 不落新行。"""
    from app.agent.tools import learning as learning_mod

    uid = await _make_user()
    ctx = _evidence_ctx(str(uid), "conv-evidence-idem")
    tool = learning_mod.LearningRecordEvidence()
    args = learning_mod.LearningRecordEvidenceArgs(
        event_type="agent_evidence",
        source_id="p-idem",
        payload={"hint_level": 1},
        client_msg_id="msg-idem",
    )

    first = await tool.run(ctx, args, None)  # type: ignore[arg-type]
    second = await tool.run(ctx, args, None)  # type: ignore[arg-type]

    assert first.status == "completed"
    assert second.status == "completed"
    assert first.data["deduped"] is False
    assert second.data["deduped"] is True

    key = learning_mod.build_evidence_idempotency_key(ctx, args)
    assert await _count_learning_events(uid) == 1
    assert await _count_learning_events(uid, key) == 1


async def test_learning_record_evidence_rejects_invalid_user_id():
    """非法 user_id 直接失败，不触库、不伪造事件。"""
    from app.agent.tools import learning as learning_mod

    tool = learning_mod.LearningRecordEvidence()
    result = await tool.run(
        _evidence_ctx("not-a-uuid"),
        learning_mod.LearningRecordEvidenceArgs(event_type="agent_evidence"),
        None,  # type: ignore[arg-type]
    )
    assert result.status == "failed"
    assert result.error


# ===================================================================== #
#  Task 8：tutor 委托工具 tutor.start / tutor.continue
#  （委托 socratic 轮次处理；只收集 card/figure/action/status，丢弃 _result_meta；
#   不 yield meta/done，不重复落 envelope）
# ===================================================================== #


class _FakeSocratic:
    """最小 fake socratic：按脚本 yield 事件，并记录被调用参数。"""

    def __init__(self, events):
        self._events = list(events)
        self.calls: list[dict] = []

    async def run(self, params, ctx):
        self.calls.append({"params": dict(params), "ctx": ctx})
        for event in self._events:
            yield event


def _patch_fake_socratic(monkeypatch, events):
    from app.agent.tools import tutor as tutor_mod

    fake = _FakeSocratic(events)
    monkeypatch.setattr(tutor_mod, "_get_socratic_executor", lambda: fake)
    return fake


def test_tutor_start_collects_card_events_and_drops_result_meta(monkeypatch):
    """fake socratic 返回 2 个 card 事件 + 1 个 _result_meta：cards 长度=2 且无 meta/done。"""
    from app.agent.tools import tutor as tutor_mod

    fake = _patch_fake_socratic(
        monkeypatch,
        [
            {"type": "card", "data": {"card_type": "socratic_start", "session_id": "ts-1"}},
            {"type": "card", "data": {"card_type": "reading_act1"}},
            {"type": "_result_meta", "data": {"skill": "socratic_solver"}},
        ],
    )

    tool = tutor_mod.TutorStart()
    result = asyncio.run(
        tool.run(_ctx(), tutor_mod.TutorStartArgs(question="解方程 x^2-2x-3=0"), object())  # type: ignore[arg-type]
    )

    assert result.status == "completed"
    assert len(result.cards) == 2
    forwarded_types = [c.get("type") for c in result.cards]
    assert forwarded_types == ["card", "card"]
    assert "_result_meta" not in forwarded_types
    assert all(c.get("type") not in ("meta", "done") for c in result.cards)
    # tutor_session_id 从 socratic_start 卡透传出来
    assert result.data["tutor_session_id"] == "ts-1"
    focus = result.data["focus"]
    assert focus is not None and focus["kind"] == "tutor_session" and focus["id"] == "ts-1"
    # 委托参数与身份上下文透传
    assert fake.calls and fake.calls[0]["params"]["question"] == "解方程 x^2-2x-3=0"
    assert fake.calls[0]["ctx"].user_id == "u-1"
    assert fake.calls[0]["ctx"].conversation_id == "c-1"


def test_tutor_start_requires_question():
    from app.agent.tools import tutor as tutor_mod

    tool = tutor_mod.TutorStart()
    result = asyncio.run(
        tool.run(_ctx(), tutor_mod.TutorStartArgs(question="   "), object())  # type: ignore[arg-type]
    )
    assert result.status == "failed"
    assert result.error


def test_tutor_continue_passes_session_id_and_action_and_collects_events(monkeypatch):
    """tutor.continue 透传 session_id/action；收集 card/figure/status，丢弃 _result_meta/token。"""
    from app.agent.tools import tutor as tutor_mod

    fake = _patch_fake_socratic(
        monkeypatch,
        [
            {"type": "card", "data": {"card_type": "step_feedback"}},
            {"type": "figure", "data": {"kind": "parabola"}},
            {"type": "status", "data": {"stage": "judging"}},
            {"type": "_result_meta", "data": {}},
            {"type": "token", "data": {"text": "不该被收集"}},
        ],
    )

    tool = tutor_mod.TutorContinue()
    result = asyncio.run(
        tool.run(
            _ctx(),
            tutor_mod.TutorContinueArgs(
                tutor_session_id="ts-9", tutor_action="hint", question="不会"
            ),
            object(),  # type: ignore[arg-type]
        )
    )

    assert result.status == "completed"
    assert [c.get("type") for c in result.cards] == ["card", "figure", "status"]
    assert "_result_meta" not in [c.get("type") for c in result.cards]
    assert result.data["tutor_session_id"] == "ts-9"
    assert fake.calls[0]["params"]["tutor_session_id"] == "ts-9"
    assert fake.calls[0]["params"]["tutor_action"] == "hint"


def test_tutor_delegate_failure_is_reported_not_raised(monkeypatch):
    """socratic 抛异常时如实 failed，不向外抛（不假成功）。"""
    from app.agent.tools import tutor as tutor_mod

    class _Boom:
        async def run(self, params, ctx):
            raise RuntimeError("engine down")
            yield  # pragma: no cover - 仅为 async generator

    monkeypatch.setattr(tutor_mod, "_get_socratic_executor", lambda: _Boom())

    tool = tutor_mod.TutorStart()
    result = asyncio.run(
        tool.run(_ctx(), tutor_mod.TutorStartArgs(question="任意题"), object())  # type: ignore[arg-type]
    )
    assert result.status == "failed"
    assert result.error and "engine down" in result.error


def test_tutor_tools_are_read_tools_in_catalog():
    """tutor.start / tutor.continue kind=read、无需确认，且进入默认目录模型可见 schema。"""
    from app.agent.tools import tutor as tutor_mod

    for cls in (tutor_mod.TutorStart, tutor_mod.TutorContinue):
        tool = cls()
        assert tool.kind == "read"
        assert tool.requires_confirmation is False

    registry = build_default_registry()
    names = {s["function"]["name"] for s in registry.all_schemas()}
    assert {"tutor.start", "tutor.continue"} <= names


# ===================================================================== #
#  Task 14：任务工具 classroom.create（P4）+ 占位 lesson.deck.generate
#  只调用现有 task_runner 机制（不新建队列）；无 course_id 出澄清卡；
#  绝不伪造 PPTX artifact。
# ===================================================================== #


def _db_ctx(user_id, *, conversation_id: str = "conv-classroom", trace_id: str = "t-classroom"):
    return ActorContext(
        user_id=str(user_id),
        role="student",
        workspace="solve",
        conversation_id=conversation_id,
        engine="student_agent",
        trace_id=trace_id,
    )


async def _make_course(user_id, *, title: str = "测试课程", status: str = "ready"):
    from app.models.course import Course
    from app.models.database import async_session_factory

    async with async_session_factory() as s:
        course = Course(user_id=user_id, title=title, transcript="字幕全文", status=status)
        s.add(course)
        await s.commit()
        return course.id


async def _get_task(task_id: str):
    from app.models.database import async_session_factory
    from app.models.task import Task

    async with async_session_factory() as s:
        return await s.get(Task, uuid.UUID(str(task_id)))


async def _count_tasks_for_user(user_id) -> int:
    from sqlalchemy import func, select

    from app.models.database import async_session_factory
    from app.models.task import Task

    async with async_session_factory() as s:
        return int(
            await s.scalar(select(func.count()).select_from(Task).where(Task.user_id == user_id))
        )


def _patch_spawn(monkeypatch):
    """拦截 task_runner.spawn，避免单测触发真实课堂生成后台任务。"""
    from app.services import task_runner

    spawned: list = []

    def _fake_spawn(task):
        spawned.append(task)

    monkeypatch.setattr(task_runner, "spawn", _fake_spawn)
    return spawned


def test_classroom_create_declared_as_task_tool_in_catalog():
    """ClassroomCreate：kind=task、requires_confirmation=True，进默认目录模型可见。"""
    from app.agent.tools import tasks as tasks_mod

    tool = tasks_mod.ClassroomCreate()
    assert tool.name == "classroom.create"
    assert tool.kind == "task"
    assert tool.requires_confirmation is True
    assert issubclass(tool.input_schema, BaseModel)

    registry = build_default_registry()
    assert registry.get("classroom.create") is not None
    names = {s["function"]["name"] for s in registry.all_schemas()}
    assert "classroom.create" in names


async def test_classroom_create_with_course_creates_real_task_and_returns_pending(monkeypatch):
    """有 course_id + 已确认 → 真实 Task 行（kind=classroom.session, queued）+ pending 回执。"""
    from app.agent.tools import tasks as tasks_mod

    uid = await _make_user()
    course_id = await _make_course(uid, title="高一函数")
    spawned = _patch_spawn(monkeypatch)

    tool = tasks_mod.ClassroomCreate()
    args = tasks_mod.ClassroomCreateArgs(
        course_id=str(course_id), topic="函数单调性", confirmed=True, client_msg_id="cmid-1"
    )
    result = await tool.run(_db_ctx(uid), args, None)  # type: ignore[arg-type]

    assert result.status == "pending"
    task_id = result.object_ref["task_id"]
    assert set(result.object_ref) == {"task_id"}

    task = await _get_task(task_id)
    assert task is not None
    assert task.kind == "classroom.session"
    assert task.status == "queued"
    assert str(task.user_id) == str(uid)
    assert task.payload["course_id"] == str(course_id)
    assert task.payload["topic"] == "函数单调性"

    # 真实任务真的被调度（现有机制）
    assert len(spawned) == 1 and str(spawned[0].id) == task_id

    # 绝不返回 PPTX artifact（本期不生成课件）
    assert "pptx" not in result.data
    assert "pptx" not in str(result.data).lower()
    assert "pptx" not in str(result.object_ref).lower()


async def test_classroom_create_is_idempotent_for_same_turn(monkeypatch):
    """同一 (会话, 用户消息) 重复调用命中同一任务，不重复下单。"""
    from app.agent.tools import tasks as tasks_mod

    uid = await _make_user()
    course_id = await _make_course(uid)
    spawned = _patch_spawn(monkeypatch)

    tool = tasks_mod.ClassroomCreate()
    args = tasks_mod.ClassroomCreateArgs(
        course_id=str(course_id), confirmed=True, client_msg_id="cmid-idem"
    )
    first = await tool.run(_db_ctx(uid), args, None)  # type: ignore[arg-type]
    second = await tool.run(_db_ctx(uid), args, None)  # type: ignore[arg-type]

    assert first.status == "pending" and second.status == "pending"
    assert first.object_ref["task_id"] == second.object_ref["task_id"]
    assert await _count_tasks_for_user(uid) == 1
    # 只有首次创建会 spawn，第二次命中已有行不再调度
    assert len(spawned) == 1


async def test_classroom_create_unconfirmed_returns_confirm_card_without_task(monkeypatch):
    """有 course_id 但未确认 → pending 确认卡，绝不创建任务。"""
    from app.agent.tools import tasks as tasks_mod

    uid = await _make_user()
    course_id = await _make_course(uid, title="高二导数")
    spawned = _patch_spawn(monkeypatch)

    tool = tasks_mod.ClassroomCreate()
    args = tasks_mod.ClassroomCreateArgs(
        course_id=str(course_id), topic="导数", confirmed=False, client_msg_id="cmid-u"
    )
    result = await tool.run(_db_ctx(uid), args, None)  # type: ignore[arg-type]

    assert result.status == "pending"
    assert result.data.get("requires_confirmation") is True
    assert result.cards and result.cards[0]["card_type"] == "classroom_create_confirm"
    assert await _count_tasks_for_user(uid) == 0
    assert spawned == []


async def test_classroom_create_without_course_lists_visible_courses(monkeypatch):
    """无 course_id → 列出该生可见课程出澄清卡，不建任务。"""
    from app.agent.tools import tasks as tasks_mod

    uid = await _make_user()
    course_id = await _make_course(uid, title="可见课程A")
    _patch_spawn(monkeypatch)

    tool = tasks_mod.ClassroomCreate()
    result = await tool.run(
        _db_ctx(uid), tasks_mod.ClassroomCreateArgs(course_id=None), None  # type: ignore[arg-type]
    )

    assert result.status == "pending"
    assert result.data.get("requires_clarification") is True
    listed = {c["course_id"] for c in result.data["courses"]}
    assert str(course_id) in listed
    assert result.cards and result.cards[0]["card_type"] == "classroom_create_clarify"
    assert await _count_tasks_for_user(uid) == 0


async def test_classroom_create_without_course_and_no_courses_fails_honestly(monkeypatch):
    """无 course_id 且该生无任何可见课程 → failed（诚实说明，不伪造任务）。"""
    from app.agent.tools import tasks as tasks_mod

    uid = await _make_user()  # 新用户，无课程、非任何班级成员
    _patch_spawn(monkeypatch)

    tool = tasks_mod.ClassroomCreate()
    result = await tool.run(
        _db_ctx(uid), tasks_mod.ClassroomCreateArgs(course_id=None), None  # type: ignore[arg-type]
    )

    assert result.status == "failed"
    assert result.error
    assert await _count_tasks_for_user(uid) == 0


async def test_classroom_create_invisible_course_is_denied(monkeypatch):
    """他人课程不可见 → failed，不创建任务（用户隔离）。"""
    from app.agent.tools import tasks as tasks_mod

    owner = await _make_user()
    intruder = await _make_user()
    course_id = await _make_course(owner)
    _patch_spawn(monkeypatch)

    tool = tasks_mod.ClassroomCreate()
    result = await tool.run(
        _db_ctx(intruder),
        tasks_mod.ClassroomCreateArgs(course_id=str(course_id), confirmed=True, client_msg_id="x"),
        None,  # type: ignore[arg-type]
    )

    assert result.status == "failed"
    assert result.error
    assert await _count_tasks_for_user(intruder) == 0


def test_lesson_deck_generate_returns_unavailable_without_pptx():
    """LessonDeckGenerate 占位：恒返回 unavailable，绝不伪造 PPTX artifact。"""
    from app.agent.tools import tasks as tasks_mod

    tool = tasks_mod.LessonDeckGenerate()
    assert tool.name == "lesson.deck.generate"
    assert tool.kind == "task"
    assert tool.requires_confirmation is True

    result = asyncio.run(
        tool.run(_db_ctx("u-1"), tasks_mod.LessonDeckGenerateArgs(course_id="c-1"), object())  # type: ignore[arg-type]
    )

    assert result.status == "unavailable"
    assert "pptx" not in str(result.data).lower()
    assert result.object_ref is None
    assert result.cards == []
    assert result.error


# ===================================================================== #
#  知识图谱工具 knowledge.prerequisites（新增）
# ===================================================================== #

import uuid as _uuid  # noqa: E402

from sqlalchemy import delete as _delete  # noqa: E402

from app.agent.tools.graph import KnowledgePrerequisites, KnowledgePrerequisitesArgs  # noqa: E402
from app.models.database import async_session_factory as _asf  # noqa: E402
from app.models.growth import KpPrerequisite as _KpPre  # noqa: E402
from app.models.knowledge_point import KnowledgePoint as _KP  # noqa: E402


async def test_knowledge_prerequisites_returns_chain():
    code = "UT-KP-QE"
    pre = "UT-KP-FACTOR"
    async with _asf() as db:
        await db.execute(_delete(_KpPre).where(_KpPre.kp_code == code))
        await db.execute(_delete(_KP).where(_KP.code.in_([code, pre])))
        db.add(_KP(id=_uuid.uuid4(), code=code, name="一元二次方程", aliases=[]))
        db.add(_KP(id=_uuid.uuid4(), code=pre, name="因式分解", aliases=[]))
        db.add(
            _KpPre(kp_code=code, prereq_code=pre, source="seed", confidence=0.9, status="approved")
        )
        await db.commit()
        ctx = ActorContext(
            user_id="00000000-0000-0000-0000-000000000001",
            role="student",
            workspace="student",
            conversation_id="c",
            engine="student_agent",
            trace_id="t",
        )
        res = await KnowledgePrerequisites().run(ctx, KnowledgePrerequisitesArgs(kp_code=code), db)
        assert res.status == "completed"
        assert res.data["found"] is True
        assert pre in {p["kp_code"] for p in res.data["prerequisites"]}


async def test_knowledge_prerequisites_unknown_topic_is_explicit():
    ctx = ActorContext(
        user_id="00000000-0000-0000-0000-000000000001",
        role="student",
        workspace="student",
        conversation_id="c",
        engine="student_agent",
        trace_id="t",
    )
    async with _asf() as db:
        res = await KnowledgePrerequisites().run(
            ctx, KnowledgePrerequisitesArgs(topic="不存在的知识点XYZ"), db
        )
    assert res.status == "completed"
    assert res.data.get("found") is False


# ===================================================================== #
#  出题工具 practice.generate_variant（委托 smart_quiz）
# ===================================================================== #


async def test_practice_generate_variant_forwards_quiz_card(monkeypatch):
    from app.agent.tools import practice as practice_mod

    class _FakeQuiz:
        async def run(self, params, ctx):
            yield {"type": "status", "data": {"stage": "generating"}}
            yield {
                "type": "card",
                "data": {"card_type": "quiz_set", "items": [{"stem": "x^2-7x+12=0"}]},
            }
            yield {"type": "token", "data": {"text": "不该转发"}}

    monkeypatch.setattr(practice_mod, "_get_smart_quiz_executor", lambda: _FakeQuiz())
    ctx = ActorContext(
        user_id="00000000-0000-0000-0000-000000000001",
        role="student",
        workspace="student",
        conversation_id="c",
        engine="student_agent",
        trace_id="t",
    )
    res = await practice_mod.PracticeGenerateVariant().run(
        ctx, practice_mod.PracticeGenerateVariantArgs(count=1), object()  # type: ignore[arg-type]
    )
    assert res.status == "completed"
    assert any((c.get("data") or {}).get("card_type") == "quiz_set" for c in res.cards)
    assert all(c.get("type") != "token" for c in res.cards)


async def test_practice_generate_variant_no_card_is_failed(monkeypatch):
    from app.agent.tools import practice as practice_mod

    class _EmptyQuiz:
        async def run(self, params, ctx):
            if False:
                yield {}
            return

    monkeypatch.setattr(practice_mod, "_get_smart_quiz_executor", lambda: _EmptyQuiz())
    ctx = ActorContext(
        user_id="00000000-0000-0000-0000-000000000001",
        role="student",
        workspace="student",
        conversation_id="c",
        engine="student_agent",
        trace_id="t",
    )
    res = await practice_mod.PracticeGenerateVariant().run(
        ctx, practice_mod.PracticeGenerateVariantArgs(), object()  # type: ignore[arg-type]
    )
    assert res.status == "failed"
