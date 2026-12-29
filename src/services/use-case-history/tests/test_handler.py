"""Unit tests for the use case history Lambda — recording changes from the registry's stream, and listing them."""

import json
import os
from decimal import Decimal
from unittest.mock import MagicMock

import boto3
import pytest
from boto3.dynamodb.types import TypeSerializer
from moto import mock_aws

HISTORY, REGISTRY = "accelerator-use-case-history", "accelerator-use-case-registry"

os.environ.update({
    "USE_CASE_HISTORY_TABLE":       HISTORY,
    "USE_CASE_REGISTRY_TABLE":      REGISTRY,
    "ADMIN_GROUPS":                 json.dumps(["admins"]),
    "REVIEWER_GROUPS":              json.dumps(["reviewers"]),
    "USER_GROUPS":                  json.dumps([]),
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "AWS_DEFAULT_REGION":           "eu-west-1",
    "AWS_REGION":                   "eu-west-1",
})

WRITTEN = 1798538400            # 2026-12-29T10:00:00Z
WRITTEN_ISO = "2026-12-29T10:00:00+00:00"
CREATED = {"createdAt": "2026-12-01T09:00:00+00:00", "createdBy": "admin-1", "createdByName": "ann@example.com",
           "updatedAt": "2026-12-01T09:00:00+00:00", "updatedBy": "admin-1", "updatedByName": "ann@example.com"}
UPDATED = {**CREATED, "updatedAt": "2026-12-29T09:59:59.500000+00:00", "updatedBy": "admin-2",
           "updatedByName": "bob@example.com"}
HR = {"useCaseId": "hr", "runtime": "simple-rag", "systemPrompt": "Old", "ragTopK": Decimal(5), "active": True}


def _ctx():
    ctx = MagicMock()
    ctx.function_name = HISTORY
    return ctx


def _record(before=None, after=None, sequence="100", written=WRITTEN):
    def image(item):
        return {k: TypeSerializer().serialize(v) for k, v in item.items()}
    key = (after or before)["useCaseId"]
    return {"eventName": "MODIFY", "dynamodb": {
        "Keys": {"useCaseId": {"S": key}}, "SequenceNumber": sequence, "ApproximateCreationDateTime": written,
        **({"OldImage": image(before)} if before else {}), **({"NewImage": image(after)} if after else {})}}


def _get(use_case="hr", groups="admins", token=None):
    claims = {"sub": "admin-1", "email": "ann@example.com", **({"cognito:groups": groups} if groups else {})}
    return {"httpMethod": "GET", "resource": "/registry/{useCaseId}/changes",
            "pathParameters": {"useCaseId": use_case},
            "queryStringParameters": {"nextToken": token} if token else None,
            "requestContext": {"authorizer": {"claims": claims}}}


@pytest.fixture
def tables():
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="eu-west-1")
        registry = ddb.create_table(
            TableName=REGISTRY, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "useCaseId", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "useCaseId", "AttributeType": "S"}])
        history = ddb.create_table(
            TableName=HISTORY, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "useCaseId", "KeyType": "HASH"}, {"AttributeName": "changeId", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "useCaseId", "AttributeType": "S"},
                                  {"AttributeName": "changeId", "AttributeType": "S"}])
        yield {"registry": registry, "history": history}


def _send(*records):
    import handler
    return handler.handler({"Records": list(records)}, _ctx())


def _list(**kwargs):
    import handler
    response = handler.handler(_get(**kwargs), _ctx())
    return response["statusCode"], json.loads(response["body"])


# ── Recording ────────────────────────────────────────────────────────────────

def test_a_change_keeps_who_when_and_the_settings_before_and_after(tables):
    assert _send(_record({**HR, **CREATED}, {**HR, **UPDATED, "systemPrompt": "New", "ragTopK": Decimal(8)})) \
        == {"batchItemFailures": []}
    status, body = _list()
    assert status == 200 and body["nextToken"] is None
    (change,) = body["changes"]
    assert change.pop("changeId").startswith(WRITTEN_ISO)
    settings = {**HR, "ragTopK": 5}
    assert change == {
        "kind": "changed", "changedVia": "api", "changedAt": UPDATED["updatedAt"], "changedBy": "admin-2",
        "changedByName": "bob@example.com", "changedFields": ["ragTopK", "systemPrompt"],
        "before": settings, "after": {**settings, "systemPrompt": "New", "ragTopK": 8},
    }


@pytest.mark.parametrize("before, after, kind", [
    (None, {**HR, **CREATED}, "registered"),
    ({**HR, **CREATED}, {**HR, **UPDATED, "active": False}, "deregistered"),
    ({**HR, **CREATED, "active": False}, {**HR, **UPDATED}, "reregistered"),
    ({**HR, **CREATED}, None, "deleted"),
])
def test_each_kind_of_change(tables, before, after, kind):
    _send(_record(before, after))
    (change,) = _list()[1]["changes"]
    assert change["kind"] == kind
    assert ("before" in change, "after" in change) == (before is not None, after is not None)


