"""Unit tests for the documents Lambda — a use case's documents and reviewed answers, for administrators."""

import base64
import json
import os
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
from moto import mock_aws

os.environ.update({
    "KNOWLEDGE_BUCKET":             "accelerator-knowledge-test",
    "FEEDBACK_BUCKET":              "accelerator-feedback-test",
    "INGESTION_TABLE":              "accelerator-ingestion",
    "USE_CASE_REGISTRY_TABLE":      "accelerator-use-case-registry",
    "HITL_TABLE":                   "accelerator-hitl-queue",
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

BUCKET = os.environ["KNOWLEDGE_BUCKET"]
FEEDBACK = os.environ["FEEDBACK_BUCKET"]


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-documents"
    ctx.function_memory_size = 128
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _event(method="GET", use_case="hr", resource="/registry/{useCaseId}/documents", groups="admins",
           query=None, body=None, review_id=None):
    claims = {"sub": "admin-1", "email": "admin@example.com"}
    if groups:
        claims["cognito:groups"] = groups
    params = {"useCaseId": use_case}
    if review_id:
        params["reviewId"] = review_id
    return {
        "httpMethod": method, "resource": resource, "pathParameters": params,
        "queryStringParameters": query,
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {"authorizer": {"claims": claims}},
    }


@pytest.fixture
def aws():
    with mock_aws():
        s3 = boto3.client("s3", region_name="eu-west-1")
        for bucket in (BUCKET, FEEDBACK):
            s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": "eu-west-1"})
        ddb = boto3.resource("dynamodb", region_name="eu-west-1")
        ddb.create_table(TableName="accelerator-ingestion", BillingMode="PAY_PER_REQUEST",
                         KeySchema=[{"AttributeName": "documentId", "KeyType": "HASH"}],
                         AttributeDefinitions=[{"AttributeName": "documentId", "AttributeType": "S"}])
        registry = ddb.create_table(
            TableName="accelerator-use-case-registry", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "useCaseId", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "useCaseId", "AttributeType": "S"}])
        registry.put_item(Item={"useCaseId": "hr", "runtime": "simple-rag", "active": True})
        registry.put_item(Item={"useCaseId": "kb", "runtime": "simple-rag", "active": True,
                                "vectorStoreBackend": "bedrock-kb"})
        ddb.create_table(
            TableName="accelerator-hitl-queue", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "reviewId", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "reviewId", "AttributeType": "S"},
                                  {"AttributeName": "status", "AttributeType": "S"},
                                  {"AttributeName": "createdAt", "AttributeType": "S"}],
            GlobalSecondaryIndexes=[{
                "IndexName": "byStatus",
                "KeySchema": [{"AttributeName": "status", "KeyType": "HASH"},
                              {"AttributeName": "createdAt", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "ALL"},
            }])
        yield s3, ddb


def _call(event):
    import handler
    resp = handler.handler(event, _ctx())
    return resp["statusCode"], json.loads(resp["body"])


# ── Who may call ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("groups", [None, "reviewers"])
def test_only_administrators_may_use_the_routes(aws, groups):
    status, _ = _call(_event(groups=groups))
    assert status == 403


def test_an_unregistered_use_case_is_not_found(aws):
    status, body = _call(_event(use_case="nope"))
    assert status == 404
    assert body["error"] == "Use case not found"


