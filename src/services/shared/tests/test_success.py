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


# ── json_body ─────────────────────────────────────────────────────────────────

import pytest  # noqa: E402


@pytest.mark.parametrize(("raw", "expected"), [
    ('{"query": "Hi"}', {"query": "Hi"}),
    (None, {}),
    ("", {}),
])
def test_json_body_reads_an_object(raw, expected):
    from utils import json_body
    body, refused = json_body({"body": raw})
    assert (body, refused) == (expected, None)


@pytest.mark.parametrize(("raw", "reason"), [
    ('{"query": ', "isn't valid JSON"),
    ("not json", "isn't valid JSON"),
    ("[1, 2]", "must be a JSON object"),
    ('"hello"', "must be a JSON object"),
    ("42", "must be a JSON object"),
    ("null", "must be a JSON object"),
])
def test_json_body_refuses_anything_but_an_object_with_400(raw, reason):
    import json

    from utils import json_body
    body, refused = json_body({"body": raw})
    assert body == {}
    assert refused["statusCode"] == 400
    assert reason in json.loads(refused["body"])["error"]


def test_json_body_can_read_decimals():
    from decimal import Decimal

    from utils import json_body
    body, _ = json_body({"body": '{"similarityThreshold": 0.95}'}, parse_float=Decimal)
    assert body["similarityThreshold"] == Decimal("0.95")
