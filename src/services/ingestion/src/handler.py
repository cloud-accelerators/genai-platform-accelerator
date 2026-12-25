"""
Document Ingestion Lambda — chunks, embeds and indexes documents uploaded to S3, and removes deleted ones.

Triggered through SQS by S3 object-created and object-removed events on the
knowledge bucket under prefix: documents/

Supports three chunking strategies per use case:
  fixed        — word-count windows (simple, fast)
  semantic     — sentence-boundary splits with embedding similarity
  hierarchical — parent/child chunks (full section + sub-paragraphs)

Also handles:
  - PDF extraction page by page: from the text layer with pypdf, and pages with
    almost no text (scans) with Amazon Textract's asynchronous text detection,
    any number of pages
  - A document too short to split is kept as one passage
  - DOCX extraction via python-docx
  - HTML (readable text only) and CSV (one line per row, values labelled
    with their column), with the standard library
  - Plain text and Markdown
  - Stale chunk invalidation when a document is re-uploaded
  - Deleting a document's chunks when the document is deleted (status DELETED)
  - Ingestion status tracking in DynamoDB
  - Pluggable vector store: opensearch | s3vectors | bedrock-kb, chosen by the
    use case's vectorStoreBackend or else the deployment's

bedrock-kb mode: skips custom chunking/embedding/indexing entirely.
BKB handles these steps internally. The Lambda writes a metadata file next to
the document (``<key>.metadata.json`` with the use case's index name, which
inbound-rag filters on), starts a sync of the data source, waits for it and
records the result. Bedrock runs one sync per data source at a time, so a
sync already running is waited for; if it doesn't finish in time the message
is retried through SQS. The trade-off is that custom chunk strategies
(fixed/semantic/hierarchical) are unavailable — BKB uses its own managed
chunking configuration. When a document is deleted, the Lambda deletes its
metadata file and syncs again, which removes the document from the Knowledge
Base (status DELETING, then DELETED).

S3 events arrive through a standard queue, so they can arrive out of order. A
delete is skipped when the document exists again by the time it's handled
(uploaded again since, or only an old version was deleted), and an upload is
skipped when the document has been deleted since.
"""

import csv
import hashlib
import io
import json
import os
import re
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import unquote, unquote_plus

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

import boto3
from aws_lambda_powertools.metrics import MetricUnit, single_metric
from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.exceptions import ClientError
from utils import (
    DOCUMENT,
    INGESTED_FILE_TYPES,
    UPLOADED_BY_META,
    document_id,
    get_dynamodb_resource,
    get_embedding,
    get_s3_client,
    get_vector_store,
    kb_data_source_id,
    knowledge_index,
    logger,
    metrics,
    tracer,
    vector_store_backend,
)

CHUNK_SIZE                = int(os.environ.get("CHUNK_SIZE", "500"))
CHUNK_OVERLAP             = int(os.environ.get("CHUNK_OVERLAP", "50"))
BEDROCK_KB_ID             = os.environ.get("BEDROCK_KB_ID", "")
# Bedrock reads a document's metadata from an S3 object of this name beside it
BKB_METADATA_SUFFIX       = ".metadata.json"
BKB_POLL_SECONDS          = 15
# Stop waiting for a sync this long before the Lambda times out
BKB_SAFETY_MS             = 60_000
BKB_DONE_STATUSES         = ("COMPLETE", "FAILED", "STOPPED")
TEXTRACT_POLL_SECONDS     = 5
# A PDF page with less text than this has no real text layer (a scan), so it's read with Textract
MIN_PAGE_TEXT_CHARS       = 20
# Stop waiting for Textract this long before the Lambda times out
TEXTRACT_SAFETY_MS        = 60_000
# Textract may not recognise a new job's ID straight away: retry for up to a minute
TEXTRACT_NEW_JOB_RETRIES  = 12
# What S3 returns from HeadObject for a missing object
S3_MISSING_CODES          = ("404", "NoSuchKey", "NotFound")

_bedrock_agent = None


def _get_bedrock_agent_client():
    global _bedrock_agent
    if _bedrock_agent is None:
        _bedrock_agent = boto3.client("bedrock-agent")
    return _bedrock_agent


# ── Text extraction ───────────────────────────────────────────────────────────
class TextractStillRunning(Exception):
    """Textract hadn't finished reading a scanned PDF in time; SQS retries the document."""


