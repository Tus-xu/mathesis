"""RV19 · 教育科研服务层（数据集 / 分析 / 发现 / 知识包 / 审核 / 发布）。

与 8300 其它域同一纪律：

- **所有查询双键过滤** `tenant_id + project_id`；查不到 = `NotFound`（404），
  不区分"不存在"与"不属于你"，避免跨项目/跨租户探测；
- **写操作前置授权**由路由调用 `authorize_project(..., WRITE_CAPABILITY)`，
  本层只做数据归属校验（分析→数据集、发现→分析、知识包→发现）；
- **分析结果只来自 Task 3 的确定性引擎** `run_analysis`，`status` 由结果决定
  （`ok | insufficient`），绝不在此处编造结论；
- **审核是 append-only**：每次审核写一行 `EducationReviewRow`，同时更新知识包
  的最近审核态；`approve` 必须三项检查全 true 才 `approved`；
- **发布幂等**：只接受 `approved`，重复发布返回原行（保留首次
  `knowledge_doc_id`），不重复写入。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.errors import DomainError, InvalidTransition, NotFound
from .analysis import STATUS_INSUFFICIENT, UnknownAnalysisKind, run_analysis
from .models import (
    PACK_APPROVED,
    PACK_DRAFT,
    PACK_PUBLISHED,
    PACK_REJECTED,
    REVIEW_APPROVE,
    DatasetCreate,
    EducationAnalysisRow,
    EducationDatasetRow,
    EducationFindingRow,
    EducationPackRow,
    EducationReviewRow,
    FindingCreate,
    PackCreate,
)

__all__ = [
    "EducationInvalidInput",
    "analysis_public_dict",
    "create_analysis",
    "create_dataset",
    "create_finding",
    "create_pack",
    "dataset_public_dict",
    "finding_public_dict",
    "get_analysis",
    "get_dataset",
    "get_pack",
    "list_analyses",
    "list_datasets",
    "list_findings",
    "list_packs",
    "mark_pack_published",
    "pack_public_dict",
    "review_pack",
    "review_public_dict",
]

#: 审核必须恰好提供的三项布尔（brief 规定，不得扩展）。
REQUIRED_REVIEW_CHECKS = frozenset({"authenticity", "math_correctness", "applicability"})


class EducationInvalidInput(DomainError):
    """可预期的输入错误（审核 checks 形状 / 未知分析类型）→ 422。"""

    code = "INVALID_INPUT"
    http_status = 422


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# --------------------------------------------------------------------------
# 查询 helper（所有读取都带 tenant_id + project_id）
# --------------------------------------------------------------------------


def _get_dataset_row(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID, dataset_id: uuid.UUID
) -> EducationDatasetRow:
    row = db.execute(
        select(EducationDatasetRow).where(
            EducationDatasetRow.id == dataset_id,
            EducationDatasetRow.tenant_id == tenant_id,
            EducationDatasetRow.project_id == project_id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound(f"数据集不存在: {dataset_id}")
    return row


def _get_analysis_row(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID, analysis_id: uuid.UUID
) -> EducationAnalysisRow:
    row = db.execute(
        select(EducationAnalysisRow).where(
            EducationAnalysisRow.id == analysis_id,
            EducationAnalysisRow.tenant_id == tenant_id,
            EducationAnalysisRow.project_id == project_id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound(f"分析不存在: {analysis_id}")
    return row


def _get_finding_row(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID, finding_id: uuid.UUID
) -> EducationFindingRow:
    row = db.execute(
        select(EducationFindingRow).where(
            EducationFindingRow.id == finding_id,
            EducationFindingRow.tenant_id == tenant_id,
            EducationFindingRow.project_id == project_id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound(f"发现不存在: {finding_id}")
    return row


def _get_pack_row(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID, pack_id: uuid.UUID
) -> EducationPackRow:
    row = db.execute(
        select(EducationPackRow).where(
            EducationPackRow.id == pack_id,
            EducationPackRow.tenant_id == tenant_id,
            EducationPackRow.project_id == project_id,
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound(f"知识包不存在: {pack_id}")
    return row


# --------------------------------------------------------------------------
# 数据集
# --------------------------------------------------------------------------


def create_dataset(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    payload: DatasetCreate,
) -> EducationDatasetRow:
    now = _now()
    row = EducationDatasetRow(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        name=payload.name,
        source=payload.source,
        window_start=payload.window_start,
        window_end=payload.window_end,
        sample_size=int(payload.sample_size),
        record_count=int(payload.record_count),
        kps_count=int(payload.kps_count),
        variables=list(payload.variables),
        aggregates=dict(payload.aggregates),
        version=payload.version,
        status=payload.status,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    return row


def list_datasets(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> list[EducationDatasetRow]:
    return list(
        db.execute(
            select(EducationDatasetRow)
            .where(
                EducationDatasetRow.tenant_id == tenant_id,
                EducationDatasetRow.project_id == project_id,
            )
            .order_by(EducationDatasetRow.created_at.desc())
        )
        .scalars()
        .all()
    )


def get_dataset(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID, dataset_id: uuid.UUID
) -> EducationDatasetRow:
    return _get_dataset_row(
        db, tenant_id=tenant_id, project_id=project_id, dataset_id=dataset_id
    )


# --------------------------------------------------------------------------
# 分析
# --------------------------------------------------------------------------


def create_analysis(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    dataset_id: uuid.UUID,
    kind: str,
    params: dict[str, Any] | None = None,
) -> EducationAnalysisRow:
    dataset = _get_dataset_row(
        db, tenant_id=tenant_id, project_id=project_id, dataset_id=dataset_id
    )
    try:
        result = run_analysis(kind, dataset.aggregates or {}, params or {})
    except UnknownAnalysisKind as e:
        raise EducationInvalidInput(str(e)) from e

    status = str(result.get("status") or STATUS_INSUFFICIENT)
    row = EducationAnalysisRow(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        dataset_id=dataset.id,
        actor_id=actor_id,
        kind=kind,
        params=dict(params or {}),
        result=result,
        status=status,
        created_at=_now(),
    )
    db.add(row)
    db.flush()
    return row


def list_analyses(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> list[EducationAnalysisRow]:
    return list(
        db.execute(
            select(EducationAnalysisRow)
            .where(
                EducationAnalysisRow.tenant_id == tenant_id,
                EducationAnalysisRow.project_id == project_id,
            )
            .order_by(EducationAnalysisRow.created_at.desc())
        )
        .scalars()
        .all()
    )


def get_analysis(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID, analysis_id: uuid.UUID
) -> EducationAnalysisRow:
    return _get_analysis_row(
        db, tenant_id=tenant_id, project_id=project_id, analysis_id=analysis_id
    )


# --------------------------------------------------------------------------
# 发现
# --------------------------------------------------------------------------


def create_finding(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    analysis_id: uuid.UUID,
    payload: FindingCreate,
) -> EducationFindingRow:
    # 归属校验：分析必须属于同一 tenant + project（否则 404）。
    _get_analysis_row(
        db, tenant_id=tenant_id, project_id=project_id, analysis_id=analysis_id
    )
    now = _now()
    row = EducationFindingRow(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        analysis_id=analysis_id,
        actor_id=actor_id,
        title=payload.title,
        claim=payload.claim,
        evidence=list(payload.evidence),
        applicability=payload.applicability,
        suggestions=list(payload.suggestions),
        limitations=list(payload.limitations),
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    return row


def list_findings(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> list[EducationFindingRow]:
    return list(
        db.execute(
            select(EducationFindingRow)
            .where(
                EducationFindingRow.tenant_id == tenant_id,
                EducationFindingRow.project_id == project_id,
            )
            .order_by(EducationFindingRow.created_at.desc())
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------
# 知识包
# --------------------------------------------------------------------------


def create_pack(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    finding_id: uuid.UUID,
    payload: PackCreate,
) -> EducationPackRow:
    # 归属校验：发现必须属于同一 tenant + project（否则 404）。
    _get_finding_row(
        db, tenant_id=tenant_id, project_id=project_id, finding_id=finding_id
    )
    now = _now()
    row = EducationPackRow(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        finding_id=finding_id,
        actor_id=actor_id,
        title=payload.title,
        claim=payload.claim,
        evidence=list(payload.evidence),
        applicability=payload.applicability,
        suggestions=list(payload.suggestions),
        limitations=list(payload.limitations),
        review_checks={},
        status=PACK_DRAFT,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    return row


def list_packs(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> list[EducationPackRow]:
    return list(
        db.execute(
            select(EducationPackRow)
            .where(
                EducationPackRow.tenant_id == tenant_id,
                EducationPackRow.project_id == project_id,
            )
            .order_by(EducationPackRow.created_at.desc())
        )
        .scalars()
        .all()
    )


def get_pack(
    db: Session, *, tenant_id: uuid.UUID, project_id: uuid.UUID, pack_id: uuid.UUID
) -> EducationPackRow:
    return _get_pack_row(db, tenant_id=tenant_id, project_id=project_id, pack_id=pack_id)


# --------------------------------------------------------------------------
# 审核 / 发布
# --------------------------------------------------------------------------


def _validate_review_checks(checks: dict[str, Any]) -> None:
    if not isinstance(checks, dict):
        raise EducationInvalidInput("checks 必须是对象")
    keys = set(checks)
    if keys != REQUIRED_REVIEW_CHECKS:
        raise EducationInvalidInput(
            "checks 必须恰为 authenticity / math_correctness / applicability 三项布尔"
        )
    for name, value in checks.items():
        if not isinstance(value, bool):
            raise EducationInvalidInput(f"checks.{name} 必须是布尔值")


def review_pack(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    pack_id: uuid.UUID,
    actor_id: uuid.UUID,
    checks: dict[str, Any],
    decision: str,
    note: str = "",
) -> EducationPackRow:
    pack = _get_pack_row(db, tenant_id=tenant_id, project_id=project_id, pack_id=pack_id)
    if pack.status == PACK_PUBLISHED:
        # 已发布的知识包不可再审核（避免回退已发布事实）；重复审核不是幂等操作。
        raise InvalidTransition("已发布的知识包不能再审核")
    _validate_review_checks(checks)

    if decision not in (REVIEW_APPROVE, "reject"):
        raise EducationInvalidInput("decision 只能是 approve / reject")

    all_true = all(checks[name] is True for name in REQUIRED_REVIEW_CHECKS)
    if decision == REVIEW_APPROVE and not all_true:
        raise EducationInvalidInput("decision=approve 需要三项检查全部为 true")

    new_status = PACK_APPROVED if decision == REVIEW_APPROVE else PACK_REJECTED
    now = _now()
    db.add(
        EducationReviewRow(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            project_id=project_id,
            pack_id=pack.id,
            actor_id=actor_id,
            decision=decision,
            checks=dict(checks),
            note=note or "",
            created_at=now,
        )
    )
    pack.review_checks = dict(checks)
    pack.status = new_status
    # 审核人取网关注入的身份（HMAC AccessContext 里的 actor_id），不编造显示名。
    pack.reviewer = str(actor_id)
    pack.updated_at = now
    db.flush()
    return pack


def mark_pack_published(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    pack_id: uuid.UUID,
    knowledge_doc_id: uuid.UUID,
) -> EducationPackRow:
    if not isinstance(knowledge_doc_id, uuid.UUID):
        raise EducationInvalidInput("knowledge_doc_id 必须是 UUID")

    pack = _get_pack_row(db, tenant_id=tenant_id, project_id=project_id, pack_id=pack_id)
    if pack.status == PACK_PUBLISHED:
        # 幂等：重复发布返回原行，保留首次写入的 knowledge_doc_id。
        return pack
    if pack.status != PACK_APPROVED:
        raise InvalidTransition("只有审核通过（approved）的知识包可以发布")

    pack.knowledge_doc_id = knowledge_doc_id
    pack.status = PACK_PUBLISHED
    pack.updated_at = _now()
    db.flush()
    return pack


# --------------------------------------------------------------------------
# 序列化（路由层直接返回；UUID / datetime 转 JSON 友好类型）
# --------------------------------------------------------------------------


def dataset_public_dict(row: EducationDatasetRow) -> dict:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "name": row.name or "",
        "source": row.source or "",
        "window_start": _iso(row.window_start),
        "window_end": _iso(row.window_end),
        "sample_size": int(row.sample_size or 0),
        "record_count": int(row.record_count or 0),
        "kps_count": int(row.kps_count or 0),
        "variables": list(row.variables or []),
        "aggregates": dict(row.aggregates or {}),
        "version": row.version or "",
        "status": row.status,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def analysis_public_dict(row: EducationAnalysisRow) -> dict:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "dataset_id": str(row.dataset_id),
        "kind": row.kind,
        "params": dict(row.params or {}),
        "result": dict(row.result or {}),
        "status": row.status,
        "created_at": _iso(row.created_at),
    }


def finding_public_dict(row: EducationFindingRow) -> dict:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "analysis_id": str(row.analysis_id),
        "title": row.title or "",
        "claim": row.claim or "",
        "evidence": list(row.evidence or []),
        "applicability": row.applicability or "",
        "suggestions": list(row.suggestions or []),
        "limitations": list(row.limitations or []),
        "status": row.status,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def pack_public_dict(row: EducationPackRow) -> dict:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "finding_id": str(row.finding_id),
        "title": row.title or "",
        "claim": row.claim or "",
        "evidence": list(row.evidence or []),
        "applicability": row.applicability or "",
        "suggestions": list(row.suggestions or []),
        "limitations": list(row.limitations or []),
        "review_checks": dict(row.review_checks or {}),
        "status": row.status,
        "reviewer": row.reviewer or "",
        "knowledge_doc_id": str(row.knowledge_doc_id) if row.knowledge_doc_id else None,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def review_public_dict(row: EducationReviewRow) -> dict:
    return {
        "id": str(row.id),
        "pack_id": str(row.pack_id),
        "decision": row.decision,
        "checks": dict(row.checks or {}),
        "note": row.note or "",
        "created_at": _iso(row.created_at),
    }
