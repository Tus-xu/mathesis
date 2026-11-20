"""Deterministic fixtures for the R4 prototype (no production data)."""

from __future__ import annotations

from .runtime import DpSpec, Edge, KG, Node, Problem


def _cloze(prompt: str, blanks: dict, criterion_id: str,
           interval: bool = False, closure: bool = False) -> dict:
    truth = {"blanks": blanks}
    if interval:
        truth["interval"] = True
        truth["endpoint_closure_equiv"] = closure
    return {
        "form": "cloze",
        "prompt": prompt,
        "truth": truth,
        "tax_tier": "T1",
        "criterion_id": criterion_id,
    }


def make_conic() -> Problem:
    subst_repair = {
        "probe": _cloze(
            "前置探测：把 y=x+1 代入 x²/4+y²=1，整理后 x² 的系数是多少？",
            {"a": ["5/4", "1.25"]},
            "subst-probe",
        ),
        "teach": {
            "form": "teach_card",
            "prompt": "补位微课：直线与圆锥曲线联立的关键，是先把 y=kx+b 代入曲线，整理成关于 x 的二次方程。",
            "tax_tier": "T0",
            "criterion_id": "subst-teach",
        },
        "check": _cloze(
            "检验：把 y=x+1 代入 x²/4+y²=1，写出二次项与一次项系数。",
            {"a": ["5/4", "1.25"], "b": ["2"]},
            "subst-check",
        ),
        "transfer": _cloze(
            "迁移：把 y=kx+2 代入 x²/9+y²/4=1，写出二次项与一次项系数。",
            {"a": ["1/9+k^2/4", "k^2/4+1/9"], "b": ["k"]},
            "subst-transfer",
        ),
        "reentry": _cloze(
            "回到原题：由 (1+4k²)x²+8kx=0，写出 x1+x2。",
            {"sum": ["-8k/(1+4k^2)", "-8k/(4k^2+1)"]},
            "vieta-reentry",
        ),
    }
    nodes = {
        "MATH-CONIC-SUBST": Node(
            "MATH-CONIC-SUBST", "联立消元", "procedure",
            teachability={"material": "kb:conic-subst", "verify_template": "cloze:2"},
            repair=subst_repair,
        ),
        "MATH-QE-VIETA": Node(
            "MATH-QE-VIETA", "韦达定理", "procedure",
            teachability={"material": "kb:vieta", "verify_template": "cloze:2"},
        ),
        "MATH-CONIC-PERP": Node(
            "MATH-CONIC-PERP", "垂直条件", "condition_judgment",
            teachability={"material": "kb:perp", "verify_template": "cloze:set"},
        ),
    }
    edges = [
        Edge("MATH-QE-VIETA", "MATH-CONIC-SUBST", 0.85, "procedural"),
        Edge("MATH-CONIC-PERP", "MATH-QE-VIETA", 0.70, "conceptual"),
    ]
    dp1 = DpSpec(
        "dp1", "MATH-CONIC-SUBST", "expression",
        "把直线代入椭圆并整理成二次方程",
        _cloze(
            "联立 y=kx+1 与 x²/4+y²=1，写出整理后 x² 与 x 的系数。",
            {"a": ["1+4k^2", "4k^2+1"], "b": ["8k"]},
            "conic-subst",
        ),
    )
    dp2 = DpSpec(
        "dp2", "MATH-QE-VIETA", "expression",
        "用韦达定理写出 x1+x2 与 x1x2",
        _cloze(
            "由 (1+4k²)x²+8kx=0，写出 x1+x2 与 x1x2。",
            {"sum": ["-8k/(1+4k^2)", "-8k/(4k^2+1)"], "prod": ["0"]},
            "conic-vieta",
        ),
    )
    dp3 = DpSpec(
        "dp3", "MATH-CONIC-PERP", "explanation",
        "用垂直条件求 k",
        {
            "form": "cloze",
            "prompt": "由 x1x2+y1y2=0（其中 y1y2=(1-4k²)/(1+4k²)），求 k 的所有值。",
            "truth": {"mode": "set", "values": ["1/2", "-1/2"]},
            "tax_tier": "T1",
            "criterion_id": "conic-perp",
        },
        transfer_spec={
            "item_id": "conic-final",
            "criterion_id": "conic-final",
            "structure_tag": "conic-perp",
            "surface_tag": "line-intercept-2",
            "surface_change_type": "parameter",
            "verified_by": "expert",
        },
    )
    return Problem(
        problem_id="conic-midpoint-chord",
        difficulty_prior=0.55,
        dp_plan=[dp1, dp2, dp3],
        kg=KG(nodes, edges),
        final_transfer={
            "form": "cloze",
            "prompt": "迁移：椭圆 x²/4+y²=1 与 y=kx+2 交于 A,B，且 OA·OB=0，求 k。",
            "truth": {"mode": "set", "values": ["2", "-2"]},
            "tax_tier": "T1",
            "criterion_id": "conic-final",
        },
        p_prior={"dp1": 0.70, "dp2": 0.55, "dp3": 0.50},
        p_known={"MATH-CONIC-SUBST": 0.20, "MATH-QE-VIETA": 0.40,
                 "MATH-CONIC-PERP": 0.50},
        evidence_n={"MATH-CONIC-SUBST": 2, "MATH-QE-VIETA": 3,
                    "MATH-CONIC-PERP": 1},
    )


