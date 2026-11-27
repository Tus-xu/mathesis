"""离线链接课程概念层：topic ↔ legacy KP ↔ 教材 chunks（kb-problem-linking Task 3）。

顺序执行：
1. `link_topics_to_kps`：课标 topic → 旧 section knowledge_points；
2. `link_chunks_to_topics`：教材 chunks → topic（册+章 → legacy kp_code → embedding）；
3. `coverage_report`：只统计 approved 链接的覆盖率。

默认只使用已入库的 topic / chunk embedding，不主动外呼 embedding API；只有显式
`--embed` 时才为缺失向量的 chunk 调用 EmbeddingProvider。

用法（在 services/api 下）：
    .venv/Scripts/python.exe scripts/link_curriculum_chunks.py --report coverage.json

    # 只算链接，不做任何 embedding 兜底
    .venv/Scripts/python.exe scripts/link_curriculum_chunks.py \
        --report coverage.json --no-embed
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.curriculum_topics import (
    coverage_report,
    link_chunks_to_topics,
    link_topics_to_kps,
)


async def _run(
    report_path: str,
    *,
    confidence_threshold: float,
    chunk_threshold: float,
    embed_fn=None,
) -> dict:
    from app.models.database import async_session_factory, init_db

    await init_db()
    async with async_session_factory() as db:
        topic_report = await link_topics_to_kps(
            db, confidence_threshold=confidence_threshold
        )
        chunk_report = await link_chunks_to_topics(
            db, embed_fn=embed_fn, threshold=chunk_threshold
        )
        await db.flush()
        coverage = await coverage_report(db)
        await db.commit()

    report = {
        "topics": topic_report,
        "chunks": chunk_report,
        "coverage": coverage,
    }
    path = Path(report_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Link curriculum topics to legacy KPs and textbook chunks"
    )
    parser.add_argument("--report", required=True, help="path to write coverage JSON")
    parser.add_argument(
        "--confidence-threshold",
        type=float,
        default=0.75,
        help="topic→KP threshold for approved (default: 0.75)",
    )
    parser.add_argument(
        "--chunk-threshold",
        type=float,
        default=0.72,
        help="chunk→topic embedding threshold for approved (default: 0.72)",
    )
    parser.add_argument(
        "--no-embed",
        action="store_true",
        help="never call the embedding provider; use stored vectors only",
    )
    parser.add_argument(
        "--embed",
        action="store_true",
        help="embed chunk content when its stored vector is missing",
    )
    args = parser.parse_args(argv)

    embed_fn = None
    if args.embed and not args.no_embed:
        from app.providers.embedding import EmbeddingProvider

        embed_fn = EmbeddingProvider().embed

    try:
        report = asyncio.run(
            _run(
                args.report,
                confidence_threshold=args.confidence_threshold,
                chunk_threshold=args.chunk_threshold,
                embed_fn=embed_fn,
            )
        )
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return 1

    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
