"""Smoke: the daily model lifecycle check finds every model the deployment uses (model access runbook, Retirement alerts).

Runs the check once with {"notify": false}, so it reports without emailing. A
model that's Legacy doesn't fail the test, since that's what the check is for
and its alarm and email cover it; a model Bedrock can't find does, because every
call to it fails.
"""

import json

import pytest


@pytest.fixture(scope="module")
def report(deployment) -> dict:
    lam = deployment.session.client("lambda")
    response = lam.invoke(FunctionName=f"{deployment.names.prefix}-model-lifecycle",
                          Payload=json.dumps({"notify": False}))
    result = json.loads(response["Payload"].read())
    if "FunctionError" in response:
        pytest.fail(f"the model lifecycle check failed: {result.get('errorMessage', result)}")
    return result


def test_checks_every_model_setting(deployment, report):
    settings = {s for entry in report["checked"] for s in entry["usedBy"]}
    assert {"bedrockModelId", "judgeModelId", "fallbackModelId", "embeddingModelId"} <= settings, settings


def test_every_model_in_use_can_be_found(report):
    missing = [p["configuredId"] for p in report["problems"] if p["status"] == "NOT_FOUND"]
    assert not missing, f"Bedrock can't find these models, so every call to them fails: {missing}"


def test_each_model_is_checked_in_the_deployments_region(deployment, report):
    region = deployment.config["region"]
    unchecked = [entry["configuredId"] for entry in report["checked"] if not entry["skipped"]
                 and not any(c["region"] == region and c["status"] != "UNCHECKED" for c in entry["checks"])]
    assert not unchecked, f"not checked in {region}: {unchecked}"


def test_reports_without_emailing(report):
    assert report["emailed"] is False
