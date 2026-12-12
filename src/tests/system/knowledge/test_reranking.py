"""Reranking: a search's passages reordered by the deployment's rerank model, in its rerank Region.

Calls inbound-rag directly, as the runtimes do, and reads its log for the rerank
call's outcome. Skipped when the deployment has no rerankModelId.
"""

import json
import time
import uuid

import pytest

QUESTION = "How much is the home office allowance for remote workers?"
LOG_WAIT_SECONDS = 90


@pytest.fixture(scope="module")
def inbound_rag(deployment):
    lam = deployment.session.client("lambda")
    function = f"{deployment.names.prefix}-inbound-rag"
    variables = lam.get_function_configuration(FunctionName=function)["Environment"]["Variables"]
    if not variables.get("RERANK_MODEL_ID"):
        pytest.skip("this deployment has no rerankModelId")

    def search(top_k: int, **extra) -> tuple[str, dict]:
        request_id = str(uuid.uuid4())
        response = lam.invoke(FunctionName=function, Payload=json.dumps({
            "query": QUESTION, "topK": top_k, "indexName": "system-test",
            "requestId": request_id, "useCaseId": "system-test", **extra,
        }))
        result = json.loads(response["Payload"].read())
        assert "FunctionError" not in response and not result.get("error"), result
        return request_id, result
    return search


def _log_entry(deployment, request_id: str, message: str, wait: int = 0) -> dict | None:
    """inbound-rag's log entry with this message for the request, waiting up to `wait` seconds for it."""
    logs = deployment.session.client("logs")
    group = f"/aws/lambda/{deployment.names.prefix}-inbound-rag"
    deadline = time.monotonic() + wait
    while True:
        events = logs.filter_log_events(logGroupName=group, startTime=int((time.time() - 600) * 1000),
                                        filterPattern=f'"{message}" "{request_id}"')["events"]
        if events:
            return json.loads(events[0]["message"])
        if time.monotonic() >= deadline:
            return None
        time.sleep(5)


def _logged(deployment, request_id: str) -> dict | None:
    """inbound-rag's rag_retrieval_complete entry for the request: once it's there, so is any rerank entry."""
    return _log_entry(deployment, request_id, "rag_retrieval_complete", LOG_WAIT_SECONDS)


def test_passages_are_reranked_and_the_best_kept(deployment, test_documents, inbound_rag):
    request_id, result = inbound_rag(2)
    chunks = result["chunks"]
    assert 0 < len(chunks) <= 2, result
    # Scored by the rerank model, best first
    scores = [c["score"] for c in chunks]
    assert scores == sorted(scores, reverse=True) and all(0 <= s <= 1 for s in scores), scores
    assert "340" in chunks[0]["text"], chunks[0]["text"]
    assert result["sources"][0].endswith("remote-working-policy.txt"), result["sources"]

    assert _logged(deployment, request_id), "inbound-rag's log for the search didn't arrive"
    failed = _log_entry(deployment, request_id, "rerank_failed")
    assert failed is None, failed
    complete = _log_entry(deployment, request_id, "rerank_complete")
    assert complete, "inbound-rag logged no rerank_complete for the search"
    # Four candidates for each passage kept, as many as the index holds
    assert complete["candidates"] <= 8 and complete["kept"] == len(chunks), complete
    print(f"rerank call took {complete['latency_ms']} ms for {complete['candidates']} passages")


def test_a_use_case_with_reranking_off_keeps_the_search_order(deployment, test_documents, inbound_rag):
    request_id, result = inbound_rag(2, enableReranking=False)
    assert 0 < len(result["chunks"]) <= 2, result
    assert _logged(deployment, request_id), "inbound-rag's log for the search didn't arrive"
    assert _log_entry(deployment, request_id, "rerank_complete") is None
    assert _log_entry(deployment, request_id, "rerank_failed") is None
