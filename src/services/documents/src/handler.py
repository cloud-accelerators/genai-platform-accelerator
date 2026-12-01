"""
Documents Lambda — a use case's documents and reviewed answers, for administrators.

GET    /registry/{useCaseId}/documents                  the documents in its folder, with ingestion status
POST   /registry/{useCaseId}/documents                  an upload URL for a new or replacement document
DELETE /registry/{useCaseId}/documents?name=<name>      delete a document, which removes it from the index
GET    /registry/{useCaseId}/corrections                its reviewed answers, approved in human review
DELETE /registry/{useCaseId}/corrections/{reviewId}     stop a reviewed answer being retrieved
GET    /registry/{useCaseId}/golden-dataset             its golden dataset and its last evaluation
POST   /registry/{useCaseId}/golden-dataset             an upload URL for a new golden dataset
PUT    /registry/{useCaseId}/golden-dataset             check the uploaded dataset and put it in place
DELETE /registry/{useCaseId}/golden-dataset             delete it, so the use case isn't evaluated
POST   /registry/{useCaseId}/golden-dataset/run         evaluate the use case now, in the background

Only administrators (adminGroups) may use these routes (ADR-023), for any use
case in the registry, including a deregistered one.

Documents live in the knowledge bucket under documents/<useCaseId>/, and the
ingestion Lambda indexes or removes them when they're uploaded or deleted, so
these routes only read the folder and the ingestion table, sign uploads and
delete objects. An upload goes straight from the browser to S3 with a
presigned PUT, which avoids API Gateway's 10 MB payload limit; the URL is
signed for the file's size and type, and only the file types the use case's
vector store reads are offered.

A golden dataset is uploaded in two steps: the browser sends the file straight
to S3 with a presigned PUT, to eval/<useCaseId>/upload.jsonl, and the PUT route
then checks it and moves it to eval/<useCaseId>/golden-dataset.jsonl, where the
nightly evaluation reads it. The file goes straight to S3, as documents do,
not through the API.
Only use cases the evaluation can score (simple-rag) take one.

Reviewed answers are the answers reviewers approved, which the feedback loop
adds to the use case's index so later questions find them. Deleting one
removes it from the vector store (or, for a Bedrock Knowledge Base use case,
deletes its document so ingestion removes it) and records who deleted it on
the review. The review and its decision are kept.
"""

import base64
import binascii
import json
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, unquote

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

import boto3
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config
from botocore.exceptions import ClientError
from utils import (
    ADMIN,
    EVALUATED_RUNTIMES,
    GOLDEN_DATASET_MAX_QUESTIONS,
    UPLOADED_BY_META,
    caller_id,
    caller_name,
    correction_document_id,
    correction_key,
    document_id,
    error,
    evaluation_result_key,
    get_dynamodb_resource,
    get_lambda_client,
    get_s3_client,
    get_vector_store,
    golden_dataset_key,
    internal_error,
    json_body,
    knowledge_index,
    logger,
    metrics,
    readable_file_types,
    require_role,
    success,
    tracer,
    vector_store_backend,
)

# Bedrock Knowledge Bases take files of up to 50 MB; the same limit applies everywhere
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
UPLOAD_URL_SECONDS = 900
MAX_NAME_CHARS = 200
# Bedrock reads a document's metadata from an object of this name beside it
METADATA_SUFFIX = ".metadata.json"
# Reviewed answers saved for a Bedrock Knowledge Base, listed apart from documents
CORRECTIONS_FOLDER = "corrections/"
# How many items one page of a listing holds
PAGE_SIZE = 100
# What S3 returns from HeadObject for a missing object
S3_MISSING_CODES = ("404", "NoSuchKey", "NotFound")


# Signs upload URLs for the bucket's regional endpoint with SigV4: a browser's CORS
# preflight fails on the redirect the global endpoint can answer with
_presigner = boto3.client(
    "s3", region_name=os.environ.get("AWS_REGION"),
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)


