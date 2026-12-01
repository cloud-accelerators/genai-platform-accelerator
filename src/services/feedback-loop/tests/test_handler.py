"""Unit tests for Feedback Loop Lambda."""

import json
import os
from io import BytesIO
from unittest.mock import MagicMock, patch


def _ctx():
    return MagicMock()

os.environ.update({
    "HITL_TABLE":                  "accelerator-hitl-queue",
    "FEEDBACK_BUCKET":             "accelerator-feedback-test",
    "USE_CASE_REGISTRY_TABLE":     "accelerator-use-case-registry",
    "METRICS_TABLE":               "accelerator-metrics",
    "POWERTOOLS_SERVICE_NAME":     "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE":"GenAIAccelerator",
})

CORRECTION = {
    "reviewId":        "rev-001",
    "knowledgeQuestion": "What is the annual leave policy?",
    "correctedAnswer": "Employees are entitled to 25 days per year.",
    "sources":         ["hr-policy-v4.pdf"],
    "reviewerNotes":   "Updated to reflect 2024 policy.",
    "reviewedBy":      "reviewer-1",
    "reviewedAt":      "2026-01-15T12:00:00Z",
}

def _store(side_effect=None) -> MagicMock:
    store = MagicMock()
    store.index_chunk.side_effect = side_effect
    return store

def _s3_event(bucket: str, key: str) -> dict:
    return {"Records": [{"s3": {"bucket": {"name": bucket}, "object": {"key": key}}}]}

def test_processes_single_s3_record():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(CORRECTION).encode())}
    dynamo = MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding", return_value=[0.1] * 1536), \
         patch("handler.get_vector_store", return_value=_store()) as mock_vs:
        result = handler.handler(_s3_event("accelerator-feedback-test", "corrections/rev-001.json"), _ctx())
    assert result["processed"] == 1
    mock_vs.return_value.index_chunk.assert_called_once()

def test_indexes_correction_with_correct_doc_id():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(CORRECTION).encode())}
    dynamo = MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding", return_value=[0.1] * 1536), \
         patch("handler.get_vector_store", return_value=_store()) as mock_vs:
        handler.handler(_s3_event("b", "corrections/rev-001.json"), _ctx())
    _, doc_id, document = mock_vs.return_value.index_chunk.call_args.args
    assert doc_id == "correction-rev-001"
    assert document["isCorrected"] is True

def test_a_correction_without_a_general_question_is_never_indexed_or_embedded():
    # Saved before general questions, so it can hold the asker's own. Its file is
    # processed again when its use case moves to another index
    import handler
    old = {"reviewId": "rev-001", "useCaseId": "hr", "correctedAnswer": "25 days.",
           "originalQuery": "I'm Anna Fairweather. How much leave do I get?"}
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(old).encode())}
    dynamo = MagicMock()
    dynamo.Table.return_value.get_item.return_value = {"Item": {"vectorStoreBackend": "bedrock-kb"}}
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding") as embed, patch("handler.get_vector_store") as store, \
         patch("handler.logger") as logger, patch.object(handler.metrics, "add_metric") as metric:
        result = handler.handler(_s3_event("b", "corrections/rev-001.json"), _ctx())
    assert result["processed"] == 0
    embed.assert_not_called()
    store.assert_not_called()
    s3.put_object.assert_not_called()
    assert metric.call_args.args[0] == "CorrectionsSkipped"
    assert "Anna" not in str(logger.mock_calls)


def test_marks_hitl_item_as_resolved():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(CORRECTION).encode())}
    dynamo = MagicMock()
    table  = MagicMock()
    dynamo.Table.return_value = table
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding", return_value=[0.1] * 1536), \
         patch("handler.get_vector_store", return_value=_store()):
        handler.handler(_s3_event("b", "corrections/rev-001.json"), _ctx())
    update_kwargs = table.update_item.call_args.kwargs
    assert update_kwargs["ExpressionAttributeValues"][":resolved"] == "RESOLVED"

def test_index_error_does_not_abort_processing():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(CORRECTION).encode())}
    dynamo = MagicMock()
    table  = MagicMock()
    dynamo.Table.return_value = table
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding", return_value=[0.1] * 1536), \
         patch("handler.get_vector_store", return_value=_store(side_effect=Exception("Connection refused"))):
        result = handler.handler(_s3_event("b", "corrections/rev-001.json"), _ctx())
    assert result["processed"] == 1
    table.update_item.assert_called_once()

def test_processes_multiple_records():
    import handler
    correction2 = {**CORRECTION, "reviewId": "rev-002"}
    s3 = MagicMock()
    s3.get_object.side_effect = lambda Bucket, Key: {
        "Body": BytesIO(json.dumps(CORRECTION if "rev-001" in Key else correction2).encode())
    }
    dynamo = MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding", return_value=[0.1] * 1536), \
         patch("handler.get_vector_store", return_value=_store()):
        result = handler.handler({"Records": [
            {"s3": {"bucket": {"name": "b"}, "object": {"key": "corrections/rev-001.json"}}},
            {"s3": {"bucket": {"name": "b"}, "object": {"key": "corrections/rev-002.json"}}},
        ]}, _ctx())
    assert result["processed"] == 2

def _sqs_event(*s3_events: dict) -> dict:
    return {"Records": [{"messageId": f"m{i}", "body": json.dumps(e)} for i, e in enumerate(s3_events)]}

