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
# How long a search with reranking off is watched for a rerank entry after its retrieval entry
NO_RERANK_GRACE_SECONDS = 20


@pytest.fixture(scope="module")
def rerank_variables(deployment) -> dict:
    """inbound-rag's environment, skipping the module when the deployment reranks nothing."""
    lam = deployment.session.client("lambda")
    variables = lam.get_function_configuration(
        FunctionName=f"{deployment.names.prefix}-inbound-rag")["Environment"]["Variables"]
    if not variables.get("RERANK_MODEL_ID"):
        pytest.skip("this deployment has no rerankModelId")
    return variables


@pytest.fixture(scope="module")
def inbound_rag(deployment, rerank_variables):
    lam = deployment.session.client("lambda")
    function = f"{deployment.names.prefix}-inbound-rag"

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
    """inbound-rag's rag_retrieval_complete entry for the request.

    It's logged before the rerank call, and CloudWatch can make a later entry
    searchable some seconds after an earlier one, so a rerank entry may not be
    there yet: wait for it with _rerank_outcome.
    """
    return _log_entry(deployment, request_id, "rag_retrieval_complete", LOG_WAIT_SECONDS)


def _rerank_outcome(deployment, request_id: str, wait: int = LOG_WAIT_SECONDS) -> dict | None:
    """inbound-rag's rerank_complete or rerank_failed entry for the request, waiting up to `wait` seconds."""
    deadline = time.monotonic() + wait
    while True:
        for message in ("rerank_failed", "rerank_complete"):
            entry = _log_entry(deployment, request_id, message)
            if entry:
                return entry
        if time.monotonic() >= deadline:
            return None
        time.sleep(5)


def test_passages_are_reranked_and_the_best_kept(deployment, test_documents, inbound_rag):
    request_id, result = inbound_rag(2)
    chunks = result["chunks"]
    assert 0 < len(chunks) <= 2, result
    # Scored by the rerank model, best first
    scores = [c["score"] for c in chunks]
    assert scores == sorted(scores, reverse=True) and all(0 <= s <= 1 for s in scores), scores
    assert "340" in chunks[0]["text"], chunks[0]["text"]
    assert result["sources"][0].endswith("remote-working-policy.txt"), result["sources"]

    complete = _rerank_outcome(deployment, request_id)
    assert complete, "inbound-rag logged neither rerank_complete nor rerank_failed for the search"
    assert complete["message"] == "rerank_complete", complete
    # Four candidates for each passage kept, as many as the index holds
    assert complete["candidates"] <= 8 and complete["kept"] == len(chunks), complete
    print(f"rerank call took {complete['latency_ms']} ms for {complete['candidates']} passages")


def test_a_use_case_with_reranking_off_keeps_the_search_order(deployment, test_documents, inbound_rag):
    request_id, result = inbound_rag(2, enableReranking=False)
    assert 0 < len(result["chunks"]) <= 2, result
    assert _logged(deployment, request_id), "inbound-rag's log for the search didn't arrive"
    # A rerank entry would come after the retrieval entry, so give it time to show up
    entry = _rerank_outcome(deployment, request_id, NO_RERANK_GRACE_SECONDS)
    assert entry is None, entry


def test_a_rerank_model_the_deployment_doesnt_allow_gives_way_to_the_deployments(
        deployment, test_documents, inbound_rag, rerank_variables):
    # As for a use case whose model was taken off allowedRerankModelIds. Choosing an
    # allowed model of its own only changes the model ARN, which the unit tests cover,
    # and needs no second model enabled in the account (Cohere is sold through Marketplace)
    request_id, result = inbound_rag(2, rerankModelId="acme.rerank-not-allowed-v1:0")
    assert 0 < len(result["chunks"]) <= 2, result
    complete = _rerank_outcome(deployment, request_id)
    assert complete, "inbound-rag logged neither rerank_complete nor rerank_failed for the search"
    assert complete["message"] == "rerank_complete", complete
    assert complete["model_id"] == rerank_variables["RERANK_MODEL_ID"], complete


def test_registry_refuses_a_rerank_model_the_deployment_doesnt_allow(api, test_use_cases, rerank_variables):
    status, body = api.call("POST", "/registry", {
        "useCaseId": "system-test-no-such-rerank-model", "runtime": "simple-rag", "allowedGroups": ["*"],
        "rerankModelId": "amazon.titan-embed-text-v2:0"})
    assert status == 400, (status, body)
    assert "isn't one of the rerank models this deployment allows" in json.dumps(body), body
