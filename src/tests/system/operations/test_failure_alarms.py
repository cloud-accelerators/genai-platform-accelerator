"""Each failure alarm watches the series its failures land in, so it fires (alarms guide, Alarms).

The alarms on platform metrics get one datapoint each, put on the series the
Lambdas publish to; the dead-letter queue alarms get one marked message in their
queue, deleted afterwards. Each alarm's actions are turned off while it's forced,
so nothing is emailed (test_alarm_emails checks that alarms can email), and turned
back on once it's in ALARM. It then stays in ALARM, without emailing, until the
datapoint or message is gone: a few minutes, or up to a few hours for the hourly
cache-entries-skipped. An alarm already in ALARM is left out, since it can't be
seen to fire.

The API and review workflow alarms watch AWS's own metrics, which can't be put
by hand, so those tests check the API and state machine they name exist.
"""

import contextlib
import json
import time
import uuid
from collections.abc import Iterator

import pytest

# Alarm (without the prefix) -> the platform metric it watches, with service alone
PLATFORM_ALARMS = {
    "agent-runs-failed":           "AsyncAgentFailed",
    "caller-assertion-not-signed": "CallerAssertionNotSigned",
    "pii-scrub-failed":            "PiiScrubFailed",
    "cache-entries-skipped":       "CacheEntriesSkipped",
    "guardrail-interventions-high": "GuardrailIntervened",
}
DLQS = ["ingestion-dlq", "feedback-dlq", "use-case-history-dlq"]
# CloudWatch evaluates every minute; a put datapoint shows within a couple
PLATFORM_WAIT_SECONDS = 5 * 60
# SQS can take up to 15 minutes to publish a queue's metrics again once a message
# arrives in a queue that's been empty
DLQ_WAIT_SECONDS = 20 * 60


def _alarm(deployment, short_name: str) -> dict:
    cloudwatch = deployment.session.client("cloudwatch")
    name = f"{deployment.names.prefix}-{short_name}"
    alarms = cloudwatch.describe_alarms(AlarmNames=[name])["MetricAlarms"]
    assert alarms, f"no alarm named {name}"
    return alarms[0]


@pytest.fixture
def silenced(deployment) -> Iterator[list[str]]:
    """Turns off the actions of the alarms the test adds its names to; turns them on again afterwards."""
    cloudwatch = deployment.session.client("cloudwatch")
    names: list[str] = []
    try:
        yield names
    finally:
        if names:
            cloudwatch.enable_alarm_actions(AlarmNames=names)


def _silence_unless_in_alarm(deployment, silenced: list[str], short_names: list[str]) -> list[str]:
    """Turns off the actions of each alarm not already in ALARM; returns their full names."""
    ready = []
    for short_name in short_names:
        alarm = _alarm(deployment, short_name)
        assert alarm["ActionsEnabled"], f"{alarm['AlarmName']}'s actions are off: a past run may have left them"
        if alarm["StateValue"] != "ALARM":
            ready.append(alarm["AlarmName"])
    if ready:
        deployment.session.client("cloudwatch").disable_alarm_actions(AlarmNames=ready)
        silenced.extend(ready)
    return ready


def _wait_for_alarm(deployment, names: list[str], seconds: int) -> list[str]:
    """The alarms still not in ALARM when the time is up."""
    cloudwatch = deployment.session.client("cloudwatch")
    waiting = set(names)
    deadline = time.monotonic() + seconds
    while waiting and time.monotonic() < deadline:
        time.sleep(15)
        states = cloudwatch.describe_alarms(AlarmNames=sorted(waiting))["MetricAlarms"]
        waiting -= {a["AlarmName"] for a in states if a["StateValue"] == "ALARM"}
    return sorted(waiting)


def test_each_platform_failure_alarm_fires_on_its_metric(deployment, silenced):
    ready = _silence_unless_in_alarm(deployment, silenced, list(PLATFORM_ALARMS))
    if not ready:
        pytest.skip("every alarm is already in ALARM")
    prefix = f"{deployment.names.prefix}-"
    # Each alarm's own threshold, as one failure isn't enough for every alarm
    thresholds = {name: _alarm(deployment, name.removeprefix(prefix))["Threshold"] for name in ready}
    deployment.session.client("cloudwatch").put_metric_data(Namespace="GenAIAccelerator", MetricData=[
        {"MetricName": PLATFORM_ALARMS[name.removeprefix(prefix)], "Value": thresholds[name], "Unit": "Count",
         "Dimensions": [{"Name": "service", "Value": "accelerator"}]}
        for name in ready])
    assert _wait_for_alarm(deployment, ready, PLATFORM_WAIT_SECONDS) == []


@contextlib.contextmanager
def _dlq_messages(deployment) -> Iterator[None]:
    """One marked message in each dead-letter queue, deleted afterwards."""
    sqs = deployment.session.client("sqs")
    sent: dict[str, str] = {}   # queue URL -> message ID
    try:
        for queue in DLQS:
            url = sqs.get_queue_url(QueueName=f"{deployment.names.prefix}-{queue}")["QueueUrl"]
            body = json.dumps({"systemTest": "dead-letter queue alarm", "id": str(uuid.uuid4())})
            sent[url] = sqs.send_message(QueueUrl=url, MessageBody=body)["MessageId"]
        yield
    finally:
        for url, message_id in sent.items():
            _delete_message(sqs, url, message_id)


def _delete_message(sqs, url: str, message_id: str) -> None:
    """Deletes one message; any other received meanwhile is made visible again at once."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        for message in sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10, WaitTimeSeconds=2,
                                           VisibilityTimeout=30).get("Messages", []):
            if message["MessageId"] == message_id:
                sqs.delete_message(QueueUrl=url, ReceiptHandle=message["ReceiptHandle"])
                return
            sqs.change_message_visibility(QueueUrl=url, ReceiptHandle=message["ReceiptHandle"],
                                          VisibilityTimeout=0)
    pytest.fail(f"couldn't find message {message_id} in {url} to delete it")


def test_each_dead_letter_queue_alarm_fires_while_its_queue_holds_a_message(deployment, silenced):
    ready = _silence_unless_in_alarm(deployment, silenced, [f"{queue}-messages" for queue in DLQS])
    if not ready:
        pytest.skip("every dead-letter queue alarm is already in ALARM")
    # Sent only once the alarms are silenced, so the message never emails
    with _dlq_messages(deployment):
        assert _wait_for_alarm(deployment, ready, DLQ_WAIT_SECONDS) == []


def test_the_api_alarm_watches_the_deployed_api(deployment):
    alarm = _alarm(deployment, "api-5xx")
    assert (alarm["Namespace"], alarm["MetricName"]) == ("AWS/ApiGateway", "5XXError")
    api_name = {d["Name"]: d["Value"] for d in alarm["Dimensions"]}["ApiName"]
    assert api_name == deployment.names.rest_api
    apis = [api for page in deployment.session.client("apigateway").get_paginator("get_rest_apis").paginate()
            for api in page["items"] if api["name"] == api_name]
    assert len(apis) == 1, f"expected one REST API named {api_name}, found {len(apis)}"


def test_the_review_alarm_watches_the_deployed_workflow(deployment):
    alarm = _alarm(deployment, "hitl-workflow-failed")
    assert (alarm["Namespace"], alarm["MetricName"]) == ("AWS/States", "ExecutionsFailed")
    arn = {d["Name"]: d["Value"] for d in alarm["Dimensions"]}["StateMachineArn"]
    machine = deployment.session.client("stepfunctions").describe_state_machine(stateMachineArn=arn)
    assert machine["name"] == f"{deployment.names.prefix}-hitl-workflow"
