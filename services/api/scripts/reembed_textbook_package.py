"""用当前线上 Embedding provider 重嵌教材切片（1024 维）

背景：教材包内的 `embedding_1024` 由 bge-m3 生成，而运行中的学生端 RAG 查询
使用 settings 配置的 aliyun text-embedding-v3（同为 1024 维但向量空间不同），
直接混用会让相似度落在拒答闸门以下（实测 0.10~0.16）。本脚本只重算教材包
chunks 的向量，不动内容/出处；其它语料零影响。

用法：
    cd services/api
    DATABASE_URL='postgresql+asyncpg://.../math_arena_t03' \
      PYTHONIOENCODING=utf-8 ./.venv/Scripts/python.exe -m scripts.reembed_textbook_package
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PACKAGE_TAG = "pep2019-slices-v1"
BATCH = 16
MAX_CHARS = 1000


async def _run(args) -> None:
    from app.models.chunk import Chunk
    from app.models.database import async_session_factory
    from app.providers.embedding import EmbeddingProvider

    provider = EmbeddingProvider()
    async with async_session_factory() as db:
        rows = (
            (
                await db.execute(
                    select(Chunk).where(Chunk.meta_["package_tag"].astext == PACKAGE_TAG)
                )
            )
            .scalars()
            .all()
        )
        print(f"package chunks={len(rows)} batch={BATCH}")
        done = 0
        for i in range(0, len(rows), BATCH):
            batch = rows[i : i + BATCH]
            texts = [str(c.content or "")[:MAX_CHARS] for c in batch]
            vectors = await provider.embed(texts)
            if len(vectors) != len(batch):
                raise SystemExit(f"embedding count mismatch {len(vectors)} != {len(batch)}")
            for chunk, vec in zip(batch, vectors, strict=True):
                if not isinstance(vec, list) or len(vec) != 1024:
                    raise SystemExit("embedding dim != 1024")
                chunk.embedding = vec
            await db.commit()
            done += len(batch)
            print(f"  reembedded {done}/{len(rows)}")
        print("done")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=BATCH)
    args = ap.parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
