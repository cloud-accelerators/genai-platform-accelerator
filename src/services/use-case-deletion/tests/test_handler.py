"""Unit tests for the use case deletion Lambda — deleting a deregistered use case and its data for good."""

import json
import os
from unittest.mock import MagicMock, patch

import boto3
import pytest
from moto import mock_aws

os.environ.update({
    "KNOWLEDGE_BUCKET":             "accelerator-knowledge-test",
    "FEEDBACK_BUCKET":              "accelerator-feedback-test",
    "INGESTION_TABLE":              "accelerator-ingestion",
    "USE_CASE_REGISTRY_TABLE":      "accelerator-use-case-registry",
    "HITL_TABLE":                   "accelerator-hitl-queue",
    "CACHE_TABLE":                  "accelerator-semantic-cache",
    "CONVERSATION_TABLE":           "accelerator-conversations",
    "METRICS_TABLE":                "accelerator-metrics",
    "AWS_LAMBDA_FUNCTION_NAME":     "accelerator-use-case-deletion",
    "ADMIN_GROUPS":                 json.dumps(["admins"]),
    "REVIEWER_GROUPS":              json.dumps(["reviewers"]),
    "USER_GROUPS":                  json.dumps([]),
    "VECTOR_STORE_BACKEND":         "s3vectors",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "AWS_DEFAULT_REGION":           "eu-west-1",
    "AWS_REGION":                   "eu-west-1",
    "AWS_ACCESS_KEY_ID":            "testing",
    "AWS_SECRET_ACCESS_KEY":        "testing",
})

TABLES = {
    "accelerator-use-case-registry": [("useCaseId", "S")],
    "accelerator-hitl-queue":        [("reviewId", "S")],
    "accelerator-ingestion":         [("documentId", "S")],
    "accelerator-semantic-cache":    [("cacheKey", "S")],
    "accelerator-conversations":     [("sessionId", "S"), ("turnIndex", "N")],
    "accelerator-metrics":           [("pk", "S"), ("sk", "S")],
}


def _ctx(ms_left: int = 900_000):
    ctx = MagicMock()
    ctx.function_name = "accelerator-use-case-deletion"
    ctx.get_remaining_time_in_millis.return_value = ms_left
    return ctx


def _event(method="POST", use_case="hr", groups="admins"):
    claims = {"sub": "admin-1", "email": "admin@example.com"}
    if groups:
        claims["cognito:groups"] = groups
    return {"httpMethod": method, "resource": "/registry/{useCaseId}/deletion",
            "pathParameters": {"useCaseId": use_case}, "requestContext": {"authorizer": {"claims": claims}}}


@pytest.fixture
def aws():
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="eu-west-1")
        tables = {}
        for name, keys in TABLES.items():
            tables[name] = ddb.create_table(
                TableName=name, BillingMode="PAY_PER_REQUEST",
                KeySchema=[{"AttributeName": k, "KeyType": t} for (k, _), t in zip(keys, ["HASH", "RANGE"], strict=False)],
                AttributeDefinitions=[{"AttributeName": k, "AttributeType": a} for k, a in keys])
        s3 = boto3.client("s3", region_name="eu-west-1")
        for bucket in ("accelerator-knowledge-test", "accelerator-feedback-test"):
            s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": "eu-west-1"})
        yield {"tables": tables, "s3": s3}


@pytest.fixture
def deps(aws, monkeypatch):
    """The vector store, AgentCore Memory and the Lambda client, mocked; returns them."""
    import handler
    store, memory, lam = MagicMock(), MagicMock(), MagicMock()
    store.delete_index.return_value = True
    store.delete_by_document.return_value = 1
    monkeypatch.setattr(handler, "get_vector_store", lambda backend=None: store)
    monkeypatch.setattr(handler, "AgentCoreMemoryStore", lambda: memory)
    monkeypatch.setattr(handler, "get_lambda_client", lambda: lam)
    monkeypatch.setattr(handler.time, "sleep", lambda s: None)
    return {"store": store, "memory": memory, "lambda": lam, **aws}