def test_processes_sqs_wrapped_s3_event():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(CORRECTION).encode())}
    dynamo = MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding", return_value=[0.1] * 1536), \
         patch("handler.get_vector_store", return_value=_store()) as mock_vs:
        result = handler.handler(_sqs_event(_s3_event("b", "corrections/rev-001.json")), _ctx())
    assert result["processed"] == 1
    s3.get_object.assert_called_once_with(Bucket="b", Key="corrections/rev-001.json")
    assert mock_vs.return_value.index_chunk.call_args.args[1] == "correction-rev-001"

def test_skips_s3_test_event_from_sqs():
    import handler
    s3 = MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=MagicMock()):
        result = handler.handler(_sqs_event({"Service": "Amazon S3", "Event": "s3:TestEvent"}), _ctx())
    assert result["processed"] == 0
    s3.get_object.assert_not_called()


def _run_with_registry(correction: dict, registry_item: dict | None = None, registry_error: bool = False):
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(correction).encode())}
    dynamo = MagicMock()
    registry = MagicMock()
    if registry_error:
        registry.get_item.side_effect = Exception("AccessDenied")
    else:
        registry.get_item.return_value = {"Item": registry_item} if registry_item else {}
    dynamo.Table.side_effect = lambda name: registry if name == "accelerator-use-case-registry" else MagicMock()
    store = _store()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding", return_value=[0.1] * 1024), \
         patch("handler.get_vector_store", return_value=store):
        handler.handler(_s3_event("b", "corrections/rev-001.json"), _ctx())
    return store.index_chunk.call_args.args

def test_indexes_into_use_case_knowledge_index():
    index_name, _, document = _run_with_registry(
        {**CORRECTION, "useCaseId": "hr-assistant"}, {"useCaseId": "hr-assistant", "knowledgeIndexName": "hr-policies"},
    )
    assert index_name == "hr-policies"
    assert document["useCaseId"] == "hr-assistant"
    assert document["documentId"] == "correction-rev-001"

def test_default_index_when_correction_has_no_use_case():
    index_name, _, _ = _run_with_registry(CORRECTION)
    assert index_name == "accelerator-knowledge"

def test_use_case_on_bedrock_kb_in_an_s3vectors_deployment_saves_a_document(monkeypatch):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    monkeypatch.setenv("KNOWLEDGE_BUCKET", "accelerator-knowledge-test")
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(
        {**CORRECTION, "useCaseId": "hr-assistant"}).encode())}
    registry = MagicMock()
    registry.get_item.return_value = {"Item": {"useCaseId": "hr-assistant",
                                               "vectorStoreBackend": "bedrock-kb"}}
    dynamo = MagicMock()
    dynamo.Table.side_effect = lambda name: registry if name == "accelerator-use-case-registry" else MagicMock()
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding") as mock_embed, \
         patch("handler.get_vector_store") as mock_vs:
        handler.handler(_s3_event("b", "corrections/rev-001.json"), _ctx())

    assert s3.put_object.call_args.kwargs["Key"] == "documents/hr-assistant/corrections/correction-rev-001.txt"
    mock_embed.assert_not_called()
    mock_vs.assert_not_called()

def test_use_case_index_when_registry_lookup_fails():
    index_name, _, _ = _run_with_registry({**CORRECTION, "useCaseId": "hr-assistant"}, registry_error=True)
    assert index_name == "hr-assistant"

def test_embedding_failure_propagates_for_sqs_retry():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(CORRECTION).encode())}
    table = MagicMock()
    dynamo = MagicMock()
    dynamo.Table.return_value = table
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding", side_effect=Exception("ThrottlingException")), \
         patch("handler.get_vector_store", return_value=_store()):
        try:
            handler.handler(_s3_event("b", "corrections/rev-001.json"), _ctx())
            raised = False
        except Exception:
            raised = True
    assert raised
    table.update_item.assert_not_called()

def test_bedrock_kb_saves_correction_as_a_document_for_ingestion(monkeypatch):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "bedrock-kb")
    monkeypatch.setenv("KNOWLEDGE_BUCKET", "accelerator-knowledge-test")
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(
        {**CORRECTION, "useCaseId": "hr-assistant"}).encode())}
    table = MagicMock()
    table.get_item.return_value = {}   # no registry entry: the deployment's backend applies
    dynamo = MagicMock()
    dynamo.Table.return_value = table
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=dynamo), \
         patch("handler.get_embedding") as mock_embed, \
         patch("handler.get_vector_store") as mock_vs:
        result = handler.handler(_s3_event("b", "corrections/rev-001.json"), _ctx())

    put = s3.put_object.call_args.kwargs
    assert put["Bucket"] == "accelerator-knowledge-test"
    # Under the use case's documents/ prefix, so ingestion syncs it with the right index
    assert put["Key"] == "documents/hr-assistant/corrections/correction-rev-001.txt"
    assert b"25 days per year" in put["Body"]
    mock_embed.assert_not_called()
    mock_vs.assert_not_called()
    table.update_item.assert_called_once()
    assert result["processed"] == 1


def test_a_reviewed_answer_is_indexed_under_a_readable_source_name():
    import handler
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": BytesIO(json.dumps(CORRECTION).encode())}
    with patch("handler.get_s3_client", return_value=s3), \
         patch("handler.get_dynamodb_resource", return_value=MagicMock()), \
         patch("handler.get_embedding", return_value=[0.1] * 1536), \
         patch("handler.get_vector_store", return_value=_store()) as mock_vs:
        handler.handler(_sqs_event(_s3_event("b", "corrections/rev-001.json")), _ctx())
    document = mock_vs.return_value.index_chunk.call_args.args[2]
    assert document["source"] == "Reviewed answer: What is the annual leave policy?"
    # The review stays traceable
    assert document["reviewId"] == "rev-001"
    assert document["documentId"] == "correction-rev-001"
