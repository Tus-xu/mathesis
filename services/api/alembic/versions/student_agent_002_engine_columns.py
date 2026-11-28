"""student_agent: conversations.agent_engine + focus 两列（设计 §3.2 / 计划 Task 13）

会话级引擎灰度最小增量：
- ``agent_engine VARCHAR(32) NULL``：``legacy`` / ``student_agent``；NULL = legacy；
- ``focus JSONB NULL``：``FocusRef`` 快照（当前聚焦对象；缺失时从
  tutor_sessions / quiz / error 推导）。

纯加法迁移，不改动既有列与数据。

revision: sa_conversation_engine
down: sa_tool_invocation_unique
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "sa_conversation_engine"
down_revision = "sa_tool_invocation_unique"
branch_labels = None
depends_on = None


def _column_names() -> set[str]:
    insp = sa.inspect(op.get_bind())
    try:
        return {c["name"] for c in insp.get_columns("conversations")}
    except sa.exc.NoSuchTableError:
        return set()


def upgrade() -> None:
    cols = _column_names()
    if "agent_engine" not in cols:
        op.add_column(
            "conversations", sa.Column("agent_engine", sa.String(32), nullable=True)
        )
    if "focus" not in cols:
        op.add_column("conversations", sa.Column("focus", JSONB(), nullable=True))


def downgrade() -> None:
    cols = _column_names()
    if "focus" in cols:
        op.drop_column("conversations", "focus")
    if "agent_engine" in cols:
        op.drop_column("conversations", "agent_engine")
