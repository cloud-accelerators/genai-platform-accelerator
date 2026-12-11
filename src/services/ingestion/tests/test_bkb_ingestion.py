"""Unit tests for ingestion with the bedrock-kb backend and S3 event handling."""

import json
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
KEY    = "documents/hr-assistant/leave policy.pdf"


def _conflict() -> ClientError:
    return ClientError({"Error": {"Code": "ConflictException", "Message": "busy"}},
                       "StartIngestionJob")


def _job(status: str, **extra) -> dict:
    return {"ingestionJob": {"ingestionJobId": "job-1", "status": status, **extra}}


@pytest.fixture
def bkb(monkeypatch):
    """The handler in bedrock-kb mode with S3, DynamoDB and Bedrock mocked."""
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "bedrock-kb")
    monkeypatch.setattr(handler, "BEDROCK_KB_ID", "KB123")
    monkeypatch.setattr(handler, "kb_data_source_id", lambda refresh=False: "DS123")
    monkeypatch.setattr(handler.time, "sleep", lambda s: None)

    s3 = MagicMock()
    monkeypatch.setattr(handler, "get_s3_client", lambda: s3)
    table = MagicMock()
    table.get_item.return_value = {"Item": {"knowledgeIndexName": "hr-index"}}
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)
    client = MagicMock()
    client.start_ingestion_job.return_value = _job("STARTING")
    client.get_ingestion_job.return_value = _job("COMPLETE", statistics={})
    monkeypatch.setattr(handler, "_get_bedrock_agent_client", lambda: client)
    return handler, s3, table, client


def _statuses(table: MagicMock) -> list[str]:
    """Status values the ingestion record was set to, in order."""
    return [c.kwargs["ExpressionAttributeValues"][next(
                k for k in c.kwargs["ExpressionAttributeValues"] if k != ":at")]
            for c in table.update_item.call_args_list]


def test_writes_metadata_then_syncs_and_completes(bkb):
    handler, s3, table, client = bkb

    result = handler.ingest_document(BUCKET, KEY)

    put = s3.put_object.call_args.kwargs
    assert put["Key"] == KEY + ".metadata.json"
    assert json.loads(put["Body"]) == {
        "metadataAttributes": {"indexName": "hr-index", "useCaseId": "hr-assistant"}}
    client.start_ingestion_job.assert_called_once_with(knowledgeBaseId="KB123", dataSourceId="DS123")
    assert result["status"] == "COMPLETE"
    assert _statuses(table) == ["SYNCING", "COMPLETE"]


def test_a_replaced_data_source_is_read_again_and_synced(bkb, monkeypatch):
    # A deploy that changes the parser replaces the data source; the warm Lambda still has the old ID
    handler, _, table, client = bkb
    monkeypatch.setattr(handler, "kb_data_source_id", lambda refresh=False: "DS-NEW" if refresh else "DS-OLD")
    gone = ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "no data source"}}, "StartIngestionJob")
    client.start_ingestion_job.side_effect = [gone, _job("STARTING")]

    result = handler.ingest_document(BUCKET, KEY)

    assert [c.kwargs["dataSourceId"] for c in client.start_ingestion_job.call_args_list] == ["DS-OLD", "DS-NEW"]
    assert client.get_ingestion_job.call_args.kwargs["dataSourceId"] == "DS-NEW"
    assert result["status"] == "COMPLETE"


def test_without_a_data_source_nothing_is_written(bkb, monkeypatch):
    handler, s3, _, client = bkb
    monkeypatch.setattr(handler, "kb_data_source_id", lambda refresh=False: "")
    with pytest.raises(ValueError, match="BEDROCK_KB_DATA_SOURCE_PARAMETER"):
        handler.ingest_document(BUCKET, KEY)
    s3.put_object.assert_not_called()
    client.start_ingestion_job.assert_not_called()