def make_function() -> Problem:
    dp = DpSpec(
        "dp1", "MATH-DERIV-MONO", "interval_set",
        "求 f(x)=x³−3x 的单调区间",
        _cloze(
            "求 f(x)=x³−3x 的单调区间（增、减各写一个区间集合）。",
            {"inc": ["(-inf,-1)U(1,inf)"], "dec": ["(-1,1)"]},
            "deriv-mono",
            interval=True,
            closure=True,
        ),
    )
    return Problem(
        problem_id="function-monotonicity",
        difficulty_prior=0.90,
        dp_plan=[dp],
        fastpath_confirm={
            "form": "sequence",
            "prompt": "快速通道确认：排出求单调区间的步骤，并选出关键理由。",
            "truth": {
                "order": ["求导", "解f'=0", "判各段符号", "写区间"],
                "correct_reason": "r1",
            },
            "options": [
                {"id": "r1", "label": "f'(x)=3(x-1)(x+1)，在(-1,1)为负"},
                {"id": "r2", "label": "因为函数图像先升后降"},
                {"id": "r3", "label": "因为 f(0)=-3<0"},
            ],
            "tax_tier": "T0",
            "criterion_id": "function-fast-confirm",
        },
        fastpath_transfer={
            "form": "cloze",
            "prompt": "迁移：求 f(x)=x³−3x² 的单调增、减区间。",
            "truth": {
                "blanks": {"inc": ["(-inf,0)U(2,inf)"], "dec": ["(0,2)"]},
                "interval": True,
                "endpoint_closure_equiv": True,
            },
            "tax_tier": "T1",
            "criterion_id": "function-fast-transfer",
        },
        p_prior={"dp1": 0.92},
        p_known={"MATH-DERIV-MONO": 0.92},
        evidence_n={"MATH-DERIV-MONO": 4},
    )


def make_guess_case() -> Problem:
    dp = DpSpec(
        "dp1", "MATH-DERIV-SIGN", "model_choice",
        "判断 f'(x) 的符号与单调性",
        {
            "form": "binary",
            "prompt": "f(x)=x³−3x 在 (-1,1) 上的单调性是？",
            "truth": {
                "correct_option": "A",
                "correct_reason": "r1",
            },
            "options": [
                {"id": "A", "label": "递减"},
                {"id": "B", "label": "递增"},
                {"id": "C", "label": "先减后增"},
            ],
            "reason_options": [
                {"id": "r1", "label": "f'(x)=3(x-1)(x+1)<0"},
                {"id": "r2", "label": "因为图像看起来下降"},
            ],
            "tax_tier": "T0",
            "criterion_id": "deriv-sign",
        },
        s9_reason={
            "form": "selfex",
            "prompt": "为什么选这个？",
            "truth": {"correct_option": "r1"},
            "options": [
                {"id": "r1", "label": "因为 f' 在区间内为负"},
                {"id": "r2", "label": "因为选项看起来对"},
            ],
            "tax_tier": "T0",
            "criterion_id": "deriv-sign-reason",
        },
        s9_transfer={
            "form": "cloze",
            "prompt": "同结构变式：f'(x)=3(x-1)(x+1)，写出 f' 的一个零点。",
            "truth": {"blanks": {"x": ["-1"]}},
            "tax_tier": "T1",
            "criterion_id": "deriv-sign-transfer",
        },
    )
    return Problem(
        problem_id="guess-audit-case",
        difficulty_prior=0.60,
        dp_plan=[dp],
        p_prior={"dp1": 0.60},
        p_known={"MATH-DERIV-SIGN": 0.60},
        evidence_n={"MATH-DERIV-SIGN": 1},
    )
