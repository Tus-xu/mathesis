"""teaching_agent_v1 知识卡构建测试（AI 解释降级 + 教材来源）。"""

from __future__ import annotations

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
        if scene == "socratic_ta_figure":
            return '{"figure": null}'
        assert scene == "socratic_ta_knowledge"
        return "### 正弦函数的零点\n\n由 $\\sin x=0$ 得 $x=k\\pi$。"

    monkeypatch.setattr(knowledge_card, "build_backtrack", no_backtrack)
    card = await knowledge_card.build_card(FakeCtx(), _st(), {"query": "sinx 的零点"}, fake_chat)
    assert card is not None
    assert card["source"] == "ai"
    assert card["citations"] == []
    assert card["degraded"] == "no_hit"
    assert "sin x=0" in card["body_md"]


async def test_ai_figure_planner_lets_agent_choose_figure(monkeypatch):
    async def fake_backtrack(**kwargs):
        return {
            "title": "正弦函数图象",
            "subtitle": "",
            "layers": [
                {
                    "title": "正弦函数图象",
                    "body_md": "由 $\\sin x$ 的图象观察单调性。",
                    "citations": [],
                }
            ],
            "degraded": None,
        }

    async def fake_chat(messages, *, temperature, max_tokens, thinking, scene):
        if scene == "socratic_ta_figure":
            return (
                '{"type":"function","params":{"curves":'
                '[{"expr":"sin(x)","label":"y=sin x","domain":[-6.28,6.28]}],'
                '"x_range":[-6.28,6.28],"y_range":[-1.5,1.5]},'
                '"caption":"观察正弦曲线在区间上的升降"}'
            )
        return "### 正弦函数图象\n\n观察曲线。"

    monkeypatch.setattr(knowledge_card, "build_backtrack", fake_backtrack)
    card = await knowledge_card.build_card(
        FakeCtx(), _st(), {"query": "正弦函数图象与单调性"}, fake_chat
    )
    assert card is not None
    assert card["blocks"]
    figure = card["blocks"][0]["figure"]
    assert figure["figure_params"]["type"] == "function"
    assert figure["figure_params"]["params"]["curves"][0]["expr"] == "sin(x)"
    assert figure["caption"]


async def test_ai_figure_planner_can_choose_no_figure(monkeypatch):
    async def fake_backtrack(**kwargs):
        return {
            "title": "正弦函数定义",
            "layers": [{"title": "正弦函数定义", "body_md": "定义内容。", "citations": []}],
            "degraded": None,
        }

    async def fake_chat(messages, *, temperature, max_tokens, thinking, scene):
        if scene == "socratic_ta_figure":
            return '{"figure": null}'
        return "定义内容。"

    monkeypatch.setattr(knowledge_card, "build_backtrack", fake_backtrack)
    card = await knowledge_card.build_card(FakeCtx(), _st(), {"query": "sin x 的定义"}, fake_chat)
    assert card is not None
    assert card["blocks"] == []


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
    card = await knowledge_card.build_card(FakeCtx(), _st(), {"query": "sinx 的零点"}, None)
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


async def test_knowledge_card_retrieval_uses_query_not_current_problem(monkeypatch):
    captured: dict = {}

    async def fake_backtrack(**kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr(knowledge_card, "build_backtrack", fake_backtrack)
    await knowledge_card.build_card(
        FakeCtx(),
        _st(),
        {"query": "椭圆焦点和长轴、短轴是什么关系？"},
        None,
    )
    assert captured["problem_text"].startswith("椭圆焦点")
    assert captured["goal_text"].startswith("椭圆焦点")
    assert captured["query"].startswith("椭圆焦点")
