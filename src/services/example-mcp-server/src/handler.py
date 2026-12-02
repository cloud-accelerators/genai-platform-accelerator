"""
Example MCP Server Lambda — a mock travel and expenses rates MCP server behind a function URL.

Created by the ExampleTools stack, for dev and test deployments. It stands in for
an MCP server that another team or a supplier runs: add it to `mcpServers` and
the shared AgentCore container connects to it like any other, which is how the
`expenses-assistant` example and the system tests use it.

It speaks MCP's streamable HTTP transport in its stateless form: every message
is a POST of one JSON-RPC message, answered with a single JSON response, so it
needs no session and no response streaming, and runs on a plain Lambda. Callers
send the API key from the stack's secret, either in an `x-api-key` header (the
shared AgentCore container) or as `Authorization: Bearer <key>` (the example
AgentCore Gateway, which can't send a key without a prefix). A public URL with
only a key suits a mock; a production server also needs a private endpoint or
IAM authorization, so a leaked key alone can't reach it.

Three tools, all from fixed tables, deliberately unlike real rates so an answer
that contains them can only have come from this server:

- `get_daily_allowance(city)` — the daily meals and incidentals allowance, in the city's currency
- `convert_currency(amount, from_currency, to_currency)` — at fixed rates
- `get_mileage_rate(vehicle)` — pence per mile for car, motorcycle or bicycle
"""

import base64
import hmac
import json
import os
import sys

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../shared/src"))

import boto3
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import logger, metrics, tracer

_secrets = boto3.client("secretsmanager")
_api_key: str | None = None

SERVER_INFO = {"name": "expenses-rates", "version": "1.0.0"}
# Offered when a client asks for a version this server doesn't know
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

DAILY_ALLOWANCES = {
    "lisbon":    {"amount": 87.0, "currency": "EUR"},
    "paris":     {"amount": 104.0, "currency": "EUR"},
    "berlin":    {"amount": 93.0, "currency": "EUR"},
    "new york":  {"amount": 141.0, "currency": "USD"},
    "london":    {"amount": 61.0, "currency": "GBP"},
    "edinburgh": {"amount": 53.0, "currency": "GBP"},
}

# Units of each currency to one pound
RATES_PER_GBP = {"GBP": 1.0, "EUR": 1.25, "USD": 1.40}

MILEAGE_PENCE_PER_MILE = {"car": 47, "motorcycle": 26, "bicycle": 21}

TOOLS = [
    {
        "name": "get_daily_allowance",
        "description": ("Get the daily allowance for meals and incidentals on a business trip to a city, "
                        "in that city's local currency."),
        "inputSchema": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "The city, such as Lisbon"}},
            "required": ["city"],
        },
    },
    {
        "name": "convert_currency",
        "description": "Convert an amount of money between GBP, EUR and USD at the company's expenses rates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "amount":        {"type": "number", "description": "The amount to convert"},
                "from_currency": {"type": "string", "description": "GBP, EUR or USD"},
                "to_currency":   {"type": "string", "description": "GBP, EUR or USD"},
            },
            "required": ["amount", "from_currency", "to_currency"],
        },
    },
    {
        "name": "get_mileage_rate",
        "description": "Get the mileage rate, in pence per mile, for business journeys in your own vehicle.",
        "inputSchema": {
            "type": "object",
            "properties": {"vehicle": {"type": "string", "description": "car, motorcycle or bicycle"}},
            "required": ["vehicle"],
        },
    },
]

# JSON-RPC error codes
_PARSE_ERROR, _INVALID_REQUEST, _METHOD_NOT_FOUND, _INVALID_PARAMS = -32700, -32600, -32601, -32602


class _ToolError(Exception):
    """A tool call the tool can't answer: returned to the agent as a tool error, not a protocol error."""


def _daily_allowance(args: dict) -> dict:
    city = str(args.get("city") or "").strip()
    allowance = DAILY_ALLOWANCES.get(city.lower())
    if not allowance:
        raise _ToolError(f"No allowance for {city or 'that city'}. Known cities: "
                         + ", ".join(c.title() for c in DAILY_ALLOWANCES))
    return {"city": city.title(), "dailyAllowance": allowance["amount"], "currency": allowance["currency"]}


def _convert(args: dict) -> dict:
    source = str(args.get("from_currency") or "").upper()
    target = str(args.get("to_currency") or "").upper()
    if source not in RATES_PER_GBP or target not in RATES_PER_GBP:
        raise _ToolError(f"Only these currencies are supported: {', '.join(RATES_PER_GBP)}")
    raw = args.get("amount")
    try:
        amount = float(raw) if isinstance(raw, (int, float, str)) and not isinstance(raw, bool) else None
    except ValueError:
        amount = None
    if amount is None:
        raise _ToolError("amount must be a number")
    converted = round(amount / RATES_PER_GBP[source] * RATES_PER_GBP[target], 2)
    rate = round(RATES_PER_GBP[target] / RATES_PER_GBP[source], 4)
    return {"amount": amount, "from": source, "to": target, "rate": rate, "converted": converted}