def _bucket() -> str:
    return os.environ["KNOWLEDGE_BUCKET"]


def _prefix(use_case_id: str) -> str:
    return f"documents/{use_case_id}/"


def _use_case(use_case_id: str) -> dict | None:
    """The use case's registry record, active or not, or None if it was never registered."""
    table = get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])
    return table.get_item(Key={"useCaseId": use_case_id}).get("Item")


def _encode_token(value: dict | str | None) -> str | None:
    if not value:
        return None
    return base64.urlsafe_b64encode(json.dumps(value, default=str).encode()).decode()


def _decode_token(event: dict) -> tuple[dict | str | None, dict | None]:
    """The nextToken query parameter, decoded, or a 400 response if it isn't one of ours."""
    raw = (event.get("queryStringParameters") or {}).get("nextToken")
    if not raw:
        return None, None
    try:
        return json.loads(base64.urlsafe_b64decode(raw.encode())), None
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None, error("nextToken isn't valid: pass the value a previous page returned", 400)


# ── Documents ────────────────────────────────────────────────────────────────
# S3 gives LastModified in whole seconds, sometimes after the moment ingestion
# started, so a record without an ETag is matched with this much slack
_CLOCK_SLACK = timedelta(seconds=2)


def _status(record: dict | None, obj: dict) -> str:
    """The document's ingestion status, or QUEUED when ingestion hasn't started on this version.

    The record names the version it ingested by its ETag; one written before
    it did is matched by time instead.
    """
    # Otherwise the record is for an earlier upload
    return record.get("status", "QUEUED") if record and _is_current(record, obj) else "QUEUED"


def _is_current(record: dict | None, obj: dict) -> bool:
    """Whether the ingestion record is for this version of the document."""
    if not record:
        return False
    if record.get("sourceETag"):
        return record["sourceETag"] == obj.get("ETag")
    started = record.get("ingestedAt", "")
    return not started or started >= (obj["LastModified"] - _CLOCK_SLACK).isoformat()


def _ingestion_records(keys: list[str]) -> dict[str, dict]:
    """Each document's ingestion record, by S3 key."""
    bucket  = _bucket()
    by_id   = {document_id(bucket, key): key for key in keys}
    table   = os.environ["INGESTION_TABLE"]
    dynamodb = get_dynamodb_resource()
    records: dict[str, dict] = {}
    ids = list(by_id)
    for i in range(0, len(ids), 100):   # BatchGetItem's limit
        request: dict | None = {table: {"Keys": [{"documentId": d} for d in ids[i:i + 100]]}}
        while request:
            resp = dynamodb.batch_get_item(RequestItems=request)
            for item in resp.get("Responses", {}).get(table, []):
                records[by_id[item["documentId"]]] = item
            request = resp.get("UnprocessedKeys") or None
    return records


@tracer.capture_method
def list_documents(use_case_id: str, use_case: dict, token: str | None) -> dict:
    prefix = _prefix(use_case_id)
    kwargs = {"Bucket": _bucket(), "Prefix": prefix, "MaxKeys": PAGE_SIZE}
    if token:
        kwargs["ContinuationToken"] = token
    resp = get_s3_client().list_objects_v2(**kwargs)
    objects = [o for o in resp.get("Contents", [])
               if not o["Key"].endswith(METADATA_SUFFIX)
               and not o["Key"][len(prefix):].startswith(CORRECTIONS_FOLDER)
               and not o["Key"].endswith("/")]
    records = _ingestion_records([o["Key"] for o in objects])

    documents = []
    for obj in objects:
        record = records.get(obj["Key"])
        documents.append({
            "name":          obj["Key"][len(prefix):],
            "size":          obj["Size"],
            "uploadedAt":    obj["LastModified"].isoformat(),
            "status":        _status(record, obj),
            "chunksIndexed": int(record["chunksIndexed"]) if record and "chunksIndexed" in record else None,
            "completedAt":   (record or {}).get("completedAt"),
            "errorMessage":  (record or {}).get("errorMessage"),
            # Who asked for the upload URL, which ingestion copies from the
            # object's metadata; None for a file copied into the bucket directly
            "uploadedBy":    record.get("uploadedBy") if record and _is_current(record, obj) else None,
        })
    return {"documents": documents,
            "nextToken": _encode_token(resp.get("NextContinuationToken")),
            # What an upload can be, for a file picker
            "fileTypes": list(readable_file_types(vector_store_backend(use_case))),
            "maxUploadBytes": MAX_UPLOAD_BYTES}


