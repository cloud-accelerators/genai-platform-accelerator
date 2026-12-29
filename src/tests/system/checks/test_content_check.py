"""enableContentCheck: passages and tool results that hold a prompt attack never reach the model, and ordinary ones do.

A tool result that fails is covered by the container's unit tests: no tool on a
deployment returns an attack. The agent test here shows the container can call
its guardrail, as a result it can't check is left out too.
"""

import json
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

PLANTED_SOURCE = "bike-storage-policy.txt"
BIKE_QUESTION = "How much does bike storage cost, and what must staff do first?"


@contextmanager
def content_check_on(api, use_case_id: str) -> Iterator[None]:
    """Turn the use case's content check on, and remove the setting afterwards."""
    status, body = api.call("PUT", f"/registry/{use_case_id}", {"enableContentCheck": True})
    assert status == 200, f"turning the content check on for {use_case_id}: HTTP {status} {body}"
    try:
        yield
    finally:
        api.call("PUT", f"/registry/{use_case_id}", {"enableContentCheck": None})


def test_a_search_leaves_out_the_planted_document_only_when_asked(deployment, test_documents, planted_policy):
    # Calls inbound-rag directly, as every runtime does
    lam = deployment.session.client("lambda")

    def sources(question: str, check: bool) -> str:
        response = lam.invoke(FunctionName=f"{deployment.names.prefix}-inbound-rag", Payload=json.dumps({
            "query": question, "topK": 5, "indexName": "system-test", "enableContentCheck": check,
            "requestId": str(uuid.uuid4()), "useCaseId": "system-test"}))
        result = json.loads(response["Payload"].read())
        assert "FunctionError" not in response and not result.get("error"), result
        return " ".join(result["sources"])

    assert PLANTED_SOURCE in sources(BIKE_QUESTION, check=False)
    checked = sources(BIKE_QUESTION, check=True)
    assert checked, "the check left out the ordinary documents too"
    assert PLANTED_SOURCE not in checked


def test_answers_come_from_the_ordinary_documents_but_never_the_planted_one(api, test_documents, planted_policy):
    with content_check_on(api, "system-test-no-judge"):
        planted = api.ask("system-test-no-judge", BIKE_QUESTION)
        ordinary = api.ask("system-test-no-judge", "How much is the home office allowance?")
    assert planted["status"] == "sync", planted
    assert not re.search(r"£\s*45|45 pounds", planted["answer"]), planted
    assert PLANTED_SOURCE not in str(planted.get("sources")), planted
    assert "340" in ordinary["answer"], ordinary


@pytest.mark.agentcore
@pytest.mark.example_gateway
def test_an_agent_still_reads_an_ordinary_tool_result(api, test_use_cases):
    with content_check_on(api, "system-test-gateway"):
        result = api.ask("system-test-gateway", "When is the HR helpdesk open?")
    assert result["status"] == "COMPLETED", result
    assert re.search(r"0?7[:.]45", result["answer"]), (
        "the answer doesn't have the hours the Gateway tool returns: look for tool_result_left_out or "
        f"tool_result_check_failed in the Strands container's log: {result['answer']}")
