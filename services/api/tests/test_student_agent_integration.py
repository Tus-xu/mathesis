"""学生端写工具 ``error.save`` 的集成测试（计划 Task 6 / 设计 §3.4 §3.6 §3.11 R4/R9）。

只验证写工具的真实落库语义（不 mock DB）：

- **未确认**：``ErrorSave.run`` 返回 ``status="pending"`` + 确认卡，且 DB 无 ErrorRecord；
- **已确认**：仅写一条 ErrorRecord，并落 ToolInvocation 账本（completed）；
- **重放**：同一 ``(conversation_id, user_client_msg_id, tool, target)`` 再次调用
  **不新增** ErrorRecord（且不重复 upsert —— wrong_count 保持 1）。

重放用例故意在第二次调用时改写 ``question_text``：因为幂等键 **不含 args**
（R4），改写参数仍应命中既有回执且不落库；这才能真正证明“账本阻止了二次写入”，
而不是依赖 ErrorRecord 的题干去重掩盖重复执行。
"""

from __future__ import annotations

import json
import time
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from starlette.background import BackgroundTasks

from app.agent.contracts import ActorContext
from app.agent.loop import run_agent_loop
from app.agent.tools.catalog import build_default_registry
from app.agent.tools.errors import ErrorSave, ErrorSaveArgs
from app.config import settings
from app.gateway import agent_router as ar
from app.kernel.router import RouteDecision
from app.main import app
from app.models.conversation import Conversation
from app.models.coursework import ErrorRecord
from app.models.database import async_session_factory
from app.models.message import Message
from app.models.user import User


def _ctx(user_id: str, conversation_id: str) -> ActorContext:
    return ActorContext(
        user_id=user_id,
        role="student",
        workspace="solve",
        conversation_id=conversation_id,
        engine="student_agent",
        trace_id="t-error-save",
    )


async def _make_user() -> uuid.UUID:
    async with async_session_factory() as s:
        u = User(phone=f"13{uuid.uuid4().int % 100000000:08d}", nickname="")
        s.add(u)
        await s.commit()
        return u.id


async def _error_rows(user_id: uuid.UUID) -> list[ErrorRecord]:
    async with async_session_factory() as s:
        result = await s.execute(
            select(ErrorRecord).where(
                ErrorRecord.user_id == user_id,
                ErrorRecord.deleted_at.is_(None),
            )
        )
        return list(result.scalars().all())


async def _count_errors(user_id: uuid.UUID) -> int:
    async with async_session_factory() as s:
        return int(
            await s.scalar(
                select(func.count())
                .select_from(ErrorRecord)
                .where(
                    ErrorRecord.user_id == user_id,
                    ErrorRecord.deleted_at.is_(None),
                )
            )
        )


async def test_error_save_unconfirmed_returns_pending_and_no_db_row():
    uid = await _make_user()
    ctx = _ctx(str(uid), "conv-unconfirmed")
    tool = ErrorSave()

    result = await tool.run(
        ctx,
        ErrorSaveArgs(
            confirmed=False,
            question_text="求函数 f(x)=x^2 的导数",
            client_msg_id="msg-unconfirmed",
        ),
        None,  # type: ignore[arg-type]
    )

    assert result.status == "pending"
    assert len(result.cards) == 1
    assert result.cards[0]["card_type"]  # 非空确认卡，携带真实预览数据
    assert result.cards[0]["question_text"] == "求函数 f(x)=x^2 的导数"
    assert await _count_errors(uid) == 0


async def test_error_save_confirmed_writes_exactly_one_row():
    uid = await _make_user()
    ctx = _ctx(str(uid), "conv-confirmed")
    tool = ErrorSave()

    result = await tool.run(
        ctx,
        ErrorSaveArgs(
            confirmed=True,
            question_text="解方程 2x+1=5",
            error_type="calculation",
            client_msg_id="msg-confirmed",
        ),
        None,  # type: ignore[arg-type]
    )

    assert result.status == "completed"
    assert result.data.get("error_id")
    rows = await _error_rows(uid)
    assert len(rows) == 1
    assert rows[0].question_text == "解方程 2x+1=5"
    assert rows[0].wrong_count == 1


