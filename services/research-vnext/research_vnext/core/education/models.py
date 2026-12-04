"""RV19 · 教育科研域（数据集快照 / 分析 / 发现 / 知识包 / 审核）。

五张表（见迁移 `0020_rv19_education`）：

- `EducationDatasetRow`  —— 匿名聚合快照（样本量 / 时间窗 / 变量字典 / 聚合）
- `EducationAnalysisRow` —— 一次确定性分析运行（kind / params / result）
- `EducationFindingRow`  —— 分析结论沉淀成的发现
- `EducationPackRow`     —— 可审核、可发布的知识包
- `EducationReviewRow`   —— 知识包审核记录（append-only）

铁律（与 8300 现有域一致）：

- **所有行都带 `tenant_id`**；项目级行同时带 `project_id`，查询一律双键过滤；
- 只存**聚合**结果，不存学生原始行 / PII（宪法 §48、设计文档 §7）；
- 本包只暴露 ORM 与输入 schema，不依赖 FastAPI；路由在 Task 4。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from ..db.base import Base

# --------------------------------------------------------------------------
# 封闭词表（brief 规定；不得私自扩展）
# --------------------------------------------------------------------------

DATASET_READY = "ready"
DATASET_INSUFFICIENT = "insufficient"
DATASET_STATUSES = frozenset({DATASET_READY, DATASET_INSUFFICIENT})

#: 分析运行状态（由 `run_analysis` 结果决定，Task 4）。
ANALYSIS_OK = "ok"
ANALYSIS_INSUFFICIENT = "insufficient"
ANALYSIS_STATUSES = frozenset({ANALYSIS_OK, ANALYSIS_INSUFFICIENT})

FINDING_DRAFT = "draft"
FINDING_REVIEW = "review"
FINDING_PUBLISHED = "published"
FINDING_STATUSES = frozenset({FINDING_DRAFT, FINDING_REVIEW, FINDING_PUBLISHED})

PACK_DRAFT = "draft"
PACK_REVIEW = "review"
PACK_APPROVED = "approved"
PACK_PUBLISHED = "published"
PACK_REJECTED = "rejected"
PACK_STATUSES = frozenset({PACK_DRAFT, PACK_REVIEW, PACK_APPROVED, PACK_PUBLISHED, PACK_REJECTED})

REVIEW_APPROVE = "approve"
REVIEW_REJECT = "reject"
REVIEW_DECISIONS = frozenset({REVIEW_APPROVE, REVIEW_REJECT})


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EducationDatasetRow(Base):
    """匿名聚合快照。`status` 只允许 `ready | insufficient`。"""

    __tablename__ = "research_education_dataset"
    __table_args__ = (Index("ix_red20_project", "tenant_id", "project_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: 数据来源：`student_learning` / `demo_fixture` 等（由 8000 快照服务标注）。
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    record_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    kps_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: 变量字典：[{name,type,description}, ...]
    variables: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    #: 聚合：{kps:[], errors:[], gaps:[], trend:{...}}
    aggregates: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=DATASET_INSUFFICIENT
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class EducationAnalysisRow(Base):
    """一次分析运行：`params` 记输入、`result` 存 `run_analysis` 的结构化结果。"""

    __tablename__ = "research_education_analysis"
    __table_args__ = (
        Index("ix_rea20_project", "tenant_id", "project_id"),
        Index("ix_rea20_dataset", "project_id", "dataset_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("research_education_dataset.id"),
        nullable=False,
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    result: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=ANALYSIS_OK)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class EducationFindingRow(Base):
    """分析结论沉淀成的发现。`status`：`draft | review | published`。"""

    __tablename__ = "research_education_finding"
    __table_args__ = (Index("ix_ref20_project", "tenant_id", "project_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    analysis_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("research_education_analysis.id"),
        nullable=False,
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    claim: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: 证据引用：[{analysis_id, metric, value}, ...]（指向真实分析，不伪造）
    evidence: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    applicability: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suggestions: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    limitations: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=FINDING_DRAFT)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class EducationPackRow(Base):
    """知识包：结论 / 证据 / 适用范围 / 教学建议 / 局限 + 审核态。"""

    __tablename__ = "research_education_pack"
    __table_args__ = (Index("ix_rep20_project", "tenant_id", "project_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    finding_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("research_education_finding.id"),
        nullable=False,
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    claim: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    applicability: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suggestions: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    limitations: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    #: 最近一次审核的三项布尔（authenticity/math_correctness/applicability）
    review_checks: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=PACK_DRAFT)
    #: 审核人显示名（教研组 / 姓名）；不是 PII 存储，登录身份在 actor_id。
    reviewer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: 发布后由 8000 知识库写入返回的 `knowledge_docs.id`；发布前为 NULL。
    knowledge_doc_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class EducationReviewRow(Base):
    """知识包审核记录（append-only）。`decision`：`approve | reject`。"""

    __tablename__ = "research_education_review"
    __table_args__ = (Index("ix_rer20_project", "tenant_id", "project_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    #: 冗余隔离键：审核行也按项目过滤，避免只能经 pack 反查。
    tenant_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    pack_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("research_education_pack.id"),
        nullable=False,
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    checks: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# --------------------------------------------------------------------------
# API 输入 schema（与 ORM 分离；路由 / service 在 Task 4）
# --------------------------------------------------------------------------


class DatasetCreate(BaseModel):
    name: str
    source: str
    window_start: datetime
    window_end: datetime
    sample_size: int = 0
    record_count: int = 0
    kps_count: int = 0
    variables: list = Field(default_factory=list)
    aggregates: dict = Field(default_factory=dict)
    version: str = "v1"
    status: Literal["ready", "insufficient"] = DATASET_INSUFFICIENT


class AnalysisCreate(BaseModel):
    dataset_id: uuid.UUID
    kind: str
    params: dict = Field(default_factory=dict)


class FindingCreate(BaseModel):
    analysis_id: uuid.UUID
    title: str
    claim: str
    evidence: list = Field(default_factory=list)
    applicability: str = ""
    suggestions: list = Field(default_factory=list)
    limitations: list = Field(default_factory=list)


class PackCreate(BaseModel):
    finding_id: uuid.UUID
    title: str
    claim: str
    evidence: list = Field(default_factory=list)
    applicability: str = ""
    suggestions: list = Field(default_factory=list)
    limitations: list = Field(default_factory=list)


class ReviewCreate(BaseModel):
    checks: dict[str, bool]
    decision: Literal["approve", "reject"]
    note: str = ""


__all__ = [
    "ANALYSIS_INSUFFICIENT",
    "ANALYSIS_OK",
    "ANALYSIS_STATUSES",
    "AnalysisCreate",
    "DATASET_INSUFFICIENT",
    "DATASET_READY",
    "DATASET_STATUSES",
    "DatasetCreate",
    "EducationAnalysisRow",
    "EducationDatasetRow",
    "EducationFindingRow",
    "EducationPackRow",
    "EducationReviewRow",
    "FINDING_DRAFT",
    "FINDING_PUBLISHED",
    "FINDING_REVIEW",
    "FINDING_STATUSES",
    "FindingCreate",
    "PACK_APPROVED",
    "PACK_DRAFT",
    "PACK_PUBLISHED",
    "PACK_REJECTED",
    "PACK_REVIEW",
    "PACK_STATUSES",
    "PackCreate",
    "REVIEW_APPROVE",
    "REVIEW_DECISIONS",
    "REVIEW_REJECT",
    "ReviewCreate",
    "utcnow",
]
