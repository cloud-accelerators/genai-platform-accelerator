"""
Example Gateway Tool Lambda — the example AgentCore Gateway's Lambda tools.

Created by the ExampleTools stack, for dev and test deployments, which registers
it as two Lambda targets of the example Gateway. With agentcoreGatewayId set to
that Gateway, agents get its tools like those of any Gateway, so this shows, and
lets the system tests check, an agent using a Gateway tool:

- `get_office_hours` (target office-hours): the same answer for everyone. The
  hours are fixed and deliberately unusual, so an answer that contains them can
  only have come from this tool, not from the model's own knowledge.
- `get_my_staff_number` (target staff-records): an answer for the signed-in user
  only. It reads who that is from the caller assertion the platform signs for
  each agent run (ADR-025), checked by verified_caller(), never from its
  arguments, and refuses without one. The number is made from the caller's ID,
  so a test can work out the right one, and no one else's.
"""

import hashlib
import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import logger, metrics, tracer, verified_caller

OFFICE_HOURS = {
    "hr-helpdesk": "Monday to Thursday, 07:45 to 16:15. Closed on Fridays.",
    "it-service-desk": "Every day, 06:10 to 22:50.",
}


def _tool_name(context: LambdaContext) -> str:
    """The tool the Gateway called, without its target prefix ("<target>___<tool>")."""
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    return str(custom.get("bedrockAgentCoreToolName", "")).split("___")[-1]


def staff_number(caller_id: str) -> str:
    """The example staff number of a caller: made from their ID, so the same caller always gets the same one."""
    return "S-" + hashlib.sha256(caller_id.encode()).hexdigest()[:6].upper()


def _office_hours(event: dict) -> dict:
    office = str((event or {}).get("office") or "hr-helpdesk").lower()
    logger.append_keys(office=office)
    hours = OFFICE_HOURS.get(office)
    if not hours:
        return {"office": office, "error": f"Unknown office. Known offices: {', '.join(OFFICE_HOURS)}"}
    return {"office": office, "hours": hours}


def _my_staff_number(context: LambdaContext) -> dict:
    # Whose number comes only from the signed assertion: anything in the
    # arguments, such as a name or ID the user claimed, is ignored
    # This example accepts an assertion for any use case. A production tool whose
    # target other use cases could be given passes the ones it serves, so it refuses
    # the rest: verified_caller(context, use_case_ids=["my-use-case"])
    caller = verified_caller(context)
    if not caller:
        metrics.add_metric("ExampleGatewayToolRefused", MetricUnit.Count, 1)
        return {"error": "I can't tell who you are, so I can't look up your staff number."}
    return {"staffNumber": staff_number(caller["callerId"])}


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics
def handler(event: dict, context: LambdaContext) -> dict:
    # The Gateway passes the tool's arguments as the event, and its name in the context
    tool = _tool_name(context)
    logger.append_keys(tool=tool)
    metrics.add_metric("ExampleGatewayToolCalled", MetricUnit.Count, 1)
    if tool == "get_my_staff_number":
        return _my_staff_number(context)
    return _office_hours(event)
