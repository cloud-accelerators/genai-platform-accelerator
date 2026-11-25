"""
Airline Tools Lambda — example airline tools behind the example AgentCore Gateway.

Created by the UseCases stack with the ExampleGatewayTool construct, which adds
it to the deployment's Gateway (agentcoreGatewayId) as two targets, each its own
Lambda with this code. The airline is made up, and its flights' times and gates
are deliberately unusual, so an answer that has them can only have come from here.

- flight-status, for everyone:
  - `get_flight_status(flightNumber)`
- my-bookings, for the signed-in user alone (ADR-025). Who the user is comes
  only from the caller assertion, checked by verified_caller(), never from the
  arguments; a booking reference in the arguments is acted on only if it's
  that user's, and one that isn't gets the same answer as one that doesn't exist:
  - `get_my_bookings()`
  - `get_booking(bookingReference)`
  - `change_seat(bookingReference, seat)`

Each user has two bookings, made from their ID, so there's nothing to set up
and a test can work out anyone's. A seat change is kept in the example's seat
changes table (SEAT_CHANGES_TABLE) for 30 days.
"""

import hashlib
import os
import re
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
}

# Each user's bookings: an outbound flight and its return
BOOKED_FLIGHTS = ("EX101", "EX202")
# Rows 1 to 39, seats A to F
SEAT = re.compile(r"^([1-9]|[1-3][0-9])[A-F]$")
SEAT_CHANGE_DAYS = 30
NOT_YOURS = "You have no booking {reference}. Your bookings are {references}."

_table = None


def _seat_changes():
    global _table
    if _table is None:
        _table = get_dynamodb_resource().Table(os.environ["SEAT_CHANGES_TABLE"])
    return _table


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def booking_reference(caller_id: str, flight: str) -> str:
    """The reference of a caller's booking on a flight: made from their ID, so it's always the same."""
    return "EX" + _digest(caller_id, flight)[:6].upper()


def booked_seat(caller_id: str, flight: str) -> str:
    """The seat a caller was given on a flight, before any change."""
    digest = int(_digest(caller_id, flight, "seat")[:8], 16)
    return f"{10 + digest % 25}{'ABCDEF'[digest // 25 % 6]}"


def bookings_of(caller_id: str) -> list[dict]:
    """A caller's bookings, with any seat changes they've made."""
    changed = {item["bookingReference"]: item["seat"] for item in _seat_changes().query(
        KeyConditionExpression=Key("callerId").eq(caller_id)).get("Items", [])}
    bookings = []
    for flight in BOOKED_FLIGHTS:
        reference = booking_reference(caller_id, flight)
        bookings.append({"bookingReference": reference, "flightNumber": flight, **FLIGHTS[flight],
                         "seat": changed.get(reference) or booked_seat(caller_id, flight)})
    return bookings


def _tool_name(context: LambdaContext) -> str:
    """The tool the Gateway called, without its target prefix ("<target>___<tool>")."""
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    return str(custom.get("bedrockAgentCoreToolName", "")).split("___")[-1]


def _flight_status(event: dict) -> dict:
    number = str((event or {}).get("flightNumber") or "").replace(" ", "").upper()
    flight = FLIGHTS.get(number)
    if not flight:
        return {"flightNumber": number, "error": f"No flight {number or '(none given)'}. "
                                                 f"Known flights: {', '.join(FLIGHTS)}"}
    return {"flightNumber": number, **flight}


def _own_booking(caller_id: str, event: dict) -> tuple[dict | None, dict | None]:
    """The caller's booking the arguments name, or an error that says nothing about anyone else's."""
    reference = str((event or {}).get("bookingReference") or "").replace(" ", "").upper()
    bookings = bookings_of(caller_id)
    for booking in bookings:
        if booking["bookingReference"] == reference:
            return booking, None
    logger.info("airline_booking_not_the_callers")
    return None, {"error": NOT_YOURS.format(reference=reference or "(none given)",
                                            references=", ".join(b["bookingReference"] for b in bookings))}


def _change_seat(caller_id: str, event: dict) -> dict:
    booking, problem = _own_booking(caller_id, event)
    if problem or booking is None:
        return problem or {}
    seat = str((event or {}).get("seat") or "").replace(" ", "").upper()
    if not SEAT.match(seat):
        return {"error": f"{seat or '(none given)'} isn't a seat on this aircraft: rows 1 to 39, seats A to F."}
    _seat_changes().put_item(Item={
        "callerId": caller_id, "bookingReference": booking["bookingReference"], "seat": seat,
        "changedAt": int(time.time()), "ttl": int(time.time()) + SEAT_CHANGE_DAYS * 86400,
    })
    metrics.add_metric("ExampleAirlineSeatChanged", MetricUnit.Count, 1)
    return {"bookingReference": booking["bookingReference"], "flightNumber": booking["flightNumber"],
            "previousSeat": booking["seat"], "seat": seat, "status": "Seat changed"}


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
    if tool in ("get_my_bookings", "get_booking", "change_seat"):
        return _for_the_user(tool, event, context)
    return {"error": f"Unknown tool {tool or '(none)'}"}
