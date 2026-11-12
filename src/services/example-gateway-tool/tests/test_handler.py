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
