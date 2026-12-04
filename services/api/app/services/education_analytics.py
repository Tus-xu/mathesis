"""匿名教育研究快照聚合（Task 5，8000 侧）

只读学生学情表，按时间窗与可选年级聚合为不含任何学生标识/自由文本的研究快照：

- ``kps``：知识点最新掌握度均值（``mastery_snapshots`` 最新日期优先，
  无快照的知识点回退 ``mastery_records``）；
- ``errors``：错因类型计数；
- ``gaps``：仅 ``kp_prerequisites.status='approved'`` 的前置缺口；
- ``trend``：按周聚合的掌握度趋势（只含通过样本阈值筛选的知识点）。

隐私与诚实性红线：

1. payload 不读取、不返回 ``user_id`` / 手机号 / 昵称 / ``question_text`` /
   ``answer_text`` / ``note`` / 会话消息；
2. 所有聚合条目都按 ``min_sample`` 抑制，低于阈值的条目只进入 ``suppressed``，
   绝不生成占位数字；
3. 无可用聚合时 ``insufficient=True`` 且四类聚合全空；
4. 查询失败不捕获、不伪造数据，由上层路由转换为 503。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import DateTime, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.coursework import ErrorRecord, MasteryRecord
from app.models.growth import KpPrerequisite
from app.models.knowledge_point import KnowledgePoint
from app.models.mastery_snapshot import MasterySnapshot
from app.models.student_profile import StudentProfile

SOURCE_STUDENT_LEARNING = "student_learning"

#: `error_records.error_type` 不是数据库枚举，可能混入 LLM 自由文本；
#: 只允许这五类权威错因进入聚合与 suppressed。
ERROR_TYPES: tuple[str, ...] = (
    "concept",
    "formula",
    "calculation",
    "logic",
    "reading",
)

#: 数据字典：只描述聚合所用的变量，不含任何学生标识或自由文本。
VARIABLE_DICTIONARY: list[dict] = [
    {
        "name": "subject_id",
        "type": "string",
        "description": "匿名学生标识（假名化，不可回查）",
    },
    {"name": "grade", "type": "enum", "description": "学生年级画像"},
    {
        "name": "kp_code",
        "type": "string",
        "description": "知识点编码，关联 knowledge_points",
    },
    {
        "name": "error_type",
        "type": "enum",
        "description": "concept / formula / calculation / logic / reading",
    },
    {
        "name": "mastery",
        "type": "float",
        "description": "掌握度 0~1（快照最新值为准，缺快照时回退 mastery_records）",
    },
    {"name": "occurred_at", "type": "datetime", "description": "学习行为发生时间"},
]


@dataclass(frozen=True)
class EducationSnapshotPayload:
    """匿名研究快照载荷。

    ``aggregates`` 固定为 ``{"kps": [], "errors": [], "gaps": [],
    "trend": {"labels": [], "series": []}}`` 的形状。
    """

    sample_size: int
    record_count: int
    kps_count: int
    variables: list[dict]
    aggregates: dict
    insufficient: bool
    suppressed: list[str]
    source: str


def _empty_aggregates() -> dict:
    return {
        "kps": [],
        "errors": [],
        "gaps": [],
        "trend": {"labels": [], "series": []},
    }


def _empty_payload(*, source: str = SOURCE_STUDENT_LEARNING) -> EducationSnapshotPayload:
    return EducationSnapshotPayload(
        sample_size=0,
        record_count=0,
        kps_count=0,
        variables=list(VARIABLE_DICTIONARY),
        aggregates=_empty_aggregates(),
        insufficient=True,
        suppressed=[],
        source=source,
    )


def _as_utc(value: datetime) -> datetime:
    """把窗口边界统一为 UTC aware，避免 naive/aware 混用。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _round(value: float) -> float:
    return round(float(value), 4)


def _maybe_demo_fallback(
    payload: EducationSnapshotPayload,
) -> EducationSnapshotPayload:
    """仅在真实聚合不足且显式开启演示开关时回退冻结 fixture。

    默认关闭；真实数据充足时永不回退。回退结果 ``source="demo_fixture"``，
    下游可明确区分演示数据与真实学情。
    """
    if payload.insufficient and settings.education_research_demo_data:
        from app.services.education_demo import demo_snapshot_payload

        return demo_snapshot_payload()
    return payload


