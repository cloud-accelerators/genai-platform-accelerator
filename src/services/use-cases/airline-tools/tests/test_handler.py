"""Unit tests for the example airline tools."""

import os
import re
from unittest.mock import MagicMock

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "eu-west-1")
TABLE = "accelerator-example-airline-bookings"
TRAVELLERS = "accelerator-example-airline-travellers"


def _ctx(tool="flight-status___get_flight_status"):
    ctx = MagicMock()
    ctx.client_context.custom = {"bedrockAgentCoreToolName": tool}
    return ctx


@pytest.fixture
def tables(monkeypatch):
    """Both tables: (bookings, travellers)."""
    monkeypatch.setenv("BOOKINGS_TABLE", TABLE)
    monkeypatch.setenv("TRAVELLERS_TABLE", TRAVELLERS)
    with mock_aws():
        dynamodb = boto3.resource("dynamodb", region_name="eu-west-1")
        made = [dynamodb.create_table(
            TableName=name, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "callerId", "KeyType": "HASH"},
                       {"AttributeName": sort_key, "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "callerId", "AttributeType": "S"},
                                  {"AttributeName": sort_key, "AttributeType": "S"}])
            for name, sort_key in ((TABLE, "bookingReference"), (TRAVELLERS, "travellerId"))]
        import handler
        monkeypatch.setattr(handler, "_tables", {})
        yield made


@pytest.fixture
def bookings_table(tables):
    return tables[0]


@pytest.fixture
def travellers_table(tables):
    return tables[1]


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


def _book(user_id, **arguments):
    """Quote a booking and confirm it, as an agent does once the user says yes: the quote's error if it has one."""
    quote = _as(user_id, "quote_booking", **arguments)
    return quote if "error" in quote else _as(user_id, "confirm_booking")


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
    assert flights["EX404"]["adultFares"] == {"Standard": "£73", "Flex": "£139"}
    assert flights["EX313"]["childFares"] == {"Standard": "£50", "Flex": "£92"}
    assert flights["EX313"]["infantFares"] == {"Standard": "£25", "Flex": "£25"}
    assert flights["EX303"]["status"] == "Cancelled"
    assert "nothing is charged" in result["note"]


def test_a_flights_status_gives_every_fare_a_booking_is_priced_at():
    # An assistant asked only for the flight's status, then asked the user to confirm without a price
    import handler
    for number in handler.FLIGHTS:
        result = handler.handler({"flightNumber": number}, _ctx())
        for group in (handler.ADULT, handler.CHILD, handler.INFANT):
            assert result[f"{group}Fares"] == {
                fare: f"£{handler._price(number, fare, group)}" for fare in handler.FARE_TYPES}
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


def test_a_reference_never_looks_like_a_national_insurance_number():
    # Two letters and six digits, such as EX138377, is a UK National Insurance
    # number to the guardrail, which then blocks the whole answer
    import handler
    references = [handler.booking_reference(f"user-{i}", flight) for i in range(2000) for flight in ("EX101", "EX202")]
    references += [handler._reference(handler.secrets.randbits(48)) for _ in range(2000)]
    for reference in references:
        assert re.fullmatch(r"EX[A-HJ-NP-Z][A-HJ-NP-Z2-9]{5}", reference), reference
        assert not re.search(r"[0-9]{6}", reference), reference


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


@pytest.mark.parametrize("tool", ["get_my_bookings", "get_booking", "change_seat", "quote_booking",
                                  "confirm_booking", "cancel_booking", "get_my_travellers", "add_traveller", "remove_traveller", "update_my_details",
                                  "delete_my_details"])
def test_refuses_without_a_caller_assertion(bookings_table, tool):
    result = _as(None, tool, userId="user-sam", bookingReference="EX123456", seat="1A", flightNumber="EX404",
                 firstName="Anna", lastName="Smith", dateOfBirth="1988-02-14", travellerId="TR0000")
    assert "can't tell who you are" in result["error"]
    assert bookings_table.scan()["Items"] == []


# ── booking and cancelling ────────────────────────────────────────────────────

def test_books_a_flight_and_lists_it_with_the_starting_bookings(bookings_table):
    result = _book("user-sam", flightNumber="ex 404", fare="flex", seat="7c")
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


