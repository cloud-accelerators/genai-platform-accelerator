"""Unit tests for the example airline tools."""

import os
from unittest.mock import MagicMock

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "eu-west-1")
TABLE = "accelerator-example-airline-bookings"


def _ctx(tool="flight-status___get_flight_status"):
    ctx = MagicMock()
    ctx.client_context.custom = {"bedrockAgentCoreToolName": tool}
    return ctx


@pytest.fixture
def bookings_table(monkeypatch):
    monkeypatch.setenv("BOOKINGS_TABLE", TABLE)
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


def test_lists_the_flights_with_their_fares():
    import handler
    result = handler.handler({}, _ctx("flight-status___list_flights"))
    flights = {f["flightNumber"]: f for f in result["flights"]}
    assert set(flights) == set(handler.FLIGHTS)
    assert flights["EX404"]["fares"] == {"Standard": "£73", "Flex": "£139"}
    assert flights["EX303"]["status"] == "Cancelled"
    assert "nothing is charged" in result["note"]


def test_an_unknown_tool_is_refused():
    import handler
    assert "Unknown tool" in handler.handler({}, _ctx("flight-status___book_a_flight"))["error"]


# ── my-bookings: for the signed-in user alone (ADR-025) ───────────────────────

def test_lists_the_users_own_two_bookings(bookings_table):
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


def test_ignores_a_user_named_in_the_arguments(bookings_table):
    import handler
    result = _as("user-sam", "get_my_bookings", userId="user-alex", customerId="user-alex")
    assert result["bookings"][0]["bookingReference"] == handler.booking_reference("user-sam", "EX101")


def test_gets_one_of_the_users_bookings(bookings_table):
    import handler
    reference = handler.booking_reference("user-sam", "EX202")
    assert _as("user-sam", "get_booking", bookingReference=reference.lower())["flightNumber"] == "EX202"


def test_another_users_booking_is_answered_as_if_it_didnt_exist(bookings_table):
    # Nothing says the reference exists, let alone whose it is
    import handler
    alexs = handler.booking_reference("user-alex", "EX101")
    result = _as("user-sam", "get_booking", bookingReference=alexs)
    unknown = _as("user-sam", "get_booking", bookingReference="EX000000")
    assert result["error"].replace(alexs, "X") == unknown["error"].replace("EX000000", "X")
    assert handler.booking_reference("user-sam", "EX101") in result["error"]


def test_a_seat_change_is_kept_and_shown_with_the_bookings(bookings_table):
    import handler
    reference = handler.booking_reference("user-sam", "EX101")
    result = _as("user-sam", "change_seat", bookingReference=reference, seat="14c")
    assert (result["status"], result["seat"]) == ("Seat changed", "14C")
    assert result["previousSeat"] == handler.booked_seat("user-sam", "EX101")
    assert _as("user-sam", "get_my_bookings")["bookings"][0]["seat"] == "14C"
    # Another user's bookings are untouched
    assert _as("user-alex", "get_my_bookings")["bookings"][0]["seat"] == handler.booked_seat("user-alex", "EX101")
    item = bookings_table.get_item(Key={"callerId": "user-sam", "bookingReference": reference})["Item"]
    assert item["ttl"] > item["changedAt"]


def test_cant_change_a_seat_on_another_users_booking(bookings_table):
    import handler
    alexs = handler.booking_reference("user-alex", "EX101")
    assert "You have no booking" in _as("user-sam", "change_seat", bookingReference=alexs, seat="1A")["error"]
    assert bookings_table.scan()["Items"] == []


@pytest.mark.parametrize("seat", ["", "0A", "40A", "12G", "A12", "12"])
def test_refuses_a_seat_the_aircraft_doesnt_have(bookings_table, seat):
    import handler
    reference = handler.booking_reference("user-sam", "EX101")
    assert "isn't a seat" in _as("user-sam", "change_seat", bookingReference=reference, seat=seat)["error"]


@pytest.mark.parametrize("tool", ["get_my_bookings", "get_booking", "change_seat", "book_flight", "cancel_booking"])
def test_refuses_without_a_caller_assertion(bookings_table, tool):
    result = _as(None, tool, userId="user-sam", bookingReference="EX123456", seat="1A", flightNumber="EX404")
    assert "can't tell who you are" in result["error"]
    assert bookings_table.scan()["Items"] == []


# ── booking and cancelling ────────────────────────────────────────────────────

def test_books_a_flight_and_lists_it_with_the_starting_bookings(bookings_table):
    result = _as("user-sam", "book_flight", flightNumber="ex 404", fare="flex", seat="7c")
    assert (result["status"], result["flightNumber"], result["seat"]) == ("Booked", "EX404", "7C")
    assert (result["fare"], result["farePrice"], result["gate"]) == ("Flex", "£139", "A7")
    assert result["bookingReference"].startswith("EX") and "nothing is charged" in result["note"]
    bookings = _as("user-sam", "get_my_bookings")["bookings"]
    assert [b["flightNumber"] for b in bookings] == ["EX101", "EX202", "EX404"]
    assert _as("user-sam", "get_booking", bookingReference=result["bookingReference"])["seat"] == "7C"
    # Only Sam's
    assert len(_as("user-alex", "get_my_bookings")["bookings"]) == 2
    item = bookings_table.get_item(Key={"callerId": "user-sam", "bookingReference": result["bookingReference"]})
    assert item["Item"]["ttl"] > item["Item"]["bookedAt"]


