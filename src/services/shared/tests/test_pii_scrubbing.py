"""Unit tests for scrub_pii() and write_audit_record() PII branch."""

import os
import re
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("METRICS_TABLE",                "accelerator-metrics")
os.environ.setdefault("EMBEDDING_MODEL_ID",           "amazon.titan-embed-text-v2:0")

def _comprehend_response(*entity_types_and_spans):
    """Build a fake detect_pii_entities response."""
    entities = []
    for type_, start, end in entity_types_and_spans:
        entities.append({"Type": type_, "BeginOffset": start, "EndOffset": end})
    return {"Entities": entities}

# ── scrub_pii ─────────────────────────────────────────────────────────────────

def test_scrub_pii_disabled_by_default():
    os.environ.pop("ENABLE_PII_SCRUBBING", None)
    from utils import scrub_pii
    text = "My name is John Smith and my email is john@example.com"
    assert scrub_pii(text) == text

def test_scrub_pii_passthrough_when_disabled_explicitly():
    os.environ["ENABLE_PII_SCRUBBING"] = "false"
    from utils import scrub_pii
    text = "Call me on 07700 900000"
    assert scrub_pii(text) == text

def test_scrub_pii_replaces_entities_when_enabled():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = "My email is john@example.com"
    #                    ^12            ^28
    fake_response = _comprehend_response(("EMAIL", 12, 28))
    with patch("utils.get_comprehend_client") as mock_client:
        mock_client.return_value.detect_pii_entities.return_value = fake_response
        result = scrub_pii(text)
    assert "[REDACTED:EMAIL]" in result
    assert "john@example.com" not in result

def test_scrub_pii_multiple_entities_replaced():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = "John Smith, 07700900000"
    #       ^0       ^10  ^12      ^23
    fake_response = _comprehend_response(
        ("NAME", 0, 10),
        ("PHONE", 12, 23),
    )
    with patch("utils.get_comprehend_client") as mock_client:
        mock_client.return_value.detect_pii_entities.return_value = fake_response
        result = scrub_pii(text)
    assert "[REDACTED:NAME]" in result
    assert "[REDACTED:PHONE]" in result
    assert "John Smith" not in result

def test_scrub_pii_no_entities_returns_text_unchanged():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = "The quarterly report shows 12% growth"
    with patch("utils.get_comprehend_client") as mock_client:
        mock_client.return_value.detect_pii_entities.return_value = {"Entities": []}
        result = scrub_pii(text)
    assert result == text

def _fake_comprehend(*values, fail_on_call=None):
    """Comprehend that finds each whole value, checking every call is within its byte limit."""
    client = MagicMock()

    def detect(Text, LanguageCode):
        assert len(Text.encode()) < 100_000
        if client.detect_pii_entities.call_count == fail_on_call:
            raise RuntimeError(f"couldn't read {Text}")
        return _comprehend_response(*(
            (type_, m.start(), m.end()) for type_, value in values for m in re.finditer(re.escape(value), Text)))

    client.detect_pii_entities.side_effect = detect
    return client


def test_scrub_failure_never_returns_or_logs_the_text():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    client = _fake_comprehend(fail_on_call=1)
    with patch("utils.get_comprehend_client", return_value=client), \
         patch("utils.metrics") as mock_metrics, patch("utils.logger") as mock_logger:
        assert scrub_pii("My name is Alice") == "[SCRUB_FAILED]"
    assert mock_metrics.add_metric.call_args.args[0] == "PiiScrubFailed"
    # The error's own message holds the text, so neither it nor a traceback is logged
    assert "Alice" not in str(mock_logger.mock_calls)
    mock_logger.exception.assert_not_called()


def test_one_failed_chunk_hides_the_whole_text():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    client = _fake_comprehend(fail_on_call=2)
    with patch("utils.get_comprehend_client", return_value=client), patch("utils.metrics"):
        assert scrub_pii("a" * 60_000) == "[SCRUB_FAILED]"


def test_a_response_without_entities_is_a_failure():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    with patch("utils.get_comprehend_client") as mock_client, patch("utils.metrics"):
        mock_client.return_value.detect_pii_entities.return_value = {}
        assert scrub_pii("My name is Alice") == "[SCRUB_FAILED]"


