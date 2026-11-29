"""P5 capability 回归：页面直达、视频推荐、tutor 上下文、工具产物投影。"""

from __future__ import annotations

import asyncio

from app.agent.contracts import ActorContext
from app.agent.loop import _emit_tool_artifacts
from app.agent.orchestrator import _tutor_context_note
from app.agent.tools.base import ToolResult
from app.agent.tools.platform import PlatformOpenPage, PlatformOpenPageArgs
from app.agent.tools.video import VideoRecommendArgs


def _ctx() -> ActorContext:
    return ActorContext(
        user_id="00000000-0000-0000-0000-000000000001",
        role="student",
        workspace="student",
        conversation_id="c",
        engine="student_agent",
        trace_id="t",
    )


async def test_platform_open_page_returns_real_action():
    res = await PlatformOpenPage().run(_ctx(), PlatformOpenPageArgs(query="打开错题本"), object())  # type: ignore[arg-type]
    assert res.status == "completed"
    assert res.actions and res.actions[0]["kind"] == "open_page"
    assert "error-book" in res.actions[0]["to"]


async def test_video_recommend_forwards_video_card(monkeypatch):
    from app.agent.tools import video as video_mod

    class _FakeChat:
        async def _video_recommend_events(self, question, messages):
            yield {"type": "status", "data": {"stage": "video_search"}}
            yield {"type": "card", "data": {"type": "video_cards", "items": [{"bvid": "BV1"}]}}

    monkeypatch.setattr(video_mod, "_get_chat_skill", lambda: _FakeChat())
    res = await video_mod.VideoRecommend().run(
        _ctx(), VideoRecommendArgs(query="导数讲解"), object()  # type: ignore[arg-type]
    )
    assert res.status == "completed"
    assert res.cards and res.cards[0]["data"]["type"] == "video_cards"


def test_tutor_context_note_includes_action_and_session():
    note = _tutor_context_note(
        {"tutor_action": "answer", "tutor_session_id": "ts-1", "tutor_step_no": 2}
    )
    assert note is not None
    assert "answer" in note and "ts-1" in note and "tutor.continue" in note


def test_emit_tool_artifacts_projects_cards_and_actions():
    """工具 cards/actions 必须变成真实 card/action 事件（否则题卡/跳转不渲染）。"""

    async def _run():
        got = []

        async def emit(event):
            got.append(event)

        await _emit_tool_artifacts(
            emit,
            ToolResult(
                status="completed",
                cards=[{"type": "card", "data": {"card_type": "quiz_set"}}],
                actions=[{"kind": "open_page", "to": "/student/error-book"}],
            ),
        )
        return got

    got = asyncio.run(_run())
    assert [e["type"] for e in got] == ["card", "action"]


async def test_platform_open_page_accepts_page_name_without_verb():
    res = await PlatformOpenPage().run(_ctx(), PlatformOpenPageArgs(page="错题本"), object())  # type: ignore[arg-type]
    assert res.status == "completed"
    assert res.actions and "error-book" in res.actions[0]["to"]


def test_map_citations_dedup_and_contract():
    from app.agent.orchestrator import _map_citations

    out = _map_citations(
        [
            {"chunk_id": "c1", "title": "讲义"},
            {"chunk_id": "c1", "title": "讲义"},
            {"chunk_id": "c2", "doc_title": "教材"},
        ]
    )
    assert [item["n"] for item in out] == [1, 2]
    assert out[0]["source"] == "讲义" and out[1]["kind"] == "教材"


async def test_build_turn_context_prepends_agent_rules_and_attachment():
    from app.agent.context import build_turn_context

    turn = await build_turn_context(actor=_ctx(), question="你好", attachment_context="公式内容")
    system = turn.messages[0]["content"]
    assert "最高优先级" in system
    assert "platform.open_page" in system
    assert "看不到附件" in system
    assert "<attachment>" in turn.messages[-1]["content"]
    assert "公式内容" in turn.messages[-1]["content"]
