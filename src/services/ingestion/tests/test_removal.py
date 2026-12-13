"""Unit tests for removing a deleted document's chunks, and for handling S3 events out of order."""

import os
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

os.environ.update({
    "INGESTION_TABLE":              "accelerator-ingestion",
    "USE_CASE_REGISTRY_TABLE":      "accelerator-use-case-registry",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})

BUCKET = "accelerator-knowledge-test"
KEY    = "documents/hr-assistant/leave policy.txt"
KEYS   = [f"doc-{i}" for i in range(3)]


def _missing() -> ClientError:
    return ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")


@pytest.fixture
def env(monkeypatch):
    """The handler with S3, DynamoDB and the vector store mocked; the object is deleted."""
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    s3 = MagicMock()
    s3.head_object.side_effect = _missing()
    monkeypatch.setattr(handler, "get_s3_client", lambda: s3)
    table = MagicMock()
    table.get_item.return_value = {"Item": {
        "indexName": "hr-index", "vectorBackend": "s3vectors", "chunkKeys": KEYS}}
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)
    store = MagicMock()
    store.delete_by_document.return_value = len(KEYS)
    backends = []
    monkeypatch.setattr(handler, "get_vector_store", lambda backend=None: backends.append(backend) or store)
    return handler, s3, table, store, backends


def _status_updates(table: MagicMock) -> list[dict]:
    return [c.kwargs for c in table.update_item.call_args_list]


def test_deletes_the_recorded_chunks_and_marks_the_record_deleted(env):
    handler, _, table, store, backends = env

    result = handler.remove_document(BUCKET, KEY)

    assert backends == ["s3vectors"]
    store.delete_by_document.assert_called_once_with("hr-index", result["documentId"], chunk_keys=KEYS)
    update = _status_updates(table)[-1]
    assert update["ExpressionAttributeValues"][":s"] == "DELETED"
    assert update["ExpressionAttributeValues"][":chunksDeleted"] == len(KEYS)
    # Never recreates a record that a clean-up has deleted
    assert update["ConditionExpression"] == "attribute_exists(documentId)"
    assert result == {"documentId": result["documentId"], "status": "DELETED", "chunksDeleted": 3}


def test_deleted_only_once_searches_no_longer_find_it(env):
    # OpenSearch Serverless shows a delete only after the index refreshes
    handler, _, table, store, _ = env
    order = MagicMock()
    order.attach_mock(store.delete_by_document, "delete")
    order.attach_mock(store.wait_until_counted, "wait")
    table.update_item.side_effect = lambda **kw: order.mark()

    result = handler.remove_document(BUCKET, KEY)

    assert [c[0] for c in order.mock_calls] == ["delete", "wait", "mark"]
    assert order.mock_calls[1].args == ("hr-index", result["documentId"], 0)


def test_uses_the_index_the_chunks_are_in_even_if_the_use_case_changed(env, monkeypatch):
    handler, _, _, store, backends = env
    table = MagicMock()
    table.get_item.side_effect = lambda Key: (
        {"Item": {"knowledgeIndexName": "new-index", "vectorStoreBackend": "opensearch"}}
        if "useCaseId" in Key else
        {"Item": {"indexName": "old-index", "vectorBackend": "s3vectors"}})
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)

    handler.remove_document(BUCKET, KEY)

    assert backends == ["s3vectors"]
    assert store.delete_by_document.call_args.args[0] == "old-index"


def test_without_a_record_falls_back_to_the_use_case_and_a_query(env, monkeypatch):
    handler, _, _, store, backends = env
    table = MagicMock()
    table.get_item.side_effect = lambda Key: (
        {"Item": {"knowledgeIndexName": "hr-index", "vectorStoreBackend": "opensearch"}}
        if "useCaseId" in Key else {})
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)

    handler.remove_document(BUCKET, KEY)

    assert backends == ["opensearch"]
    store.delete_by_document.assert_called_once()
    assert store.delete_by_document.call_args.args[0] == "hr-index"
    assert store.delete_by_document.call_args.kwargs["chunk_keys"] is None


