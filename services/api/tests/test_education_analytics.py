"""匿名教育研究快照服务测试（Task 5）

覆盖：
- 空库/样本不足 → insufficient，全空聚合，不生成占位数字；
- 真实种子数据的 kps/errors/gaps/trend 聚合；
- 小样本知识点按 min_sample 抑制；
- 前置缺口两侧均值都需达到 min_sample；
- 错因只接受五类白名单，且按去重学生数统计；
- 全局样本量不足时整体返回诚实空态；
- payload 不含任何学生标识或自由文本；
- grade 过滤只统计对应画像的学生。

使用真实 PostgreSQL 测试库（tests/conftest.py）。每个用例在独立事务内造数，
fixture 退出时 rollback，避免污染其它测试；时间窗固定在 2099 年，隔离其它
测试用 now() 写入的数据。

运行：cd services/api && .venv/Scripts/python.exe -m pytest tests/test_education_analytics.py -q
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime

import pytest
import pytest_asyncio

from app.models.coursework import ErrorRecord, MasteryRecord
from app.models.database import async_session_factory
from app.models.growth import KpPrerequisite
from app.models.knowledge_point import KnowledgePoint
from app.models.mastery_snapshot import MasterySnapshot
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.services.education_analytics import EducationSnapshotPayload, build_snapshot

WINDOW_START = datetime(2099, 1, 1, tzinfo=UTC)
WINDOW_END = datetime(2099, 2, 1, tzinfo=UTC)
ACTIVITY_AT = datetime(2099, 1, 15, 12, 0, tzinfo=UTC)
WEEK_1 = date(2099, 1, 5)  # Monday
WEEK_2 = date(2099, 1, 12)  # Monday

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


def _code(prefix: str = "TST") -> str:
    return f"{prefix}{uuid.uuid4().hex[:10].upper()}"


async def _seed_users(
    db,
    count: int,
    *,
    grade: str | None = None,
    phone_prefix: str = "199",
    nickname: str = "",
) -> list[uuid.UUID]:
    users: list[uuid.UUID] = []
    for _ in range(count):
        uid = uuid.uuid4()
        phone = f"{phone_prefix}{uid.int % 10**8:08d}"
        db.add(User(id=uid, phone=phone, nickname=nickname))
        users.append(uid)
    await db.flush()
    if grade is not None:
        for uid in users:
            db.add(StudentProfile(user_id=uid, grade=grade))
        await db.flush()
    return users


async def _seed_kp(db, code: str, name: str) -> KnowledgePoint:
    kp = KnowledgePoint(code=code, name=name)
    db.add(kp)
    await db.flush()
    return kp


async def _seed_mastery(
    db,
    users: list[uuid.UUID],
    kp: KnowledgePoint,
    mastery: float,
    *,
    at: datetime = ACTIVITY_AT,
) -> None:
    for uid in users:
        db.add(
            MasteryRecord(
                user_id=uid,
                kp_id=kp.id,
                mastery=mastery,
                practice_count=1,
                last_practiced_at=at,
            )
        )
    await db.flush()


async def _seed_snapshots(
    db,
    users: list[uuid.UUID],
    kp_code: str,
    *,
    day: date,
    mastery: float,
) -> None:
    for uid in users:
        db.add(
            MasterySnapshot(
                user_id=uid,
                kp_code=kp_code,
                date=day,
                mastery=mastery,
            )
        )
    await db.flush()


async def _seed_errors(
    db,
    users: list[uuid.UUID],
    *,
    kp_code: str,
    error_type: str,
    count: int,
    question_text: str = "待定题目",
    answer_text: str | None = None,
    note: str | None = None,
    at: datetime = ACTIVITY_AT,
) -> None:
    for idx in range(count):
        db.add(
            ErrorRecord(
                user_id=users[idx % len(users)],
                kp_code=kp_code,
                error_type=error_type,
                question_text=question_text,
                answer_text=answer_text,
                note=note,
                source_channel="manual_photo",
                created_at=at,
            )
        )
    await db.flush()


async def test_empty_database_is_insufficient(db):
    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert isinstance(payload, EducationSnapshotPayload)
    assert payload.insufficient is True
    assert payload.sample_size == 0
    assert payload.record_count == 0
    assert payload.kps_count == 0
    assert payload.suppressed == []
    assert payload.source == "student_learning"
    assert payload.aggregates == EMPTY_AGGREGATES
    assert payload.variables  # 数据字典仍然可用


async def test_normal_aggregate(db):
    target_code = _code("TSTT")
    prereq_code = _code("TSTP")
    draft_code = _code("TSTD")
    target = await _seed_kp(db, target_code, "测试目标知识点")
    prereq = await _seed_kp(db, prereq_code, "测试前置知识点")
    draft_kp = await _seed_kp(db, draft_code, "测试草稿前置点")

    users = await _seed_users(db, 32, grade="2099-G1")

    # target 无 mastery_records，只有两周快照：最新日期均值 0.10
    await _seed_snapshots(db, users, target.code, day=WEEK_1, mastery=0.05)
    await _seed_snapshots(db, users, target.code, day=WEEK_2, mastery=0.10)
    # prereq 只有 mastery_records：0.35（快照缺省时回退）
    await _seed_mastery(db, users, prereq, 0.35)
    # 35 条 concept 错题（>=30） + 3 条 formula 错题（<30 被抑制）
    await _seed_errors(db, users, kp_code=target.code, error_type="concept", count=35)
    await _seed_errors(db, users, kp_code=target.code, error_type="formula", count=3)

    # approved 前置边 + draft 边（draft 不得进入 gaps）
    db.add(
        KpPrerequisite(
            kp_code=target.code,
            prereq_code=prereq.code,
            source="seed",
            confidence=0.9,
            status="approved",
        )
    )
    db.add(
        KpPrerequisite(
            kp_code=target.code,
            prereq_code=draft_kp.code,
            source="llm",
            confidence=0.5,
            status="draft",
        )
    )
    await db.flush()

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert payload.insufficient is False
    assert payload.sample_size == 32
    # 32 mastery_records + 64 snapshots + 38 errors
    assert payload.record_count == 134
    assert payload.kps_count == 2

    kps = {k["code"]: k for k in payload.aggregates["kps"]}
    assert set(kps) == {target.code, prereq.code}
    assert kps[target.code]["n"] == 32
    assert kps[target.code]["mastery"] == pytest.approx(0.10)
    assert kps[target.code]["name"] == "测试目标知识点"
    assert kps[prereq.code]["n"] == 32
    assert kps[prereq.code]["mastery"] == pytest.approx(0.35)

    assert payload.aggregates["errors"] == [{"type": "concept", "count": 32}]
    assert "error:formula" in payload.suppressed

    gaps = payload.aggregates["gaps"]
    assert len(gaps) == 1
    assert gaps[0]["from"] == prereq.code
    assert gaps[0]["to"] == target.code
    assert gaps[0]["gap"] == pytest.approx(0.25)
    assert gaps[0]["count"] == 32

    trend = payload.aggregates["trend"]
    assert trend["labels"] == ["2099-01-05", "2099-01-12"]
    assert len(trend["series"]) == 1
    series = trend["series"][0]
    assert series["code"] == target.code
    assert series["name"] == "测试目标知识点"
    assert series["values"] == pytest.approx([0.05, 0.10])


async def test_small_kp_is_suppressed(db):
    kp_code = _code("TSTSMALL")
    kp = await _seed_kp(db, kp_code, "小样本知识点")
    users = await _seed_users(db, 29)
    await _seed_mastery(db, users, kp, 0.5)

    payload = await build_snapshot(
        db, window_start=WINDOW_START, window_end=WINDOW_END, min_sample=30
    )

    assert payload.insufficient is True
    assert payload.sample_size == 29
    assert payload.record_count == 29
    assert payload.kps_count == 0
    assert payload.aggregates == EMPTY_AGGREGATES
    assert payload.suppressed == [kp_code]


async def test_payload_has_no_pii(db):
    kp_code = _code("TSTPII")
    kp = await _seed_kp(db, kp_code, "隐私测试知识点")
    users = await _seed_users(db, 31, grade="2099-PII", phone_prefix="138", nickname="张三")
    await _seed_mastery(db, users, kp, 0.5)
    await _seed_errors(
        db,
        users,
        kp_code=kp.code,
        error_type="concept",
        count=31,
        question_text="13800000000 张三的私密题目",
        answer_text="张三的答案",
        note="phone=13800000000",
    )

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    blob = json.dumps(payload.aggregates, ensure_ascii=False)
    for forbidden in ("138", "phone", "user_id", "张三", "私密题目", "的答案"):
        assert forbidden not in blob

    variable_blob = json.dumps(payload.variables, ensure_ascii=False)
    for forbidden in ("user_id", "phone", "question_text", "answer_text", "note"):
        assert forbidden not in variable_blob


async def test_grade_filter(db):
    g1_code = _code("TSTG1")
    g2_code = _code("TSTG2")
    g1_kp = await _seed_kp(db, g1_code, "高一知识点")
    g2_kp = await _seed_kp(db, g2_code, "高二知识点")

    g1_users = await _seed_users(db, 31, grade="2099-G1")
    g2_users = await _seed_users(db, 31, grade="2099-G2")
    await _seed_mastery(db, g1_users, g1_kp, 0.4)
    await _seed_mastery(db, g2_users, g2_kp, 0.8)

    payload = await build_snapshot(
        db, window_start=WINDOW_START, window_end=WINDOW_END, grade="2099-G1"
    )

    assert payload.insufficient is False
    assert payload.sample_size == 31
    assert payload.kps_count == 1
    assert [k["code"] for k in payload.aggregates["kps"]] == [g1_code]
    assert payload.aggregates["kps"][0]["mastery"] == pytest.approx(0.4)


async def test_gap_requires_mastery_sample_on_both_sides(db):
    """35 个前置学生 + 35 个目标错题学生，但目标掌握度只有 1 人 → 不发缺口。"""
    target_code = _code("TSTGT")
    prereq_code = _code("TSTGP")
    target = await _seed_kp(db, target_code, "目标知识点")
    prereq = await _seed_kp(db, prereq_code, "前置知识点")

    users = await _seed_users(db, 35)
    await _seed_mastery(db, users, prereq, 0.3)
    await _seed_errors(db, users, kp_code=target.code, error_type="concept", count=35)
    # 目标知识点仅 1 名学生有掌握度：缺口均值分母不足
    await _seed_mastery(db, users[:1], target, 0.9)
    db.add(
        KpPrerequisite(
            kp_code=target.code,
            prereq_code=prereq.code,
            source="seed",
            confidence=0.9,
            status="approved",
        )
    )
    await db.flush()

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert payload.aggregates["gaps"] == []
    assert f"gap:{prereq_code}->{target_code}" in payload.suppressed
    # 错因与前置知识点本身仍满足阈值，证明抑制只来自缺口分母
    assert payload.aggregates["errors"] == [{"type": "concept", "count": 35}]
    assert prereq_code in [kp["code"] for kp in payload.aggregates["kps"]]


async def test_free_text_error_type_is_never_emitted(db):
    kp_code = _code("TSTFT")
    kp = await _seed_kp(db, kp_code, "自由文本测试点")
    users = await _seed_users(db, 31)
    await _seed_mastery(db, users, kp, 0.5)
    # 非白名单的 LLM 自由文本错因：不得进入 aggregates 或 suppressed
    await _seed_errors(
        db, users, kp_code=kp.code, error_type="概念不清（模型自由文本）", count=31
    )
    await _seed_errors(db, users, kp_code=kp.code, error_type="concept", count=31)

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    blob = json.dumps(payload.aggregates, ensure_ascii=False) + json.dumps(
        payload.suppressed, ensure_ascii=False
    )
    assert "模型自由文本" not in blob
    assert payload.aggregates["errors"] == [{"type": "concept", "count": 31}]


async def test_global_sample_below_threshold_is_insufficient(db):
    """1 名学生产生 30 条错题：全局学生数 < min_sample → 整体诚实空态。"""
    kp_code = _code("TSTONE")
    kp = await _seed_kp(db, kp_code, "单学生知识点")
    users = await _seed_users(db, 1)
    await _seed_errors(db, users, kp_code=kp.code, error_type="concept", count=30)

    payload = await build_snapshot(db, window_start=WINDOW_START, window_end=WINDOW_END)

    assert payload.insufficient is True
    assert payload.sample_size == 1
    assert payload.record_count == 30
    assert payload.kps_count == 0
    assert payload.aggregates == EMPTY_AGGREGATES

