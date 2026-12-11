"""Uploaded documents are indexed: text, PDFs (digital, scanned, mixed and one sentence long), HTML and CSV."""

import pytest

DOCUMENTS = [
    "remote-working-policy.txt",
    "cycle-to-work-scheme-scanned.pdf",
    "family-leave-guide-scanned.pdf",
    "night-shift-guide.html",
    "regional-offices.csv",
    "volunteering-days.pdf",
    "expenses-guide-mixed.pdf",
]


@pytest.fixture
def reads_scans(deployment):
    """Skips where nothing reads scanned pages: the Knowledge Base Foundation creates, with Bedrock's default parser."""
    config = deployment.config
    if (deployment.vector_store_backend == "bedrock-kb" and not config.get("bedrockKnowledgeBaseId")
            and not config.get("knowledgeBaseParsingModelId")):
        pytest.skip("the Knowledge Base's default parser reads only text: set knowledgeBaseParsingModelId")


@pytest.mark.parametrize("name", DOCUMENTS)
def test_document_is_indexed(deployment, test_documents, name):
    record = test_documents.get(name)
    assert record, f"{name} wasn't ingested within 5 minutes"
    assert record["status"] == "COMPLETE", record
    if deployment.counts_chunks:
        assert int(record.get("chunksIndexed", 0)) >= 1, record


def test_scanned_pdf_is_read_with_textract(reads_scans, api, test_use_cases, test_documents):
    # The PDF is an image with no text layer, so only Textract (or a Knowledge Base's parsing model) can read the figure
    result = api.ask("system-test", "How much can staff borrow for a bicycle?")
    assert result["httpStatus"] == 200, result
    assert "1,180" in result["answer"] or "1180" in result["answer"], result["answer"]


def test_second_page_of_a_scanned_pdf_is_read(reads_scans, api, test_use_cases, test_documents):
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


def test_a_one_sentence_document_is_indexed_whole(deployment, api, test_use_cases, test_documents):
    # 49 characters: shorter than the chunkers keep, so the document is kept as one passage
    if deployment.counts_chunks:
        assert int(test_documents["volunteering-days.pdf"]["chunksIndexed"]) == 1
    result = api.ask("system-test", "How many volunteering days do Harbourline staff get?")
    assert result["httpStatus"] == 200, result
    assert "6" in result["answer"], result["answer"]


def test_a_scanned_page_in_a_digital_pdf_is_read(reads_scans, api, test_use_cases, test_documents):
    # Page 1 has a text layer; the figure is only on page 2, which is an image
    result = api.ask("system-test", "How much is paid for an overnight stay in London?")
    assert result["httpStatus"] == 200, result
    assert "132" in result["answer"], result["answer"]
