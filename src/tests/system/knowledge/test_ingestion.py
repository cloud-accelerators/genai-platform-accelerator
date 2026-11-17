"""Uploaded documents are indexed: text, scanned PDFs read with Textract (one page and several), HTML and CSV."""

import pytest

DOCUMENTS = [
    "remote-working-policy.txt",
    "cycle-to-work-scheme-scanned.pdf",
    "family-leave-guide-scanned.pdf",
    "night-shift-guide.html",
    "regional-offices.csv",
]


@pytest.mark.parametrize("name", DOCUMENTS)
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


def test_second_page_of_a_scanned_pdf_is_read(api, test_use_cases, test_documents):
    # The figure is only on page 2 of an image-only PDF
    result = api.ask("system-test", "How much is the Kestrel childcare fund grant?")
    assert result["httpStatus"] == 200, result
    assert "2,460" in result["answer"] or "2460" in result["answer"], result["answer"]


def test_html_page_is_read_without_its_scripts(api, test_use_cases, test_documents):
    # The page's script holds a different figure, which mustn't be indexed
    result = api.ask("system-test", "What is the night-shift meal voucher worth?")
    assert result["httpStatus"] == 200, result
    assert "17" in result["answer"], result["answer"]
    assert "99" not in result["answer"], result["answer"]


def test_csv_row_is_read_with_its_column_names(api, test_use_cases, test_documents):
    result = api.ask("system-test", "How many car parking spaces does the Dunmore office have?")
    assert result["httpStatus"] == 200, result
    assert "64" in result["answer"], result["answer"]
