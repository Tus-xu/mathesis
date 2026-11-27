"""guided_v4 验证策略扩展点（当前：模型自洽）。

产品决策（2026-11-27）：本轮不接入 SymPy / 交叉验证。单路 solver 成稿 +
自洽检查记为 ``self_consistency``，用于内部证据与卡片标注；不把 SymPy 作为
验收门禁，也不在讲解前阻塞等待符号验证。

后续接入 SymPy / 交叉验证时，只需：
1. 实现 ``verify_claims``（或新的 verifier 模块），把能验证的 claim 标为
   ``verification="sympy" | "substitution" | "sample"``；
2. 在 ``belief.build_belief`` 返回前调用它；
3. 前端已按 ``verification`` 字段显示不同标签，无需改协议。

当前实现刻意是 no-op：不改变 claim 的 ``verified`` / ``verification``，
避免在没有真实核验器时伪造“已核验”。
"""

from __future__ import annotations

from typing import Any

VERIFICATION_MODE = "model_self_consistency"


def verify_claims(
    claims: list[dict[str, Any]],
    *,
    solve_plan: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """当前验证策略：原样返回。

    ``solve_plan`` 预留给后续 SymPy/交叉验证实现读取 steps/tool_calls。
    """
    _ = solve_plan
    return claims


__all__ = ["VERIFICATION_MODE", "verify_claims"]
