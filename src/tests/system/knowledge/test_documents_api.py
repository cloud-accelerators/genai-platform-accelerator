"""Administrators manage a use case's documents and reviewed answers through the API.

Uploads a document with a made-up fact through the documents API (a signed URL,
then a PUT straight to S3), waits for the listing to show it indexed and who
uploaded it, checks
an answer uses it, then deletes it through the API and waits for ingestion to
remove it. Also checks the refusals: an upload of another size, without the
signed uploader header or over plain HTTP; and that the bucket lets a browser
upload.
"""

import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import unquote

from conftest import wait_for_status

FACT_QUESTION = "What is the code for the Harbourline Logistics bike shed?"
FACT = b"Harbourline Logistics staff open the bike shed with door code 4417, changed every January.\n"
DOCUMENTS = "/registry/system-test/documents"


def _put(url: str, headers: dict, data: bytes) -> int:
    request = urllib.request.Request(url, method="PUT", headers=headers, data=data)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 — the deployment's own bucket
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def _listed(api, name: str, statuses: tuple[str, ...], timeout: int = 300) -> dict | None:
    """The document as the listing shows it, once its status is one of `statuses`."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, body = api.call("GET", DOCUMENTS)
        assert status == 200, body
        doc = next((d for d in body["documents"] if d["name"] == name), None)
        if doc and doc["status"] in statuses:
            return doc
        time.sleep(5)
    return None


def test_upload_list_ask_and_delete(deployment, api, test_use_cases):
    name = f"bike-shed-{uuid.uuid4().hex[:8]}.txt"
    status, ticket = api.call("POST", DOCUMENTS, {"fileName": name, "size": len(FACT), "contentType": "text/plain"})
    assert status == 201, ticket
    assert ticket["replaces"] is False

    # The size is signed, so a different body is refused
    assert _put(ticket["uploadUrl"], ticket["headers"], FACT + b"extra") == 403
    # So is the uploader, so an upload without it is refused
    without_uploader = {k: v for k, v in ticket["headers"].items() if k.lower() != "x-amz-meta-uploaded-by"}
    assert without_uploader != ticket["headers"], ticket["headers"]
    assert _put(ticket["uploadUrl"], without_uploader, FACT) == 403
    # The bucket refuses plain HTTP, even with a valid signature: its policy with 403, or with
    # kmsEncryptionKey set, S3 itself with 400, as uploads encrypted with a KMS key need HTTPS
    assert ticket["uploadUrl"].startswith("https://")
    refused = {403} if deployment.config.get("kmsEncryptionKey", "aws-managed") == "aws-managed" else {400, 403}
    assert _put("http://" + ticket["uploadUrl"][len("https://"):], ticket["headers"], FACT) in refused
    assert _put(ticket["uploadUrl"], ticket["headers"], FACT) == 200

    doc = _listed(api, name, ("COMPLETE", "FAILED"))
    assert doc and doc["status"] == "COMPLETE", doc
    assert doc["size"] == len(FACT), doc
    # A Knowledge Base chunks for itself, so its documents have no count
    assert (doc["chunksIndexed"] >= 1) if deployment.counts_chunks else (doc["chunksIndexed"] is None), doc
    assert doc["uploadedBy"] == unquote(ticket["headers"]["x-amz-meta-uploaded-by"]), doc

    result = api.ask("system-test", FACT_QUESTION)
    assert result["httpStatus"] == 200, result
    assert "4417" in result["answer"], result["answer"]

    status, body = api.call("DELETE", f"{DOCUMENTS}?name={name}")
    assert status == 202, body
    record = wait_for_status(deployment, f"documents/system-test/{name}", ("DELETED",))
    assert record.get("status") == "DELETED", f"not removed within 5 minutes: {record}"
    status, body = api.call("GET", DOCUMENTS)
    assert name not in [d["name"] for d in body["documents"]]


def test_a_browser_may_upload_to_the_bucket(api, test_use_cases):
    status, ticket = api.call("POST", DOCUMENTS, {"fileName": "never-sent.txt", "size": 5, "contentType": "text/plain"})
    assert status == 201, ticket
    preflight = urllib.request.Request(ticket["uploadUrl"], method="OPTIONS", headers={
        "Origin": "http://localhost:5173", "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "content-type"})
    with urllib.request.urlopen(preflight, timeout=30) as response:  # noqa: S310 — the deployment's own bucket
        assert response.status == 200
        assert response.headers["Access-Control-Allow-Origin"] in ("*", "http://localhost:5173")


def test_the_listing_says_what_can_be_uploaded(api, test_use_cases):
    status, body = api.call("GET", DOCUMENTS)
    assert status == 200, body
    assert "pdf" in body["fileTypes"] and body["maxUploadBytes"] == 50 * 1024 * 1024


def test_a_file_type_the_use_case_cant_read_is_refused(api, test_use_cases):
    # No backend reads slides (a Knowledge Base reads .xlsx, so that isn't refused everywhere)
    status, body = api.call("POST", DOCUMENTS, {"fileName": "budget.pptx", "size": 10})
    assert status == 400, body
    assert ".pdf" in body["error"]


def test_reviewed_answers_are_listed(api, test_use_cases):
    status, body = api.call("GET", "/registry/system-test/corrections")
    assert status == 200, body
    assert isinstance(body["corrections"], list)


def test_only_administrators_manage_documents(member_api, reviewer_api, test_use_cases):
    for caller in (member_api, reviewer_api):
        assert caller.call("GET", DOCUMENTS)[0] == 403
        assert caller.call("POST", DOCUMENTS, {"fileName": "x.txt", "size": 1})[0] == 403
        assert caller.call("DELETE", f"{DOCUMENTS}?name=remote-working-policy.txt")[0] == 403
        assert caller.call("GET", "/registry/system-test/corrections")[0] == 403
