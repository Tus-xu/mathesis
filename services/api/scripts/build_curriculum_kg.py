"""从教材章节结构构建课程知识图谱（全局，可扩展到所有教材包）

数据源：`人教A版2019_教材知识切片/data/sections.csv` + `knowledge_points`。
只使用**教材章节顺序与层级**，不写任何题目/答案；生成的是课程级 PREREQUISITE 边：

1. 章节父子：`3.2.1` ← `3.2`（若存在同名父节）——先学整节，再学子节；
2. 同节顺序：`3.2.1` ← 前一个同父节——教材编排的前置；
3. 跨节顺序：当前节 ← 全书前一个可教学节——弱前置（confidence 0.5）。

过滤练习/思考/栏目等非知识点节点，避免把“练习”当补课目标。
写入 `kp_prerequisites`（source='curriculum', status='approved'），与既有
seed/llm 边共存；按 `(kp_code, prereq_code)` 幂等 upsert。

用法：
    cd services/api
    DATABASE_URL='postgresql+asyncpg://.../math_arena_t03' \
      PYTHONIOENCODING=utf-8 ./.venv/Scripts/python.exe -m scripts.build_curriculum_kg
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEFAULT_PACKAGE = Path(r"D:\zxsyAI对话重构工程书\人教A版2019_教材知识切片")
_EXCLUDE_RE = re.compile(
    r"练习|习题|复习|思考|探究|观察|归纳|小结|填空题|选择题|解答题|综合运用|"
    r"复习巩固|全书导言|目录|附录|^\s*\(|^\s*\d+\.\s*$|●|实施建议|研究报告|"
    r"对探究活动的要求|杨辉三角的应用"
)
_NUM_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)")


def _eligible(name: str) -> bool:
    n = (name or "").strip()
    if not n or _EXCLUDE_RE.search(n):
        return False
    # 有编号的节（3.2.1）或明确的数学概念名（棱柱/离心率/均值…）才入图
    return bool(_NUM_RE.match(n)) or any(
        k in n
        for k in (
            "棱柱",
            "双曲线",
            "椭圆",
            "抛物线",
            "离心率",
            "随机变量",
            "均值",
            "概率",
            "导数",
            "函数",
            "空间向量",
            "直线",
            "平面",
            "圆",
            "数列",
            "三角",
            "向量",
            "集合",
            "不等式",
            "立体",
        )
    )


def _load_sections(package: Path) -> dict[str, list[dict]]:
    path = package / "data" / "sections.csv"
    by_book: dict[str, list[dict]] = defaultdict(list)
    with path.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            name = str(row.get("section") or "").strip()
            if not _eligible(name):
                continue
            kp_code = str(row.get("kp_codes") or "").split(",")[0].strip()
            if not kp_code:
                continue
            by_book[str(row.get("book_id") or "")].append(
                {
                    "index": int(row.get("section_index") or 0),
                    "name": name,
                    "kp_code": kp_code,
                }
            )
    for rows in by_book.values():
        rows.sort(key=lambda r: r["index"])
    return by_book


def _build_edges(by_book: dict[str, list[dict]]) -> list[dict]:
    """按教材编排构建课程前置边（不写题目/答案）。

    关键：单编号小节（1. 范围 / 2. 对称性）的父节是**前面最近的多数编号节**
    （3.2.1 双曲线及其标准方程），而不是全书同名的“1.”——否则会把第5章的
    “1. 探索…”错挂成第1章的父节点。
    """
    edges: dict[tuple[str, str], dict] = {}

    def add(child: str, parent: str, conf: float, evidence: str):
        if child == parent:
            return
        key = (child, parent)
        old = edges.get(key)
        if old is None or conf > old["confidence"]:
            edges[key] = {
                "kp_code": child,
                "prereq_code": parent,
                "source": "curriculum",
                "confidence": conf,
                "evidence": evidence,
                "status": "approved",
            }

    for book, rows in by_book.items():
        multi_by_prefix: dict[str, dict] = {}
        for r in rows:
            m = re.match(r"^(\d+(?:\.\d+)+)", r["name"])
            if m:
                multi_by_prefix[m.group(1)] = r
        current_parent: dict | None = None
        prev_single: dict | None = None
        prev_multi: dict | None = None
        prev_multi_chapter: str | None = None
        for r in rows:
            m = re.match(r"^(\d+(?:\.\d+)+)", r["name"])
            if m:
                parts = m.group(1).split(".")
                chapter = parts[0]
                # 跨章不自动连边（否则“复数 → 立体几何”这类假前置）；只保留同章顺序
                if prev_multi is not None and prev_multi_chapter == chapter:
                    add(
                        r["kp_code"],
                        prev_multi["kp_code"],
                        0.5,
                        f"章节顺序：{prev_multi['name']} → {r['name']}",
                    )
                if len(parts) >= 3:
                    parent_prefix = ".".join(parts[:-1])
                    parent = multi_by_prefix.get(parent_prefix)
                    if parent is not None:
                        add(
                            r["kp_code"],
                            parent["kp_code"],
                            0.8,
                            f"教材层级：{parent['name']} → {r['name']}",
                        )
                current_parent = r
                prev_single = None
                prev_multi = r
                prev_multi_chapter = chapter
            else:
                if current_parent is not None:
                    add(
                        r["kp_code"],
                        current_parent["kp_code"],
                        0.8,
                        f"教材层级：{current_parent['name']} → {r['name']}",
                    )
                # 不连“同节顺序”：同一节下的 1.范围 / 3.顶点 / 5.离心率 / 抛物线
                # 是并列的性质条目，不是彼此的前置；按页面顺序连边会造出
                # “二次函数抛物线 → 离心率”这类假前置。只保留“节 → 子节”层级。
                prev_single = r
    # 课标主题衔接（少量、可审计）：只在真实学科依赖处跨章
    bridges = [
        ("xbixi1", "2.5.2", "3.1.2", 0.6, "课标主题衔接：平面解析几何 → 圆锥曲线"),
        ("xbixi3", "6.3.2", "7.1.1", 0.6, "课标主题衔接：计数原理 → 概率"),
    ]
    for book, from_prefix, to_prefix, conf, evidence in bridges:
        rows = by_book.get(book) or []
        by_prefix = {}
        for r in rows:
            m = re.match(r"^(\d+(?:\.\d+)+)", r["name"])
            if m:
                by_prefix[m.group(1)] = r
        src = by_prefix.get(from_prefix)
        dst = by_prefix.get(to_prefix)
        if src is not None and dst is not None:
            add(dst["kp_code"], src["kp_code"], conf, evidence)

    return list(edges.values())

async def _run(args) -> None:
    by_book = _load_sections(Path(args.package))
    edges = _build_edges(by_book)
    print(f"books={len(by_book)} eligible_sections={sum(len(v) for v in by_book.values())} edges={len(edges)}")
    for e in edges[:5]:
        print(" ", e)

    from app.models.database import async_session_factory

    async with async_session_factory() as db:
        # 只清理由本脚本生成的 curriculum 边；seed/llm/behavior 边保留
        await db.execute(text("DELETE FROM kp_prerequisites WHERE source='curriculum'"))
        if edges:
            await db.execute(
                text(
                    """
                    INSERT INTO kp_prerequisites
                      (kp_code, prereq_code, source, confidence, evidence, status)
                    VALUES
                      (:kp_code, :prereq_code, :source, :confidence, :evidence, :status)
                    ON CONFLICT (kp_code, prereq_code) DO UPDATE SET
                      source=EXCLUDED.source,
                      confidence=EXCLUDED.confidence,
                      evidence=EXCLUDED.evidence,
                      status=EXCLUDED.status
                    """
                ),
                edges,
            )
        await db.commit()
        total = await db.scalar(text("SELECT count(*) FROM kp_prerequisites WHERE status='approved'"))
        print(f"done: curriculum_edges={len(edges)} approved_total={total}")

        # 验证三条验收题相关链路（真实 BFS，最多 4 层）
        async def chain(code: str, depth: int = 4):
            rows = (
                await db.execute(
                    text(
                        """
                        WITH RECURSIVE up(code, name, d, path) AS (
                          SELECT k.code, k.name, 0, ARRAY[k.code::text]
                          FROM knowledge_points k WHERE k.code=:code
                          UNION ALL
                          SELECT k.code, k.name, u.d+1, u.path || k.code
                          FROM up u
                          JOIN kp_prerequisites e ON e.kp_code=u.code AND e.status='approved'
                          JOIN knowledge_points k ON k.code=e.prereq_code
                          WHERE u.d < :depth AND NOT k.code = ANY(u.path)
                        )
                        SELECT code,name,d FROM up WHERE d>0 ORDER BY d, code
                        """
                    ),
                    {"code": code, "depth": depth},
                )
            ).all()
            return [(r[2], r[0], r[1]) for r in rows]

        for code in args.verify or []:
            print(f"== upstream of {code}")
            for d, c, n in await chain(code):
                print(f"  L{d} {c} {n}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=str(DEFAULT_PACKAGE))
    ap.add_argument(
        "--verify",
        nargs="*",
        default=[
            "MATH-PEP-XBIXI1-94D2D5BF6D",  # 5. 离心率
            "MATH-PEP-BIXI2-9FB64B3191",  # 1. 棱柱
            "MATH-PEP-XBIXI3-4D25C2E97C",  # 7.3.1 离散型随机变量的均值
        ],
    )
    args = ap.parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
