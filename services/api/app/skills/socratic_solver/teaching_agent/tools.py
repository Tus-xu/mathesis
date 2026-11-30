"""teaching_agent_v1 按需工具适配器（Task 3）。

模型只能“请求工具”，不能直接改状态；每个工具返回统一的
``{"ok": bool, "tool": name, "result": ..., "reason": str|None}``，失败时由模型
诚实降级，不抛出到回合循环。

复用纪律（不建第二套内核）：
- ``check_math`` → ``mathcheck.exprs_equivalent``（沙箱 SymPy；不执行任意代码）；
- ``solve_subproblem`` → 现有后台求解结果 ``plan["steps"]`` / ``plan["final_answer"]``
  （按 focus 裁剪，未就绪诚实返回 pending；未 reveal 不下发 final_answer）；
- ``retrieve_textbook`` → ``guided_v4.knowledge.retrieve``（唯一 RAG 入口）；
- ``get_prerequisites`` → ``app.services.kp_graph.prereq_layers``（0 层是合法结果）；
- ``make_figure`` → ``app.services.figure_renderer`` 校验 + 确定性帧渲染。
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import structlog

from app.services import figure_renderer, kp_graph

from .. import mathcheck
from ..guided_v4 import knowledge as g4knowledge

logger = structlog.get_logger(__name__)

TOOL_NAMES = frozenset(
    {"check_math", "solve_subproblem", "retrieve_textbook", "get_prerequisites", "make_figure"}
)

TOOL_DESCRIPTIONS = {
    "check_math": "比较两条表达式是否数学等价（SymPy 沙箱；超时/异常返回 unknown）",
    "solve_subproblem": "读取当前子问题的参考解局部事实（未就绪返回 pending，不泄露终答）",
    "retrieve_textbook": "检索真实教材切片与引用（无命中/无 RAG 时 degraded）",
    "get_prerequisites": "查询知识图谱前置链（0 条边也是合法结果）",
    "make_figure": "校验并渲染确定性数学图形帧",
}

# 单工具超时（设计 §11 风险缓解：工具慢/失败不得拖垮回合）。
TOOL_TIMEOUT_SECONDS = 20.0

_MAX_SOLVE_STEPS = 4
_FOCUS_SPLIT_RE = re.compile(r"[\s·•|/\\,，。;；:：()（）\[\]【】\-—_]+")
_FOCUS_STOPWORDS = frozenset({"第", "问", "问题", "步骤", "这一", "一步"})


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _ok(tool: str, result: Any) -> dict:
    return {"ok": True, "tool": tool, "result": result, "reason": None}


def _fail(tool: str, reason: str, *, detail: str | None = None) -> dict:
    payload: dict = {"ok": False, "tool": tool, "result": None, "reason": reason}
    if detail:
        payload["detail"] = detail[:300]
    return payload


def _revealed(st: dict) -> bool:
    disclosure = st.get("disclosure")
    disclosure = disclosure if isinstance(disclosure, dict) else {}
    revealed = disclosure.get("revealed_milestones")
    return bool(revealed) if isinstance(revealed, list) else False


def _focus_keywords(focus: str) -> list[str]:
    parts = _FOCUS_SPLIT_RE.split(focus or "")
    return [
        part.strip()
        for part in parts
        if len(part.strip()) >= 2 and part.strip() not in _FOCUS_STOPWORDS
    ]


def _select_steps(steps: list, focus: str) -> list[dict]:
    """按 focus 关键词筛参考步骤（最多 4 条；无命中时退回前 4 条）。"""
    normalized: list[tuple[str, str]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        assertion = _text(step.get("assertion"))
        if not assertion:
            continue
        normalized.append((assertion, _text(step.get("reason"))))
    keywords = _focus_keywords(focus)
    if keywords:
        matched = [
            item
            for item in normalized
            if any(keyword in item[0] or keyword in item[1] for keyword in keywords)
        ]
        if matched:
            normalized = matched
    return [
        {"assertion": assertion, "reason": reason}
        for assertion, reason in normalized[:_MAX_SOLVE_STEPS]
    ]


def _sub_question_for(st: dict, focus: str) -> str | None:
    problem = st.get("problem")
    problem = problem if isinstance(problem, dict) else {}
    questions = problem.get("sub_questions")
    if not isinstance(questions, list):
        return None
    for question in questions:
        if not isinstance(question, dict):
            continue
        label = _text(question.get("label"))
        text = _text(question.get("text"))
        if (label and label in focus) or (text and text[:10] in focus):
            return _text(question.get("id")) or None
    return None


async def _check_math(args: dict, *, st: dict, plan: dict) -> dict:
    expr = _text(args.get("expr"))
    expected = _text(args.get("expected"))
    if not expr or not expected:
        return _fail("check_math", "invalid_args")
    try:
        equivalent = await mathcheck.exprs_equivalent(expr, expected)
    except Exception as exc:  # noqa: BLE001 - 沙箱不可用不得判错
        logger.info("teaching_agent.check_math_failed", error=str(exc)[:160])
        equivalent = None
    if equivalent is None:
        verdict = "unknown"
    elif equivalent:
        verdict = "valid"
    else:
        verdict = "invalid"
    return _ok(
        "check_math",
        {
            "verdict": verdict,
            "expr": expr,
            "expected": expected,
            "method": "sympy_equivalence",
        },
    )


async def _solve_subproblem(args: dict, *, st: dict, plan: dict) -> dict:
    steps_raw = plan.get("steps")
    steps = steps_raw if isinstance(steps_raw, list) else []
    sub_question_id = _text(args.get("sub_question_id")) or None
    if not steps or plan.get("solve_pending"):
        return _ok(
            "solve_subproblem",
            {"status": "pending", "sub_question_id": sub_question_id},
        )

    focus = _text(args.get("focus")) or _text(st.get("focus"))
    result = {
        "status": "ready",
        "sub_question_id": sub_question_id or _sub_question_for(st, focus),
        "focus": focus,
        "steps": _select_steps(steps, focus),
        "total_steps": len(steps),
    }
    if _revealed(st) or args.get("allow_final") is True:
        result["final_answer"] = _text(plan.get("final_answer"))
    return _ok("solve_subproblem", result)


async def _retrieve_textbook(args: dict, *, ctx: Any, session: Any, st: dict) -> dict:
    query = _text(args.get("query"))
    if not query:
        return _fail("retrieve_textbook", "invalid_args")

    problem = ""
    problem_raw = st.get("problem")
    if isinstance(problem_raw, dict):
        problem = _text(problem_raw.get("text"))
    if not problem:
        problem = _text(getattr(session, "question_text", ""))
    focus = _text(args.get("focus")) or _text(st.get("focus"))

    kp_codes_raw = args.get("kp_codes")
    if isinstance(kp_codes_raw, str):
        kp_codes: list[str] | None = [kp_codes_raw] if kp_codes_raw else None
    elif isinstance(kp_codes_raw, list):
        kp_codes = [str(code) for code in kp_codes_raw if code]
    else:
        kp_codes = None
    kp_code = _text(args.get("kp_code"))
    if kp_code and not kp_codes:
        kp_codes = [kp_code]

    try:
        kctx = await g4knowledge.retrieve(
            getattr(ctx, "db", None),
            getattr(ctx, "rag", None),
            problem,
            focus,
            query,
            kp_codes=kp_codes,
        )
    except Exception as exc:  # noqa: BLE001 - 检索故障必须诚实降级
        logger.warning("teaching_agent.retrieve_failed", error=str(exc)[:200])
        return _fail("retrieve_textbook", "retrieval_failed")

    chunks = [chunk for chunk in (getattr(kctx, "chunks", None) or []) if isinstance(chunk, dict)]
    citations = [
        {
            "chunk_id": str(chunk.get("chunk_id") or ""),
            "doc_title": str(chunk.get("doc_title") or "教材"),
            "quote": str(chunk.get("quote") or "")[:160],
        }
        for chunk in chunks[:4]
        if chunk.get("chunk_id")
    ]
    return _ok(
        "retrieve_textbook",
        {
            "query": str(getattr(kctx, "query", "") or query),
            "chunks": chunks,
            "citations": citations,
            "coverage": float(getattr(kctx, "coverage", 0.0) or 0.0),
            "degraded": getattr(kctx, "degraded", None),
            "trace_id": str(getattr(kctx, "trace_id", "") or ""),
        },
    )


def _as_depth(value: Any, default: int = 3) -> int:
    try:
        depth = int(value)
    except (TypeError, ValueError):
        return default
    return min(4, max(1, depth))


async def _get_prerequisites(args: dict, *, ctx: Any) -> dict:
    code = _text(args.get("kp_code")) or _text(args.get("code"))
    if not code:
        return _fail("get_prerequisites", "no_kp_code")
    max_depth = _as_depth(args.get("max_depth", 3))
    try:
        layers_raw = await kp_graph.prereq_layers(
            getattr(ctx, "db", None), code, max_depth=max_depth
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("teaching_agent.prereq_failed", kp_code=code, error=str(exc)[:200])
        return _fail("get_prerequisites", "prereq_failed")
    layers = (
        [dict(item) for item in layers_raw if isinstance(item, dict)]
        if isinstance(layers_raw, list)
        else []
    )
    return _ok(
        "get_prerequisites",
        {"kp_code": code, "max_depth": max_depth, "layers": layers, "count": len(layers)},
    )


async def _make_figure(args: dict) -> dict:
    fig: dict = {}
    for key in ("type", "params", "view", "size", "labels", "style"):
        if key in args:
            fig[key] = args[key]
    if not isinstance(fig.get("type"), str) or not isinstance(fig.get("params"), dict):
        return _fail("make_figure", "invalid_figure_params", detail="type/params 缺失或类型非法")
    caption = _text(args.get("caption"))
    try:
        figure_renderer.validate_figure_params(fig)
        payload = figure_renderer.render_figure_frames(fig, caption=caption)
    except figure_renderer.FigureParamsError as exc:
        return _fail("make_figure", "invalid_figure_params", detail=str(exc))
    except Exception as exc:  # noqa: BLE001 - 渲染失败不阻断讲解流
        logger.warning("teaching_agent.figure_failed", error=str(exc)[:200])
        return _fail("make_figure", "figure_render_failed", detail=str(exc))
    return _ok("make_figure", payload)


async def execute_tool(
    name: str,
    args: dict,
    *,
    ctx: Any,
    session: Any,
    st: dict,
    plan: dict,
    chat_fn: Any,
) -> dict:
    """执行一个工具请求；统一返回 ``{ok, tool, result, reason}``。

    - 未知工具 / 非法参数 / 超时 / 内部异常都转为 ``ok: false``（check_math 的
      沙箱异常例外：``verdict="unknown"``，不判错）；
    - 工具不得修改 ``st`` / ``plan``，也不执行任意代码。
    """
    tool = _text(name)
    if tool not in TOOL_NAMES:
        return _fail(tool or "unknown", "unknown_tool")
    call_args = args if isinstance(args, dict) else {}
    state = st if isinstance(st, dict) else {}
    plan_dict = plan if isinstance(plan, dict) else {}

    try:
        if tool == "check_math":
            return await asyncio.wait_for(
                _check_math(call_args, st=state, plan=plan_dict),
                timeout=TOOL_TIMEOUT_SECONDS,
            )
        if tool == "solve_subproblem":
            return await asyncio.wait_for(
                _solve_subproblem(call_args, st=state, plan=plan_dict),
                timeout=TOOL_TIMEOUT_SECONDS,
            )
        if tool == "retrieve_textbook":
            return await asyncio.wait_for(
                _retrieve_textbook(call_args, ctx=ctx, session=session, st=state),
                timeout=TOOL_TIMEOUT_SECONDS,
            )
        if tool == "get_prerequisites":
            return await asyncio.wait_for(
                _get_prerequisites(call_args, ctx=ctx),
                timeout=TOOL_TIMEOUT_SECONDS,
            )
        return await asyncio.wait_for(
            _make_figure(call_args),
            timeout=TOOL_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        if tool == "check_math":
            return _ok(
                "check_math",
                {
                    "verdict": "unknown",
                    "expr": _text(call_args.get("expr")),
                    "expected": _text(call_args.get("expected")),
                    "method": "timeout",
                },
            )
        return _fail(tool, "tool_timeout")
    except Exception as exc:  # noqa: BLE001 - 最外层安全网：工具失败不打断模型循环
        logger.warning("teaching_agent.tool_failed", tool=tool, error=str(exc)[:200])
        return _fail(tool, "tool_failed")


__all__ = ["TOOL_DESCRIPTIONS", "TOOL_NAMES", "TOOL_TIMEOUT_SECONDS", "execute_tool"]
