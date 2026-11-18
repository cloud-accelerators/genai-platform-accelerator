"""A use case's own model that keeps failing is switched to its fallback (ADR-010, the circuit).

Gives system-test-no-judge a model of its own, with the deployment's judge model
as its fallback, records enough failures of that model to open its circuit,
and checks the next question is answered by the fallback, called first.

Without allowedModelIds, the model is one Bedrock doesn't have: a question fails
before the circuit opens (an unknown model's ValidationException isn't retried
on the fallback), so an answer afterwards can only be the circuit's doing. With
allowedModelIds, the registry and IAM refuse a made-up model, so the test uses
an allowed model the deployment doesn't use itself, such as a spare; it skips
if there's none. While the circuit is open that model is never called, so it
needn't be enabled. Either way, the audit record must name the fallback. The
use case's models and the failure counters are put back afterwards, even if
the test fails.
"""

import time

import pytest
from boto3.dynamodb.conditions import Key

USE_CASE = "system-test-no-judge"
UNAVAILABLE_MODEL = "system-test-unavailable-model"
QUESTION = "How much is the home office allowance?"
# Failures are counted per model in 5-minute slots (utils.model_failure_key)
SLOT_SECONDS = 300


def _failing_model(config: dict) -> str:
    """The model to open the circuit of: a made-up one, or an allowed one nothing else uses."""
    allowed = config.get("allowedModelIds")
    if not allowed:
        return UNAVAILABLE_MODEL
    own = {config.get("bedrockModelId"), config.get("judgeModelId"),
           config.get("fallbackModelId") or config.get("judgeModelId"),
           config.get("judgeFallbackModelId") or config.get("bedrockModelId")}
    spares = [m for m in allowed if m not in own and not m.startswith("arn:")]
    if not spares:
        pytest.skip("every model in allowedModelIds is one of the deployment's own; the test needs a spare")
    return spares[0]


@pytest.fixture
def use_case_with_failing_model(api, deployment, test_use_cases, test_documents):
    """The use case on its own model, with a working fallback; returns (model, fallback)."""
    model = _failing_model(deployment.config)
    fallback = deployment.config["judgeModelId"]
    status, body = api.call("PUT", f"/registry/{USE_CASE}", {"modelId": model, "fallbackModelId": fallback})
    assert status == 200, f"setting the use case's models: HTTP {status} {body}"
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("cost-budgets"))
    slot = int(time.time()) // SLOT_SECONDS
    try:
        yield model, fallback
    finally:
        # The registry removes a setting given as null, so the use case gets the standard models again
        api.call("PUT", f"/registry/{USE_CASE}", {"modelId": None, "fallbackModelId": None})
        for s in range(slot - 1, slot + 4):
            table.delete_item(Key={"budgetKey": f"model-failure:{model}:{s}"})


def _model_that_answered(deployment, request_id: str) -> str:
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("metrics"))
    items = table.query(KeyConditionExpression=Key("pk").eq(f"REQUEST#{request_id}"))["Items"]
    assert items, f"no audit record for {request_id}"
    return items[0]["modelId"]


def test_a_failing_model_is_switched_to_its_fallback_once_its_circuit_opens(
        api, deployment, use_case_with_failing_model):
    model, fallback = use_case_with_failing_model

    if model == UNAVAILABLE_MODEL:
        # Circuit closed: the unknown model is called first and its error isn't one that fails over
        before = api.ask(USE_CASE, QUESTION)
        assert before["httpStatus"] >= 400, f"answered with a model Bedrock doesn't have: {before}"

    # Record the failures that open its circuit, as invoke_model would
    threshold = int(deployment.config.get("modelFailoverThreshold", 5))
    now = int(time.time())
    deployment.session.resource("dynamodb").Table(deployment.names.table("cost-budgets")).put_item(Item={
        "budgetKey": f"model-failure:{model}:{now // SLOT_SECONDS}",
        "failureCount": threshold, "ttl": now + 3600,
    })

    after = api.ask(USE_CASE, QUESTION)
    assert after["httpStatus"] == 200, f"not answered with the circuit open: {after}"
    assert "340" in after["answer"], after["answer"]
    assert _model_that_answered(deployment, after["requestId"]) == fallback