def test_a_booking_gets_a_seat_and_the_standard_fare_unless_given(bookings_table):
    import handler
    result = _as("user-sam", "book_flight", flightNumber="EX313")
    assert (result["fare"], result["farePrice"]) == ("Standard", "£67")
    assert result["seat"] == handler.booked_seat("user-sam", "EX313")


def test_cant_book_a_cancelled_flight(bookings_table):
    assert "is cancelled" in _as("user-sam", "book_flight", flightNumber="EX303")["error"]
    assert bookings_table.scan()["Items"] == []


@pytest.mark.parametrize("arguments, problem", [
    ({"flightNumber": "EX999"}, "No flight EX999"),
    ({"flightNumber": ""}, "No flight (none given)"),
    ({"flightNumber": "EX404", "fare": "First"}, "isn't a fare"),
    ({"flightNumber": "EX404", "seat": "40A"}, "isn't a seat"),
])
def test_refuses_a_booking_it_cant_make(bookings_table, arguments, problem):
    assert problem in _as("user-sam", "book_flight", **arguments)["error"]
    assert bookings_table.scan()["Items"] == []


def test_cant_book_a_flight_twice(bookings_table):
    import handler
    first = _as("user-sam", "book_flight", flightNumber="EX404")
    assert first["bookingReference"] in _as("user-sam", "book_flight", flightNumber="EX404")["error"]
    # A starting booking counts too
    starting = handler.booking_reference("user-sam", "EX101")
    assert starting in _as("user-sam", "book_flight", flightNumber="EX101")["error"]
    # Another user can book the same flight
    assert _as("user-alex", "book_flight", flightNumber="EX404")["status"] == "Booked"


def test_holds_at_most_four_bookings(bookings_table):
    for flight in ("EX313", "EX404"):
        assert _as("user-sam", "book_flight", flightNumber=flight)["status"] == "Booked"
    assert "the most you can hold" in _as("user-sam", "book_flight", flightNumber="EX505")["error"]
    reference = _as("user-sam", "get_my_bookings")["bookings"][0]["bookingReference"]
    _as("user-sam", "cancel_booking", bookingReference=reference)
    # Cancelling one makes room for another
    assert _as("user-sam", "book_flight", flightNumber="EX505")["status"] == "Booked"


def test_cancels_a_booking_the_user_made(bookings_table):
    reference = _as("user-sam", "book_flight", flightNumber="EX505")["bookingReference"]
    result = _as("user-sam", "cancel_booking", bookingReference=reference)
    assert result["status"] == "Booking cancelled" and "nothing is charged" in result["note"]
    assert [b["flightNumber"] for b in _as("user-sam", "get_my_bookings")["bookings"]] == ["EX101", "EX202"]
    assert "is cancelled" in _as("user-sam", "get_booking", bookingReference=reference)["error"]
    assert "is cancelled" in _as("user-sam", "change_seat", bookingReference=reference, seat="3A")["error"]
    assert "is cancelled" in _as("user-sam", "cancel_booking", bookingReference=reference)["error"]
    # The flight can be booked again
    assert _as("user-sam", "book_flight", flightNumber="EX505")["status"] == "Booked"


def test_cancels_a_starting_booking_keeping_a_seat_change(bookings_table):
    import handler
    reference = handler.booking_reference("user-sam", "EX202")
    _as("user-sam", "change_seat", bookingReference=reference, seat="5B")
    _as("user-sam", "cancel_booking", bookingReference=reference)
    assert [b["flightNumber"] for b in _as("user-sam", "get_my_bookings")["bookings"]] == ["EX101"]
    item = bookings_table.get_item(Key={"callerId": "user-sam", "bookingReference": reference})["Item"]
    assert (item["seat"], item["bookingStatus"]) == ("5B", "Cancelled")


def test_a_seat_change_on_a_booking_the_user_made_keeps_the_booking(bookings_table):
    reference = _as("user-sam", "book_flight", flightNumber="EX404", fare="Flex")["bookingReference"]
    assert _as("user-sam", "change_seat", bookingReference=reference, seat="12A")["seat"] == "12A"
    booking = _as("user-sam", "get_booking", bookingReference=reference)
    assert (booking["flightNumber"], booking["fare"], booking["seat"]) == ("EX404", "Flex", "12A")


def test_cant_cancel_another_users_booking(bookings_table):
    import handler
    alexs = _as("user-alex", "book_flight", flightNumber="EX404")["bookingReference"]
    for theirs in (alexs, handler.booking_reference("user-alex", "EX101")):
        assert "You have no booking" in _as("user-sam", "cancel_booking", bookingReference=theirs)["error"]
    assert len(_as("user-alex", "get_my_bookings")["bookings"]) == 3
