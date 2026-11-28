"""课程概念层链接器测试（kb-problem-linking Task 3）。

覆盖：
- 册别归一化（选择性必修第三册 ↔ 选必三；必修第一册/高一 ↔ 必修一）；
- section_key 只取「前两段章号」，同章号跨册不得链接；
- topic → legacy KP：同册 + 精确名称 / 同章号低置信 candidate；
- chunk → topic：册+章精确匹配、legacy kp_code、embedding 兜底；
- coverage 只统计 status="approved"。

不连数据库、不调用 embedding API：全部使用内存 FakeDB 与本地假 embedder。
"""

import uuid

from app.models.chunk import Chunk
from app.models.curriculum import (
    ChunkTopicLink,
    CurriculumTopic,
    CurriculumTopicLink,
)
from app.models.knowledge_point import KnowledgePoint
from app.services.curriculum_topics import (
    coverage_report,
    first_two_numbers,
    link_chunks_to_topics,
    link_topics_to_kps,
    normalize_book,
    section_key,
)

XBIXI3_NAME = "数学选择性必修第三册（人教A版2019）"
BIXI1_NAME = "数学必修第一册（人教A版2019）"


class _FakeScalars:
    def __init__(self, rows: list) -> None:
        self._rows = list(rows)

    def all(self) -> list:
        return list(self._rows)


class _FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = list(rows)

    def scalars(self) -> _FakeScalars:
        return _FakeScalars(self._rows)

    def all(self) -> list:
        return list(self._rows)


class FakeDB:
    """按 SELECT 的表名返回内存集合；add() 同步进集合，支持二次运行。"""

    def __init__(
        self,
        *,
        topics: list | None = None,
        kps: list | None = None,
        chunks: list | None = None,
        topic_links: list | None = None,
        chunk_links: list | None = None,
    ) -> None:
        self.topics = list(topics or [])
        self.kps = list(kps or [])
        self.chunks = list(chunks or [])
        self.topic_links = list(topic_links or [])
        self.chunk_links = list(chunk_links or [])
        self.added: list = []

    async def execute(self, stmt):
        tables = {table.name for table in stmt.get_final_froms()}
        if tables == {"curriculum_topics"}:
            return _FakeResult(self.topics)
        if tables == {"knowledge_points"}:
            return _FakeResult(self.kps)
        if tables == {"chunks"}:
            return _FakeResult(self.chunks)
        if tables == {"curriculum_topic_links"}:
            return _FakeResult(self.topic_links)
        if tables == {"chunk_topic_links"}:
            return _FakeResult(self.chunk_links)
        raise AssertionError(f"unexpected select tables: {sorted(tables)}")

    def add(self, obj) -> None:
        self.added.append(obj)
        if isinstance(obj, CurriculumTopicLink):
            self.topic_links.append(obj)
        elif isinstance(obj, ChunkTopicLink):
            self.chunk_links.append(obj)
        else:
            raise AssertionError(f"unexpected ORM object: {type(obj)!r}")


def _topic(
    code: str,
    name: str,
    chapter: str,
    *,
    aliases: list | None = None,
    embedding: list | None = None,
) -> CurriculumTopic:
    return CurriculumTopic(
        code=code,
        name=name,
        chapter=chapter,
        aliases=list(aliases or []),
        mastery_criteria=[],
        meta_={},
        embedding=embedding,
    )


def _kp(
    code: str,
    name: str,
    *,
    parent_id=None,
    kp_id=None,
    aliases: list | None = None,
) -> KnowledgePoint:
    kp = KnowledgePoint(
        code=code,
        name=name,
        parent_id=parent_id,
        aliases=list(aliases or []),
    )
    if kp_id is not None:
        kp.id = kp_id
    return kp


def _chunk(
    *,
    volume: str | None = None,
    section: str | None = None,
    kp_code: str | None = None,
    embedding: list | None = None,
    content: str = "chunk content",
) -> Chunk:
    meta: dict = {}
    if volume is not None:
        meta["volume"] = volume
    if section is not None:
        meta["section"] = section
    if kp_code is not None:
        meta["kp_code"] = kp_code
    return Chunk(
        id=uuid.uuid4(),
        doc_id=uuid.uuid4(),
        content=content,
        embedding=embedding,
        kp_ids=[],
        meta_=meta,
        chunk_index=0,
    )


def _topic_link(topic_code: str, kp_code: str, *, status="approved", confidence=0.95):
    return CurriculumTopicLink(
        topic_code=topic_code,
        kp_code=kp_code,
        confidence=confidence,
        method="section_match",
        status=status,
    )


