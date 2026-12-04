"""教材切片共享元数据（数据迁移）

背景：RAG 的 scope 过滤是
`meta->>'scope' = ANY(:scope) OR meta->>'shared' = 'true'`。
5 册授权教材切片（source_type=textbook）没有 `meta.scope`，也没有 `meta.shared`，
导致学生 scope 检索实际看不到 793 条教材切片（见设计文档 §6.7）。

本迁移只补数据、不改 schema：
- upgrade：textbook 文档 meta 缺 `shared` 时写入 `"shared": true`（平台共享地基）；
- downgrade：移除 textbook 文档的 `shared` 键（回到迁移前状态）。

revision: jrn_002_textbook_shared_meta
down: jrn_001_learning_journey
"""

from alembic import op

revision = "jrn_002_textbook_shared_meta"
down_revision = "jrn_001_learning_journey"
branch_labels = None
depends_on = None

_TEXTBOOK_FILTER = "source_type IN ('textbook', 'TEXTBOOK')"


def upgrade() -> None:
    op.execute(
        f"""
        UPDATE knowledge_docs
        SET meta = COALESCE(meta, '{{}}'::jsonb) || '{{"shared": true}}'::jsonb
        WHERE {_TEXTBOOK_FILTER}
          AND COALESCE(meta->>'shared', '') = ''
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        UPDATE knowledge_docs
        SET meta = meta - 'shared'
        WHERE {_TEXTBOOK_FILTER}
          AND meta->>'shared' = 'true'
        """
    )
