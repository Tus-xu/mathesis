"""学生端 Agent 两用户隔离（计划 Task 5 / RAG 跨学生泄露门）。

核心不变量（AGENTS.md §20 / 设计 §3.6 + §3.11）：

- ``knowledge.retrieve`` 只能召回「全局共享教材（meta.shared=true）」与「本人上传」的切片；
  B 检索不到 A 上传的 ``scope=student`` 资料。
- ``problem.inspect`` 只能读本人题目，跨用户 id 不泄露题干/图片。

这些用例直接打真实测试库（test_math_arena），用 pg_trgm 全文路召回，不依赖 embedding：
``RAGPipeline.retrieve(mode="fulltext")`` 只跑 trgm 一路，可稳定复现 owner 过滤是否生效。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.agent.contracts import ActorContext
from app.agent.tools.problem import ProblemInspect, ProblemInspectArgs
from app.kernel.rag import RAGPipeline
from app.models.chunk import Chunk
from app.models.conversation import Conversation
from app.models.database import async_session_factory
from app.models.knowledge_doc import KnowledgeDoc
from app.models.tutor_session import TutorSession
from app.models.user import User


@pytest.fixture(autouse=True)
def _disable_reranker(monkeypatch):
    """隔离测试不依赖 reranker 服务：强制 RAG 走 RRF 直取降级路径（deterministic）。"""
    from app.kernel import rag as rag_mod

    monkeypatch.setattr(rag_mod.settings, "reranker_base_url", "")
    monkeypatch.setitem(rag_mod._rerank_health_cache, "ok", False)
    monkeypatch.setitem(rag_mod._rerank_health_cache, "ts", 0.0)


async def _make_user(db, nickname: str) -> uuid.UUID:
    user = User(phone=None, email=None, nickname=nickname)
    db.add(user)
    await db.flush()
    return user.id


def _unique_token() -> str:
    # 高熵且无跨用例共享长前缀，避免 word_similarity 因共用前缀误召回其他用例切片。
    return f"Zqx{uuid.uuid4().hex}"


async def test_b_cannot_retrieve_a_private_upload():
    """A 上传 scope=student 资料；B 的 retrieve 结果不含 A 的 chunk，A 自己能召回。"""
    token = _unique_token()

    async with async_session_factory() as db:
        a = await _make_user(db, "iso-A")
        b = await _make_user(db, "iso-B")
        doc = KnowledgeDoc(
            title="A 的私有讲义",
            source_type="textbook",
            uploader_id=a,
            status="ready",
            meta_={"scope": "student"},
        )
        db.add(doc)
        await db.flush()
        db.add(
            Chunk(
                doc_id=doc.id,
                content=f"{token} 这是 A 上传的私有讲义内容。",
                kp_ids=[],
                meta_={},
                chunk_index=0,
            )
        )
        await db.commit()
        a_doc_id = str(doc.id)

        b_res = await RAGPipeline().retrieve(
            token, db=db, scope="student", uploader_allowlist=[str(b)], mode="fulltext"
        )
        a_res = await RAGPipeline().retrieve(
            token, db=db, scope="student", uploader_allowlist=[str(a)], mode="fulltext"
        )

    # B 检索不到 A 的私有切片（按 doc_id 精确断言，不受其他测试遗留切片干扰）
    assert a_doc_id not in {c.doc_id for c in b_res.chunks}

    # A 自己能召回（证明数据本身可检索，隔离不是“全空”假象）
    assert a_doc_id in {c.doc_id for c in a_res.chunks}


async def test_no_allowlist_preserves_legacy_scope_behavior():
    """默认不传 uploader_allowlist 时行为不变（不破坏既有调用）：scope 过滤仍可见。"""
    token = _unique_token()

    async with async_session_factory() as db:
        a = await _make_user(db, "iso-legacy-A")
        doc = KnowledgeDoc(
            title="A 的私有讲义",
            source_type="textbook",
            uploader_id=a,
            status="ready",
            meta_={"scope": "student"},
        )
        db.add(doc)
        await db.flush()
        db.add(
            Chunk(
                doc_id=doc.id,
                content=f"{token} 旧调用无 allowlist 时的内容。",
                kp_ids=[],
                meta_={},
                chunk_index=0,
            )
        )
        await db.commit()
        doc_id = str(doc.id)

        res = await RAGPipeline().retrieve(token, db=db, scope="student", mode="fulltext")

    # 不传 uploader_allowlist：旧行为不变，本人文档仍可召回（按 doc_id 精确断言）。
    assert doc_id in {c.doc_id for c in res.chunks}


async def test_shared_textbook_visible_to_other_student_with_allowlist():
    """全局共享教材（meta.shared=true）即使不在任何人的 allowlist 里也对所有学生可见。"""
    token = _unique_token()

    async with async_session_factory() as db:
        b = await _make_user(db, "iso-shared-B")
        doc = KnowledgeDoc(
            title="共享教材",
            source_type="textbook",
            uploader_id=None,
            status="ready",
            meta_={"scope": "student", "shared": "true"},
        )
        db.add(doc)
        await db.flush()
        db.add(
            Chunk(
                doc_id=doc.id,
                content=f"{token} 全局共享教材正文。",
                kp_ids=[],
                meta_={},
                chunk_index=0,
            )
        )
        await db.commit()
        shared_doc_id = str(doc.id)

        res = await RAGPipeline().retrieve(
            token, db=db, scope="student", uploader_allowlist=[str(b)], mode="fulltext"
        )

    # 共享教材不在任何人私有 allowlist，但对所有学生可见（按 doc_id 精确断言）。
    assert shared_doc_id in {c.doc_id for c in res.chunks}


async def test_empty_allowlist_denies_private_but_keeps_shared():
    """allowlist=[] 表示“不信任任何私有属主”：私有切片全不可见，共享教材仍可见。"""
    private_token = _unique_token()
    shared_token = _unique_token()

    async with async_session_factory() as db:
        a = await _make_user(db, "iso-empty-A")
        private_doc = KnowledgeDoc(
            title="A 的私有讲义",
            source_type="textbook",
            uploader_id=a,
            status="ready",
            meta_={"scope": "student"},
        )
        shared_doc = KnowledgeDoc(
            title="共享教材",
            source_type="textbook",
            uploader_id=None,
            status="ready",
            meta_={"scope": "student", "shared": "true"},
        )
        db.add_all([private_doc, shared_doc])
        await db.flush()
        db.add_all(
            [
                Chunk(
                    doc_id=private_doc.id,
                    content=f"{private_token} 私有内容。",
                    kp_ids=[],
                    meta_={},
                    chunk_index=0,
                ),
                Chunk(
                    doc_id=shared_doc.id,
                    content=f"{shared_token} 共享内容。",
                    kp_ids=[],
                    meta_={},
                    chunk_index=0,
                ),
            ]
        )
        await db.commit()
        private_id = str(private_doc.id)
        shared_id = str(shared_doc.id)

        empty_res = await RAGPipeline().retrieve(
            f"{private_token} {shared_token}",
            db=db,
            scope="student",
            uploader_allowlist=[],
            mode="fulltext",
        )

    doc_ids = {c.doc_id for c in empty_res.chunks}
    assert private_id not in doc_ids
    assert shared_id in doc_ids


async def test_problem_inspect_rejects_other_users_problem():
    """A 能读本人题目；B 用 A 的 problem_id 读不到（不泄露题干/图片）。"""
    async with async_session_factory() as db:
        a = await _make_user(db, "iso-problem-A")
        b = await _make_user(db, "iso-problem-B")
        conv = Conversation(user_id=a, active_role="student")
        db.add(conv)
        await db.flush()
        tutor = TutorSession(
            user_id=a,
            conversation_id=conv.id,
            question_text="求方程 x^2 = 4 的解集。",
            status="active",
            plan={"image_file_ids": ["f-img-1"]},
        )
        db.add(tutor)
        await db.commit()
        tutor_id = str(tutor.id)
        conv_id = str(conv.id)
        a_id = str(a)
        b_id = str(b)

    tool = ProblemInspect()

    async with async_session_factory() as db:
        ctx_a = ActorContext(
            user_id=a_id,
            role="student",
            workspace="solve",
            conversation_id=conv_id,
            engine="student_agent",
            trace_id="t-a",
        )
        res_a = await tool.run(ctx_a, ProblemInspectArgs(problem_id=tutor_id), db)

    assert res_a.status == "completed"
    assert res_a.data["found"] is True
    assert res_a.data["problem_text"] == "求方程 x^2 = 4 的解集。"
    assert res_a.data["image_ids"] == ["f-img-1"]

    async with async_session_factory() as db:
        ctx_b = ActorContext(
            user_id=b_id,
            role="student",
            workspace="solve",
            conversation_id=conv_id,
            engine="student_agent",
            trace_id="t-b",
        )
        res_b = await tool.run(ctx_b, ProblemInspectArgs(problem_id=tutor_id), db)

    assert res_b.status == "completed"
    assert res_b.data["found"] is False
    assert res_b.data["problem_text"] == ""
    assert res_b.data["image_ids"] == []
