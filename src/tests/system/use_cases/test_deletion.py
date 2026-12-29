"""A deregistered use case is deleted for good: its documents, index, golden dataset and conversations go, and its ID can be reused.

Uses system-test-delete, which the tests register every run: it gets a document,
a golden dataset and a conversation, is refused deletion while registered, is
deregistered and deleted, and then must have nothing left but the record of its
deletion. The
next run registers it again, which checks the ID can be reused.
"""

import time

import pytest

USE_CASE = "system-test-delete"
KEY = f"documents/{USE_CASE}/canteen-hours.txt"
DATASET_KEY = f"eval/{USE_CASE}/golden-dataset.jsonl"
FACT = "The Harbourline Logistics staff canteen opens at 07:15 and closes at 15:45."


@pytest.fixture(scope="module")
def used(deployment, api, test_use_cases, upload_and_ingest, tmp_path_factory) -> str:
    """The use case with a document indexed, a golden dataset and one conversation; returns the session ID."""
    path = tmp_path_factory.mktemp("delete") / "canteen-hours.txt"
    path.write_text(FACT + "\n")
    ingested = upload_and_ingest({"doc": (path, KEY)}).get("doc")
    assert ingested and ingested["status"] == "COMPLETE", ingested
    deployment.session.client("s3").put_object(
        Bucket=deployment.outputs["KnowledgeBucketName"], Key=DATASET_KEY,
        Body=b'{"question": "When does the canteen open?", "ground_truth": "At 07:15."}\n')
    status, body = api.call("POST", f"/query?useCaseId={USE_CASE}", {"query": "When does the canteen open?"})
    assert status == 200, body
    return body["sessionId"]


def _deletion(api) -> dict:
    status, body = api.call("GET", f"/registry/{USE_CASE}/deletion")
    assert status == 200, body
    return body["deletions"][0] if body["deletions"] else {}


def test_a_registered_use_case_cant_be_deleted(api, used):
    status, body = api.call("POST", f"/registry/{USE_CASE}/deletion")
    assert status == 409 and "Deregister" in body["error"], body


def test_a_deregistered_use_case_is_deleted_with_its_data(deployment, api, used, test_user_id):
    assert api.call("DELETE", f"/registry/{USE_CASE}")[0] == 200
    status, started = api.call("POST", f"/registry/{USE_CASE}/deletion")
    assert status == 202, started

    deadline = time.monotonic() + 600
    deletion = started
    while deletion.get("status") == "RUNNING" and time.monotonic() < deadline:
        time.sleep(10)
        deletion = _deletion(api)
    assert deletion.get("status") == "COMPLETE", deletion
    assert deletion["counts"]["documents"] >= 1 and deletion["counts"]["conversations"] >= 1, deletion

    # Gone: the use case, its documents, its golden dataset, its index and its conversation
    assert api.call("GET", f"/registry/{USE_CASE}")[0] == 404
    s3, bucket = deployment.session.client("s3"), deployment.outputs["KnowledgeBucketName"]
    for prefix in (f"documents/{USE_CASE}/", f"eval/{USE_CASE}/"):
        listed = s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
        assert listed.get("KeyCount", 0) == 0, listed.get("Contents")
    assert deletion["counts"]["evaluation"] >= 1, deletion
    if deployment.config.get("vectorStoreBackend", "s3vectors") == "s3vectors":
        indexes = deployment.session.client("s3vectors").list_indexes(
            vectorBucketName=deployment.names.vector_bucket)["indexes"]
        assert USE_CASE not in {i["indexName"] for i in indexes}
    assert api.call("GET", f"/sessions/{used}")[0] == 404

    # Kept: the record of who deleted it and when
    status, listing = api.call("GET", "/registry?includeDeregistered=true")
    assert status == 200, listing
    assert any(d["deletedUseCaseId"] == USE_CASE and d["status"] == "COMPLETE" for d in listing["deletions"])

    # Kept: the history of its changes, which ends with its deletion a few seconds later
    deadline = time.monotonic() + 90
    changes: list[dict] = []
    while (not changes or changes[0]["kind"] != "deleted") and time.monotonic() < deadline:
        time.sleep(3)
        status, history = api.call("GET", f"/registry/{USE_CASE}/changes")
        assert status == 200, history
        changes = history["changes"]
    assert changes[0]["kind"] == "deleted" and changes[0]["changedBy"] == test_user_id, changes[0]
    assert changes[1]["kind"] == "deregistered", changes[1]
