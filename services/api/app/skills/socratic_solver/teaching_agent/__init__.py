"""teaching_agent_v1：学生端引导式教学新引擎（当前唯一推荐路线）。

本包接管 ``TutorSession.plan["engine"] == "teaching_agent_v1"`` 的新会话；
``guided_v4`` / V2 / V3 只保留为旧会话兼容，不得在此之外新增教学能力。
状态存放在 ``plan["ta"]``；路由说明见 ``docs/architecture/GUIDED-SOLVING-ROUTES.md``。

模块：状态模型（state）、回合契约（contracts）、工具（tools）、
上下文/披露（context/disclosure）、判答（judge）、知识卡（knowledge_card）、
回合引擎（engine）。引擎级入口由本包统一转发。
"""

from __future__ import annotations

from .engine import enter_guided, handle_message, initial_plan_payload, is_ta_session
from .state import ENGINE, SCHEMA_VERSION

__all__ = [
    "ENGINE",
    "SCHEMA_VERSION",
    "enter_guided",
    "handle_message",
    "initial_plan_payload",
    "is_ta_session",
]
