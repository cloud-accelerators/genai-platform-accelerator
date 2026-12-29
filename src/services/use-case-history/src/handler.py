"""
Use Case History Lambda — keeps every change to a use case's settings, and lists them for administrators.

GET /registry/{useCaseId}/changes   a use case's changes, newest first, a page at a time

Only administrators (adminGroups) may use the route (ADR-023).

The registry table's stream invokes this Lambda with each change to a use case,
whatever made it: the registry API, the CDK use case constructs, which write to
the table themselves, or an edit in the DynamoDB console. Each change is
written to the history table with the use case's settings before and after, when
it was made and, for a change made through the API, who made it. DynamoDB
doesn't say who made any other change, so those are recorded as made outside the
API (ADR-030).

A write that changes none of the settings isn't recorded. Deletion records, kept
in the registry table beside the use cases, aren't use cases and are skipped.

A change is recorded under a key made from the stream's own time and sequence
number, so recording one twice, as a retry does, leaves one record. One that
keeps failing goes to the dead-letter queue as a pointer to its place in the
stream, which keeps it for 24 hours: the records read from there can be sent to
this Lambda again as {"Records": [...]} (docs/runbooks/alarm-triage.md).

History is kept for good, after the use case is deleted too.
"""

import base64
import binascii
import os
import sys
from datetime import UTC, datetime
from typing import Any

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeDeserializer
from utils import (
    ADMIN,
    DELETION_PREFIX,
    caller_id,
    error,
    from_dynamodb,
    get_dynamodb_resource,
    internal_error,
    logger,
    metrics,
    require_role,
    success,
    tracer,
)

# Each entry holds the settings twice, system prompts included
PAGE_SIZE = 20
# Who and when, and the mark of a deletion in progress: not settings
_NOT_SETTINGS = {"createdAt", "createdBy", "createdByName", "updatedAt", "updatedBy", "updatedByName", "deletionId"}
API, OUTSIDE_API = "api", "outside-api"

_deserializer = TypeDeserializer()


def _history():
    return get_dynamodb_resource().Table(os.environ["USE_CASE_HISTORY_TABLE"])


def _registry():
    return get_dynamodb_resource().Table(os.environ["USE_CASE_REGISTRY_TABLE"])


# ── Recording changes ────────────────────────────────────────────────────────

def _image(record: dict, name: str) -> dict[str, Any]:
    """The use case before (OldImage) or after (NewImage) the change; empty when it didn't exist."""
    return {k: _deserializer.deserialize(v) for k, v in record["dynamodb"].get(name, {}).items()}


def _written_at(record: dict) -> str:
    """When the stream says the change was written, in whole UTC seconds.

    Lambda gives seconds since 1970; the AWS CLI, whose output a replay sends, gives a date and time.
    """
    value = record["dynamodb"]["ApproximateCreationDateTime"]
    when = datetime.fromisoformat(value) if isinstance(value, str) else datetime.fromtimestamp(value, UTC)
    return when.astimezone(UTC).replace(microsecond=0).isoformat()


def _settings(use_case: dict) -> dict:
    return {k: v for k, v in use_case.items() if k not in _NOT_SETTINGS}


def _kind(before: dict, after: dict) -> str:
    if not before:
        return "registered"
    if not after:
        return "deleted"
    was_active, is_active = before.get("active", True), after.get("active", True)
    if was_active and not is_active:
        return "deregistered"
    if is_active and not was_active:
        return "reregistered"
    return "changed"


def _who(before: dict, after: dict) -> dict:
    """Who made the change, when the API recorded it, and whether it was made through the API.

    The API sets updatedAt on every change. A write that leaves it as it was,
    or without one, came from somewhere else.
    """
    if after:
        if after.get("updatedAt") and after["updatedAt"] != before.get("updatedAt"):
            return {"changedVia": API, "changedAt": after["updatedAt"], "changedBy": after.get("updatedBy"),
                    "changedByName": after.get("updatedByName")}
        return {"changedVia": OUTSIDE_API}
    # Deleted for good through the API: its deletion record says who asked for it
    deletion_id = before.get("deletionId")
    deletion = _registry().get_item(Key={"useCaseId": deletion_id}).get("Item") if deletion_id else None
    if deletion:
        return {"changedVia": API, "changedBy": deletion.get("requestedBy"),
                "changedByName": deletion.get("requestedByName"), "deletionId": deletion_id}
    return {"changedVia": OUTSIDE_API}