def _registry(deps):
    return deps["tables"]["accelerator-use-case-registry"]


def _seed(deps, use_case: dict | None = None, review_status: str = "RESOLVED"):
    t = deps["tables"]
    _registry(deps).put_item(Item=use_case or {"useCaseId": "hr", "runtime": "simple-rag", "active": False,
                                               "knowledgeIndexName": "hr-index"})
    t["accelerator-hitl-queue"].put_item(Item={"reviewId": "r1", "useCaseId": "hr", "status": review_status})
    t["accelerator-ingestion"].put_item(Item={"documentId": "d1", "s3Key": "documents/hr/a.txt", "status": "DELETED"})
    t["accelerator-ingestion"].put_item(Item={"documentId": "d2", "s3Key": "documents/legal/b.txt", "status": "COMPLETE"})
    t["accelerator-semantic-cache"].put_item(Item={"cacheKey": "c1", "namespace": "hr"})
    t["accelerator-semantic-cache"].put_item(Item={"cacheKey": "c2", "namespace": "legal"})
    t["accelerator-conversations"].put_item(Item={"sessionId": "s1", "turnIndex": -1, "useCaseId": "hr", "userId": "u1"})
    t["accelerator-conversations"].put_item(Item={"sessionId": "s1", "turnIndex": 0, "role": "user"})
    t["accelerator-conversations"].put_item(Item={"sessionId": "s2", "turnIndex": -1, "useCaseId": "legal", "userId": "u1"})
    t["accelerator-metrics"].put_item(Item={"pk": "REQUEST#q1", "sk": "t", "useCaseId": "hr", "sessionId": "s1", "userId": "u1"})
    s3 = deps["s3"]
    s3.put_object(Bucket="accelerator-knowledge-test", Key="documents/hr/a.txt", Body=b"x")
    s3.put_object(Bucket="accelerator-knowledge-test", Key="documents/legal/b.txt", Body=b"x")
    s3.put_object(Bucket="accelerator-feedback-test", Key="corrections/r1.json", Body=b"{}")
    # Its evaluation files, and others' (one whose ID starts with this one's)
    for key in ("eval/hr/golden-dataset.jsonl", "bedrock-eval-input/hr/202611181200/dataset.jsonl",
                "bedrock-eval-results/hr/202611181200/output.jsonl",
                "eval/hr-assistant/golden-dataset.jsonl", "eval/legal/golden-dataset.jsonl"):
        s3.put_object(Bucket="accelerator-knowledge-test", Key=key, Body=b"{}")


def _start(deps) -> dict:
    import handler
    result = handler.handler(_event("POST"), _ctx())
    return {**json.loads(result["body"]), "httpStatus": result["statusCode"]}


def _run(deps, ms_left: int = 900_000) -> dict:
    import handler
    deletion_id = _registry(deps).get_item(Key={"useCaseId": "hr"})["Item"]["deletionId"]
    return handler.handler({"deletionId": deletion_id}, _ctx(ms_left)), deletion_id


# ── Starting ──────────────────────────────────────────────────────────────────

def test_only_administrators_may_delete(deps):
    import handler
    _seed(deps)
    assert handler.handler(_event("POST", groups="reviewers"), _ctx())["statusCode"] == 403


def test_an_active_use_case_must_be_deregistered_first(deps):
    _seed(deps, {"useCaseId": "hr", "runtime": "simple-rag", "active": True})
    result = _start(deps)
    assert result["httpStatus"] == 409 and "Deregister" in result["error"]


def test_refused_while_a_review_is_waiting_for_a_reviewer(deps):
    _seed(deps, review_status="PENDING")
    result = _start(deps)
    assert result["httpStatus"] == 409 and "waiting for a reviewer" in result["error"]
    deps["lambda"].invoke.assert_not_called()