def _chunk_link(chunk_id, topic_code: str, *, status="approved", confidence=0.9):
    return ChunkTopicLink(
        chunk_id=chunk_id,
        topic_code=topic_code,
        confidence=confidence,
        method="section_match",
        status=status,
    )


# --------------------------------------------------------------------------- #
# 纯函数
# --------------------------------------------------------------------------- #


def test_normalize_book_and_section_key():
    assert normalize_book("选择性必修第三册") == "选必三"
    assert normalize_book("选必三") == "选必三"
    assert section_key({"volume": "选择性必修第三册", "section": "7.3.1 离散型随机变量的均值"}) == (
        "选必三",
        "7.3",
    )
    assert section_key({"volume": "选择性必修第二册", "section": "7.3.1 离散型随机变量的均值"}) == (
        "选必二",
        "7.3",
    )


def test_normalize_book_grade_and_publisher_variants():
    assert normalize_book("必修第一册") == "必修一"
    assert normalize_book("高一") == "必修一"
    assert normalize_book("必修第二册") == "必修二"
    assert normalize_book("高二") == "必修二"
    assert normalize_book("数学必修第一册（人教A版2019）") == "必修一"
    assert normalize_book("人教A版2019·选择性必修第二册") == "选必二"


def test_section_key_needs_book_and_number():
    assert section_key({"section": "7.3.1 x"}) is None
    assert section_key({"volume": "必修第一册"}) is None
    assert section_key({"volume": "必修第一册", "section": "• • • •"}) is None


def test_single_level_numbers_are_not_chapter_keys():
    # 列表项/例题编号（"2."、"例2"、"6."）不是章号，不能跨册命中。
    assert first_two_numbers("2. 正弦定理") is None
    assert first_two_numbers("例2 求函数的值域") is None
    assert first_two_numbers("6. 函数 $y=f(x)$ 的导数") is None
    assert section_key({"volume": "必修第二册", "section": "2. 正弦定理"}) is None


# --------------------------------------------------------------------------- #
# topic → legacy KP
# --------------------------------------------------------------------------- #


async def test_exact_topic_name_links_kp_and_ignores_wrong_book():
    book3 = uuid.uuid4()
    book1 = uuid.uuid4()
    db = FakeDB(
        topics=[_topic("cnm_h252", "离散型随机变量的均值", "选必三 第七章 随机变量及其分布 7.3")],
        kps=[
            _kp("MATH-PEP-XBIXI3", XBIXI3_NAME, kp_id=book3),
            _kp("MATH-PEP-BIXI1", BIXI1_NAME, kp_id=book1),
            _kp(
                "MATH-PEP-XBIXI3-AAA",
                "7.3.1 离散型随机变量的均值",
                parent_id=book3,
            ),
            # 同章号、同名称，但属于另一册：禁止跨册链接。
            _kp("MATH-PEP-BIXI1-BBB", "7.3.1 离散型随机变量的均值", parent_id=book1),
        ],
    )

    report = await link_topics_to_kps(db)

    links = [o for o in db.added if isinstance(o, CurriculumTopicLink)]
    assert len(links) == 1
    assert links[0].topic_code == "cnm_h252"
    assert links[0].kp_code == "MATH-PEP-XBIXI3-AAA"
    assert links[0].status == "approved"
    assert links[0].method == "section_match"
    assert links[0].confidence >= 0.75
    assert report == {"linked": 1, "candidates": 0}


async def test_section_only_topic_kp_link_is_candidate():
    book3 = uuid.uuid4()
    db = FakeDB(
        topics=[_topic("cnm_h232", "分类与分步综合计数", "选必三 第六章 计数原理 6.1")],
        kps=[
            _kp("MATH-PEP-XBIXI3", XBIXI3_NAME, kp_id=book3),
            _kp("MATH-PEP-XBIXI3-AAA", "6.1.1 分类加法计数原理", parent_id=book3),
        ],
    )

    report = await link_topics_to_kps(db)

    links = [o for o in db.added if isinstance(o, CurriculumTopicLink)]
    assert len(links) == 1
    assert links[0].status == "candidate"
    assert links[0].confidence < 0.75
    assert report == {"linked": 0, "candidates": 1}


