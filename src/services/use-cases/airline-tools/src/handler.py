"""
Airline Tools Lambda — example airline tools behind the example AgentCore Gateway.

Created by the UseCases stack with the ExampleGatewayTool construct, which adds
it to the deployment's Gateway (agentcoreGatewayId) as two targets, each its own
Lambda with this code. The airline is made up, and its flights' times and gates
are deliberately unusual, so an answer that has them can only have come from here.

- flight-status, for everyone:
  - `get_flight_status(flightNumber)`
  - `list_flights()`, with each flight's fares
- my-bookings, for the signed-in user alone (ADR-025). Who the user is comes
  only from the caller assertion, checked by verified_caller(), never from the
  arguments; a booking reference in the arguments is acted on only if it's
  that user's, and one that isn't gets the same answer as one that doesn't exist:
  - `get_my_bookings()`
  - `get_booking(bookingReference)`
  - `change_seat(bookingReference, seat)`
  - `book_flight(flightNumber, fare?, seat?)`
  - `cancel_booking(bookingReference)`

Each user starts with two bookings, made from their ID, so there's nothing to
set up and a test can work out anyone's. Everything a user changes is kept in
the example's bookings table (BOOKINGS_TABLE) for 30 days: a seat change, a
booking they make, a cancellation. The tools enforce the booking rules
themselves rather than leaving them to the prompt: no booking a cancelled
flight, one booking per flight, and at most MAX_BOOKINGS at a time. Nothing is
paid or refunded: fares are only shown.
"""

import hashlib
import os
import re
import secrets
import sys
import time

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Key
from utils import get_dynamodb_resource, logger, metrics, tracer, verified_caller

FLIGHTS = {
    "EX101": {"from": "London Heathrow", "to": "Lisbon", "date": "2027-03-14", "scheduled": "07:40",
              "status": "Delayed", "expected": "09:15", "gate": "B32"},
    "EX202": {"from": "Lisbon", "to": "London Heathrow", "date": "2027-03-21", "scheduled": "13:05",
              "status": "On time", "expected": "13:05", "gate": "14"},
    "EX303": {"from": "London Heathrow", "to": "Edinburgh", "date": "2027-03-14", "scheduled": "18:20",
              "status": "Cancelled"},
    "EX313": {"from": "London Heathrow", "to": "Edinburgh", "date": "2027-03-15", "scheduled": "06:55",
              "status": "On time", "expected": "06:55", "gate": "C11"},
    "EX404": {"from": "London Heathrow", "to": "Paris Charles de Gaulle", "date": "2027-03-16",
              "scheduled": "10:35", "status": "On time", "expected": "10:35", "gate": "A7"},
    "EX505": {"from": "Paris Charles de Gaulle", "to": "London Heathrow", "date": "2027-03-19",
              "scheduled": "16:50", "status": "On time", "expected": "16:50", "gate": "2E"},
}
# Each flight's fares in pounds, (Standard, Flex). Shown only: nothing is paid
FARES = {"EX101": (94, 158), "EX202": (88, 151), "EX303": (61, 117), "EX313": (67, 123),
         "EX404": (73, 139), "EX505": (79, 142)}
FARE_TYPES = ("Standard", "Flex")
NO_PAYMENT = "Payment isn't part of this example: nothing is charged or refunded."

# Each user's starting bookings: an outbound flight and its return
BOOKED_FLIGHTS = ("EX101", "EX202")
# Rows 1 to 39, seats A to F
SEAT = re.compile(r"^([1-9]|[1-3][0-9])[A-F]$")
KEEP_DAYS = 30
MAX_BOOKINGS = 4
CANCELLED = "Cancelled"
NOT_YOURS = "You have no booking {reference}. Your bookings are {references}."

_table = None


def _bookings_table():
    global _table
    if _table is None:
        _table = get_dynamodb_resource().Table(os.environ["BOOKINGS_TABLE"])
    return _table


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def booking_reference(caller_id: str, flight: str) -> str:
    """The reference of a caller's starting booking on a flight: made from their ID, so it's always the same."""
    return "EX" + _digest(caller_id, flight)[:6].upper()


def booked_seat(caller_id: str, flight: str) -> str:
    """The seat a caller is given on a flight, unless they choose one."""
    digest = int(_digest(caller_id, flight, "seat")[:8], 16)
    return f"{10 + digest % 25}{'ABCDEF'[digest // 25 % 6]}"


