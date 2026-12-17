"""
Airline Tools Lambda — example airline tools behind the example AgentCore Gateway.

Created by the UseCases stack with the ExampleGatewayTool construct, which adds
it to the deployment's Gateway (agentcoreGatewayId) as two targets, each its own
Lambda with this code. The airline is made up, and its flights' times and gates
are deliberately unusual, so an answer that has them can only have come from here.

- flight-status, for everyone:
  - `get_flight_status(flightNumber)`, with its fares
  - `list_flights()`, with each flight's fares
- my-bookings, for the signed-in user alone (ADR-025). Who the user is comes
  only from the caller assertion, checked by verified_caller(), never from the
  arguments; a booking reference or traveller ID in the arguments is acted on
  only if it's that user's, and one that isn't gets the same answer as one that
  doesn't exist:
  - `get_my_bookings()`, `get_booking(bookingReference)`
  - `quote_booking(flightNumber, travellerIds?, fare?, seat?)`, which books
    nothing, then `confirm_booking(quoteReference?)`, which books the caller's
    latest quote exactly as quoted
  - `change_seat(bookingReference, seat, travellerId?)`
  - `cancel_booking(bookingReference)`
  - `get_my_travellers()`, `add_traveller(firstName, lastName, dateOfBirth)`,
    `remove_traveller(travellerId)`
  - `update_my_details(firstName, lastName, dateOfBirth)`
  - `delete_my_details()`

Each user starts with two travellers on their account (them and a child) and
two bookings, made up from their ID, so there's nothing to set up and a test
can work out anyone's. The platform doesn't tell the tools the user's real
name, so the user can give their own with update_my_details(), which replaces
the made-up one until they delete their details. Everything a user changes is kept for 30 days: seat
changes, bookings and cancellations in the bookings table (BOOKINGS_TABLE),
travellers they add in the travellers table (TRAVELLERS_TABLE).

Personal data is kept to what a booking needs. A traveller is a name and a date
of birth, which sets their age group on each flight. Passport details are never
taken here: they're added at online check-in, outside the assistant, and the
tools have nowhere to put them. The tools show only whether a traveller's
passport is on file and its last three characters, and never return a date of
birth once it's saved. delete_my_details() deletes everything the tools hold
about the user.

The tools enforce the airline's rules themselves rather than leaving them to the
prompt: no booking a cancelled flight, one booking per flight, at most
MAX_BOOKINGS at a time, at least one adult on a booking and no more infants than
adults. Nothing is paid or refunded: fares are only shown.
"""

import hashlib
import os
import re
import secrets
import sys
import time
from datetime import date

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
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
# Each flight's adult fares in pounds, (Standard, Flex). A child pays
# CHILD_SHARE of it, an infant INFANT_FARE. Shown only: nothing is paid
FARES = {"EX101": (94, 158), "EX202": (88, 151), "EX303": (61, 117), "EX313": (67, 123),
         "EX404": (73, 139), "EX505": (79, 142)}
FARE_TYPES = ("Standard", "Flex")
CHILD_SHARE = 0.75
INFANT_FARE = 25
NO_PAYMENT = "Payment isn't part of this example: nothing is charged or refunded."
FARES_NOTE = ("The fares are for each traveller: a child is 2 to 15, and an infant is under 2, on an adult's "
              f"lap. {NO_PAYMENT}")
PASSPORT_AT_CHECK_IN = ("Passport details are added at online check-in on the Example Air website. "
                        "They're never taken in this conversation.")

# Age groups on the day of a flight: an infant is under 2 and has no seat of
# their own, a child is 2 to 15
INFANT, CHILD, ADULT = "infant", "child", "adult"

