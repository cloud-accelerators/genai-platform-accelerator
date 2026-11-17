"""Unit tests for reading text out of HTML, CSV and scanned PDF documents."""

import io
import os
from unittest.mock import MagicMock

import pytest

os.environ.update({
    "INGESTION_TABLE":              "accelerator-ingestion",
    "USE_CASE_REGISTRY_TABLE":      "accelerator-use-case-registry",
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})


def _s3_returning(body: bytes) -> MagicMock:
    s3 = MagicMock()
    s3.get_object.return_value = {"Body": io.BytesIO(body), "ETag": '"abc123"'}
    return s3


# ── HTML ─────────────────────────────────────────────────────────────────────
def test_html_keeps_readable_text_and_drops_scripts_and_styles():
    import handler
    text = handler.extract_html("""
        <html><head><title>Leave policy</title><style>p { color: red }</style></head>
        <body><script>var x = "secret";</script>
        <h1>Annual leave</h1><p>Staff get <b>28 days</b> a year.</p>
        <ul><li>Carry over 5 days</li><li>Buy up to 3 days</li></ul>
        <p>Fish &amp; chips on Fridays.</p></body></html>""")
    assert "secret" not in text
    assert "color" not in text
    assert text.split("\n\n") == [
        "Leave policy", "Annual leave", "Staff get 28 days a year.",
        "Carry over 5 days", "Buy up to 3 days", "Fish & chips on Fridays.",
    ]


def test_html_table_cells_stay_on_their_row():
    import handler
    text = handler.extract_html(
        "<table><tr><th>Grade</th><th>Days</th></tr><tr><td>A</td><td>30</td></tr></table>")
    assert text.split("\n\n") == ["Grade Days", "A 30"]


@pytest.mark.parametrize("key", ["documents/hr/page.html", "documents/hr/PAGE.HTM"])
def test_extract_text_reads_html_files(monkeypatch, key):
    import handler
    monkeypatch.setattr(handler, "get_s3_client", lambda: _s3_returning(b"<p>Hello there.</p>"))
    assert handler.extract_text(key, "bucket") == "Hello there."


# ── CSV ──────────────────────────────────────────────────────────────────────
def test_csv_labels_each_value_with_its_column():
    import handler
    text = handler.extract_csv("Region,Manager,Sales\nNorth,Ada Lovelace,120\nSouth,,95.\n")
    assert text.splitlines() == [
        "Region: North; Manager: Ada Lovelace; Sales: 120.",
        "Region: South; Sales: 95.",
    ]


def test_csv_handles_quoted_commas_extra_columns_and_blank_rows():
    import handler
    text = handler.extract_csv('Name,Note\n"Smith, J","Says ""hi"""\n\nLee,ok,spare\n')
    assert text.splitlines() == [
        'Name: Smith, J; Note: Says "hi".',
        "Name: Lee; Note: ok; Column 3: spare.",
    ]


def test_csv_with_only_a_header_or_nothing_is_empty():
    import handler
    assert handler.extract_csv("Region,Sales\n") == ""
    assert handler.extract_csv("") == ""


def test_extract_text_reads_csv_files_with_a_byte_order_mark(monkeypatch):
    import handler
    monkeypatch.setattr(handler, "get_s3_client",
                        lambda: _s3_returning("﻿Region,Sales\nNorth,120\n".encode()))
    assert handler.extract_text("documents/hr/sales.csv", "bucket") == "Region: North; Sales: 120."


def test_unsupported_file_type_is_refused(monkeypatch):
    import handler
    monkeypatch.setattr(handler, "get_s3_client", lambda: _s3_returning(b"x"))
    with pytest.raises(ValueError, match=r"Unsupported file type: \.xlsx"):
        handler.extract_text("documents/hr/sales.xlsx", "bucket")


# ── Scanned PDFs (Textract) ──────────────────────────────────────────────────
def _line(text: str, page: int) -> dict:
    return {"BlockType": "LINE", "Text": text, "Page": page}


def _textract(*results: dict) -> MagicMock:
    client = MagicMock()
    client.start_document_text_detection.return_value = {"JobId": "job-1"}
    client.get_document_text_detection.side_effect = list(results)
    return client