def _fare_price(flight: str, fare: str) -> str:
    return f"£{FARES[flight][FARE_TYPES.index(fare)]}"


def _booking(reference: str, flight: str, seat: str, fare: str, booking_status: str) -> dict:
    return {"bookingReference": reference, "flightNumber": flight, **FLIGHTS[flight],
            "seat": seat, "fare": fare, "farePrice": _fare_price(flight, fare), "bookingStatus": booking_status}


def _all_bookings(caller_id: str) -> list[dict]:
    """A caller's bookings, cancelled ones too: the starting two, then any they've made, with their changes."""
    saved = {item["bookingReference"]: item for item in _bookings_table().query(
        KeyConditionExpression=Key("callerId").eq(caller_id)).get("Items", [])}
    bookings = []
    for flight in BOOKED_FLIGHTS:
        reference = booking_reference(caller_id, flight)
        item = saved.pop(reference, {})
        bookings.append(_booking(reference, flight, item.get("seat") or booked_seat(caller_id, flight),
                                 "Standard", item.get("bookingStatus") or "Confirmed"))
    # Bookings the caller made, oldest first. An item with no flight is a
    # change to a starting booking, so it's already used above
    for item in sorted((i for i in saved.values() if i.get("flightNumber") in FLIGHTS),
                       key=lambda i: int(i.get("bookedAt", 0))):
        bookings.append(_booking(item["bookingReference"], item["flightNumber"], item["seat"],
                                 item.get("fare") or "Standard", item.get("bookingStatus") or "Confirmed"))
    return bookings


def bookings_of(caller_id: str) -> list[dict]:
    """A caller's bookings that aren't cancelled, with any seat changes they've made."""
    return [b for b in _all_bookings(caller_id) if b["bookingStatus"] != CANCELLED]


def _flight_number(event: dict) -> str:
    return str((event or {}).get("flightNumber") or "").replace(" ", "").upper()


def _flight_status(event: dict) -> dict:
    number = _flight_number(event)
    flight = FLIGHTS.get(number)
    if not flight:
        return {"flightNumber": number, "error": f"No flight {number or '(none given)'}. "
                                                 f"Known flights: {', '.join(FLIGHTS)}"}
    return {"flightNumber": number, **flight}


def _list_flights() -> dict:
    return {"flights": [
        {"flightNumber": number, **flight, "fares": {fare: _fare_price(number, fare) for fare in FARE_TYPES}}
        for number, flight in FLIGHTS.items()], "note": NO_PAYMENT}


def _own_booking(caller_id: str, event: dict) -> tuple[dict | None, dict | None]:
    """The caller's booking the arguments name, or an error that says nothing about anyone else's."""
    reference = str((event or {}).get("bookingReference") or "").replace(" ", "").upper()
    bookings = _all_bookings(caller_id)
    for booking in bookings:
        if booking["bookingReference"] == reference:
            if booking["bookingStatus"] == CANCELLED:
                return None, {"error": f"Booking {reference} is cancelled."}
            return booking, None
    logger.info("airline_booking_not_the_callers")
    active = [b["bookingReference"] for b in bookings if b["bookingStatus"] != CANCELLED]
    return None, {"error": NOT_YOURS.format(reference=reference or "(none given)",
                                            references=", ".join(active) or "none")}


def _seat(event: dict) -> tuple[str, dict | None]:
    seat = str((event or {}).get("seat") or "").replace(" ", "").upper()
    if not SEAT.match(seat):
        return seat, {"error": f"{seat or '(none given)'} isn't a seat on this aircraft: rows 1 to 39, seats A to F."}
    return seat, None


def _keep(caller_id: str, reference: str, **values) -> None:
    """Saves values on a caller's booking, starting its 30 days again."""
    now = int(time.time())
    values = {**values, "changedAt": now, "ttl": now + KEEP_DAYS * 86400}
    _bookings_table().update_item(
        Key={"callerId": caller_id, "bookingReference": reference},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in values),
        ExpressionAttributeNames={f"#{k}": k for k in values},
        ExpressionAttributeValues={f":{k}": v for k, v in values.items()})


