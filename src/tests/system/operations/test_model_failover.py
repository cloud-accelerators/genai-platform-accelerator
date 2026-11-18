"""A use case's own model that keeps failing is switched to its fallback (ADR-010, the circuit).

Gives system-test-no-judge a model ID Bedrock doesn't have, with the deployment's
judge model as its fallback. Bedrock refuses an unknown model with a
ValidationException, which is never retried on the fallback, so a question fails
until the model's circuit is open. The test then records enough failures of
the unknown model to open it: the next question must be answered by the
fallback, called first. The use case's models and the failure counters are put
back afterwards, even if the test fails.
"""

import time

import pytest
from boto3.dynamodb.conditions import Key

USE_CASE = "system-test-no-judge"
UNAVAILABLE_MODEL = "system-test-unavailable-model"
QUESTION = "How much is the home office allowance?"
# Failures are counted per model in 5-minute slots (utils.model_failure_key)
SLOT_SECONDS = 300


@pytest.fixture
def use_case_with_unavailable_model(api, deployment, test_use_cases, test_documents):
    """The use case on a model Bedrock can't find, with a working fallback; returns the fallback."""
    if deployment.config.get("allowedModelIds"):
        pytest.skip("allowedModelIds is set, so the registry refuses the unavailable model this test needs")
    fallback = deployment.config["judgeModelId"]
    status, body = api.call("PUT", f"/registry/{USE_CASE}",
                            {"modelId": UNAVAILABLE_MODEL, "fallbackModelId": fallback})
    assert status == 200, f"setting the use case's models: HTTP {status} {body}"
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("cost-budgets"))
    slot = int(time.time()) // SLOT_SECONDS
    try:
        yield fallback
    finally:
        # The registry removes a setting given as null, so the use case gets the standard models again
        api.call("PUT", f"/registry/{USE_CASE}", {"modelId": None, "fallbackModelId": None})
        for s in range(slot - 1, slot + 4):
            table.delete_item(Key={"budgetKey": f"model-failure:{UNAVAILABLE_MODEL}:{s}"})


def _model_that_answered(deployment, request_id: str) -> str:
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("metrics"))
    items = table.query(KeyConditionExpression=Key("pk").eq(f"REQUEST#{request_id}"))["Items"]
    assert items, f"no audit record for {request_id}"
    return items[0]["modelId"]


def test_a_failing_model_is_switched_to_its_fallback_once_its_circuit_opens(
        api, deployment, use_case_with_unavailable_model):
    fallback = use_case_with_unavailable_model

    # Circuit closed: the unknown model is called first and its error isn't one that fails over
    before = api.ask(USE_CASE, QUESTION)
    assert before["httpStatus"] >= 400, f"answered with a model Bedrock doesn't have: {before}"

    # Record the failures that open its circuit, as invoke_model would
    threshold = int(deployment.config.get("modelFailoverThreshold", 5))
    now = int(time.time())
    deployment.session.resource("dynamodb").Table(deployment.names.table("cost-budgets")).put_item(Item={
        "budgetKey": f"model-failure:{UNAVAILABLE_MODEL}:{now // SLOT_SECONDS}",
        "failureCount": threshold, "ttl": now + 3600,
    })

    after = api.ask(USE_CASE, QUESTION)
    assert after["httpStatus"] == 200, f"not answered with the circuit open: {after}"
    assert "340" in after["answer"], after["answer"]
    assert _model_that_answered(deployment, after["requestId"]) == fallback