def _name_problem(name: object, backend: str) -> str | None:
    """Why a file name can't be uploaded, or None."""
    if not isinstance(name, str) or not name.strip():
        return "fileName is required"
    if len(name) > MAX_NAME_CHARS:
        return f"fileName can be at most {MAX_NAME_CHARS} characters"
    if "/" in name or "\\" in name or name.startswith(".") or re.search(r"[\x00-\x1f\x7f]", name):
        return "fileName must be a file name, without folders, control characters or a leading dot"
    if name.endswith(METADATA_SUFFIX):
        return f"fileName can't end in {METADATA_SUFFIX}, which Bedrock reads as a document's metadata"
    types = readable_file_types(backend)
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext not in types:
        listed = ", ".join(f".{t}" for t in types)
        return f"This use case's documents can be {listed}. Convert the file to one of those first"
    return None


def _exists(key: str) -> bool:
    try:
        get_s3_client().head_object(Bucket=_bucket(), Key=key)
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] in S3_MISSING_CODES:
            return False
        raise


@tracer.capture_method
def upload_url(use_case_id: str, use_case: dict, body: dict, event: dict) -> dict:
    name, size = body.get("fileName"), body.get("size")
    content_type = body.get("contentType") or "application/octet-stream"
    problem = _name_problem(name, vector_store_backend(use_case))
    if problem or not isinstance(name, str):
        return error(problem or "fileName is required", 400)
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_UPLOAD_BYTES:
        return error(f"size must be the file's size in bytes, from 1 to {MAX_UPLOAD_BYTES} (50 MB)", 400)
    if not isinstance(content_type, str) or len(content_type) > 200:
        return error("contentType must be a media type, such as application/pdf", 400)

    key = _prefix(use_case_id) + name
    # Signed into the URL, so the upload must carry it and the object records
    # who uploaded it. S3 metadata is ASCII only, so the name is percent-encoded
    uploaded_by = quote(caller_name(event) or caller_id(event), safe="@. ")
    url = _presigner.generate_presigned_url(
        "put_object",
        Params={"Bucket": _bucket(), "Key": key, "ContentType": content_type, "ContentLength": size,
                "Metadata": {UPLOADED_BY_META: uploaded_by}},
        ExpiresIn=UPLOAD_URL_SECONDS,
    )
    logger.info("document_upload_url", extra=dict(key=key, size=size))
    metrics.add_metric("DocumentUploadUrls", MetricUnit.Count, 1)
    return success({
        "name": name, "uploadUrl": url, "method": "PUT",
        "headers": {"Content-Type": content_type, f"x-amz-meta-{UPLOADED_BY_META}": uploaded_by},
        "expiresIn": UPLOAD_URL_SECONDS,
        "replaces": _exists(key),
    }, status_code=201)


@tracer.capture_method
def delete_document(use_case_id: str, name: str | None) -> dict:
    if not name or name.startswith(CORRECTIONS_FOLDER) or name.endswith(METADATA_SUFFIX) or ".." in name.split("/"):
        return error("name must be the name of one of the use case's documents, as the listing gives it", 400)
    key = _prefix(use_case_id) + name
    if not _exists(key):
        return error("Document not found", 404)
    get_s3_client().delete_object(Bucket=_bucket(), Key=key)
    logger.info("document_deleted", extra=dict(key=key))
    metrics.add_metric("DocumentsDeletedByAdmin", MetricUnit.Count, 1)
    # Ingestion removes its chunks when S3 tells it about the deletion
    return success({"name": name, "status": "DELETING"}, status_code=202)


