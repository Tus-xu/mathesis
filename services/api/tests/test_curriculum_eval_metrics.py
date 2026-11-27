"""题目 → 课标概念标注的离线评测指标测试（kb-problem-linking Task 10）。

覆盖纯函数（不连数据库、不调用外部 API）：
- `recall_at_k` / `mrr`：命中位置与缺失 gold 的零值语义；
- `rank_topics`：置信度降序、code 稳定 tie-break、未知/空 code 忽略、去重；
- `high_school_codes`：只保留 `cnm_` 且 grade 10–14 的 topic；
- `load_questions`：list / wrapper dict、跳过缺 `topicId` 或题面的条目；
- `summarize`：输出键固定、n=0 全零；
- `run_eval` / `main`：高中题过滤、`limit` 截断、tagger 参数、session 回滚、
  out 文件“只写输出”的接线。
"""

import asyncio
import json

import pytest

from app.services.curriculum_topic_linker import (
    MAX_CANDIDATES,
    STATUS_EMPTY,
    STATUS_ERROR,
    TopicTag,
    TopicTagResult,
)
from scripts.eval_curriculum_linking import (
    EvalSample,
    GoldQuestion,
    high_school_codes,
    load_questions,
    main,
    mrr,
    rank_topics,
    recall_at_k,
    run_eval,
    summarize,
)

REPORT_KEYS = {
    "taxonomy_version",
    "n",
    "recall@1",
    "recall@3",
    "recall@5",
    "mrr",
    "latency_ms",
}


# --------------------------------------------------------------------------- #
# recall / mrr
# --------------------------------------------------------------------------- #


def test_recall_and_mrr():
    ranked = ["a", "b", "c"]
    assert recall_at_k(ranked, "a", 1) == 1.0
    assert recall_at_k(ranked, "b", 1) == 0.0
    assert recall_at_k(ranked, "c", 3) == 1.0
    assert mrr(ranked, "b") == 0.5


def test_missing_gold_is_zero():
    ranked = ["a", "b", "c"]
    for k in (1, 3, 5):
        assert recall_at_k(ranked, "", k) == 0.0
    assert mrr(ranked, "") == 0.0
    assert recall_at_k([], "a", 3) == 0.0
    assert mrr([], "a") == 0.0
    assert recall_at_k(ranked, "a", 0) == 0.0


# --------------------------------------------------------------------------- #
# ranking
# --------------------------------------------------------------------------- #


def test_invalid_ranked_ids_are_ignored_and_duplicates_not_double_counted():
    result = TopicTagResult(
        topics=[
            TopicTag("cnm_b", "B", 0.9, ""),
            TopicTag("cnm_a", "A", 0.9, ""),
            TopicTag("cnm_x", "未知", 0.99, ""),
            TopicTag("cnm_a", "A", 0.95, ""),
            TopicTag("", "空 code", 0.8, ""),
        ]
    )

    ranked = rank_topics(result, {"cnm_a", "cnm_b"})

    # 未知 code 被过滤；重复 code 只保留最高置信度并只出现一次；
    # 同分按 code 稳定排序。
    assert ranked == ["cnm_a", "cnm_b"]
    assert recall_at_k(ranked, "cnm_a", 1) == 1.0
    assert mrr(ranked, "cnm_b") == 0.5

    # 未提供 valid_codes 时只丢弃空 code，不猜测“未知”。
    assert rank_topics(result) == ["cnm_x", "cnm_a", "cnm_b"]


def test_rank_topics_empty_and_none_safe():
    assert rank_topics(TopicTagResult()) == []
    assert rank_topics(TopicTagResult(), set()) == []


# --------------------------------------------------------------------------- #
# taxonomy filtering
# --------------------------------------------------------------------------- #


def test_high_school_codes_keeps_grades_10_to_14_only():
    topics = [
        {"id": "cnm_g10", "grade": 10},
        {"id": "cnm_g11", "grade": "11"},
        {"id": "cnm_g12", "grade": 12.0},
        {"id": "cnm_g13", "grade": 13},
        {"id": "cnm_g14", "grade": 14},
        {"id": "cnm_g9", "grade": 9},
        {"id": "cnm_g15", "grade": 15},
        {"id": "cne_grade10", "grade": 10},
        {"id": "cnm_bad_grade", "grade": "高年级"},
        {"id": "cnm_missing_grade"},
        {"id": 42, "grade": 10},
        "not-a-dict",
    ]

    assert high_school_codes(topics) == {
        "cnm_g10",
        "cnm_g11",
        "cnm_g12",
        "cnm_g13",
        "cnm_g14",
    }