def extract_text(s3_key: str, bucket: str,
                 time_left_ms: Callable[[], int] = lambda: 600_000) -> str:
    ext = s3_key.lower().rsplit(".", 1)[-1]
    if ext not in INGESTED_FILE_TYPES:
        raise ValueError(f"Unsupported file type: .{ext}")
    obj = get_s3_client().get_object(Bucket=bucket, Key=s3_key)

    if ext in ("txt", "md"):
        return obj["Body"].read().decode("utf-8", errors="ignore")

    if ext == "pdf":
        return _extract_pdf(obj["Body"].read(), s3_key, bucket, obj.get("ETag", ""), time_left_ms)

    if ext in ("docx",):
        return _extract_docx(obj["Body"].read())

    if ext in ("html", "htm"):
        return extract_html(obj["Body"].read().decode("utf-8", errors="ignore"))

    if ext == "csv":
        # utf-8-sig drops the byte order mark Excel puts at the start
        return extract_csv(obj["Body"].read().decode("utf-8-sig", errors="ignore"))

    raise ValueError(f"Unsupported file type: .{ext}")


def _pdf_text_layer(pdf_bytes: bytes) -> list[str] | None:
    """Each page's text from the PDF's text layer, or None if pypdf can't read the file."""
    try:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        return [page.extract_text() or "" for page in reader.pages]
    except Exception:
        logger.warning("pdf_text_layer_unreadable", exc_info=True)
        return None


def _extract_pdf(pdf_bytes: bytes, s3_key: str, bucket: str, etag: str,  # noqa: PLR0913
                 time_left_ms: Callable[[], int]) -> str:
    """Read each page from the PDF's text layer, and pages without one with Textract.

    A page with almost no text (a scan, or a scanned page in a digital PDF) is
    read with Textract; the rest come from the text layer, which is quicker and
    free. Textract only runs when some page needs it.
    """
    layer = _pdf_text_layer(pdf_bytes)
    if layer is None:
        return _ocr_pdf(s3_key, bucket, etag, time_left_ms)
    scanned = [i for i, text in enumerate(layer) if len(text.strip()) < MIN_PAGE_TEXT_CHARS]
    if not scanned:
        return "\n\n".join(layer)

    logger.info("pdf_pages_for_ocr", extra=dict(pages=len(layer), scanned=len(scanned)))
    ocr = _ocr_pdf_pages(s3_key, bucket, etag, time_left_ms)
    # Textract numbers pages from 1
    pages = [ocr.get(i + 1, "") if i in scanned else text for i, text in enumerate(layer)]
    return "\n\n".join(p for p in pages if p.strip())


_textract = None


def _get_textract_client():
    global _textract
    if _textract is None:
        _textract = boto3.client("textract")
    return _textract


def _ocr_pdf(s3_key: str, bucket: str, etag: str, time_left_ms: Callable[[], int]) -> str:
    """Every page of a scanned PDF, read with Textract, in page order."""
    pages = _ocr_pdf_pages(s3_key, bucket, etag, time_left_ms)
    return "\n\n".join(pages[p] for p in sorted(pages))


def _first_textract_result(textract, job_id: str, time_left_ms: Callable[[], int]) -> dict:
    """The first result for a job that's just started, once Textract recognises its ID.

    Only InvalidJobIdException is retried. It's raised if the ID is still
    invalid after the last retry, or when there's no time for another.
    """
    retries = 0
    while True:
        try:
            return textract.get_document_text_detection(JobId=job_id, MaxResults=1000)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "InvalidJobIdException":
                raise
            out_of_time = time_left_ms() - TEXTRACT_POLL_SECONDS * 1000 <= TEXTRACT_SAFETY_MS
            if retries >= TEXTRACT_NEW_JOB_RETRIES or out_of_time:
                raise
        retries += 1
        logger.info("textract_job_not_recognised_yet", extra=dict(job_id=job_id, retry=retries))
        time.sleep(TEXTRACT_POLL_SECONDS)


