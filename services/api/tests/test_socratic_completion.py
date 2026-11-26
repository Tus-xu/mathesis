"""完成卡归因：做过知识回溯的会话，掌握度与步骤标签以回溯目标为准。

真实缺陷：双曲线题的步骤 KC 被标成「3.1.2 椭圆的简单几何性质」，
完成卡把掌握度变化记到了椭圆上。回溯目标已经由 RAG+图谱修正为
「5. 离心率」；完成卡必须跟随这个目标，并过滤不匹配的 mastery_delta。
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.skills.socratic_solver.main import SocraticSolverExecutor


def test_complete_card_follows_backtrack_focus() -> None:
    plan = {
        "steps": [
            {"kp_code": "MATH-PEP-XBIXI1-8A1801AD85", "kp_name": "3.1.2 椭圆的简单几何性质"},
            {"kp_code": "MATH-PEP-XBIXI1-8A1801AD85", "kp_name": "3.1.2 椭圆的简单几何性质"},
        ],
        "last_backtrack": {
            "target": {"kp_code": "MATH-PEP-XBIXI1-94D2D5BF6D", "kp_name": "5. 离心率"}
        },
        "_mastery_delta_cache": [
            {
                "kp_code": "MATH-PEP-XBIXI1-8A1801AD85",
                "kp_name": "3.1.2 椭圆的简单几何性质",
                "before": 0.2,
                "after": 0.4,
            },
            {
                "kp_code": "MATH-PEP-XBIXI1-94D2D5BF6D",
                "kp_name": "5. 离心率",
                "before": 0.1,
                "after": 0.3,
            },
        ],
    }
    session = SimpleNamespace(
        id=uuid.uuid4(),
        plan=plan,
        completed_at=None,
        created_at=None,
        question_text="若双曲线 C 的虚轴长为实轴长的 √7 倍，求离心率",
        hint_counts={},
        answer_requests=0,
    )
    card = SocraticSolverExecutor()._complete_card(session, outcome="complete")
    assert {s["kp_code"] for s in card["steps"]} == {"MATH-PEP-XBIXI1-94D2D5BF6D"}
    assert {s["kp_name"] for s in card["steps"]} == {"5. 离心率"}
    assert [d["kp_code"] for d in card["mastery_delta"]] == ["MATH-PEP-XBIXI1-94D2D5BF6D"]
    assert card["focus_kp"]["kp_code"] == "MATH-PEP-XBIXI1-94D2D5BF6D"
