"""R1 本地题库匹配：为引导式解题找一份可信的官方答案/解析底稿。

只查本地 `question_bank`（scope=student），不联网、不调用模型。命中后：
- `analysis` 作为 solver 的「题库标准解析」底稿注入（复用现有 draft 通道）；
- `answer` 随 draft 带进 plan，标记 `reference_status=matched`；
- 未命中返回 None，完全走现有模型求解（不增加任何额外调用）。

匹配用 pg_trgm 的 `word_similarity`，阈值偏高（0.55）：宁可漏匹配，
也不要把另一道题的答案当成这道题的参考答案。
"""

from __future__ import annotations

import re
from typing import Any

import structlog
from sqlalchemy import text

logger = structlog.get_logger(__name__)

MATCH_THRESHOLD = 0.55
MAX_CANDIDATES = 3


def normalize_problem(text: str) -> str:
    """题干归一化：去 `$`、空白与常见指令词，保留数字/字母/中文/符号。"""
    s = str(text or "")
    s = re.sub(r"\$+", "", s)
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"^(请|帮我|求解|解答|做一下|解一下)", "", s)
    return s[:2000]


async def lookup_question_bank(db: Any, problem_text: str) -> dict | None:
    """返回 ``{answer, analysis, source, score, question_id}``；未命中/异常返回 None。"""
    if db is None:
        return None
    q = normalize_problem(problem_text)
    if len(q) < 8:
        return None
    sql = text("""
        SELECT id, answer, analysis, source, year,
               word_similarity(:q, stem) AS sim
        FROM question_bank
        WHERE scope = 'student'
          AND deleted_at IS NULL
          AND answer IS NOT NULL
          AND answer <> ''
        ORDER BY sim DESC
        LIMIT :limit
        """)
    try:
        rows = (await db.execute(sql, {"q": q, "limit": MAX_CANDIDATES})).mappings().all()
    except Exception as exc:  # noqa: BLE001 - 匹配失败不得阻断解题
        logger.info("socratic.kb_match_failed", error=str(exc)[:160])
        return None
    if not rows:
        return None
    top = rows[0]
    score = float(top.get("sim") or 0.0)
    if score < MATCH_THRESHOLD:
        return None
    result = {
        "question_id": str(top.get("id")),
        "answer": str(top.get("answer") or "").strip(),
        "analysis": str(top.get("analysis") or "").strip(),
        "source": str(top.get("source") or "题库"),
        "year": top.get("year"),
        "score": round(score, 4),
    }
    logger.info(
        "socratic.kb_match_hit",
        question_id=result["question_id"],
        score=result["score"],
        has_analysis=bool(result["analysis"]),
    )
    return result


__all__ = ["MATCH_THRESHOLD", "lookup_question_bank", "normalize_problem"]
