"""Unit tests for the knowledge index Lambda — moving a use case's documents, and finding orphaned indexes."""

import json
import os
from unittest.mock import MagicMock, patch
from urllib.parse import unquote_plus

import boto3
import pytest
from moto import mock_aws

os.environ.update({
    "KNOWLEDGE_BUCKET":             "accelerator-knowledge-test",
    "FEEDBACK_BUCKET":              "accelerator-feedback-test",
    "INGESTION_TABLE":              "accelerator-ingestion",
    "USE_CASE_REGISTRY_TABLE":      "accelerator-use-case-registry",
    "HITL_TABLE":                   "accelerator-hitl-queue",
    "RESOURCE_PREFIX":              "accelerator",
    "S3_VECTOR_BUCKET_NAME":        "accelerator-vectors",
    "VECTOR_STORE_BACKEND":         "s3vectors",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "AWS_DEFAULT_REGION":           "eu-west-1",
    "AWS_REGION":                   "eu-west-1",
    "AWS_ACCESS_KEY_ID":            "testing",
    "AWS_SECRET_ACCESS_KEY":        "testing",
})

TABLES = {
    "accelerator-use-case-registry": "useCaseId",
    "accelerator-hitl-queue":        "reviewId",
    "accelerator-ingestion":         "documentId",
}
KB, FB = os.environ["KNOWLEDGE_BUCKET"], os.environ["FEEDBACK_BUCKET"]


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-knowledge-index"
    return ctx


@pytest.fixture
def aws(monkeypatch):
    with mock_aws():
        ddb = boto3.resource("dynamodb")
        for name, key in TABLES.items():
            ddb.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                             KeySchema=[{"AttributeName": key, "KeyType": "HASH"}],
                             AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"}])
        s3 = boto3.client("s3")
        for bucket in (KB, FB):
            s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": "eu-west-1"})
        sqs = boto3.client("sqs")
        monkeypatch.setenv("INGESTION_QUEUE_URL", sqs.create_queue(QueueName="ingestion")["QueueUrl"])
        monkeypatch.setenv("FEEDBACK_QUEUE_URL", sqs.create_queue(QueueName="feedback")["QueueUrl"])
        topic = boto3.client("sns").create_topic(Name="accelerator-alerts")["TopicArn"]
        monkeypatch.setenv("ALERT_TOPIC_ARN", topic)
        import handler
        handler._sqs = None
        yield {"ddb": ddb, "s3": s3, "sqs": sqs}


def _register(aws, *use_cases):
    table = aws["ddb"].Table("accelerator-use-case-registry")
    for uc in use_cases:
        table.put_item(Item={"runtime": "simple-rag", "active": True, **uc})


def _upload(aws, *keys):
    for key in keys:
        aws["s3"].put_object(Bucket=KB, Key=key, Body=b"text")


def _review(aws, review_id, use_case_id, status="RESOLVED", **fields):
    aws["ddb"].Table("accelerator-hitl-queue").put_item(
        Item={"reviewId": review_id, "useCaseId": use_case_id, "status": status, **fields})
    aws["s3"].put_object(Bucket=FB, Key=f"corrections/{review_id}.json", Body=b"{}")


def _messages(aws, queue: str) -> list[dict]:
    url = os.environ["INGESTION_QUEUE_URL" if queue == "ingestion" else "FEEDBACK_QUEUE_URL"]
    found = []
    while True:
        batch = aws["sqs"].receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", [])
        if not batch:
            return found
        for m in batch:
            record = json.loads(m["Body"])["Records"][0]
            found.append(unquote_plus(record["s3"]["object"]["key"]))
            aws["sqs"].delete_message(QueueUrl=url, ReceiptHandle=m["ReceiptHandle"])


def _move(**job):
    import handler
    with patch("handler.get_vector_store") as factory:
        store = factory.return_value
        store.delete_index.return_value = True
        store.delete_by_document.return_value = 2
        result = handler.handler({"move": {"useCaseId": "legal", "fromIndex": "legal-old", "fromBackend": "s3vectors",
                                           "toIndex": "legal", "toBackend": "s3vectors", **job}}, _ctx())
    return result, store


# ── Moving a use case's documents ────────────────────────────────────────────

