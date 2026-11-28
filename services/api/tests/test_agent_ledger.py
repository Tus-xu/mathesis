"""工具调用 DB 幂等账本测试（计划 Task 4 / 设计 §3.4 R4）。

覆盖 ``app.agent.ledger.ToolInvocationRepo``：

- 幂等键 = sha256(conversation_id|user_client_msg_id|tool|target_key)，**不含 args**；
- 同一 ``(conv, user_msg, tool, target)`` 连续两次 claim：第二次 ``is_new=False`` 且同
  一行；改写 args 仍命中（证明不基于 args）；
- 不同 tool / target 得到新行；
- ``complete`` 落状态与结果摘要；
- 并发 ``asyncio.gather`` 两个 claim 只有一行插入（依赖 idempotency_key 唯一约束）。

唯一约束在测试库由模块级 setup 显式创建（ORM 模型未声明，生产由 Alembic 迁移添加；
迁移本身由 ``test_agent_migration`` 单独验证），模拟生产真实约束。
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app.agent.contracts import FocusRef
from app.agent.ledger import ToolInvocationRepo, build_idempotency_key
from app.config import settings
from app.models.agent_run import ToolInvocation
from app.models.database import async_session_factory
from app.models.user import User

_UNIQUE_INDEX = "uq_tool_invocations_idempotency_key"


def _conn_kwargs() -> dict:
    url = make_url(settings.database_url)
    return {
        "host": url.host or "localhost",
        "port": url.port or 5432,
        "user": url.username,
        "password": url.password,
        "database": url.database,
    }


async def _ddl(sql: str) -> None:
    import asyncpg

    conn = await asyncpg.connect(**_conn_kwargs())
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


def setup_module(module) -> None:  # noqa: ARG001
    # 生产约束由 Alembic 迁移创建；ORM 未声明唯一约束，这里在测试库显式补上，
    # 使并发/重复 claim 的唯一性语义可被真实验证。
    asyncio.run(
        _ddl(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_UNIQUE_INDEX} "
            "ON tool_invocations (idempotency_key)"
        )
    )


def teardown_module(module) -> None:  # noqa: ARG001
    asyncio.run(_ddl(f"DROP INDEX IF EXISTS {_UNIQUE_INDEX}"))


async def _make_user() -> uuid.UUID:
    async with async_session_factory() as s:
        u = User(phone=f"13{uuid.uuid4().int % 100000000:08d}", nickname="")
        s.add(u)
        await s.commit()
        return u.id


# ==================== 幂等键纯函数 ====================


def test_build_key_deterministic_and_excludes_args():
    k1 = build_idempotency_key(
        conversation_id="c", user_client_msg_id="m", tool="error.save", target_ref=None
    )
    k2 = build_idempotency_key(
        conversation_id="c", user_client_msg_id="m", tool="error.save", target_ref=None
    )
    assert k1 == k2
    assert len(k1) == 64
    # 不同 tool → 不同键
    k3 = build_idempotency_key(
        conversation_id="c",
        user_client_msg_id="m",
        tool="practice.create_variant",
        target_ref=None,
    )
    assert k3 != k1


def test_build_key_reflects_target_ref():
    a = build_idempotency_key(
        conversation_id="c",
        user_client_msg_id="m",
        tool="error.save",
        target_ref=FocusRef(kind="problem", id="p1", revision="r1"),
    )
    b = build_idempotency_key(
        conversation_id="c",
        user_client_msg_id="m",
        tool="error.save",
        target_ref=FocusRef(kind="problem", id="p2", revision="r1"),
    )
    assert a != b


# ==================== claim / complete ====================


async def test_claim_is_idempotent_for_same_scope():
    uid = await _make_user()
    async with async_session_factory() as s:
        row1, new1 = await ToolInvocationRepo.claim(
            s,
            user_id=uid,
            conversation_id="c-idem",
            user_client_msg_id="m-idem",
            tool="error.save",
            target_ref=None,
            args={"b": 2, "a": 1},
        )
        await s.commit()
        # 改写 args 仍命中同一行（幂等键不含 args）
        row2, new2 = await ToolInvocationRepo.claim(
            s,
            user_id=uid,
            conversation_id="c-idem",
            user_client_msg_id="m-idem",
            tool="error.save",
            target_ref=None,
            args={"a": 999},
        )
        await s.commit()

        assert new1 is True
        assert new2 is False
        assert row2.id == row1.id


async def test_claim_distinct_tool_is_new():
    uid = await _make_user()
    async with async_session_factory() as s:
        row1, new1 = await ToolInvocationRepo.claim(
            s,
            user_id=uid,
            conversation_id="c-tool",
            user_client_msg_id="m-tool",
            tool="error.save",
            target_ref=None,
            args={},
        )
        await s.commit()
        row2, new2 = await ToolInvocationRepo.claim(
            s,
            user_id=uid,
            conversation_id="c-tool",
            user_client_msg_id="m-tool",
            tool="practice.create_variant",
            target_ref=None,
            args={},
        )
        await s.commit()

        assert new1 is True and new2 is True
        assert row1.id != row2.id


async def test_claim_distinct_target_is_new():
    uid = await _make_user()
    async with async_session_factory() as s:
        row1, new1 = await ToolInvocationRepo.claim(
            s,
            user_id=uid,
            conversation_id="c-target",
            user_client_msg_id="m-target",
            tool="error.save",
            target_ref=FocusRef(kind="problem", id="p1", revision="r1"),
            args={},
        )
        await s.commit()
        row2, new2 = await ToolInvocationRepo.claim(
            s,
            user_id=uid,
            conversation_id="c-target",
            user_client_msg_id="m-target",
            tool="error.save",
            target_ref=FocusRef(kind="problem", id="p2", revision="r1"),
            args={},
        )
        await s.commit()

        assert new1 is True and new2 is True
        assert row1.id != row2.id


async def test_complete_updates_status_and_result_digest():
    uid = await _make_user()
    async with async_session_factory() as s:
        row, is_new = await ToolInvocationRepo.claim(
            s,
            user_id=uid,
            conversation_id="c-complete",
            user_client_msg_id="m-complete",
            tool="error.save",
            target_ref=None,
            args={},
        )
        assert is_new is True
        await ToolInvocationRepo.complete(
            s, row, status="completed", result_ref={"error_id": "e-1"}
        )
        await s.commit()
        row_id = row.id

    async with async_session_factory() as s2:
        fresh = await s2.get(ToolInvocation, row_id)
        assert fresh is not None
        assert fresh.status == "completed"
        assert fresh.result_digest is not None


# ==================== 并发唯一性 ====================


async def test_concurrent_claim_creates_only_one_row():
    uid = await _make_user()

    async def _worker():
        async with async_session_factory() as s:
            row, is_new = await ToolInvocationRepo.claim(
                s,
                user_id=uid,
                conversation_id="c-conc",
                user_client_msg_id="m-conc",
                tool="error.save",
                target_ref=None,
                args={},
            )
            await s.commit()
            return str(row.id), is_new

    r1, r2 = await asyncio.gather(_worker(), _worker())

    # 两个并发 claim 命中同一行
    assert r1[0] == r2[0]
    assert sorted([r1[1], r2[1]]) == [False, True]

    key = build_idempotency_key(
        conversation_id="c-conc", user_client_msg_id="m-conc", tool="error.save", target_ref=None
    )
    async with async_session_factory() as s:
        count = await s.scalar(
            select(func.count())
            .select_from(ToolInvocation)
            .where(ToolInvocation.idempotency_key == key)
        )
        assert count == 1
