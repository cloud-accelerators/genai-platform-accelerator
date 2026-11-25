"""Unit tests for the example Gateway tool."""

from unittest.mock import MagicMock


def _ctx(tool="office-hours___get_office_hours"):
    ctx = MagicMock()
    ctx.client_context.custom = {"bedrockAgentCoreToolName": tool}
    return ctx


def test_returns_the_hr_helpdesk_hours_by_default():
    import handler
    assert handler.handler({}, _ctx()) == {
        "office": "hr-helpdesk", "hours": "Monday to Thursday, 07:45 to 16:15. Closed on Fridays."}


def test_returns_the_office_asked_for():
    import handler
    assert handler.handler({"office": "IT-Service-Desk"}, _ctx())["hours"] == "Every day, 06:10 to 22:50."


def test_an_unknown_office_names_the_known_ones():
    import handler
    result = handler.handler({"office": "canteen"}, _ctx())
    assert "hr-helpdesk" in result["error"] and "it-service-desk" in result["error"]


def test_tool_name_drops_the_target_prefix():
    import handler
    assert handler._tool_name(_ctx()) == "get_office_hours"



# ── get_my_staff_number: for the signed-in user alone (ADR-025) ───────────────

def _staff_ctx(user_id=None, use_case="system-test-staff"):
    """The context the staff-records target gets, with a platform-signed assertion for user_id."""
    import utils
    ctx = _ctx("staff-records___get_my_staff_number")
    headers = {}
    if user_id:
        assertion = utils.sign_caller_assertion(
            {"userId": user_id, "useCaseId": use_case, "requestId": "req-1", "useCaseConfig": {}}, 300)
        headers["baggage"] = utils.caller_baggage(assertion)
    ctx.client_context.custom["bedrockAgentCorePropagatedHeaders"] = headers
    return ctx


def test_gives_the_signed_in_user_their_own_number():
    import handler
    assert handler.handler({}, _staff_ctx("user-sam")) == {"staffNumber": handler.staff_number("user-sam")}


def test_each_user_gets_a_different_number():
    import handler
    assert handler.staff_number("user-sam") != handler.staff_number("user-alex")
    assert handler.staff_number("user-sam").startswith("S-") and len(handler.staff_number("user-sam")) == 8


def test_ignores_a_user_named_in_the_arguments():
    # The model might pass on "I'm Alex": the tool still answers for the signed-in user
    import handler
    result = handler.handler({"userId": "user-alex", "name": "Alex"}, _staff_ctx("user-sam"))
    assert result == {"staffNumber": handler.staff_number("user-sam")}


def test_refuses_without_a_caller_assertion():
    import handler
    result = handler.handler({"userId": "user-sam"}, _staff_ctx(None))
    assert "staffNumber" not in result and "can't tell who you are" in result["error"]


def test_office_hours_need_no_assertion():
    import handler
    assert handler.handler({}, _ctx())["office"] == "hr-helpdesk"