# Each user's starting bookings, for the account holder: an outbound flight and its return
BOOKED_FLIGHTS = ("EX101", "EX202")
# Rows 1 to 39, seats A to F
SEAT = re.compile(r"^([1-9]|[1-3][0-9])[A-F]$")
# Rows that cost extra to change to (the sample policy and the assistant's instructions say so)
EXTRA_LEGROOM_ROWS = (1, 12, 13)
# The rows a traveller is given a seat in at booking
GIVEN_ROWS = tuple(row for row in range(10, 35) if row not in EXTRA_LEGROOM_ROWS)
# Letters (accented too), spaces, hyphens and apostrophes. Braces never match, so
# a name the platform hid for privacy, such as {NAME}, is refused
NAME = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ' -]{0,39}$")
KEEP_DAYS = 30
MAX_BOOKINGS = 4
# A quote is kept this long for the caller to confirm, under this key in the bookings table
QUOTE_MINUTES = 15
QUOTE_KEY = "quote"
MAX_TRAVELLERS = 6
CANCELLED = "Cancelled"
NOT_YOURS = "You have no booking {reference}. Your bookings are {references}."

# Made-up names for each user's starting travellers
FIRST_NAMES = ("Alex", "Sam", "Jordan", "Robin", "Casey", "Morgan", "Jamie", "Taylor")
CHILD_NAMES = ("Lily", "Tom", "Ava", "Noah", "Isla", "Leo")
SURNAMES = ("Ellis", "Carter", "Hughes", "Patel", "Okafor", "Novak", "Lindqvist", "Moreau")

_tables: dict = {}


def _table(variable: str):
    if variable not in _tables:
        _tables[variable] = get_dynamodb_resource().Table(os.environ[variable])
    return _tables[variable]


def _bookings_table():
    return _table("BOOKINGS_TABLE")


def _travellers_table():
    return _table("TRAVELLERS_TABLE")


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def _expiry() -> dict:
    now = int(time.time())
    return {"changedAt": now, "ttl": now + KEEP_DAYS * 86400}


def _caller_items(table, caller_id: str) -> list[dict]:
    items, kwargs = [], {"KeyConditionExpression": Key("callerId").eq(caller_id)}
    while True:
        page = table.query(**kwargs)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


# ── Travellers ────────────────────────────────────────────────────────────────

def starting_travellers(caller_id: str) -> list[dict]:
    """A caller's two starting travellers, made up from their ID: them, then a child."""
    def number(*parts: str) -> int:
        return int(_digest(caller_id, *parts)[:8], 16)

    surname = SURNAMES[number("surname") % len(SURNAMES)]
    holder, child = number("holder"), number("child")
    return [
        {"travellerId": "TR" + _digest(caller_id, "holder")[:4].upper(), "accountHolder": True,
         "firstName": FIRST_NAMES[holder % len(FIRST_NAMES)], "lastName": surname,
         "dateOfBirth": f"{1975 + holder % 20}-{1 + holder // 20 % 12:02d}-{1 + holder // 240 % 28:02d}",
         "passportEndsWith": f"{holder % 1000:03d}"},
        {"travellerId": "TR" + _digest(caller_id, "child")[:4].upper(), "accountHolder": False,
         "firstName": CHILD_NAMES[child % len(CHILD_NAMES)], "lastName": surname,
         "dateOfBirth": f"{2014 + child % 5}-{1 + child // 5 % 12:02d}-{1 + child // 60 % 28:02d}",
         "passportEndsWith": f"{child % 1000:03d}"},
    ]


def _travellers(caller_id: str) -> list[dict]:
    """A caller's travellers: the starting two, then any they've added, oldest first.

    The account holder has the details they gave with update_my_details, if they did.
    """
    starting = starting_travellers(caller_id)
    holder = starting[0]
    saved = _caller_items(_travellers_table(), caller_id)
    own = next((t for t in saved if t["travellerId"] == holder["travellerId"]), None)
    if own:
        # Their real details: the made-up passport on file was for the made-up name
        holder = {"travellerId": holder["travellerId"], "accountHolder": True, "firstName": own["firstName"],
                  "lastName": own["lastName"], "dateOfBirth": own["dateOfBirth"]}
    added = sorted((t for t in saved if t is not own), key=lambda t: int(t.get("addedAt", 0)))
    return [holder, starting[1]] + [
        {"travellerId": t["travellerId"], "accountHolder": False, "firstName": t["firstName"],
         "lastName": t["lastName"], "dateOfBirth": t["dateOfBirth"]} for t in added]


