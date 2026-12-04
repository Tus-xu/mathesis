"""刷新 knowledge foundation 快照的教材共享元数据（Task 6）

背景：5 册授权教材切片的 `knowledge_docs.meta` 缺少 `shared` 键，学生 scope 的
RAG 过滤（`meta->>'scope' = ANY(...) OR meta->>'shared' = 'true'`）看不到教材。
数据库侧由 alembic `jrn_002_textbook_shared_meta` 修复；本脚本同步可复现快照：

- 重写 `foundation/knowledge/snapshot/knowledge_docs.jsonl.gz`：
  textbook 文档缺失 `meta.shared` 时补 `true`（显式已有值原样保留）；
- 更新 `foundation/knowledge/MANIFEST.json` 中 knowledge_docs 的 rows/bytes/sha256。

用法（在 services/api 下）::

    # 只报告将发生的变化（默认 dry-run，不写文件）
    .venv/Scripts/python.exe scripts/refresh_foundation_snapshot_meta.py

    # 写快照并更新 MANIFEST
    .venv/Scripts/python.exe scripts/refresh_foundation_snapshot_meta.py --apply

    # 只校验快照与 MANIFEST 是否已一致（不一致退出码 1）
    .venv/Scripts/python.exe scripts/refresh_foundation_snapshot_meta.py --check
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SNAPSHOT = REPO_ROOT / "foundation" / "knowledge" / "snapshot" / "knowledge_docs.jsonl.gz"
DEFAULT_MANIFEST = REPO_ROOT / "foundation" / "knowledge" / "MANIFEST.json"

_TEXTBOOK_TYPES = {"textbook"}


def _read_rows(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _dump_rows(rows: list[dict]) -> bytes:
    """确定性 gzip（mtime=0），保证同一内容重复执行 sha256 稳定。"""
    raw = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0) as handle:
        handle.write(raw.encode("utf-8"))
    return buffer.getvalue()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _needs_shared(row: dict) -> bool:
    if str(row.get("source_type") or "").lower() not in _TEXTBOOK_TYPES:
        return False
    meta = row.get("meta")
    if not isinstance(meta, dict):
        return True
    return "shared" not in meta


def _mark_shared(row: dict) -> dict:
    if not _needs_shared(row):
        return row
    updated = dict(row)
    meta = dict(row.get("meta") or {})
    meta["shared"] = True
    updated["meta"] = meta
    return updated


def _manifest_entry(manifest: dict) -> dict:
    tables = manifest.get("tables")
    if not isinstance(tables, dict) or "knowledge_docs" not in tables:
        raise ValueError("MANIFEST 缺少 tables.knowledge_docs")
    return tables["knowledge_docs"]


def _verify(manifest_path: Path, snapshot_path: Path) -> list[str]:
    problems: list[str] = []
    rows = _read_rows(snapshot_path)
    unmarked = [str(row.get("id")) for row in rows if _needs_shared(row)]
    if unmarked:
        problems.append(f"snapshot 仍有 {len(unmarked)} 条 textbook 文档缺少 meta.shared")

    raw = snapshot_path.read_bytes()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = _manifest_entry(manifest)
    actual = {"rows": len(rows), "bytes": len(raw), "sha256": _sha256(raw)}
    for key, value in actual.items():
        if entry.get(key) != value:
            problems.append(f"MANIFEST knowledge_docs.{key}={entry.get(key)!r} != {value!r}")
    counts_docs = (manifest.get("counts") or {}).get("knowledge_docs")
    if counts_docs is not None and counts_docs != len(rows):
        problems.append(f"MANIFEST counts.knowledge_docs={counts_docs!r} != {len(rows)!r}")
    return problems


def run(*, apply: bool, check: bool) -> int:
    rows = _read_rows(DEFAULT_SNAPSHOT)
    changed = sum(1 for row in rows if _needs_shared(row))
    refreshed = [_mark_shared(row) for row in rows]
    payload = _dump_rows(refreshed)
    digest = _sha256(payload)

    print(
        f"[snapshot] rows={len(rows)} changed={changed} "
        f"new_bytes={len(payload)} new_sha256={digest}"
    )

    if check:
        problems = _verify(DEFAULT_MANIFEST, DEFAULT_SNAPSHOT)
        if problems:
            for problem in problems:
                print(f"[check][FAIL] {problem}")
            return 1
        print("[check] OK：快照与 MANIFEST 已一致")
        return 0

    if not apply:
        manifest = json.loads(DEFAULT_MANIFEST.read_text(encoding="utf-8"))
        entry = _manifest_entry(manifest)
        print(
            "[dry-run] 未写文件。当前 MANIFEST："
            f"rows={entry.get('rows')} bytes={entry.get('bytes')} sha256={entry.get('sha256')}"
        )
        print("[dry-run] 加 --apply 写快照并更新 MANIFEST；加 --check 只校验")
        return 0

    DEFAULT_SNAPSHOT.write_bytes(payload)
    manifest = json.loads(DEFAULT_MANIFEST.read_text(encoding="utf-8"))
    entry = _manifest_entry(manifest)
    entry["rows"] = len(refreshed)
    entry["bytes"] = len(payload)
    entry["sha256"] = digest
    if isinstance(manifest.get("counts"), dict):
        manifest["counts"]["knowledge_docs"] = len(refreshed)
    DEFAULT_MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    problems = _verify(DEFAULT_MANIFEST, DEFAULT_SNAPSHOT)
    if problems:
        for problem in problems:
            print(f"[apply][FAIL] {problem}")
        return 1
    print(f"[apply] OK：已重写 {DEFAULT_SNAPSHOT} 并更新 {DEFAULT_MANIFEST}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="写快照并更新 MANIFEST")
    mode.add_argument("--check", action="store_true", help="只校验快照与 MANIFEST")
    args = parser.parse_args(argv)
    return run(apply=args.apply, check=args.check)


if __name__ == "__main__":
    sys.exit(main())