async def test_topic_kp_linking_is_idempotent():
    book3 = uuid.uuid4()
    db = FakeDB(
        topics=[_topic("cnm_h252", "离散型随机变量的均值", "选必三 第七章 随机变量及其分布 7.3")],
        kps=[
            _kp("MATH-PEP-XBIXI3", XBIXI3_NAME, kp_id=book3),
            _kp("MATH-PEP-XBIXI3-AAA", "7.3.1 离散型随机变量的均值", parent_id=book3),
        ],
    )

    await link_topics_to_kps(db)
    await link_topics_to_kps(db)

    links = [o for o in db.added if isinstance(o, CurriculumTopicLink)]
    assert len(links) == 1
    assert len(db.topic_links) == 1


async def test_topic_kp_link_does_not_downgrade_existing_approved():
    book3 = uuid.uuid4()
    existing = _topic_link("cnm_h232", "MATH-PEP-XBIXI3-AAA", status="approved", confidence=0.9)
    db = FakeDB(
        topics=[_topic("cnm_h232", "分类与分步综合计数", "选必三 第六章 计数原理 6.1")],
        kps=[
            _kp("MATH-PEP-XBIXI3", XBIXI3_NAME, kp_id=book3),
            _kp("MATH-PEP-XBIXI3-AAA", "6.1.1 分类加法计数原理", parent_id=book3),
        ],
        topic_links=[existing],
    )

    report = await link_topics_to_kps(db)

    assert existing.status == "approved"  # 人工提升的 approved 不被降级
    assert existing.confidence == 0.9
    assert [o for o in db.added if isinstance(o, CurriculumTopicLink)] == []
    assert report == {"linked": 1, "candidates": 0}


async def test_rejected_topic_kp_link_is_not_overwritten():
    book3 = uuid.uuid4()
    rejected = _topic_link("cnm_h252", "MATH-PEP-XBIXI3-AAA", status="rejected", confidence=0.1)
    db = FakeDB(
        topics=[_topic("cnm_h252", "离散型随机变量的均值", "选必三 第七章 随机变量及其分布 7.3")],
        kps=[
            _kp("MATH-PEP-XBIXI3", XBIXI3_NAME, kp_id=book3),
            _kp("MATH-PEP-XBIXI3-AAA", "7.3.1 离散型随机变量的均值", parent_id=book3),
        ],
        topic_links=[rejected],
    )

    report = await link_topics_to_kps(db)

    assert rejected.status == "rejected"
    assert rejected.confidence == 0.1
    assert [o for o in db.added if isinstance(o, CurriculumTopicLink)] == []
    assert report == {"linked": 0, "candidates": 0}


# --------------------------------------------------------------------------- #
# chunk → topic
# --------------------------------------------------------------------------- #


async def test_exact_chunk_topic_link_is_approved():
    db = FakeDB(
        topics=[_topic("cnm_h252", "离散型随机变量的均值", "选必三 第七章 随机变量及其分布 7.3")],
        chunks=[
            _chunk(
                volume="选择性必修第三册",
                section="7.3.1 离散型随机变量的均值",
            )
        ],
    )

    report = await link_chunks_to_topics(db)

    links = [o for o in db.added if isinstance(o, ChunkTopicLink)]
    assert len(links) == 1
    assert links[0].topic_code == "cnm_h252"
    assert links[0].status == "approved"
    assert links[0].method == "section_match"
    assert links[0].confidence >= 0.72
    assert report == {"linked": 1, "unmatched": 0}


async def test_same_section_wrong_book_is_not_linked():
    db = FakeDB(
        topics=[_topic("cnm_h252", "离散型随机变量的均值", "选必三 第七章 随机变量及其分布 7.3")],
        chunks=[
            _chunk(
                volume="选择性必修第二册",
                section="7.3.1 离散型随机变量的均值",
            )
        ],
    )

    report = await link_chunks_to_topics(db)

    assert [o for o in db.added if isinstance(o, ChunkTopicLink)] == []
    assert report == {"linked": 0, "unmatched": 1}


async def test_chunk_links_via_legacy_kp_code():
    chunk = _chunk(volume="选择性必修第三册", section="1. 周期性", kp_code="MATH-PEP-XBIXI3-AAA")
    db = FakeDB(
        topics=[_topic("cnm_h252", "离散型随机变量的均值", "选必三 第七章 随机变量及其分布 7.3")],
        chunks=[chunk],
        topic_links=[_topic_link("cnm_h252", "MATH-PEP-XBIXI3-AAA")],
    )

    report = await link_chunks_to_topics(db)

    links = [o for o in db.added if isinstance(o, ChunkTopicLink)]
    assert len(links) == 1
    assert links[0].topic_code == "cnm_h252"
    assert links[0].method == "legacy_kp"
    assert links[0].status == "approved"
    assert report == {"linked": 1, "unmatched": 0}