@tracer.capture_method
def _ocr_pdf_pages(s3_key: str, bucket: str, etag: str,
                   time_left_ms: Callable[[], int]) -> dict[int, str]:
    """Read a PDF of any length with Textract's asynchronous text detection, by page number.

    The synchronous API reads one page only. The job's request token comes
    from the object and its ETag, so when this invocation runs out of time
    and SQS retries the document, Textract hands back the same job instead
    of starting another.

    Raises:
        TextractStillRunning: the job hadn't finished before the Lambda's time ran out.
        RuntimeError: Textract couldn't read the document.
        ClientError: a Textract call failed, or the new job's ID stayed invalid.
    """
    textract = _get_textract_client()
    token    = hashlib.sha256(f"{bucket}/{s3_key}/{etag}".encode()).hexdigest()[:64]
    job_id   = textract.start_document_text_detection(
        DocumentLocation={"S3Object": {"Bucket": bucket, "Name": s3_key}},
        ClientRequestToken=token,
    )["JobId"]
    logger.info("textract_job_started", extra=dict(job_id=job_id))

    resp: dict | None = None
    while time_left_ms() > TEXTRACT_SAFETY_MS:
        if resp is None:
            resp = _first_textract_result(textract, job_id, time_left_ms)
        else:
            resp = textract.get_document_text_detection(JobId=job_id, MaxResults=1000)
        status = resp["JobStatus"]
        if status == "IN_PROGRESS":
            time.sleep(TEXTRACT_POLL_SECONDS)
            continue
        if status == "FAILED":
            raise RuntimeError(f"Textract couldn't read {s3_key}: {resp.get('StatusMessage', 'no reason given')}")
        if status == "PARTIAL_SUCCESS":
            logger.warning("textract_partial_success",
                           extra=dict(job_id=job_id, warnings=resp.get("Warnings", [])))

        pages: dict[int, list[str]] = {}
        while True:
            for block in resp.get("Blocks", []):
                if block["BlockType"] == "LINE":
                    pages.setdefault(block.get("Page", 1), []).append(block["Text"])
            if not resp.get("NextToken"):
                break
            resp = textract.get_document_text_detection(
                JobId=job_id, MaxResults=1000, NextToken=resp["NextToken"])
        logger.info("textract_job_complete", extra=dict(job_id=job_id, pages=len(pages)))
        return {page: "\n".join(lines) for page, lines in pages.items()}

    raise TextractStillRunning(f"Textract job {job_id} for {s3_key} is still running")


# Elements that hold no readable text
_HTML_SKIPPED = {"script", "style", "noscript", "template", "svg"}
# Elements that start a new block of text
_HTML_BLOCKS  = {"p", "div", "section", "article", "header", "footer", "main", "aside", "nav",
                 "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "table", "tr",
                 "blockquote", "pre", "dl", "dt", "dd", "figcaption", "title", "br", "hr"}


