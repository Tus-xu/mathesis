"""完整学习旅程（Learning Journey）领域模型

一条 journey 把「一道题」的完整学习闭环持久化：
识题 → 引导 → 个性化课堂 → 返回原题 → 针对性变式 → 真实作答 → 学习报告。

设计约束：
- additive 新表，不改既有表；
- `variant.answer` / `variant.analysis` 只存服务端，任何公共快照都不得下发；
- `version` 是 compare-and-swap 版本号，状态推进统一走
  `app.services.learning_journey.transition`（行锁 + 版本校验）。

状态机：
    guiding → guided_completed → classroom_pending → classroom_ready
      → in_classroom → classroom_completed → practicing → completed
    任意阶段：paused / exited / needs_review
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDeleteMixin, TimestampMixin

# ----- journey.status -----
STATUS_ACTIVE = "active"
STATUS_PAUSED = "paused"
STATUS_EXITED = "exited"
STATUS_COMPLETED = "completed"
STATUS_NEEDS_REVIEW = "needs_review"
STATUSES = frozenset(
    {STATUS_ACTIVE, STATUS_PAUSED, STATUS_EXITED, STATUS_COMPLETED, STATUS_NEEDS_REVIEW}
)

# ----- journey.milestone -----
MILESTONE_GUIDING = "guiding"
MILESTONE_GUIDED_COMPLETED = "guided_completed"
MILESTONE_CLASSROOM_PENDING = "classroom_pending"
MILESTONE_CLASSROOM_READY = "classroom_ready"
MILESTONE_IN_CLASSROOM = "in_classroom"
MILESTONE_CLASSROOM_COMPLETED = "classroom_completed"
MILESTONE_PRACTICING = "practicing"
MILESTONE_COMPLETED = "completed"
MILESTONES = frozenset(
    {
        MILESTONE_GUIDING,
        MILESTONE_GUIDED_COMPLETED,
        MILESTONE_CLASSROOM_PENDING,
        MILESTONE_CLASSROOM_READY,
        MILESTONE_IN_CLASSROOM,
        MILESTONE_CLASSROOM_COMPLETED,
        MILESTONE_PRACTICING,
        MILESTONE_COMPLETED,
    }
)


class LearningJourney(Base, TimestampMixin, SoftDeleteMixin):
    """单题完整学习旅程"""

    __tablename__ = "learning_journeys"
    __table_args__ = (
        # 创建幂等：同一用户同一 idempotency_key 只创建一次（NULL 可重复）
        UniqueConstraint(
            "user_id", "idempotency_key", name="uq_learning_journeys_user_idempotency"
        ),
        # 每会话仅一条 active 旅程（软删后允许重建）
        Index(
            "uq_journey_active_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'active' AND deleted_at IS NULL"),
        ),
        Index("idx_learning_journeys_user_status", "user_id", "status", "updated_at"),
        Index("idx_learning_journeys_conversation_status", "conversation_id", "status"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id"), nullable=False
    )
    tutor_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tutor_sessions.id"), nullable=True
    )

    # 题目摘要（列表/卡片标题）；problem_text 保留完整原题，不截断
    title: Mapped[str] = mapped_column(String(200), nullable=False, server_default="")
    problem_text: Mapped[str] = mapped_column(Text, nullable=False)
    # 原图引用 {file_id, hash, ...}（可为空）
    problem_image_ref: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=STATUS_ACTIVE)
    milestone: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=MILESTONE_GUIDING
    )
    # 诊断 / 检索 citations / 缺口快照 / 就绪门原因
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")

    classroom_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    classroom_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # 变式：题目/选项/answer（仅服务端）/analysis/verified/source
    variant: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # 作答：answer/verdict/method/explanation
    attempt: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # 报告快照
    report: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # compare-and-swap 版本号
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)


class JourneyAttempt(Base, TimestampMixin):
    """旅程作答审计（client_attempt_id 幂等）"""

    __tablename__ = "journey_attempts"
    __table_args__ = (
        UniqueConstraint(
            "journey_id", "client_attempt_id", name="uq_journey_attempts_client_attempt"
        ),
        Index("idx_journey_attempts_journey", "journey_id", "created_at"),
    )

    journey_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("learning_journeys.id"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    client_attempt_id: Mapped[str] = mapped_column(String(80), nullable=False)
    answer_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    verdict: Mapped[str | None] = mapped_column(String(24), nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    method: Mapped[str | None] = mapped_column(String(40), nullable=True)