# ── Listing ──────────────────────────────────────────────────────────────────
def test_lists_documents_with_their_ingestion_status(aws):
    s3, ddb = aws
    from utils import document_id
    for name in ["policy.pdf", "guide.txt", "policy.pdf.metadata.json", "corrections/correction-r1.txt"]:
        s3.put_object(Bucket=BUCKET, Key=f"documents/hr/{name}", Body=b"x" * 10)
    s3.put_object(Bucket=BUCKET, Key="documents/other/policy.pdf", Body=b"x")
    later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    ddb.Table("accelerator-ingestion").put_item(Item={
        "documentId": document_id(BUCKET, "documents/hr/policy.pdf"), "status": "COMPLETE",
        "ingestedAt": later, "completedAt": later, "chunksIndexed": 7, "uploadedBy": "Ana Gómez"})

    status, body = _call(_event())

    assert status == 200
    docs = {d["name"]: d for d in body["documents"]}
    # Metadata files and Knowledge Base corrections aren't documents; other use cases' aren't listed
    assert set(docs) == {"policy.pdf", "guide.txt"}
    assert docs["policy.pdf"]["status"] == "COMPLETE"
    assert docs["policy.pdf"]["chunksIndexed"] == 7
    assert docs["policy.pdf"]["size"] == 10
    assert docs["policy.pdf"]["uploadedBy"] == "Ana Gómez"
    # Uploaded, but ingestion hasn't written a record yet
    assert docs["guide.txt"]["status"] == "QUEUED"
    assert docs["guide.txt"]["chunksIndexed"] is None
    assert docs["guide.txt"]["uploadedBy"] is None
    assert body["nextToken"] is None
    assert body["fileTypes"] == ["pdf", "docx", "html", "htm", "csv", "txt", "md"]
    assert body["maxUploadBytes"] == 50 * 1024 * 1024


def test_a_replaced_document_is_queued_until_ingestion_starts_on_it(aws):
    s3, ddb = aws
    from utils import document_id
    s3.put_object(Bucket=BUCKET, Key="documents/hr/policy.pdf", Body=b"new")
    earlier = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    ddb.Table("accelerator-ingestion").put_item(Item={
        "documentId": document_id(BUCKET, "documents/hr/policy.pdf"), "status": "COMPLETE",
        "ingestedAt": earlier, "chunksIndexed": 3, "uploadedBy": "Earlier Uploader"})
    _, body = _call(_event())
    assert body["documents"][0]["status"] == "QUEUED"
    # The record names who uploaded the earlier version, not this one
    assert body["documents"][0]["uploadedBy"] is None


def test_listing_pages(aws, monkeypatch):
    s3, _ = aws
    import handler
    monkeypatch.setattr(handler, "PAGE_SIZE", 2)
    for i in range(3):
        s3.put_object(Bucket=BUCKET, Key=f"documents/hr/doc-{i}.txt", Body=b"x")
    _, first = _call(_event())
    assert len(first["documents"]) == 2 and first["nextToken"]
    _, second = _call(_event(query={"nextToken": first["nextToken"]}))
    assert [d["name"] for d in second["documents"]] == ["doc-2.txt"]
    assert second["nextToken"] is None


def test_a_bad_next_token_is_refused(aws):
    status, _ = _call(_event(query={"nextToken": "not base64 json!"}))
    assert status == 400


# ── Uploading ────────────────────────────────────────────────────────────────
def test_upload_url_is_signed_for_the_file_size_and_type(aws):
    status, body = _call(_event(method="POST", body={
        "fileName": "Leave policy.pdf", "size": 1234, "contentType": "application/pdf"}))
    assert status == 201
    url = urlparse(body["uploadUrl"])
    assert url.netloc == f"{BUCKET}.s3.eu-west-1.amazonaws.com"
    assert url.path == "/documents/hr/Leave%20policy.pdf"
    signed = parse_qs(url.query)["X-Amz-SignedHeaders"][0].split(";")
    # The uploader is signed in too, so the upload must carry it and the object records it
    assert {"content-length", "content-type", "host", "x-amz-meta-uploaded-by"} <= set(signed)
    assert body["headers"] == {"Content-Type": "application/pdf", "x-amz-meta-uploaded-by": "admin@example.com"}
    assert body["method"] == "PUT"
    assert body["replaces"] is False


def test_upload_url_says_when_it_replaces_a_document(aws):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key="documents/hr/policy.pdf", Body=b"x")
    _, body = _call(_event(method="POST", body={"fileName": "policy.pdf", "size": 5}))
    assert body["replaces"] is True


