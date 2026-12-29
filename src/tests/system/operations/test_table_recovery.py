"""The tables whose data can't be recreated have point-in-time recovery (docs/design-envelope.md)."""

import pytest


@pytest.mark.parametrize("kind", ["conversations", "hitl-queue", "metrics", "semantic-cache",
                                  "use-case-history", "use-case-registry"])
def test_the_table_can_be_restored_to_any_second_of_the_last_35_days(deployment, kind):
    backups = deployment.session.client("dynamodb").describe_continuous_backups(
        TableName=deployment.names.table(kind))["ContinuousBackupsDescription"]
    recovery = backups["PointInTimeRecoveryDescription"]
    assert recovery["PointInTimeRecoveryStatus"] == "ENABLED"
    assert recovery["RecoveryPeriodInDays"] == 35
