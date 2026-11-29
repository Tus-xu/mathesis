"""student_agent: tool_invocations.idempotency_key 唯一约束（设计 §3.4 R4 / 计划 Task 4）

工具调用幂等键的 DB 级底线：``idempotency_key`` 全局唯一。
- ``tool_invocations`` 表无 ``user_id`` 列，故按 R4 采用 **idempotency_key 全局唯一**；
- PG 唯一约束对 NULL 不生效 —— 未落键（pending）的行可置 NULL，不互相冲突；
- 幂等键本身由 ``(conversation_id, user_client_msg_id, tool, normalized_target)``
  派生（见 ``app/agent/ledger.py``），不含 args。

revision: sa_tool_invocation_unique
down: curriculum_001_topic_layer（当时的单一 head）
"""

import sqlalchemy as sa

from alembic import op

revision = "sa_tool_invocation_unique"
down_revision = "curriculum_001_topic_layer"
branch_labels = None
depends_on = None

_CONSTRAINT = "uq_tool_invocations_idempotency_key"


def _constraint_exists() -> bool:
    insp = sa.inspect(op.get_bind())
    try:
        constraints = insp.get_unique_constraints("tool_invocations")
    except sa.exc.NoSuchTableError:
        return False
    return any(c.get("name") == _CONSTRAINT for c in constraints)


def upgrade() -> None:
    if not _constraint_exists():
        op.create_unique_constraint(_CONSTRAINT, "tool_invocations", ["idempotency_key"])


def downgrade() -> None:
    if _constraint_exists():
        op.drop_constraint(_CONSTRAINT, "tool_invocations", type_="unique")
