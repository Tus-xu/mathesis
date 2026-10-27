"""学情增长域模型（M2 迭代16 新增，纯扩展不改动既有表）

sgv2 扩展（student-guided-solving-v2 DESIGN §7）：
- KpPrerequisite 增 source/confidence/evidence/status 四列（前置边数据来源治理与审批流，
  查询侧只消费 status='approved'）；
- KpResource 新表（绕行补课物料按 (kp, kind) 缓存复用，可选缓存，写失败不影响链路）。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class UserDailyStat(Base):
    """用户学情日统计表（每日快照：综合分/独立解题率/答题数等）

    写路径：第二批接入离线回填任务；当前由 growth 服务读取时按需计算，不落库。
    """

    __tablename__ = "user_daily_stats"
    __table_args__ = (
        UniqueConstraint("user_id", "date", name="uq_user_daily_stats_user_date"),
        Index("idx_user_daily_stats_user_date", "user_id", "date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    composite_score: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    independent_rate: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    answer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    correct_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    hint_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    study_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reviewed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class KpPrerequisite(Base):
    """知识点前置依赖表（ALEKS precedence relation，追根溯源数据源）

    sgv2（DESIGN §4.2）：source 区分边来源（seed/curriculum/llm/behavior），
    status 审批态（draft/approved）——查询侧只消费 approved，draft 边不参与引导回溯。
    """

    __tablename__ = "kp_prerequisites"
    __table_args__ = (UniqueConstraint("kp_code", "prereq_code", name="uq_kp_prereq"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kp_code: Mapped[str] = mapped_column(String(32), nullable=False)
    prereq_code: Mapped[str] = mapped_column(String(32), nullable=False)
    # seed/curriculum/llm/behavior（behavior 为 v1 预留枚举，不实现）
    source: Mapped[str] = mapped_column(String(16), nullable=False, server_default="seed")
    confidence: Mapped[float] = mapped_column(Float, nullable=False, server_default="0.5")
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)  # 课标/教材原句或行为统计引用
    # draft/approved（存量种子边置 approved）
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="approved")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KpResource(Base):
    """知识点补课物料缓存（sgv2 DESIGN §7.2 变更 2）

    绕行补课单元 = 单 kp 的「工作示例 + 检验题」，运行时 LLM 生成是主路径，
    本表是可选缓存（避免同知识点重复生成、逐步沉淀审核库）；写失败不影响链路。
    """

    __tablename__ = "kp_resource"
    __table_args__ = (
        UniqueConstraint("kp_code", "kind", name="uq_kp_resource_kp_kind"),
        Index("ix_kp_resource_kp", "kp_code"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kp_code: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)  # worked_example/check_question
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    source: Mapped[str] = mapped_column(String(16), nullable=False, server_default="llm")
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="active")
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
