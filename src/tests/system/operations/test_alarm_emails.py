"""A CloudWatch alarm can publish to the alert topic, so its email can be sent (alarms guide, Where alerts go).

Sets one alarm to ALARM by hand, which sends one real email saying it's a test,
then puts it back to OK. The test sees that SNS accepted the alert, not that the
email arrived: that also needs a confirmed subscription, so check the inbox.
"""

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

# Rarely fires, and nothing in the system tests sets it off
ALARM = "knowledge-index-errors"


@pytest.fixture
def forced_alarm(deployment) -> Iterator[dict]:
    """The alarm, set to ALARM by hand, with when that happened; put back to OK afterwards."""
    cloudwatch = deployment.session.client("cloudwatch")
    name = f"{deployment.names.prefix}-{ALARM}"
    alarms = cloudwatch.describe_alarms(AlarmNames=[name])["MetricAlarms"]
    assert alarms, f"no alarm named {name}"
    alarm = alarms[0]
    if alarm["StateValue"] == "ALARM":
        pytest.skip(f"{name} is already in ALARM for a real reason, and setting it again wouldn't run its action")
    started = datetime.now(UTC)
    try:
        cloudwatch.set_alarm_state(AlarmName=name, StateValue="ALARM",
                                   StateReason="System test: checking that alarm emails can be sent. No action needed.")
        yield {"name": name, "actions": alarm["AlarmActions"], "started": started}
    finally:
        cloudwatch.set_alarm_state(AlarmName=name, StateValue="OK", StateReason="System test finished.")


def test_an_alarm_can_publish_to_the_alert_topic(deployment, forced_alarm):
    topic = f":{deployment.names.prefix}-alerts"
    assert [a for a in forced_alarm["actions"] if a.endswith(topic)], forced_alarm["actions"]
    cloudwatch = deployment.session.client("cloudwatch")
    results: list[dict] = []
    deadline = time.monotonic() + 90   # the action runs within seconds; its history can take longer to show
    while not results and time.monotonic() < deadline:
        time.sleep(5)
        history = cloudwatch.describe_alarm_history(
            AlarmName=forced_alarm["name"], HistoryItemType="Action",
            StartDate=forced_alarm["started"] - timedelta(seconds=5),
            EndDate=datetime.now(UTC) + timedelta(minutes=1))["AlarmHistoryItems"]
        results = [item for item in history if topic in item["HistorySummary"]]
    assert results, f"{forced_alarm['name']} recorded no action on the alert topic"
    failed = [item["HistoryData"] for item in results if not item["HistorySummary"].startswith("Successfully executed")]
    assert not failed, failed