async def test_error_save_replay_does_not_duplicate():
    uid = await _make_user()
    ctx = _ctx(str(uid), "conv-replay")
    tool = ErrorSave()

    first_args = ErrorSaveArgs(
        confirmed=True,
        question_text="求证三角形的内角和为180度",
        client_msg_id="msg-replay",
    )
    second_args = ErrorSaveArgs(
        confirmed=True,
        # 改写题干：幂等键不含 args，重放不应落库这条新题干
        question_text="这是一道完全不同、不应该被写入的新题",
        client_msg_id="msg-replay",
    )

    first = await tool.run(ctx, first_args, None)  # type: ignore[arg-type]
    second = await tool.run(ctx, second_args, None)  # type: ignore[arg-type]

    assert first.status == "completed"
    assert second.status == "completed"

    rows = await _error_rows(uid)
    assert len(rows) == 1, "同 (conv,user_msg,tool,target) 重放不得新增 ErrorRecord"
    # 只有第一次的题干被写入；第二次（改写的题干）被账本拦截。
    assert rows[0].question_text == "求证三角形的内角和为180度"
    # wrong_count 保持 1：证明重放没有二次调用 _upsert_error_record。
    assert rows[0].wrong_count == 1


# --------------------------------------------------------------------------- #
# Task 10：StudentAgentExecutor + 注册 + engine_only 排除
# --------------------------------------------------------------------------- #
class _FakeStudentLLM:
    """fake 模型路由：无工具调用，直接给出流式最终文本。"""

    def __init__(self, *, content: str = "最终回答", tokens: list[str] | None = None) -> None:
        self._content = content
        self._tokens = list(tokens or ["你", "好"])
        self.chat_calls: list[dict] = []
        self.stream_calls: list[dict] = []

    async def chat(self, messages, *, functions=None, request_id=None, scene=None, **_kw):
        self.chat_calls.append(
            {
                "messages": list(messages),
                "functions": functions,
                "request_id": request_id,
                "scene": scene,
            }
        )
        return {"content": self._content, "tool_calls": None}

    async def chat_stream(self, messages, *, request_id=None, scene=None, **_kw):
        self.stream_calls.append(
            {"messages": list(messages), "request_id": request_id, "scene": scene}
        )
        for token in self._tokens:
            yield {"token": token}


async def test_student_agent_registered_but_not_routable():
    """注册后 active 可见，但 legacy 路由候选必须排除 engine_only。"""
    from app.skills.registry import get_skill_registry, register_builtin_skills

    register_builtin_skills()
    registry = get_skill_registry()

    assert "student_agent" in registry.get_active_ids()
    routed_ids = {item["id"] for item in registry.get_manifests_for_routing()}
    assert "student_agent" not in routed_ids


async def test_kernel_active_skills_excludes_engine_only():
    """skills 表里的 engine_only 行不得进入 L2 候选。"""
    from sqlalchemy import delete

    from app.kernel.router import IntentRouter
    from app.models.skill import Skill

    engine_only_id = "_test_engine_only_skill"
    legacy_id = "_test_legacy_skill"
    async with async_session_factory() as s:
        await s.execute(delete(Skill).where(Skill.id.in_([engine_only_id, legacy_id])))
        s.add_all(
            [
                Skill(
                    id=engine_only_id,
                    name="engine only",
                    version="0.0.1",
                    manifest={"id": engine_only_id, "routing": "engine_only"},
                    status="active",
                ),
                Skill(
                    id=legacy_id,
                    name="legacy",
                    version="0.0.1",
                    manifest={"id": legacy_id},
                    status="active",
                ),
            ]
        )
        await s.commit()

        active = await IntentRouter()._get_active_skills(s)
        ids = {row["id"] for row in active}
        assert engine_only_id not in ids
        assert legacy_id in ids

        await s.execute(delete(Skill).where(Skill.id.in_([engine_only_id, legacy_id])))
        await s.commit()


async def test_student_agent_executor_streams_token_without_meta():
    """executor.run 走工具循环并产出 token；meta/done 由网关发，executor 不得自发。"""
    from app.agent.orchestrator import StudentAgentExecutor
    from app.skills.base import SkillContext

    executor = StudentAgentExecutor()
    llm = _FakeStudentLLM(tokens=["你", "好"])
    ctx = SkillContext(
        user_id="u-task10",
        user_role="student",
        conversation_id="c-task10",
        request_id="r-task10",
        db=None,  # type: ignore[arg-type] - 本用例不触库
        llm=llm,
    )

    events = [event async for event in executor.run({"question": "你好"}, ctx)]

    types = [event["type"] for event in events]
    assert "token" in types
    assert "meta" not in types
    assert "done" not in types
    tokens = [event["data"]["text"] for event in events if event["type"] == "token"]
    assert tokens == ["你", "好"]
    # 规划阶段必须带工具目录（模型自主决策），最终流式不带 functions。
    assert llm.chat_calls and llm.chat_calls[0]["functions"]
    assert llm.chat_calls[0]["scene"] == "student_agent"
    assert llm.stream_calls and llm.stream_calls[0]["scene"] == "student_agent"