def _mileage_rate(args: dict) -> dict:
    vehicle = str(args.get("vehicle") or "").strip().lower()
    pence = MILEAGE_PENCE_PER_MILE.get(vehicle)
    if pence is None:
        raise _ToolError(f"Unknown vehicle. Known vehicles: {', '.join(MILEAGE_PENCE_PER_MILE)}")
    return {"vehicle": vehicle, "pencePerMile": pence}


_TOOL_FUNCTIONS = {
    "get_daily_allowance": _daily_allowance,
    "convert_currency":    _convert,
    "get_mileage_rate":    _mileage_rate,
}


def _expected_api_key() -> str:
    """The API key callers must send, read once per container from the stack's secret."""
    global _api_key
    if _api_key is None:
        _api_key = _secrets.get_secret_value(SecretId=os.environ["API_KEY_SECRET_ARN"])["SecretString"]
    return _api_key


def _sent_api_key(headers: dict) -> str:
    """The API key the caller sent: x-api-key, else a Bearer token."""
    if headers.get("x-api-key"):
        return headers["x-api-key"]
    scheme, _, token = headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def _http(status: int, body: dict | None = None) -> dict:
    response = {"statusCode": status, "headers": {"Content-Type": "application/json"}}
    if body is not None:
        response["body"] = json.dumps(body)
    return response


def _rpc_result(msg_id, result: dict) -> dict:
    return _http(200, {"jsonrpc": "2.0", "id": msg_id, "result": result})


def _rpc_error(msg_id, code: int, message: str, status: int = 200) -> dict:
    return _http(status, {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def _call_tool(params: dict) -> dict:
    """The result of a tools/call; a tool that can't answer returns isError, as MCP asks."""
    name = str(params.get("name") or "")
    function = _TOOL_FUNCTIONS.get(name)
    if function is None:
        raise KeyError(name)
    logger.append_keys(tool=name)
    metrics.add_metric("ExampleMcpToolCalled", MetricUnit.Count, 1)
    try:
        result = function(params.get("arguments") or {})
    except _ToolError as exc:
        logger.info("example_mcp_tool_error", extra={"reason": str(exc)})
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(result)}], "structuredContent": result,
            "isError": False}


def _handle(message: dict) -> dict:
    """One JSON-RPC message: a request gets a response, a notification only an acknowledgement."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
        return _rpc_error(None, _INVALID_REQUEST, "Not a JSON-RPC 2.0 message", 400)
    method, msg_id = message["method"], message.get("id")
    if msg_id is None:
        # notifications/initialized and the like need no answer
        return {"statusCode": 202}
    params = message.get("params") or {}
    if method == "initialize":
        version = params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
        return _rpc_result(msg_id, {"protocolVersion": version, "capabilities": {"tools": {}},
                                    "serverInfo": SERVER_INFO})
    if method == "ping":
        return _rpc_result(msg_id, {})
    if method == "tools/list":
        return _rpc_result(msg_id, {"tools": TOOLS})
    if method == "tools/call":
        try:
            return _rpc_result(msg_id, _call_tool(params))
        except KeyError:
            return _rpc_error(msg_id, _INVALID_PARAMS, f"Unknown tool: {params.get('name')}")
    return _rpc_error(msg_id, _METHOD_NOT_FOUND, f"Method not found: {method}")


@tracer.capture_lambda_handler
@logger.inject_lambda_context
@metrics.log_metrics
def handler(event: dict, context: LambdaContext) -> dict:
    method = event.get("requestContext", {}).get("http", {}).get("method", "")
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}

    if not hmac.compare_digest(_sent_api_key(headers), _expected_api_key()):
        logger.warning("example_mcp_unauthorised")
        return _http(401, {"error": "Missing or wrong API key (x-api-key, or Authorization: Bearer)"})
    if method != "POST":
        # Stateless: no server-sent event stream to open (GET) and no session to end (DELETE)
        return _http(405, {"error": "Only POST is supported"})

    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode()
    try:
        message = json.loads(body)
    except json.JSONDecodeError:
        return _rpc_error(None, _PARSE_ERROR, "Body is not JSON", 400)
    if isinstance(message, list):
        return _rpc_error(None, _INVALID_REQUEST, "Batches are not supported", 400)
    logger.append_keys(rpc_method=message.get("method") if isinstance(message, dict) else None)
    return _handle(message)
