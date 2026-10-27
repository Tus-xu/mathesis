"""sgv2: kp_prerequisites 溯源列扩展 + kp_resource 补课物料缓存表

student-guided-solving-v2 DESIGN §7.2（一个 revision，两个变更，均可逆）：
- 变更 1：ALTER kp_prerequisites 增 source/confidence/evidence/status——
  前置边数据来源治理与审批流；查询侧只消费 status='approved'，
  存量 9 条种子边经 server_default 全部落 approved，GraphView 行为不受影响；
- 变更 2：CREATE TABLE kp_resource——绕行补课物料（工作示例/检验题）按 (kp, kind)
  缓存复用；运行时生成是主路径，本表是可选缓存，写失败不影响链路。

不变更：tutor_sessions（零新列，V2 状态全部进 plan JSONB）、mastery_*、learning_events、
error_records、knowledge_points（细粒度知识点入表属数据工程 §4.2 步骤 0，不在 schema 层）。

幂等（与仓库既有迁移的 noop 模式一致，见 m2_003 的 inspect 探测）：create_all 建
出的库可能已带新列/新表（test_existing_tables_noop 场景），逐项存在性检查后跳过。

revision: sgv2_kp_graph_extension
down: tel_001_two_end_link
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "sgv2_kp_graph_extension"
down_revision = "tel_001_two_end_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- 变更 1：kp_prerequisites 溯源列（存量边经 server_default 全部 approved） ----
    bind = op.get_bind()
    existing_cols = {c["name"] for c in sa.inspect(bind).get_columns("kp_prerequisites")}
    if "source" not in existing_cols:
        op.add_column(
            "kp_prerequisites",
            sa.Column("source", sa.String(16), nullable=False, server_default="seed"),
        )
    if "confidence" not in existing_cols:
        op.add_column(
            "kp_prerequisites",
            sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        )
    if "evidence" not in existing_cols:
        op.add_column("kp_prerequisites", sa.Column("evidence", sa.Text(), nullable=True))
    if "status" not in existing_cols:
        op.add_column(
            "kp_prerequisites",
            sa.Column("status", sa.String(12), nullable=False, server_default="approved"),
        )

    # ---- 变更 2：kp_resource 补课物料缓存 ----
    if not sa.inspect(bind).has_table("kp_resource"):
        op.create_table(
            "kp_resource",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("kp_code", sa.String(32), nullable=False),
            sa.Column("kind", sa.String(24), nullable=False),  # worked_example/check_question
            sa.Column("payload", postgresql.JSONB, nullable=False, server_default="{}"),
            sa.Column("source", sa.String(16), nullable=False, server_default="llm"),
            sa.Column("status", sa.String(12), nullable=False, server_default="active"),
            sa.Column("use_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint("kp_code", "kind", name="uq_kp_resource_kp_kind"),
        )
        op.create_index("ix_kp_resource_kp", "kp_resource", ["kp_code"])


def downgrade() -> None:
    # 逐列 drop（可逆）：先删表后删列
    bind = op.get_bind()
    if sa.inspect(bind).has_table("kp_resource"):
        op.drop_index("ix_kp_resource_kp", table_name="kp_resource")
        op.drop_table("kp_resource")
    existing_cols = {c["name"] for c in sa.inspect(bind).get_columns("kp_prerequisites")}
    for col in ("status", "evidence", "confidence", "source"):
        if col in existing_cols:
            op.drop_column("kp_prerequisites", col)