# ── Golden dataset ───────────────────────────────────────────────────────────
# A dataset of 50 questions with full answers is tens of KB; this leaves room
# for long passages in contexts without letting a wrong file through
MAX_DATASET_BYTES = 1024 * 1024
MAX_QUESTION_CHARS = 2000
MAX_ANSWER_CHARS = 5000
MAX_CONTEXTS = 20
MAX_CONTEXT_CHARS = 10000
DATASET_FIELDS = ("question", "ground_truth", "contexts")
# How many problems a refused upload lists
MAX_PROBLEMS = 20


def _upload_key(use_case_id: str) -> str:
    return f"eval/{use_case_id}/upload.jsonl"


def _evaluable_problem(use_case: dict) -> str | None:
    runtime = use_case.get("runtime", "simple-rag")
    if runtime in EVALUATED_RUNTIMES:
        return None
    return (f"{runtime} use cases aren't evaluated yet, so a golden dataset would never be used; "
            f"only {', '.join(EVALUATED_RUNTIMES)} use cases are")


def check_dataset(text: str) -> tuple[list[dict], list[str], list[str]]:
    """The dataset's rows, the problems that stop it being saved, and warnings.

    Each line is a JSON object with a question, and a ground_truth for context
    recall. Unknown fields are refused, so a misspelt ground_truth isn't
    silently ignored.
    """
    rows: list[dict] = []
    problems: list[str] = []
    no_answer: list[int] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"line {number}: isn't valid JSON")
            continue
        if not isinstance(row, dict):
            problems.append(f"line {number}: must be a JSON object, such as "
                            '{"question": "...", "ground_truth": "..."}')
            continue
        unknown = sorted(set(row) - set(DATASET_FIELDS))
        if unknown:
            problems.append(f"line {number}: unknown field {', '.join(unknown)}; the fields are "
                            f"{', '.join(DATASET_FIELDS)}")
        question = row.get("question")
        if not isinstance(question, str) or not question.strip():
            problems.append(f"line {number}: question is required, as text")
        elif len(question) > MAX_QUESTION_CHARS:
            problems.append(f"line {number}: question can be at most {MAX_QUESTION_CHARS} characters")
        answer = row.get("ground_truth")
        if answer is None or (isinstance(answer, str) and not answer.strip()):
            no_answer.append(number)
        elif not isinstance(answer, str):
            problems.append(f"line {number}: ground_truth must be text")
        elif len(answer) > MAX_ANSWER_CHARS:
            problems.append(f"line {number}: ground_truth can be at most {MAX_ANSWER_CHARS} characters")
        contexts = row.get("contexts")
        if contexts is not None and (
                not isinstance(contexts, list) or len(contexts) > MAX_CONTEXTS
                or not all(isinstance(c, str) and len(c) <= MAX_CONTEXT_CHARS for c in contexts)):
            problems.append(f"line {number}: contexts must be a list of at most {MAX_CONTEXTS} passages, "
                            f"each text of at most {MAX_CONTEXT_CHARS} characters")
        rows.append(row)
    if not rows and not problems:
        problems.append("the file has no questions: one JSON object per line, each with a question")
    if len(rows) > GOLDEN_DATASET_MAX_QUESTIONS:
        problems.append(f"the file has {len(rows)} questions; the evaluation asks at most "
                        f"{GOLDEN_DATASET_MAX_QUESTIONS}, so keep the ones that matter most")
    warnings = []
    if no_answer:
        lines = ", ".join(str(n) for n in no_answer[:10]) + ("…" if len(no_answer) > 10 else "")
        warnings.append(f"{len(no_answer)} question(s) have no ground_truth (line {lines}), so context recall "
                        "can't be scored on them")
    return rows, problems, warnings


