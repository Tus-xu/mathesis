"""题库知识点回填：让练题中心的高考真题真正进入 kp_codes 检索。

背景：GAOKAO-Bench / Updates / MM 导入时按纪律留空 kp_codes（kp_source=pending）。
`/student/practice/kp-catalog` 与 `question_supply` 都按 kp_codes 数组检索，空数组
导致 901 道 student 真题在练题中心“隐身”，special 模式只能走 AI 生成。

本脚本是**确定性关键词回填**，不调用 LLM：
- 从 knowledge_points 的章节名建“主题词 → KP code”索引；
- 题干命中具体主题词（双曲线/导数/概率…）→ 取对应 KPs；
- 没有具体词时用宽泛主题（函数/几何/方程…）兜底；
- 只填空 kp_codes，不覆盖已有标注；`kp_source=keyword_backfill_v1`，可审计、可重跑。

运行：cd services/api && .venv/Scripts/python.exe scripts/backfill_question_bank_kp.py [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter

sys.path.insert(0, ".")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import select  # noqa: E402

from app.models.database import async_session_factory  # noqa: E402
from app.models.knowledge_point import KnowledgePoint  # noqa: E402
from app.models.question_bank import QuestionBank  # noqa: E402

# 具体主题优先；宽泛主题只在没有具体命中时兜底。
SPECIFIC_TERMS = (
    "双曲线",
    "椭圆",
    "抛物线",
    "离心率",
    "导数",
    "等差数列",
    "等比数列",
    "数列",
    "三角函数",
    "正弦定理",
    "余弦定理",
    "平面向量",
    "空间向量",
    "复数",
    "集合",
    "对数",
    "指数函数",
    "幂函数",
    "零点",
    "极值",
    "单调",
    "二项式",
    "条件概率",
    "全概率",
    "概率",
    "独立性检验",
    "回归",
    "统计",
    "不等式",
)
BROAD_TERM_PATTERNS = {
    "函数": ("函数的概念", "函数的基本性质", "函数的应用", "函数模型"),
    "三角": ("三角函数", "三角恒等变换"),
    "圆": ("圆的标准方程", "圆的一般方程", "直线与圆", "圆与圆"),
    "空间": ("空间向量", "空间点、直线、平面", "空间直线、平面的"),
}
BROAD_TERMS = tuple(BROAD_TERM_PATTERNS)
_EXCLUDE_NAME_PARTS = (
    "练习",
    "习题",
    "复习",
    "小结",
    "探究",
    "归纳",
    "问题",
    "为什么",
    "阅读",
    "思考",
)
MAX_CODES_PER_QUESTION = 5
MAX_KPS_PER_TERM = 3


def _term_index(kps: list[KnowledgePoint]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for term in SPECIFIC_TERMS:
        hits = [
            kp
            for kp in kps
            if term in (kp.name or "")
            and not any(part in (kp.name or "") for part in _EXCLUDE_NAME_PARTS)
        ]
        hits.sort(key=lambda kp: (len(kp.name or ""), kp.code))
        codes = [kp.code for kp in hits[:MAX_KPS_PER_TERM]]
        if codes:
            index[term] = codes
    # 宽泛词只映射到明确的教学章节，避免“圆”命中“圆台”、“函数”命中“幂函数”。
    for term, patterns in BROAD_TERM_PATTERNS.items():
        hits = [
            kp
            for kp in kps
            if any(pattern in (kp.name or "") for pattern in patterns)
            and not any(part in (kp.name or "") for part in _EXCLUDE_NAME_PARTS)
        ]
        hits.sort(key=lambda kp: (len(kp.name or ""), kp.code))
        codes = [kp.code for kp in hits[:MAX_KPS_PER_TERM]]
        if codes:
            index[term] = codes
    return index


def _codes_for_stem(stem: str, index: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    text = stem or ""
    specific = [term for term in SPECIFIC_TERMS if term in text and term in index]
    terms = specific or [term for term in BROAD_TERMS if term in text and term in index]
    codes: list[str] = []
    for term in terms:
        for code in index[term]:
            if code not in codes:
                codes.append(code)
            if len(codes) >= MAX_CODES_PER_QUESTION:
                return codes, terms
    return codes, terms


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reset-keyword-backfill", action="store_true")
    args = ap.parse_args()

    async with async_session_factory() as db:
        kps = list(
            (
                await db.execute(
                    select(KnowledgePoint).where(
                        KnowledgePoint.code.like("MATH-PEP-%"),
                        KnowledgePoint.parent_id.is_not(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        index = _term_index(kps)
        if args.reset_keyword_backfill and not args.dry_run:
            await db.execute(
                QuestionBank.__table__.update()
                .where(QuestionBank.kp_source == "keyword_backfill_v1")
                .values(
                    kp_codes=[],
                    kp_source="pending",
                    kp_confidence=None,
                    kp_granular=None,
                    kp_status=None,
                )
            )
            await db.commit()
        rows = list(
            (
                await db.execute(
                    select(QuestionBank)
                    .where(
                        QuestionBank.scope == "student",
                        QuestionBank.deleted_at.is_(None),
                    )
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        filled = 0
        already = 0
        no_match = 0
        term_counts: Counter[str] = Counter()
        for row in rows:
            if row.kp_codes:
                already += 1
                continue
            codes, terms = _codes_for_stem(row.stem, index)
            if not codes:
                no_match += 1
                continue
            filled += 1
            term_counts.update(terms)
            if args.dry_run:
                continue
            row.kp_codes = codes
            row.kp_source = "keyword_backfill_v1"
            row.kp_confidence = "mid"
            row.kp_granular = "section"
            row.kp_status = "ok"
            meta = dict(row.annotate_meta or {})
            meta["kp_backfill"] = {"method": "keyword_v1", "terms": terms}
            row.annotate_meta = meta
        if not args.dry_run:
            await db.commit()
        print(
            f"total={len(rows)} already={already} filled={filled} no_match={no_match} "
            f"dry_run={args.dry_run}"
        )
        print("top_terms", term_counts.most_common(15))
        print("index_terms", {k: len(v) for k, v in list(index.items())[:12]})


if __name__ == "__main__":
    asyncio.run(main())