def test_personal_data_after_the_first_100_000_characters_is_scrubbed():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = "x " * 60_000 + "john@example.com" + " y" * 100
    with patch("utils.get_comprehend_client", return_value=_fake_comprehend(("EMAIL", "john@example.com"))):
        result = scrub_pii(text)
    assert result == text.replace("john@example.com", "[REDACTED:EMAIL]")


@pytest.mark.parametrize("character", ["é", "語", "😀"])
def test_every_call_is_within_the_byte_limit_whatever_the_characters(character):
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = character * 50_000 + "Alice"
    client = _fake_comprehend(("NAME", "Alice"))
    with patch("utils.get_comprehend_client", return_value=client):
        assert scrub_pii(text) == character * 50_000 + "[REDACTED:NAME]"
    assert client.detect_pii_entities.call_count == 3


@pytest.mark.parametrize("length", [23_999, 24_000, 24_001, 47_500, 47_501])
def test_text_around_the_chunk_size_comes_back_unchanged(length):
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = ("abcdefghij" * 5_000)[:length]
    with patch("utils.get_comprehend_client", return_value=_fake_comprehend()):
        assert scrub_pii(text) == text


# Around both ends of the overlap between the first two chunks (23,500 to 24,000)
@pytest.mark.parametrize("begin", [23_490, 23_500, 23_700, 23_990, 24_000])
def test_personal_data_across_a_join_is_scrubbed_once(begin):
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = "x" * begin + "john@example.com" + "y" * 10_000
    with patch("utils.get_comprehend_client", return_value=_fake_comprehend(("EMAIL", "john@example.com"))):
        assert scrub_pii(text) == text.replace("john@example.com", "[REDACTED:EMAIL]")


def test_overlapping_matches_become_one_with_the_longest_ones_type():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = "Write to john@example.com today"
    with patch("utils.get_comprehend_client") as mock_client:
        mock_client.return_value.detect_pii_entities.return_value = _comprehend_response(
            ("USERNAME", 9, 13), ("EMAIL", 9, 25), ("URL", 14, 25))
        assert scrub_pii(text) == "Write to [REDACTED:EMAIL] today"


def test_scrub_pii_empty_string():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    assert scrub_pii("") == ""

# ── write_audit_record PII branch ─────────────────────────────────────────────

def test_write_audit_record_scrubs_when_enabled():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import write_audit_record
    fake_response = _comprehend_response(("EMAIL", 12, 28))
    stored = {}

    def fake_put(Item):
        stored.update(Item)

    mock_table = MagicMock()
    mock_table.put_item.side_effect = fake_put

    with patch("utils.get_dynamodb_resource") as mock_db, \
         patch("utils.get_comprehend_client") as mock_comp:
        mock_db.return_value.Table.return_value = mock_table
        mock_comp.return_value.detect_pii_entities.return_value = fake_response
        write_audit_record({
            "requestId": "r1",
            "query":  "My email is john@example.com",
            "answer": "My email is john@example.com",
        })

    assert "john@example.com" not in stored.get("query", "")
    assert "john@example.com" not in stored.get("answer", "")

def test_write_audit_record_is_still_written_without_the_text_when_scrubbing_fails():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import write_audit_record
    with patch("utils.get_dynamodb_resource") as mock_db, patch("utils.metrics"), \
         patch("utils.get_comprehend_client", return_value=_fake_comprehend(fail_on_call=1)):
        put_item = mock_db.return_value.Table.return_value.put_item
        write_audit_record({"requestId": "r3", "query": "My name is Alice", "answer": "Hello Bob"})
    item = put_item.call_args.kwargs["Item"]
    # The question failed and the answer didn't: each field is handled on its own
    assert (item["requestId"], item["query"], item["answer"]) == ("r3", "[SCRUB_FAILED]", "Hello Bob")


def test_write_audit_record_no_scrubbing_when_disabled():
    os.environ["ENABLE_PII_SCRUBBING"] = "false"
    from utils import write_audit_record
    stored = {}

    def fake_put(Item):
        stored.update(Item)

    mock_table = MagicMock()
    mock_table.put_item.side_effect = fake_put

    with patch("utils.get_dynamodb_resource") as mock_db, \
         patch("utils.get_comprehend_client") as mock_comp:
        mock_db.return_value.Table.return_value = mock_table
        write_audit_record({
            "requestId": "r2",
            "query":  "My name is Alice",
            "answer": "Hello Alice",
        })
        mock_comp.assert_not_called()

    assert stored["query"] == "My name is Alice"
    assert stored["answer"] == "Hello Alice"
