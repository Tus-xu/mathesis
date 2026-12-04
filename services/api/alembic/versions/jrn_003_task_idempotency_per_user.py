"""任务幂等键按用户唯一（review-findings #2）

问题：om7_task_center 的 `tasks.idempotency_key` 是**全局** UNIQUE，导致
A/B 同键任务互相覆盖；task_router 曾用 `u:{user_id}:{key}` 前缀规避，但
破坏了「旧任务按原始 key 重试」且把客户端 key 截断到 160。

本迁移是 additive 收口：
- 删除 `uq_tasks_idempotency_key`（全局唯一）；
- 建立 `uq_tasks_user_idempotency (user_id, idempotency_key)`。

已有数据安全：全局唯一 ⇒ 复合唯一必然成立，无需去重、无需回填。
守卫：重复执行（stamp 回退后的 upgrade）按现有约束判断，已迁移则 no-op。

revision: jrn_003_task_idem_per_user
down: jrn_002_textbook_shared_meta

注意：alembic_version.version_num 只有 varchar(32)，revision 字符串必须 ≤32；
文件名按评审要求保留 jrn_003_task_idempotency_per_user.py。
"""

import sqlalchemy as sa

from alembic import op

revision = "jrn_003_task_idem_per_user"
down_revision = "jrn_002_textbook_shared_meta"
branch_labels = None
depends_on = None

_GLOBAL_UQ = "uq_tasks_idempotency_key"
_PER_USER_UQ = "uq_tasks_user_idempotency"


def _unique_constraint_names() -> set[str]:
    return {
        constraint["name"]
        for constraint in sa.inspect(op.get_bind()).get_unique_constraints("tasks")
        if constraint.get("name")
    }


def _has_tasks_table() -> bool:
    return sa.inspect(op.get_bind()).has_table("tasks")


def _duplicate_idempotency_keys(limit: int = 5) -> list[str]:
    """跨用户重复的 idempotency_key（复合唯一下合法，恢复全局唯一会 UniqueViolation）。"""
    rows = op.get_bind().execute(
        sa.text(
            "SELECT idempotency_key FROM tasks "
            "WHERE idempotency_key IS NOT NULL "
            "GROUP BY idempotency_key HAVING COUNT(*) > 1 "
            f"LIMIT {int(limit)}"
        )
    )
    return [str(key) for key in rows.scalars().all()]


def upgrade() -> None:
    if not _has_tasks_table():
        # 迁移链中 tasks 由 om7_task_center 创建；缺失说明库结构异常，直接跳过，
        # 不在这里凭空建表（避免与 ORM/其它迁移双写）。
        return
    names = _unique_constraint_names()
    if _GLOBAL_UQ in names:
        op.drop_constraint(_GLOBAL_UQ, "tasks", type_="unique")
        names.discard(_GLOBAL_UQ)
    if _PER_USER_UQ not in names:
        op.create_unique_constraint(_PER_USER_UQ, "tasks", ["user_id", "idempotency_key"])


def downgrade() -> None:
    if not _has_tasks_table():
        return
    # 复合唯一约束下，跨用户同键数据是合法的；直接恢复全局唯一会 UniqueViolation
    # 并留下半迁移状态。先检测并在 DDL 之前明确失败，提示先清理（review-findings-2 #6）。
    duplicates = _duplicate_idempotency_keys()
    if duplicates:
        raise RuntimeError(
            "cannot downgrade jrn_003: tasks.idempotency_key has cross-user duplicates "
            f"({len(duplicates)}+ key(s), e.g. {duplicates}); delete/rename duplicate rows "
            "(keep one task per idempotency_key) before restoring the global unique constraint"
        )
    names = _unique_constraint_names()
    if _PER_USER_UQ in names:
        op.drop_constraint(_PER_USER_UQ, "tasks", type_="unique")
        names.discard(_PER_USER_UQ)
    if _GLOBAL_UQ not in names:
        op.create_unique_constraint(_GLOBAL_UQ, "tasks", ["idempotency_key"])