def test_an_unknown_use_case_is_not_found(deps):
    assert _start(deps)["httpStatus"] == 404


def test_starting_records_the_deletion_and_runs_it_in_the_background(deps):
    _seed(deps)
    result = _start(deps)
    assert result["httpStatus"] == 202 and result["status"] == "RUNNING"
    assert result["deletedUseCaseId"] == "hr" and result["requestedByName"] == "admin@example.com"
    assert result["deletionId"].startswith("deletion#hr#")
    assert _registry(deps).get_item(Key={"useCaseId": "hr"})["Item"]["deletionId"] == result["deletionId"]
    kwargs = deps["lambda"].invoke.call_args.kwargs
    assert kwargs["InvocationType"] == "Event"
    assert json.loads(kwargs["Payload"]) == {"deletionId": result["deletionId"]}


def test_a_second_deletion_cant_start_while_one_is_running(deps):
    _seed(deps)
    _start(deps)
    assert _start(deps)["httpStatus"] == 409


# ── The work ──────────────────────────────────────────────────────────────────

def test_everything_the_use_case_kept_is_deleted_and_the_rest_is_left(deps):
    _seed(deps)
    _start(deps)
    result, deletion_id = _run(deps)
    assert result == {"status": "COMPLETE"}
    t, s3 = deps["tables"], deps["s3"]
    deps["store"].delete_index.assert_called_once_with("hr-index")
    assert [o["Key"] for o in s3.list_objects_v2(Bucket="accelerator-knowledge-test").get("Contents", [])] \
        == ["documents/legal/b.txt", "eval/hr-assistant/golden-dataset.jsonl", "eval/legal/golden-dataset.jsonl"]
    assert "Contents" not in s3.list_objects_v2(Bucket="accelerator-feedback-test")
    assert [i["cacheKey"] for i in t["accelerator-semantic-cache"].scan()["Items"]] == ["c2"]
    assert {i["sessionId"] for i in t["accelerator-conversations"].scan()["Items"]} == {"s2"}
    deps["memory"].erase_session.assert_called_once_with("s1", "u1")
    assert [i["documentId"] for i in t["accelerator-ingestion"].scan()["Items"]] == ["d2"]
    assert "Item" not in _registry(deps).get_item(Key={"useCaseId": "hr"})
    # Kept: the review and its decision, and the audit record
    assert t["accelerator-hitl-queue"].get_item(Key={"reviewId": "r1"})["Item"]["status"] == "RESOLVED"
    assert t["accelerator-metrics"].scan()["Count"] == 1
    record = _registry(deps).get_item(Key={"useCaseId": deletion_id})["Item"]
    assert record["status"] == "COMPLETE" and record["done"] == [
        "index", "documents", "correctionFiles", "evaluation", "cache", "conversations", "ingestion", "registry"]
    assert record["counts"] == {"index": 1, "documents": 1, "correctionFiles": 1, "evaluation": 3, "cache": 1,
                                "conversations": 1, "ingestion": 1}
    # The settings it had, for the record
    assert record["useCase"]["knowledgeIndexName"] == "hr-index"


def test_a_shared_index_keeps_the_others_chunks(deps):
    _seed(deps)
    _registry(deps).put_item(Item={"useCaseId": "hr-staging", "runtime": "simple-rag", "active": True,
                                   "knowledgeIndexName": "hr-index"})
    _start(deps)
    _, deletion_id = _run(deps)
    deps["store"].delete_index.assert_not_called()
    # Its reviewed answers come out here; its documents' chunks go with the documents, through ingestion
    deps["store"].delete_by_document.assert_called_once_with("hr-index", "correction-r1")
    assert _registry(deps).get_item(Key={"useCaseId": deletion_id})["Item"]["indexShared"] is True