async def build_snapshot(
    db: AsyncSession,
    *,
    window_start: datetime,
    window_end: datetime,
    grade: str | None = None,
    min_sample: int = 30,
) -> EducationSnapshotPayload:
    """聚合指定时间窗内的匿名学情快照。

    ``window_start``/``window_end`` 为左闭右开时间窗；快照日期按自然日包含
    ``window_end`` 当天。``grade`` 通过 ``student_profiles.grade`` 过滤（无画像
    的学生不计入）。``min_sample`` 为每条聚合的最小样本量。
    """
    if min_sample < 1:
        raise ValueError("min_sample must be >= 1")

    start = _as_utc(window_start)
    end = _as_utc(window_end)
    if end <= start:
        return _maybe_demo_fallback(_empty_payload())

    # ---------- 年级过滤：先确定允许的学生集合 ----------
    grade_user_ids: list[uuid.UUID] | None = None
    if grade is not None:
        rows = (
            await db.execute(
                select(StudentProfile.user_id).where(StudentProfile.grade == grade)
            )
        ).all()
        grade_user_ids = [row[0] for row in rows]
        if not grade_user_ids:
            return _maybe_demo_fallback(_empty_payload())

    # ---------- mastery_records：当前掌握度（快照缺省回退） ----------
    mastery_at = func.coalesce(MasteryRecord.last_practiced_at, MasteryRecord.created_at)
    mastery_stmt = (
        select(
            MasteryRecord.user_id,
            KnowledgePoint.code,
            KnowledgePoint.name,
            MasteryRecord.mastery,
        )
        .join(KnowledgePoint, MasteryRecord.kp_id == KnowledgePoint.id)
        .where(mastery_at >= start, mastery_at < end)
    )
    if grade_user_ids is not None:
        mastery_stmt = mastery_stmt.where(MasteryRecord.user_id.in_(grade_user_ids))
    mastery_rows = (await db.execute(mastery_stmt)).all()

    # ---------- mastery_snapshots：每个 (user, kp) 取窗内最新一天 ----------
    ranked = (
        select(
            MasterySnapshot.user_id,
            MasterySnapshot.kp_code,
            MasterySnapshot.mastery,
            func.row_number()
            .over(
                partition_by=(MasterySnapshot.user_id, MasterySnapshot.kp_code),
                order_by=(MasterySnapshot.date.desc(), MasterySnapshot.created_at.desc()),
            )
            .label("rn"),
        )
        .where(
            MasterySnapshot.date >= start.date(),
            MasterySnapshot.date <= end.date(),
        )
    )
    if grade_user_ids is not None:
        ranked = ranked.where(MasterySnapshot.user_id.in_(grade_user_ids))
    ranked_subq = ranked.subquery()
    snapshot_stmt = (
        select(
            ranked_subq.c.user_id,
            ranked_subq.c.kp_code,
            ranked_subq.c.mastery,
            KnowledgePoint.name,
        )
        .join(KnowledgePoint, KnowledgePoint.code == ranked_subq.c.kp_code)
        .where(ranked_subq.c.rn == 1)
    )
    latest_snapshots = (await db.execute(snapshot_stmt)).all()

    snapshot_count_stmt = select(func.count()).select_from(MasterySnapshot).where(
        MasterySnapshot.date >= start.date(),
        MasterySnapshot.date <= end.date(),
    )
    if grade_user_ids is not None:
        snapshot_count_stmt = snapshot_count_stmt.where(
            MasterySnapshot.user_id.in_(grade_user_ids)
        )
    snapshot_total = int((await db.scalar(snapshot_count_stmt)) or 0)

    # ---------- error_records：只取白名单错因，不读自由文本 ----------
    error_stmt = select(
        ErrorRecord.user_id,
        ErrorRecord.kp_code,
        ErrorRecord.error_type,
    ).where(
        ErrorRecord.created_at >= start,
        ErrorRecord.created_at < end,
        ErrorRecord.deleted_at.is_(None),
        ErrorRecord.error_type.in_(ERROR_TYPES),
    )
    if grade_user_ids is not None:
        error_stmt = error_stmt.where(ErrorRecord.user_id.in_(grade_user_ids))
    error_rows = (await db.execute(error_stmt)).all()

    # ---------- 知识点掌握度（快照优先，整体按知识点回退；NULL mastery 跳过） ----------
    mastery_by_kp: dict[str, dict] = {}
    for user_id, code, name, mastery in mastery_rows:
        if mastery is None:
            continue
        entry = mastery_by_kp.setdefault(code, {"name": name, "users": {}})
        entry["users"][user_id] = float(mastery)

    snapshot_by_kp: dict[str, dict] = {}
    for user_id, code, mastery, name in latest_snapshots:
        if mastery is None:
            continue
        entry = snapshot_by_kp.setdefault(code, {"name": name, "users": {}})
        entry["users"][user_id] = float(mastery)

    kp_sources = {**mastery_by_kp, **snapshot_by_kp}

    suppressed: set[str] = set()
    kps: list[dict] = []
    for code in sorted(kp_sources):
        entry = kp_sources[code]
        values = list(entry["users"].values())
        n = len(values)
        if n < min_sample:
            suppressed.add(code)
            continue
        kps.append(
            {
                "code": code,
                "name": entry["name"],
                "mastery": _round(sum(values) / n),
                "n": n,
            }
        )

    # ---------- 错因分布（按去重学生数，不按事件数） ----------
    error_users_by_type: dict[str, set[uuid.UUID]] = {}
    for user_id, _kp_code, error_type in error_rows:
        error_users_by_type.setdefault(error_type, set()).add(user_id)
    errors: list[dict] = []
    for error_type in sorted(error_users_by_type):
        count = len(error_users_by_type[error_type])
        if count < min_sample:
            suppressed.add(f"error:{error_type}")
            continue
        errors.append({"type": error_type, "count": count})

    # ---------- 前置缺口（仅 approved 边） ----------
    users_by_kp: dict[str, dict[uuid.UUID, float]] = {}
    for (user_id, code), value in _user_mastery_pairs(mastery_rows, latest_snapshots):
        users_by_kp.setdefault(code, {})[user_id] = value

    error_users_by_kp: dict[str, set[uuid.UUID]] = {}
    for user_id, kp_code, _error_type in error_rows:
        if kp_code:
            error_users_by_kp.setdefault(kp_code, set()).add(user_id)

    gap_edges = (
        await db.execute(
            select(KpPrerequisite.kp_code, KpPrerequisite.prereq_code).where(
                KpPrerequisite.status == "approved"
            )
        )
    ).all()

    gaps: list[dict] = []
    for target_code, prereq_code in gap_edges:
        target_users = users_by_kp.get(target_code) or {}
        prereq_users = users_by_kp.get(prereq_code) or {}
        target_error_users = error_users_by_kp.get(target_code) or set()
        if not target_users and not prereq_users and not target_error_users:
            # 该 approved 边在窗口内没有任何可聚合数据：不是被抑制的条目，直接跳过。
            continue
        count = sum(
            1
            for user_id in target_error_users
            if user_id in prereq_users and prereq_users[user_id] < 0.4
        )
        if not target_users or not prereq_users or count < min_sample:
            suppressed.add(f"gap:{prereq_code}->{target_code}")
            continue
        # 两侧均值都必须达到最小样本量，避免用极少学生的均值计算缺口。
        if len(target_users) < min_sample or len(prereq_users) < min_sample:
            suppressed.add(f"gap:{prereq_code}->{target_code}")
            continue
        target_avg = sum(target_users.values()) / len(target_users)
        prereq_avg = sum(prereq_users.values()) / len(prereq_users)
        gaps.append(
            {
                "from": prereq_code,
                "to": target_code,
                "gap": _round(prereq_avg - target_avg),
                "count": count,
            }
        )
    gaps.sort(key=lambda gap: (-gap["gap"], gap["from"], gap["to"]))

    # ---------- 周度趋势（仅统计已通过样本阈值筛选的知识点） ----------
    trend_labels: list[str] = []
    trend_series: list[dict] = []
    included_codes = [kp["code"] for kp in kps]
    if included_codes:
        week_expr = func.date_trunc(
            "week", cast(MasterySnapshot.date, DateTime)
        ).label("week_start")
        trend_stmt = (
            select(
                MasterySnapshot.kp_code,
                week_expr,
                func.avg(MasterySnapshot.mastery),
                func.count(func.distinct(MasterySnapshot.user_id)),
            )
            .where(
                MasterySnapshot.date >= start.date(),
                MasterySnapshot.date <= end.date(),
                MasterySnapshot.kp_code.in_(included_codes),
            )
            .group_by(MasterySnapshot.kp_code, week_expr)
            .order_by(week_expr, MasterySnapshot.kp_code)
        )
        if grade_user_ids is not None:
            trend_stmt = trend_stmt.where(MasterySnapshot.user_id.in_(grade_user_ids))
        weekly_rows = (await db.execute(trend_stmt)).all()

        by_kp: dict[str, dict[str, float]] = {}
        labels: set[str] = set()
        for code, week_start, avg_mastery, user_count in weekly_rows:
            if avg_mastery is None:
                continue
            label = week_start.date().isoformat()
            if int(user_count) < min_sample:
                suppressed.add(f"trend:{code}:{label}")
                continue
            by_kp.setdefault(code, {})[label] = _round(float(avg_mastery))
            labels.add(label)

        trend_labels = sorted(labels)
        kp_names = {kp["code"]: kp["name"] for kp in kps}
        for code in included_codes:
            values = by_kp.get(code)
            if not values:
                continue
            trend_series.append(
                {
                    "code": code,
                    "name": kp_names.get(code, code),
                    "values": [values.get(label) for label in trend_labels],
                }
            )

    # ---------- 样本量与记录数 ----------
    user_ids: set[uuid.UUID] = set()
    user_ids.update(user_id for user_id, _code, _name, _mastery in mastery_rows)
    user_ids.update(user_id for user_id, _code, _mastery, _name in latest_snapshots)
    user_ids.update(user_id for user_id, _kp_code, _error_type in error_rows)

    sample_size = len(user_ids)
    record_count = len(mastery_rows) + snapshot_total + len(error_rows)

    # 全局学生数低于阈值时，整个快照不可用于研究：返回诚实空态。
    if sample_size < min_sample:
        return _maybe_demo_fallback(
            EducationSnapshotPayload(
                sample_size=sample_size,
                record_count=record_count,
                kps_count=0,
                variables=list(VARIABLE_DICTIONARY),
                aggregates=_empty_aggregates(),
                insufficient=True,
                suppressed=sorted(suppressed),
                source=SOURCE_STUDENT_LEARNING,
            )
        )

    aggregates = {
        "kps": kps,
        "errors": errors,
        "gaps": gaps,
        "trend": {"labels": trend_labels, "series": trend_series},
    }
    has_aggregate = bool(kps or errors or gaps or trend_series)

    return _maybe_demo_fallback(
        EducationSnapshotPayload(
            sample_size=sample_size,
            record_count=record_count,
            kps_count=len(kps),
            variables=list(VARIABLE_DICTIONARY),
            aggregates=aggregates,
            insufficient=not has_aggregate,
            suppressed=sorted(suppressed),
            source=SOURCE_STUDENT_LEARNING,
        )
    )


def _user_mastery_pairs(mastery_rows, latest_snapshots):
    """合并 (user, kp) → mastery；快照最新值覆盖 mastery_records，NULL 跳过。"""
    merged: dict[tuple[uuid.UUID, str], float] = {}
    for user_id, code, _name, mastery in mastery_rows:
        if mastery is not None:
            merged[(user_id, code)] = float(mastery)
    for user_id, code, mastery, _name in latest_snapshots:
        if mastery is not None:
            merged[(user_id, code)] = float(mastery)
    return merged.items()
