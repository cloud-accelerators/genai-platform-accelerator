"""
Example Gateway Tool Lambda — the get_office_hours tool behind the example AgentCore Gateway.

Created only with exampleGateway: true, for dev and test deployments. The
Orchestration stack registers it as a Lambda target of the example Gateway, and
the shared Strands container gives the Gateway's tools to its agents, so this
shows, and lets the system tests check, an agent using a Gateway tool.

The hours are fixed and deliberately unusual, so an answer that contains them
can only have come from this tool, not from the model's own knowledge.
"""

import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import logger, metrics, tracer

OFFICE_HOURS = {
    "hr-helpdesk": "Monday to Thursday, 07:45 to 16:15. Closed on Fridays.",
    "it-service-desk": "Every day, 06:10 to 22:50.",
}


def _tool_name(context: LambdaContext) -> str:
    """The tool the Gateway called, without its target prefix ("<target>___<tool>")."""
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    return str(custom.get("bedrockAgentCoreToolName", "")).split("___")[-1]


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics
def handler(event: dict, context: LambdaContext) -> dict:
    # The Gateway passes the tool's arguments as the event
    office = str((event or {}).get("office") or "hr-helpdesk").lower()
    logger.append_keys(tool=_tool_name(context), office=office)
    metrics.add_metric("ExampleGatewayToolCalled", MetricUnit.Count, 1)

    hours = OFFICE_HOURS.get(office)
    if not hours:
        return {"office": office, "error": f"Unknown office. Known offices: {', '.join(OFFICE_HOURS)}"}
    return {"office": office, "hours": hours}
