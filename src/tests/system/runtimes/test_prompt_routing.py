"""Prompt routers defined in promptRouters answer simple-rag use cases (ADR-016, Intelligent Prompt Routing guide).

Runs only when the deployment's config defines promptRouters. Checks that each
router exists and is published to the Lambdas by name, that the example use
case hr-quick-answers, with the UseCases stack, is answered through its router
(the first, unless an administrator chose another) by one of its two models, that the registry keeps
routers to simple-rag models, and that a use case whose router was removed
still answers, with another model, and is reported by the daily model check. For that last one, the test writes a router
name that isn't configured straight into system-test-no-judge's registry
record, as if the router had been removed after it was saved, and removes it
afterwards, even if the test fails.
"""

import json

import pytest
from boto3.dynamodb.conditions import Key

pytestmark = pytest.mark.example_use_cases

EXAMPLE = "hr-quick-answers"
USE_CASE = "system-test-no-judge"
REMOVED = "prompt-router:system-test-removed"
CARRY_OVER = "How many unused days of annual leave can I carry over?"


@pytest.fixture(scope="module")
def routers(deployment) -> dict:
    configured = deployment.config.get("promptRouters")
    if not configured:
        pytest.skip("promptRouters isn't set, so the deployment has no routers")
    return configured


@pytest.fixture(scope="module")
def published(deployment, routers) -> dict:
    """The routers as Foundation wrote them to SSM for the Lambdas."""
    name = f"/{deployment.names.prefix}-prompt-routers"
    return json.loads(deployment.session.client("ssm").get_parameter(Name=name)["Parameter"]["Value"])


def _model_of(arn: str) -> str:
    return arn.rsplit("/", 1)[-1]


def _audit(deployment, request_id: str) -> dict:
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("metrics"))
    items = table.query(KeyConditionExpression=Key("pk").eq(f"REQUEST#{request_id}"))["Items"]
    assert items, f"no audit record for {request_id}"
    return items[0]


def test_every_router_is_published_by_name_and_exists(deployment, routers, published):
    assert set(published) == set(routers), published
    bedrock = deployment.session.client("bedrock")
    for name, router in published.items():
        found = bedrock.get_prompt_router(promptRouterArn=router["arn"])
        assert found["status"] == "AVAILABLE", (name, found["status"])
        # A router the platform created has its default model in models too, as Bedrock requires
        models = {_model_of(m["modelArn"]) for m in found["models"]}
        assert _model_of(found["fallbackModel"]["modelArn"]) in models, (name, found)
        if "defaultModelId" in routers[name]:
            assert found["routingCriteria"]["responseQualityDifference"] == routers[name]["responseQualityDifference"]


@pytest.mark.example_use_cases
def test_the_example_is_answered_through_its_router_by_one_of_its_models(
        api, deployment, routers, published, example_documents):
    # Registered on the first router; an administrator may have chosen another since
    status, body = api.call("GET", f"/registry/{EXAMPLE}")
    assert status == 200 and body.get("modelId", "").startswith("prompt-router:"), body
    router = body["modelId"].removeprefix("prompt-router:")
    assert router in routers, f"{EXAMPLE} is on {router}, which isn't in promptRouters"

    result = api.ask(EXAMPLE, CARRY_OVER)
    assert result["httpStatus"] == 200, result
    assert "5" in result["answer"], result["answer"]
    used = _model_of(str(_audit(deployment, result["requestId"]).get("modelId", "")))
    assert used in {_model_of(m) for m in published[router]["models"]}, \
        f"answered by {used}, not one of {router}'s models"


def test_the_registry_offers_routers_only_as_a_simple_rag_model(api, routers):
    status, body = api.call("GET", "/registry")
    assert status == 200, body
    offered = {r["id"] for r in body["choices"].get("promptRouters", [])}
    assert offered == {f"prompt-router:{name}" for name in routers}, offered
    assert not any(m["id"].startswith("prompt-router:") for m in body["choices"]["models"])


@pytest.mark.parametrize(("change", "refusal"), [
    ({"fallbackModelId": "prompt-router:{first}"}, "always a plain model"),
    ({"modelId": "prompt-router:not-configured"}, "isn't configured"),
    ({"modelId": "{arn}"}, "can't be a router ARN"),
])
def test_the_registry_refuses_a_router_where_it_cant_be_used(api, routers, published, test_use_cases,
                                                            change, refusal):
    first = next(iter(routers))
    body = {k: v.format(first=first, arn=published[first]["arn"]) for k, v in change.items()}
    status, result = api.call("PUT", f"/registry/{USE_CASE}", body)
    assert status == 400, f"accepted {body}: HTTP {status} {result}"
    assert refusal in result["error"], result


def test_the_runtime_cant_change_while_a_use_case_is_on_a_router(api, routers):
    status, result = api.call("PUT", f"/registry/{EXAMPLE}", {"runtime": "strands", "allowedTools": []})
    assert status == 400, result
    assert "while modelId is prompt-router:" in result["error"], result


def test_a_use_case_on_a_removed_router_answers_with_another_model_and_is_reported(
        api, deployment, routers, test_use_cases, test_documents):
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("use-case-registry"))
    table.update_item(Key={"useCaseId": USE_CASE}, UpdateExpression="SET modelId = :m",
                      ExpressionAttributeValues={":m": REMOVED})
    try:
        result = api.ask(USE_CASE, "How much is the home office allowance?")
        status, listing = api.call("GET", "/registry")
        report = json.loads(deployment.session.client("lambda").invoke(
            FunctionName=f"{deployment.names.prefix}-model-lifecycle",
            Payload=json.dumps({"notify": False}))["Payload"].read())
    finally:
        table.update_item(Key={"useCaseId": USE_CASE}, UpdateExpression="REMOVE modelId")

    assert result["httpStatus"] == 200, f"a use case on a removed router stopped answering: {result}"
    assert "340" in result["answer"], result["answer"]
    assert "prompt-router" not in str(_audit(deployment, result["requestId"]).get("modelId", ""))

    flagged = next(uc for uc in listing["useCases"] if uc["useCaseId"] == USE_CASE)
    assert "isn't configured" in flagged.get("promptRouterProblem", ""), flagged

    reported = [f for f in report["notAllowed"] if f["useCaseId"] == USE_CASE]
    assert reported and reported[0]["modelId"] == REMOVED, report["notAllowed"]


def test_the_daily_model_check_follows_each_router_to_its_models(deployment, routers):
    report = json.loads(deployment.session.client("lambda").invoke(
        FunctionName=f"{deployment.names.prefix}-model-lifecycle",
        Payload=json.dumps({"notify": False}))["Payload"].read())
    assert "errorMessage" not in report, report
    for name in routers:
        entry = next((c for c in report["checked"] if c["configuredId"] == f"prompt-router:{name}"), None)
        assert entry, f"router {name} wasn't checked"
        assert f"promptRouters.{name}" in entry["usedBy"], entry
        assert len({c["modelId"] for c in entry["checks"]}) >= 2, f"router {name} not followed to both models: {entry}"
        assert not any(c["status"] == "NOT_FOUND" for c in entry["checks"]), entry