class _HtmlText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _HTML_SKIPPED:
            self._skipping += 1
        elif tag in _HTML_BLOCKS:
            self.parts.append("\n\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _HTML_SKIPPED:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _HTML_BLOCKS:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def extract_html(html: str) -> str:
    """Return a web page's readable text, one block (heading, paragraph, list item) per paragraph."""
    parser = _HtmlText()
    parser.feed(html)
    parser.close()
    blocks = re.split(r"\n\s*\n", "".join(parser.parts))
    return "\n\n".join(b for b in (" ".join(block.split()) for block in blocks) if b)


def extract_csv(text: str) -> str:
    """Return a CSV file as one line per row, each value labelled with its column.

    The first row holds the column names. "Region: North; Sales: 120." keeps a
    row's meaning in any chunk it lands in, and the full stop lets the
    sentence chunker split between rows.
    """
    rows = [r for r in csv.reader(io.StringIO(text)) if any(v.strip() for v in r)]
    if not rows:
        return ""
    headers = [h.strip() for h in rows[0]]
    lines   = []
    for row in rows[1:]:
        values = [
            f"{headers[i] if i < len(headers) and headers[i] else f'Column {i + 1}'}: {v.strip()}"
            for i, v in enumerate(row) if v.strip()
        ]
        line = "; ".join(values)
        lines.append(line if line.endswith((".", "!", "?")) else line + ".")
    return "\n".join(lines)


def _extract_docx(docx_bytes: bytes) -> str:
    try:
        import docx
        doc = docx.Document(io.BytesIO(docx_bytes))
        return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
    except Exception as exc:
        raise ValueError(f"DOCX extraction failed: {exc}")


# ── Chunking strategies ───────────────────────────────────────────────────────
def chunk_fixed(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    words  = text.split()
    chunks = []
    i = 0
    while i < len(words):
        chunks.append(" ".join(words[i:i + size]))
        i += size - overlap
    return [c for c in chunks if len(c.strip()) > 50]


def chunk_semantic(text: str, max_chunk_words: int = CHUNK_SIZE) -> list[str]:
    """
    Split text into chunks at sentence boundaries.

    Groups sentences until the chunk would exceed
    max_chunk_words, then starts a new chunk. Preserves semantic coherence
    by never splitting mid-sentence. Sentences longer than max_chunk_words
    are force-split at word boundaries as a fallback.
    """
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    chunks, current_words = [], 0
    current: list[str] = []

    for sent in sentences:
        sent_words = len(sent.split())

        if sent_words > max_chunk_words:
            if current:
                chunks.append(" ".join(current))
                current, current_words = [], 0
            words = sent.split()
            for i in range(0, len(words), max_chunk_words):
                chunks.append(" ".join(words[i:i + max_chunk_words]))
            continue

        if current_words + sent_words > max_chunk_words and current:
            chunks.append(" ".join(current))
            # Seed the next chunk with the previous chunk's last sentence for a
            # one-sentence overlap, preserving semantic context at the boundary.
            current      = [current[-1]] if current else []
            current_words = len(current[0].split()) if current else 0

        current.append(sent)
        current_words += sent_words

    if current:
        chunks.append(" ".join(current))

    return [c for c in chunks if len(c.strip()) > 50]


def chunk_hierarchical(text: str, max_chunk_words: int = CHUNK_SIZE) -> list[dict]:
    """
    Returns both parent (section) and child (paragraph) chunks.

    Each child carries a reference to its parent for retrieval.
    Index both; at query time retrieve children but pass parent as context.
    """
    sections = re.split(r'\n#{1,3}\s+|\n\n+', text.strip())
    results  = []

    for s_idx, section in enumerate(sections):
        section = section.strip()
        if not section:
            continue

        parent_id = hashlib.sha256(f"parent:{s_idx}:{section[:50]}".encode()).hexdigest()[:16]

        results.append({
            "text":       section,
            "chunkType":  "parent",
            "parentId":   parent_id,
            "sectionIdx": s_idx,
        })

        for c_idx, child in enumerate(chunk_semantic(section, max_chunk_words // 2)):
            results.append({
                "text":       child,
                "chunkType":  "child",
                "parentId":   parent_id,
                "sectionIdx": s_idx,
                "childIdx":   c_idx,
            })

    return results


# ── BKB ingestion trigger ─────────────────────────────────────────────────────
def _data_source_id(refresh: bool = False) -> str:
    """The Knowledge Base's data source, which the Foundation stack names in an SSM parameter."""
    ds_id = kb_data_source_id(refresh)
    if not BEDROCK_KB_ID or not ds_id:
        raise ValueError("BEDROCK_KB_ID and BEDROCK_KB_DATA_SOURCE_PARAMETER (with a data source in it) "
                         "are required for a use case on the Knowledge Base")
    return ds_id


class BkbSyncBusy(Exception):
    """Another sync of the data source ran for too long; SQS retries the document."""


def _write_bkb_metadata(bucket: str, key: str, index_name: str, use_case_id: str) -> None:
    """Write the metadata file Bedrock attaches to every chunk of the document."""
    body = {"metadataAttributes": {"indexName": index_name, "useCaseId": use_case_id}}
    get_s3_client().put_object(
        Bucket=bucket, Key=key + BKB_METADATA_SUFFIX,
        Body=json.dumps(body).encode(), ContentType="application/json",
    )


def _start_bkb_job(client, kb_id: str, time_left_ms: Callable[[], int]) -> tuple[str, str]:
    """Start a sync of the data source, waiting while another one is running.

    Returns the job's ID and the data source's. A data source that's gone was
    replaced by a deploy (a new parser), so its ID is read again once.
    """
    ds_id, refreshed = _data_source_id(), False
    while True:
        try:
            resp = client.start_ingestion_job(knowledgeBaseId=kb_id, dataSourceId=ds_id)
            return resp["ingestionJob"]["ingestionJobId"], ds_id
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ResourceNotFoundException" and not refreshed:
                ds_id, refreshed = _data_source_id(refresh=True), True
                logger.info("bkb_data_source_reread", extra=dict(ds_id=ds_id))
                continue
            if exc.response["Error"]["Code"] != "ConflictException":
                raise
            if time_left_ms() < BKB_SAFETY_MS:
                raise BkbSyncBusy("another Knowledge Base sync is still running") from exc
            time.sleep(BKB_POLL_SECONDS)


def _wait_for_bkb_job(client, kb_id: str, ds_id: str, job_id: str,
                      time_left_ms: Callable[[], int]) -> dict | None:
    """Return the finished job, or None if it's still running when time runs out."""
    while time_left_ms() > BKB_SAFETY_MS:
        job = client.get_ingestion_job(
            knowledgeBaseId=kb_id, dataSourceId=ds_id, ingestionJobId=job_id,
        )["ingestionJob"]
        if job["status"] in BKB_DONE_STATUSES:
            return job
        time.sleep(BKB_POLL_SECONDS)
    return None


@tracer.capture_method
def _trigger_bkb_ingestion(doc_id: str, key: str, bucket: str,   # noqa: PLR0913
                           use_case_id: str, index_name: str, ing_table,
                           time_left_ms: Callable[[], int]) -> dict:
    """
    Sync the document into the Knowledge Base instead of chunking and embedding it.

    BKB pulls directly from the S3 data source configured in the Knowledge Base —
    no local text extraction or embedding call is made. The status ends as
    COMPLETE or FAILED, or stays SYNCING (with bkbJobId) if the sync outlasts
    this invocation.
    """
    kb_id = BEDROCK_KB_ID
    _data_source_id()  # Refuses before anything's written when there's no Knowledge Base

    # Before the sync, so the sync picks up the metadata with the document
    _write_bkb_metadata(bucket, key, index_name, use_case_id)

    client = _get_bedrock_agent_client()
    job_id, ds_id = _start_bkb_job(client, kb_id, time_left_ms)
    ing_table.update_item(
        Key={"documentId": doc_id},
        UpdateExpression="SET #s = :syncing, bkbJobId = :jid, updatedAt = :at",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":syncing": "SYNCING",
            ":jid": job_id,
            ":at": datetime.now(UTC).isoformat(),
        },
    )
    logger.info("bkb_ingestion_started",
                extra=dict(doc_id=doc_id, kb_id=kb_id, ds_id=ds_id, job_id=job_id))
    metrics.add_metric("BKBIngestionTriggered", MetricUnit.Count, 1)

    job = _wait_for_bkb_job(client, kb_id, ds_id, job_id, time_left_ms)
    if job is None:
        logger.warning("bkb_ingestion_still_running", extra=dict(job_id=job_id))
        return {"documentId": doc_id, "bkbJobId": job_id, "status": "SYNCING",
                "strategy": "bedrock-kb"}

    if job["status"] != "COMPLETE":
        reasons = "; ".join(job.get("failureReasons", [])) or job["status"]
        raise RuntimeError(f"Knowledge Base sync {job_id} {job['status']}: {reasons}")

    stats = job.get("statistics", {})
    if stats.get("numberOfDocumentsFailed"):
        logger.warning("bkb_documents_failed", extra=dict(job_id=job_id, statistics=stats))
    ing_table.update_item(
        Key={"documentId": doc_id},
        UpdateExpression="SET #s = :done, completedAt = :at",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":done": "COMPLETE", ":at": datetime.now(UTC).isoformat()},
    )
    with single_metric("DocumentsIngested", MetricUnit.Count, 1,
                       namespace="GenAIAccelerator") as m:
        m.add_dimension("UseCaseId", use_case_id)
    logger.info("bkb_ingestion_complete", extra=dict(job_id=job_id, statistics=stats))
    return {"documentId": doc_id, "bkbJobId": job_id, "status": "COMPLETE",
            "strategy": "bedrock-kb"}


# ── Shared helpers ────────────────────────────────────────────────────────────
def _parse_key(bucket: str, key: str) -> tuple[str | None, str, str]:
    """Return the use case ID, file name and document ID for an object key.

    The use case is the folder under documents/; None for a file outside one.
    Only the leading documents/ is removed, so a use case ID such as
    hr-documents, or a subfolder of that name, stays as it is.
    """
    parts       = key.removeprefix("documents/").split("/", 1)
    use_case_id = parts[0] if len(parts) > 1 else None
    doc_id      = document_id(bucket, key)
    return use_case_id, parts[-1], doc_id


# A file must be in its use case's folder, which decides who may read it
OUTSIDE_A_USE_CASE = "Not in a use case's folder: upload it to documents/<useCaseId>/ instead"


def _skip_outside_a_use_case(bucket: str, key: str, doc_id: str) -> dict:
    """Record a file outside any use case's folder as SKIPPED, without indexing it."""
    logger.warning("ingestion_skipped_outside_a_use_case", extra=dict(key=key))
    get_dynamodb_resource().Table(os.environ["INGESTION_TABLE"]).put_item(Item={
        "documentId": doc_id, "s3Key": key, "bucket": bucket, "status": "SKIPPED",
        "errorMessage": OUTSIDE_A_USE_CASE, "ingestedAt": datetime.now(UTC).isoformat(),
    })
    return {"documentId": doc_id, "status": "SKIPPED"}


def _use_case_settings(use_case_id: str) -> tuple[dict, str, str]:
    """Return the use case's registry record, knowledge index and chunk strategy."""
    try:
        reg_table  = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
        uc_item    = reg_table.get_item(Key={"useCaseId": use_case_id}).get("Item", {})
        index_name = knowledge_index(uc_item, use_case_id)
        strategy   = uc_item.get("chunkStrategy", os.environ.get("DEFAULT_CHUNK_STRATEGY", "semantic"))
    except Exception:
        uc_item    = {}
        index_name = knowledge_index(None, use_case_id)
        strategy   = "semantic"
    return uc_item, index_name, strategy


def object_exists(bucket: str, key: str) -> bool:
    """Whether the object exists now (its current version, in a versioned bucket)."""
    try:
        get_s3_client().head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] in S3_MISSING_CODES:
            return False
        raise


# ── Main ingestion flow ───────────────────────────────────────────────────────
@tracer.capture_method
def ingest_document(bucket: str, key: str,
                    time_left_ms: Callable[[], int] = lambda: 600_000) -> dict:
    use_case_id, filename, doc_id = _parse_key(bucket, key)
    if use_case_id is None:
        return _skip_outside_a_use_case(bucket, key, doc_id)
    uc_item, index_name, strategy = _use_case_settings(use_case_id)
    backend = vector_store_backend(uc_item)
    logger.info("ingestion_start", extra=dict(
        doc_id=doc_id, key=key, index=index_name,
        strategy=strategy, backend=backend))

    ing_table = get_dynamodb_resource().Table(os.environ["INGESTION_TABLE"])
    # For S3 Vectors, the chunk keys from the last ingestion of this document,
    # so its stale chunks can be deleted. Read before put_item replaces the record.
    existing_chunk_keys: list[str] | None = None
    if backend == "s3vectors":
        try:
            prev = ing_table.get_item(Key={"documentId": doc_id}).get("Item", {})
            existing_chunk_keys = prev.get("chunkKeys") or None
        except Exception:
            logger.exception("previous_chunk_keys_lookup_failed")

    now       = datetime.now(UTC).isoformat()
    # Names the version being ingested, so a listing can tell it from a newer
    # upload, and who uploaded it through the documents API
    try:
        head = get_s3_client().head_object(Bucket=bucket, Key=key)
    except ClientError:
        head = {}
    etag = head.get("ETag", "")
    uploaded_by = (head.get("Metadata") or {}).get(UPLOADED_BY_META)
    ing_table.put_item(Item={
        "documentId": doc_id, "s3Key": key, "bucket": bucket,
        "status": "PROCESSING", "ingestedAt": now,
        "indexName": index_name, "strategy": strategy,
        "vectorBackend": backend,
        **({"sourceETag": etag} if etag else {}),
        **({"uploadedBy": unquote(uploaded_by)} if uploaded_by else {}),
    })

    try:
        # BKB mode: delegate chunking/embedding/indexing to Bedrock Knowledge Bases
        if backend == "bedrock-kb":
            return _trigger_bkb_ingestion(doc_id, key, bucket, use_case_id,
                                          index_name, ing_table, time_left_ms)

        # Extract text
        with tracer.provider.in_subsegment("text-extraction"):
            text = extract_text(key, bucket, time_left_ms)
        logger.info("text_extracted", extra=dict(chars=len(text)))

        # Delete stale chunks from previous ingestion of same document
        vector_store = get_vector_store(backend)
        deleted = vector_store.delete_by_document(index_name, doc_id,
                                                  chunk_keys=existing_chunk_keys)
        if deleted:
            logger.info("stale_chunks_deleted", extra=dict(count=deleted))
            # Gone from searches first, so the count below is only the new passages
            vector_store.wait_until_counted(index_name, doc_id, 0)

        # Chunk
        with tracer.provider.in_subsegment("chunking"):
            if strategy == "hierarchical":
                raw_chunks = chunk_hierarchical(text)
                chunks     = [{"text": c["text"], **c} for c in raw_chunks]
            elif strategy == "semantic":
                chunks = [{"text": c, "chunkType": "standard"} for c in chunk_semantic(text)]
            else:
                chunks = [{"text": c, "chunkType": "standard"} for c in chunk_fixed(text)]

        if not chunks and text.strip():
            # The chunkers drop passages too short to stand alone, which is every
            # passage of a very short document: keep the document whole instead
            chunks = [{"text": text.strip(), "chunkType": "standard"}]
        logger.info("chunks_created", extra=dict(count=len(chunks), strategy=strategy))

        # Embed and index
        indexed    = 0
        chunk_ids: list[str] = []
        for i, chunk in enumerate(chunks):
            chunk_text = chunk["text"].strip()
            if not chunk_text:
                continue

            embedding = get_embedding(chunk_text, DOCUMENT)
            chunk_id  = f"{doc_id}-{i}"
            doc       = {
                "text":         chunk_text,
                "embedding":    embedding,
                "source":       key,
                "title":        filename,
                "documentId":   doc_id,
                "useCaseId":    use_case_id,
                "chunkIndex":   i,
                "ingestedAt":   now,
                **{k: v for k, v in chunk.items() if k != "text"},
            }
            vector_store.index_chunk(index_name, chunk_id, doc)
            chunk_ids.append(chunk_id)
            indexed += 1

            if indexed % 20 == 0:
                logger.info("ingestion_progress", extra=dict(indexed=indexed, total=len(chunks)))

        # COMPLETE means searchable: a store that shows writes later is waited for
        vector_store.wait_until_counted(index_name, doc_id, indexed)

        # Persist completion record.
        # For S3 Vectors, also store chunk_ids so delete_by_document can use
        # direct-key deletion on the next re-upload (see ADR-007).
        update_expr  = "SET #s = :done, chunksIndexed = :n, completedAt = :at"
        attr_values: dict = {":done": "COMPLETE", ":n": indexed,
                             ":at": datetime.now(UTC).isoformat()}
        if backend == "s3vectors":
            update_expr += ", chunkKeys = :keys"
            attr_values[":keys"] = chunk_ids

        ing_table.update_item(
            Key={"documentId": doc_id},
            UpdateExpression=update_expr,
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues=attr_values,
        )

        # Dimensioned — per-use-case ingestion tracking for dashboard drilldown
        with single_metric("DocumentsIngested", MetricUnit.Count, 1,
                           namespace="GenAIAccelerator") as m:
            m.add_dimension("UseCaseId", use_case_id)
        with single_metric("ChunksIndexed", MetricUnit.Count, indexed,
                           namespace="GenAIAccelerator") as m:
            m.add_dimension("UseCaseId", use_case_id)
        logger.info("ingestion_complete", extra=dict(doc_id=doc_id, chunks=indexed))
        return {"documentId": doc_id, "chunksIndexed": indexed, "strategy": strategy}

    except BkbSyncBusy:
        ing_table.update_item(
            Key={"documentId": doc_id},
            UpdateExpression="SET #s = :waiting",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":waiting": "WAITING_FOR_SYNC"},
        )
        raise
    except TextractStillRunning:
        # Stays PROCESSING; the retry picks up the same Textract job
        logger.warning("textract_still_running", extra=dict(doc_id=doc_id))
        raise
    except Exception as exc:
        ing_table.update_item(
            Key={"documentId": doc_id},
            UpdateExpression="SET #s = :err, errorMessage = :msg, failedAt = :at",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":err": "FAILED", ":msg": str(exc),
                                       ":at": datetime.now(UTC).isoformat()},
        )
        metrics.add_metric("IngestionErrors", MetricUnit.Count, 1)
        raise


