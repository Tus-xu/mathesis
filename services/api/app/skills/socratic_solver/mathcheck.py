"""sympy 等价比较与表达式结构比对的公共函数（CHAIN-DESIGN §5.6 / B3）

从 main._judge 的快速通道（原 main.py:3861-3883）函数级搬移抽出——
judge 快速通道、assemble 拼装判定、cloze 逐空判定共用同一套语义：
extract_math_expr 抽式 → 变量集合门（防「恰好等价的无关式」）→ 沙箱等价比较。

纪律：本模块保持薄——不做 LLM、不碰 plan/DB；异步等价比较通过注入的
equivalence_fn 完成（调用方传模块级引用，测试 patch 点不被破坏）。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from app.skills.socratic_solver.parsing import (
    extract_math_expr,
    extract_unique_math_expr,
    normalize_for_compare,
)

# 快速通道变量门槛的函数名白名单（原 main._JUDGE_FN_TOKENS，C-P2-13 同源）
FN_TOKENS = frozenset(
    {
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "log",
        "ln",
        "exp",
        "sqrt",
        "pi",
        "arcsin",
        "arccos",
        "arctan",
    }
)

EquivalenceFn = Callable[[str, str, int], Awaitable[dict[str, Any]]]


def variable_gate_ok(student_expr: str, step_expr: str) -> bool:
    """变量集合门（C-P2-13）：纯数值式放行；含变量式要求变量集合有交集。

    防「学生式与断言式恰好数学等价但属于无关对象」（如把抛物线的 a 与
    数列的 a 混同）的误判 correct。
    """
    toks_s = set(re.findall(r"[A-Za-z]+", student_expr)) - FN_TOKENS
    toks_t = set(re.findall(r"[A-Za-z]+", step_expr)) - FN_TOKENS
    return (not toks_s and not toks_t) or bool(toks_s & toks_t)


async def exprs_equivalent(
    a: str,
    b: str,
    *,
    equivalence_fn: EquivalenceFn | None = None,
    timeout_ms: int = 2000,
) -> bool | None:
    """两条裸表达式等价比较（assemble/cloze 判定复用）。

    先做 normalize 精确等价（零成本确定性），不等再走沙箱 sympy；
    沙箱异常/超时返回 None（不可判定，调用方回落文本通道）。
    """
    if normalize_for_compare(a) == normalize_for_compare(b):
        return True
    fn = equivalence_fn
    if fn is None:
        from app.providers.sandbox import check_equivalence as fn  # type: ignore[no-redef]
    try:
        eq = await fn(a, b, timeout_ms)
        return eq.get("verdict") == "correct"
    except Exception:
        return None


async def judge_fastpath(
    message: str,
    assertion: str,
    *,
    equivalence_fn: EquivalenceFn | None = None,
    timeout_ms: int = 2000,
) -> bool | None:
    """判答 sympy 快速通道（原 main._judge 前段整体搬移，KEEP 语义）。

    返回 True=等价可判 correct；False=抽出了式但不等价（继续走 LLM 判答）；
    None=没有可比对式（快速通道不适用）。
    """
    # T05 P0：多公式断言不能走「取最后一个片段」的 sympy 快速通道——
    # 否则学生提交 `(1,+∞)` 这类片段也会被判 correct。断言必须恰好一个行内
    # 公式；学生输入仍用通用抽取（支持无 $ 的直接输入），片段只在单一断言下比较。
    student_expr = extract_math_expr(message)
    step_expr = extract_unique_math_expr(assertion or "")
    if not (student_expr and step_expr):
        return None
    if not variable_gate_ok(student_expr, step_expr):
        return None
    eq = await exprs_equivalent(
        student_expr, step_expr, equivalence_fn=equivalence_fn, timeout_ms=timeout_ms
    )
    return bool(eq) if eq is not None else None


# ========== 表达式结构比对（assemble 差异定位，确定性、零 IO） ==========

_STRUCT_TOKEN_RE = re.compile(
    r"\d+\.?\d*|[A-Za-z]+|['′]+|[+\-*/^=<>≤≥(){}]|\\frac|\\sqrt|\\pi"
)


def tokenize_expr(text: str) -> list[str]:
    """表达式线性化 token 切分（数字/变量/运算符/常用 LaTeX 命令）。"""
    return _STRUCT_TOKEN_RE.findall(text or "")


def first_divergence(expected: str, actual: str) -> dict | None:
    """结构比对找第一处分叉（assemble 反馈用：系数/符号/项数差异定位）。

    返回 {"index": i, "expected": tok, "actual": tok, "kind": "sign"|"value"|"structure"}
    或 {"index": i, "expected": tok, "actual": None, "kind": "missing"}（右侧提前结束）；
    无分叉（token 序列一致）返回 None。
    """
    te = tokenize_expr(expected)
    ta = tokenize_expr(actual)
    n = max(len(te), len(ta))
    for i in range(n):
        e = te[i] if i < len(te) else None
        a = ta[i] if i < len(ta) else None
        if e == a:
            continue
        if e is not None and a is not None and e.lstrip("-") == a.lstrip("-"):
            kind = "sign"  # 仅符号相反
        elif (e is None or a is None) or (
            (e and e[0].isdigit() or e in {"\\frac"}) and (a and a[0].isdigit() or a in {"\\frac"})
        ):
            kind = "value"
        else:
            kind = "structure"
        return {"index": i, "expected": e, "actual": a, "kind": kind}
    return None
