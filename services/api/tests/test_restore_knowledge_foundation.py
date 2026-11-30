"""知识库/知识图谱地基快照完整性与恢复脚本基础测试。"""

from __future__ import annotations

from scripts.restore_knowledge_foundation import (
    DEFAULT_MANIFEST,
    DEFAULT_SNAPSHOT_DIR,
    TABLE_ORDER,
    _manifest_counts,
    _read_rows,
    snapshot_counts,
)


def test_manifest_counts_match_snapshot_files():
    expected = _manifest_counts(DEFAULT_MANIFEST)
    actual = snapshot_counts(DEFAULT_SNAPSHOT_DIR)
    assert set(actual) == set(TABLE_ORDER)
    assert actual == {name: expected[name] for name in TABLE_ORDER}
    assert actual["knowledge_docs"] == 6
    assert actual["chunks"] == 793
    assert actual["knowledge_points"] == 305
    assert actual["curriculum_topics"] == 883
    assert actual["curriculum_prerequisites"] == 1484
    assert actual["chunk_topic_links"] == 1136


def test_snapshot_has_required_provenance_files():
    required = [
        DEFAULT_SNAPSHOT_DIR.parent / "README.md",
        DEFAULT_SNAPSHOT_DIR.parent / "NOTICE.md",
        DEFAULT_SNAPSHOT_DIR.parent / "MANIFEST.json",
        DEFAULT_SNAPSHOT_DIR.parent / "provenance" / "taxonomy" / "LICENSE",
        DEFAULT_SNAPSHOT_DIR.parent / "provenance" / "textbook" / "DATASET-README.md",
    ]
    for path in required:
        assert path.is_file(), path


def test_chunk_rows_have_embedding_and_kp_ids():
    path = DEFAULT_SNAPSHOT_DIR / "chunks.jsonl.gz"
    first = next(_read_rows(path, "chunks"))
    assert first["id"]
    assert isinstance(first["embedding"], list)
    assert len(first["embedding"]) == 1024
    assert isinstance(first["kp_ids"], list)
    # 当前数据以 chunk_topic_links 作为主要桥接；kp_ids 允许为空但字段必须存在。
    links = DEFAULT_SNAPSHOT_DIR / "chunk_topic_links.jsonl.gz"
    assert sum(1 for _ in _read_rows(links, "chunk_topic_links")) == 1136
