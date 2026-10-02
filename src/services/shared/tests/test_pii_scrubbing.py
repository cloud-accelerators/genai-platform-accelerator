"""Unit tests for scrub_pii() and write_audit_record() PII branch."""

import os
from unittest.mock import MagicMock, patch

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

def test_scrub_pii_fails_open_on_comprehend_error():
    os.environ["ENABLE_PII_SCRUBBING"] = "true"
    from utils import scrub_pii
    text = "My name is Alice"
    with patch("utils.get_comprehend_client") as mock_client:
        mock_client.return_value.detect_pii_entities.side_effect = Exception("throttled")
        result = scrub_pii(text)
    # Must return original text — not raise, not return empty string
    assert result == text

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
