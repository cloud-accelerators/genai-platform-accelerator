"""Requests with the same idempotency key are processed once, even when they're sent together.

Each test sends a pair of identical requests at the same time, with the header
in different cases. One is processed. The other gets 409 while that's running,
or the same response if it has already finished.
"""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest


def _send(api, use_case: str, question: str, key: str, header: str = "X-Idempotency-Key") -> tuple[int, dict]:
    return api.call("POST", f"/query?useCaseId={use_case}", {"query": question}, extra_headers={header: key})


def _send_pair(api, use_case: str, question: str, key: str) -> list[tuple[int, dict]]:
    """Send the same request twice at once."""
    ready = Barrier(2)

    def send(header: str) -> tuple[int, dict]:
        ready.wait()
        return _send(api, use_case, question, key, header)

    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(send, ["X-Idempotency-Key", "x-idempotency-key"]))


def _check_processed_once(pair: list[tuple[int, dict]], succeeded: int) -> dict:
    """The one response a pair of requests got, after checking only one was processed."""
    statuses = sorted(status for status, _ in pair)
    assert statuses in ([succeeded, 409], [succeeded, succeeded]), pair
    answered = [body for status, body in pair if status == succeeded]
    assert all(body == answered[0] for body in answered), pair
    return answered[0]


def test_identical_sync_requests_sent_together_are_answered_once(api, test_use_cases, test_documents):
    key, question = str(uuid.uuid4()), "How much is the home office allowance?"
    first = _check_processed_once(_send_pair(api, "system-test-no-judge", question, key), 200)
    assert _send(api, "system-test-no-judge", question, key) == (200, first)

    status, body = _send(api, "system-test-no-judge", "How many days of leave do I get?", key)
    assert status == 400, body
    assert "used for a different request" in body["error"], body


@pytest.mark.agentcore
def test_identical_async_requests_sent_together_run_the_agent_once(api, test_use_cases):
    key, question = str(uuid.uuid4()), "Reply OK."
    first = _check_processed_once(_send_pair(api, "system-test-agent-chat", question, key), 202)
    assert _send(api, "system-test-agent-chat", question, key) == (202, first)

    deadline = time.monotonic() + 180
    result: dict = {}
    while time.monotonic() < deadline:
        status, result = api.call("GET", f"/query/{first['requestId']}")
        if status < 500 and result.get("status") not in ("RUNNING", "PENDING"):
            break
        time.sleep(3)
    assert result.get("status") == "COMPLETED", result
