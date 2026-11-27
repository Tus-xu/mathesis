"""v4 belief job 的状态推进与代际/租约复核。

job 状态写入 ``TutorSession.plan["v4"].job``；后台任务只允许在
``generation + lease_token`` 仍匹配时落库，旧代际/过期租约必须静默跳过。

状态单调语义由调用方保证；本模块只做合法性、序号递增与当前性判定，
不替调用方决定何时可以回退（``stale``/``failed`` 后重试会生成新代际）。
"""

from __future__ import annotations

from typing import Any

# spec §2：queued → retrieving → solving → verifying → ready|failed，
# partial 表示至少一个子问已可推进，stale 表示旧代际任务不得再写。
JOB_STATUSES = frozenset(
    {
        "queued",
        "retrieving",
        "solving",
        "verifying",
        "ready",
        "failed",
        "partial",
        "stale",
    }
)

_RESERVED_KEYS = frozenset({"status", "status_seq"})


def _job(state: dict) -> dict:
    """兼容传入整份 v4 state（含 ``job``）或直接传入 job 字典。"""
    if not isinstance(state, dict):
        raise TypeError("job state must be a dict")
    job = state.get("job")
    return job if isinstance(job, dict) else state


def job_update(state: dict, status: str, stage_text: str | None = None, **kw: Any) -> None:
    """更新 job 状态并递增 ``status_seq``。

    - 只接受 :data:`JOB_STATUSES` 中的状态，未知状态直接 ``ValueError``；
    - ``status`` / ``status_seq`` 是受保护字段，不允许通过 ``**kw`` 覆盖；
    - ``stage_text=None`` 表示保留原有阶段文案，调用方换阶段时应显式传入。
    """
    if status not in JOB_STATUSES:
        raise ValueError(f"invalid job status: {status!r}")
    reserved = _RESERVED_KEYS.intersection(kw)
    if reserved:
        raise ValueError(f"reserved job keys cannot be overridden: {sorted(reserved)}")

    job = _job(state)
    job["status_seq"] = int(job.get("status_seq") or 0) + 1
    job["status"] = status
    if stage_text is not None:
        job["stage_text"] = str(stage_text)
    job.update(kw)


def job_is_current(state: dict, generation: int, lease: str) -> bool:
    """该写回是否仍属于当前代际且持有有效租约。

    任一侧缺失（无 generation / 空 lease）都返回 False：宁可跳过写回，
    也不让无租约任务覆盖学生可见状态。
    """
    try:
        job = _job(state)
    except TypeError:
        return False
    if not lease:
        return False

    current_generation = job.get("generation")
    if current_generation is None:
        return False
    try:
        generation_ok = int(current_generation) == int(generation)
    except (TypeError, ValueError):
        generation_ok = str(current_generation) == str(generation)
    if not generation_ok:
        return False

    current_lease = job.get("lease_token")
    if current_lease is None or current_lease == "":
        return False
    return str(current_lease) == str(lease)