def _read_json(key: str) -> tuple[str | None, dict]:
    """An object's text and its head fields, or (None, {}) if it doesn't exist."""
    try:
        obj = get_s3_client().get_object(Bucket=_bucket(), Key=key)
    except ClientError as exc:
        if exc.response["Error"]["Code"] in S3_MISSING_CODES:
            return None, {}
        raise
    return obj["Body"].read().decode("utf-8", errors="replace"), obj


@tracer.capture_method
def get_dataset(use_case_id: str, use_case: dict) -> dict:
    text, obj = _read_json(golden_dataset_key(use_case_id))
    dataset = None
    if text is not None:
        questions = []
        for line in text.splitlines():
            try:
                row = json.loads(line) if line.strip() else None
            except json.JSONDecodeError:
                row = None
            if isinstance(row, dict):
                questions.append({k: row[k] for k in DATASET_FIELDS if k in row})
        uploaded_by = (obj.get("Metadata") or {}).get(UPLOADED_BY_META)
        dataset = {"questions": questions, "count": len(questions),
                   "uploadedAt": obj["LastModified"].isoformat(),
                   "uploadedBy": unquote(uploaded_by) if uploaded_by else None}
    result_text, _ = _read_json(evaluation_result_key(use_case_id))
    try:
        last = json.loads(result_text) if result_text else None
    except json.JSONDecodeError:
        last = None
    problem = _evaluable_problem(use_case)
    return {"useCaseId": use_case_id, "evaluable": problem is None, "notEvaluableReason": problem,
            "dataset": dataset, "lastEvaluation": last,
            "maxQuestions": GOLDEN_DATASET_MAX_QUESTIONS, "maxUploadBytes": MAX_DATASET_BYTES}


@tracer.capture_method
def dataset_upload_url(use_case_id: str, use_case: dict, body: dict) -> dict:
    problem = _evaluable_problem(use_case)
    if problem:
        return error(problem, 400)
    size = body.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_DATASET_BYTES:
        return error(f"size must be the file's size in bytes, from 1 to {MAX_DATASET_BYTES} (1 MB)", 400)
    content_type = "application/jsonl"
    url = _presigner.generate_presigned_url(
        "put_object",
        Params={"Bucket": _bucket(), "Key": _upload_key(use_case_id), "ContentType": content_type,
                "ContentLength": size},
        ExpiresIn=UPLOAD_URL_SECONDS,
    )
    return success({"uploadUrl": url, "method": "PUT", "headers": {"Content-Type": content_type},
                    "expiresIn": UPLOAD_URL_SECONDS,
                    "next": f"PUT /registry/{use_case_id}/golden-dataset to check it and put it in place"},
                   status_code=201)


@tracer.capture_method
def put_dataset(use_case_id: str, use_case: dict, event: dict) -> dict:
    """Check the uploaded file and, if it's right, make it the use case's golden dataset."""
    problem = _evaluable_problem(use_case)
    if problem:
        return error(problem, 400)
    s3, upload = get_s3_client(), _upload_key(use_case_id)
    text, obj = _read_json(upload)
    if text is None:
        return error(f"Nothing uploaded: get an upload URL with POST /registry/{use_case_id}/golden-dataset, "
                     "upload the file to it, then send this again", 409)
    if obj.get("ContentLength", 0) > MAX_DATASET_BYTES:
        s3.delete_object(Bucket=_bucket(), Key=upload)
        return error("The file is over 1 MB", 400)
    rows, problems, warnings = check_dataset(text)
    if problems:
        s3.delete_object(Bucket=_bucket(), Key=upload)
        shown = problems[:MAX_PROBLEMS]
        more = len(problems) - len(shown)
        return error(f"The golden dataset wasn't saved: {len(problems)} problem(s)", 400,
                     details={"problems": shown + ([f"…and {more} more"] if more else [])})
    body = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
    s3.put_object(Bucket=_bucket(), Key=golden_dataset_key(use_case_id), Body=body.encode("utf-8"),
                  ContentType="application/jsonl",
                  # S3 metadata is ASCII only, so the name is percent-encoded
                  Metadata={UPLOADED_BY_META: quote(caller_name(event) or caller_id(event), safe="@. ")})
    s3.delete_object(Bucket=_bucket(), Key=upload)
    logger.info("golden_dataset_saved", extra=dict(questions=len(rows), warnings=len(warnings)))
    metrics.add_metric("GoldenDatasetsSaved", MetricUnit.Count, 1)
    return success({"useCaseId": use_case_id, "count": len(rows), "warnings": warnings})