def age_group(date_of_birth: str, on: str) -> str:
    """A traveller's age group on a day, both as YYYY-MM-DD."""
    born, day = date.fromisoformat(date_of_birth), date.fromisoformat(on)
    age = day.year - born.year - ((day.month, day.day) < (born.month, born.day))
    return INFANT if age < 2 else CHILD if age < 16 else ADULT


def _shown(traveller: dict, on: str) -> dict:
    """A traveller as the tools show them: no date of birth, and no more of a passport than its last three."""
    shown = {"travellerId": traveller["travellerId"],
             "name": f"{traveller['firstName']} {traveller['lastName']}",
             "ageGroup": age_group(traveller["dateOfBirth"], on),
             "accountHolder": traveller["accountHolder"],
             "passportOnFile": bool(traveller.get("passportEndsWith"))}
    if traveller.get("passportEndsWith"):
        shown["passportEndsWith"] = traveller["passportEndsWith"]
    return shown


def _traveller_ids(value) -> list[str]:
    """Traveller IDs from a list or a comma-separated string."""
    values = value if isinstance(value, list) else str(value or "").split(",")
    return [str(v).replace(" ", "").upper() for v in values if str(v).strip()]


def _get_my_travellers(caller_id: str) -> dict:
    today = date.today().isoformat()
    return {"travellers": [_shown(t, today) for t in _travellers(caller_id)], "note": PASSPORT_AT_CHECK_IN}


def _name_and_birth(event: dict) -> tuple[str, str, str, dict | None]:
    """First name, last name and date of birth from the arguments, or an error."""
    first = " ".join(str((event or {}).get("firstName") or "").split())
    last = " ".join(str((event or {}).get("lastName") or "").split())
    for name in (first, last):
        if not NAME.match(name):
            return first, last, "", {"error": f"{name or '(none given)'} isn't a name I can use: give the "
                                              "first and last names as on the passport, in letters."}
    born = str((event or {}).get("dateOfBirth") or "").strip()
    try:
        born_on = date.fromisoformat(born)
    except ValueError:
        return first, last, born, {"error": f"{born or '(none given)'} isn't a date of birth: give it as YYYY-MM-DD."}
    if born_on > date.today() or born_on.year < date.today().year - 120:
        return first, last, born, {"error": f"{born} can't be a date of birth."}
    return first, last, born, None


def _update_my_details(caller_id: str, event: dict) -> dict:
    """Replaces the account holder's made-up name and date of birth with the ones the user gives."""
    first, last, born, problem = _name_and_birth(event)
    if problem:
        return problem
    if age_group(born, date.today().isoformat()) != ADULT:
        return {"error": "The account holder must be 16 or over."}
    holder_id = starting_travellers(caller_id)[0]["travellerId"]
    _travellers_table().put_item(Item={
        "callerId": caller_id, "travellerId": holder_id, "firstName": first, "lastName": last,
        "dateOfBirth": born, "addedAt": 0, **_expiry()})
    metrics.add_metric("ExampleAirlineDetailsUpdated", MetricUnit.Count, 1)
    holder = {"travellerId": holder_id, "accountHolder": True, "firstName": first, "lastName": last,
              "dateOfBirth": born}
    return {**_shown(holder, date.today().isoformat()), "status": "Your details updated",
            "note": f"Your bookings now show this name. {PASSPORT_AT_CHECK_IN}"}