def _change_seat(caller_id: str, event: dict) -> dict:
    booking, problem = _own_booking(caller_id, event)
    if problem or booking is None:
        return problem or {}
    seat, problem = _seat(event)
    if problem:
        return problem
    _keep(caller_id, booking["bookingReference"], seat=seat)
    metrics.add_metric("ExampleAirlineSeatChanged", MetricUnit.Count, 1)
    return {"bookingReference": booking["bookingReference"], "flightNumber": booking["flightNumber"],
            "previousSeat": booking["seat"], "seat": seat, "status": "Seat changed"}


def _book_flight(caller_id: str, event: dict) -> dict:
    number = _flight_number(event)
    flight = FLIGHTS.get(number)
    if not flight:
        return {"error": f"No flight {number or '(none given)'}. Known flights: {', '.join(FLIGHTS)}"}
    if flight["status"] == CANCELLED:
        return {"error": f"{number} is cancelled, so it can't be booked."}
    fare = str((event or {}).get("fare") or "Standard").strip().capitalize()
    if fare not in FARE_TYPES:
        return {"error": f"{fare} isn't a fare: choose Standard or Flex."}
    bookings = bookings_of(caller_id)
    for booking in bookings:
        if booking["flightNumber"] == number:
            return {"error": f"You already have booking {booking['bookingReference']} on {number}."}
    if len(bookings) >= MAX_BOOKINGS:
        return {"error": f"You already have {MAX_BOOKINGS} bookings, the most you can hold at a time. "
                         "Cancel one first."}
    seat = booked_seat(caller_id, number)
    if (event or {}).get("seat"):
        seat, problem = _seat(event)
        if problem:
            return problem
    reference = "EX" + secrets.token_hex(3).upper()
    now = int(time.time())
    _bookings_table().put_item(Item={
        "callerId": caller_id, "bookingReference": reference, "flightNumber": number, "seat": seat,
        "fare": fare, "bookingStatus": "Confirmed", "bookedAt": now, "changedAt": now,
        "ttl": now + KEEP_DAYS * 86400,
    }, ConditionExpression="attribute_not_exists(bookingReference)")
    metrics.add_metric("ExampleAirlineBooked", MetricUnit.Count, 1)
    return {**_booking(reference, number, seat, fare, "Confirmed"), "status": "Booked", "note": NO_PAYMENT}


def _cancel_booking(caller_id: str, event: dict) -> dict:
    booking, problem = _own_booking(caller_id, event)
    if problem or booking is None:
        return problem or {}
    _keep(caller_id, booking["bookingReference"], bookingStatus=CANCELLED)
    metrics.add_metric("ExampleAirlineBookingCancelled", MetricUnit.Count, 1)
    return {"bookingReference": booking["bookingReference"], "flightNumber": booking["flightNumber"],
            "status": "Booking cancelled", "note": NO_PAYMENT}


def _tool_name(context: LambdaContext) -> str:
    """The tool the Gateway called, without its target prefix ("<target>___<tool>")."""
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    return str(custom.get("bedrockAgentCoreToolName", "")).split("___")[-1]


USER_TOOLS = ("get_my_bookings", "get_booking", "change_seat", "book_flight", "cancel_booking")


def _for_the_user(tool: str, event: dict, context: LambdaContext) -> dict:
    # Who the user is comes only from the signed assertion: a user, customer or
    # name in the arguments is ignored
    caller = verified_caller(context)
    if not caller:
        metrics.add_metric("ExampleAirlineToolRefused", MetricUnit.Count, 1)
        return {"error": "I can't tell who you are, so I can't look at your bookings."}
    if tool == "get_my_bookings":
        return {"bookings": bookings_of(caller["callerId"])}
    if tool == "get_booking":
        booking, problem = _own_booking(caller["callerId"], event)
        return problem or booking or {}
    if tool == "book_flight":
        return _book_flight(caller["callerId"], event)
    if tool == "cancel_booking":
        return _cancel_booking(caller["callerId"], event)
    return _change_seat(caller["callerId"], event)


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics
def handler(event: dict, context: LambdaContext) -> dict:
    # The Gateway passes the tool's arguments as the event, and its name in the context
    tool = _tool_name(context)
    logger.append_keys(tool=tool)
    metrics.add_metric("ExampleAirlineToolCalled", MetricUnit.Count, 1)
    if tool == "get_flight_status":
        return _flight_status(event)
    if tool == "list_flights":
        return _list_flights()
    if tool in USER_TOOLS:
        return _for_the_user(tool, event, context)
    return {"error": f"Unknown tool {tool or '(none)'}"}
