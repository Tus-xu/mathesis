"""teaching_agent_v1 按需工具适配器测试（Task 3）。

覆盖：check_math 等价/沙箱异常、solve_subproblem 求解未就绪、retrieve_textbook
无 RAG 时的诚实降级、get_prerequisites 零边合法、make_figure 参数校验、未知工具。
所有测试不连真实沙箱 / RAG / 数据库。
"""

from __future__ import annotations

from app.skills.socratic_solver.teaching_agent import tools as ta_tools
from app.skills.socratic_solver.teaching_agent.state import new_state
from app.skills.socratic_solver.teaching_agent.tools import TOOL_NAMES, execute_tool

PROBLEM = "已知 f(x)=((sin x−cos x)sin2x)/sin x，求定义域、最小正周期和单调递减区间。"
QUESTIONS = [
    {"id": "q1", "label": "第(1)问", "text": "求定义域、最小正周期和单调递减区间"},
    {"id": "q2", "label": "第(2)问", "text": "求参数 m 的取值范围"},
]


class FakeDB:
    async def commit(self):
        return None


class FakeCtx:
    def __init__(self, rag=None, db=None):
        self.db = db
        self.rag = rag


class FakeSession:
    id = "00000000-0000-0000-0000-000000000001"
    question_text = PROBLEM


class FakeRag:
    def __init__(self, chunks=None, degraded_reason=""):
        self._chunks = list(chunks or [])
        self.degraded_reason = degraded_reason
        self.calls: list[dict] = []

    async def retrieve(self, query, **kwargs):
        self.calls.append({"query": query, **kwargs})
        from types import SimpleNamespace

        return SimpleNamespace(chunks=self._chunks, degraded_reason=self.degraded_reason)


def _state() -> dict:
    st = new_state(PROBLEM, sub_questions=QUESTIONS)
    st["focus"] = "第(1)问·定义域"
    return st


def _plan(**overrides) -> dict:
    plan = {
        "steps": [],
        "final_answer": "答案 61/25",
        "solve_pending": False,
    }
    plan.update(overrides)
    return plan


async def _run(name: str, args: dict, *, st=None, plan=None, ctx=None, session=None):
    return await execute_tool(
        name,
        args,
        ctx=ctx or FakeCtx(),
        session=session or FakeSession(),
        st=st or _state(),
        plan=plan if plan is not None else _plan(),
        chat_fn=None,
    )


def test_tool_names_are_fixed_catalog():
    assert (
        frozenset(
            {
                "check_math",
                "solve_subproblem",
                "retrieve_textbook",
                "get_prerequisites",
                "make_figure",
            }
        )
        == TOOL_NAMES
    )


async def test_check_math_valid_equivalent_expression(monkeypatch):
    calls: list[tuple[str, str]] = []

    async def fake_equivalent(a, b, **kwargs):
        calls.append((a, b))
        return True

    monkeypatch.setattr(ta_tools.mathcheck, "exprs_equivalent", fake_equivalent)

    out = await _run("check_math", {"expr": "2 sin x cos x", "expected": "sin 2x"})

    assert out["ok"] is True
    assert out["tool"] == "check_math"
    assert out["reason"] is None
    assert out["result"]["verdict"] == "valid"
    assert calls == [("2 sin x cos x", "sin 2x")]


async def test_check_math_exact_match_with_real_mathcheck():
    # 归一化精确等价走确定性快通道，不需要沙箱即可返回 valid
    out = await _run("check_math", {"expr": "sin(2x)", "expected": "sin(2x)"})

    assert out["ok"] is True
    assert out["result"]["verdict"] == "valid"
    assert out["result"]["method"] == "sympy_equivalence"


async def test_check_math_invalid_expression_is_invalid(monkeypatch):
    async def fake_equivalent(a, b, **kwargs):
        return False

    monkeypatch.setattr(ta_tools.mathcheck, "exprs_equivalent", fake_equivalent)

    out = await _run("check_math", {"expr": "sin x", "expected": "cos x"})

    assert out["ok"] is True
    assert out["result"]["verdict"] == "invalid"


async def test_check_math_unknown_when_sandbox_raises(monkeypatch):
    async def boom(a, b, **kwargs):
        raise RuntimeError("sandbox down")

    monkeypatch.setattr(ta_tools.mathcheck, "exprs_equivalent", boom)

    out = await _run("check_math", {"expr": "2sinxcosx", "expected": "sin2x"})

    assert out["ok"] is True
    assert out["result"]["verdict"] == "unknown"
    assert out["reason"] is None


async def test_check_math_rejects_missing_args_without_calling_sandbox():
    out = await _run("check_math", {"expr": "", "expected": "sin2x"})
    assert out["ok"] is False
    assert out["reason"] == "invalid_args"


async def test_solve_subproblem_returns_pending_when_plan_has_no_steps():
    out = await _run(
        "solve_subproblem",
        {"sub_question_id": "q1", "focus": "定义域"},
        plan=_plan(steps=[], solve_pending=True),
    )

    assert out["ok"] is True
    assert out["result"]["status"] == "pending"
    assert "final_answer" not in out["result"]


