"""The daily model lifecycle check finds every model the deployment uses (model access runbook, Retirement alerts).

Runs the check once with {"notify": false}, so it reports without emailing. A
model that's Legacy doesn't fail the test, since that's what the check is for
and its alarm and email cover it; a model Bedrock can't find does, because every
call to it fails.
"""

import json
import time
from datetime import UTC, datetime, timedelta

import pytest


@pytest.fixture(scope="module")
def report(deployment) -> dict:
    lam = deployment.session.client("lambda")
    started = datetime.now(UTC)
    response = lam.invoke(FunctionName=f"{deployment.names.prefix}-model-lifecycle",
                          Payload=json.dumps({"notify": False}))
    result = json.loads(response["Payload"].read())
    if "FunctionError" in response:
        pytest.fail(f"the model lifecycle check failed: {result.get('errorMessage', result)}")
    return {**result, "started": started}


def test_checks_every_model_setting(deployment, report):
    settings = {s for entry in report["checked"] for s in entry["usedBy"]}
    assert {"bedrockModelId", "judgeModelId", "fallbackModelId", "judgeFallbackModelId",
            "embeddingModelId"} <= settings, settings


@pytest.mark.knowledge_base
def test_checks_the_knowledge_bases_embedding_model(report):
    """Missing when the check may not read the Knowledge Base: it logs that and carries on."""
    settings = {s for entry in report["checked"] for s in entry["usedBy"]}
    assert any(s.startswith("embedding model of Knowledge Base ") for s in settings), settings


def test_every_model_in_use_can_be_found(report):
    missing = [p["configuredId"] for p in report["problems"] if p["status"] == "NOT_FOUND"]
    assert not missing, f"Bedrock can't find these models, so every call to them fails: {missing}"


def _region_called_in(configured_id: str, deployment_region: str) -> str:
    """Where the deployment calls a model: the Region in its ARN (the rerank model, in rerankRegion), else its own."""
    parts = configured_id.split(":")
    return parts[3] if configured_id.startswith("arn:") and len(parts) > 3 and parts[3] else deployment_region


def test_each_model_is_checked_in_the_region_its_called_in(deployment, report):
    region = deployment.config["region"]
    unchecked = [entry["configuredId"] for entry in report["checked"] if not entry["skipped"]
                 and not any(c["region"] == _region_called_in(entry["configuredId"], region)
                             and c["status"] != "UNCHECKED" for c in entry["checks"])]
    assert not unchecked, f"not checked in the Region each is called in: {unchecked}"


def test_reports_without_emailing(report):
    assert report["emailed"] is False


def test_publishes_the_metric_its_alarm_watches(deployment, report):
    """The alarm only sees a datapoint whose namespace, name and dimensions match its own exactly."""
    cloudwatch = deployment.session.client("cloudwatch")
    alarm_name = f"{deployment.names.prefix}-models-retiring"
    alarms = cloudwatch.describe_alarms(AlarmNames=[alarm_name])["MetricAlarms"]
    assert alarms, f"no alarm named {alarm_name}"
    alarm = alarms[0]
    query = [{"Id": "m", "ReturnData": True, "MetricStat": {
        "Metric": {"Namespace": alarm["Namespace"], "MetricName": alarm["MetricName"],
                   "Dimensions": alarm["Dimensions"]},
        "Period": 60, "Stat": "Maximum"}}]
    values: list[float] = []
    deadline = time.monotonic() + 180   # new datapoints can take a minute or two to show
    while not values and time.monotonic() < deadline:
        time.sleep(15)
        values = cloudwatch.get_metric_data(
            MetricDataQueries=query, StartTime=report["started"] - timedelta(minutes=1),
            EndTime=datetime.now(UTC) + timedelta(minutes=1))["MetricDataResults"][0]["Values"]
    assert values, f"no {alarm['MetricName']} datapoint with the alarm's dimensions {alarm['Dimensions']} since the run"
    assert max(values) == len(report["problems"]), (values, report["problems"])