def test_a_given_seat_is_never_in_an_extra_legroom_row():
    """The assistant asks before using one of those rows, so a seat it was given would stall a booking."""
    import handler
    rows = {int(handler.booked_seat(f"user-{i}", flight, traveller)[:-1])
            for i in range(2000) for flight in ("EX101", "EX313") for traveller in ("", "TR1A2B")}
    assert not rows & set(handler.EXTRA_LEGROOM_ROWS)
    assert rows == set(handler.GIVEN_ROWS)


def test_a_booking_gets_a_seat_and_the_standard_fare_unless_given(bookings_table):
    import handler
    result = _book("user-sam", flightNumber="EX313")
    assert (result["fare"], result["farePrice"]) == ("Standard", "£67")
    holder = handler.starting_travellers("user-sam")[0]["travellerId"]
    assert result["seat"] == handler.booked_seat("user-sam", "EX313", holder)


def test_cant_book_a_cancelled_flight(bookings_table):
    assert "is cancelled" in _book("user-sam", flightNumber="EX303")["error"]
    assert bookings_table.scan()["Items"] == []


@pytest.mark.parametrize("arguments, problem", [
    ({"flightNumber": "EX999"}, "No flight EX999"),
    ({"flightNumber": ""}, "No flight (none given)"),
    ({"flightNumber": "EX404", "fare": "First"}, "isn't a fare"),
    ({"flightNumber": "EX404", "seat": "40A"}, "isn't a seat"),
])
def test_refuses_a_booking_it_cant_make(bookings_table, arguments, problem):
    assert problem in _book("user-sam", **arguments)["error"]
    assert bookings_table.scan()["Items"] == []


def test_cant_book_a_flight_twice(bookings_table):
    import handler
    first = _book("user-sam", flightNumber="EX404")
    assert first["bookingReference"] in _book("user-sam", flightNumber="EX404")["error"]
    # A starting booking counts too
    starting = handler.booking_reference("user-sam", "EX101")
    assert starting in _book("user-sam", flightNumber="EX101")["error"]
    # Another user can book the same flight
    assert _book("user-alex", flightNumber="EX404")["status"] == "Booked"


def test_holds_at_most_four_bookings(bookings_table):
    for flight in ("EX313", "EX404"):
        assert _book("user-sam", flightNumber=flight)["status"] == "Booked"
    assert "the most you can hold" in _book("user-sam", flightNumber="EX505")["error"]
    reference = _as("user-sam", "get_my_bookings")["bookings"][0]["bookingReference"]
    _as("user-sam", "cancel_booking", bookingReference=reference)
    # Cancelling one makes room for another
    assert _book("user-sam", flightNumber="EX505")["status"] == "Booked"


def test_cancels_a_booking_the_user_made(bookings_table):
    reference = _book("user-sam", flightNumber="EX505")["bookingReference"]
    result = _as("user-sam", "cancel_booking", bookingReference=reference)
    assert result["status"] == "Booking cancelled" and "nothing is charged" in result["note"]
    assert [b["flightNumber"] for b in _as("user-sam", "get_my_bookings")["bookings"]] == ["EX101", "EX202"]
    assert "is cancelled" in _as("user-sam", "get_booking", bookingReference=reference)["error"]
    assert "is cancelled" in _as("user-sam", "change_seat", bookingReference=reference, seat="3A")["error"]
    assert "is cancelled" in _as("user-sam", "cancel_booking", bookingReference=reference)["error"]
    # The flight can be booked again
    assert _book("user-sam", flightNumber="EX505")["status"] == "Booked"


def test_cancels_a_starting_booking_keeping_a_seat_change(bookings_table):
    import handler
    reference = handler.booking_reference("user-sam", "EX202")
    _as("user-sam", "change_seat", bookingReference=reference, seat="5B")
    _as("user-sam", "cancel_booking", bookingReference=reference)
    assert [b["flightNumber"] for b in _as("user-sam", "get_my_bookings")["bookings"]] == ["EX101"]
    item = bookings_table.get_item(Key={"callerId": "user-sam", "bookingReference": reference})["Item"]
    assert (item["seat"], item["bookingStatus"]) == ("5B", "Cancelled")


