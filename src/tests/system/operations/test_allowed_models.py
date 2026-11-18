"""Use cases may only use the deployment's allowed models (allowedModelIds).

Runs only when the deployment's config sets allowedModelIds. The registry must
refuse a model that isn't allowed and offer only the allowed ones; a use case
whose model was taken off the list must still answer, with the deployment's
model. For that, the test writes a model that isn't allowed straight into
system-test-no-judge's registry record, as if the list had changed after it was
saved, and removes it afterwards, even if the test fails.
"""

import pytest
from boto3.dynamodb.conditions import Key

USE_CASE = "system-test-no-judge"
NOT_ALLOWED = "system-test-model-not-allowed"
QUESTION = "How much is the home office allowance?"


@pytest.fixture(scope="module")
def allowed(deployment) -> list[str]:
    models = deployment.config.get("allowedModelIds")
    if not models:
        pytest.skip("allowedModelIds isn't set, so any model is allowed")
    return models


def test_the_registry_refuses_a_model_that_isnt_allowed(api, allowed, test_use_cases):
    status, body = api.call("PUT", f"/registry/{USE_CASE}", {"modelId": NOT_ALLOWED})
    assert status == 400, f"a model that isn't allowed was accepted: HTTP {status} {body}"
    assert "isn't one of the models this deployment allows" in body["error"], body


def test_the_model_choices_are_only_the_allowed_ones(api, deployment, allowed, test_use_cases):
    status, body = api.call("GET", "/registry")
    assert status == 200, body
    offered = {m["id"] for m in body["choices"]["models"]}
    # The deployment's own models are allowed whether listed or not
    own = {deployment.config[k] for k in ("bedrockModelId", "judgeModelId") if deployment.config.get(k)}
    assert offered <= set(allowed) | own | {deployment.config.get("fallbackModelId"),
                                            deployment.config.get("judgeFallbackModelId")}, offered
    assert set(allowed) <= offered, f"allowed models not offered: {set(allowed) - offered}"


def test_a_use_case_whose_model_isnt_allowed_answers_with_the_deployments(
        api, deployment, allowed, test_use_cases, test_documents):
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("use-case-registry"))
    table.update_item(Key={"useCaseId": USE_CASE}, UpdateExpression="SET modelId = :m",
                      ExpressionAttributeValues={":m": NOT_ALLOWED})
    try:
        result = api.ask(USE_CASE, QUESTION)
    finally:
        table.update_item(Key={"useCaseId": USE_CASE}, UpdateExpression="REMOVE modelId")
    assert result["httpStatus"] == 200, f"not answered with the deployment's model: {result}"
    assert "340" in result["answer"], result["answer"]
    audit = deployment.session.resource("dynamodb").Table(deployment.names.table("metrics"))
    items = audit.query(KeyConditionExpression=Key("pk").eq(f"REQUEST#{result['requestId']}"))["Items"]
    assert items and items[0]["modelId"] != NOT_ALLOWED, items