# --------------------------------------------------------------------------- #
# question loading
# --------------------------------------------------------------------------- #


def test_load_questions_handles_list_and_wrapper(tmp_path):
    items = [
        {"prompt": "题一", "topicId": "cnm_h1"},
        {"question": "题二", "topic_id": "cnm_h2"},
        {"prompt": "   ", "topicId": "cnm_h3"},
        {"prompt": "缺 gold", "topicId": "  "},
        {"prompt": "没有 topicId"},
        {"topicId": "cnm_h4"},
        "not-a-dict",
    ]

    list_path = tmp_path / "list.json"
    list_path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    assert load_questions(list_path) == [
        GoldQuestion(text="题一", topic_id="cnm_h1"),
        GoldQuestion(text="题二", topic_id="cnm_h2"),
    ]

    wrapper_path = tmp_path / "wrapper.json"
    wrapper_path.write_text(
        json.dumps({"questions": items[:2]}, ensure_ascii=False), encoding="utf-8"
    )
    assert load_questions(wrapper_path) == [
        GoldQuestion(text="题一", topic_id="cnm_h1"),
        GoldQuestion(text="题二", topic_id="cnm_h2"),
    ]


# --------------------------------------------------------------------------- #
# summarize
# --------------------------------------------------------------------------- #


def test_summarize_has_exact_keys_and_zero_handling():
    empty = summarize([], taxonomy_version="v-test")
    assert set(empty) == REPORT_KEYS
    assert empty == {
        "taxonomy_version": "v-test",
        "n": 0,
        "recall@1": 0.0,
        "recall@3": 0.0,
        "recall@5": 0.0,
        "mrr": 0.0,
        "latency_ms": 0.0,
    }

    report = summarize(
        [
            EvalSample(ranked=["a"], gold="a", latency_ms=10.0),
            EvalSample(ranked=["x", "b"], gold="b", latency_ms=30.0),
        ],
        taxonomy_version="v-test",
    )
    assert set(report) == REPORT_KEYS
    assert report["n"] == 2
    assert report["recall@1"] == 0.5
    assert report["recall@3"] == 1.0
    assert report["recall@5"] == 1.0
    assert report["mrr"] == 0.75
    assert report["latency_ms"] == 20.0


def test_summarize_missing_gold_counts_as_zero():
    samples = [EvalSample(ranked=["a"], gold="", latency_ms=0.0)]
    report = summarize(samples, taxonomy_version="v")
    assert report["recall@1"] == 0.0
    assert report["mrr"] == 0.0


# --------------------------------------------------------------------------- #
# run_eval / main wiring
# --------------------------------------------------------------------------- #


class _FakeSession:
    def __init__(self) -> None:
        self.rolled_back = False
        self.committed = False

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, *exc_info) -> bool:
        return False

    async def rollback(self) -> None:
        self.rolled_back = True

    async def commit(self) -> None:
        self.committed = True