async def test_solve_subproblem_filters_by_focus_and_hides_final_answer():
    plan = {
        "steps": [
            {"assertion": "由 sin x ≠ 0 得 x ≠ kπ", "reason": "分母不为零"},
            {"assertion": "f(x)=2cos^2 x−2cos x", "reason": "二倍角化简"},
            {"assertion": "f(x) 的单调递减区间为 (π/2,π)", "reason": "求单调区间"},
            {"assertion": "m 的取值范围是 (0,1)", "reason": "第二问"},
            {"assertion": "另一个未来步骤", "reason": "超出上限"},
        ],
        "final_answer": "答案 61/25",
        "solve_pending": False,
    }
    st = _state()
    out = await _run(
        "solve_subproblem",
        {"sub_question_id": "q1", "focus": "单调递减区间"},
        st=st,
        plan=plan,
    )
    assert out["ok"] is True
    assert out["result"]["status"] == "ready"
    assert len(out["result"]["steps"]) <= 4
    assert out["result"]["steps"][0]["assertion"].startswith("f(x) 的单调递减区间")
    assert "final_answer" not in out["result"]

    st["disclosure"]["revealed_milestones"] = ["m1"]
    revealed = await _run(
        "solve_subproblem",
        {"sub_question_id": "q1", "focus": "单调递减区间"},
        st=st,
        plan=plan,
    )
    assert revealed["result"]["final_answer"] == "答案 61/25"


async def test_retrieve_textbook_returns_degraded_when_no_rag():
    out = await _run("retrieve_textbook", {"query": "sinx=0 的解"})

    assert out["ok"] is True
    assert out["result"]["chunks"] == []
    assert out["result"]["degraded"] == "rag_unavailable"


async def test_retrieve_textbook_returns_real_chunks(monkeypatch):
    fake = FakeRag(
        [
            {
                "chunk_id": "c1",
                "doc_title": "必修一",
                "quote": "函数定义域是使解析式有意义的自变量取值范围。",
                "kp_code": "KP-DOMAIN",
                "score": 0.9,
            },
            {"chunk_id": "c2", "doc_title": "必修一", "quote": "分母不能为零。"},
            {"chunk_id": "c3", "doc_title": "必修一", "quote": "正弦函数在 sin x=0 处无定义。"},
        ]
    )
    out = await _run(
        "retrieve_textbook", {"query": "定义域", "kp_code": "KP-DOMAIN"}, ctx=FakeCtx(rag=fake)
    )

    assert out["ok"] is True
    assert out["result"]["degraded"] is None
    assert out["result"]["chunks"][0]["chunk_id"] == "c1"
    assert out["result"]["citations"][0]["chunk_id"] == "c1"
    assert fake.calls and fake.calls[0]["kp_codes"] == ["KP-DOMAIN"]


async def test_retrieve_textbook_reports_retrieval_failed_on_exception(monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("rag offline")

    monkeypatch.setattr(ta_tools.g4knowledge, "retrieve", boom)

    out = await _run("retrieve_textbook", {"query": "定义域"})

    assert out["ok"] is False
    assert out["reason"] == "retrieval_failed"
    assert out["result"] is None


async def test_get_prerequisites_allows_zero_edges(monkeypatch):
    import app.services.kp_graph as kp_graph

    async def fake_layers(db, kp_code, *, max_depth=3):
        return []

    monkeypatch.setattr(kp_graph, "prereq_layers", fake_layers)

    out = await _run("get_prerequisites", {"kp_code": "KP-DOMAIN", "max_depth": 3})
    assert out["ok"] is True
    assert out["result"]["kp_code"] == "KP-DOMAIN"
    assert out["result"]["layers"] == []
    assert out["result"]["count"] == 0

    missing = await _run("get_prerequisites", {})
    assert missing["ok"] is False
    assert missing["reason"] == "no_kp_code"


async def test_get_prerequisites_returns_layers(monkeypatch):
    import app.services.kp_graph as kp_graph

    async def fake_layers(db, kp_code, *, max_depth=3):
        assert kp_code == "KP-TRIG"
        assert max_depth == 2
        return [{"kp_code": "KP-FUNC", "kp_name": "函数概念", "depth": 1, "confidence": 0.9}]

    monkeypatch.setattr(kp_graph, "prereq_layers", fake_layers)

    out = await _run("get_prerequisites", {"kp_code": "KP-TRIG", "max_depth": 2})
    assert out["ok"] is True
    assert out["result"]["count"] == 1
    assert out["result"]["layers"][0]["kp_code"] == "KP-FUNC"


async def test_make_figure_rejects_invalid_params():
    out = await _run("make_figure", {"type": "not_a_figure", "params": {}})

    assert out["ok"] is False
    assert out["reason"] == "invalid_figure_params"
    assert out["result"] is None
    assert out["detail"]


async def test_make_figure_renders_frames():
    out = await _run(
        "make_figure",
        {
            "type": "function",
            "params": {
                "curves": [{"expr": "sin(x)"}],
                "x_range": [-7, 7],
                "y_range": [-2, 2],
            },
            "caption": "y=sin x 的图像",
        },
    )

    assert out["ok"] is True
    assert out["result"]["frames"]
    assert out["result"]["frames"][0]["data_uri"].startswith("data:image/svg+xml;base64,")
    assert out["result"]["caption"] == "y=sin x 的图像"


async def test_unknown_tool_returns_ok_false():
    out = await _run("delete_everything", {"anything": True})

    assert out == {
        "ok": False,
        "tool": "delete_everything",
        "result": None,
        "reason": "unknown_tool",
    }
