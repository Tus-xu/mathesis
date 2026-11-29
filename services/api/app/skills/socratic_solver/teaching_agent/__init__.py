"""teaching_agent_v1：学生端引导式教学新引擎。

本包只接管 ``TutorSession.plan["engine"] == "teaching_agent_v1"`` 的新会话；
旧 reading / V3 / V4 链路保持原样。状态存放在 ``plan["ta"]``。

当前分阶段交付：状态模型（state）、回合契约（contracts）、工具（tools）、
上下文/披露（context/disclosure）、判答（judge）、回合引擎（engine）。
引擎级导出（``is_ta_session`` / ``initial_plan_payload`` / ``enter_guided`` /
``handle_message``）在 engine 模块落地后由本包转发，避免早期任务引入
不存在的模块依赖。
"""

from __future__ import annotations

from .state import ENGINE, SCHEMA_VERSION

__all__ = ["ENGINE", "SCHEMA_VERSION"]
