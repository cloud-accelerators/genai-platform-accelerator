"""Unit tests for pre-validation Lambda."""

import os
from unittest.mock import MagicMock, patch

import pytest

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
    monkeypatch.setattr("handler.find_pii", lambda text: [])
    monkeypatch.setattr("handler.comprehend", mock_comprehend)
    result = handler.validate_text("What is the holiday policy?")
    assert result["valid"] is True

def _validate(monkeypatch, query: str, kind: str, found: str, score: float = 0.99) -> dict:
    """Validate a question, with Comprehend finding `found` as `kind` wherever it is in the text it's given."""
    import handler
    client = MagicMock()
    client.detect_dominant_language.return_value = {"Languages": [{"LanguageCode": "en", "Score": 0.99}]}
    client.detect_pii_entities.side_effect = lambda Text, LanguageCode: {"Entities": [
        {"Type": kind, "Score": score, "BeginOffset": Text.index(found), "EndOffset": Text.index(found) + len(found)}
    ] if found in Text else []}
    monkeypatch.setattr("handler.comprehend", client)
    monkeypatch.setattr("utils.get_comprehend_client", lambda: client)
    return handler.validate_text(query)


@pytest.mark.parametrize("kind", ["CREDIT_DEBIT_NUMBER", "SSN", "PASSPORT_NUMBER"])
@pytest.mark.parametrize("before", [0, 5_100, 9_900], ids=["at the start", "past 5,000 characters", "at the end"])
def test_high_risk_pii_is_refused_anywhere_in_the_question(monkeypatch, kind, before):
    result = _validate(monkeypatch, "x" * before + " It is 4111111111111111", kind, "4111111111111111")
    assert result["valid"] is False and result["reason"] == "pii_detected"
    assert "4111" not in str(result)


@pytest.mark.parametrize("kind, score", [("CREDIT_DEBIT_NUMBER", 0.9), ("NAME", 0.99), ("EMAIL", 0.99)])
def test_less_certain_matches_and_other_personal_details_are_allowed(monkeypatch, kind, score):
    assert _validate(monkeypatch, "My order is 12345678", kind, "12345678", score)["valid"] is True


@pytest.mark.parametrize("setting, refused", [(None, True), ("true", True), ("", True), ("no", True),
                                               ("false", False), ("False", False)])
def test_only_false_turns_the_high_risk_pii_check_off(monkeypatch, setting, refused):
    monkeypatch.delenv("ENABLE_HIGH_RISK_PII_CHECK", raising=False)
    if setting is not None:
        monkeypatch.setenv("ENABLE_HIGH_RISK_PII_CHECK", setting)
    result = _validate(monkeypatch, "It is 4111111111111111", "CREDIT_DEBIT_NUMBER", "4111111111111111")
    assert result["valid"] is not refused


def test_with_the_pii_check_off_comprehend_isnt_asked_but_the_language_is_still_checked(monkeypatch):
    import handler
    monkeypatch.setenv("ENABLE_HIGH_RISK_PII_CHECK", "false")
    client = MagicMock()
    client.detect_dominant_language.return_value = {"Languages": [{"LanguageCode": "ja", "Score": 0.99}]}
    find_pii = MagicMock()
    monkeypatch.setattr("handler.comprehend", client)
    monkeypatch.setattr("handler.find_pii", find_pii)
    assert handler.validate_text("How much leave do I get?")["reason"] == "unsupported_language"
    client.detect_dominant_language.return_value = {"Languages": [{"LanguageCode": "en", "Score": 0.99}]}
    assert handler.validate_text("How much leave do I get?") == {"valid": True}
    find_pii.assert_not_called()


def test_every_type_checked_for_is_one_comprehend_returns():
    """A wrong name never matches and gives no error, so no card number was ever refused."""
    import boto3
    import handler
    model = boto3.client("comprehend", region_name="eu-west-1").meta.service_model
    types = set(model.operation_model("DetectPiiEntities").output_shape.members["Entities"].member.members["Type"].enum)
    assert types >= handler.HIGH_RISK_PII


def _client(language: str = "en", score: float = 0.99) -> MagicMock:
    client = MagicMock()
    client.detect_dominant_language.return_value = {"Languages": [{"LanguageCode": language, "Score": score}]}
    return client


def _ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.function_name = "genai-accelerator-pre-validation"
    return ctx


def test_rejects_a_confidently_unsupported_language(monkeypatch):
    import handler
    monkeypatch.setattr("handler.comprehend", _client("ja", 0.95))
    result = handler.validate_text("休暇の方針は何ですか")
    assert result["valid"] is False
    assert result["reason"] == "unsupported_language"


def test_allows_an_unsupported_language_comprehend_is_unsure_of(monkeypatch):
    import handler
    monkeypatch.setattr("handler.comprehend", _client("ja", 0.6))
    monkeypatch.setattr("handler.find_pii", lambda text: [])
    assert handler.validate_text("休暇 policy please")["valid"] is True


def test_handler_counts_a_rejection(monkeypatch):
    import handler
    monkeypatch.setattr("handler.comprehend", _client())
    with patch.object(handler.metrics, "add_metric") as add_metric:
        result = handler.handler({"query": "hi"}, _ctx())
    assert result["reason"] == "too_short"
    add_metric.assert_called_once_with("PreValidationRejected", handler.MetricUnit.Count, 1)


def test_handler_counts_a_pass(monkeypatch):
    import handler
    monkeypatch.setattr("handler.comprehend", _client())
    monkeypatch.setattr("handler.find_pii", lambda text: [])
    with patch.object(handler.metrics, "add_metric") as add_metric:
        assert handler.handler({"query": "What is the holiday policy?"}, _ctx()) == {"valid": True}
    add_metric.assert_called_once_with("PreValidationPassed", handler.MetricUnit.Count, 1)


@pytest.mark.parametrize(("labels", "valid"), [
    ([{"Name": "Graphic Violence", "ParentName": "Violence"}], False),
    ([{"Name": "Explicit Nudity"}], False),
    ([{"Name": "Smoking", "ParentName": "Drugs & Tobacco"}], True),
    ([], True),
])
def test_image_moderation(monkeypatch, labels, valid):
    import handler
    rekognition = MagicMock()
    rekognition.detect_moderation_labels.return_value = {"ModerationLabels": labels}
    monkeypatch.setattr("handler.rekognition", rekognition)
    assert handler.validate_image(b"img")["valid"] is valid


def test_an_image_that_wont_decode_is_refused(monkeypatch):
    import handler
    monkeypatch.setattr("handler.comprehend", _client())
    monkeypatch.setattr("handler.find_pii", lambda text: [])
    result = handler.handler({"query": "What is in this picture?", "imageBase64": "not base64!"}, _ctx())
    assert result == {"valid": False, "reason": "image_decode_error",
                      "message": "Could not process the provided image."}
