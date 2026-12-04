"""RV19 · 教育科研 REST 端点（挂在双前缀下）。

由 `app.py` 在 `api_prefixes()` 的**每个**前缀下 `include_router`，因此
`APIRouter` **不写 prefix**。

端点分组（brief 规定，不得增减）：

- 数据集：`GET/POST /projects/{id}/edu/datasets`、`GET .../{dataset_id}`
- 分析：`GET/POST /projects/{id}/edu/analyses`、`GET .../{analysis_id}`
- 发现：`GET/POST /projects/{id}/edu/findings`
- 知识包：`GET/POST /projects/{id}/edu/knowledge-packs`、`GET .../{pack_id}`
- 审核 / 发布：`POST .../knowledge-packs/{pack_id}/review`、`.../publish`

授权：读走 `READ_CAPABILITY`，写走 `WRITE_CAPABILITY`；`authorize_project`
已对"项目不存在 / 不属于你"统一 404。跨项目读取由 service 的
`tenant_id + project_id` 双键过滤兜底，同样是 404。

错误信封沿用 8300 现有形状：`{"error": {"code", "message", ...}}`。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from ..db.engine import session_scope
from ..domain.errors import DomainError
from ..research_workspace.service import authorize_project
from ..education import service as edu_svc
from .deps import (
    READ_CAPABILITY,
    WRITE_CAPABILITY,
    AccessContext,
    input_error_response,
    load_access_context,
)
from ..education.models import (
    AnalysisCreate,
    DatasetCreate,
    FindingCreate,
    PackCreate,
    ReviewCreate,
)

# 前缀由 include_router(prefix=...) 注入，此处**不要**写 prefix。
router = APIRouter(tags=["research-education"])


class InvalidRequest(DomainError):
    """请求体字段非法（可预期输入错误）→ 422。"""

    code = "INVALID_INPUT"
    http_status = 422


def _ctx(request: Request) -> AccessContext:
    return load_access_context(request)


def _as_uuid(value: Any, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError) as e:
        raise InvalidRequest(f"{field} 不是合法 UUID: {value!r}") from e


def _err(e: Exception) -> JSONResponse:
    if isinstance(e, DomainError):
        return JSONResponse(status_code=e.http_status, content={"error": e.to_dict()})
    input_err = input_error_response(e)
    if input_err is not None:
        return input_err
    raise e


def _json(body: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(status_code=status, content=body)


def _build(model, raw: dict):  # noqa: ANN001,ANN202
    """用 pydantic 输入 schema 校验原始 body。

    字段非法 / 缺失抛 `ValidationError`，由 `_err` → `input_error_response`
    统一收敛为**脱敏**的 422（只回字段名 + 原因，不回显原始 body）。
    """
    return model(**raw)


# ==========================================================================
# 数据集
# ==========================================================================


@router.get("/projects/{project_id}/edu/datasets")
def list_datasets(request: Request, project_id: uuid.UUID) -> JSONResponse:
    ctx = _ctx(request)
    try:
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=READ_CAPABILITY)
            rows = edu_svc.list_datasets(
                db, tenant_id=ctx.tenant_id, project_id=project_id
            )
            items = [edu_svc.dataset_public_dict(r) for r in rows]
        return _json({"items": items})
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.post("/projects/{project_id}/edu/datasets")
def create_dataset(
    request: Request, project_id: uuid.UUID, body_in: dict | None = Body(default=None)
) -> JSONResponse:
    ctx = _ctx(request)
    try:
        payload = _build(DatasetCreate, body_in or {})
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=WRITE_CAPABILITY)
            row = edu_svc.create_dataset(
                db,
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                actor_id=ctx.actor_id,
                payload=payload,
            )
            out = edu_svc.dataset_public_dict(row)
        return _json({"dataset": out}, status=201)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.get("/projects/{project_id}/edu/datasets/{dataset_id}")
def get_dataset(
    request: Request, project_id: uuid.UUID, dataset_id: uuid.UUID
) -> JSONResponse:
    ctx = _ctx(request)
    try:
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=READ_CAPABILITY)
            row = edu_svc.get_dataset(
                db,
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                dataset_id=dataset_id,
            )
            out = edu_svc.dataset_public_dict(row)
        return _json({"dataset": out})
    except Exception as e:  # noqa: BLE001
        return _err(e)


# ==========================================================================
# 分析
# ==========================================================================


@router.post("/projects/{project_id}/edu/analyses")
def create_analysis(
    request: Request, project_id: uuid.UUID, body_in: dict | None = Body(default=None)
) -> JSONResponse:
    ctx = _ctx(request)
    try:
        payload = _build(AnalysisCreate, body_in or {})
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=WRITE_CAPABILITY)
            row = edu_svc.create_analysis(
                db,
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                actor_id=ctx.actor_id,
                dataset_id=payload.dataset_id,
                kind=payload.kind,
                params=payload.params,
            )
            out = edu_svc.analysis_public_dict(row)
        return _json({"analysis": out}, status=201)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.get("/projects/{project_id}/edu/analyses")
def list_analyses(request: Request, project_id: uuid.UUID) -> JSONResponse:
    ctx = _ctx(request)
    try:
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=READ_CAPABILITY)
            rows = edu_svc.list_analyses(
                db, tenant_id=ctx.tenant_id, project_id=project_id
            )
            items = [edu_svc.analysis_public_dict(r) for r in rows]
        return _json({"items": items})
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.get("/projects/{project_id}/edu/analyses/{analysis_id}")
def get_analysis(
    request: Request, project_id: uuid.UUID, analysis_id: uuid.UUID
) -> JSONResponse:
    ctx = _ctx(request)
    try:
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=READ_CAPABILITY)
            row = edu_svc.get_analysis(
                db,
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                analysis_id=analysis_id,
            )
            out = edu_svc.analysis_public_dict(row)
        return _json({"analysis": out})
    except Exception as e:  # noqa: BLE001
        return _err(e)


# ==========================================================================
# 发现
# ==========================================================================


@router.get("/projects/{project_id}/edu/findings")
def list_findings(request: Request, project_id: uuid.UUID) -> JSONResponse:
    ctx = _ctx(request)
    try:
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=READ_CAPABILITY)
            rows = edu_svc.list_findings(
                db, tenant_id=ctx.tenant_id, project_id=project_id
            )
            items = [edu_svc.finding_public_dict(r) for r in rows]
        return _json({"items": items})
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.post("/projects/{project_id}/edu/findings")
def create_finding(
    request: Request, project_id: uuid.UUID, body_in: dict | None = Body(default=None)
) -> JSONResponse:
    ctx = _ctx(request)
    try:
        payload = _build(FindingCreate, body_in or {})
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=WRITE_CAPABILITY)
            row = edu_svc.create_finding(
                db,
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                actor_id=ctx.actor_id,
                analysis_id=payload.analysis_id,
                payload=payload,
            )
            out = edu_svc.finding_public_dict(row)
        return _json({"finding": out}, status=201)
    except Exception as e:  # noqa: BLE001
        return _err(e)


# ==========================================================================
# 知识包
# ==========================================================================


@router.get("/projects/{project_id}/edu/knowledge-packs")
def list_packs(request: Request, project_id: uuid.UUID) -> JSONResponse:
    ctx = _ctx(request)
    try:
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=READ_CAPABILITY)
            rows = edu_svc.list_packs(
                db, tenant_id=ctx.tenant_id, project_id=project_id
            )
            items = [edu_svc.pack_public_dict(r) for r in rows]
        return _json({"items": items})
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.post("/projects/{project_id}/edu/knowledge-packs")
def create_pack(
    request: Request, project_id: uuid.UUID, body_in: dict | None = Body(default=None)
) -> JSONResponse:
    ctx = _ctx(request)
    try:
        payload = _build(PackCreate, body_in or {})
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=WRITE_CAPABILITY)
            row = edu_svc.create_pack(
                db,
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                actor_id=ctx.actor_id,
                finding_id=payload.finding_id,
                payload=payload,
            )
            out = edu_svc.pack_public_dict(row)
        return _json({"pack": out}, status=201)
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.get("/projects/{project_id}/edu/knowledge-packs/{pack_id}")
def get_pack(
    request: Request, project_id: uuid.UUID, pack_id: uuid.UUID
) -> JSONResponse:
    ctx = _ctx(request)
    try:
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=READ_CAPABILITY)
            row = edu_svc.get_pack(
                db, tenant_id=ctx.tenant_id, project_id=project_id, pack_id=pack_id
            )
            out = edu_svc.pack_public_dict(row)
        return _json({"pack": out})
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.post("/projects/{project_id}/edu/knowledge-packs/{pack_id}/review")
def review_pack(
    request: Request,
    project_id: uuid.UUID,
    pack_id: uuid.UUID,
    body_in: dict | None = Body(default=None),
) -> JSONResponse:
    """审核知识包：写 append-only 审核行并更新包状态（approve 需三项全 true）。"""
    ctx = _ctx(request)
    try:
        payload = _build(ReviewCreate, body_in or {})
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=WRITE_CAPABILITY)
            row = edu_svc.review_pack(
                db,
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                pack_id=pack_id,
                actor_id=ctx.actor_id,
                checks=payload.checks,
                decision=payload.decision,
                note=payload.note,
            )
            out = edu_svc.pack_public_dict(row)
        return _json({"pack": out})
    except Exception as e:  # noqa: BLE001
        return _err(e)


@router.post("/projects/{project_id}/edu/knowledge-packs/{pack_id}/publish")
def publish_pack(
    request: Request,
    project_id: uuid.UUID,
    pack_id: uuid.UUID,
    body_in: dict | None = Body(default=None),
) -> JSONResponse:
    """发布知识包（由 8000 知识库写入后回调）。body 必须含 `knowledge_doc_id`。

    仅 `approved` 可发布；重复发布幂等返回原行（保留首次 `knowledge_doc_id`）。
    """
    ctx = _ctx(request)
    raw = body_in or {}
    try:
        knowledge_doc_id = _as_uuid(raw.get("knowledge_doc_id"), "knowledge_doc_id")
        with session_scope() as db:
            authorize_project(db, ctx, project_id, capability=WRITE_CAPABILITY)
            row = edu_svc.mark_pack_published(
                db,
                tenant_id=ctx.tenant_id,
                project_id=project_id,
                pack_id=pack_id,
                knowledge_doc_id=knowledge_doc_id,
            )
            out = edu_svc.pack_public_dict(row)
        return _json({"pack": out})
    except Exception as e:  # noqa: BLE001
        return _err(e)


__all__ = ["router"]
