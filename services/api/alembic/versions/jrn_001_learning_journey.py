"""完整学习旅程（AI 对话学习全链路）additive 迁移

新增：
- learning_journeys：单题学习旅程（状态/里程碑/CAS 版本号/课堂/变式/作答/报告）
- journey_attempts：作答审计（client_attempt_id 幂等）

约束：
- unique(user_id, idempotency_key) —— 创建幂等；
- 部分唯一索引 uq_journey_active_conversation —— 每会话仅一条 active 旅程；
- (user_id, status, updated_at) / (conversation_id, status) 查询索引。

不改动任何既有表。幂等保护：表/索引已存在则跳过。

revision: jrn_001_learning_journey
down: curriculum_001_topic_layer
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from alembic import op

revision = "jrn_001_learning_journey"
down_revision = "curriculum_001_topic_layer"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(name: str) -> bool:
    return _inspector().has_table(name)


def _has_index(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return any(index["name"] == name for index in _inspector().get_indexes(table))


def upgrade() -> None:
    if not _has_table("learning_journeys"):
        op.create_table(
            "learning_journeys",
            sa.Column(
                "id",
                PG_UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column("user_id", PG_UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column(
                "conversation_id",
                PG_UUID(as_uuid=True),
                sa.ForeignKey("conversations.id"),
                nullable=False,
            ),
            sa.Column(
                "tutor_session_id",
                PG_UUID(as_uuid=True),
                sa.ForeignKey("tutor_sessions.id"),
                nullable=True,
            ),
            sa.Column("title", sa.String(200), nullable=False, server_default=""),
            sa.Column("problem_text", sa.Text(), nullable=False),
            sa.Column("problem_image_ref", JSONB, nullable=True),
            sa.Column("status", sa.String(24), nullable=False, server_default="active"),
            sa.Column("milestone", sa.String(32), nullable=False, server_default="guiding"),
            sa.Column("evidence", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("classroom_session_id", PG_UUID(as_uuid=True), nullable=True),
            sa.Column("classroom_completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("variant", JSONB, nullable=True),
            sa.Column("attempt", JSONB, nullable=True),
            sa.Column("report", JSONB, nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("idempotency_key", sa.String(160), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint(
                "user_id", "idempotency_key", name="uq_learning_journeys_user_idempotency"
            ),
        )

    if not _has_index("learning_journeys", "uq_journey_active_conversation"):
        op.create_index(
            "uq_journey_active_conversation",
            "learning_journeys",
            ["conversation_id"],
            unique=True,
            postgresql_where=sa.text("status = 'active' AND deleted_at IS NULL"),
        )
    if not _has_index("learning_journeys", "idx_learning_journeys_user_status"):
        op.create_index(
            "idx_learning_journeys_user_status",
            "learning_journeys",
            ["user_id", "status", "updated_at"],
        )
    if not _has_index("learning_journeys", "idx_learning_journeys_conversation_status"):
        op.create_index(
            "idx_learning_journeys_conversation_status",
            "learning_journeys",
            ["conversation_id", "status"],
        )

    if not _has_table("journey_attempts"):
        op.create_table(
            "journey_attempts",
            sa.Column(
                "id",
                PG_UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column(
                "journey_id",
                PG_UUID(as_uuid=True),
                sa.ForeignKey("learning_journeys.id"),
                nullable=False,
            ),
            sa.Column("user_id", PG_UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("client_attempt_id", sa.String(80), nullable=False),
            sa.Column("answer_text", sa.Text(), nullable=True),
            sa.Column("verdict", sa.String(24), nullable=True),
            sa.Column("score", sa.Float(), nullable=True),
            sa.Column("method", sa.String(40), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.UniqueConstraint(
                "journey_id",
                "client_attempt_id",
                name="uq_journey_attempts_client_attempt",
            ),
        )
    if not _has_index("journey_attempts", "idx_journey_attempts_journey"):
        op.create_index(
            "idx_journey_attempts_journey", "journey_attempts", ["journey_id", "created_at"]
        )


def downgrade() -> None:
    if _has_table("journey_attempts"):
        op.drop_table("journey_attempts")
    if _has_table("learning_journeys"):
        op.drop_table("learning_journeys")