@tracer.capture_method
def record_change(record: dict) -> None:
    """Write one stream record to the history, if it changed a use case's settings."""
    use_case_id = record["dynamodb"]["Keys"]["useCaseId"]["S"]
    if use_case_id.startswith(DELETION_PREFIX):
        return
    before, after = _image(record, "OldImage"), _image(record, "NewImage")
    settings_before, settings_after = _settings(before), _settings(after)
    changed = sorted(k for k in settings_before.keys() | settings_after.keys()
                     if settings_before.get(k) != settings_after.get(k))
    if not changed:
        return
    written = _written_at(record)
    entry = {
        "useCaseId": use_case_id,
        # Sequence numbers rise for a use case but vary in length, so they're padded to sort as text
        "changeId": f"{written}#{record['dynamodb']['SequenceNumber'].zfill(40)}",
        "changedAt": written,
        "kind": _kind(before, after),
        "changedFields": changed,
        **{k: v for k, v in _who(before, after).items() if v is not None},
        **({"before": settings_before} if before else {}),
        **({"after": settings_after} if after else {}),
    }
    _history().put_item(Item=entry)
    logger.info("use_case_change_recorded", extra=dict(use_case_id=use_case_id, kind=entry["kind"], fields=changed,
                                                       changed_via=entry["changedVia"]))
    metrics.add_metric("UseCaseChangeRecorded", MetricUnit.Count, 1)


def record_changes(records: list[dict]) -> dict:
    """Record a batch in order, stopping at one that fails so Lambda retries from there."""
    for record in records:
        try:
            record_change(record)
        except Exception:
            sequence_number = record["dynamodb"]["SequenceNumber"]
            logger.exception("use_case_change_not_recorded", extra=dict(sequence_number=sequence_number))
            return {"batchItemFailures": [{"itemIdentifier": sequence_number}]}
    return {"batchItemFailures": []}


# ── Listing them ─────────────────────────────────────────────────────────────

def _start_after(event: dict) -> tuple[str | None, dict | None]:
    """The change the nextToken parameter carries on from, or a 400 response if it isn't one of ours."""
    raw = (event.get("queryStringParameters") or {}).get("nextToken")
    if not raw:
        return None, None
    try:
        change_id = base64.urlsafe_b64decode(raw.encode()).decode()
    except (binascii.Error, ValueError):
        change_id = ""
    if "#" not in change_id:
        return None, error("nextToken isn't valid: pass the value a previous page returned", 400)
    return change_id, None


@tracer.capture_method
def list_changes(use_case_id: str, start_after: str | None) -> dict:
    kwargs: dict[str, Any] = {"KeyConditionExpression": Key("useCaseId").eq(use_case_id),
                              "ScanIndexForward": False, "Limit": PAGE_SIZE}
    if start_after:
        kwargs["ExclusiveStartKey"] = {"useCaseId": use_case_id, "changeId": start_after}
    page = _history().query(**kwargs)
    items = page.get("Items", [])
    # Registered before history was kept, and not changed since: it has none yet
    if not items and not start_after and not _registry().get_item(Key={"useCaseId": use_case_id}).get("Item"):
        return error("Use case not found", 404)
    last = page.get("LastEvaluatedKey")
    return success({
        "changes": [from_dynamodb({k: v for k, v in i.items() if k != "useCaseId"}) for i in items],
        "nextToken": base64.urlsafe_b64encode(last["changeId"].encode()).decode() if last else None,
    })


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    if "Records" in event:
        return record_changes(event["Records"])

    use_case_id = (event.get("pathParameters") or {}).get("useCaseId", "")
    logger.append_keys(use_case_id=use_case_id, caller=caller_id(event))
    refused = require_role(event, ADMIN)
    if refused:
        return refused
    try:
        # A deletion record's key isn't a use case ID
        if not use_case_id or use_case_id.startswith(DELETION_PREFIX):
            return error("Use case not found", 404)
        start_after, refused = _start_after(event)
        return refused or list_changes(use_case_id, start_after)
    except Exception:
        logger.exception("use_case_history_error")
        return internal_error(event)
