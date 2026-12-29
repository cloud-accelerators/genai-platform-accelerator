"""Every change to a use case is kept, whether it's made through the API or straight in the registry table.

Changes only the description of system-test-staff, and asks no questions. The
history is written from the table's stream, so each change shows a few seconds
after it's made.
"""

import time
import uuid

USE_CASE = "system-test-staff"
WAIT_SECONDS = 90


def _wait_for_change_to(api, description: str) -> dict:
    """The recorded change that gave the use case this description."""
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        status, body = api.call("GET", f"/registry/{USE_CASE}/changes")
        assert status == 200, body
        for change in body["changes"]:
            if change.get("after", {}).get("description") == description:
                return change
        time.sleep(3)
    raise AssertionError(f"no change recorded within {WAIT_SECONDS} seconds")


def test_changes_are_kept_with_who_made_them_and_the_settings_before_and_after(
        deployment, api, test_use_cases, test_user_id):
    status, before = api.call("GET", f"/registry/{USE_CASE}")
    assert status == 200, before
    through_api, by_hand = f"History test {uuid.uuid4()}", f"History test {uuid.uuid4()}"
    try:
        status, body = api.call("PUT", f"/registry/{USE_CASE}", {"description": through_api})
        assert status == 200, body
        change = _wait_for_change_to(api, through_api)
        assert (change["kind"], change["changedVia"], change["changedFields"]) == ("changed", "api", ["description"])
        assert change["changedBy"] == test_user_id and change["changedAt"] == body["updatedAt"], change
        assert change["before"].get("description", "") == before.get("description", "")
        assert change["after"]["runtime"] == before["runtime"], "the whole settings are kept, not only what changed"

        # As a CDK use case construct, or an edit in the console, writes it
        deployment.session.resource("dynamodb").Table(deployment.names.table("use-case-registry")).update_item(
            Key={"useCaseId": USE_CASE}, UpdateExpression="SET description = :d",
            ConditionExpression="attribute_exists(useCaseId)", ExpressionAttributeValues={":d": by_hand})
        change = _wait_for_change_to(api, by_hand)
        assert change["changedVia"] == "outside-api" and "changedBy" not in change, change
        assert change["before"]["description"] == through_api
    finally:
        api.call("PUT", f"/registry/{USE_CASE}", {"description": before.get("description", "")})


def test_only_administrators_see_a_use_cases_changes(member_api, test_use_cases):
    assert member_api.call("GET", f"/registry/{USE_CASE}/changes")[0] == 403
