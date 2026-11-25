"""Unit tests for the example airline tools."""

from unittest.mock import MagicMock


def _ctx(tool="flight-status___get_flight_status"):
    ctx = MagicMock()
    ctx.client_context.custom = {"bedrockAgentCoreToolName": tool}
    return ctx


def test_gives_a_flights_status():
    import handler
    assert handler.handler({"flightNumber": "EX101"}, _ctx()) == {
        "flightNumber": "EX101", "from": "London Heathrow", "to": "Lisbon", "scheduled": "07:40",
        "status": "Delayed", "expected": "09:15", "gate": "B32"}


def test_reads_the_flight_number_however_its_written():
    import handler
    assert handler.handler({"flightNumber": "ex 303"}, _ctx())["status"] == "Cancelled"


def test_an_unknown_flight_names_the_known_ones():
    import handler
    result = handler.handler({"flightNumber": "EX999"}, _ctx())
    assert "EX101" in result["error"] and "EX999" in result["error"]


def test_no_flight_number_says_so():
    import handler
    assert "(none given)" in handler.handler({}, _ctx())["error"]


def test_an_unknown_tool_is_refused():
    import handler
    assert "Unknown tool" in handler.handler({}, _ctx("flight-status___book_a_flight"))["error"]