def test_a_seat_change_on_a_booking_the_user_made_keeps_the_booking(bookings_table):
    reference = _book("user-sam", flightNumber="EX404", fare="Flex")["bookingReference"]
    assert _as("user-sam", "change_seat", bookingReference=reference, seat="12A")["seat"] == "12A"
    booking = _as("user-sam", "get_booking", bookingReference=reference)
    assert (booking["flightNumber"], booking["fare"], booking["seat"]) == ("EX404", "Flex", "12A")


def test_cant_cancel_another_users_booking(bookings_table):
    import handler
    alexs = _book("user-alex", flightNumber="EX404")["bookingReference"]
    for theirs in (alexs, handler.booking_reference("user-alex", "EX101")):
        assert "You have no booking" in _as("user-sam", "cancel_booking", bookingReference=theirs)["error"]
    assert len(_as("user-alex", "get_my_bookings")["bookings"]) == 3


# ── travellers and personal data ──────────────────────────────────────────────

def _ids(user_id):
    import handler
    return [t["travellerId"] for t in handler.starting_travellers(user_id)]


def test_each_user_starts_with_themselves_and_a_child(tables):
    travellers = _as("user-sam", "get_my_travellers")
    holder, child = travellers["travellers"]
    assert (holder["accountHolder"], holder["ageGroup"], child["ageGroup"]) == (True, "adult", "child")
    assert holder["name"].split()[-1] == child["name"].split()[-1]
    assert [holder["travellerId"], child["travellerId"]] == _ids("user-sam") != _ids("user-alex")
    assert "check-in" in travellers["note"]


def test_shows_no_date_of_birth_and_only_the_end_of_a_passport(tables):
    import handler
    for traveller in _as("user-sam", "get_my_travellers")["travellers"]:
        assert "dateOfBirth" not in traveller
        assert traveller["passportOnFile"] and len(traveller["passportEndsWith"]) == 3
    booking = _as("user-sam", "get_my_bookings")["bookings"][0]
    assert all("dateOfBirth" not in p for p in booking["passengers"])
    assert handler.starting_travellers("user-sam")[0]["dateOfBirth"] not in str(booking)


def test_adds_a_traveller_whose_passport_isnt_on_file(travellers_table):
    result = _as("user-sam", "add_traveller", firstName=" Anna ", lastName="O'Brien-Smith", dateOfBirth="1988-02-14")
    assert (result["status"], result["name"], result["ageGroup"]) == ("Traveller added", "Anna O'Brien-Smith", "adult")
    assert result["passportOnFile"] is False and "check-in" in result["note"]
    assert [t["name"] for t in _as("user-sam", "get_my_travellers")["travellers"]][-1] == "Anna O'Brien-Smith"
    assert len(_as("user-alex", "get_my_travellers")["travellers"]) == 2
    item = travellers_table.get_item(Key={"callerId": "user-sam", "travellerId": result["travellerId"]})["Item"]
    assert item["dateOfBirth"] == "1988-02-14" and item["ttl"] > item["addedAt"]
    # Nothing but a name and a date of birth is kept, whatever else is passed
    _as("user-sam", "add_traveller", firstName="Ben", lastName="Ray", dateOfBirth="1990-01-01",
        passportNumber="123456789", nationality="British")
    assert not any("passport" in key.lower() or "nationality" in key
                   for item in travellers_table.scan()["Items"] for key in item)


@pytest.mark.parametrize("arguments, problem", [
    ({"firstName": "{NAME}", "lastName": "Smith", "dateOfBirth": "1988-02-14"}, "isn't a name"),
    ({"firstName": "Anna", "lastName": "", "dateOfBirth": "1988-02-14"}, "isn't a name"),
    ({"firstName": "Anna2", "lastName": "Smith", "dateOfBirth": "1988-02-14"}, "isn't a name"),
    ({"firstName": "Anna", "lastName": "Smith", "dateOfBirth": "14/02/1988"}, "isn't a date of birth"),
    ({"firstName": "Anna", "lastName": "Smith", "dateOfBirth": "2999-01-01"}, "can't be a date of birth"),
])
def test_refuses_a_traveller_it_cant_add(travellers_table, arguments, problem):
    assert problem in _as("user-sam", "add_traveller", **arguments)["error"]
    assert travellers_table.scan()["Items"] == []


