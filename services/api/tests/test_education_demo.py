"""教育研究演示快照回退测试（Task 5b）

覆盖：
- flag 关闭时永远返回真实空态，不注入演示数据；
- flag 开启且真实聚合 insufficient 时返回冻结 fixture，并标记 `source="demo_fixture"`；
- fixture 的样本量、知识点、错因、前置缺口、12 周趋势与产品原型一致；
- demo payload 不含任何学生标识 / 自由文本（无 PII）；
- 每次调用返回深拷贝，调用方修改不会污染后续 payload 或模块级冻结值；
- 真实数据充足时即使 flag 开启也绝不回退 fixture。

使用真实 PostgreSQL 测试库（tests/conftest.py）；时间窗固定在 2099 年，隔离其它
测试用 now() 写入的数据。

运行：cd services/api && .venv/Scripts/python.exe -m pytest tests/test_education_demo.py -q
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
import pytest_asyncio

from app.config import settings
from app.models.coursework import MasteryRecord
from app.models.database import async_session_factory
from app.models.knowledge_point import KnowledgePoint
from app.models.user import User
from app.services.education_analytics import VARIABLE_DICTIONARY, build_snapshot
from app.services.education_demo import (
    DEMO_AGGREGATES,
    DEMO_RECORD_COUNT,
    DEMO_SAMPLE_SIZE,
    demo_snapshot_payload,
)

WINDOW_START = datetime(2099, 1, 1, tzinfo=UTC)
WINDOW_END = datetime(2099, 2, 1, tzinfo=UTC)
ACTIVITY_AT = datetime(2099, 1, 15, 12, 0, tzinfo=UTC)

DEMO_LABELS = [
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

DEMO_VARIABLE_NAMES = [
    "subject_id",
    "grade",
    "kp_code",
    "error_type",
    "mastery",
    "occurred_at",
]

EMPTY_AGGREGATES = {
    "kps": [],
    "errors": [],
    "gaps": [],
    "trend": {"labels": [], "series": []},
}


@pytest_asyncio.fixture
async def db():
    """真实测试库会话；不 commit，用例结束 rollback 清理全部种子。"""
    async with async_session_factory() as session:
        yield session
        await session.rollback()


async def _seed_sufficient_real_data(db, count: int = 30) -> None:
    """造出满足全局与单知识点样本阈值的真实数据（足以让 insufficient=False）。"""
    kp = KnowledgePoint(code=f"TSTDEMO{uuid.uuid4().hex[:8].upper()}", name="真实知识点")
    db.add(kp)
    await db.flush()

    users: list[uuid.UUID] = []
    for _ in range(count):
        uid = uuid.uuid4()
        users.append(uid)
        db.add(User(id=uid, phone=f"199{uid.int % 10**8:08d}", nickname=""))
    await db.flush()

    for uid in users:
        db.add(
            MasteryRecord(
                user_id=uid,
                kp_id=kp.id,
                mastery=0.5,
                practice_count=1,
                last_practiced_at=ACTIVITY_AT,
            )
        )
    await db.flush()


async def _seed_two_suppressed_kps(db, *, users_per_kp: int = 15) -> None:
    """30 名学生分属两个各 15 人的知识点：全局样本够，但每条聚合都被抑制。"""
    kps: list[KnowledgePoint] = []
    for idx in range(2):
        kp = KnowledgePoint(
            code=f"TSTDEMOSPLIT{idx}{uuid.uuid4().hex[:6].upper()}",
            name=f"小样本知识点{idx}",
        )
        db.add(kp)
        kps.append(kp)
    await db.flush()

    users: list[uuid.UUID] = []
    for _ in range(users_per_kp * 2):
        uid = uuid.uuid4()
        users.append(uid)
        db.add(User(id=uid, phone=f"199{uid.int % 10**8:08d}", nickname=""))
    await db.flush()

    for idx, uid in enumerate(users):
        db.add(
            MasteryRecord(
                user_id=uid,
                kp_id=kps[idx % 2].id,
                mastery=0.5,
                practice_count=1,
                last_practiced_at=ACTIVITY_AT,
            )
        )
    await db.flush()


async def test_demo_flag_off_keeps_empty(db, monkeypatch):
    monkeypatch.setattr(settings, "education_research_demo_data", False)

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert payload.insufficient is True
    assert payload.source == "student_learning"
    assert payload.aggregates["kps"] == []
    assert payload.sample_size == 0


async def test_all_aggregates_suppressed_falls_back_only_when_flag_on(db, monkeypatch):
    """30 名学生但分属两个 15 人知识点：全局样本够，四类聚合全空。

    这是 ``sample_size >= min_sample`` 之后的最终 ``insufficient=True`` 分支，
    必须与其它空态一样受 flag 门控。
    """
    await _seed_two_suppressed_kps(db)

    monkeypatch.setattr(settings, "education_research_demo_data", False)
    real = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert real.insufficient is True
    assert real.source == "student_learning"
    assert real.sample_size == 30
    assert real.aggregates == EMPTY_AGGREGATES

    monkeypatch.setattr(settings, "education_research_demo_data", True)
    demo = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert demo.insufficient is False
    assert demo.source == "demo_fixture"
    assert demo.sample_size == DEMO_SAMPLE_SIZE


async def test_demo_variables_match_real_dictionary(db, monkeypatch):
    """demo 与真实 payload 必须继承同一份变量字典（Task 5 的 6 项）。"""
    monkeypatch.setattr(settings, "education_research_demo_data", False)
    real = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    demo = demo_snapshot_payload()

    assert demo.variables == real.variables
    assert demo.variables == VARIABLE_DICTIONARY
    assert demo.variables is not real.variables


async def test_demo_flag_on_returns_marked_fixture(db, monkeypatch):
    monkeypatch.setattr(settings, "education_research_demo_data", True)

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert payload.insufficient is False
    assert payload.source == "demo_fixture"
    assert payload.sample_size == DEMO_SAMPLE_SIZE == 1284
    assert payload.record_count == DEMO_RECORD_COUNT == 18642
    assert payload.kps_count == 6
    assert payload.suppressed == []

    expected_kps = [
        ("MATH-PEP-BIXI2-03", "解析几何", 0.38, 1268),
        ("MATH-PEP-BIXI2-05", "导数及其应用", 0.41, 1215),
        ("MATH-PEP-BIXI1-5.5", "三角恒等变换", 0.47, 1187),
        ("MATH-PEP-BIXI1-05", "三角函数", 0.54, 1241),
        ("MATH-PEP-BIXI1-4.3", "对数函数", 0.61, 1164),
        ("MATH-PEP-BIXI2-01", "平面向量", 0.63, 1098),
    ]
    assert [
        (item["code"], item["name"], item["mastery"], item["n"])
        for item in payload.aggregates["kps"]
    ] == expected_kps

    assert payload.aggregates["errors"] == [
        {"type": "concept", "count": 1457},
        {"type": "formula", "count": 943},
        {"type": "calculation", "count": 814},
        {"type": "logic", "count": 643},
        {"type": "reading", "count": 429},
    ]

    assert payload.aggregates["gaps"] == [
        {"from": "辅助角公式", "to": "三角恒等变换", "gap": 0.31, "count": 412},
        {"from": "函数定义域", "to": "对数函数", "gap": 0.26, "count": 356},
        {"from": "导数几何意义", "to": "导数及其应用", "gap": 0.23, "count": 298},
        {"from": "联立方程", "to": "解析几何", "gap": 0.19, "count": 241},
    ]

    trend = payload.aggregates["trend"]
    assert trend["labels"] == DEMO_LABELS
    series_by_name = {item["name"]: item for item in trend["series"]}
    assert list(series_by_name) == ["三角函数", "导数", "解析几何"]
    assert series_by_name["三角函数"]["values"] == [
        0.62, 0.60, 0.58, 0.55, 0.52, 0.50, 0.48, 0.47, 0.49, 0.52, 0.54, 0.54,
    ]
    assert series_by_name["导数"]["values"] == [
        0.35, 0.36, 0.38, 0.37, 0.39, 0.40, 0.38, 0.37, 0.39, 0.40, 0.41, 0.41,
    ]
    assert series_by_name["解析几何"]["values"] == [
        0.42, 0.41, 0.40, 0.39, 0.38, 0.36, 0.35, 0.37, 0.38, 0.37, 0.38, 0.38,
    ]
    for item in trend["series"]:
        assert item["labels"] == DEMO_LABELS

    assert [item["name"] for item in payload.variables] == DEMO_VARIABLE_NAMES


async def test_demo_payload_has_no_pii(db, monkeypatch):
    monkeypatch.setattr(settings, "education_research_demo_data", True)

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    blob = json.dumps(payload.aggregates, ensure_ascii=False)
    for forbidden in ("phone", "user_id", "question_text", "answer_text", "note", "张三"):
        assert forbidden not in blob

    variable_blob = json.dumps(payload.variables, ensure_ascii=False)
    for forbidden in ("phone", "user_id", "question_text", "answer_text", "note"):
        assert forbidden not in variable_blob


async def test_demo_fixture_is_deep_copied_per_call():
    first = demo_snapshot_payload()
    second = demo_snapshot_payload()

    assert first.aggregates is not second.aggregates
    assert first.variables is not second.variables

    first.aggregates["kps"][0]["mastery"] = 0.99
    first.aggregates["trend"]["labels"].append("2099-01-01")
    first.variables.append({"name": "leak"})

    assert second.aggregates["kps"][0]["mastery"] == 0.38
    assert len(second.aggregates["trend"]["labels"]) == 12
    assert [item["name"] for item in second.variables] == DEMO_VARIABLE_NAMES
    # 模块级冻结值同样不能被污染
    assert DEMO_AGGREGATES["kps"][0]["mastery"] == 0.38
    assert len(DEMO_AGGREGATES["trend"]["labels"]) == 12


async def test_real_data_sufficient_ignores_demo_flag(db, monkeypatch):
    await _seed_sufficient_real_data(db)
    monkeypatch.setattr(settings, "education_research_demo_data", True)

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert payload.insufficient is False
    assert payload.source == "student_learning"
    assert payload.sample_size == 30
    assert payload.aggregates["kps"][0]["name"] == "真实知识点"


def test_demo_source_and_shape_constants():
    """fixture 自身必须始终标记为 demo，且 trend 为 12 周 / 3 条曲线。"""
    payload = demo_snapshot_payload()
    assert payload.source == "demo_fixture"
    assert payload.insufficient is False
    assert len(payload.aggregates["trend"]["labels"]) == 12
    assert len(payload.aggregates["trend"]["series"]) == 3
    assert len(payload.aggregates["kps"]) == 6
    assert len(payload.aggregates["errors"]) == 5
    assert len(payload.aggregates["gaps"]) == 4


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
