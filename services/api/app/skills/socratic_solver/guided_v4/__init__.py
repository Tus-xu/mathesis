"""guided_v4：引导式解题 v4 纯函数层与编排层。

**状态：LIVE COMPAT（旧会话兼容层），禁止新功能开发依赖。**

- 只服务 ``plan.engine=guided_v4`` 的既有会话，以及显式
  ``TEACHING_AGENT_ENABLED=0`` + ``GUIDED_ENGINE_V4=1`` 的本地回归。
- 新会话/新能力一律进入 ``teaching_agent/``（teaching_agent_v1）。
- 本包不生成、不存储、不读取任何教学步骤序列（``plan.steps``）。
"""

from .budget import (
    CLOSING_KINDS,
    FREE_KINDS,
    TRANSITION_KINDS,
    can_spend,
    segment_bridge_ready,
    spend,
)
from .dialogue import (
    TurnIntent,
    answer_completed,
    consume_resume_ticket,
    parse_intent,
    pause_for_question,
    restore_checkpoint,
)
from .long_output import (
    TruncatedOutput,
    ensure_complete,
    parse_json_object,
    strip_reasoning,
    trim_to_sentences,
)
from .state import (
    GOAL_MAX_MOVES,
    MOVES_LIMIT,
    MOVES_TARGET,
    SEGMENT_MAX_MOVES,
    SEGMENT_RESERVE,
    ensure_state,
    new_state,
    plan_segments,
    public_snapshot,
)
from .verification import VERIFICATION_MODE, verify_claims

__all__ = [
    "CLOSING_KINDS",
    "FREE_KINDS",
    "GOAL_MAX_MOVES",
    "MOVES_LIMIT",
    "MOVES_TARGET",
    "SEGMENT_MAX_MOVES",
    "SEGMENT_RESERVE",
    "TRANSITION_KINDS",
    "TruncatedOutput",
    "VERIFICATION_MODE",
    "TurnIntent",
    "answer_completed",
    "can_spend",
    "consume_resume_ticket",
    "ensure_complete",
    "ensure_state",
    "new_state",
    "parse_intent",
    "parse_json_object",
    "pause_for_question",
    "plan_segments",
    "public_snapshot",
    "restore_checkpoint",
    "segment_bridge_ready",
    "spend",
    "strip_reasoning",
    "trim_to_sentences",
    "verify_claims",
]