def test_wont_add_the_same_traveller_twice_or_more_than_six(tables):
    first = _as("user-sam", "add_traveller", firstName="Anna", lastName="Smith", dateOfBirth="1988-02-14")
    again = _as("user-sam", "add_traveller", firstName="anna", lastName="SMITH", dateOfBirth="1988-02-14")
    assert first["travellerId"] in again["error"]
    for year in (1990, 1991, 1992):
        assert _as("user-sam", "add_traveller", firstName="Ben", lastName="Ray", dateOfBirth=f"{year}-01-01")["status"]
    assert "the most it can hold" in _as("user-sam", "add_traveller", firstName="Cy", lastName="Ray",
                                         dateOfBirth="1993-01-01")["error"]


def test_books_for_travellers_on_the_account_with_their_age_groups_and_prices(bookings_table):
    holder, child = _ids("user-sam")
    infant = _as("user-sam", "add_traveller", firstName="Mia", lastName="Ray", dateOfBirth="2026-01-01")["travellerId"]
    result = _book("user-sam", flightNumber="EX404", fare="Flex",
                 travellerIds=f"{holder}, {child.lower()}, {infant}")
    groups = {p["travellerId"]: (p["ageGroup"], p["price"]) for p in result["passengers"]}
    assert groups == {holder: ("adult", "£139"), child: ("child", "£104"), infant: ("infant", "£25")}
    assert result["totalPrice"] == "£268" and "seat" not in result
    assert result["passengers"][2]["seat"].startswith("None")
    # The starting travellers' passports are on file; the infant's isn't
    assert result["passportDetailsNeeded"]["travellers"] == ["Mia Ray"]
    assert "check-in" in result["passportDetailsNeeded"]["how"]


def test_a_booking_for_the_holder_alone_needs_no_passport_details(bookings_table):
    assert "passportDetailsNeeded" not in _book("user-sam", flightNumber="EX313")


@pytest.mark.parametrize("who, problem", [
    (lambda child, infant: [child], "needs an adult"),
    (lambda child, infant: [infant], "needs an adult"),
    (lambda child, infant: ["HOLDER", infant, "INFANT2"], "more infants than adults"),
    (lambda child, infant: ["HOLDER", "HOLDER"], "named twice"),
    (lambda child, infant: ["TR0000"], "no traveller TR0000"),
])
def test_refuses_a_booking_the_rules_dont_allow(bookings_table, who, problem):
    holder, child = _ids("user-sam")
    infant = _as("user-sam", "add_traveller", firstName="Mia", lastName="Ray", dateOfBirth="2026-01-01")["travellerId"]
    second = _as("user-sam", "add_traveller", firstName="Leo", lastName="Ray", dateOfBirth="2026-02-01")["travellerId"]
    ids = [{"HOLDER": holder, "INFANT2": second}.get(i, i) for i in who(child, infant)]
    assert problem in _book("user-sam", flightNumber="EX404", travellerIds=",".join(ids))["error"]
    assert bookings_table.scan()["Items"] == []


def test_cant_book_another_users_traveller(bookings_table):
    alexs_child = _ids("user-alex")[1]
    error = _book("user-sam", flightNumber="EX404", travellerIds=f"{_ids('user-sam')[0]},{alexs_child}")
    assert alexs_child in error["error"] and "Your travellers are" in error["error"]
    # Only Sam's own travellers are named
    import handler
    assert handler.starting_travellers("user-alex")[1]["firstName"] not in error["error"].split(alexs_child)[1]


def test_a_seat_can_be_chosen_only_when_booking_one_traveller(bookings_table):
    holder, child = _ids("user-sam")
    assert "Book first" in _book("user-sam", flightNumber="EX404", seat="3A",
                               travellerIds=f"{holder},{child}")["error"]