@pytest.mark.parametrize(("body", "message"), [
    ({"size": 5}, "fileName is required"),
    ({"fileName": "a/b.pdf", "size": 5}, "without folders"),
    ({"fileName": "..pdf", "size": 5}, "leading dot"),
    ({"fileName": "x.pdf.metadata.json", "size": 5}, "metadata"),
    ({"fileName": "sheet.xlsx", "size": 5}, ".pdf, .docx, .html, .htm, .csv, .txt, .md"),
    ({"fileName": "noext", "size": 5}, "Convert the file"),
    ({"fileName": "a.pdf"}, "size must be"),
    ({"fileName": "a.pdf", "size": 0}, "size must be"),
    ({"fileName": "a.pdf", "size": True}, "size must be"),
    ({"fileName": "a.pdf", "size": 50 * 1024 * 1024 + 1}, "size must be"),
])
def test_upload_is_refused(aws, body, message):
    status, resp = _call(_event(method="POST", body=body))
    assert status == 400
    assert message in resp["error"]


def test_knowledge_base_use_cases_take_the_types_bedrock_reads(aws):
    status, _ = _call(_event(method="POST", use_case="kb", body={"fileName": "sheet.xlsx", "size": 5}))
    assert status == 201


# ── Deleting documents ───────────────────────────────────────────────────────
def test_deleting_a_document_deletes_its_object(aws):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key="documents/hr/policy.pdf", Body=b"x")
    status, body = _call(_event(method="DELETE", query={"name": "policy.pdf"}))
    assert status == 202
    assert body == {"name": "policy.pdf", "status": "DELETING"}
    assert "Contents" not in s3.list_objects_v2(Bucket=BUCKET, Prefix="documents/hr/")


@pytest.mark.parametrize(("query", "status"), [
    (None, 400),
    ({"name": "corrections/correction-r1.txt"}, 400),
    ({"name": "../other/policy.pdf"}, 400),
    ({"name": "missing.pdf"}, 404),
])
def test_deleting_a_document_is_refused(aws, query, status):
    assert _call(_event(method="DELETE", query=query))[0] == status


# ── Reviewed answers ─────────────────────────────────────────────────────────
CORRECTIONS = "/registry/{useCaseId}/corrections"


def _review(ddb, review_id, use_case="hr", status="RESOLVED", created="2026-11-01T10:00:00", **extra):
    ddb.Table("accelerator-hitl-queue").put_item(Item={
        "reviewId": review_id, "useCaseId": use_case, "status": status, "createdAt": created,
        "query": f"Question {review_id}?", "draftAnswer": "Draft.", "correctedAnswer": f"Answer {review_id}.",
        "reviewedAt": created, "reviewedBy": "reviewer-1", **extra})


def test_lists_the_use_cases_reviewed_answers_newest_first(aws):
    _, ddb = aws
    _review(ddb, "r1", created="2026-11-01T10:00:00")
    _review(ddb, "r2", created="2026-11-02T10:00:00")
    _review(ddb, "r3", use_case="other")
    _review(ddb, "r4", status="REJECTED")
    _review(ddb, "r5", status="PENDING")
    _review(ddb, "r6", correctionDeletedAt="2026-11-03T10:00:00")

    status, body = _call(_event(resource=CORRECTIONS))

    assert status == 200
    assert [c["reviewId"] for c in body["corrections"]] == ["r2", "r1"]
    assert body["corrections"][0] == {"reviewId": "r2", "question": "Question r2?", "answer": "Answer r2.",
                                      "reviewedAt": "2026-11-02T10:00:00", "reviewedBy": "reviewer-1"}


def test_the_listing_shows_the_general_question_that_was_added(aws):
    _, ddb = aws
    _review(ddb, "r1")
    ddb.Table("accelerator-hitl-queue").update_item(
        Key={"reviewId": "r1"}, UpdateExpression="SET knowledgeQuestion = :q",
        ExpressionAttributeValues={":q": "A general question?"})
    assert _call(_event(resource=CORRECTIONS))[1]["corrections"][0]["question"] == "A general question?"


