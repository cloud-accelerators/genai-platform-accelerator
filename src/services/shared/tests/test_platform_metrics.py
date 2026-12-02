"""Tests for count_platform_wide, which publishes the metrics platform-wide alarms watch."""
import json


def test_a_count_stays_out_of_the_callers_dimensions(capsys):
    """The alarms watch the service dimension alone; the router adds UseCaseId to its other metrics."""
    import utils
    utils.metrics.add_dimension(name="UseCaseId", value="hr")
    try:
        utils.count_platform_wide("AsyncAgentFailed")
    finally:
        utils.metrics.clear_metrics()
    emitted = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert emitted["AsyncAgentFailed"] == [1.0]
    assert "UseCaseId" not in emitted
    assert emitted["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [["service"]]
