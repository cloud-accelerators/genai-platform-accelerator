"""Unit tests for reading text out of HTML, CSV and scanned PDF documents."""

import io
import os
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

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


def _textract_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "GetDocumentTextDetection")


def _read_scan(monkeypatch, client: MagicMock, time_left_ms=lambda: 600_000) -> tuple[list, object]:
    """Read a scanned PDF with `client`; returns the waits and the text, or the ClientError raised."""
    import handler
    waits: list = []
    monkeypatch.setattr(handler, "_get_textract_client", lambda: client)
    monkeypatch.setattr(handler.time, "sleep", waits.append)
    try:
        return waits, handler._ocr_pdf("documents/hr/scan.pdf", "bucket", "", time_left_ms)
    except ClientError as exc:
        return waits, exc


def test_a_new_textract_job_not_recognised_yet_is_retried(monkeypatch):
    client = _textract(
        _textract_error("InvalidJobIdException"),
        _textract_error("InvalidJobIdException"),
        {"JobStatus": "IN_PROGRESS"},
        {"JobStatus": "SUCCEEDED", "Blocks": [_line("Hi", 1)]},
    )
    waits, text = _read_scan(monkeypatch, client)
    assert text == "Hi"
    assert len(waits) == 3
    # The same job is asked for again, never a second one started
    client.start_document_text_detection.assert_called_once()
    assert {c.kwargs["JobId"] for c in client.get_document_text_detection.call_args_list} == {"job-1"}


def test_a_textract_job_id_that_stays_invalid_is_raised(monkeypatch):
    import handler
    client = _textract()
    client.get_document_text_detection.side_effect = _textract_error("InvalidJobIdException")
    waits, exc = _read_scan(monkeypatch, client)
    assert exc.response["Error"]["Code"] == "InvalidJobIdException"
    assert client.get_document_text_detection.call_count == handler.TEXTRACT_NEW_JOB_RETRIES + 1
    assert sum(waits) == 60


def test_an_invalid_textract_job_id_is_raised_when_there_is_no_time_to_retry(monkeypatch):
    import handler
    client = _textract()
    client.get_document_text_detection.side_effect = _textract_error("InvalidJobIdException")
    # Time for a call, but another wait would run into the safety margin
    waits, exc = _read_scan(monkeypatch, client, lambda: handler.TEXTRACT_SAFETY_MS + 1_000)
    assert exc.response["Error"]["Code"] == "InvalidJobIdException"
    assert waits == []


def test_other_textract_errors_are_not_retried(monkeypatch):
    client = _textract(_textract_error("AccessDeniedException"))
    waits, exc = _read_scan(monkeypatch, client)
    assert exc.response["Error"]["Code"] == "AccessDeniedException"
    assert waits == []


def test_a_textract_job_id_that_becomes_invalid_later_is_not_retried(monkeypatch):
    client = _textract({"JobStatus": "IN_PROGRESS"}, _textract_error("InvalidJobIdException"))
    waits, exc = _read_scan(monkeypatch, client)
    assert exc.response["Error"]["Code"] == "InvalidJobIdException"
    # The one wait is for the job in progress, not a retry
    assert len(waits) == 1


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


# ── PDFs page by page ────────────────────────────────────────────────────────
def _pdf(monkeypatch, layer, ocr=None):
    """Read a PDF whose text layer is `layer` (None: unreadable) and whose Textract result is `ocr`."""
    import handler
    calls = []
    monkeypatch.setattr(handler, "_pdf_text_layer", lambda b: layer)

    def ocr_pages(key, bucket, etag, time_left_ms):
        calls.append(key)
        return ocr or {}
    monkeypatch.setattr(handler, "_ocr_pdf_pages", ocr_pages)
    return handler._extract_pdf(b"%PDF", "documents/hr/a.pdf", "bucket", '"e"', lambda: 600_000), calls


def test_a_short_digital_pdf_is_read_from_its_text_layer(monkeypatch):
    # TextEdit's "Save as PDF" of one sentence: real text, under 100 characters
    text, calls = _pdf(monkeypatch, ["You can get up to 10 flexi days in a year."])
    assert text == "You can get up to 10 flexi days in a year."
    assert calls == []


def test_a_scanned_pdf_is_read_with_textract(monkeypatch):
    text, calls = _pdf(monkeypatch, ["", "  "], {1: "Page one", 2: "Page two"})
    assert text == "Page one\n\nPage two"
    assert len(calls) == 1


def test_a_scanned_page_in_a_digital_pdf_is_read_with_textract(monkeypatch):
    layer = ["The digital first page has plenty of text on it.", "", "The digital third page, also with text."]
    ocr = {1: "OCR of page one", 2: "The scanned second page", 3: "OCR of page three"}
    text, calls = _pdf(monkeypatch, layer, ocr)
    # Digital pages keep their own text; only the scanned page comes from Textract
    assert text.split("\n\n") == [layer[0], "The scanned second page", layer[2]]
    assert len(calls) == 1


def test_an_unreadable_pdf_is_read_with_textract(monkeypatch):
    text, calls = _pdf(monkeypatch, None, {1: "Recovered text"})
    assert text == "Recovered text"
    assert len(calls) == 1


# ── Short documents ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("strategy", ["fixed", "semantic", "hierarchical"])
def test_a_document_too_short_to_split_is_kept_whole(monkeypatch, strategy):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "opensearch")
    table = MagicMock()
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    table.get_item.return_value = {"Item": {"useCaseId": "hr", "chunkStrategy": strategy}}
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)
    monkeypatch.setattr(handler, "extract_text",
                        lambda key, bucket, time_left_ms=None: "  Up to 10 flexi days a year.\n")
    monkeypatch.setattr(handler, "get_embedding", lambda text, purpose="query": [0.1] * 4)
    store = MagicMock()
    store.delete_by_document.return_value = 0
    monkeypatch.setattr(handler, "get_vector_store", lambda backend=None: store)

    result = handler.ingest_document("bucket", "documents/hr/flexi.txt")

    assert result["chunksIndexed"] == 1
    assert store.index_chunk.call_args.args[2]["text"] == "Up to 10 flexi days a year."


def test_an_empty_document_still_gives_no_chunks(monkeypatch):
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "opensearch")
    dynamodb = MagicMock()
    monkeypatch.setattr(handler, "get_dynamodb_resource", lambda: dynamodb)
    monkeypatch.setattr(handler, "extract_text", lambda key, bucket, time_left_ms=None: "  \n ")
    store = MagicMock()
    store.delete_by_document.return_value = 0
    monkeypatch.setattr(handler, "get_vector_store", lambda backend=None: store)

    assert handler.ingest_document("bucket", "documents/hr/blank.txt")["chunksIndexed"] == 0
    store.index_chunk.assert_not_called()