def test_deleting_a_reviewed_answer_removes_it_from_the_vector_store(aws, monkeypatch):
    s3, ddb = aws
    import handler
    _review(ddb, "r1")
    for review_id in ("r1", "r2"):
        s3.put_object(Bucket=FEEDBACK, Key=f"corrections/{review_id}.json", Body=b"{}")
    store = MagicMock()
    monkeypatch.setattr(handler, "get_vector_store", lambda backend: store)

    status, body = _call(_event(method="DELETE", resource=CORRECTIONS + "/{reviewId}", review_id="r1"))
    # Its saved copy goes too, and no other
    assert [o["Key"] for o in s3.list_objects_v2(Bucket=FEEDBACK)["Contents"]] == ["corrections/r2.json"]

    assert status == 200 and body == {"reviewId": "r1", "deleted": True}
    store.delete_by_document.assert_called_once_with("hr", "correction-r1", chunk_keys=["correction-r1"])
    item = ddb.Table("accelerator-hitl-queue").get_item(Key={"reviewId": "r1"})["Item"]
    assert item["status"] == "RESOLVED"   # the review and its decision stay
    assert item["correctionDeletedBy"] == "admin-1"
    assert item["correctionDeletedByName"] == "admin@example.com"
    # Gone from the listing, and a second delete is 404
    assert _call(_event(resource=CORRECTIONS))[1]["corrections"] == []
    assert _call(_event(method="DELETE", resource=CORRECTIONS + "/{reviewId}", review_id="r1"))[0] == 404


def test_deleting_a_knowledge_base_reviewed_answer_deletes_its_document(aws, monkeypatch):
    s3, ddb = aws
    import handler
    _review(ddb, "r1", use_case="kb")
    s3.put_object(Bucket=BUCKET, Key="documents/kb/corrections/correction-r1.txt", Body=b"Q: A:")
    monkeypatch.setattr(handler, "get_vector_store", lambda backend: pytest.fail("no vector store for bedrock-kb"))

    status, _ = _call(_event(method="DELETE", use_case="kb", resource=CORRECTIONS + "/{reviewId}", review_id="r1"))

    assert status == 200
    assert "Contents" not in s3.list_objects_v2(Bucket=BUCKET, Prefix="documents/kb/")


@pytest.mark.parametrize("review", [
    {"use_case": "other"}, {"status": "REJECTED"}, {"status": "PENDING"},
])
def test_only_the_use_cases_approved_answers_can_be_deleted(aws, monkeypatch, review):
    _, ddb = aws
    import handler
    _review(ddb, "r1", **review)
    monkeypatch.setattr(handler, "get_vector_store", lambda backend: pytest.fail("nothing to delete"))
    status, _ = _call(_event(method="DELETE", resource=CORRECTIONS + "/{reviewId}", review_id="r1"))
    assert status == 404


def test_corrections_listing_pages(aws, monkeypatch):
    _, ddb = aws
    import handler
    monkeypatch.setattr(handler, "PAGE_SIZE", 1)
    _review(ddb, "r1", created="2026-11-01T10:00:00")
    _review(ddb, "r2", created="2026-11-02T10:00:00")
    _, first = _call(_event(resource=CORRECTIONS))
    assert [c["reviewId"] for c in first["corrections"]] == ["r2"]
    token = json.loads(base64.urlsafe_b64decode(first["nextToken"]))
    assert token["reviewId"] == "r2"
    _, second = _call(_event(resource=CORRECTIONS, query={"nextToken": first["nextToken"]}))
    assert [c["reviewId"] for c in second["corrections"]] == ["r1"]


def test_a_record_naming_the_uploaded_version_is_current_whatever_the_clocks_say(aws):
    # S3's LastModified is whole seconds and can come out after ingestion started
    s3, ddb = aws
    from utils import document_id
    etag = s3.put_object(Bucket=BUCKET, Key="documents/hr/policy.pdf", Body=b"new")["ETag"]
    earlier = (datetime.now(UTC) - timedelta(seconds=5)).isoformat()
    ddb.Table("accelerator-ingestion").put_item(Item={
        "documentId": document_id(BUCKET, "documents/hr/policy.pdf"), "status": "COMPLETE",
        "ingestedAt": earlier, "sourceETag": etag, "chunksIndexed": 3})
    _, body = _call(_event())
    assert body["documents"][0]["status"] == "COMPLETE"


