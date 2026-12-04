"""A file uploaded outside any use case's folder isn't indexed: its folder decides who may read it."""

import uuid

from conftest import wait_for_status


def test_a_file_outside_a_use_case_folder_is_skipped(deployment):
    bucket = deployment.outputs["KnowledgeBucketName"]
    key = f"documents/system-test-outside-{uuid.uuid4().hex[:8]}.txt"
    s3 = deployment.session.client("s3")
    s3.put_object(Bucket=bucket, Key=key, Body=b"The bike shed is painted green.")
    record: dict = {}
    try:
        record = wait_for_status(deployment, key, ("SKIPPED", "COMPLETE", "FAILED"))
        assert record.get("status") == "SKIPPED", record
        assert "documents/<useCaseId>/" in record.get("errorMessage", ""), record
        assert "indexName" not in record, record
    finally:
        s3.delete_object(Bucket=bucket, Key=key)
        # The test clean-up only knows the use cases' folders; ingestion won't recreate the record
        if record.get("documentId"):
            table = deployment.session.resource("dynamodb").Table(deployment.names.table("ingestion"))
            table.delete_item(Key={"documentId": record["documentId"]})