def _write_inputs(tmp_path):
    topics_path = tmp_path / "topics.json"
    topics_path.write_text(
        json.dumps(
            [
                {"id": "cnm_h1", "grade": 10},
                {"id": "cnm_h2", "grade": 11},
                {"id": "cnm_e1", "grade": 1},
            ]
        ),
        encoding="utf-8",
    )
    questions_path = tmp_path / "questions.json"
    questions_path.write_text(
        json.dumps(
            [
                {"prompt": "Q1", "topicId": "cnm_h1"},
                {"prompt": "Q2", "topicId": "cnm_h2"},
                {"prompt": "Q3", "topicId": "cnm_e1"},
                {"prompt": "Q4"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return topics_path, questions_path


def test_run_eval_skips_fewshot_topic_questions(tmp_path):
    """F7：few-shot 使用的 topic 与评测 gold 按 topic 隔离。"""
    from app.services.curriculum_topic_linker import FEWSHOT_TOPIC_CODES

    few = sorted(FEWSHOT_TOPIC_CODES)[0]
    topics_path = tmp_path / "topics.json"
    topics_path.write_text(
        json.dumps([{"id": few, "grade": 14}, {"id": "cnm_h1", "grade": 10}]),
        encoding="utf-8",
    )
    questions_path = tmp_path / "questions.json"
    questions_path.write_text(
        json.dumps(
            [
                {"prompt": "few-shot 同 topic 的题", "topicId": few},
                {"prompt": "正常题", "topicId": "cnm_h1"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    valid_codes = high_school_codes(json.loads(topics_path.read_text(encoding="utf-8")))
    questions = load_questions(questions_path)
    session = _FakeSession()
    calls: list[str] = []

    async def fake_tagger(db, chat_fn, text, *, taxonomy_version, limit):
        calls.append(text)
        return TopicTagResult(
            topics=[TopicTag("cnm_h1", "H1", 0.9, "")], taxonomy_version=taxonomy_version
        )

    def chat_fn_factory(index: int):
        async def chat_fn(messages, *, temperature, max_tokens, thinking, scene):
            return "{}"

        return chat_fn

    outcome = asyncio.run(
        run_eval(
            questions,
            valid_codes=valid_codes,
            taxonomy_version="v-test",
            limit=10,
            chat_fn_factory=chat_fn_factory,
            session_factory=lambda: session,
            tagger=fake_tagger,
        )
    )

    assert calls == ["正常题"]
    assert outcome.fewshot_skipped == 1
    assert outcome.report["n"] == 1


def test_run_eval_filters_high_school_limits_and_rolls_back(tmp_path):
    topics_path, questions_path = _write_inputs(tmp_path)
    valid_codes = high_school_codes(json.loads(topics_path.read_text(encoding="utf-8")))
    questions = load_questions(questions_path)
    session = _FakeSession()
    calls: list[tuple[str, str, int]] = []

    async def fake_tagger(db, chat_fn, text, *, taxonomy_version, limit):
        calls.append((text, taxonomy_version, limit))
        if text == "Q1":
            return TopicTagResult(
                topics=[
                    TopicTag("cnm_h1", "H1", 0.9, ""),
                    TopicTag("cnm_h2", "H2", 0.8, ""),
                ],
                taxonomy_version=taxonomy_version,
            )
        return TopicTagResult(
            topics=[], status=STATUS_EMPTY, taxonomy_version=taxonomy_version
        )

    factory_indexes: list[int] = []

    def chat_fn_factory(index: int):
        factory_indexes.append(index)

        async def chat_fn(messages, *, temperature, max_tokens, thinking, scene):
            return "{}"

        return chat_fn

    report = asyncio.run(
        run_eval(
            questions,
            valid_codes=valid_codes,
            taxonomy_version="v-test",
            limit=2,
            chat_fn_factory=chat_fn_factory,
            session_factory=lambda: session,
            tagger=fake_tagger,
        )
    )

    # 小学题 Q3 与缺 gold 的 Q4 被过滤；limit 截断后只剩 Q1/Q2。
    assert [call[0] for call in calls] == ["Q1", "Q2"]
    assert all(call[1] == "v-test" for call in calls)
    assert all(call[2] == MAX_CANDIDATES for call in calls)
    assert factory_indexes == [0, 1]

    assert report.report["n"] == 2
    assert report.report["recall@1"] == 0.5
    assert report.report["recall@3"] == 0.5
    assert report.report["mrr"] == 0.5
    # 诊断信息与 JSON 报告分离：Q2 空结果必须被如实统计。
    assert report.status_counts == {"ok": 1, STATUS_EMPTY: 1}
    assert report.empty_ranked == 1
    assert report.unusable == 1
    assert session.rolled_back is True
    assert session.committed is False


def test_main_writes_report_and_rolls_back(tmp_path, capsys):
    topics_path, questions_path = _write_inputs(tmp_path)
    out_path = tmp_path / "out" / "report.json"
    session = _FakeSession()

    async def fake_tagger(db, chat_fn, text, *, taxonomy_version, limit):
        return TopicTagResult(
            topics=[TopicTag("cnm_h1", "H1", 0.9, "")],
            taxonomy_version=taxonomy_version,
        )

    def chat_fn_factory(index: int):
        async def chat_fn(messages, *, temperature, max_tokens, thinking, scene):
            return "{}"

        return chat_fn

    exit_code = main(
        [
            "--questions",
            str(questions_path),
            "--topics",
            str(topics_path),
            "--limit",
            "1",
            "--out",
            str(out_path),
            "--taxonomy-version",
            "v-test",
        ],
        chat_fn_factory=chat_fn_factory,
        session_factory=lambda: session,
        tagger=fake_tagger,
    )

    assert exit_code == 0
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert set(report) == REPORT_KEYS
    assert report["taxonomy_version"] == "v-test"
    assert report["n"] == 1
    assert report["recall@1"] == 1.0
    assert session.rolled_back is True
    assert session.committed is False
    assert "warning:" not in capsys.readouterr().err


def _run_main(topics_path, questions_path, out_path, tagger, *, limit="2", session=None):
    session = session if session is not None else _FakeSession()

    def chat_fn_factory(index: int):
        async def chat_fn(messages, *, temperature, max_tokens, thinking, scene):
            return "{}"

        return chat_fn

    exit_code = main(
        [
            "--questions",
            str(questions_path),
            "--topics",
            str(topics_path),
            "--limit",
            str(limit),
            "--out",
            str(out_path),
            "--taxonomy-version",
            "v-test",
        ],
        chat_fn_factory=chat_fn_factory,
        session_factory=lambda: session,
        tagger=tagger,
    )
    return exit_code, session


def test_main_all_empty_or_error_exits_nonzero(tmp_path, capsys):
    topics_path, questions_path = _write_inputs(tmp_path)
    out_path = tmp_path / "report.json"

    async def fake_tagger(db, chat_fn, text, *, taxonomy_version, limit):
        return TopicTagResult(
            topics=[],
            status=STATUS_EMPTY if text == "Q1" else STATUS_ERROR,
            taxonomy_version=taxonomy_version,
        )

    exit_code, session = _run_main(topics_path, questions_path, out_path, fake_tagger)

    # 每个样本都是 empty/error：0.0 不是真实分数，必须非零退出并明确告警。
    assert exit_code != 0
    assert session.rolled_back is True
    assert session.committed is False

    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert set(report) == REPORT_KEYS
    assert report["n"] == 2
    assert report["recall@1"] == 0.0
    assert report["mrr"] == 0.0

    stderr = capsys.readouterr().err
    assert "warning:" in stderr
    assert "every evaluated sample was empty/error" in stderr


def test_main_no_gold_questions_exits_nonzero(tmp_path, capsys):
    topics_path, _ = _write_inputs(tmp_path)
    questions_path = tmp_path / "elementary_only.json"
    questions_path.write_text(
        json.dumps([{"prompt": "1+1", "topicId": "cnm_e1"}], ensure_ascii=False),
        encoding="utf-8",
    )
    out_path = tmp_path / "report.json"
    calls: list[str] = []

    async def fake_tagger(db, chat_fn, text, *, taxonomy_version, limit):
        calls.append(text)
        return TopicTagResult(topics=[], taxonomy_version=taxonomy_version)

    exit_code, session = _run_main(topics_path, questions_path, out_path, fake_tagger)

    # 高中 gold 过滤后 n=0：不调用 tagger，也不允许把空报告当成功。
    assert calls == []
    assert exit_code != 0
    assert session.rolled_back is True

    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert set(report) == REPORT_KEYS
    assert report["n"] == 0

    stderr = capsys.readouterr().err
    assert "error:" in stderr
    assert "no high-school gold questions" in stderr


def test_main_partial_empty_warns_but_succeeds(tmp_path, capsys):
    topics_path, questions_path = _write_inputs(tmp_path)
    out_path = tmp_path / "report.json"

    async def fake_tagger(db, chat_fn, text, *, taxonomy_version, limit):
        if text == "Q1":
            return TopicTagResult(
                topics=[TopicTag("cnm_h1", "H1", 0.9, "")],
                taxonomy_version=taxonomy_version,
            )
        return TopicTagResult(
            topics=[], status=STATUS_EMPTY, taxonomy_version=taxonomy_version
        )

    exit_code, _ = _run_main(topics_path, questions_path, out_path, fake_tagger)

    # 部分样本不可用：保留 0.0 计入均值，但成功退出并给出 stderr 诊断。
    assert exit_code == 0
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert set(report) == REPORT_KEYS
    assert report["n"] == 2
    assert report["recall@1"] == 0.5

    stderr = capsys.readouterr().err
    assert "warning:" in stderr
    assert "1/2 samples had no usable candidates" in stderr
    assert "every evaluated sample" not in stderr


@pytest.mark.parametrize("limit", ["0", "-1"])
def test_main_rejects_nonpositive_limit(tmp_path, limit):
    topics_path, questions_path = _write_inputs(tmp_path)

    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "--questions",
                str(questions_path),
                "--topics",
                str(topics_path),
                "--limit",
                limit,
                "--out",
                str(tmp_path / "report.json"),
            ]
        )

    assert exc_info.value.code != 0