def test_a_record_naming_another_version_is_for_an_earlier_upload(aws):
    s3, ddb = aws
    from utils import document_id
    s3.put_object(Bucket=BUCKET, Key="documents/hr/policy.pdf", Body=b"new")
    later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    ddb.Table("accelerator-ingestion").put_item(Item={
        "documentId": document_id(BUCKET, "documents/hr/policy.pdf"), "status": "COMPLETE",
        "ingestedAt": later, "sourceETag": '"an-older-version"', "chunksIndexed": 3})
    _, body = _call(_event())
    assert body["documents"][0]["status"] == "QUEUED"


def test_a_record_without_an_etag_is_current_within_two_seconds_of_the_upload(aws):
    s3, ddb = aws
    from utils import document_id
    s3.put_object(Bucket=BUCKET, Key="documents/hr/policy.pdf", Body=b"new")
    modified = s3.head_object(Bucket=BUCKET, Key="documents/hr/policy.pdf")["LastModified"]
    ddb.Table("accelerator-ingestion").put_item(Item={
        "documentId": document_id(BUCKET, "documents/hr/policy.pdf"), "status": "COMPLETE",
        "ingestedAt": (modified - timedelta(seconds=1)).isoformat(), "chunksIndexed": 3})
    _, body = _call(_event())
    assert body["documents"][0]["status"] == "COMPLETE"


# ── Golden dataset ───────────────────────────────────────────────────────────
DATASET = "/registry/{useCaseId}/golden-dataset"
GOOD = (b'{"question": "How many days of leave?", "ground_truth": "25 days."}\n'
        b'{"question": "When is the canteen open?", "ground_truth": "07:15 to 15:45.", "contexts": ["It opens at 07:15."]}\n')


def _upload(s3, body: bytes, use_case: str = "hr"):
    s3.put_object(Bucket=BUCKET, Key=f"eval/{use_case}/upload.jsonl", Body=body)


def test_a_use_case_without_a_dataset_shows_none(aws):
    status, body = _call(_event(resource=DATASET))
    assert status == 200
    assert body["dataset"] is None and body["lastEvaluation"] is None
    assert body["evaluable"] is True and body["maxQuestions"] == 50


def test_upload_url_is_signed_for_the_staging_file(aws):
    status, body = _call(_event("POST", resource=DATASET, body={"size": len(GOOD)}))
    assert status == 201
    parsed = urlparse(body["uploadUrl"])
    assert parsed.path.endswith("/eval/hr/upload.jsonl")
    assert body["headers"] == {"Content-Type": "application/jsonl"}


@pytest.mark.parametrize("size", [0, 2 * 1024 * 1024, "10", True])
def test_upload_url_refuses_a_wrong_size(aws, size):
    assert _call(_event("POST", resource=DATASET, body={"size": size}))[0] == 400


def test_a_good_upload_becomes_the_dataset_with_who_uploaded_it(aws):
    s3, _ = aws
    _upload(s3, GOOD)
    status, body = _call(_event("PUT", resource=DATASET))
    assert status == 200 and body["count"] == 2 and body["warnings"] == []
    keys = {o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET, Prefix="eval/hr/")["Contents"]}
    assert keys == {"eval/hr/golden-dataset.jsonl"}, "the staging file is removed"
    status, shown = _call(_event(resource=DATASET))
    assert shown["dataset"]["count"] == 2
    assert shown["dataset"]["questions"][1]["contexts"] == ["It opens at 07:15."]
    assert shown["dataset"]["uploadedBy"] == "admin@example.com"


