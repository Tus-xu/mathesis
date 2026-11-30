"""teaching_agent_v1 知识卡构建测试（AI 解释降级 + 教材来源）。"""

from __future__ import annotations

import pytest

from app.skills.socratic_solver.teaching_agent import knowledge_card
from app.skills.socratic_solver.teaching_agent.state import new_state


class FakeCtx:
    db = None
    rag = None


def _st() -> dict:
    st = new_state("已知 f(x)=((sin x−cos x)sin2x)/sin x，求定义域。")
    st["focus"] = "定义域"
    return st


async def test_ai_fallback_generates_explicit_ai_card(monkeypatch):
    async def no_backtrack(**kwargs):
        return None

    async def fake_chat(messages, *, temperature, max_tokens, thinking, scene):
        assert scene == "socratic_ta_knowledge"
        return "### 正弦函数的零点\n\n由 $\\sin x=0$ 得 $x=k\\pi$。"

    monkeypatch.setattr(knowledge_card, "build_backtrack", no_backtrack)
    card = await knowledge_card.build_card(
        FakeCtx(), _st(), {"query": "sinx 的零点"}, fake_chat
    )
    assert card is not None
    assert card["source"] == "ai"
    assert card["citations"] == []
    assert card["degraded"] == "no_hit"
    assert "sin x=0" in card["body_md"]


async def test_ai_fallback_without_chat_returns_none(monkeypatch):
    async def no_backtrack(**kwargs):
        return None

    monkeypatch.setattr(knowledge_card, "build_backtrack", no_backtrack)
    assert await knowledge_card.build_card(FakeCtx(), _st(), {"query": "sinx 的零点"}, None) is None


async def test_textbook_layers_keep_citations(monkeypatch):
    async def fake_backtrack(**kwargs):
        return {
            "title": "正弦函数的零点",
            "subtitle": "教材定义",
            "layers": [
                {
                    "title": "正弦函数零点",
                    "body_md": "由 $\\sin x=0$ 得 $x=k\\pi$。",
                    "citations": [
                        {
                            "chunk_id": "c1",
                            "doc_title": "人教A版必修一",
                            "quote": "sin x=0 的解为 x=kπ",
                        }
                    ],
                }
            ],
            "degraded": None,
        }

    monkeypatch.setattr(knowledge_card, "build_backtrack", fake_backtrack)
    card = await knowledge_card.build_card(
        FakeCtx(), _st(), {"query": "sinx 的零点"}, None
    )
    assert card is not None
    assert card["source"] == "textbook"
    assert card["citations"][0]["chunk_id"] == "c1"
    assert "x=k" in card["body_md"]
    assert card["layers"][0]["title"] == "正弦函数零点"
    assert card["layers"][0]["citations"][0]["doc_title"] == "人教A版必修一"
    # 三角知识卡内嵌真实单位圆动态图（不额外发第二张重复 figure）
    assert card["blocks"]
    assert card["blocks"][0]["type"] == "figure"
    assert card["blocks"][0]["figure"]["frames"]