def test_a_move_sends_every_document_to_ingestion_and_replays_reviewed_answers(aws):
    _register(aws, {"useCaseId": "legal"})
    _upload(aws, "documents/legal/contract terms.pdf", "documents/legal/sub/notes.txt", "documents/other/x.txt")
    _review(aws, "r1", "legal")
    _review(aws, "r2", "legal", correctionDeletedAt="2026-11-20")   # taken out of use
    _review(aws, "r3", "legal", status="PENDING")
    _review(aws, "r4", "hr")
    result, _ = _move()
    # Keys are URL-encoded as S3 sends them, and ingestion decodes them
    assert sorted(_messages(aws, "ingestion")) == ["documents/legal/contract terms.pdf", "documents/legal/sub/notes.txt"]
    assert _messages(aws, "feedback") == ["corrections/r1.json"]
    assert result["documentsQueued"] == 2 and result["reviewedAnswersQueued"] == 1


def test_an_old_index_no_one_else_uses_is_deleted(aws):
    _register(aws, {"useCaseId": "legal"})
    result, store = _move()
    store.delete_index.assert_called_once_with("legal-old")
    assert result["oldIndex"] == "deleted"


def test_an_old_index_another_use_case_uses_keeps_its_documents(aws):
    _register(aws, {"useCaseId": "legal"}, {"useCaseId": "contracts", "knowledgeIndexName": "legal-old"})
    aws["ddb"].Table("accelerator-ingestion").put_item(Item={
        "documentId": "d1", "s3Key": "documents/legal/a.pdf", "indexName": "legal-old",
        "vectorBackend": "s3vectors", "chunkKeys": ["d1-0"]})
    aws["ddb"].Table("accelerator-ingestion").put_item(Item={
        "documentId": "d2", "s3Key": "documents/contracts/b.pdf", "indexName": "legal-old",
        "vectorBackend": "s3vectors"})
    _review(aws, "r1", "legal")
    result, store = _move()
    store.delete_index.assert_not_called()
    removed = [c.args[1] for c in store.delete_by_document.call_args_list]
    # Only this use case's document and reviewed answer, not the other use case's document
    assert removed == ["d1", "correction-r1"]
    assert result["oldIndex"] == "kept" and result["sharedWith"] == ["contracts"]


def test_a_use_case_being_deleted_doesnt_keep_the_old_index(aws):
    _register(aws, {"useCaseId": "legal"},
              {"useCaseId": "contracts", "knowledgeIndexName": "legal-old", "deletionId": "deletion#contracts#1"})
    _, store = _move()
    store.delete_index.assert_called_once_with("legal-old")


def test_a_move_from_a_store_the_deployment_no_longer_has_still_ingests(aws):
    # Switching the deployment to S3 Vectors from OpenSearch Serverless removes the collection
    _register(aws, {"useCaseId": "legal"})
    _upload(aws, "documents/legal/a.pdf")
    result, store = _move(fromIndex="legal", fromBackend="opensearch")
    store.delete_index.assert_not_called()
    assert result["oldIndex"] == "store removed"
    assert _messages(aws, "ingestion") == ["documents/legal/a.pdf"]


def test_moving_out_of_the_knowledge_base_removes_its_labels_and_saved_answers(aws, monkeypatch):
    monkeypatch.setenv("BEDROCK_KB_ID", "kb-1")
    monkeypatch.setattr("handler.kb_data_source_id", lambda: "ds-1")
    _register(aws, {"useCaseId": "legal"})
    _upload(aws, "documents/legal/a.pdf", "documents/legal/a.pdf.metadata.json",
            "documents/legal/corrections/correction-r1.txt")
    _review(aws, "r1", "legal")
    agent, real_client = MagicMock(), boto3.client
    with patch("handler.boto3.client", side_effect=lambda svc, **kw: agent if svc == "bedrock-agent"
               else real_client(svc, **kw)):
        result, _ = _move(fromIndex="legal", fromBackend="bedrock-kb")
    left = [o["Key"] for o in aws["s3"].list_objects_v2(Bucket=KB, Prefix="documents/legal/").get("Contents", [])]
    assert left == ["documents/legal/a.pdf"]
    agent.start_ingestion_job.assert_called_once_with(knowledgeBaseId="kb-1", dataSourceId="ds-1")
    # The document goes to the new index; the answer is replayed as a reviewed answer, not a document
    assert _messages(aws, "ingestion") == ["documents/legal/a.pdf"]
    assert _messages(aws, "feedback") == ["corrections/r1.json"]
    assert result["syncStarted"] is True