async def test_single_level_section_falls_back_to_legacy_kp():
    chunk = _chunk(volume="必修第二册", section="2. 正弦定理", kp_code="MATH-PEP-BIXI2-AAA")
    db = FakeDB(
        topics=[_topic("cnm_h079", "平面向量的概念", "高二 第六章 平面向量及其应用 6.1")],
        chunks=[chunk],
        topic_links=[_topic_link("cnm_h079", "MATH-PEP-BIXI2-AAA")],
    )

    report = await link_chunks_to_topics(db)

    links = [o for o in db.added if isinstance(o, ChunkTopicLink)]
    assert len(links) == 1
    assert links[0].method == "legacy_kp"
    assert report == {"linked": 1, "unmatched": 0}


async def test_legacy_kp_tier_respects_threshold():
    chunk = _chunk(volume="选择性必修第三册", section="1. 周期性", kp_code="MATH-PEP-XBIXI3-AAA")
    db = FakeDB(
        topics=[_topic("cnm_h252", "离散型随机变量的均值", "选必三 第七章 随机变量及其分布 7.3")],
        chunks=[chunk],
        topic_links=[_topic_link("cnm_h252", "MATH-PEP-XBIXI3-AAA", confidence=0.5)],
    )

    report = await link_chunks_to_topics(db, threshold=0.72)

    links = [o for o in db.added if isinstance(o, ChunkTopicLink)]
    assert len(links) == 1
    assert links[0].method == "legacy_kp"
    assert links[0].status == "candidate"
    assert report == {"linked": 0, "unmatched": 1}


async def test_kp_to_topics_ignores_links_to_unknown_topics():
    chunk = _chunk(volume="必修第一册", section="", kp_code="MATH-PEP-BIXI1-GONE")
    db = FakeDB(
        topics=[_topic("cnm_h001", "集合的含义", "高一 第一章 集合与常用逻辑用语 1.1")],
        chunks=[chunk],
        topic_links=[_topic_link("cnm_missing", "MATH-PEP-BIXI1-GONE")],
    )

    report = await link_chunks_to_topics(db)

    assert [o for o in db.added if isinstance(o, ChunkTopicLink)] == []
    assert report == {"linked": 0, "unmatched": 1}


async def test_stale_approved_chunk_link_is_demoted():
    chunk = _chunk(volume="必修第二册", section="6.1 平面向量的概念")
    stale = _chunk_link(chunk.id, "cnm_old", status="approved")
    db = FakeDB(
        topics=[
            _topic("cnm_h079", "平面向量的概念", "高二 第六章 平面向量及其应用 6.1"),
            _topic("cnm_old", "旧概念", "高二 第五章 三角函数 5.1"),
        ],
        chunks=[chunk],
        chunk_links=[stale],
    )

    report = await link_chunks_to_topics(db)

    assert stale.status == "candidate"  # 当前匹配集已不再产生该 pair
    links = [o for o in db.added if isinstance(o, ChunkTopicLink)]
    assert [link.topic_code for link in links] == ["cnm_h079"]
    assert report == {"linked": 1, "unmatched": 0}


async def test_chunk_link_does_not_downgrade_existing_approved_to_candidate():
    chunk = _chunk(volume="必修第一册", section="", embedding=[0.0, 1.0, 0.0])
    existing = _chunk_link(chunk.id, "cnm_h001", status="approved", confidence=0.4)
    db = FakeDB(
        topics=[
            _topic(
                "cnm_h001",
                "集合的含义",
                "高一 第一章 集合与常用逻辑用语 1.1",
                embedding=[1.0, 0.0, 0.0],
            )
        ],
        chunks=[chunk],
        chunk_links=[existing],
    )

    report = await link_chunks_to_topics(db)

    assert existing.status == "approved"
    assert existing.confidence == 0.4
    assert report == {"linked": 1, "unmatched": 0}