def test_a_bad_upload_is_refused_line_by_line_and_the_dataset_kept(aws):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key="eval/hr/golden-dataset.jsonl", Body=GOOD)
    _upload(s3, b'{"question": "ok", "ground_truth": "fine"}\nnot json\n'
                b'{"question": "", "groundTruth": "typo"}\n["a list"]\n')
    status, body = _call(_event("PUT", resource=DATASET))
    assert status == 400
    problems = body["details"]["problems"]
    assert any(p.startswith("line 2: isn't valid JSON") for p in problems)
    assert any("line 3: unknown field groundTruth" in p for p in problems)
    assert any(p.startswith("line 3: question is required") for p in problems)
    assert any(p.startswith("line 4: must be a JSON object") for p in problems)
    kept = s3.get_object(Bucket=BUCKET, Key="eval/hr/golden-dataset.jsonl")["Body"].read()
    assert kept == GOOD


def test_questions_without_a_correct_answer_are_saved_with_a_warning(aws):
    s3, _ = aws
    _upload(s3, b'{"question": "a"}\n{"question": "b", "ground_truth": "c"}\n')
    status, body = _call(_event("PUT", resource=DATASET))
    assert status == 200
    assert "1 question(s) have no ground_truth (line 1)" in body["warnings"][0]


def test_more_questions_than_the_evaluation_asks_are_refused(aws):
    s3, _ = aws
    _upload(s3, b"".join(b'{"question": "q%d", "ground_truth": "a"}\n' % i for i in range(51)))
    status, body = _call(_event("PUT", resource=DATASET))
    assert status == 400
    assert "51 questions" in body["details"]["problems"][0]


def test_put_without_an_upload_says_what_to_do(aws):
    status, body = _call(_event("PUT", resource=DATASET))
    assert status == 409 and "POST /registry/hr/golden-dataset" in body["error"]


def test_an_agent_use_case_takes_no_dataset(aws):
    _, ddb = aws
    ddb.Table("accelerator-use-case-registry").put_item(
        Item={"useCaseId": "agent", "runtime": "strands", "active": True})
    status, body = _call(_event(resource=DATASET, use_case="agent"))
    assert status == 200 and body["evaluable"] is False
    assert "strands use cases aren't evaluated yet" in body["notEvaluableReason"]
    assert _call(_event("POST", resource=DATASET, use_case="agent", body={"size": 10}))[0] == 400


def test_the_last_evaluation_is_shown(aws):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key="eval/hr/last-result.json",
                  Body=json.dumps({"status": "completed", "ragasScores": {"faithfulness": 0.9}}).encode())
    status, body = _call(_event(resource=DATASET))
    assert body["lastEvaluation"]["ragasScores"] == {"faithfulness": 0.9}


def test_delete_removes_the_dataset(aws):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key="eval/hr/golden-dataset.jsonl", Body=GOOD)
    assert _call(_event("DELETE", resource=DATASET))[0] == 200
    assert s3.list_objects_v2(Bucket=BUCKET, Prefix="eval/hr/").get("KeyCount") == 0
    assert _call(_event("DELETE", resource=DATASET))[0] == 404


def test_run_starts_the_evaluation_in_the_background(aws, monkeypatch):
    s3, _ = aws
    s3.put_object(Bucket=BUCKET, Key="eval/hr/golden-dataset.jsonl", Body=GOOD)
    monkeypatch.setenv("EVALUATION_FN", "accelerator-model-eval")
    import handler
    lam = MagicMock()
    monkeypatch.setattr(handler, "get_lambda_client", lambda: lam)
    status, body = _call(_event("POST", resource=DATASET + "/run"))
    assert status == 202 and body["status"] == "started"
    call = lam.invoke.call_args.kwargs
    assert call["FunctionName"] == "accelerator-model-eval" and call["InvocationType"] == "Event"
    assert json.loads(call["Payload"]) == {"useCaseId": "hr"}


def test_run_needs_a_dataset_and_a_registered_use_case(aws, monkeypatch):
    _, ddb = aws
    monkeypatch.setenv("EVALUATION_FN", "accelerator-model-eval")
    assert _call(_event("POST", resource=DATASET + "/run"))[0] == 409
    ddb.Table("accelerator-use-case-registry").put_item(
        Item={"useCaseId": "old", "runtime": "simple-rag", "active": False})
    assert _call(_event("POST", resource=DATASET + "/run", use_case="old"))[0] == 409