def test_moving_within_the_knowledge_base_reingests_saved_answers_as_documents(aws):
    _register(aws, {"useCaseId": "legal"})
    _upload(aws, "documents/legal/a.pdf", "documents/legal/a.pdf.metadata.json",
            "documents/legal/corrections/correction-r1.txt")
    _review(aws, "r1", "legal")
    result, store = _move(fromBackend="bedrock-kb", toBackend="bedrock-kb")
    # Re-ingestion writes each metadata file again with the new index name
    assert sorted(_messages(aws, "ingestion")) == ["documents/legal/a.pdf", "documents/legal/corrections/correction-r1.txt"]
    assert _messages(aws, "feedback") == []
    assert result["oldIndex"] == "relabelled"
    store.delete_index.assert_not_called()


# ── Re-ingesting after a deployment change ───────────────────────────────────

def _plan(**request):
    import handler
    return handler.handler({"plan": request}, _ctx())


def test_a_backend_change_moves_each_use_case_that_follows_the_deployment(aws):
    _register(aws, {"useCaseId": "legal"}, {"useCaseId": "hr", "knowledgeIndexName": "people"},
              {"useCaseId": "own", "vectorStoreBackend": "opensearch"},
              {"useCaseId": "going", "deletionId": "deletion#going#1"})
    _upload(aws, "documents/legal/a.pdf", "documents/legal/b.pdf", "documents/legal/corrections/correction-r1.txt")
    result = _plan(change="backend", fromBackend="bedrock-kb")
    assert [j["move"] for j in result["jobs"]] == [
        {"useCaseId": "hr", "fromIndex": "people", "fromBackend": "bedrock-kb",
         "toIndex": "people", "toBackend": "s3vectors"},
        {"useCaseId": "legal", "fromIndex": "legal", "fromBackend": "bedrock-kb",
         "toIndex": "legal", "toBackend": "s3vectors"},
    ]
    # A saved Knowledge Base answer is replayed as a reviewed answer, not ingested as a document
    assert [j["documents"] for j in result["jobs"]] == [0, 2]


def test_a_backend_change_needs_the_old_backend(aws):
    import handler
    for request in ({"change": "backend"}, {"change": "backend", "fromBackend": "s3vectors"}):
        with pytest.raises(ValueError, match="fromBackend"):
            handler.handler({"plan": request}, _ctx())


def test_an_embedding_model_change_reindexes_each_index_once(aws):
    _register(aws, {"useCaseId": "legal"}, {"useCaseId": "contracts", "knowledgeIndexName": "legal"},
              {"useCaseId": "hr"}, {"useCaseId": "kb", "vectorStoreBackend": "bedrock-kb"},
              {"useCaseId": "going", "deletionId": "deletion#going#1"})
    _upload(aws, "documents/legal/a.pdf", "documents/contracts/b.pdf", "documents/hr/c.pdf")
    result = _plan(change="embeddingModel")
    assert [(j["reindex"], j["useCaseIds"], j["documents"]) for j in result["jobs"]] == [
        ({"index": "hr", "backend": "s3vectors"}, ["hr"], 1),
        ({"index": "legal", "backend": "s3vectors"}, ["contracts", "legal"], 2),
    ]


def test_a_plan_needs_a_known_change(aws):
    import handler
    with pytest.raises(ValueError, match="change must be"):
        handler.handler({"plan": {"change": "region"}}, _ctx())


def _reindex(**job):
    import handler
    with patch("handler.get_vector_store") as factory:
        store = factory.return_value
        store.delete_index.return_value = True
        result = handler.handler({"reindex": {"index": "legal", "backend": "s3vectors", **job}}, _ctx())
    return result, store