def _add_traveller(caller_id: str, event: dict) -> dict:
    first, last, born, problem = _name_and_birth(event)
    if problem:
        return problem
    travellers = _travellers(caller_id)
    for traveller in travellers:
        if (traveller["firstName"].lower(), traveller["lastName"].lower(), traveller["dateOfBirth"]) == \
                (first.lower(), last.lower(), born):
            return {"error": f"{first} {last} is already on your account, as {traveller['travellerId']}."}
    if len(travellers) >= MAX_TRAVELLERS:
        return {"error": f"Your account already has {MAX_TRAVELLERS} travellers, the most it can hold. "
                         "Remove one first."}
    taken = {t["travellerId"] for t in travellers}
    traveller_id = next(i for i in iter(lambda: "TR" + secrets.token_hex(2).upper(), None) if i not in taken)
    _travellers_table().put_item(Item={
        "callerId": caller_id, "travellerId": traveller_id, "firstName": first, "lastName": last,
        "dateOfBirth": born, "addedAt": int(time.time()), **_expiry()})
    metrics.add_metric("ExampleAirlineTravellerAdded", MetricUnit.Count, 1)
    traveller = {"travellerId": traveller_id, "accountHolder": False, "firstName": first, "lastName": last,
                 "dateOfBirth": born}
    return {**_shown(traveller, date.today().isoformat()), "status": "Traveller added",
            "note": PASSPORT_AT_CHECK_IN}


def _remove_traveller(caller_id: str, event: dict) -> dict:
    traveller_id = str((event or {}).get("travellerId") or "").replace(" ", "").upper()
    travellers = _travellers(caller_id)
    traveller = next((t for t in travellers if t["travellerId"] == traveller_id), None)
    if not traveller:
        return {"error": f"There's no traveller {traveller_id or '(none given)'} on your account. Your "
                         f"travellers are {', '.join(t['travellerId'] for t in travellers)}."}
    if traveller_id in {t["travellerId"] for t in starting_travellers(caller_id)}:
        return {"error": f"{traveller['firstName']} {traveller['lastName']} came with your account in this "
                         "example, so they can't be removed. Only travellers you've added can."}
    for booking in bookings_of(caller_id):
        if traveller_id in {p["travellerId"] for p in booking["passengers"]}:
            return {"error": f"{traveller['firstName']} {traveller['lastName']} is on booking "
                             f"{booking['bookingReference']}. Cancel it first."}
    _travellers_table().delete_item(Key={"callerId": caller_id, "travellerId": traveller_id})
    return {"travellerId": traveller_id, "status": "Traveller removed"}


def _delete_my_details(caller_id: str) -> dict:
    """Deletes everything the tools hold about the caller, in both tables."""
    deleted = {}
    for name, table, key in (("bookingsAndChanges", _bookings_table(), "bookingReference"),
                             ("travellers", _travellers_table(), "travellerId")):
        items = _caller_items(table, caller_id)
        with table.batch_writer() as batch:
            for item in items:
                batch.delete_item(Key={"callerId": caller_id, key: item[key]})
        deleted[name] = len(items)
    metrics.add_metric("ExampleAirlineDetailsDeleted", MetricUnit.Count, 1)
    return {"status": "Details deleted", "deleted": deleted,
            "note": "Everything you added or changed is gone, your own name and date of birth too. The two "
                    "travellers and two bookings this example starts every account with are made up from your "
                    "account, so they show again."}


# ── Bookings ──────────────────────────────────────────────────────────────────

# A booking reference is EX and six characters, the first of them a letter.
# All digits after EX would look like a UK National Insurance number (two
# letters and six digits), which the assistants' guardrail blocks, hiding the
# whole answer. Letters and digits that can't be misread (no I, O, 0 or 1)
REFERENCE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
REFERENCE_CHARACTERS = REFERENCE_LETTERS + "23456789"


def _reference(value: int) -> str:
    """A booking reference made from a number: EX, a letter, then five letters or digits."""
    value, first = divmod(value, len(REFERENCE_LETTERS))
    rest = ""
    for _ in range(5):
        value, i = divmod(value, len(REFERENCE_CHARACTERS))
        rest += REFERENCE_CHARACTERS[i]
    return "EX" + REFERENCE_LETTERS[first] + rest


def booking_reference(caller_id: str, flight: str) -> str:
    """The reference of a caller's starting booking on a flight: made from their ID, so it's always the same."""
    return _reference(int(_digest(caller_id, flight)[:12], 16))