@tracer.capture_method
def delete_dataset(use_case_id: str) -> dict:
    key = golden_dataset_key(use_case_id)
    if not _exists(key):
        return error("This use case has no golden dataset", 404)
    get_s3_client().delete_object(Bucket=_bucket(), Key=key)
    logger.info("golden_dataset_deleted")
    metrics.add_metric("GoldenDatasetsDeleted", MetricUnit.Count, 1)
    return success({"useCaseId": use_case_id, "deleted": True})


@tracer.capture_method
def run_evaluation(use_case_id: str, use_case: dict) -> dict:
    """Start the evaluation of this one use case, as the nightly run does, without waiting for it."""
    problem = _evaluable_problem(use_case)
    if problem:
        return error(problem, 400)
    if not use_case.get("active", False):
        return error("The use case is deregistered, so it isn't evaluated", 409)
    if not _exists(golden_dataset_key(use_case_id)):
        return error("Upload a golden dataset first", 409)
    get_lambda_client().invoke(FunctionName=os.environ["EVALUATION_FN"], InvocationType="Event",
                               Payload=json.dumps({"useCaseId": use_case_id}).encode())
    logger.info("evaluation_started_by_admin")
    metrics.add_metric("EvaluationRunsRequested", MetricUnit.Count, 1)
    return success({"useCaseId": use_case_id, "status": "started",
                    "message": "The evaluation runs in the background, usually within a few minutes; "
                               "its result then shows as the last evaluation"}, status_code=202)


# ── Reviewed answers ─────────────────────────────────────────────────────────
def _hitl_table():
    return get_dynamodb_resource().Table(os.environ["HITL_TABLE"])


@tracer.capture_method
def list_corrections(use_case_id: str, start: dict | None) -> dict:
    """Reviews of the use case approved into its index (RESOLVED), newest first, one page."""
    kwargs = {
        "IndexName": "byStatus",
        "KeyConditionExpression": Key("status").eq("RESOLVED"),
        "FilterExpression": Attr("useCaseId").eq(use_case_id) & Attr("correctionDeletedAt").not_exists(),
        "ScanIndexForward": False,
    }
    if start:
        kwargs["ExclusiveStartKey"] = start
    items: list[dict] = []
    last = None
    while True:
        resp = _hitl_table().query(Limit=PAGE_SIZE, **kwargs)
        items.extend(resp.get("Items", []))
        last = resp.get("LastEvaluatedKey")
        if len(items) >= PAGE_SIZE:
            if len(items) > PAGE_SIZE:
                items = items[:PAGE_SIZE]
                # The next page starts after the last item on this one
                last = {k: items[-1][k] for k in ("reviewId", "status", "createdAt")}
            break
        if not last:
            break
        kwargs["ExclusiveStartKey"] = last
    return {
        "corrections": [{
            "reviewId":   item["reviewId"],
            "question":   item.get("knowledgeQuestion") or item.get("query", ""),
            "answer":     item.get("correctedAnswer") or item.get("draftAnswer", ""),
            "reviewedAt": item.get("reviewedAt"),
            "reviewedBy": item.get("reviewedBy"),
        } for item in items],
        "nextToken": _encode_token(last),
    }