def test_a_record_already_cleaned_up_is_not_recreated(env):
    handler, _, table, _, _ = env
    table.update_item.side_effect = ClientError(
        {"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

    assert handler.remove_document(BUCKET, KEY)["status"] == "DELETED"


def test_skips_a_document_that_exists_again(env):
    # Uploaded again before the delete event was handled, or only an old version was deleted
    handler, s3, table, store, _ = env
    s3.head_object.side_effect = None

    assert handler.remove_document(BUCKET, KEY)["status"] == "SKIPPED"
    store.delete_by_document.assert_not_called()
    table.update_item.assert_not_called()


def test_a_failed_delete_raises_so_sqs_retries(env):
    handler, _, table, store, _ = env
    store.delete_by_document.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException"}}, "DeleteVectors")

    with pytest.raises(ClientError):
        handler.remove_document(BUCKET, KEY)
    table.update_item.assert_not_called()


def test_other_head_object_errors_raise(env):
    handler, s3, _, store, _ = env
    s3.head_object.side_effect = ClientError({"Error": {"Code": "403"}}, "HeadObject")

    with pytest.raises(ClientError):
        handler.remove_document(BUCKET, KEY)
    store.delete_by_document.assert_not_called()


@pytest.fixture
def bkb(env, monkeypatch):
    """remove_document for a document in the Bedrock Knowledge Base."""
    handler, s3, table, store, _ = env
    table.get_item.return_value = {"Item": {"indexName": "hr-index", "vectorBackend": "bedrock-kb"}}
    monkeypatch.setattr(handler, "BEDROCK_KB_ID", "KB123")
    monkeypatch.setattr(handler, "kb_data_source_id", lambda refresh=False: "DS123")
    monkeypatch.setattr(handler.time, "sleep", lambda s: None)
    client = MagicMock()
    client.start_ingestion_job.return_value = {"ingestionJob": {"ingestionJobId": "job-1", "status": "STARTING"}}
    client.get_ingestion_job.return_value = {"ingestionJob": {"ingestionJobId": "job-1", "status": "COMPLETE"}}
    monkeypatch.setattr(handler, "_get_bedrock_agent_client", lambda: client)
    return handler, s3, table, store, client


def test_knowledge_base_document_loses_its_metadata_and_is_synced_out(bkb):
    handler, s3, table, store, client = bkb

    result = handler.remove_document(BUCKET, KEY)

    s3.delete_object.assert_called_once_with(Bucket=BUCKET, Key=KEY + ".metadata.json")
    client.start_ingestion_job.assert_called_once_with(knowledgeBaseId="KB123", dataSourceId="DS123")
    store.delete_by_document.assert_not_called()
    assert [u["ExpressionAttributeValues"][":s"] for u in _status_updates(table)] == ["DELETING", "DELETED"]
    assert result["status"] == "DELETED"


def test_knowledge_base_sync_still_running_stays_deleting(bkb):
    handler, _, table, _, client = bkb
    remaining = iter([600_000, 30_000])
    client.get_ingestion_job.return_value = {"ingestionJob": {"ingestionJobId": "job-1", "status": "IN_PROGRESS"}}

    result = handler.remove_document(BUCKET, KEY, time_left_ms=lambda: next(remaining))

    assert result["status"] == "DELETING"
    assert [u["ExpressionAttributeValues"][":s"] for u in _status_updates(table)] == ["DELETING"]


def test_knowledge_base_failed_sync_raises(bkb):
    handler, _, _, _, client = bkb
    client.get_ingestion_job.return_value = {"ingestionJob": {
        "ingestionJobId": "job-1", "status": "FAILED", "failureReasons": ["Access denied"]}}

    with pytest.raises(RuntimeError, match="Access denied"):
        handler.remove_document(BUCKET, KEY)


def _event(event_name: str, key: str = "documents/hr-assistant/leave+policy.txt") -> dict:
    return {"Records": [{"eventName": event_name,
                         "s3": {"bucket": {"name": BUCKET}, "object": {"key": key}}}]}


def test_handler_sends_removed_events_to_removal(monkeypatch):
    import handler
    calls = []
    monkeypatch.setattr(handler, "remove_document", lambda b, k, t: calls.append(("remove", k)) or {})
    monkeypatch.setattr(handler, "ingest_document", lambda b, k, t: calls.append(("ingest", k)) or {})

    handler.handler(_event("ObjectRemoved:Delete"), MagicMock())
    handler.handler(_event("ObjectRemoved:DeleteMarkerCreated"), MagicMock())

    assert calls == [("remove", "documents/hr-assistant/leave policy.txt")] * 2


def test_handler_skips_an_upload_deleted_since(monkeypatch):
    # The removal event, handled first or next, cleans up
    import handler
    ingested = []
    monkeypatch.setattr(handler, "object_exists", lambda b, k: False)
    monkeypatch.setattr(handler, "ingest_document", lambda b, k, t: ingested.append(k) or {})

    result = handler.handler(_event("ObjectCreated:Put"), MagicMock())

    assert ingested == []
    assert result["processed"] == 0


# ── Files outside a use case's folder ────────────────────────────────────────

def test_a_file_outside_a_use_case_folder_is_skipped_not_indexed(env):
    handler, _, table, store, _ = env
    result = handler.ingest_document(BUCKET, "documents/leave policy.txt")
    assert result["status"] == "SKIPPED"
    item = table.put_item.call_args.kwargs["Item"]
    assert item["status"] == "SKIPPED"
    assert "documents/<useCaseId>/" in item["errorMessage"]
    store.index_chunk.assert_not_called()


def test_removing_a_file_outside_a_use_case_folder_touches_no_index(env):
    handler, _, table, store, _ = env
    table.get_item.return_value = {"Item": {"status": "SKIPPED"}}
    result = handler.remove_document(BUCKET, "documents/leave policy.txt")
    assert result == {"documentId": result["documentId"], "status": "DELETED", "chunksDeleted": 0}
    store.delete_by_document.assert_not_called()