def test_a_reindex_deletes_the_index_and_ingests_every_use_case_on_it_again(aws):
    _register(aws, {"useCaseId": "legal"}, {"useCaseId": "contracts", "knowledgeIndexName": "legal"},
              {"useCaseId": "hr"})
    _upload(aws, "documents/legal/a.pdf", "documents/legal/a.pdf.metadata.json",
            "documents/contracts/b.pdf", "documents/hr/c.pdf")
    _review(aws, "r1", "legal")
    _review(aws, "r2", "contracts")
    _review(aws, "r3", "hr")
    result, store = _reindex()
    # Deleted, not emptied: its first new document creates it at the new model's vector size
    store.delete_index.assert_called_once_with("legal")
    # OpenSearch Serverless finishes a delete in the background: wait before the name is used again
    store.wait_until_deleted.assert_called_once_with("legal")
    store.delete_by_document.assert_not_called()
    assert sorted(_messages(aws, "ingestion")) == ["documents/contracts/b.pdf", "documents/legal/a.pdf"]
    assert sorted(_messages(aws, "feedback")) == ["corrections/r1.json", "corrections/r2.json"]
    assert result["useCaseIds"] == ["contracts", "legal"]
    assert result["documentsQueued"] == 2 and result["reviewedAnswersQueued"] == 2


def test_a_reindex_refuses_the_knowledge_base(aws):
    with pytest.raises(ValueError, match="Knowledge Base"):
        _reindex(backend="bedrock-kb")


# ── Orphaned indexes ─────────────────────────────────────────────────────────

def _check(aws, indexes, notify=True):
    import handler
    with patch("handler.get_vector_store") as factory:
        factory.return_value.list_indexes.return_value = indexes
        return handler.handler({"checkOrphans": True, "notify": notify}, _ctx())


def test_reports_indexes_no_use_case_uses(aws):
    _register(aws, {"useCaseId": "hr-assistant"},
              {"useCaseId": "hr-quick-answers", "knowledgeIndexName": "hr-assistant"},
              # Deregistered, and being deleted: still its index until the deletion removes it
              {"useCaseId": "legal", "active": False, "deletionId": "deletion#legal#1"},
              {"useCaseId": "deletion#legal#1", "kind": "deletion"})
    result = _check(aws, ["accelerator-bedrock-kb", "accelerator-knowledge", "hr-assistant", "legal",
                          "legal-old", "typo-folder"])
    # Its name is no different from any other index
    assert result["orphans"] == [{"index": "accelerator-knowledge", "backend": "s3vectors"},
                                 {"index": "legal-old", "backend": "s3vectors"},
                                 {"index": "typo-folder", "backend": "s3vectors"}]
    assert result["emailed"] is True


def test_an_index_in_another_backend_than_its_use_case_is_an_orphan(aws):
    _register(aws, {"useCaseId": "legal", "vectorStoreBackend": "bedrock-kb"})
    assert _check(aws, ["legal"])["orphans"] == [{"index": "legal", "backend": "s3vectors"}]


def test_nothing_to_report_without_orphans(aws):
    _register(aws, {"useCaseId": "legal"})
    result = _check(aws, ["legal"])
    assert result == {"orphans": [], "emailed": False, "accessProblems": [],
                      "indexes": {"s3vectors": ["legal"]}}


def test_lists_every_index_in_each_store(aws, monkeypatch):
    # An OpenSearch Serverless collection can't be listed from outside the VPC
    monkeypatch.setenv("OPENSEARCH_ENDPOINT", "abc.eu-west-1.aoss.amazonaws.com")
    _register(aws, {"useCaseId": "legal"})
    assert _check(aws, ["old", "legal"], notify=False)["indexes"] == {
        "s3vectors": ["legal", "old"], "opensearch": ["legal", "old"]}


def test_reports_use_cases_that_share_an_index_with_other_groups(aws):
    # As a CDK stack can register them, without the registry API's checks
    _register(aws, {"useCaseId": "open", "knowledgeIndexName": "shared", "allowedGroups": ["*"], "active": True},
              {"useCaseId": "legal", "knowledgeIndexName": "shared", "allowedGroups": ["legal"], "active": True},
              {"useCaseId": "off", "knowledgeIndexName": "shared", "allowedGroups": ["hr"], "active": False},
              {"useCaseId": "a", "knowledgeIndexName": "same", "allowedGroups": ["x", "y"], "active": True},
              {"useCaseId": "b", "knowledgeIndexName": "same", "allowedGroups": ["y", "x"], "active": True},
              {"useCaseId": "alone", "knowledgeIndexName": "accelerator-knowledge",
               "allowedGroups": ["*"], "active": True})
    assert _check(aws, [], notify=False)["accessProblems"] == [
        {"useCaseId": "legal", "index": "shared", "differentGroups": ["open"]},
        {"useCaseId": "open", "index": "shared", "differentGroups": ["legal"]}]


