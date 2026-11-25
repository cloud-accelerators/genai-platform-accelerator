"""
Airline Tools Lambda — example airline tools behind the example AgentCore Gateway.

Created by the UseCases stack with the ExampleGatewayTool construct, which adds
it to the deployment's Gateway (agentcoreGatewayId) as the target flight-status.
The airline is made up, and its flights' times and gates are deliberately
unusual, so an answer that has them can only have come from this tool:

- `get_flight_status(flightNumber)`: the same answer for everyone.
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import logger, metrics, tracer

FLIGHTS = {
    "EX101": {"from": "London Heathrow", "to": "Lisbon", "scheduled": "07:40",
              "status": "Delayed", "expected": "09:15", "gate": "B32"},
    "EX202": {"from": "Lisbon", "to": "London Heathrow", "scheduled": "13:05",
              "status": "On time", "expected": "13:05", "gate": "14"},
    "EX303": {"from": "London Heathrow", "to": "Edinburgh", "scheduled": "18:20",
              "status": "Cancelled"},
}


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
    return {"error": f"Unknown tool {tool or '(none)'}"}
