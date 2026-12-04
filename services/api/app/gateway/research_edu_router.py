"""8000 · 教育科研网关路由（Task 6）。

把学生学情聚合（Task 5 `build_snapshot`）与知识包发布（Task 7
`publish_pack_to_kb`）接入 8300 research-vnext，形成唯一可信链路：

- `POST /api/research-vnext/projects/{project_id}/edu/datasets`
  1. **先用签名头调 8300 `GET /projects/{id}` 做对象级授权**；授权失败直接透传，
     **绝不先读学生数据**；
  2. 只采信客户端 body 的 `name/window_start/window_end/grade`，客户端
     `aggregates/sample_size/...` 一律忽略；
  3. 用服务端快照构造 `DatasetCreate` 并转发 8300。

- `POST /api/research-vnext/projects/{project_id}/edu/knowledge-packs/{pack_id}/publish`
  1. 从 8300 读取 pack，要求 `status="approved"`（已 `published` 走幂等修复重放）；
  2. `publish_pack_to_kb` 写统一知识库（只 flush，不 commit）；
  3. **先 commit 知识库事务，再回调 8300 标记发布**；标记失败不 rollback，
     重试时写入器按 `research_pack_id` 幂等补写 / 取回文档，标记本身也是幂等的。

路由使用完整路径、无 prefix：`main.py` 必须在
`research_gateway_router`（`/api/research-vnext/{path:path}` 兜底）**之前** include
本路由，否则会被 catch-all 吞掉。

错误信封统一为网关形状 `{"error": {"code", "message"}}`；8300 的 HTTP 错误原样
透传，仅传输层不可达合成 502 `UPSTREAM_UNAVAILABLE`。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.domains.identity.types import CurrentIdentity
from app.gateway.auth import require_role
from app.gateway.research_gateway import (
    _GatewayError,
    _trace_id,
    build_signed_headers,
)
from app.models.database import get_db
from app.providers.embedding import EmbeddingProvider, resolve_embedding_config
from app.services.education_analytics import build_snapshot
from app.services.education_publish import InvalidPackState, publish_pack_to_kb

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["research-education-gateway"])


class EducationResearchDisabled(Exception):
    """教育科研能力关闭（router 级依赖抛出，早于鉴权/DB 依赖）。"""


async def require_education_research_enabled() -> None:
    """路由级 feature gate：关闭时对匿名 / 非 researcher 调用者同样返回 404。

    FastAPI 先解析 router 的显式依赖，再解析处理器参数里的鉴权依赖，因此这里
    能保证 flag-off 的 404 优先于 401/403。
    """
    if not settings.education_research_enabled:
        raise EducationResearchDisabled()


def education_research_disabled_response(
    _request: Request, _exc: Exception
) -> JSONResponse:
    return _error(404, "NOT_FOUND", "教育科研功能未启用")


router.dependencies.append(Depends(require_education_research_enabled))


DATASETS_PATH = "/api/research-vnext/projects/{project_id}/edu/datasets"
PACK_PUBLISH_PATH = (
    "/api/research-vnext/projects/{project_id}/edu/knowledge-packs/{pack_id}/publish"
)

_PREFIX = "/api/research-vnext"


class EducationDatasetRequest(BaseModel):
    """客户端可提供的字段（其余字段一律忽略，禁止客户端自带聚合）。"""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=255)
    window_start: datetime
    window_end: datetime
    grade: str | None = None


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def _pass_through(resp: httpx.Response) -> JSONResponse:
    """原样透传 8300 的 JSON/status（错误信封已是网关形状）。"""
    try:
        body: Any = resp.json()
    except ValueError:
        return _error(502, "UPSTREAM_UNAVAILABLE", "科研端返回了非 JSON 响应")
    return JSONResponse(status_code=resp.status_code, content=body)


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


async def _call_8300(
    method: str,
    path: str,
    *,
    identity: CurrentIdentity,
    trace_id: str,
    json_body: dict | None = None,
) -> httpx.Response:
    """带网关签名头调用 8300（测试通过 monkeypatch 此函数隔离网络）。"""
    headers = build_signed_headers(identity, trace_id)
    headers["Accept"] = "application/json"
    if json_body is not None:
        headers["Content-Type"] = "application/json"
    timeout = httpx.Timeout(
        connect=settings.research_gateway_connect_timeout,
        read=settings.research_gateway_read_timeout,
        write=settings.research_gateway_read_timeout,
        pool=settings.research_gateway_connect_timeout,
    )
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.request(
            method,
            f"{settings.research_vnext_base_url.rstrip('/')}{path}",
            headers=headers,
            json=json_body,
        )


async def _call_upstream(
    method: str,
    path: str,
    *,
    identity: CurrentIdentity,
    trace_id: str,
    json_body: dict | None = None,
) -> httpx.Response | JSONResponse:
    """调用 8300：传输层失败收敛为网关错误信封，HTTP 错误留给调用方透传。"""
    try:
        return await _call_8300(
            method,
            path,
            identity=identity,
            trace_id=trace_id,
            json_body=json_body,
        )
    except _GatewayError as e:
        return e.to_response()
    except httpx.HTTPError as e:  # noqa: BLE001 - 统一为可读网关错误
        logger.warning(
            "research_edu.upstream_unavailable",
            method=method,
            path=path,
            error=type(e).__name__,
        )
        return _error(502, "UPSTREAM_UNAVAILABLE", f"科研端不可达：{type(e).__name__}")


@router.post(DATASETS_PATH)
async def create_education_dataset(
    project_id: str,
    payload: EducationDatasetRequest,
    request: Request,
    identity: CurrentIdentity = Depends(require_role("researcher")),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    trace_id = _trace_id(request)

    # 1) 对象级授权：项目不存在 / 不属于当前研究者 → 直接透传，绝不先聚合学生数据。
    auth = await _call_upstream(
        "GET",
        f"{_PREFIX}/projects/{project_id}",
        identity=identity,
        trace_id=trace_id,
    )
    if isinstance(auth, JSONResponse):
        return auth
    if auth.status_code != 200:
        return _pass_through(auth)

    # 2) 只使用客户端窗口/年级；聚合字段完全由服务端快照提供。
    try:
        snapshot = await build_snapshot(
            db,
            window_start=payload.window_start,
            window_end=payload.window_end,
            grade=payload.grade,
            min_sample=settings.education_research_min_sample,
        )
    except Exception:  # noqa: BLE001 - 聚合失败必须收敛为网关错误，不得泄漏 500
        logger.exception("research_edu.snapshot_failed", project_id=project_id)
        # 聚合失败时连接上的事务可能已进入 aborted 状态；不 rollback 会让
        # get_db 的收尾 commit 抛 PendingRollbackError（500 覆盖 503 信封）。
        await db.rollback()
        return _error(503, "SNAPSHOT_FAILED", "学情快照聚合失败，请稍后重试")

    upstream_body = {
        "name": payload.name,
        "source": snapshot.source,
        "window_start": _iso_utc(payload.window_start),
        "window_end": _iso_utc(payload.window_end),
        "sample_size": snapshot.sample_size,
        "record_count": snapshot.record_count,
        "kps_count": snapshot.kps_count,
        "variables": snapshot.variables,
        "aggregates": snapshot.aggregates,
        "version": "v1",
        "status": "insufficient" if snapshot.insufficient else "ready",
    }

    # 3) 转发到 8300（原样返回其 JSON/status）。
    created = await _call_upstream(
        "POST",
        f"{_PREFIX}/projects/{project_id}/edu/datasets",
        identity=identity,
        trace_id=trace_id,
        json_body=upstream_body,
    )
    if isinstance(created, JSONResponse):
        return created
    return _pass_through(created)


@router.post(PACK_PUBLISH_PATH)
async def publish_education_pack(
    project_id: str,
    pack_id: str,
    request: Request,
    identity: CurrentIdentity = Depends(require_role("researcher")),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    trace_id = _trace_id(request)

    # 1) 先从 8300 读取 pack（对象级授权由 8300 完成；404/403 原样透传）。
    fetched = await _call_upstream(
        "GET",
        f"{_PREFIX}/projects/{project_id}/edu/knowledge-packs/{pack_id}",
        identity=identity,
        trace_id=trace_id,
    )
    if isinstance(fetched, JSONResponse):
        return fetched
    if fetched.status_code != 200:
        return _pass_through(fetched)

    try:
        fetched_body = fetched.json()
    except ValueError:
        return _error(502, "UPSTREAM_UNAVAILABLE", "科研端返回了非法的知识包响应")
    pack = fetched_body.get("pack") if isinstance(fetched_body, dict) else None
    if not isinstance(pack, dict):
        return _error(502, "UPSTREAM_UNAVAILABLE", "科研端返回了非法的知识包响应")
    pack_status = pack.get("status")
    if pack_status not in ("approved", "published"):
        return _error(
            409,
            "PACK_NOT_APPROVED",
            f"知识包必须审核通过（approved）后才能发布，当前状态：{pack.get('status')!r}",
        )

    # 2) 写统一知识库：只 flush；事务边界由本路由掌控。
    #    已发布（published）的 pack 也重入同一个幂等写入器：若上次 KB 事务已丢
    #    （例如标记已提交但文档回滚），这里按 research_pack_id 补写 / 取回文档，
    #    再幂等回调 8300 标记，使「published 但没有知识库行」可被修复。
    #    写入器只接受 approved，故 published 时按 approved 输入重放（发布事实不变）。
    writer_pack = (
        pack if pack_status == "approved" else {**pack, "status": "approved"}
    )
    try:
        embedder = EmbeddingProvider(await resolve_embedding_config(db))
        knowledge_doc_id = await publish_pack_to_kb(
            db,
            pack=writer_pack,
            actor_id=identity.user_id,
            embedder=embedder,
        )
        # **先提交 KB 事务，再回调 8300**：这样标记失败 / 响应丢失时，知识库行已持久，
        # 重试会命中写入器的 research_pack_id 幂等分支，不会出现「published 但无 KB 行」
        # 的不可恢复状态。
        await db.commit()
    except InvalidPackState as e:
        await db.rollback()
        return _error(422, "PACK_NOT_PUBLISHABLE", str(e))
    except Exception:  # noqa: BLE001 - 任何失败都不得留下半写知识库
        await db.rollback()
        logger.exception("research_edu.kb_publish_failed", pack_id=pack_id)
        return _error(503, "KB_PUBLISH_FAILED", "知识库写入失败，请稍后重试")

    # 3) 回调 8300 标记发布（mark 本身幂等：已 published 返回原行、保留首次 doc id）。
    #    KB 已提交，这里失败不再 rollback（没有可回滚的待定写入）；返回错误后客户端
    #    可安全重试，走上面的修复路径。
    marked = await _call_upstream(
        "POST",
        f"{_PREFIX}/projects/{project_id}/edu/knowledge-packs/{pack_id}/publish",
        identity=identity,
        trace_id=trace_id,
        json_body={"knowledge_doc_id": str(knowledge_doc_id)},
    )
    if isinstance(marked, JSONResponse):
        return marked
    if marked.status_code >= 300:
        return _pass_through(marked)

    return JSONResponse(
        status_code=200,
        content={
            "knowledge_doc_id": str(knowledge_doc_id),
            "pack_id": pack_id,
        },
    )


__all__ = ["router"]
