"""Smoke: uploaded documents are indexed, including a scanned PDF (smoke test guide, step 4)."""

import pytest


@pytest.mark.parametrize("name", ["remote-working-policy.txt", "cycle-to-work-scheme-scanned.pdf"])
def test_document_is_indexed(test_documents, name):
    record = test_documents.get(name)
    assert record, f"{name} wasn't ingested within 5 minutes"
    assert record["status"] == "COMPLETE", record
    assert int(record.get("chunksIndexed", 0)) >= 1, record


def test_scanned_pdf_is_read_with_textract(api, test_use_cases, test_documents):
    # The PDF is an image with no text layer, so only Textract can read the figure
    result = api.ask("system-test", "How much can staff borrow for a bicycle?")
    assert result["httpStatus"] == 200, result
    assert "1,180" in result["answer"] or "1180" in result["answer"], result["answer"]
