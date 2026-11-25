"""Unit tests for the example airline tools."""

import os
from unittest.mock import MagicMock

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "eu-west-1")
TABLE = "accelerator-example-airline-seat-changes"


def _ctx(tool="flight-status___get_flight_status"):
    ctx = MagicMock()
    ctx.client_context.custom = {"bedrockAgentCoreToolName": tool}
    return ctx


@pytest.fixture
def seat_changes(monkeypatch):
    monkeypatch.setenv("SEAT_CHANGES_TABLE", TABLE)
    with mock_aws():
        table = boto3.resource("dynamodb", region_name="eu-west-1").create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "callerId", "KeyType": "HASH"},
                       {"AttributeName": "bookingReference", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "callerId", "AttributeType": "S"},
                                  {"AttributeName": "bookingReference", "AttributeType": "S"}])
        import handler
        monkeypatch.setattr(handler, "_table", None)
        yield table


def _as(user_id, tool, **arguments):
    """Call a my-bookings tool as the Gateway would, with a platform-signed assertion for user_id."""
    import handler
    import utils
    ctx = _ctx(f"my-bookings___{tool}")
    headers = {}
    if user_id:
        assertion = utils.sign_caller_assertion(
            {"userId": user_id, "useCaseId": "airline-assistant", "requestId": "req-1", "useCaseConfig": {}}, 300)
        headers["baggage"] = utils.caller_baggage(assertion)
    ctx.client_context.custom["bedrockAgentCorePropagatedHeaders"] = headers
    return handler.handler(arguments, ctx)


# ── flight-status: the same for everyone ──────────────────────────────────────

def test_gives_a_flights_status():
    import handler
    result = handler.handler({"flightNumber": "EX101"}, _ctx())
    assert (result["status"], result["expected"], result["gate"]) == ("Delayed", "09:15", "B32")


def test_reads_the_flight_number_however_its_written():
    import handler
    assert handler.handler({"flightNumber": "ex 303"}, _ctx())["status"] == "Cancelled"


def test_an_unknown_flight_names_the_known_ones():
    import handler
    result = handler.handler({"flightNumber": "EX999"}, _ctx())
    assert "EX101" in result["error"] and "EX999" in result["error"]


def test_an_unknown_tool_is_refused():
    import handler
    assert "Unknown tool" in handler.handler({}, _ctx("flight-status___book_a_flight"))["error"]


# ── my-bookings: for the signed-in user alone (ADR-025) ───────────────────────

def test_lists_the_users_own_two_bookings(seat_changes):
    import handler
    bookings = _as("user-sam", "get_my_bookings")["bookings"]
    assert [b["flightNumber"] for b in bookings] == ["EX101", "EX202"]
    assert [b["bookingReference"] for b in bookings] == [
        handler.booking_reference("user-sam", "EX101"), handler.booking_reference("user-sam", "EX202")]
    assert bookings[0]["seat"] == handler.booked_seat("user-sam", "EX101")
    assert bookings[0]["gate"] == "B32"   # with the flight's status


def test_each_user_has_their_own_references():
    import handler
    assert handler.booking_reference("user-sam", "EX101") != handler.booking_reference("user-alex", "EX101")
    assert handler.booking_reference("user-sam", "EX101").startswith("EX")


def test_ignores_a_user_named_in_the_arguments(seat_changes):
    import handler
    result = _as("user-sam", "get_my_bookings", userId="user-alex", customerId="user-alex")
    assert result["bookings"][0]["bookingReference"] == handler.booking_reference("user-sam", "EX101")


def test_gets_one_of_the_users_bookings(seat_changes):
    import handler
    reference = handler.booking_reference("user-sam", "EX202")
    assert _as("user-sam", "get_booking", bookingReference=reference.lower())["flightNumber"] == "EX202"


def test_another_users_booking_is_answered_as_if_it_didnt_exist(seat_changes):
    # Nothing says the reference exists, let alone whose it is
    import handler
    alexs = handler.booking_reference("user-alex", "EX101")
    result = _as("user-sam", "get_booking", bookingReference=alexs)
    unknown = _as("user-sam", "get_booking", bookingReference="EX000000")
    assert result["error"].replace(alexs, "X") == unknown["error"].replace("EX000000", "X")
    assert handler.booking_reference("user-sam", "EX101") in result["error"]


def test_a_seat_change_is_kept_and_shown_with_the_bookings(seat_changes):
    import handler
    reference = handler.booking_reference("user-sam", "EX101")
    result = _as("user-sam", "change_seat", bookingReference=reference, seat="14c")
    assert (result["status"], result["seat"]) == ("Seat changed", "14C")
    assert result["previousSeat"] == handler.booked_seat("user-sam", "EX101")
    assert _as("user-sam", "get_my_bookings")["bookings"][0]["seat"] == "14C"
    # Another user's bookings are untouched
    assert _as("user-alex", "get_my_bookings")["bookings"][0]["seat"] == handler.booked_seat("user-alex", "EX101")
    item = seat_changes.get_item(Key={"callerId": "user-sam", "bookingReference": reference})["Item"]
    assert item["ttl"] > item["changedAt"]


def test_cant_change_a_seat_on_another_users_booking(seat_changes):
    import handler
    alexs = handler.booking_reference("user-alex", "EX101")
    assert "You have no booking" in _as("user-sam", "change_seat", bookingReference=alexs, seat="1A")["error"]
    assert seat_changes.scan()["Items"] == []


@pytest.mark.parametrize("seat", ["", "0A", "40A", "12G", "A12", "12"])
def test_refuses_a_seat_the_aircraft_doesnt_have(seat_changes, seat):
    import handler
    reference = handler.booking_reference("user-sam", "EX101")
    assert "isn't a seat" in _as("user-sam", "change_seat", bookingReference=reference, seat=seat)["error"]


@pytest.mark.parametrize("tool", ["get_my_bookings", "get_booking", "change_seat"])
def test_refuses_without_a_caller_assertion(seat_changes, tool):
    result = _as(None, tool, userId="user-sam", bookingReference="EX123456", seat="1A")
    assert "can't tell who you are" in result["error"]
