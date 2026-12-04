"""RV19 · 教育科研表（数据集快照 / 分析 / 发现 / 知识包 / 审核）。

Revision ID: 0020_rv19_education
Revises: 0019_rv18_terminology
Create Date: 2026-12-04

设计依据
--------
`docs/superpowers/specs/2026-12-04-research-education-module-design.md` §7：
科研端新增有边界的「教育科研」工作区（数据集快照 / 分析 / 成果反哺），
不构成通用 BI。表名以 `research_education_*` 为权威，设计稿里的 `edu_*`
只是概念别名，不另建一套。

五张表
------
| 表 | 说明 |
|---|---|
| `research_education_dataset`  | 匿名聚合快照（只存聚合，不存学生原始行/PII） |
| `research_education_analysis` | 一次确定性分析运行（params → result） |
| `research_education_finding`  | 分析结论沉淀成的发现 |
| `research_education_pack`     | 可审核、可发布的知识包 |
| `research_education_review`   | 知识包审核记录（append-only） |

隔离
----
所有行带 `tenant_id`；除 review 外的项目级行同时带 `project_id`（review 也冗余
两组隔离键，见下）。查询一律 `tenant_id + project_id` 双键过滤（KERNEL §7）。

纯加法式
--------
本迁移只建表 + 建索引 + 建 FK，不触碰任何既有表/列。
`downgrade()` 只 drop 本迁移新建的对象；`downgrade -1` 后 0019 的
`research_terminology` 必须仍在（由 `tests/migration/test_0020_education.py` 验证）。

不改既有迁移（BACKEND-CONTRACT §82）。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
import sys

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision: str = "0020_rv19_education"
down_revision: str | None = "0019_rv18_terminology"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 与 `research_workspace/models.py` 保持一致的 schema 解析（避免 import 整个 app）
SERVICE_ROOT = Path(__file__).resolve().parents[2]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from research_vnext.core.config import db_schema  # noqa: E402

SCHEMA = db_schema()

NOW = sa.text("now()")
JSONB_LIST = sa.text("'[]'::jsonb")
JSONB_OBJ = sa.text("'{}'::jsonb")


def upgrade() -> None:
    # ---- 1) 数据集快照 ----
    op.create_table(
        "research_education_dataset",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("project_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=False, server_default=""),
        sa.Column("source", sa.String(64), nullable=False, server_default=""),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("record_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("kps_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("variables", JSONB(), nullable=False, server_default=JSONB_LIST),
        sa.Column("aggregates", JSONB(), nullable=False, server_default=JSONB_OBJ),
        sa.Column("version", sa.String(32), nullable=False, server_default="v1"),
        # 无数据时默认 insufficient（诚实空态），ready 由服务显式写入
        sa.Column("status", sa.String(16), nullable=False, server_default="insufficient"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_red20_project", "research_education_dataset", ["tenant_id", "project_id"], schema=SCHEMA
    )

    # ---- 2) 分析运行 ----
    op.create_table(
        "research_education_analysis",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("project_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("params", JSONB(), nullable=False, server_default=JSONB_OBJ),
        sa.Column("result", JSONB(), nullable=False, server_default=JSONB_OBJ),
        sa.Column("status", sa.String(16), nullable=False, server_default="ok"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            [f"{SCHEMA}.research_education_dataset.id"],
            name="fk_rea20_dataset",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_rea20_project", "research_education_analysis", ["tenant_id", "project_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_rea20_dataset", "research_education_analysis", ["project_id", "dataset_id"], schema=SCHEMA
    )

    # ---- 3) 发现 ----
    op.create_table(
        "research_education_finding",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("project_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("analysis_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("claim", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence", JSONB(), nullable=False, server_default=JSONB_LIST),
        sa.Column("applicability", sa.Text(), nullable=False, server_default=""),
        sa.Column("suggestions", JSONB(), nullable=False, server_default=JSONB_LIST),
        sa.Column("limitations", JSONB(), nullable=False, server_default=JSONB_LIST),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            [f"{SCHEMA}.research_education_analysis.id"],
            name="fk_ref20_analysis",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_ref20_project", "research_education_finding", ["tenant_id", "project_id"], schema=SCHEMA
    )

    # ---- 4) 知识包 ----
    op.create_table(
        "research_education_pack",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("project_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("finding_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("claim", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence", JSONB(), nullable=False, server_default=JSONB_LIST),
        sa.Column("applicability", sa.Text(), nullable=False, server_default=""),
        sa.Column("suggestions", JSONB(), nullable=False, server_default=JSONB_LIST),
        sa.Column("limitations", JSONB(), nullable=False, server_default=JSONB_LIST),
        sa.Column("review_checks", JSONB(), nullable=False, server_default=JSONB_OBJ),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("reviewer", sa.Text(), nullable=False, server_default=""),
        sa.Column("knowledge_doc_id", PGUUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["finding_id"],
            [f"{SCHEMA}.research_education_finding.id"],
            name="fk_rep20_finding",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_rep20_project", "research_education_pack", ["tenant_id", "project_id"], schema=SCHEMA
    )

    # ---- 5) 审核记录（append-only；冗余 tenant/project 便于直接过滤）----
    op.create_table(
        "research_education_review",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("project_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("pack_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("checks", JSONB(), nullable=False, server_default=JSONB_OBJ),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.ForeignKeyConstraint(
            ["pack_id"],
            [f"{SCHEMA}.research_education_pack.id"],
            name="fk_rer20_pack",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_rer20_project", "research_education_review", ["tenant_id", "project_id"], schema=SCHEMA
    )


def downgrade() -> None:
    # 逆依赖顺序：review → pack → finding → analysis → dataset
    op.drop_index("ix_rer20_project", table_name="research_education_review", schema=SCHEMA)
    op.drop_table("research_education_review", schema=SCHEMA)

    op.drop_index("ix_rep20_project", table_name="research_education_pack", schema=SCHEMA)
    op.drop_table("research_education_pack", schema=SCHEMA)

    op.drop_index("ix_ref20_project", table_name="research_education_finding", schema=SCHEMA)
    op.drop_table("research_education_finding", schema=SCHEMA)

    op.drop_index("ix_rea20_dataset", table_name="research_education_analysis", schema=SCHEMA)
    op.drop_index("ix_rea20_project", table_name="research_education_analysis", schema=SCHEMA)
    op.drop_table("research_education_analysis", schema=SCHEMA)

    op.drop_index("ix_red20_project", table_name="research_education_dataset", schema=SCHEMA)
    op.drop_table("research_education_dataset", schema=SCHEMA)
