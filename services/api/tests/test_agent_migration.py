"""学生端单 Agent 迁移测试（计划 Task 13 / Task 4 迁移部分）。

覆盖两条新增 revision：

1. ``student_agent_001_tool_invocation_unique``
   - ``tool_invocations.idempotency_key`` 加**全局唯一**约束
     （表无 ``user_id`` 列，故按 R4 采用 idempotency_key 全局唯一；
     PG 唯一索引对 NULL 不生效，pending 行可置空不冲突）。
2. ``student_agent_002_engine_columns``
   - ``conversations.agent_engine VARCHAR(32) NULL``
   - ``conversations.focus JSONB NULL``

断言：
- 迁移链仍为单一线性 head（新 head = student_agent_002_engine_columns）；
- upgrade head 后两列 + 唯一约束真实存在（列类型/可空性对齐模型）；
- 新会话默认 ``agent_engine IS NULL``（= legacy）；
- downgrade 回 ``curriculum_001_topic_layer`` 后两列与唯一约束被移除，可再次 upgrade。

隔离策略同 ``test_learning_ledger_migration``：在 54329 实例上创建一次性临时库，
先建 vector/pg_trgm 扩展再跑全链，跑完 DROP，不污染 test_math_arena / math_arena。
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import asyncpg
from alembic.config import Config
from sqlalchemy.engine import make_url

from alembic import command
from app.config import settings

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"

# 新增两条 revision 依次接在 curriculum_001_topic_layer 之后，最终单一 head：
# curriculum_001_topic_layer -> sa_tool_invocation_unique -> sa_conversation_engine
# （revision id 受 alembic_version.version_num VARCHAR(32) 限制，须 ≤32 字符）
PARENT = "curriculum_001_topic_layer"
MIG1 = "sa_tool_invocation_unique"
MIG2 = "sa_conversation_engine"
NEW_HEAD = MIG2

_scratch_url: str | None = None
_scratch_name: str | None = None


def _conn_kwargs(database: str) -> dict:
    url = make_url(settings.database_url)
    return {
        "host": url.host or "localhost",
        "port": url.port or 5432,
        "user": url.username,
        "password": url.password,
        "database": database,
    }


async def _create_scratch_db(name: str) -> None:
    conn = await asyncpg.connect(**_conn_kwargs("postgres"))
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        await conn.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    finally:
        await conn.close()


async def _drop_scratch_db(name: str) -> None:
    conn = await asyncpg.connect(**_conn_kwargs("postgres"))
    try:
        await conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = $1 AND pid <> pg_backend_pid()",
            name,
        )
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
    finally:
        await conn.close()


def _run_alembic(command_name: str, target: str, url: str) -> None:
    """在指定 URL 上执行 alembic 命令（env.py 运行时读 settings.database_url）。"""
    from app.config import settings as app_settings

    old_url = app_settings.database_url
    app_settings.database_url = url
    try:
        cfg = Config(str(ALEMBIC_INI))
        cfg.set_main_option("script_location", str(ALEMBIC_DIR))
        getattr(command, command_name)(cfg, target)
    finally:
        app_settings.database_url = old_url


def _fetch(query: str, *args) -> list:
    async def _run():
        conn = await asyncpg.connect(**_conn_kwargs(_scratch_name))
        try:
            return await conn.fetch(query, *args)
        finally:
            await conn.close()

    return asyncio.run(_run())


def _scalar(query: str, *args) -> object:
    async def _run():
        conn = await asyncpg.connect(**_conn_kwargs(_scratch_name))
        try:
            return await conn.fetchval(query, *args)
        finally:
            await conn.close()

    return asyncio.run(_run())


def _column_info(table: str, column: str) -> dict | None:
    rows = _fetch(
        "SELECT data_type, character_maximum_length, is_nullable "
        "FROM information_schema.columns "
        "WHERE table_name = $1 AND column_name = $2",
        table,
        column,
    )
    return dict(rows[0]) if rows else None


def _unique_index_names(table: str) -> list[str]:
    rows = _fetch(
        "SELECT indexname FROM pg_indexes WHERE tablename = $1 "
        "AND indexdef ILIKE '%UNIQUE%' AND indexdef ILIKE '%(idempotency_key)%'",
        table,
    )
    return [r["indexname"] for r in rows]


def setup_module(module) -> None:  # noqa: ARG001
    global _scratch_url, _scratch_name
    _scratch_name = f"test_agentmig_{uuid.uuid4().hex[:10]}"
    asyncio.run(_create_scratch_db(_scratch_name))
    base = settings.database_url.rsplit("/", 1)[0]
    _scratch_url = f"{base}/{_scratch_name}"
    _run_alembic("upgrade", "head", _scratch_url)


def teardown_module(module) -> None:  # noqa: ARG001
    global _scratch_url, _scratch_name
    if _scratch_name is not None:
        try:
            asyncio.run(_drop_scratch_db(_scratch_name))
        finally:
            _scratch_url = None
            _scratch_name = None


# ==================== 单一 head / 链结构 ====================


def test_single_linear_head_is_new_engine_columns():
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_DIR))
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == [NEW_HEAD]
    mig1 = script.get_revision(MIG1)
    mig2 = script.get_revision(MIG2)
    assert mig1 is not None and mig2 is not None
    assert mig1.down_revision == PARENT
    assert mig2.down_revision == MIG1


# ==================== upgrade 后结构 ====================


def test_clean_db_is_at_new_head():
    assert _scalar("SELECT version_num FROM alembic_version") == NEW_HEAD


def test_conversations_has_agent_engine_and_focus_columns():
    agent = _column_info("conversations", "agent_engine")
    assert agent is not None, "conversations.agent_engine 列不存在"
    assert agent["data_type"] == "character varying"
    assert agent["character_maximum_length"] == 32
    assert agent["is_nullable"] == "YES"

    focus = _column_info("conversations", "focus")
    assert focus is not None, "conversations.focus 列不存在"
    assert focus["data_type"] == "jsonb"
    assert focus["is_nullable"] == "YES"


def test_tool_invocations_idempotency_key_is_unique():
    # 表无 user_id 列 → 幂等键全局唯一（R4）
    cols = {
        r["column_name"]
        for r in _fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name='tool_invocations'"
        )
    }
    assert "user_id" not in cols
    assert "idempotency_key" in cols
    unique_indexes = _unique_index_names("tool_invocations")
    assert unique_indexes, "tool_invocations.idempotency_key 唯一约束缺失"


def test_new_conversation_defaults_to_legacy_engine_null():
    user_id = str(uuid.uuid4())
    conv_id = str(uuid.uuid4())
    _scalar("INSERT INTO users (id) VALUES ($1) RETURNING id", user_id)
    _scalar(
        "INSERT INTO conversations (id, user_id, active_role) VALUES ($1, $2, 'student') "
        "RETURNING id",
        conv_id,
        user_id,
    )
    row = _fetch(
        "SELECT agent_engine, focus FROM conversations WHERE id = $1", conv_id
    )[0]
    assert row["agent_engine"] is None
    assert row["focus"] is None


def test_unique_constraint_allows_multiple_null_keys():
    """PG 唯一索引对 NULL 不生效：多行 NULL idempotency_key 不冲突。"""
    user_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    _scalar("INSERT INTO users (id) VALUES ($1) RETURNING id", user_id)
    _scalar(
        "INSERT INTO agent_runs (id, user_id, role, scene, client_request_id) "
        "VALUES ($1, $2, 'student', 'student_agent', $3) RETURNING id",
        run_id,
        user_id,
        f"crid-{uuid.uuid4().hex[:8]}",
    )
    for _ in range(2):
        _scalar(
            "INSERT INTO tool_invocations (id, run_id, tool_name, status) "
            "VALUES ($1, $2, 'x', 'running') RETURNING id",
            str(uuid.uuid4()),
            run_id,
        )
    assert _scalar("SELECT count(*) FROM tool_invocations WHERE idempotency_key IS NULL") == 2


# ==================== downgrade 可逆（放最后，跑完恢复 head） ====================


def test_downgrade_removes_columns_and_constraint_then_upgrade_restores():
    _run_alembic("downgrade", PARENT, _scratch_url)

    assert _column_info("conversations", "agent_engine") is None
    assert _column_info("conversations", "focus") is None
    assert _unique_index_names("tool_invocations") == []
    assert _scalar("SELECT version_num FROM alembic_version") == PARENT

    _run_alembic("upgrade", "head", _scratch_url)
    assert _column_info("conversations", "agent_engine") is not None
    assert _column_info("conversations", "focus") is not None
    assert _unique_index_names("tool_invocations")
    assert _scalar("SELECT version_num FROM alembic_version") == NEW_HEAD
