"""恢复 Mathesis 知识库 + 知识图谱底层地基快照。

快照来源：``foundation/knowledge/snapshot/*.jsonl.gz``（由 ``foundation/knowledge/MANIFEST.json``
记录行数与 sha256）。

用法（在 services/api 下）::

    # 只检查快照文件与 manifest 是否一致，不连数据库
    .venv/Scripts/python.exe scripts/restore_knowledge_foundation.py

    # 校验当前 math_arena 的表计数是否与快照一致
    .venv/Scripts/python.exe scripts/restore_knowledge_foundation.py --verify-only

    # 幂等写入当前 math_arena（建议空库/新环境；不会删除用户数据）
    .venv/Scripts/python.exe scripts/restore_knowledge_foundation.py --apply

纪律：
- 不写 .env、不打印数据库密码；连接串只从 ``settings.database_url`` 读取。
- 只恢复知识库/知识图谱表，不触碰用户、会话、消息、掌握度等业务表。
- ``--apply`` 使用 ``ON CONFLICT DO NOTHING``；重复执行不会重复插入。
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import sys
import uuid
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert

import app.models  # noqa: F401,E402  (导入 app.models 会注册全部表)
from app.models import Base  # noqa: F401,E402

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SNAPSHOT_DIR = REPO_ROOT / "foundation" / "knowledge" / "snapshot"
DEFAULT_MANIFEST = REPO_ROOT / "foundation" / "knowledge" / "MANIFEST.json"

# 依赖顺序：父表在前，桥接表在后。
TABLE_ORDER = [
    "knowledge_docs",
    "knowledge_points",
    "chunks",
    "kp_prerequisites",
    "curriculum_topics",
    "curriculum_prerequisites",
    "curriculum_topic_links",
    "chunk_topic_links",
]

VECTOR_TABLES = {"chunks", "curriculum_topics"}
BATCH_SIZE = 8


def _coerce_type(value: Any, column_type: Any) -> Any:
    """把 JSONL 中的标量转换为 SQLAlchemy 列需要的 Python 类型。"""
    if value is None:
        return None
    if isinstance(column_type, PG_UUID):
        return uuid.UUID(str(value))
    if isinstance(column_type, ARRAY):
        return [_coerce_type(item, column_type.item_type) for item in value]
    if isinstance(column_type, Vector) and isinstance(value, str):
        parsed = json.loads(value)
        return [float(item) for item in parsed]
    if isinstance(column_type, DateTime) and isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value


def _coerce(value: Any, column: Any) -> Any:
    return _coerce_type(value, column.type)


def _read_rows(path: Path, table_name: str) -> Iterator[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"snapshot file missing: {path}")
    table = Base.metadata.tables[table_name]
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_no} is not a JSON object")
            yield {
                col.name: _coerce(row.get(col.name), col)
                for col in table.columns
                if col.name in row
            }


def snapshot_counts(snapshot_dir: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table_name in TABLE_ORDER:
        path = snapshot_dir / f"{table_name}.jsonl.gz"
        if not path.is_file():
            raise FileNotFoundError(f"snapshot file missing: {path}")
        counts[table_name] = sum(1 for _ in _read_rows(path, table_name))
    return counts


def _manifest_counts(manifest_path: Path) -> dict[str, int]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    tables = data.get("tables")
    if not isinstance(tables, dict):
        raise ValueError(f"manifest has no tables object: {manifest_path}")
    return {name: int(item["rows"]) for name, item in tables.items() if isinstance(item, dict)}


async def _current_counts() -> dict[str, int]:
    from app.models.database import async_session_factory

    counts: dict[str, int] = {}
    async with async_session_factory() as session:
        for table_name in TABLE_ORDER:
            table = Base.metadata.tables[table_name]
            counts[table_name] = int(
                (await session.execute(select(func.count()).select_from(table))).scalar_one()
            )
    return counts


async def apply_snapshot(
    snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR,
    *,
    batch_size: int = BATCH_SIZE,
) -> dict[str, int]:
    """把快照幂等写入当前数据库，返回每张表实际读取的行数。"""
    from app.models.database import async_session_factory

    written: dict[str, int] = {}
    async with async_session_factory() as session:
        for table_name in TABLE_ORDER:
            table = Base.metadata.tables[table_name]
            rows = list(_read_rows(snapshot_dir / f"{table_name}.jsonl.gz", table_name))
            if table_name == "knowledge_docs":
                # 地基文档是全局教材，不依赖业务用户；空库恢复时不能要求 uploader 外键存在。
                for row in rows:
                    row["uploader_id"] = None
            if table_name == "knowledge_points":
                # self-FK：父节点必须先于子节点插入。
                rows.sort(
                    key=lambda row: (
                        row.get("parent_id") is not None,
                        str(row.get("code") or ""),
                    )
                )
            written[table_name] = len(rows)
            size = batch_size if table_name in VECTOR_TABLES else 200
            for start in range(0, len(rows), size):
                batch = rows[start : start + size]
                if not batch:
                    continue
                stmt = pg_insert(table).values(batch).on_conflict_do_nothing()
                await session.execute(stmt)
            await session.commit()
        # 显式 id 插入后推进序列，避免后续插入撞主键。
        await session.execute(
            text(
                "SELECT setval(pg_get_serial_sequence('kp_prerequisites', 'id'), "
                "COALESCE((SELECT MAX(id) FROM kp_prerequisites), 1), "
                "EXISTS (SELECT 1 FROM kp_prerequisites))"
            )
        )
        await session.commit()
    return written


def _print_report(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="恢复 Mathesis 知识库 + 知识图谱地基快照")
    parser.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT_DIR)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--apply", action="store_true", help="写入数据库（幂等）")
    parser.add_argument("--verify-only", action="store_true", help="只比对数据库计数")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.apply and args.verify_only:
        parser.error("--apply 与 --verify-only 不能同时使用")

    expected = _manifest_counts(args.manifest) if args.manifest.is_file() else {}
    actual_files = snapshot_counts(args.snapshot_dir)

    if not args.apply and not args.verify_only:
        mismatches = {
            name: {"manifest": expected.get(name), "snapshot": count}
            for name, count in actual_files.items()
            if expected and expected.get(name) != count
        }
        _print_report(
            {
                "status": "error" if mismatches else "ok",
                "mode": "dry-run",
                "snapshot_dir": str(args.snapshot_dir),
                "counts": actual_files,
                "manifest_mismatches": mismatches,
            }
        )
        return 1 if mismatches else 0

    if args.verify_only:
        try:
            current = asyncio.run(_current_counts())
        except Exception as exc:  # noqa: BLE001 - 数据库不可用时给清晰错误
            _print_report(
                {"status": "error", "mode": "verify-only", "error": f"{type(exc).__name__}: {exc}"}
            )
            return 2
        mismatches = {
            name: {"expected": actual_files[name], "actual": current.get(name)}
            for name in TABLE_ORDER
            if current.get(name) != actual_files[name]
        }
        _print_report(
            {
                "status": "ok" if not mismatches else "error",
                "mode": "verify-only",
                "counts": current,
                "mismatches": mismatches,
            }
        )
        return 0 if not mismatches else 1

    async def _apply_and_report() -> tuple[dict[str, int], dict[str, int]]:
        written = await apply_snapshot(args.snapshot_dir)
        after = await _current_counts()
        return written, after

    written, after = asyncio.run(_apply_and_report())
    mismatches = {
        name: {"snapshot": actual_files[name], "actual": after.get(name)}
        for name in TABLE_ORDER
        if after.get(name) != actual_files[name]
    }
    _print_report(
        {
            "status": "ok" if not mismatches else "error",
            "mode": "apply",
            "written": written,
            "counts": after,
            "mismatches": mismatches,
        }
    )
    return 0 if not mismatches else 1


if __name__ == "__main__":
    raise SystemExit(main())
