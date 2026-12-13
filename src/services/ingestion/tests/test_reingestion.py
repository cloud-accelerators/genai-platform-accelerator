"""Unit tests for deleting a document's old chunks when it's uploaded again."""

import os
from unittest.mock import MagicMock

os.environ.update({
    "INGESTION_TABLE":              "accelerator-ingestion",
    "USE_CASE_REGISTRY_TABLE":      "accelerator-use-case-registry",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})

OLD_KEYS = [f"doc-{i}" for i in range(7)]


def test_s3vectors_deletes_the_previous_versions_chunks(monkeypatch):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    calls = []
    table = MagicMock()
    table.get_item.side_effect = lambda **kw: calls.append("get_item") or {
        "Item": {"knowledgeIndexName": "hr-index", "chunkKeys": OLD_KEYS}}
    table.put_item.side_effect = lambda **kw: calls.append("put_item")
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)
    monkeypatch.setattr(handler, "extract_text", lambda key, bucket, time_left_ms=None: "A short new version of the policy.")
    monkeypatch.setattr(handler, "get_embedding", lambda text, purpose="query": [0.1] * 4)
    store = MagicMock()
    store.delete_by_document.return_value = len(OLD_KEYS)
    monkeypatch.setattr(handler, "get_vector_store", lambda backend=None: store)

    handler.ingest_document("bucket", "documents/hr/policy.txt")

    # The old keys must be read before put_item replaces the record that holds them
    assert calls.index("get_item", 1) < calls.index("put_item")
    assert store.delete_by_document.call_args.kwargs["chunk_keys"] == OLD_KEYS


def test_the_record_names_who_uploaded_the_document(monkeypatch):
    # The documents API signs the uploader into the upload URL as S3 metadata
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    table = MagicMock()
    table.get_item.return_value = {"Item": {"knowledgeIndexName": "hr-index"}}
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    s3 = MagicMock()
    s3.head_object.return_value = {"ETag": '"abc"', "Metadata": {"uploaded-by": "Ana%20G%C3%B3mez"}}
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)
    monkeypatch.setattr(handler, "get_s3_client", lambda: s3)
    monkeypatch.setattr(handler, "extract_text", lambda key, bucket, time_left_ms=None: "A short policy.")
    monkeypatch.setattr(handler, "get_embedding", lambda text, purpose="query": [0.1] * 4)
    monkeypatch.setattr(handler, "get_vector_store", lambda backend=None: MagicMock())

    handler.ingest_document("bucket", "documents/hr/policy.txt")

    record = table.put_item.call_args_list[0].kwargs["Item"]
    assert record["uploadedBy"] == "Ana Gómez"
    assert record["sourceETag"] == '"abc"'


def test_complete_only_once_searches_find_every_passage(monkeypatch):
    # OpenSearch Serverless shows a write only after the index refreshes, so a
    # question straight after ingestion, or a delete, would miss the passages
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "opensearch")
    table = MagicMock()
    table.get_item.return_value = {"Item": {"knowledgeIndexName": "hr-index"}}
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)
    monkeypatch.setattr(handler, "extract_text", lambda key, bucket, time_left_ms=None: "A short policy.")
    monkeypatch.setattr(handler, "get_embedding", lambda text, purpose="query": [0.1] * 4)
    store = MagicMock()
    store.delete_by_document.return_value = 2
    order = MagicMock()
    order.attach_mock(store.delete_by_document, "delete")
    order.attach_mock(store.wait_until_counted, "wait")
    order.attach_mock(store.index_chunk, "index")
    table.update_item.side_effect = lambda **kw: order.mark(kw["ExpressionAttributeValues"].get(":done"))
    monkeypatch.setattr(handler, "get_vector_store", lambda backend=None: store)

    result = handler.ingest_document("bucket", "documents/hr/policy.txt")

    names = [c[0] for c in order.mock_calls]
    # The old passages are gone from searches before the new ones are written,
    # and the new ones are all found before the record says COMPLETE
    assert names[:3] == ["delete", "wait", "index"]
    waits = [c.args for c in order.mock_calls if c[0] == "wait"]
    assert waits == [("hr-index", result["documentId"], 0), ("hr-index", result["documentId"], result["chunksIndexed"])]
    assert names.index("mark") > max(i for i, n in enumerate(names) if n == "wait")
    assert ("mark", ("COMPLETE",)) in [(c[0], c.args) for c in order.mock_calls]