# --------------------------------------------------------------------------- #
# Task 11：网关引擎分流 + 事件分支 + regenerate/edit
# --------------------------------------------------------------------------- #
def _sse_datas(text: str, event_type: str) -> list[dict]:
    lines = text.split("\n")
    out: list[dict] = []
    for i, ln in enumerate(lines):
        if (
            ln == f"event: {event_type}"
            and i + 1 < len(lines)
            and lines[i + 1].startswith("data: ")
        ):
            out.append(json.loads(lines[i + 1][6:]))
    return out


def _sse_data(text: str, event_type: str) -> dict | None:
    datas = _sse_datas(text, event_type)
    return datas[0] if datas else None


class _FakeModelRouter:
    """假 ModelRouter（仅提供 intended_provider + 标题 chat 兜底，不外呼）。"""

    intended_provider = "fake"

    async def chat(self, messages, **_kwargs):
        return {
            "content": "标题",
            "provider": "fake",
            "latency_ms": 1,
            "input_tokens": 1,
            "output_tokens": 1,
        }


class _CapturingSkill:
    """fake skill：记录收到的 params，产出 token + _result_meta。"""

    def __init__(self) -> None:
        self.received: list[dict] = []

    async def run(self, params, ctx):  # noqa: ARG002
        self.received.append(dict(params))
        yield {"type": "token", "data": {"text": "回答"}}
        yield {
            "type": "_result_meta",
            "data": {"full_text": "回答", "provider": "fake", "usage": {}},
        }


class _CapturingRegistry:
    def __init__(self, skill) -> None:
        self._skill = skill

    def get(self, _skill_id):
        return self._skill


class _ToolEventSkill:
    """fake skill：产出 tool_call → tool_result → token → _result_meta。"""

    async def run(self, params, ctx):  # noqa: ARG002
        yield {
            "type": "tool_call",
            "data": {
                "tool_call_id": "call_1",
                "name": "learner.get_profile",
                "arguments": {},
                "status": "started",
            },
        }
        yield {
            "type": "tool_result",
            "data": {"tool_call_id": "call_1", "status": "completed", "summary": "ok"},
        }
        yield {"type": "token", "data": {"text": "完成"}}
        yield {
            "type": "_result_meta",
            "data": {"full_text": "完成", "provider": "fake", "usage": {}},
        }


class _LegacyRouter:
    """legacy 意图路由替身：返回 chat 决策（用于证明 legacy 会话仍走原 decision）。"""

    async def route(self, _message, **_kwargs):
        return RouteDecision(skill_id="chat", confidence=0.95, params={})


class _BoomRouter:
    """若被调用即失败：用于证明 student_agent 会话跳过 legacy 路由/预检。"""

    async def route(self, *_args, **_kwargs):
        raise AssertionError("student_agent 会话不得调用 legacy 意图路由")


async def _fake_get_model_router(_user_id, _db):
    return _FakeModelRouter()


@pytest_asyncio.fixture
async def _api_client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture
async def _student_auth(_api_client):
    phone = f"138{uuid.uuid4().int % 100000000:08d}"
    await _api_client.post("/api/auth/sms-code", json={"phone": phone})
    login = await _api_client.post("/api/auth/login", json={"phone": phone, "code": "123456"})
    data = login.json()["data"]
    return _api_client, data["token"], data["user"]["id"]


async def _noop_bg(*_args, **_kwargs):
    return None


def _patch_gateway(skill, router):
    return (
        patch.object(ar, "get_skill_registry", return_value=_CapturingRegistry(skill)),
        patch.object(ar, "get_intent_router", return_value=router),
        patch.object(ar, "get_model_router_for_user", side_effect=_fake_get_model_router),
        patch.object(ar, "_start_title_task", return_value=None),
        patch.object(ar, "_bg_summary", new=_noop_bg),
        patch.object(ar, "_bg_episodic_extract", new=_noop_bg),
    )