@pytest.mark.parametrize("before, after", [
    (None, HR),                                                             # a CDK construct's first deploy
    ({**HR, **CREATED}, {**HR, "systemPrompt": "From the stack"}),          # its update replaces the whole record
    ({**HR, **CREATED}, {**HR, **CREATED, "systemPrompt": "By hand"}),      # an edit in the DynamoDB console
    (HR, None),                                                             # its stack deleted
])
def test_a_change_made_outside_the_api_names_nobody(tables, before, after):
    _send(_record(before, after))
    (change,) = _list()[1]["changes"]
    assert change["changedVia"] == "outside-api" and change["changedAt"] == WRITTEN_ISO
    assert "changedBy" not in change and "changedByName" not in change


def test_a_deletion_for_good_names_who_asked_for_it(tables):
    key = "deletion#hr#2026-12-29T09:58:00+00:00"
    tables["registry"].put_item(Item={"useCaseId": key, "requestedBy": "admin-3", "requestedByName": "cat@example.com"})
    _send(_record({**HR, **UPDATED, "active": False, "deletionId": key}))
    (change,) = _list()[1]["changes"]
    assert (change["kind"], change["changedVia"], change["changedBy"], change["changedByName"], change["deletionId"]) \
        == ("deleted", "api", "admin-3", "cat@example.com", key)
    assert "deletionId" not in change["before"]


@pytest.mark.parametrize("before, after", [
    ({**HR, **CREATED}, {**HR, **UPDATED}),                                 # saved again with the same settings
    ({**HR, **CREATED}, {**HR, **CREATED, "deletionId": "deletion#hr#x"}),  # its deletion started
    (None, {"useCaseId": "deletion#hr#x", "status": "RUNNING"}),            # a deletion record, not a use case
])
def test_writes_that_change_no_settings_arent_recorded(tables, before, after):
    assert _send(_record(before, after)) == {"batchItemFailures": []}
    assert tables["history"].scan()["Count"] == 0


def test_recording_a_change_twice_keeps_one_even_from_the_clis_output(tables):
    before, after = {**HR, **CREATED}, {**HR, **UPDATED, "systemPrompt": "New"}
    _send(_record(before, after))
    _send(_record(before, after))
    # The AWS CLI prints the time as a date in the computer's own time zone
    _send(_record(before, after, written="2026-12-29T12:00:00+02:00"))
    assert tables["history"].scan()["Count"] == 1


def test_a_failure_stops_the_batch_there_so_the_rest_is_retried_in_order(tables, monkeypatch):
    import handler
    table = MagicMock()
    table.put_item.side_effect = [None, RuntimeError("throttled"), None]
    monkeypatch.setattr(handler, "_history", lambda: table)
    records = [_record(None, {**HR, "systemPrompt": s}, sequence=s) for s in ("1", "2", "3")]
    assert _send(*records) == {"batchItemFailures": [{"itemIdentifier": "2"}]}
    assert table.put_item.call_count == 2


# ── Listing ──────────────────────────────────────────────────────────────────

def test_changes_are_listed_newest_first_in_pages(tables, monkeypatch):
    import handler
    monkeypatch.setattr(handler, "PAGE_SIZE", 2)
    # Two in the same second, whose sequence numbers differ in length
    for sequence, written in (("9", WRITTEN), ("10", WRITTEN), ("11", WRITTEN + 60)):
        _send(_record(None, {**HR, "systemPrompt": sequence}, sequence=sequence, written=written))
    _, first = _list()
    assert [c["after"]["systemPrompt"] for c in first["changes"]] == ["11", "10"]
    status, second = _list(token=first["nextToken"])
    assert status == 200
    assert [c["after"]["systemPrompt"] for c in second["changes"]] == ["9"] and second["nextToken"] is None


def test_a_use_case_with_no_changes_yet_has_an_empty_history(tables):
    tables["registry"].put_item(Item=HR)
    assert _list() == (200, {"changes": [], "nextToken": None})


@pytest.mark.parametrize("use_case", ["nobody", "deletion#hr#x"])
def test_an_unknown_use_case_is_404(tables, use_case):
    assert _list(use_case=use_case)[0] == 404


@pytest.mark.parametrize("token", ["not base64!", "bm9wZQ=="])
def test_a_token_that_isnt_ours_is_400(tables, token):
    status, body = _list(token=token)
    assert status == 400 and "nextToken" in body["error"]


@pytest.mark.parametrize("groups", [None, "reviewers"])
def test_only_administrators_see_changes(tables, groups):
    _send(_record(None, HR))
    assert _list(groups=groups)[0] == 403


def test_a_failure_to_read_the_history_is_500(tables, monkeypatch):
    import handler
    monkeypatch.setattr(handler, "_history", MagicMock(side_effect=RuntimeError("no table")))
    status, body = _list()
    assert status == 500 and "no table" not in json.dumps(body)
