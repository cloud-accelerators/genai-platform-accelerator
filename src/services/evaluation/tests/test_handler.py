"""Unit tests for RAGAS-style Evaluation Lambda."""

import json
import os
from io import BytesIO
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError


def _ctx():
    return MagicMock()

os.environ.update({
    "KNOWLEDGE_BUCKET":            "accelerator-knowledge-test",
    "EVAL_DATASET_S3_KEY":         "eval/golden-dataset.jsonl",
    "BEDROCK_MODEL_ID":            "anthropic.claude-3-haiku-20240307-v1:0",
    "JUDGE_MODEL_ID":              "anthropic.claude-3-haiku-20240307-v1:0",
    "ALERT_TOPIC_ARN":             "arn:aws:sns:eu-west-1:123456789012:accelerator-alerts",
    "METRICS_TABLE":               "accelerator-metrics",
    "POWERTOOLS_SERVICE_NAME":     "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE":"GenAIAccelerator",
    "ENVIRONMENT":                 "test",
    "EVAL_THRESHOLDS":             json.dumps({"faithfulness": 0.75, "answer_relevancy": 0.45,
                                               "context_precision": 0.65, "context_recall": 0.65}),
})

GOLDEN_ITEM = {
    "question":    "What is the annual leave entitlement?",
    "ground_truth":"Employees receive 25 days of annual leave per year.",
    "contexts":    ["Annual leave policy: employees are entitled to 25 days per year."],
    "answer":      "Employees receive 25 days annual leave.",
}

GOLDEN_JSONL = (json.dumps(GOLDEN_ITEM) + "\n").encode()

def test_returns_skipped_when_dataset_not_found():
    import handler
    s3 = MagicMock()
    s3.get_object.side_effect = ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": "Not found"}}, "GetObject"
    )
    with patch("handler.get_s3_client", return_value=s3):
        result = handler.handler({"useCaseId": "hr-assistant"}, _ctx())
    assert result["status"] == "skipped"

def test_score_faithfulness_returns_float():
    import handler
    with patch("handler.invoke_model") as mock_model:
        mock_model.return_value = {
            "content": json.dumps({"total_claims": 2, "supported_claims": 2, "unsupported": []})
        }
        score = handler.score_faithfulness("q", "a", ["context"])
    assert score == 1.0

def test_score_faithfulness_returns_zero_on_exception():
    import handler
    with patch("handler.invoke_model", side_effect=Exception("Bedrock error")):
        score = handler.score_faithfulness("q", "a", ["ctx"])
    assert score == 0.0

def test_score_context_precision_empty_contexts():
    import handler
    assert handler.score_context_precision("q", "a", [], "gt") == 0.0

def test_score_context_precision_all_relevant():
    import handler
    with patch("handler.invoke_model") as mock_model:
        mock_model.return_value = {"content": "yes"}
        score = handler.score_context_precision("q", "a", ["ctx1", "ctx2"], "gt")
    assert score == 1.0

def test_score_context_recall_calculates_fraction():
    import handler
    with patch("handler.invoke_model") as mock_model:
        mock_model.return_value = {
            "content": json.dumps({"total_claims": 4, "claims_in_context": 3})
        }
        score = handler.score_context_recall("q", "gt", ["ctx"])
    assert score == 0.75

def test_run_evaluation_aggregates_scores():
    import handler
    with patch("handler.score_faithfulness", return_value=0.9), \
         patch("handler.score_answer_relevancy", return_value=0.85), \
         patch("handler.score_context_precision", return_value=0.8), \
         patch("handler.score_context_recall", return_value=0.75):
        scores = handler.run_evaluation([GOLDEN_ITEM], "hr-assistant")
    assert scores["faithfulness"] == 0.9
    assert scores["answer_relevancy"] == 0.85

def test_handler_sends_alert_when_metric_below_threshold():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(GOLDEN_JSONL)}
    sns = MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.score_faithfulness", return_value=0.4), \
         patch("handler.score_answer_relevancy", return_value=0.4), \
         patch("handler.score_context_precision", return_value=0.4), \
         patch("handler.score_context_recall", return_value=0.4), \
         patch("handler.get_sns_client", return_value=sns), \
         patch("boto3.client", return_value=MagicMock()):
        result = handler.handler({"useCaseId": "hr-assistant"}, _ctx())
    assert len(result["ragasAlerts"]) > 0
    sns.publish.assert_called_once()

def test_handler_does_not_alert_when_all_metrics_pass():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(GOLDEN_JSONL)}
    sns = MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.score_faithfulness", return_value=0.9), \
         patch("handler.score_answer_relevancy", return_value=0.9), \
         patch("handler.score_context_precision", return_value=0.9), \
         patch("handler.score_context_recall", return_value=0.9), \
         patch("handler.get_sns_client", return_value=sns), \
         patch("boto3.client", return_value=MagicMock()):
        result = handler.handler({"useCaseId": "hr-assistant"}, _ctx())
    assert result["ragasAlerts"] == []
    sns.publish.assert_not_called()


def test_handler_publishes_scores_per_use_case_and_per_environment():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(GOLDEN_JSONL)}
    cw = MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.score_faithfulness", return_value=0.8), \
         patch("handler.score_answer_relevancy", return_value=0.8), \
         patch("handler.score_context_precision", return_value=0.8), \
         patch("handler.score_context_recall", return_value=0.8), \
         patch("handler.get_sns_client", return_value=MagicMock()), \
         patch("boto3.client", return_value=cw):
        handler.handler({"useCaseId": "hr-assistant"}, _ctx())

    data = [d for call in cw.put_metric_data.call_args_list
            for d in call.kwargs["MetricData"] if d["MetricName"] == "Faithfulness"]
    # 0–1, like the alarm thresholds
    assert {d["Value"] for d in data} == {0.8}
    assert sorted(len(d["Dimensions"]) for d in data) == [1, 2]
    assert [d["Dimensions"] for d in data if len(d["Dimensions"]) == 1] == [
        [{"Name": "Environment", "Value": "test"}]]


# ── Bedrock evaluation job names ─────────────────────────────────────────────

def test_eval_names_start_with_the_resource_prefix(monkeypatch):
    from handler import _bedrock_eval_names
    monkeypatch.setenv("RESOURCE_PREFIX", "genai-sandbox")
    job, dataset = _bedrock_eval_names("hr-assistant", "202611051200")
    assert job == "genai-sandbox-eval-hr-assistant-202611051200"
    assert dataset == "genai-sandbox-hr-assistant"


def test_eval_job_name_fits_bedrock_limits_for_any_use_case_id(monkeypatch):
    import re

    from handler import _bedrock_eval_names
    monkeypatch.setenv("RESOURCE_PREFIX", "genai-accelerator")
    job, dataset = _bedrock_eval_names("Contract_Review-" + "x" * 80, "202611051200")
    assert len(job) <= 63 and len(dataset) <= 63
    assert re.fullmatch(r"[a-z0-9](-*[a-z0-9]){0,62}", job)
    assert job.endswith("-202611051200")
