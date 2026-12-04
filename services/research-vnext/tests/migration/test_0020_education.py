"""RV19 · 教育科研表（真实 PostgreSQL，禁 SQLite / in-memory）。

覆盖两件事：

1. **迁移**：`0020_rv19_education` 建出五张 `research_education_*` 表、JSONB 列类型
   正确、`downgrade -1` 只回退本迁移（0019 的 `research_terminology` 仍在）。
2. **ORM 行**：按 brief 意图（brief 里的 `pg_session` 夹具不存在）在真实 PG 上
   创建行、断言 Python/DB 默认值与主键；分析 → 发现 → 知识包 → 审核沿 FK 串联。

隔离：迁移用 `mig_env`（独立 schema，跑完 downgrade base + drop）；
ORM 行用本 pytest 会话的 `IT_SCHEMA`（已是 `rv8300_it_<random>` 独立 schema），
按本模块的随机 `tenant_id` 清理，不碰其它用例的数据。
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

SERVICE_ROOT = Path(__file__).resolve().parents[2]

from tests.conftest import IT_SCHEMA, assert_real_postgres  # noqa: E402

EDUCATION_TABLES = (
    "research_education_dataset",
    "research_education_analysis",
    "research_education_finding",
    "research_education_pack",
    "research_education_review",
)

#: 必须被建模为 JSONB 的列。
JSONB_COLUMNS = (
    ("research_education_dataset", "variables"),
    ("research_education_dataset", "aggregates"),
    ("research_education_analysis", "params"),
    ("research_education_analysis", "result"),
    ("research_education_finding", "evidence"),
    ("research_education_finding", "suggestions"),
    ("research_education_finding", "limitations"),
    ("research_education_pack", "evidence"),
    ("research_education_pack", "suggestions"),
    ("research_education_pack", "limitations"),
    ("research_education_pack", "review_checks"),
    ("research_education_review", "checks"),
)


def _run(args: list[str], env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(SERVICE_ROOT),
        env=env,
        capture_output=True,
        text=True,
        # Windows 默认 GBK 解中文迁移 docstring 会抛 UnicodeDecodeError。
        encoding="utf-8",
        errors="replace",
    )


def _sync_url(pg_url: str) -> str:
    return pg_url.replace("+psycopg", "").replace("+asyncpg", "")


def _schema_exists(pg_url: str, schema: str) -> bool:
    with psycopg.connect(_sync_url(pg_url)) as c:
        row = c.execute(
            "select 1 from information_schema.schemata where schema_name=%s", (schema,)
        ).fetchone()
    return row is not None


def _table_columns(pg_url: str, schema: str) -> dict[tuple[str, str], str]:
    with psycopg.connect(_sync_url(pg_url)) as c:
        rows = c.execute(
            "select table_name, column_name, data_type from information_schema.columns "
            "where table_schema=%s",
            (schema,),
        ).fetchall()
    return {(t, col): dtype for t, col, dtype in rows}


@pytest.fixture()
def mig_env(pg_url: str):
    """独立 schema 的 alembic 环境（与 roundtrip 测试同款模式）。"""
    assert_real_postgres(pg_url)
    schema = f"rv8300_edu_mig_{uuid.uuid4().hex[:12]}"
    env = dict(os.environ)
    env["RESEARCH_DATABASE_URL"] = pg_url
    env["RESEARCH_DB_SCHEMA"] = schema
    env["RESEARCH_ENV"] = "test"
    return env, schema


@pytest.fixture(scope="module")
def education_db(pg_url: str):
    """把会话 schema 迁移到 head，再交出真实 PG Session。

    若 schema 由本夹具创建（此前不存在），teardown 回退到 base 并删除；
    若其它用例已创建（集成测试共用 `IT_SCHEMA`），只清理本模块租户的行。
    """
    assert_real_postgres(pg_url)
    env = dict(os.environ)
    env["RESEARCH_DATABASE_URL"] = pg_url
    env["RESEARCH_DB_SCHEMA"] = IT_SCHEMA
    env["RESEARCH_ENV"] = "test"

    preexisting = _schema_exists(pg_url, IT_SCHEMA)
    r = _run(["upgrade", "head"], env)
    assert r.returncode == 0, f"alembic upgrade head 失败:\n{r.stdout}\n{r.stderr}"

    engine = create_engine(pg_url, future=True)
    session = Session(engine, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
        if not preexisting:
            downgrade = _run(["downgrade", "base"], env)
            assert downgrade.returncode == 0, f"{downgrade.stdout}\n{downgrade.stderr}"
            with psycopg.connect(_sync_url(pg_url), autocommit=True) as c:
                c.execute(f'DROP SCHEMA IF EXISTS "{IT_SCHEMA}" CASCADE')


@pytest.fixture()
def edu_tenant(education_db):
    """本模块独享的租户；teardown 按 tenant_id 删除本模块插入的行。"""
    tenant_id = uuid.uuid4()
    yield tenant_id
    education_db.rollback()  # 清掉用例可能留下的失败事务
    with education_db.begin():
        for table in (
            "research_education_review",
            "research_education_pack",
            "research_education_finding",
            "research_education_analysis",
            "research_education_dataset",
        ):
            education_db.execute(
                text(f'DELETE FROM "{IT_SCHEMA}".{table} WHERE tenant_id = :t'),
                {"t": tenant_id},
            )


def test_dataset_row_defaults_and_id(education_db, edu_tenant):
    """brief Step 1 的意图：真实 PG 上建行，主键与默认值成立。"""
    from research_vnext.core.education.models import EducationDatasetRow

    project_id, actor_id = uuid.uuid4(), uuid.uuid4()
    row = EducationDatasetRow(
        tenant_id=edu_tenant,
        project_id=project_id,
        actor_id=actor_id,
        name="2026 秋季",
        source="student_learning",
        window_start=datetime(2026, 9, 1, tzinfo=timezone.utc),
        window_end=datetime(2026, 11, 30, tzinfo=timezone.utc),
        sample_size=0,
        record_count=0,
        kps_count=0,
        variables=[],
        aggregates={},
        version="v1",
        status="insufficient",
    )
    education_db.add(row)
    education_db.commit()

    assert row.id is not None
    assert row.status == "insufficient"
    assert row.created_at is not None
    assert row.updated_at is not None

    # 省略 status / variables / aggregates / version 时走默认值
    defaulted = EducationDatasetRow(
        tenant_id=edu_tenant,
        project_id=project_id,
        actor_id=actor_id,
        name="默认值快照",
        source="student_learning",
        window_start=datetime(2026, 9, 1, tzinfo=timezone.utc),
        window_end=datetime(2026, 11, 30, tzinfo=timezone.utc),
    )
    education_db.add(defaulted)
    education_db.commit()

    assert defaulted.id is not None
    assert defaulted.status == "insufficient"
    assert defaulted.variables == []
    assert defaulted.aggregates == {}
    assert defaulted.version == "v1"
    assert defaulted.sample_size == 0
    assert defaulted.record_count == 0
    assert defaulted.kps_count == 0


def test_analysis_finding_pack_review_chain(education_db, edu_tenant):
    """分析 → 发现 → 知识包 → 审核沿 FK 串联，状态默认值符合词表。"""
    from research_vnext.core.education.models import (
        EducationAnalysisRow,
        EducationDatasetRow,
        EducationFindingRow,
        EducationPackRow,
        EducationReviewRow,
    )

    project_id, actor_id = uuid.uuid4(), uuid.uuid4()
    dataset = EducationDatasetRow(
        tenant_id=edu_tenant,
        project_id=project_id,
        actor_id=actor_id,
        name="2026 秋季",
        source="student_learning",
        window_start=datetime(2026, 9, 1, tzinfo=timezone.utc),
        window_end=datetime(2026, 11, 30, tzinfo=timezone.utc),
    )
    education_db.add(dataset)
    education_db.commit()

    analysis = EducationAnalysisRow(
        tenant_id=edu_tenant,
        project_id=project_id,
        dataset_id=dataset.id,
        actor_id=actor_id,
        kind="mastery",
        params={"grade": "高一年级"},
        result={"kind": "mastery", "status": "ok", "series": []},
    )
    education_db.add(analysis)
    education_db.commit()
    assert analysis.id is not None
    assert analysis.status == "ok"

    finding = EducationFindingRow(
        tenant_id=edu_tenant,
        project_id=project_id,
        analysis_id=analysis.id,
        actor_id=actor_id,
        title="函数单调性掌握度偏低",
        claim="样本内函数单调性知识点均值 0.41。",
        evidence=[{"analysis_id": str(analysis.id)}],
        applicability="高一函数单元",
        suggestions=["增加单调性变式训练"],
        limitations=["样本仅覆盖单一学期"],
    )
    education_db.add(finding)
    education_db.commit()
    assert finding.id is not None
    assert finding.status == "draft"

    pack = EducationPackRow(
        tenant_id=edu_tenant,
        project_id=project_id,
        finding_id=finding.id,
        actor_id=actor_id,
        title="函数单调性教学知识包",
        claim=finding.claim,
        evidence=finding.evidence,
        applicability=finding.applicability,
        suggestions=finding.suggestions,
        limitations=finding.limitations,
        review_checks={},
    )
    education_db.add(pack)
    education_db.commit()
    assert pack.id is not None
    assert pack.status == "draft"
    assert pack.knowledge_doc_id is None
    assert pack.reviewer == ""

    review = EducationReviewRow(
        tenant_id=edu_tenant,
        project_id=project_id,
        pack_id=pack.id,
        actor_id=actor_id,
        decision="approve",
        checks={
            "authenticity": True,
            "math_correctness": True,
            "applicability": True,
        },
        note="三项审核通过",
    )
    education_db.add(review)
    education_db.commit()
    assert review.id is not None
    assert review.decision == "approve"
    assert review.created_at is not None


def test_migration_creates_tables_jsonb_and_downgrade(mig_env, pg_url) -> None:
    """迁移建表 + JSONB 类型 + `downgrade -1` 只回退 0020。"""
    env, schema = mig_env
    try:
        r = _run(["upgrade", "head"], env)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"

        columns = _table_columns(pg_url, schema)
        tables = {t for t, _ in columns}
        for table in EDUCATION_TABLES:
            assert table in tables, f"缺少表 {table}"
        for table, column in JSONB_COLUMNS:
            assert (table, column) in columns, f"缺少列 {table}.{column}"
            assert columns[(table, column)] == "jsonb", (
                f"{table}.{column} 应为 jsonb，实际 {columns[(table, column)]}"
            )

        # 每张项目表都带 tenant_id / project_id（review 通过 pack 归属也带）
        for table in EDUCATION_TABLES:
            assert (table, "tenant_id") in columns, f"{table} 缺 tenant_id"
            assert (table, "project_id") in columns, f"{table} 缺 project_id"

        r = _run(["downgrade", "-1"], env)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"

        after = _table_columns(pg_url, schema)
        after_tables = {t for t, _ in after}
        for table in EDUCATION_TABLES:
            assert table not in after_tables, f"downgrade -1 后仍残留 {table}"
        # 只回退一版：0019 的表必须还在
        assert "research_terminology" in after_tables

        # 再 upgrade，确认迁移链可重复
        r = _run(["upgrade", "head"], env)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
        assert {t for t, _ in _table_columns(pg_url, schema)} >= set(EDUCATION_TABLES)
    finally:
        _run(["downgrade", "base"], env)
        with psycopg.connect(_sync_url(pg_url), autocommit=True) as c:
            c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


def test_education_input_models_defaults() -> None:
    """Pydantic 输入模型按 brief 字段与词表提供默认值。"""
    from research_vnext.core.education.models import (
        AnalysisCreate,
        DatasetCreate,
        FindingCreate,
        PackCreate,
        ReviewCreate,
    )

    dataset = DatasetCreate(
        name="2026 秋季",
        source="student_learning",
        window_start=datetime(2026, 9, 1, tzinfo=timezone.utc),
        window_end=datetime(2026, 11, 30, tzinfo=timezone.utc),
    )
    assert dataset.status == "insufficient"
    assert dataset.variables == []
    assert dataset.aggregates == {}
    assert dataset.version == "v1"

    dataset_id, analysis_id, finding_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    analysis = AnalysisCreate(dataset_id=dataset_id, kind="mastery")
    assert analysis.params == {}
    finding = FindingCreate(
        analysis_id=analysis_id, title="t", claim="c", applicability="a"
    )
    assert finding.evidence == [] and finding.suggestions == [] and finding.limitations == []
    pack = PackCreate(finding_id=finding_id, title="t", claim="c", applicability="a")
    assert pack.evidence == [] and pack.suggestions == [] and pack.limitations == []
    review = ReviewCreate(
        checks={
            "authenticity": True,
            "math_correctness": True,
            "applicability": True,
        },
        decision="approve",
    )
    assert review.note == ""

    # 状态词表在输入边界即拒绝非法值
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        DatasetCreate(
            name="x",
            source="student_learning",
            window_start=dataset.window_start,
            window_end=dataset.window_end,
            status="published",
        )
    with pytest.raises(ValidationError):
        ReviewCreate(checks={"authenticity": True}, decision="maybe")
