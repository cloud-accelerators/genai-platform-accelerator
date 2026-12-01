"""AgentCore Memory keeps what it learns about a user within one use case, for a limited time, until it's erased."""

import sys
import time
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from resource_names import MEMORY_NAMESPACE_ROOT  # noqa: E402

USE_CASE = "system-test"
# Something to remember, and a question its documents answer
QUESTION = ("I always prefer answers as short bullet points, and I work part-time. "
            "How much is the home office allowance?")


@pytest.fixture(scope="module")
def memory_id(deployment) -> str:
    memory = deployment.outputs.get("AgentCoreMemoryId")
    if not memory:
        pytest.skip("this deployment has no AgentCore Memory")
    return memory


def test_memories_expire(deployment, memory_id):
    """AgentCore keeps extracted memories for good unless their strategy has an expiry of its own."""
    memory = deployment.session.client("bedrock-agentcore-control").get_memory(memoryId=memory_id)["memory"]
    assert memory["eventExpiryDuration"] == 90
    assert [s.get("recordExpiryDurationDays") for s in memory["strategies"]] == [90], memory["strategies"]


def test_a_memory_stays_in_its_use_case_and_can_be_erased(api, deployment, test_use_cases, test_documents,
                                                          memory_id, test_user_id):
    client = deployment.session.client("bedrock-agentcore")
    user = f"{MEMORY_NAMESPACE_ROOT}/{test_user_id}/"
    session_id = uuid.uuid4().hex

    def memories(path: str) -> list[dict]:
        pages = client.get_paginator("list_memory_records").paginate(memoryId=memory_id, namespacePath=path)
        return [r for page in pages for r in page["memoryRecordSummaries"]
                if any(f"/{session_id}/" in f"{namespace}/" for namespace in r["namespaces"])]

    answer = api.ask(USE_CASE, QUESTION, session_id=session_id)
    assert answer["httpStatus"] == 200, answer
    try:
        # AgentCore extracts memories in the background, a few minutes after the turn
        deadline = time.monotonic() + 600
        while not (found := memories(user)) and time.monotonic() < deadline:
            time.sleep(15)
        assert found, "no memory was extracted: check the router's log for agentcore_store_event_error"
        expected = f"{user}use-cases/{USE_CASE}/{session_id}/preferences"
        assert {namespace.rstrip("/") for r in found for namespace in r["namespaces"]} == {expected}
        assert memories(f"{user}use-cases/{USE_CASE}/")
        assert memories(f"{user}use-cases/system-test-agent/") == [], "another use case can find the memory"
    finally:
        status, body = api.call("DELETE", f"/sessions/{session_id}")
    assert status == 200 and body["memoriesDeleted"] >= 1, body
    deadline = time.monotonic() + 60
    while memories(user) and time.monotonic() < deadline:   # a deleted memory can be listed for a moment
        time.sleep(5)
    assert memories(user) == []