def test_the_email_says_which_use_cases_share_documents(aws, monkeypatch):
    import handler
    sns = MagicMock()
    monkeypatch.setattr(handler, "get_sns_client", lambda: sns)
    monkeypatch.setattr(handler, "find_index_access_problems", lambda: [
        {"useCaseId": "legal", "index": "shared", "differentGroups": ["open"]}])
    handler.check_index_access(notify=False)
    sns.publish.assert_not_called()
    handler.check_index_access(notify=True)
    assert "legal uses shared, as open does" in sns.publish.call_args.kwargs["Message"]


def test_reports_without_emailing_when_asked(aws):
    assert _check(aws, ["old"], notify=False)["emailed"] is False


def test_the_email_says_how_to_delete_each_orphan(aws):
    import handler
    subject, body = handler.orphan_email([{"index": "legal-old", "backend": "s3vectors"}])
    assert "no use case uses" in subject
    assert "aws s3vectors delete-index --vector-bucket-name accelerator-vectors --index-name legal-old" in body


def test_the_email_says_how_to_delete_an_opensearch_orphan_from_inside_the_vpc(aws, monkeypatch):
    # The collection accepts requests only through its VPC endpoint, so the Lambda deletes it
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "accelerator-knowledge-index")
    import handler
    _, body = handler.orphan_email([{"index": "legal-old", "backend": "opensearch"}])
    command = next(line.strip() for line in body.splitlines() if "aws lambda invoke" in line)
    payload = command.split("--payload '")[1].split("'")[0]
    assert "--function-name accelerator-knowledge-index" in command
    assert json.loads(payload) == {"deleteIndex": {"index": "legal-old", "backend": "opensearch"}}


def _delete(aws, monkeypatch, index, backend="opensearch"):
    import handler
    monkeypatch.setenv("OPENSEARCH_ENDPOINT", "abc.eu-west-1.aoss.amazonaws.com")
    with patch("handler.get_vector_store") as factory:
        factory.return_value.delete_index.return_value = True
        result = handler.handler({"deleteIndex": {"index": index, "backend": backend}}, _ctx())
        return result, factory


def test_deletes_an_orphaned_index(aws, monkeypatch):
    _register(aws, {"useCaseId": "legal"})
    result, factory = _delete(aws, monkeypatch, "legal-old")
    assert result == {"index": "legal-old", "backend": "opensearch", "deleted": True}
    factory.assert_called_with("opensearch")
    factory.return_value.delete_index.assert_called_once_with("legal-old")


def test_an_index_in_the_same_name_on_another_store_is_still_an_orphan(aws, monkeypatch):
    _register(aws, {"useCaseId": "legal"})   # follows the deployment's s3vectors
    assert _delete(aws, monkeypatch, "legal")[0]["deleted"] is True


@pytest.mark.parametrize("index", ["legal", "hr", "accelerator-bedrock-kb"])
def test_refuses_an_index_in_use(aws, monkeypatch, index):
    _register(aws, {"useCaseId": "legal", "vectorStoreBackend": "opensearch"},
              {"useCaseId": "hr-quick", "knowledgeIndexName": "hr", "vectorStoreBackend": "opensearch"})
    with pytest.raises(ValueError, match="not deleted"):
        _delete(aws, monkeypatch, index)


def test_refuses_a_store_the_deployment_doesnt_have(aws, monkeypatch):
    monkeypatch.delenv("S3_VECTOR_BUCKET_NAME")
    with pytest.raises(ValueError, match="no s3vectors store"):
        _delete(aws, monkeypatch, "old", backend="s3vectors")


def test_an_unknown_event_is_refused(aws):
    import handler
    with pytest.raises(ValueError):
        handler.handler({}, _ctx())