def booked_seat(caller_id: str, flight: str, traveller_id: str = "") -> str:
    """The seat a traveller is given on a flight, unless they choose one. The account holder's by default.

    Never in an extra-legroom row: those cost extra, and the assistant asks before
    putting anyone in one, so a seat it was given would stall the booking.
    """
    digest = int(_digest(caller_id, flight, "seat", *([traveller_id] if traveller_id else []))[:8], 16)
    return f"{GIVEN_ROWS[digest % len(GIVEN_ROWS)]}{'ABCDEF'[digest // len(GIVEN_ROWS) % 6]}"


def _price(flight: str, fare: str, group: str) -> int:
    adult = FARES[flight][FARE_TYPES.index(fare)]
    return INFANT_FARE if group == INFANT else round(adult * CHILD_SHARE) if group == CHILD else adult


def _booking(reference: str, flight: str, passengers: list[dict], fare: str, booking_status: str,
             travellers: dict[str, dict]) -> dict:
    shown = []
    for passenger in passengers:
        traveller = travellers.get(passenger["travellerId"])
        group = age_group(traveller["dateOfBirth"], FLIGHTS[flight]["date"]) if traveller else ADULT
        shown.append({"travellerId": passenger["travellerId"],
                      "name": f"{traveller['firstName']} {traveller['lastName']}" if traveller else "(removed)",
                      "ageGroup": group, "seat": passenger.get("seat") or "None: on an adult's lap",
                      "price": f"£{_price(flight, fare, group)}"})
    booking = {"bookingReference": reference, "flightNumber": flight, **FLIGHTS[flight], "fare": fare,
               "farePrice": f"£{FARES[flight][FARE_TYPES.index(fare)]}", "passengers": shown,
               "totalPrice": f"£{sum(int(p['price'][1:]) for p in shown)}", "bookingStatus": booking_status}
    if len(shown) == 1:
        booking["seat"] = shown[0]["seat"]
    return booking


def _all_bookings(caller_id: str) -> list[dict]:
    """A caller's bookings, cancelled ones too: the starting two, then any they've made, with their changes."""
    saved = {item["bookingReference"]: item for item in _caller_items(_bookings_table(), caller_id)}
    travellers = {t["travellerId"]: t for t in _travellers(caller_id)}
    holder = starting_travellers(caller_id)[0]["travellerId"]
    bookings = []
    for flight in BOOKED_FLIGHTS:
        reference = booking_reference(caller_id, flight)
        item = saved.pop(reference, {})
        seat = item.get("seat") or booked_seat(caller_id, flight)
        bookings.append(_booking(reference, flight, [{"travellerId": holder, "seat": seat}], "Standard",
                                 item.get("bookingStatus") or "Confirmed", travellers))
    # Bookings the caller made, oldest first. An item with no flight is a
    # change to a starting booking, so it's already used above
    for item in sorted((i for i in saved.values() if i.get("flightNumber") in FLIGHTS),
                       key=lambda i: int(i.get("bookedAt", 0))):
        passengers = item.get("passengers") or [{"travellerId": holder, "seat": item.get("seat", "")}]
        bookings.append(_booking(item["bookingReference"], item["flightNumber"], passengers,
                                 item.get("fare") or "Standard", item.get("bookingStatus") or "Confirmed",
                                 travellers))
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
    return {"flightNumber": number, **flight, **_fares(number), "note": FARES_NOTE}


def _fares(number: str) -> dict:
    """A flight's fares for each age group, as a booking is priced, so the model never works one out."""
    return {f"{group}Fares": {fare: f"£{_price(number, fare, group)}" for fare in FARE_TYPES}
            for group in (ADULT, CHILD, INFANT)}


