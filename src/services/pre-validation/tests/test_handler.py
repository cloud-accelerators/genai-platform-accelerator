"""Unit tests for pre-validation Lambda."""

import os
from unittest.mock import MagicMock

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",     "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE","GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",          "amazon.titan-embed-text-v2:0")

def test_rejects_empty_query(monkeypatch):
    import handler
    monkeypatch.setattr("handler.comprehend", MagicMock())
    result = handler.validate_text("")
    assert result["valid"] is False
    assert result["reason"] == "too_short"

def test_rejects_too_short(monkeypatch):
    import handler
    monkeypatch.setattr("handler.comprehend", MagicMock())
    result = handler.validate_text("hi")
    assert result["valid"] is False

def test_rejects_too_long(monkeypatch):
    import handler
    monkeypatch.setattr("handler.comprehend", MagicMock())
    result = handler.validate_text("x " * 6000)
    assert result["valid"] is False
    assert result["reason"] == "too_long"

def test_passes_normal_english(monkeypatch):
    import handler
    mock_comprehend = MagicMock()
    mock_comprehend.detect_dominant_language.return_value = {
        "Languages": [{"LanguageCode": "en", "Score": 0.99}]
    }
    mock_comprehend.detect_pii_entities.return_value = {"Entities": []}
    monkeypatch.setattr("handler.comprehend", mock_comprehend)
    result = handler.validate_text("What is the holiday policy?")
    assert result["valid"] is True

def test_blocks_high_risk_pii(monkeypatch):
    import handler
    mock_comprehend = MagicMock()
    mock_comprehend.detect_dominant_language.return_value = {
        "Languages": [{"LanguageCode": "en", "Score": 0.99}]
    }
    mock_comprehend.detect_pii_entities.return_value = {"Entities": [
        {"Type": "CREDIT_DEBIT_CARD_NUMBER", "Score": 0.99}
    ]}
    monkeypatch.setattr("handler.comprehend", mock_comprehend)
    result = handler.validate_text("My card number is 4111111111111111")
    assert result["valid"] is False
    assert result["reason"] == "pii_detected"
