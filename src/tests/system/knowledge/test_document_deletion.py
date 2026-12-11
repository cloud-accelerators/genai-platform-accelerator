"""A document deleted from the knowledge bucket stops being retrieved.

Uploads a document with a made-up fact to the system-test use case, deletes
it once it's indexed, waits for ingestion to mark it DELETED, then checks the
fact is no longer in answers or sources. The Knowledge Base version of this
test is in test_knowledge_base.py.
"""

from conftest import delete_document, wait_for_status

FACT_QUESTION = "What is the Harbourline Logistics parking permit fee?"
FACT = "The Harbourline Logistics staff parking permit costs 270 pounds a year, paid through the Copperfield portal."
KEY = "documents/system-test/parking-permit-policy.txt"


def test_deleted_document_is_no_longer_retrieved(deployment, api, test_use_cases, upload_and_ingest, tmp_path):
    path = tmp_path / "parking-permit-policy.txt"
    path.write_text(FACT + "\n")
    ingested = upload_and_ingest({"policy": (path, KEY)}).get("policy")
    assert ingested and ingested["status"] == "COMPLETE", ingested

    delete_document(deployment, KEY)
    record = wait_for_status(deployment, KEY, ("DELETED",))
    assert record.get("status") == "DELETED", f"not marked DELETED within 5 minutes: {record}"
    if deployment.counts_chunks:
        assert int(record.get("chunksDeleted", 0)) >= 1, record

    result = api.ask("system-test", FACT_QUESTION)
    assert result["httpStatus"] == 200, result
    assert "270" not in result.get("answer", ""), result["answer"]
    assert KEY not in result.get("sources", []), result.get("sources")
