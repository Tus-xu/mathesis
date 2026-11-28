"""课程概念层模型（kb-problem-linking，与既有知识库并行）

外部课标概念层（cn-math-taxonomy）独立于既有 `knowledge_points`：
- `CurriculumTopic`：课标概念节点（870+），带 1024 维语义 embedding；
- `CurriculumTopicLink` / `ChunkTopicLink`：新概念层连接旧 section KP 与教材 chunks；
- `CurriculumPrerequisite`：外部先修 DAG（与 `kp_prerequisites` 并行，互不修改）；
- `ProblemTopicTag`：题目 → 概念标签缓存（按 (problem_hash, taxonomy_version) 唯一）。

本模块只新增表，不修改 knowledge_points / chunks / mastery_records / error_records。
"""

from __future__ import annotations

import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import Float, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class CurriculumTopic(Base, TimestampMixin):
    """课标概念节点（外部 taxonomy，id 以 cnm_ 开头）。"""

    __tablename__ = "curriculum_topics"
    __table_args__ = (
        Index(
            "idx_curriculum_topics_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    domain: Mapped[str | None] = mapped_column(String(32), nullable=True)
    grade: Mapped[str | None] = mapped_column(String(16), nullable=True)
    semester: Mapped[str | None] = mapped_column(String(8), nullable=True)
    chapter: Mapped[str | None] = mapped_column(String(240), nullable=True)
    # conceptual/procedural/reasoning/application/modeling
    topic_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    mastery_criteria: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="{}")
    aliases: Mapped[list] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    license: Mapped[str | None] = mapped_column(String(32), nullable=True)
    embedding: Mapped[list | None] = mapped_column(Vector(1024), nullable=True)
    # 属性名带下划线避免与 SQLAlchemy declarative 的 meta 冲突，DB 列名仍为 meta。
    meta_: Mapped[dict] = mapped_column("meta", JSONB, nullable=False, server_default="{}")


class CurriculumTopicLink(Base):
    """课标概念 → 旧 section 知识点映射（多对多）。"""

    __tablename__ = "curriculum_topic_links"
    __table_args__ = (Index("idx_curriculum_topic_links_topic_code", "topic_code"),)

    topic_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    kp_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    method: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )  # section_match/embedding/llm
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="candidate"
    )  # approved/candidate/rejected


class CurriculumPrerequisite(Base):
    """外部课标概念先修边（DAG；与 kp_prerequisites 并行）。"""

    __tablename__ = "curriculum_prerequisites"
    __table_args__ = (Index("idx_curriculum_prerequisites_topic_code", "topic_code"),)

    topic_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    prereq_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    strength: Mapped[str | None] = mapped_column(String(8), nullable=True)  # hard/soft
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="approved"
    )  # approved/needs_review
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ChunkTopicLink(Base):
    """教材切片 → 课标概念映射（RAG topic filter 的 JOIN 表）。"""

    __tablename__ = "chunk_topic_links"
    __table_args__ = (Index("idx_chunk_topic_links_topic_code", "topic_code"),)

    chunk_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("chunks.id"), primary_key=True
    )
    topic_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    method: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )  # section_match/legacy_kp/embedding/llm
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="candidate"
    )  # approved/candidate/rejected


class ProblemTopicTag(Base, TimestampMixin):
    """题目概念标签缓存（同一题目 + taxonomy 版本唯一）。"""

    __tablename__ = "problem_topic_tags"
    __table_args__ = (
        UniqueConstraint(
            "problem_hash", "taxonomy_version", name="uq_problem_topic_tags_hash_version"
        ),
    )

    problem_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    taxonomy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    topics: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="[]")
    queries: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="[]")
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