def test_a_knowledge_base_use_case_leaves_its_index_alone(deps):
    _seed(deps, {"useCaseId": "hr", "runtime": "simple-rag", "active": False, "vectorStoreBackend": "bedrock-kb"})
    _start(deps)
    result, _ = _run(deps)
    assert result["status"] == "COMPLETE"
    deps["store"].delete_index.assert_not_called()


def test_it_waits_for_ingestion_and_carries_on_in_a_new_invocation(deps):
    _seed(deps)
    deps["tables"]["accelerator-ingestion"].put_item(
        Item={"documentId": "d3", "s3Key": "documents/hr/c.txt", "status": "COMPLETE"})
    _start(deps)
    deps["lambda"].invoke.reset_mock()
    result, deletion_id = _run(deps, ms_left=30_000)
    assert result == {"status": "RUNNING"}
    deps["lambda"].invoke.assert_called_once()
    # Still there until ingestion has removed every document
    assert "Item" in _registry(deps).get_item(Key={"useCaseId": "hr"})
    record = _registry(deps).get_item(Key={"useCaseId": deletion_id})["Item"]
    assert "ingestion" not in record["done"] and "cache" in record["done"]

    # Ingestion finishes; the next invocation picks up from there
    deps["tables"]["accelerator-ingestion"].update_item(
        Key={"documentId": "d3"}, UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":s": "DELETED"})
    deps["store"].delete_index.reset_mock()
    result, _ = _run(deps)
    assert result == {"status": "COMPLETE"}
    deps["store"].delete_index.assert_not_called()


def test_a_failure_is_recorded_and_the_deletion_can_start_again(deps):
    _seed(deps)
    deps["store"].delete_index.side_effect = RuntimeError("AccessDenied")
    _start(deps)
    result, deletion_id = _run(deps)
    assert result["status"] == "FAILED" and "AccessDenied" in result["error"]
    assert _registry(deps).get_item(Key={"useCaseId": deletion_id})["Item"]["status"] == "FAILED"
    deps["store"].delete_index.side_effect = None
    assert _start(deps)["httpStatus"] == 202


def test_the_id_can_be_registered_again_after_a_deletion_and_its_record_stays(deps):
    import handler
    _seed(deps)
    _start(deps)
    _run(deps)
    _registry(deps).put_item(Item={"useCaseId": "hr", "runtime": "simple-rag", "active": True})
    listed = json.loads(handler.handler(_event("GET"), _ctx())["body"])["deletions"]
    assert [d["status"] for d in listed] == ["COMPLETE"]
    assert listed[0]["requestedBy"] == "admin-1"


def test_get_lists_the_use_cases_deletions_newest_first(deps):
    import handler
    for started in ("2026-11-18T09:00:00", "2026-11-18T10:00:00"):
        _registry(deps).put_item(Item={"useCaseId": f"deletion#hr#{started}", "kind": "deletion",
                                       "deletedUseCaseId": "hr", "startedAt": started, "status": "FAILED"})
    _registry(deps).put_item(Item={"useCaseId": "deletion#hr-other#2026-11-18T11:00:00", "kind": "deletion",
                                   "deletedUseCaseId": "hr-other", "startedAt": "2026-11-18T11:00:00"})
    body = json.loads(handler.handler(_event("GET"), _ctx())["body"])
    assert [d["startedAt"] for d in body["deletions"]] == ["2026-11-18T10:00:00", "2026-11-18T09:00:00"]


def test_gives_up_after_too_many_invocations(deps):
    _seed(deps)
    _start(deps)
    deletion_id = _registry(deps).get_item(Key={"useCaseId": "hr"})["Item"]["deletionId"]
    _registry(deps).update_item(Key={"useCaseId": deletion_id}, UpdateExpression="SET invocations = :n",
                                ExpressionAttributeValues={":n": 6})
    import handler
    with patch.object(handler, "delete_index") as delete_index:
        result = handler.handler({"deletionId": deletion_id}, _ctx())
    assert result["status"] == "FAILED"
    delete_index.assert_not_called()
