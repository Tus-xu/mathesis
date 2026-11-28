"""kb-problem-linking: 课标概念层五表（与 knowledge_points 并行，不动既有表）

新增：
- curriculum_topics：外部 taxonomy 概念节点（embedding 1024 + HNSW cosine）；
- curriculum_topic_links：概念 → 旧 section KP；
- curriculum_prerequisites：概念先修 DAG（与 kp_prerequisites 并行）；
- chunk_topic_links：概念 → 教材 chunks（RAG topic filter JOIN 表）；
- problem_topic_tags：题目 → 概念标签缓存（id PK + (problem_hash, taxonomy_version) 唯一）。

不改动 knowledge_points / chunks / mastery_records / error_records / kp_prerequisites。
幂等保护：表/索引已存在则跳过（create_all 建出的库或重跑迁移不报错）。

revision: curriculum_001_topic_layer
down: sgv2_kp_graph_extension
"""

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from alembic import op

revision = "curriculum_001_topic_layer"
down_revision = "sgv2_kp_graph_extension"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("curriculum_topics"):
        op.create_table(
            "curriculum_topics",
            sa.Column(
                "id",
                PG_UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column("code", sa.String(64), nullable=False),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("domain", sa.String(32), nullable=True),
            sa.Column("grade", sa.String(16), nullable=True),
            sa.Column("semester", sa.String(8), nullable=True),
            sa.Column("chapter", sa.String(240), nullable=True),
            sa.Column("topic_type", sa.String(32), nullable=True),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("mastery_criteria", JSONB, nullable=False, server_default="{}"),
            sa.Column("aliases", ARRAY(sa.Text()), nullable=False, server_default="{}"),
            sa.Column("source", sa.String(64), nullable=True),
            sa.Column("source_version", sa.String(32), nullable=True),
            sa.Column("license", sa.String(32), nullable=True),
            sa.Column("embedding", Vector(1024), nullable=True),
            sa.Column("meta", JSONB, nullable=False, server_default="{}"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.UniqueConstraint("code", name="uq_curriculum_topics_code"),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_curriculum_topics_embedding "
        "ON curriculum_topics USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )

    if not _has_table("curriculum_topic_links"):
        op.create_table(
            "curriculum_topic_links",
            sa.Column("topic_code", sa.String(64), primary_key=True),
            sa.Column("kp_code", sa.String(32), primary_key=True),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column("method", sa.String(32), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="candidate"),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_curriculum_topic_links_topic_code "
        "ON curriculum_topic_links (topic_code)"
    )

    if not _has_table("curriculum_prerequisites"):
        op.create_table(
            "curriculum_prerequisites",
            sa.Column("topic_code", sa.String(64), primary_key=True),
            sa.Column("prereq_code", sa.String(64), primary_key=True),
            sa.Column("strength", sa.String(8), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="approved"),
            sa.Column("source", sa.String(64), nullable=True),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_curriculum_prerequisites_topic_code "
        "ON curriculum_prerequisites (topic_code)"
    )

    if not _has_table("chunk_topic_links"):
        op.create_table(
            "chunk_topic_links",
            sa.Column(
                "chunk_id",
                PG_UUID(as_uuid=True),
                sa.ForeignKey("chunks.id"),
                primary_key=True,
            ),
            sa.Column("topic_code", sa.String(64), primary_key=True),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column("method", sa.String(32), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="candidate"),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunk_topic_links_topic_code "
        "ON chunk_topic_links (topic_code)"
    )

    if not _has_table("problem_topic_tags"):
        op.create_table(
            "problem_topic_tags",
            sa.Column(
                "id",
                PG_UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column("problem_hash", sa.String(64), nullable=False),
            sa.Column("taxonomy_version", sa.String(32), nullable=False),
            sa.Column("topics", JSONB, nullable=False, server_default="[]"),
            sa.Column("queries", JSONB, nullable=False, server_default="[]"),
            sa.Column("model", sa.String(64), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.UniqueConstraint(
                "problem_hash",
                "taxonomy_version",
                name="uq_problem_topic_tags_hash_version",
            ),
        )


def downgrade() -> None:
    # 先删依赖表再删被依赖表；索引随表删除，显式 DROP INDEX 仅用于残留索引。
    for table in (
        "problem_topic_tags",
        "chunk_topic_links",
        "curriculum_prerequisites",
        "curriculum_topic_links",
        "curriculum_topics",
    ):
        if _has_table(table):
            op.drop_table(table)

    for index in (
        "idx_chunk_topic_links_topic_code",
        "idx_curriculum_prerequisites_topic_code",
        "idx_curriculum_topic_links_topic_code",
        "idx_curriculum_topics_embedding",
    ):
        op.execute(f"DROP INDEX IF EXISTS {index}")