async def test_legacy_conversation_keeps_original_decision(_student_auth):
    """legacy 会话（默认关闭）：新会话写 legacy，仍走原 intent 路由 decision。"""
    client, token, _uid = _student_auth
    skill = _CapturingSkill()
    ps = _patch_gateway(skill, _LegacyRouter())
    with ps[0], ps[1], ps[2], ps[3], ps[4], ps[5]:
        resp = await client.post(
            "/api/agent/chat",
            json={
                "message": "解释一下导数的定义",
                "context": {"client_msg_id": str(uuid.uuid4()), "workspace": "student"},
            },
            headers={"Authorization": f"Bearer {token}"},
        )
    assert resp.status_code == 200
    meta = _sse_data(resp.text, "meta")
    assert meta is not None
    assert meta["skill"] != "student_agent"  # legacy 不进入单 Agent 引擎
    assert meta["skill"] == "chat"  # 来自 _LegacyRouter 的原决策
    async with async_session_factory() as s:
        conv = await s.get(Conversation, uuid.UUID(meta["conversation_id"]))
        assert conv is not None and conv.agent_engine == "legacy"
    # 原意图路由确实被调用（legacy 原链路）。
    assert skill.received and "allow_write" not in skill.received[0]


async def test_student_agent_conversation_routes_to_student_agent(_student_auth):
    """student_agent 会话：新会话写 student_agent，跳过 legacy 路由/预检。"""
    client, token, _uid = _student_auth
    skill = _CapturingSkill()
    ps = _patch_gateway(skill, _BoomRouter())
    with (
        ps[0],
        ps[1],
        ps[2],
        ps[3],
        ps[4],
        ps[5],
        patch.object(ar, "_resolve_agent_engine", return_value="student_agent"),
    ):
        resp = await client.post(
            "/api/agent/chat",
            json={
                "message": "这道题该怎么想",
                "context": {"client_msg_id": str(uuid.uuid4()), "workspace": "student"},
            },
            headers={"Authorization": f"Bearer {token}"},
        )
    assert resp.status_code == 200
    meta = _sse_data(resp.text, "meta")
    assert meta is not None
    assert meta["skill"] == "student_agent"
    async with async_session_factory() as s:
        conv = await s.get(Conversation, uuid.UUID(meta["conversation_id"]))
        assert conv is not None and conv.agent_engine == "student_agent"
    # 编排器收到的 params 携带会话上下文 + 默认允许写（普通 chat 回合）。
    assert skill.received
    received = skill.received[0]
    assert received.get("allow_write") is True
    assert received.get("question") == "这道题该怎么想"
    assert "client_msg_id" in received


def test_resolve_agent_engine_respects_flag_percent_and_role(monkeypatch):
    """R8：仅 student 角色 + 开关开启 + 比例命中才 student_agent，否则 legacy。"""
    monkeypatch.setattr(settings, "student_agent_enabled", False, raising=False)
    monkeypatch.setattr(settings, "student_agent_percent", 100, raising=False)
    assert ar._resolve_agent_engine("student") == "legacy"  # 开关关闭

    monkeypatch.setattr(settings, "student_agent_enabled", True, raising=False)
    monkeypatch.setattr(settings, "student_agent_percent", 0, raising=False)
    assert ar._resolve_agent_engine("student") == "legacy"  # 比例 0

    monkeypatch.setattr(settings, "student_agent_percent", 100, raising=False)
    assert ar._resolve_agent_engine("student") == "student_agent"  # 全量
    assert ar._resolve_agent_engine("teacher") == "legacy"  # 角色门控
    assert ar._resolve_agent_engine("researcher") == "legacy"


