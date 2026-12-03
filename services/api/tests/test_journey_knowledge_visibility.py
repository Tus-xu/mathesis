"""教材共享元数据可见性测试（Task 6）

验证：
- 快照 `knowledge_docs.jsonl.gz` 中所有 textbook 文档 `meta.shared=true`，
  且 `MANIFEST.json` 的 rows/bytes/sha256 与文件真实一致；
- 隔离库 `math_arena_journey` 中所有 textbook 文档（jrn_002 迁移后）`meta.shared=true`；
- 学生 scope 的 RAG 检索能命中教材切片（scope=student + content_type=textbook）。

说明：conftest 会把应用 DATABASE_URL 强制到 `test_math_arena`（空知识库），
本文件按任务要求直接连接隔离库 `math_arena_journey` 验证数据迁移结果；
库不可达时 DB 用例 skip（快照用例仍强制执行）。

运行：cd services/api && .venv/Scripts/python.exe -m pytest tests/test_journey_knowledge_visibility.py -q
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.kernel import rag as rag_module
from app.kernel.rag import RAGPipeline
from app.models.knowledge_doc import KnowledgeDoc

REPO_ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT_DOCS = REPO_ROOT / "foundation" / "knowledge" / "snapshot" / "knowledge_docs.jsonl.gz"
MANIFEST = REPO_ROOT / "foundation" / "knowledge" / "MANIFEST.json"


def _journey_db_url() -> str:
    """隔离库连接串：显式 override > 复用 DATABASE_URL 的 host/port/凭证。

    conftest 会在导入测试模块前把 DATABASE_URL 指向 test_math_arena，
    这里只替换库名，保证 CI service 映射（如 5432）同样可用。
    """
    override = os.environ.get("JOURNEY_DATABASE_URL")
    if override:
        return override
    raw = os.environ.get("DATABASE_URL") or ""
    parsed = urlparse(raw if "://" in raw else "")
    if not parsed.hostname:
        return "postgresql+asyncpg://postgres:postgres@127.0.0.1:54329/math_arena_journey"
    auth = parsed.username or "postgres"
    if parsed.password:
        auth = f"{auth}:{parsed.password}"
    return f"postgresql+asyncpg://{auth}@{parsed.hostname}:{parsed.port or 5432}/math_arena_journey"


JOURNEY_DB_URL = _journey_db_url()


def _read_snapshot_docs() -> list[dict]:
    with gzip.open(SNAPSHOT_DOCS, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _is_textbook(row: dict) -> bool:
    return str(row.get("source_type") or "").lower() == "textbook"


def test_snapshot_textbook_docs_mark_shared():
    rows = _read_snapshot_docs()
    textbook = [row for row in rows if _is_textbook(row)]
    assert textbook, "快照中应包含 textbook 文档"
    for row in textbook:
        assert (row.get("meta") or {}).get("shared") is True, row["id"]


def test_snapshot_manifest_matches_file():
    raw = SNAPSHOT_DOCS.read_bytes()
    rows = _read_snapshot_docs()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    entry = manifest["tables"]["knowledge_docs"]
    assert entry["rows"] == len(rows)
    assert entry["bytes"] == len(raw)
    assert entry["sha256"] == hashlib.sha256(raw).hexdigest()


@pytest_asyncio.fixture
async def journey_session_factory():
    engine = create_async_engine(JOURNEY_DB_URL, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            await conn.execute(select(1))
    except Exception as exc:  # noqa: BLE001 - 隔离库不可达时跳过 DB 用例
        await engine.dispose()
        pytest.skip(f"math_arena_journey 不可达: {exc}")
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def test_journey_db_textbook_docs_have_shared_meta(journey_session_factory):
    async with journey_session_factory() as db:
        docs = (
            (
                await db.execute(
                    select(KnowledgeDoc).where(func.lower(KnowledgeDoc.source_type) == "textbook")
                )
            )
            .scalars()
            .all()
        )
        assert docs, "隔离库应已恢复教材知识文档"
        for doc in docs:
            assert (doc.meta_ or {}).get("shared") is True, doc.id


async def test_student_scope_retrieve_finds_textbook_slices(journey_session_factory, monkeypatch):
    # 三路召回各自使用 async_session_factory；测试里指向隔离库
    monkeypatch.setattr(rag_module, "async_session_factory", journey_session_factory)

    async def _no_rerank(self) -> bool:
        return False

    monkeypatch.setattr(RAGPipeline, "_rerank_health_ok", _no_rerank)

    async with journey_session_factory() as db:
        result = await RAGPipeline().retrieve(
            "函数 单调性",
            db=db,
            mode="fulltext",
            scope="student",
            content_type="textbook",
        )

    assert result.answerable is True
    assert result.chunks, "学生 scope 应能检索到共享教材切片"
    assert result.refuse_reason == ""
