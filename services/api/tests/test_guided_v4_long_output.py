"""guided_v4 长输出 / 截断治理测试（Task 3）。

覆盖：长度截断且 JSON 不完整 → 拒绝；完整 JSON 即使 length 也保留；
句子边界截断；reasoning 永不进入 content。
"""

import pytest

from app.skills.socratic_solver.guided_v4.long_output import (
    TruncatedOutput,
    ensure_complete,
    parse_json_object,
    strip_reasoning,
    trim_to_sentences,
)


class TestEnsureComplete:
    def test_truncated_incomplete_json_is_rejected(self):
        with pytest.raises(TruncatedOutput) as excinfo:
            ensure_complete("length", '{"move":"elicit","content":"先看')
        assert excinfo.value.finish_reason == "length"

    def test_max_tokens_incomplete_json_is_rejected(self):
        with pytest.raises(TruncatedOutput):
            ensure_complete("max_tokens", '{"move":')

    def test_empty_output_with_length_is_rejected(self):
        with pytest.raises(TruncatedOutput):
            ensure_complete("length", "")

    def test_complete_json_with_length_is_kept(self):
        ensure_complete("length", '{"move":"elicit","content":"先看条件"}')

    def test_non_truncated_reason_is_not_parsed(self):
        ensure_complete("stop", "not json but finished normally")
        ensure_complete(None, '{"partial":')

    def test_complete_json_array_is_not_a_valid_object_when_truncated(self):
        with pytest.raises(TruncatedOutput):
            ensure_complete("length", "[1, 2, 3]")


class TestParseJsonObject:
    def test_returns_single_object(self):
        assert parse_json_object(' {"a": 1} \n') == {"a": 1}

    @pytest.mark.parametrize(
        "raw",
        ["", "   ", "[]", "[1]", '"text"', "42", "null", '{"a":1} trailing', '{"a":'],
    )
    def test_rejects_non_single_object(self, raw):
        with pytest.raises(ValueError):
            parse_json_object(raw)

    def test_rejects_non_string(self):
        with pytest.raises(ValueError):
            parse_json_object(None)


class TestTrimToSentences:
    def test_trim_to_sentence_boundary(self):
        text, trimmed = trim_to_sentences("第一句。第二句。第三句。", 2)
        assert text == "第一句。第二句。"
        assert trimmed is True

    def test_explain_capped_to_four_sentences(self):
        text, trimmed = trim_to_sentences("一。二。三。四。五。", 4)
        assert text == "一。二。三。四。"
        assert trimmed is True

    def test_exact_sentence_count_is_not_trimmed(self):
        text, trimmed = trim_to_sentences("第一句。第二句。", 2)
        assert text == "第一句。第二句。"
        assert trimmed is False

    def test_unterminated_last_sentence_counts(self):
        text, trimmed = trim_to_sentences("一。二。三。四。五", 4)
        assert text == "一。二。三。四。"
        assert trimmed is True

    def test_no_punctuation_text_is_one_sentence(self):
        text, trimmed = trim_to_sentences("没有句号的短句", 2)
        assert text == "没有句号的短句"
        assert trimmed is False

    def test_empty_text(self):
        assert trim_to_sentences("", 2) == ("", False)

    def test_trailing_whitespace_is_not_a_trim(self):
        text, trimmed = trim_to_sentences("第一句。   ", 1)
        assert text == "第一句。   "
        assert trimmed is False

    def test_zero_sentence_cap(self):
        text, trimmed = trim_to_sentences("第一句。第二句。", 0)
        assert text == ""
        assert trimmed is True


class TestStripReasoning:
    def test_reasoning_never_leaks_into_content(self):
        content, reasoning = strip_reasoning(None, "internal chain")
        assert content == ""
        assert reasoning == ""

    def test_reasoning_is_removed_if_provider_merged_it(self):
        content, reasoning = strip_reasoning("先看条件。内部推理：先求导。", "内部推理：先求导。")
        assert content == "先看条件。"
        assert reasoning == ""

    def test_content_without_reasoning_is_preserved(self):
        content, reasoning = strip_reasoning("先看条件。", None)
        assert content == "先看条件。"
        assert reasoning == ""

    def test_both_none(self):
        assert strip_reasoning(None, None) == ("", "")