def _list_flights() -> dict:
    return {"flights": [{"flightNumber": number, **flight, **_fares(number)} for number, flight in FLIGHTS.items()],
            "note": FARES_NOTE}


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
    values = {**values, **_expiry()}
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
    seated = [p for p in booking["passengers"] if p["ageGroup"] != INFANT]
    wanted = str((event or {}).get("travellerId") or "").replace(" ", "").upper()
    if wanted:
        passenger = next((p for p in booking["passengers"] if p["travellerId"] == wanted), None)
        if not passenger:
            return {"error": f"{wanted} isn't on booking {booking['bookingReference']}. Its passengers are "
                             + ", ".join(f"{p['name']} ({p['travellerId']})" for p in booking["passengers"]) + "."}
        if passenger["ageGroup"] == INFANT:
            return {"error": f"{passenger['name']} is an infant, on an adult's lap, so has no seat to change."}
    elif len(seated) == 1:
        passenger = seated[0]
    else:
        return {"error": "This booking has more than one passenger: say whose seat to change. Its passengers are "
                         + ", ".join(f"{p['name']} ({p['travellerId']})" for p in seated) + "."}
    if seat in {p["seat"] for p in seated if p is not passenger}:
        return {"error": f"{seat} is already another passenger's seat on this booking."}
    reference = booking["bookingReference"]
    if booking["flightNumber"] in BOOKED_FLIGHTS and reference == booking_reference(caller_id, booking["flightNumber"]):
        _keep(caller_id, reference, seat=seat)
    else:
        passengers = [{"travellerId": p["travellerId"],
                       "seat": seat if p is passenger else ("" if p["ageGroup"] == INFANT else p["seat"])}
                      for p in booking["passengers"]]
        _keep(caller_id, reference, passengers=passengers)
    metrics.add_metric("ExampleAirlineSeatChanged", MetricUnit.Count, 1)
    return {"bookingReference": reference, "flightNumber": booking["flightNumber"], "name": passenger["name"],
            "previousSeat": passenger["seat"], "seat": seat, "status": "Seat changed"}


def _plan_booking(caller_id: str, event: dict) -> tuple[dict, dict | None]:
    """Checks a booking against the airline's rules: what it would book, or the error to give."""
    number = _flight_number(event)
    flight = FLIGHTS.get(number)
    if not flight:
        return {}, {"error": f"No flight {number or '(none given)'}. Known flights: {', '.join(FLIGHTS)}"}
    if flight["status"] == CANCELLED:
        return {}, {"error": f"{number} is cancelled, so it can't be booked."}
    fare = str((event or {}).get("fare") or "Standard").strip().capitalize()
    if fare not in FARE_TYPES:
        return {}, {"error": f"{fare} isn't a fare: choose Standard or Flex."}

    travellers = {t["travellerId"]: t for t in _travellers(caller_id)}
    holder = starting_travellers(caller_id)[0]["travellerId"]
    wanted = _traveller_ids((event or {}).get("travellerIds")) or [holder]
    unknown = [i for i in wanted if i not in travellers]
    if unknown:
        return {}, {"error": f"There's no traveller {', '.join(unknown)} on your account. Your travellers are "
                         + ", ".join(f"{t['firstName']} {t['lastName']} ({i})" for i, t in travellers.items())
                         + ". Add a traveller first."}
    if len(set(wanted)) != len(wanted):
        return {}, {"error": "The same traveller is named twice."}
    groups = {i: age_group(travellers[i]["dateOfBirth"], flight["date"]) for i in wanted}
    adults = sum(1 for g in groups.values() if g == ADULT)
    if not adults:
        return {}, {"error": "Every booking needs an adult (16 or over) travelling."}
    if sum(1 for g in groups.values() if g == INFANT) > adults:
        return {}, {"error": "Each infant travels on an adult's lap, so a booking can't have more infants than adults."}

    bookings = bookings_of(caller_id)
    for booking in bookings:
        if booking["flightNumber"] == number:
            return {}, {"error": f"You already have booking {booking['bookingReference']} on {number}."}
    if len(bookings) >= MAX_BOOKINGS:
        return {}, {"error": f"You already have {MAX_BOOKINGS} bookings, the most you can hold at a time. "
                         "Cancel one first."}
    seated = [i for i in wanted if groups[i] != INFANT]
    seats = {i: booked_seat(caller_id, number, i) for i in seated}
    if (event or {}).get("seat"):
        if len(seated) != 1:
            return {}, {"error": "A seat can be chosen when booking for one traveller. Book first, then change "
                             "each traveller's seat."}
        seat, problem = _seat(event)
        if problem:
            return {}, problem
        seats[seated[0]] = seat
    passengers = [{"travellerId": i, "seat": seats.get(i, "")} for i in wanted]
    return {"flightNumber": number, "fare": fare, "travellerIds": wanted, "passengers": passengers,
            "travellers": travellers}, None