async def test_embedding_fallback_stays_within_book_and_skips_cross_book_match():
    chunk = _chunk(volume="必修第二册", section="", embedding=[1.0, 0.0, 0.0])
    db = FakeDB(
        topics=[
            _topic(
                "cnm_same_book",
                "平面向量",
                "高二 第六章 平面向量及其应用 6.1",
                embedding=[1.0, 0.0, 0.0],
            ),
            _topic(
                "cnm_other_book",
                "空间向量",
                "选必一 第一章 空间向量与立体几何 1.1",
                embedding=[1.0, 0.0, 0.0],
            ),
        ],
        chunks=[chunk],
    )

    def _boom(_texts):
        raise AssertionError("embed_fn must not be called when chunk embedding exists")

    report = await link_chunks_to_topics(db, embed_fn=_boom)

    links = [o for o in db.added if isinstance(o, ChunkTopicLink)]
    assert len(links) == 1
    assert links[0].topic_code == "cnm_same_book"  # 同分向量也不得跨册
    assert links[0].method == "embedding"
    assert links[0].status == "approved"
    assert report == {"linked": 1, "unmatched": 0}


async def test_embedding_calls_injected_embedder_when_chunk_vector_missing():
    calls: list[list[str]] = []

    async def fake_embed(texts: list[str]) -> list[list[float]]:
        calls.append(list(texts))
        return [[1.0, 0.0, 0.0] for _ in texts]

    db = FakeDB(
        topics=[
            _topic(
                "cnm_h001",
                "集合的含义",
                "高一 第一章 集合与常用逻辑用语 1.1",
                embedding=[1.0, 0.0, 0.0],
            )
        ],
        chunks=[_chunk(volume="必修第一册", section="", embedding=None, content="集合 content")],
    )

    report = await link_chunks_to_topics(db, embed_fn=fake_embed)

    assert calls == [["集合 content"]]
    links = [o for o in db.added if isinstance(o, ChunkTopicLink)]
    assert len(links) == 1
    assert links[0].status == "approved"
    assert report == {"linked": 1, "unmatched": 0}


async def test_below_threshold_embedding_link_is_candidate_and_counts_unmatched():
    db = FakeDB(
        topics=[
            _topic(
                "cnm_h001",
                "集合的含义",
                "高一 第一章 集合与常用逻辑用语 1.1",
                embedding=[0.0, 1.0, 0.0],
            )
        ],
        chunks=[_chunk(volume="必修第一册", section="", embedding=[1.0, 0.0, 0.0])],
    )

    report = await link_chunks_to_topics(db, threshold=0.72)

    links = [o for o in db.added if isinstance(o, ChunkTopicLink)]
    assert len(links) == 1
    assert links[0].status == "candidate"
    assert report == {"linked": 0, "unmatched": 1}


# --------------------------------------------------------------------------- #
# coverage
# --------------------------------------------------------------------------- #


async def test_coverage_report_counts():
    chunk_a = _chunk(volume="必修第一册", section="1.1 集合的概念")
    chunk_b = _chunk(volume="必修第一册", section="1.2 集合间的基本关系")
    db = FakeDB(
        topics=[
            _topic("cnm_a", "集合的含义", "高一 第一章 集合与常用逻辑用语 1.1"),
            _topic("cnm_b", "子集与集合相等", "高一 第一章 集合与常用逻辑用语 1.2"),
            _topic("cnm_c", "集合的基本运算", "高一 第一章 集合与常用逻辑用语 1.3"),
        ],
        chunks=[chunk_a, chunk_b],
        chunk_links=[
            _chunk_link(chunk_a.id, "cnm_a", status="approved"),
            _chunk_link(chunk_b.id, "cnm_b", status="candidate"),
        ],
    )

    report = await coverage_report(db)

    assert report == {
        "chunks_total": 2,
        "chunks_linked": 1,
        "topics_total": 3,
        "topics_with_chunk": 1,
    }


async def test_coverage_counts_distinct_chunks():
    chunk_a = _chunk(volume="必修第一册", section="1.1 集合的概念")
    chunk_b = _chunk(volume="必修第一册", section="1.2 集合间的基本关系")
    db = FakeDB(
        topics=[
            _topic("cnm_a", "集合的含义", "高一 第一章 集合与常用逻辑用语 1.1"),
            _topic("cnm_b", "子集与集合相等", "高一 第一章 集合与常用逻辑用语 1.2"),
        ],
        chunks=[chunk_a, chunk_b],
        chunk_links=[
            _chunk_link(chunk_a.id, "cnm_a", status="approved"),
            _chunk_link(chunk_b.id, "cnm_b", status="approved"),
        ],
    )

    report = await coverage_report(db)

    assert report == {
        "chunks_total": 2,
        "chunks_linked": 2,
        "topics_total": 2,
        "topics_with_chunk": 2,
    }