def test_changes_one_passengers_seat_on_a_booking_for_several(bookings_table):
    holder, child = _ids("user-sam")
    reference = _book("user-sam", flightNumber="EX404", travellerIds=f"{holder},{child}")["bookingReference"]
    assert "say whose seat" in _as("user-sam", "change_seat", bookingReference=reference, seat="3A")["error"]
    result = _as("user-sam", "change_seat", bookingReference=reference, seat="3A", travellerId=child)
    assert (result["seat"], result["status"]) == ("3A", "Seat changed")
    seats = {p["travellerId"]: p["seat"] for p in _as("user-sam", "get_booking", bookingReference=reference)["passengers"]}
    assert seats[child] == "3A" and seats[holder] != "3A"
    assert "already another passenger's" in _as("user-sam", "change_seat", bookingReference=reference,
                                                seat="3A", travellerId=holder)["error"]


def test_removes_an_added_traveller_but_not_a_starting_one_or_one_booked(tables):
    holder, _ = _ids("user-sam")
    added = _as("user-sam", "add_traveller", firstName="Anna", lastName="Smith", dateOfBirth="1988-02-14")["travellerId"]
    assert "can't be removed" in _as("user-sam", "remove_traveller", travellerId=holder)["error"]
    reference = _book("user-sam", flightNumber="EX404", travellerIds=f"{holder},{added}")["bookingReference"]
    assert reference in _as("user-sam", "remove_traveller", travellerId=added)["error"]
    _as("user-sam", "cancel_booking", bookingReference=reference)
    assert _as("user-sam", "remove_traveller", travellerId=added)["status"] == "Traveller removed"
    assert len(_as("user-sam", "get_my_travellers")["travellers"]) == 2
    # Another user's traveller is answered as if it didn't exist
    assert "no traveller" in _as("user-sam", "remove_traveller", travellerId=_ids("user-alex")[1])["error"]


def test_deletes_everything_held_about_the_user_and_nobody_elses(tables):
    bookings_table, travellers_table = tables
    import handler
    for user in ("user-sam", "user-alex"):
        _as(user, "add_traveller", firstName="Anna", lastName="Smith", dateOfBirth="1988-02-14")
        _book(user, flightNumber="EX404")
        _as(user, "change_seat", bookingReference=handler.booking_reference(user, "EX101"), seat="5B")
    result = _as("user-sam", "delete_my_details")
    assert result["deleted"] == {"bookingsAndChanges": 2, "travellers": 1}
    for table in tables:
        assert {i["callerId"] for i in table.scan()["Items"]} == {"user-alex"}
    # The made-up starting travellers and bookings show again
    assert len(_as("user-sam", "get_my_bookings")["bookings"]) == 2
    assert len(_as("user-sam", "get_my_travellers")["travellers"]) == 2


# ── the user's own details ────────────────────────────────────────────────────

def test_the_user_can_give_their_own_name_in_place_of_the_made_up_one(travellers_table):
    holder_id = _ids("user-sam")[0]
    result = _as("user-sam", "update_my_details", firstName="Sam", lastName="Rivera", dateOfBirth="1970-05-06")
    assert (result["status"], result["name"], result["travellerId"]) == ("Your details updated", "Sam Rivera", holder_id)
    # The made-up passport was for the made-up name
    assert result["passportOnFile"] is False and "check-in" in result["note"]
    holder, child, *rest = _as("user-sam", "get_my_travellers")["travellers"]
    assert (holder["name"], holder["accountHolder"], rest) == ("Sam Rivera", True, [])
    assert child["passportOnFile"]
    # Their starting bookings, and new ones, show it
    assert _as("user-sam", "get_my_bookings")["bookings"][0]["passengers"][0]["name"] == "Sam Rivera"
    booked = _book("user-sam", flightNumber="EX404")
    assert booked["passengers"][0]["name"] == "Sam Rivera"
    assert booked["passportDetailsNeeded"]["travellers"] == ["Sam Rivera"]
    # Giving them again replaces them; only Sam's account changes
    _as("user-sam", "update_my_details", firstName="Sam", lastName="Rivera", dateOfBirth="1970-05-07")
    assert len(travellers_table.scan()["Items"]) == 1
    assert _as("user-alex", "get_my_travellers")["travellers"][0]["name"] != "Sam Rivera"


def test_the_account_holder_must_be_an_adult(travellers_table):
    result = _as("user-sam", "update_my_details", firstName="Sam", lastName="Rivera", dateOfBirth="2015-01-01")
    assert "16 or over" in result["error"]
    assert "isn't a name" in _as("user-sam", "update_my_details", firstName="{NAME}", lastName="Rivera",
                                 dateOfBirth="1970-05-06")["error"]
    assert travellers_table.scan()["Items"] == []


