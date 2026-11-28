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
    # Task 8 追加委托工具 tutor.start / tutor.continue（kind=read）。
    registry = build_default_registry()
    assert isinstance(registry, StudentToolRegistry)
    assert registry.names() == frozenset(
        {
            "error.save",
            "learner.get_profile",
            "knowledge.retrieve",
            "problem.inspect",
            "learning.record_evidence",
            "tutor.start",
            "tutor.continue",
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
            "problem.inspect",
            "learning.record_evidence",
            "tutor.start",
            "tutor.continue",
        }
    )
    schemas = registry.all_schemas()
    assert [s["function"]["name"] for s in schemas] == [
        "error.save",
        "knowledge.retrieve",
        "learner.get_profile",
        "problem.inspect",
        "tutor.continue",
        "tutor.start",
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
    assert call["query"] == "集合"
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
        stmt = select(func.count()).select_from(LearningEvent).where(
            LearningEvent.user_id == user_id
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
    assert focus is not None and focus.kind == "tutor_session" and focus.id == "ts-1"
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