# ── Removal flow ──────────────────────────────────────────────────────────────
def _set_status(ing_table, doc_id: str, status: str, **fields) -> None:
    """Set the record's status, without creating a record that's already been deleted."""
    names  = {"#s": "status"}
    values = {":s": status, **{f":{k}": v for k, v in fields.items()}}
    sets   = ["#s = :s", *(f"{k} = :{k}" for k in fields)]
    try:
        ing_table.update_item(
            Key={"documentId": doc_id},
            UpdateExpression="SET " + ", ".join(sets),
            ConditionExpression="attribute_exists(documentId)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


@tracer.capture_method
def _remove_bkb_document(doc_id: str, key: str, bucket: str, ing_table,
                         time_left_ms: Callable[[], int]) -> str:
    """Delete the document's metadata file and sync, so it leaves the Knowledge Base.

    Returns DELETED, or DELETING if the sync outlasts this invocation.
    """
    _data_source_id()  # Refuses before anything's deleted when there's no Knowledge Base
    get_s3_client().delete_object(Bucket=bucket, Key=key + BKB_METADATA_SUFFIX)

    client = _get_bedrock_agent_client()
    job_id, ds_id = _start_bkb_job(client, BEDROCK_KB_ID, time_left_ms)
    _set_status(ing_table, doc_id, "DELETING", bkbJobId=job_id,
                updatedAt=datetime.now(UTC).isoformat())
    job = _wait_for_bkb_job(client, BEDROCK_KB_ID, ds_id, job_id, time_left_ms)
    if job is None:
        logger.warning("bkb_removal_still_running", extra=dict(job_id=job_id))
        return "DELETING"
    if job["status"] != "COMPLETE":
        reasons = "; ".join(job.get("failureReasons", [])) or job["status"]
        raise RuntimeError(f"Knowledge Base sync {job_id} {job['status']}: {reasons}")
    return "DELETED"


@tracer.capture_method
def remove_document(bucket: str, key: str,
                    time_left_ms: Callable[[], int] = lambda: 600_000) -> dict:
    """Remove a deleted document's chunks from the vector store it was indexed in.

    The index and backend come from the document's ingestion record, where its
    chunks actually are, or from its use case if there's no record. Errors
    raise, so SQS retries the event and a document is never left searchable
    without a trace in the dead-letter queue.
    """
    use_case_id, _, doc_id = _parse_key(bucket, key)
    if object_exists(bucket, key):
        # Uploaded again since, or only an old version was deleted: keep its chunks
        logger.info("removal_skipped_document_exists", extra=dict(doc_id=doc_id, key=key))
        return {"documentId": doc_id, "status": "SKIPPED"}

    ing_table = get_dynamodb_resource().Table(os.environ["INGESTION_TABLE"])
    record = ing_table.get_item(Key={"documentId": doc_id}).get("Item") or {}
    if record.get("indexName") and record.get("vectorBackend"):
        index_name, backend = record["indexName"], record["vectorBackend"]
    elif use_case_id is None:
        # Outside any use case's folder, so it was never indexed
        _set_status(ing_table, doc_id, "DELETED", deletedAt=datetime.now(UTC).isoformat())
        return {"documentId": doc_id, "status": "DELETED", "chunksDeleted": 0}
    else:
        uc_item, index_name, _ = _use_case_settings(use_case_id)
        backend = vector_store_backend(uc_item)
    logger.info("removal_start", extra=dict(doc_id=doc_id, key=key, index=index_name,
                                            backend=backend, recorded=bool(record)))

    deleted = 0
    if backend == "bedrock-kb":
        status = _remove_bkb_document(doc_id, key, bucket, ing_table, time_left_ms)
    else:
        store = get_vector_store(backend)
        deleted = store.delete_by_document(index_name, doc_id, chunk_keys=record.get("chunkKeys") or None)
        # DELETED means no search finds it any more
        store.wait_until_counted(index_name, doc_id, 0)
        status = "DELETED"

    if status == "DELETED":
        _set_status(ing_table, doc_id, "DELETED", deletedAt=datetime.now(UTC).isoformat(),
                    chunksDeleted=deleted)
        with single_metric("DocumentsDeleted", MetricUnit.Count, 1,
                           namespace="GenAIAccelerator") as m:
            if use_case_id:
                m.add_dimension("UseCaseId", use_case_id)
    logger.info("removal_complete", extra=dict(doc_id=doc_id, status=status, chunks=deleted))
    return {"documentId": doc_id, "status": status, "chunksDeleted": deleted}


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    results = []
    for record in event.get("Records", []):
        # SQS-wrapped path: body is the JSON-encoded S3 event notification.
        # Direct S3 trigger (tests/manual invocations) falls through to the else branch.
        if "body" in record:
            s3_records = json.loads(record["body"]).get("Records", [])
        else:
            s3_records = [record]

        for s3_record in s3_records:
            if s3_record.get("Event") == "s3:TestEvent":
                continue
            bucket = s3_record["s3"]["bucket"]["name"]
            # S3 event keys are URL-encoded ("my doc.pdf" arrives as "my+doc.pdf")
            key    = unquote_plus(s3_record["s3"]["object"]["key"])
            if key.endswith(BKB_METADATA_SUFFIX):
                continue   # Bedrock KB metadata, written by this Lambda; not a document
            # Re-raise on failure — SQS will retry up to maxReceiveCount times,
            # then route to the DLQ. The FAILED status is written to DynamoDB
            # inside ingest_document before the exception is re-raised.
            if s3_record.get("eventName", "").startswith("ObjectRemoved"):
                result = remove_document(bucket, key, context.get_remaining_time_in_millis)
            elif not object_exists(bucket, key):
                # Deleted again before this upload was handled; its removal event cleans up
                logger.info("ingestion_skipped_document_deleted", extra=dict(key=key))
                continue
            else:
                result = ingest_document(bucket, key, context.get_remaining_time_in_millis)
            results.append(result)

    return {"processed": len(results), "results": results}