def test_scanned_pdf_reads_every_page_in_order_across_result_pages(monkeypatch):
    import handler
    client = _textract(
        {"JobStatus": "IN_PROGRESS"},
        {"JobStatus": "SUCCEEDED", "NextToken": "t1",
         "Blocks": [{"BlockType": "PAGE", "Page": 1}, _line("Page one, line one", 1),
                    _line("Page one, line two", 1)]},
        {"JobStatus": "SUCCEEDED",
         "Blocks": [_line("Page two", 2), {"BlockType": "WORD", "Text": "Page", "Page": 2}]},
    )
    monkeypatch.setattr(handler, "_get_textract_client", lambda: client)
    monkeypatch.setattr(handler.time, "sleep", lambda s: None)

    text = handler._ocr_pdf("documents/hr/scan.pdf", "bucket", '"abc123"', lambda: 600_000)

    assert text == "Page one, line one\nPage one, line two\n\nPage two"
    assert client.get_document_text_detection.call_args.kwargs["NextToken"] == "t1"


def test_scanned_pdf_retry_reuses_the_same_textract_job(monkeypatch):
    import handler
    tokens = []
    for _ in range(2):
        client = _textract({"JobStatus": "SUCCEEDED", "Blocks": [_line("Hi", 1)]})
        monkeypatch.setattr(handler, "_get_textract_client", lambda c=client: c)
        handler._ocr_pdf("documents/hr/scan.pdf", "bucket", '"abc123"', lambda: 600_000)
        tokens.append(client.start_document_text_detection.call_args.kwargs["ClientRequestToken"])
    assert tokens[0] == tokens[1]
    assert len(tokens[0]) <= 64

    # A new version of the file is a new job
    client = _textract({"JobStatus": "SUCCEEDED", "Blocks": []})
    monkeypatch.setattr(handler, "_get_textract_client", lambda: client)
    handler._ocr_pdf("documents/hr/scan.pdf", "bucket", '"def456"', lambda: 600_000)
    assert client.start_document_text_detection.call_args.kwargs["ClientRequestToken"] != tokens[0]


def test_scanned_pdf_still_running_when_time_runs_out(monkeypatch):
    import handler
    client = MagicMock()
    client.start_document_text_detection.return_value = {"JobId": "job-1"}
    client.get_document_text_detection.return_value = {"JobStatus": "IN_PROGRESS"}
    monkeypatch.setattr(handler, "_get_textract_client", lambda: client)
    monkeypatch.setattr(handler.time, "sleep", lambda s: None)
    left = iter([200_000, 100_000, 30_000])

    with pytest.raises(handler.TextractStillRunning):
        handler._ocr_pdf("documents/hr/scan.pdf", "bucket", "", lambda: next(left))
    assert client.get_document_text_detection.call_count == 2


def test_scanned_pdf_textract_failure_is_raised(monkeypatch):
    import handler
    client = _textract({"JobStatus": "FAILED", "StatusMessage": "Unsupported document"})
    monkeypatch.setattr(handler, "_get_textract_client", lambda: client)
    with pytest.raises(RuntimeError, match="Unsupported document"):
        handler._ocr_pdf("documents/hr/scan.pdf", "bucket", "", lambda: 600_000)


def test_textract_still_running_leaves_the_document_processing(monkeypatch):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "opensearch")
    table = MagicMock()
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)

    def still_running(key, bucket, time_left_ms=None):
        raise handler.TextractStillRunning("still going")
    monkeypatch.setattr(handler, "extract_text", still_running)

    with pytest.raises(handler.TextractStillRunning):
        handler.ingest_document("bucket", "documents/hr/scan.pdf")

    # Only the PROCESSING record was written: no FAILED status, no error count
    assert table.put_item.call_args.kwargs["Item"]["status"] == "PROCESSING"
    table.update_item.assert_not_called()


@pytest.mark.parametrize("ext", ["pdf", "docx", "html", "htm", "csv", "txt", "md"])
def test_every_listed_file_type_has_a_reader(monkeypatch, ext):
    # The documents API offers uploads of INGESTED_FILE_TYPES, so each must be read here
    import handler
    from utils import INGESTED_FILE_TYPES
    assert ext in INGESTED_FILE_TYPES
    assert set(INGESTED_FILE_TYPES) == {"pdf", "docx", "html", "htm", "csv", "txt", "md"}
    monkeypatch.setattr(handler, "get_s3_client", lambda: _s3_returning(b"Hello there."))
    monkeypatch.setattr(handler, "_extract_pdf", lambda *a: "pdf text")
    monkeypatch.setattr(handler, "_extract_docx", lambda b: "docx text")
    assert isinstance(handler.extract_text(f"documents/hr/file.{ext}", "bucket"), str)
