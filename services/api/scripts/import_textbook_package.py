"""人教A版2019 教材知识切片包 → 全局知识库（1024 维，学生/教师/科研共用）

数据源（用户确认的唯一教材源）：
    D:\\zxsyAI对话重构工程书\\人教A版2019_教材知识切片

包内 `data/slices.all.jsonl` 已含 792 条授权切片与 **预计算 1024 维 bge-m3 向量**；
本脚本只做格式转换与幂等入库，不重新切片、不读 PDF、不调用 embedding API。

写入：
- `knowledge_docs`：每个 (book_id, section, kp_code) 一份文档，title 形如
  「人教A版2019·选择性必修第一册·5. 离心率」；
- `chunks`：每条切片一行，embedding 直接用包内 `embedding_1024`；
  `kp_ids` 关联 `knowledge_points`；`meta` 保留 book/section/subsection/
  slice_id/chunk_id/content_sha256/source_path，供引用回链与全端复用。

全局意识：文档 `meta.scope = "student,teacher,research"`，任何端都可检索；
`meta.source_kind = "textbook"` 供 source_kinds 过滤；后续新增教材包只需换
`--package`，脚本按 `package_key` 幂等，不覆盖其它语料。

用法：
    cd services/api
    DATABASE_URL='postgresql+asyncpg://postgres:postgres@localhost:54329/math_arena_t03' \
      ./.venv/Scripts/python.exe -m scripts.import_textbook_package --dry-run
    DATABASE_URL=... ./.venv/Scripts/python.exe -m scripts.import_textbook_package --force
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

from sqlalchemy import delete, select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEFAULT_PACKAGE = Path(r"D:\zxsyAI对话重构工程书\人教A版2019_教材知识切片")
PACKAGE_TAG = "pep2019-slices-v1"
SCOPE = "student,teacher,research"


def _read_slices(package: Path) -> list[dict]:
    path = package / "data" / "slices.all.jsonl"
    if not path.is_file():
        raise SystemExit(f"缺少切片主数据: {path}")
    rows: list[dict] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            emb = row.get("embedding_1024")
            if not isinstance(emb, list) or len(emb) != 1024:
                # 红线：没有 1024 维向量的切片不入库，但计数报告，不静默
                row["_skip_reason"] = "embedding_not_1024"
            rows.append(row)
    return rows


def _doc_key(row: dict) -> str:
    return f"{row.get('book_id')}|{row.get('section')}|{row.get('kp_code')}"


def _doc_title(row: dict) -> str:
    section = str(row.get("section_display") or row.get("section") or "未分节").strip()
    volume = str(row.get("volume") or row.get("book_name") or "").strip()
    return f"人教A版2019·{volume}·{section}"


async def _run(args) -> None:
    package = Path(args.package)
    rows = _read_slices(package)
    usable = [r for r in rows if "_skip_reason" not in r]
    skipped = [r for r in rows if "_skip_reason" in r]
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in usable:
        groups[_doc_key(r)].append(r)

    print(f"package={package}")
    print(f"slices={len(rows)} usable={len(usable)} skipped={len(skipped)} docs={len(groups)}")
    if skipped:
        print("skipped sample:", [(r.get("slice_id"), r.get("_skip_reason")) for r in skipped[:5]])
    if args.dry_run:
        sample = usable[0]
        print("sample doc:", _doc_title(sample))
        print(
            "sample keys:",
            {k: sample.get(k) for k in ("book_id", "section", "kp_code", "chunk_id", "char_count")},
        )
        print("embedding_dim:", len(sample["embedding_1024"]))
        return

    from app.models.chunk import Chunk
    from app.models.database import async_session_factory
    from app.models.knowledge_doc import KnowledgeDoc
    from app.models.knowledge_point import KnowledgePoint

    async with async_session_factory() as db:
        kp_rows = (await db.execute(select(KnowledgePoint.code, KnowledgePoint.id))).all()
        kp_by_code = {str(code): pid for code, pid in kp_rows}
        print(f"knowledge_points={len(kp_by_code)}")

        # 幂等：按 package_tag 找旧文档，--force 时删除其 chunks/docs
        old_docs = (
            (
                await db.execute(
                    select(KnowledgeDoc).where(
                        KnowledgeDoc.meta_["package_tag"].astext == PACKAGE_TAG
                    )
                )
            )
            .scalars()
            .all()
        )
        if old_docs:
            if not args.force:
                print(f"已存在 {len(old_docs)} 份同包文档；加 --force 重导。")
                return
            old_ids = [d.id for d in old_docs]
            await db.execute(delete(Chunk).where(Chunk.doc_id.in_(old_ids)))
            await db.execute(delete(KnowledgeDoc).where(KnowledgeDoc.id.in_(old_ids)))
            await db.flush()
            print(f"已删除旧包文档 {len(old_docs)} 份及其切片")

        created_docs = 0
        created_chunks = 0
        missing_kp = 0
        for key, items in groups.items():
            first = items[0]
            kp_code = str(first.get("kp_code") or "").strip()
            kp_id = kp_by_code.get(kp_code)
            if kp_code and kp_id is None:
                missing_kp += 1
            doc = KnowledgeDoc(
                title=_doc_title(first),
                source_type="textbook",
                file_uri=str(package / "books" / str(first.get("book_id") or "")),
                status="ready",
                meta_={
                    "package_tag": PACKAGE_TAG,
                    "package_key": hashlib.sha256(key.encode("utf-8")).hexdigest()[:24],
                    "scope": "student",
                    "shared": True,
                    "scope_note": SCOPE,
                    "source_kind": "textbook",
                    "book_id": first.get("book_id"),
                    "book_name": first.get("book_name"),
                    "volume": first.get("volume"),
                    "section": first.get("section"),
                    "section_display": first.get("section_display"),
                    "kp_code": kp_code or None,
                    "kp_name": first.get("kp_name"),
                    "publisher": first.get("publisher"),
                    "edition": first.get("edition"),
                },
            )
            db.add(doc)
            await db.flush()
            created_docs += 1
            for r in items:
                chunk = Chunk(
                    doc_id=doc.id,
                    content=str(r.get("content") or ""),
                    embedding=r.get("embedding_1024"),
                    kp_ids=[kp_id] if kp_id else [],
                    chunk_index=int(r.get("chunk_index") or 0),
                    meta_={
                        "package_tag": PACKAGE_TAG,
                        "slice_id": r.get("slice_id"),
                        "chunk_id": r.get("chunk_id"),
                        "source_chunk_id": r.get("source_chunk_id"),
                        "book_id": r.get("book_id"),
                        "book_name": r.get("book_name"),
                        "volume": r.get("volume"),
                        "section": r.get("section"),
                        "section_display": r.get("section_display"),
                        "subsection": r.get("subsection"),
                        "kp_code": kp_code or None,
                        "kp_name": r.get("kp_name"),
                        "source_kind": "textbook",
                        "content_sha256": r.get("content_sha256"),
                        "image_refs": r.get("image_refs") or [],
                        "source_path": f"books/{r.get('book_id')}/chunks.jsonl",
                    },
                )
                db.add(chunk)
                created_chunks += 1
            if created_docs % 25 == 0:
                await db.flush()
                print(f"  ... docs={created_docs} chunks={created_chunks}")
        await db.commit()
        print(
            f"完成：docs={created_docs} chunks={created_chunks} "
            f"kp_missing={missing_kp} skipped={len(skipped)}"
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=str(DEFAULT_PACKAGE))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    # 允许调用方在 import app.* 之前注入 DATABASE_URL
    if os.environ.get("DATABASE_URL"):
        print("DATABASE_URL set")
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