def test_unregistered_use_case_folder_uses_an_index_named_after_it(bkb):
    # Documents uploaded before the use case is registered go to its own index,
    # so they're found once it's registered
    handler, s3, table, _ = bkb
    table.get_item.return_value = {}

    handler.ingest_document(BUCKET, KEY)

    meta = json.loads(s3.put_object.call_args.kwargs["Body"])["metadataAttributes"]
    assert meta["indexName"] == "hr-assistant"


def test_use_case_backend_overrides_the_deployment_default(bkb, monkeypatch):
    # An s3vectors deployment, with this one use case on the Knowledge Base
    handler, _, table, client = bkb
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    table.get_item.return_value = {"Item": {"knowledgeIndexName": "hr-index",
                                            "vectorStoreBackend": "bedrock-kb"}}
    store = MagicMock()
    monkeypatch.setattr(handler, "get_vector_store", store)

    result = handler.ingest_document(BUCKET, KEY)

    assert result["strategy"] == "bedrock-kb"
    client.start_ingestion_job.assert_called_once()
    store.assert_not_called()
    assert table.put_item.call_args.kwargs["Item"]["vectorBackend"] == "bedrock-kb"


def test_waits_while_another_sync_runs(bkb):
    handler, _, _, client = bkb
    client.start_ingestion_job.side_effect = [_conflict(), _conflict(), _job("STARTING")]

    result = handler.ingest_document(BUCKET, KEY)

    assert client.start_ingestion_job.call_count == 3
    assert result["status"] == "COMPLETE"


def test_busy_sync_past_the_deadline_is_left_for_sqs_to_retry(bkb):
    handler, _, table, client = bkb
    client.start_ingestion_job.side_effect = _conflict()

    with pytest.raises(handler.BkbSyncBusy):
        handler.ingest_document(BUCKET, KEY, time_left_ms=lambda: 30_000)

    assert _statuses(table) == ["WAITING_FOR_SYNC"]


def test_failed_sync_marks_document_failed_and_raises(bkb):
    handler, _, table, client = bkb
    client.get_ingestion_job.return_value = _job("FAILED", failureReasons=["Access denied"])

    with pytest.raises(RuntimeError, match="Access denied"):
        handler.ingest_document(BUCKET, KEY)

    assert _statuses(table)[-1] == "FAILED"
    # When it failed, so a caller waiting for the document knows it's finished
    failed = table.update_item.call_args_list[-1].kwargs
    assert "failedAt = :at" in failed["UpdateExpression"]
    assert failed["ExpressionAttributeValues"][":at"]


def test_sync_still_running_at_the_deadline_stays_syncing(bkb):
    handler, _, table, client = bkb
    remaining = iter([600_000, 30_000])   # one poll, then out of time
    client.get_ingestion_job.return_value = _job("IN_PROGRESS")

    result = handler.ingest_document(BUCKET, KEY, time_left_ms=lambda: next(remaining))

    assert result["status"] == "SYNCING"
    assert _statuses(table) == ["SYNCING"]


def test_handler_skips_metadata_files_and_decodes_keys(monkeypatch):
    import handler
    ingested = []
    monkeypatch.setattr(handler, "ingest_document",
                        lambda bucket, key, time_left_ms: ingested.append(key) or {})
    monkeypatch.setattr(handler, "object_exists", lambda bucket, key: True)
    event = {"Records": [
        {"s3": {"bucket": {"name": BUCKET}, "object": {"key": "documents/hr/leave+policy.pdf"}}},
        {"s3": {"bucket": {"name": BUCKET},
                "object": {"key": "documents/hr/leave+policy.pdf.metadata.json"}}},
    ]}

    result = handler.handler(event, MagicMock())

    assert ingested == ["documents/hr/leave policy.pdf"]
    assert result["processed"] == 1


def test_the_record_names_the_version_it_ingests(bkb):
    # The documents listing matches it against the object's ETag, not the clocks
    handler, s3, table, _ = bkb
    s3.head_object.return_value = {"ETag": '"abc123"'}
    handler.ingest_document(BUCKET, KEY)
    assert table.put_item.call_args_list[0].kwargs["Item"]["sourceETag"] == '"abc123"'