async def test_tool_events_pass_through_and_land_in_envelope():
    """tool_call/tool_result 事件透传前端并落 envelope tool 块（Task 11 c）。"""
    uid = await _make_user()
    async with async_session_factory() as s:
        conv = Conversation(user_id=uid, active_role="student", title="工具事件")
        s.add(conv)
        await s.flush()
        um = Message(
            conversation_id=conv.id,
            client_msg_id="cmid_tool",
            role="user",
            content="查一下学情",
        )
        s.add(um)
        await s.commit()
        conv_id, um_id = str(conv.id), um.id

    chunks: list[str] = []
    with patch.object(ar, "get_skill_registry", return_value=_CapturingRegistry(_ToolEventSkill())):
        async with async_session_factory() as s2:
            agen = ar._reply_events(
                log=ar.logger,
                db=s2,
                model_router=_FakeModelRouter(),
                user_id=str(uid),
                request_id="req-tool-events",
                active_role="student",
                conversation_id=conv_id,
                user_message="查一下学情",
                user_msg=SimpleNamespace(id=um_id),
                ai_client_msg_id="ai_cmid_tool",
                decision=RouteDecision(skill_id="student_agent", confidence=0.99, params={}),
                attachment_texts=[],
                parsed_events=[],
                has_attachments=False,
                thinking_pref=None,
                cancel_event=None,
                supersede_ids=[],
                background_tasks=BackgroundTasks(),
                title_task=None,
                t_start=time.monotonic(),
            )
            async for chunk in agen:
                chunks.append(chunk)

    text = "".join(chunks)
    assert "event: tool_call" in text
    assert "event: tool_result" in text

    async with async_session_factory() as s:
        rows = (
            (
                await s.execute(
                    select(Message).where(
                        Message.conversation_id == uuid.UUID(conv_id),
                        Message.role == "assistant",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        blocks = rows[0].envelope["blocks"]
        tool_blocks = [b for b in blocks if b.get("type") == "tool"]
        assert {b["tool_event"] for b in tool_blocks} == {"tool_call", "tool_result"}
        # tool 块内容真实透传（不是空壳）
        call_block = next(b for b in tool_blocks if b["tool_event"] == "tool_call")
        assert call_block["data"]["tool_call_id"] == "call_1"


class _ToolCallLLM:
    """fake 模型：首轮请求 error.save 工具，次轮给出最终文本。"""

    def __init__(self, args: dict) -> None:
        self._args = args
        self._calls = 0

    async def chat(self, messages, *, functions=None, request_id=None, scene=None, **_kw):
        self._calls += 1
        if self._calls == 1:
            return {
                "content": "",
                "tool_calls": [{"id": "call_save", "name": "error.save", "arguments": self._args}],
            }
        return {"content": "已处理", "tool_calls": None}

    async def chat_stream(self, messages, *, request_id=None, scene=None, **_kw):
        yield {"token": "已处理"}


async def _error_count(user_id: uuid.UUID) -> int:
    async with async_session_factory() as s:
        return int(
            await s.scalar(
                select(func.count())
                .select_from(ErrorRecord)
                .where(
                    ErrorRecord.user_id == user_id,
                    ErrorRecord.deleted_at.is_(None),
                )
            )
        )


async def test_regenerate_write_disabled_does_not_add_error_record():
    """R3：regenerate/edit 传 allow_write=False 时，写工具被拒且不新增 ErrorRecord。"""
    # 1) regenerate 决策确实关闭写入
    decision = ar._student_agent_decision(
        user_message="求导",
        client_msg_id="cmid_rg",
        allow_write=False,
    )
    assert decision.skill_id == "student_agent"
    assert decision.params.get("allow_write") is False

    # 2) allow_write=False 的循环：即使模型请求 error.save 也被拒，DB 不新增
    uid = await _make_user()
    conversation_id = str(uuid.uuid4())
    ctx = ActorContext(
        user_id=str(uid),
        role="student",
        workspace="solve",
        conversation_id=conversation_id,
        engine="student_agent",
        trace_id="t-rg",
    )
    args = {
        "confirmed": True,
        "question_text": "解方程 2x+1=5",
        "error_type": "calculation",
        "client_msg_id": "cmid_rg",
    }
    events: list[dict] = []

    async def _emit(event: dict) -> None:
        events.append(event)

    await run_agent_loop(
        ctx=ctx,
        llm=_ToolCallLLM(args),
        tools=build_default_registry(),
        messages=[{"role": "user", "content": "帮我存错题"}],
        emit=_emit,
        allow_write=False,
    )

    results = [e for e in events if e["type"] == "tool_result"]
    assert results, "应产出 tool_result 事件"
    assert results[0]["data"]["status"] == "failed"
    assert results[0]["data"]["error"] == "write_disabled"
    assert await _error_count(uid) == 0


async def test_write_allowed_control_does_persist_error_record():
    """对照：allow_write=True 时同一 error.save 调用会真实落库（证明上面拒绝非空转）。"""
    uid = await _make_user()
    ctx = ActorContext(
        user_id=str(uid),
        role="student",
        workspace="solve",
        conversation_id=str(uuid.uuid4()),
        engine="student_agent",
        trace_id="t-rw",
    )
    args = {
        "confirmed": True,
        "question_text": "求证勾股定理",
        "error_type": "logic",
        "client_msg_id": "cmid_rw",
    }
    events: list[dict] = []

    async def _emit(event: dict) -> None:
        events.append(event)

    await run_agent_loop(
        ctx=ctx,
        llm=_ToolCallLLM(args),
        tools=build_default_registry(),
        messages=[{"role": "user", "content": "帮我存错题"}],
        emit=_emit,
        allow_write=True,
    )

    results = [e for e in events if e["type"] == "tool_result"]
    assert results and results[0]["data"]["status"] == "completed"
    assert await _error_count(uid) == 1
