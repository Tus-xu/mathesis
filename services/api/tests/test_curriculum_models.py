"""课程概念层模型契约（kb-problem-linking Task 1）。

只验证 ORM 映射（表名/关键列/FK/唯一约束/JSONB 列名），不触碰既有
knowledge_points / chunks / mastery_records / error_records 表。
"""

from typing import get_args, get_type_hints

from app.models.curriculum import (
    ChunkTopicLink,
    CurriculumPrerequisite,
    CurriculumTopic,
    CurriculumTopicLink,
    ProblemTopicTag,
)


def test_curriculum_tables_and_key_columns():
    assert CurriculumTopic.__tablename__ == "curriculum_topics"
    assert {
        "code",
        "name",
        "domain",
        "chapter",
        "topic_type",
        "description",
        "aliases",
        "license",
        "embedding",
        "meta",
    }.issubset(set(CurriculumTopic.__table__.columns.keys()))
    assert CurriculumPrerequisite.__table__.c.topic_code is not None
    assert ChunkTopicLink.__table__.c.chunk_id.foreign_keys
    assert {"problem_hash", "taxonomy_version", "topics", "queries"}.issubset(
        set(ProblemTopicTag.__table__.columns.keys())
    )


def test_curriculum_link_tables_and_uniqueness():
    assert CurriculumTopicLink.__tablename__ == "curriculum_topic_links"
    assert ChunkTopicLink.__tablename__ == "chunk_topic_links"
    assert CurriculumPrerequisite.__tablename__ == "curriculum_prerequisites"

    # 三张 link 表都是复合主键（等价于任务书里的唯一约束）。
    assert [c.name for c in CurriculumTopicLink.__table__.primary_key.columns] == [
        "topic_code",
        "kp_code",
    ]
    assert [c.name for c in CurriculumPrerequisite.__table__.primary_key.columns] == [
        "topic_code",
        "prereq_code",
    ]
    assert [c.name for c in ChunkTopicLink.__table__.primary_key.columns] == [
        "chunk_id",
        "topic_code",
    ]

    # ProblemTopicTag 例外：mixin 的 id 主键 + (problem_hash, taxonomy_version) 唯一。
    assert [c.name for c in ProblemTopicTag.__table__.primary_key.columns] == ["id"]
    unique_columns = {
        tuple(sorted(c.name for c in constraint.columns))
        for constraint in ProblemTopicTag.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert ("problem_hash", "taxonomy_version") in unique_columns


def test_curriculum_topic_meta_maps_to_db_column():
    # 属性名 meta_ 必须是 Python 侧保留名，DB 列名严格为 meta。
    assert "meta" in CurriculumTopic.__table__.c
    assert "meta_" not in CurriculumTopic.__table__.c
    assert CurriculumTopic.meta_.property.columns[0].name == "meta"


def test_curriculum_topic_mastery_criteria_is_json_array():
    # 上游 cn-math-taxonomy 的 mastery_criteria 是字符串数组；JSONB 存 list，
    # 模型注解必须与导入值一致（Task 3+ 读取时不再需要猜 dict/list）。
    hint = get_type_hints(CurriculumTopic)["mastery_criteria"]
    assert get_args(hint) == (list,)
    assert CurriculumTopic.mastery_criteria.property.columns[0].type.__class__.__name__ == "JSONB"