def _quote_args(event: dict) -> dict:
    """The arguments a quote keeps, to plan the booking again when it's confirmed."""
    return {k: str(event[k]) for k in ("flightNumber", "fare", "travellerIds", "seat") if (event or {}).get(k)}


def _quote_booking(caller_id: str, event: dict) -> dict:
    """Works out a booking and keeps it as the caller's quote for QUOTE_MINUTES. Books nothing."""
    plan, problem = _plan_booking(caller_id, event)
    if problem:
        return problem
    quote = "Q" + _reference(secrets.randbits(48))[2:]
    now = int(time.time())
    # One quote per caller: a new one replaces the last
    _bookings_table().put_item(Item={
        "callerId": caller_id, "bookingReference": QUOTE_KEY, "quoteReference": quote,
        "quote": _quote_args(event), "quotedAt": now, "changedAt": now, "ttl": now + QUOTE_MINUTES * 60,
    })
    metrics.add_metric("ExampleAirlineQuoted", MetricUnit.Count, 1)
    shown = _booking(quote, plan["flightNumber"], plan["passengers"], plan["fare"], "Quoted", plan["travellers"])
    shown.pop("bookingReference")
    return {"quoteReference": quote, **shown, "status": "Quoted, not booked",
            "note": f"Nothing is booked yet. Show the customer this quote, with each traveller and the total, "
                    f"and ask them to confirm. When they say yes, call confirm_booking. The quote lasts "
                    f"{QUOTE_MINUTES} minutes. {NO_PAYMENT}"}


def _confirm_booking(caller_id: str, event: dict) -> dict:
    """Books the caller's quote exactly as it was quoted, checking the rules again first."""
    item = _bookings_table().get_item(Key={"callerId": caller_id, "bookingReference": QUOTE_KEY}).get("Item")
    if not item or int(item.get("ttl", 0)) <= int(time.time()):
        return {"error": "There's no quote to confirm: quotes last "
                         f"{QUOTE_MINUTES} minutes. Quote the booking again and ask the customer to confirm it."}
    given = str((event or {}).get("quoteReference") or "").strip().upper()
    if given and given != item["quoteReference"]:
        return {"error": f"Quote {given} has been replaced by quote {item['quoteReference']}. Show the customer "
                         "the latest quote and ask them to confirm it."}
    plan, problem = _plan_booking(caller_id, item.get("quote") or {})
    if problem:
        return problem
    # Deleted only if it's still this quote, so a booking is made from it once
    try:
        _bookings_table().delete_item(Key={"callerId": caller_id, "bookingReference": QUOTE_KEY},
                                      ConditionExpression=Attr("quoteReference").eq(item["quoteReference"]))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        return {"error": "That quote has already been booked or replaced. Check the customer's bookings."}
    return _book(caller_id, plan)


def _book(caller_id: str, plan: dict) -> dict:
    number, fare, wanted = plan["flightNumber"], plan["fare"], plan["travellerIds"]
    passengers, travellers = plan["passengers"], plan["travellers"]
    reference = _reference(secrets.randbits(48))
    now = int(time.time())
    _bookings_table().put_item(Item={
        "callerId": caller_id, "bookingReference": reference, "flightNumber": number, "fare": fare,
        "passengers": passengers, "bookingStatus": "Confirmed", "bookedAt": now, **_expiry(),
    }, ConditionExpression="attribute_not_exists(bookingReference)")
    metrics.add_metric("ExampleAirlineBooked", MetricUnit.Count, 1)
    result = {**_booking(reference, number, passengers, fare, "Confirmed", travellers), "status": "Booked",
              "note": NO_PAYMENT}
    needed = [f"{travellers[i]['firstName']} {travellers[i]['lastName']}" for i in wanted
              if not travellers[i].get("passportEndsWith")]
    if needed:
        result["passportDetailsNeeded"] = {"travellers": needed, "how": PASSPORT_AT_CHECK_IN}
    return result


