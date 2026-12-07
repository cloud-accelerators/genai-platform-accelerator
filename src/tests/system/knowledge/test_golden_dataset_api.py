"""Administrators manage a use case's golden dataset through the API.

Uploads a dataset for system-test the way the admin console does (a signed URL,
a PUT straight to S3, then a PUT to the API to check it and put it in place),
reads it back, has a file with problems refused line by line with the dataset
kept, and deletes it. With the UseCases stack, also starts an evaluation of
hr-assistant, uploading the sample golden dataset first if it has none (as the
use_cases/ evaluation test does), and waits for its result to show: about 40
model calls, a few cents, outside the test user's budget. Waiting keeps it from
running alongside the use_cases/ evaluation test, which on an account with
little Lambda concurrency could throttle both.
"""

import time
import urllib.error
import urllib.request
from datetime import UTC, datetime

import pytest
from conftest import put_sample_golden_dataset

DATASET = "/registry/system-test/golden-dataset"
GOOD = (b'{"question": "What is the code for the bike shed?", "ground_truth": "4417."}\n'
        b'{"question": "When does the canteen open?"}\n')
BAD = b'{"question": "ok", "ground_truth": "fine"}\nnot json\n{"question": "q", "groundTruth": "typo"}\n'


def _put(url: str, headers: dict, data: bytes) -> int:
    request = urllib.request.Request(url, method="PUT", headers=headers, data=data)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 — the deployment's own bucket
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def _upload(api, data: bytes) -> tuple[int, dict]:
    status, ticket = api.call("POST", DATASET, {"size": len(data)})
    assert status == 201, ticket
    assert _put(ticket["uploadUrl"], ticket["headers"], data) == 200
    return api.call("PUT", DATASET)


@pytest.fixture
def clean(api, test_use_cases):
    """No dataset for system-test before or after the test."""
    api.call("DELETE", DATASET)
    yield
    api.call("DELETE", DATASET)


def test_upload_read_refuse_and_delete(api, clean):
    status, body = _upload(api, GOOD)
    assert status == 200, body
    assert body["count"] == 2 and "no ground_truth (line 2)" in body["warnings"][0], body

    status, view = api.call("GET", DATASET)
    assert status == 200, view
    assert view["evaluable"] is True and view["dataset"]["count"] == 2, view
    assert view["dataset"]["questions"][0]["ground_truth"] == "4417."
    assert view["dataset"]["uploadedBy"], view

    status, refused = _upload(api, BAD)
    assert status == 400, refused
    problems = refused["details"]["problems"]
    assert any(p.startswith("line 2: isn't valid JSON") for p in problems), problems
    assert any("unknown field groundTruth" in p for p in problems), problems
    assert api.call("GET", DATASET)[1]["dataset"]["count"] == 2, "a refused file leaves the dataset as it was"

    assert api.call("DELETE", DATASET)[0] == 200
    assert api.call("GET", DATASET)[1]["dataset"] is None


def test_put_without_an_upload_is_refused(api, clean):
    status, body = api.call("PUT", DATASET)
    assert status == 409, body


def test_an_agent_use_case_takes_no_dataset(api, test_use_cases):
    status, view = api.call("GET", "/registry/system-test-agent/golden-dataset")
    assert status == 200 and view["evaluable"] is False, view
    status, body = api.call("POST", "/registry/system-test-agent/golden-dataset", {"size": 10})
    assert status == 400, body


@pytest.mark.example_use_cases
def test_an_evaluation_can_be_started(api, deployment):
    put_sample_golden_dataset(deployment)
    status, view = api.call("GET", "/registry/hr-assistant/golden-dataset")
    assert status == 200 and view.get("dataset"), (status, view)
    started = datetime.now(UTC).isoformat()
    status, body = api.call("POST", "/registry/hr-assistant/golden-dataset/run")
    assert status == 202 and body["status"] == "started", body

    # Its result shows as the last evaluation once it's done
    deadline = time.monotonic() + 600
    last = None
    while time.monotonic() < deadline:
        time.sleep(15)
        last = api.call("GET", "/registry/hr-assistant/golden-dataset")[1].get("lastEvaluation") or {}
        if last.get("evaluatedAt", "") > started:
            break
    assert last and last.get("evaluatedAt", "") > started, f"no result since the run started: {last}"
    assert last["status"] == "completed", last
    assert set(last["ragasScores"]) == {"faithfulness", "answer_relevancy", "context_precision", "context_recall"}