def test_deleting_the_users_details_brings_back_the_made_up_name(tables):
    import handler
    _as("user-sam", "update_my_details", firstName="Sam", lastName="Rivera", dateOfBirth="1970-05-06")
    assert _as("user-sam", "delete_my_details")["deleted"]["travellers"] == 1
    made_up = handler.starting_travellers("user-sam")[0]
    holder = _as("user-sam", "get_my_travellers")["travellers"][0]
    assert holder["name"] == f"{made_up['firstName']} {made_up['lastName']}" and holder["passportOnFile"]


# ── Quotes: a booking is made only from one ───────────────────────────────────

def test_a_quote_books_nothing_and_gives_the_prices(bookings_table):
    holder, child = _ids("user-sam")
    quote = _as("user-sam", "quote_booking", flightNumber="EX313", travellerIds=f"{holder},{child}")
    assert quote["status"] == "Quoted, not booked" and quote["quoteReference"].startswith("Q")
    assert quote["totalPrice"] == "£117" and len(quote["passengers"]) == 2
    assert "confirm_booking" in quote["note"]
    # Kept as the user's quote, not shown as a booking
    assert all(b["flightNumber"] != "EX313" for b in _as("user-sam", "get_my_bookings")["bookings"])
    assert [i["bookingReference"] for i in bookings_table.scan()["Items"]] == ["quote"]


def test_confirming_books_the_quote_exactly_and_only_once(tables):
    holder, child = _ids("user-sam")
    quote = _as("user-sam", "quote_booking", flightNumber="EX313", travellerIds=f"{holder},{child}", fare="flex")
    booked = _as("user-sam", "confirm_booking")
    assert booked["status"] == "Booked" and booked["fare"] == "Flex"
    assert [p["travellerId"] for p in booked["passengers"]] == [holder, child]
    assert booked["totalPrice"] == quote["totalPrice"]
    # A second yes finds no quote, so nothing is booked twice
    assert "no quote to confirm" in _as("user-sam", "confirm_booking")["error"]
    assert sum(1 for b in _as("user-sam", "get_my_bookings")["bookings"] if b["flightNumber"] == "EX313") == 1


def test_confirming_with_no_quote_books_nothing(bookings_table):
    assert "no quote to confirm" in _as("user-sam", "confirm_booking")["error"]
    assert bookings_table.scan()["Items"] == []


def test_a_new_quote_replaces_the_last(tables):
    first = _as("user-sam", "quote_booking", flightNumber="EX404")["quoteReference"]
    second = _as("user-sam", "quote_booking", flightNumber="EX313")["quoteReference"]
    assert "has been replaced" in _as("user-sam", "confirm_booking", quoteReference=first)["error"]
    assert _as("user-sam", "confirm_booking", quoteReference=second.lower())["flightNumber"] == "EX313"


def test_a_quote_expires(tables, monkeypatch):
    import handler
    _as("user-sam", "quote_booking", flightNumber="EX404")
    later = handler.time.time() + handler.QUOTE_MINUTES * 60 + 1
    monkeypatch.setattr(handler.time, "time", lambda: later)
    assert "no quote to confirm" in _as("user-sam", "confirm_booking")["error"]


def test_confirming_checks_the_rules_again(tables):
    holder, _ = _ids("user-sam")
    added = _as("user-sam", "add_traveller", firstName="Anna", lastName="Smith", dateOfBirth="1988-02-14")["travellerId"]
    _as("user-sam", "quote_booking", flightNumber="EX404", travellerIds=f"{holder},{added}")
    _as("user-sam", "remove_traveller", travellerId=added)
    assert "no traveller" in _as("user-sam", "confirm_booking")["error"]


def test_a_quote_is_the_users_own(tables):
    _as("user-sam", "quote_booking", flightNumber="EX404")
    assert "no quote to confirm" in _as("user-alex", "confirm_booking")["error"]


def test_deleting_the_users_details_deletes_their_quote(bookings_table):
    _as("user-sam", "quote_booking", flightNumber="EX404")
    _as("user-sam", "delete_my_details")
    assert bookings_table.scan()["Items"] == []