def _cancel_booking(caller_id: str, event: dict) -> dict:
    booking, problem = _own_booking(caller_id, event)
    if problem or booking is None:
        return problem or {}
    _keep(caller_id, booking["bookingReference"], bookingStatus=CANCELLED)
    metrics.add_metric("ExampleAirlineBookingCancelled", MetricUnit.Count, 1)
    return {"bookingReference": booking["bookingReference"], "flightNumber": booking["flightNumber"],
            "status": "Booking cancelled", "note": NO_PAYMENT}


# ── Handler ───────────────────────────────────────────────────────────────────

def _tool_name(context: LambdaContext) -> str:
    """The tool the Gateway called, without its target prefix ("<target>___<tool>")."""
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    return str(custom.get("bedrockAgentCoreToolName", "")).split("___")[-1]


USER_TOOLS = ("get_my_bookings", "get_booking", "change_seat", "quote_booking", "confirm_booking", "cancel_booking",
              "get_my_travellers", "add_traveller", "remove_traveller", "update_my_details", "delete_my_details")


def _for_the_user(tool: str, event: dict, context: LambdaContext) -> dict:
    # Who the user is comes only from the signed assertion: a user, customer or
    # name in the arguments is ignored
    # This example accepts an assertion for any use case. A production tool whose
    # target other use cases could be given passes the ones it serves, so it refuses
    # the rest: verified_caller(context, use_case_ids=["my-use-case"])
    caller = verified_caller(context)
    if not caller:
        metrics.add_metric("ExampleAirlineToolRefused", MetricUnit.Count, 1)
        return {"error": "I can't tell who you are, so I can't look at your bookings."}
    caller_id = caller["callerId"]
    if tool == "get_my_bookings":
        return {"bookings": bookings_of(caller_id)}
    if tool == "get_booking":
        booking, problem = _own_booking(caller_id, event)
        return problem or booking or {}
    tools = {"change_seat": _change_seat, "quote_booking": _quote_booking, "confirm_booking": _confirm_booking,
             "cancel_booking": _cancel_booking,
             "add_traveller": _add_traveller, "remove_traveller": _remove_traveller,
             "update_my_details": _update_my_details}
    if tool in tools:
        return tools[tool](caller_id, event)
    if tool == "get_my_travellers":
        return _get_my_travellers(caller_id)
    return _delete_my_details(caller_id)


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics
def handler(event: dict, context: LambdaContext) -> dict:
    # The Gateway passes the tool's arguments as the event, and its name in the
    # context. Names and dates of birth in the arguments are never logged
    tool = _tool_name(context)
    logger.append_keys(tool=tool)
    metrics.add_metric("ExampleAirlineToolCalled", MetricUnit.Count, 1)
    result = _call(tool, event, context)
    # Which tool an agent called, to follow a conversation: the argument names,
    # and only the values that can't hold personal details
    arguments = event if isinstance(event, dict) else {}
    logger.info("airline_tool_called", extra={
        "arguments": sorted(arguments),
        **{k: arguments[k] for k in ("flightNumber", "fare", "travellerIds", "bookingReference", "quoteReference")
           if k in arguments},
        "refused": isinstance(result, dict) and "error" in result,
    })
    return result


def _call(tool: str, event: dict, context: LambdaContext) -> dict:
    if tool == "get_flight_status":
        return _flight_status(event)
    if tool == "list_flights":
        return _list_flights()
    if tool in USER_TOOLS:
        return _for_the_user(tool, event, context)
    return {"error": f"Unknown tool {tool or '(none)'}"}