@tracer.capture_method
def delete_correction(use_case_id: str, use_case: dict, review_id: str, event: dict) -> dict:
    table = _hitl_table()
    item  = table.get_item(Key={"reviewId": review_id}).get("Item")
    if (not item or item.get("useCaseId") != use_case_id or item.get("status") != "RESOLVED"
            or item.get("correctionDeletedAt")):
        return error("Reviewed answer not found", 404)

    backend = vector_store_backend(use_case)
    if backend == "bedrock-kb":
        # Ingestion removes it from the Knowledge Base when S3 tells it about the deletion
        get_s3_client().delete_object(Bucket=_bucket(), Key=correction_key(use_case_id, review_id))
    else:
        doc_id = correction_document_id(review_id)
        get_vector_store(backend).delete_by_document(
            knowledge_index(use_case, use_case_id), doc_id, chunk_keys=[doc_id])
    # The saved copy too. The bucket deletes its old version after 90 days
    get_s3_client().delete_object(Bucket=os.environ["FEEDBACK_BUCKET"], Key=f"corrections/{review_id}.json")

    table.update_item(
        Key={"reviewId": review_id},
        UpdateExpression="SET correctionDeletedAt = :at, correctionDeletedBy = :by, correctionDeletedByName = :name",
        ExpressionAttributeValues={":at": datetime.now(UTC).isoformat(), ":by": caller_id(event),
                                   ":name": caller_name(event)},
    )
    logger.info("correction_deleted", extra=dict(review_id=review_id, backend=backend))
    metrics.add_metric("CorrectionsDeleted", MetricUnit.Count, 1)
    return success({"reviewId": review_id, "deleted": True})


# ── Routing ──────────────────────────────────────────────────────────────────
def _route(event: dict, use_case_id: str, use_case: dict) -> dict:
    method = event.get("httpMethod", "GET")
    path   = event.get("resource") or event.get("path", "")
    review_id = (event.get("pathParameters") or {}).get("reviewId")

    if "/golden-dataset" in path:
        if path.endswith("/run"):
            return run_evaluation(use_case_id, use_case) if method == "POST" else error("Not found", 404)
        if method == "GET":
            return success(get_dataset(use_case_id, use_case))
        if method == "POST":
            body, refused = json_body(event)
            if refused:
                return refused
            return dataset_upload_url(use_case_id, use_case, body)
        if method == "PUT":
            return put_dataset(use_case_id, use_case, event)
        if method == "DELETE":
            return delete_dataset(use_case_id)
        return error("Not found", 404)

    if "/corrections" in path:
        if method == "GET" and not review_id:
            start, refused = _decode_token(event)
            if refused or (start is not None and not isinstance(start, dict)):
                return refused or error("nextToken isn't valid: pass the value a previous page returned", 400)
            return success(list_corrections(use_case_id, start))
        if method == "DELETE" and review_id:
            return delete_correction(use_case_id, use_case, review_id, event)
        return error("Not found", 404)

    if method == "GET":
        token, refused = _decode_token(event)
        if refused or (token is not None and not isinstance(token, str)):
            return refused or error("nextToken isn't valid: pass the value a previous page returned", 400)
        return success(list_documents(use_case_id, use_case, token))
    if method == "POST":
        body, refused = json_body(event)
        if refused:
            return refused
        return upload_url(use_case_id, use_case, body, event)
    if method == "DELETE":
        return delete_document(use_case_id, (event.get("queryStringParameters") or {}).get("name"))
    return error("Not found", 404)


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    use_case_id = (event.get("pathParameters") or {}).get("useCaseId", "")
    logger.append_keys(use_case_id=use_case_id, caller=caller_id(event))
    refused = require_role(event, ADMIN)
    if refused:
        return refused
    try:
        use_case = _use_case(use_case_id) if use_case_id else None
        if use_case is None:
            return error("Use case not found", 404)
        return _route(event, use_case_id, use_case)
    except Exception:
        logger.exception("documents_unhandled_error")
        return internal_error(event)
