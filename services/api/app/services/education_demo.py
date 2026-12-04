"""教育研究演示快照 fixture（Task 5b，dev/demo only）

本模块只保存一份**冻结**的演示聚合值，不访问数据库、不调用 LLM、不写路由。
它只在同时满足以下两个条件时被 ``education_analytics.build_snapshot`` 使用：

1. 真实学情聚合结果 ``insufficient=True``（真实数据不足以形成研究快照）；
2. 配置 ``settings.education_research_demo_data`` 为真（默认 False，生产必须保持关闭）。

``source`` 始终为 ``"demo_fixture"``，前端/下游据此明确标注“演示数据”，
绝不把 fixture 伪装成真实学生学情。数据与已批准的产品原型
``docs/research-workspace/prototypes/education-research-v1.html`` 对齐，
且不含任何学生标识、手机号、昵称或自由文本。

注意：与真实 payload 用 ``kp_code`` 表示 ``gaps.from`` / ``gaps.to`` 不同，
演示 fixture 的 ``gaps.from`` / ``gaps.to`` 是**展示用中文名称**（如
“辅助角公式” → “三角恒等变换”），不是 ``knowledge_points.code``。下游在
``source="demo_fixture"`` 时不得把它们当作可回查的知识点编码。
"""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.education_analytics import EducationSnapshotPayload

SOURCE_DEMO_FIXTURE = "demo_fixture"

DEMO_SAMPLE_SIZE = 1284
DEMO_RECORD_COUNT = 18642

_DEMO_LABELS: list[str] = [
    "2026-09-08",
    "2026-09-15",
    "2026-09-22",
    "2026-09-29",
    "2026-10-06",
    "2026-10-13",
    "2026-10-20",
    "2026-10-27",
    "2026-11-03",
    "2026-11-10",
    "2026-11-17",
    "2026-11-24",
]

#: 与 Task 5 ``EducationSnapshotPayload.aggregates`` 同形的冻结演示聚合。
#: ``gaps.from`` / ``gaps.to`` 为展示名称而非知识点编码（见模块 docstring）。
#: 调用方只能通过 :func:`demo_snapshot_payload` 取得深拷贝，禁止直接修改本常量。
DEMO_AGGREGATES: dict = {
    "kps": [
        {"code": "MATH-PEP-BIXI2-03", "name": "解析几何", "mastery": 0.38, "n": 1268},
        {
            "code": "MATH-PEP-BIXI2-05",
            "name": "导数及其应用",
            "mastery": 0.41,
            "n": 1215,
        },
        {
            "code": "MATH-PEP-BIXI1-5.5",
            "name": "三角恒等变换",
            "mastery": 0.47,
            "n": 1187,
        },
        {"code": "MATH-PEP-BIXI1-05", "name": "三角函数", "mastery": 0.54, "n": 1241},
        {"code": "MATH-PEP-BIXI1-4.3", "name": "对数函数", "mastery": 0.61, "n": 1164},
        {"code": "MATH-PEP-BIXI2-01", "name": "平面向量", "mastery": 0.63, "n": 1098},
    ],
    "errors": [
        {"type": "concept", "count": 1457},
        {"type": "formula", "count": 943},
        {"type": "calculation", "count": 814},
        {"type": "logic", "count": 643},
        {"type": "reading", "count": 429},
    ],
    "gaps": [
        {"from": "辅助角公式", "to": "三角恒等变换", "gap": 0.31, "count": 412},
        {"from": "函数定义域", "to": "对数函数", "gap": 0.26, "count": 356},
        {"from": "导数几何意义", "to": "导数及其应用", "gap": 0.23, "count": 298},
        {"from": "联立方程", "to": "解析几何", "gap": 0.19, "count": 241},
    ],
    "trend": {
        "labels": list(_DEMO_LABELS),
        "series": [
            {
                "name": "三角函数",
                "values": [0.62, 0.60, 0.58, 0.55, 0.52, 0.50, 0.48, 0.47, 0.49, 0.52, 0.54, 0.54],
                "labels": list(_DEMO_LABELS),
            },
            {
                "name": "导数",
                "values": [0.35, 0.36, 0.38, 0.37, 0.39, 0.40, 0.38, 0.37, 0.39, 0.40, 0.41, 0.41],
                "labels": list(_DEMO_LABELS),
            },
            {
                "name": "解析几何",
                "values": [0.42, 0.41, 0.40, 0.39, 0.38, 0.36, 0.35, 0.37, 0.38, 0.37, 0.38, 0.38],
                "labels": list(_DEMO_LABELS),
            },
        ],
    },
}


def demo_snapshot_payload() -> EducationSnapshotPayload:
    """返回一份全新的演示快照载荷（每次深拷贝，调用方互不影响）。

    延迟导入 payload 类型，避免 ``education_analytics`` ↔ ``education_demo``
    的模块级循环依赖。
    """
    from app.services.education_analytics import (
        VARIABLE_DICTIONARY,
        EducationSnapshotPayload,
    )

    aggregates = deepcopy(DEMO_AGGREGATES)
    return EducationSnapshotPayload(
        sample_size=DEMO_SAMPLE_SIZE,
        record_count=DEMO_RECORD_COUNT,
        kps_count=len(DEMO_AGGREGATES["kps"]),
        variables=deepcopy(VARIABLE_DICTIONARY),
        aggregates=aggregates,
        insufficient=False,
        suppressed=[],
        source=SOURCE_DEMO_FIXTURE,
    )
