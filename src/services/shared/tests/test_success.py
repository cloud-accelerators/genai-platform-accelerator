"""Tests for the success() API response helper."""

import json
from datetime import UTC, datetime
from decimal import Decimal


def test_dynamodb_numbers_are_sent_as_numbers():
    # boto3 returns DynamoDB numbers as Decimal; clients expect JSON numbers,
    # as POST /query already returns for judgeScore
    from utils import success
    body = json.loads(success({"judgeScore": Decimal("4"), "similarity": Decimal("0.92"),
                               "nested": [{"threshold": Decimal("6")}]})["body"])
    assert body == {"judgeScore": 4, "similarity": 0.92, "nested": [{"threshold": 6}]}


def test_other_values_are_still_sent_as_text():
    from utils import success
    when = datetime(2026, 11, 4, 13, 0, tzinfo=UTC)
    assert json.loads(success({"at": when})["body"]) == {"at": str(when)}
