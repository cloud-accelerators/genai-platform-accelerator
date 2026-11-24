"""Unit tests for the example MCP server, including a round trip with the official MCP client."""

import asyncio
import json
from unittest.mock import MagicMock

import pytest

API_KEY = "test-key"


@pytest.fixture()
def mod(monkeypatch):
    monkeypatch.setenv("API_KEY_SECRET_ARN", "arn:aws:secretsmanager:eu-west-1:111111111111:secret:key")
    import handler
    handler._api_key = None
    handler._secrets = MagicMock()
    handler._secrets.get_secret_value.return_value = {"SecretString": API_KEY}
    return handler


def _event(body, method="POST", key=API_KEY):
    headers = {"content-type": "application/json"}
    if key is not None:
        headers["X-Api-Key"] = key
    return {"requestContext": {"http": {"method": method}}, "headers": headers,
            "body": body if isinstance(body, str) else json.dumps(body), "isBase64Encoded": False}


def _rpc(mod, method, params=None, msg_id=1):
    response = mod.handler(_event({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}),
                           MagicMock())
    assert response["statusCode"] == 200
    return json.loads(response["body"])


def _call(mod, name, arguments):
    return _rpc(mod, "tools/call", {"name": name, "arguments": arguments})["result"]


class TestAuth:
    def test_a_missing_key_is_refused(self, mod):
        assert mod.handler(_event({}, key=None), MagicMock())["statusCode"] == 401

    def test_a_wrong_key_is_refused(self, mod):
        assert mod.handler(_event({}, key="nope"), MagicMock())["statusCode"] == 401

    def test_a_bearer_token_is_accepted_as_the_key(self, mod):
        event = _event({"jsonrpc": "2.0", "id": 1, "method": "ping"}, key=None)
        event["headers"]["Authorization"] = f"Bearer {API_KEY}"
        assert mod.handler(event, MagicMock())["statusCode"] == 200

    def test_a_wrong_bearer_token_or_another_scheme_is_refused(self, mod):
        for value in ("Bearer nope", f"Basic {API_KEY}", API_KEY):
            event = _event({}, key=None)
            event["headers"]["Authorization"] = value
            assert mod.handler(event, MagicMock())["statusCode"] == 401, value

    def test_the_key_is_read_once(self, mod):
        _rpc(mod, "ping")
        _rpc(mod, "ping")
        mod._secrets.get_secret_value.assert_called_once()


class TestProtocol:
    def test_initialize_echoes_the_clients_version_and_offers_tools(self, mod):
        result = _rpc(mod, "initialize", {"protocolVersion": "2025-11-25"})["result"]
        assert result["protocolVersion"] == "2025-11-25"
        assert result["capabilities"] == {"tools": {}}
        assert result["serverInfo"]["name"] == "expenses-rates"

    def test_a_notification_is_acknowledged_with_no_body(self, mod):
        response = mod.handler(_event({"jsonrpc": "2.0", "method": "notifications/initialized"}), MagicMock())
        assert response == {"statusCode": 202}

    def test_get_and_delete_are_not_allowed(self, mod):
        assert mod.handler(_event("", method="GET"), MagicMock())["statusCode"] == 405
        assert mod.handler(_event("", method="DELETE"), MagicMock())["statusCode"] == 405

    def test_tools_list_names_the_three_tools(self, mod):
        tools = _rpc(mod, "tools/list")["result"]["tools"]
        assert [t["name"] for t in tools] == ["get_daily_allowance", "convert_currency", "get_mileage_rate"]

    def test_an_unknown_method_is_a_json_rpc_error(self, mod):
        assert _rpc(mod, "resources/list")["error"]["code"] == -32601

    def test_an_unknown_tool_is_a_json_rpc_error(self, mod):
        assert _rpc(mod, "tools/call", {"name": "book_flight"})["error"]["code"] == -32602

    def test_a_body_that_is_not_json_is_a_parse_error(self, mod):
        response = mod.handler(_event("{nope"), MagicMock())
        assert response["statusCode"] == 400
        assert json.loads(response["body"])["error"]["code"] == -32700

    def test_a_base64_body_is_decoded(self, mod):
        import base64
        event = _event(base64.b64encode(json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}).encode()).decode())
        event["isBase64Encoded"] = True
        assert json.loads(mod.handler(event, MagicMock())["body"]) == {"jsonrpc": "2.0", "id": 7, "result": {}}


class TestTools:
    def test_daily_allowance_is_in_the_local_currency(self, mod):
        result = _call(mod, "get_daily_allowance", {"city": "lisbon"})
        assert result["isError"] is False
        assert result["structuredContent"] == {"city": "Lisbon", "dailyAllowance": 87.0, "currency": "EUR"}
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]

    def test_an_unknown_city_is_a_tool_error_naming_the_known_ones(self, mod):
        result = _call(mod, "get_daily_allowance", {"city": "Atlantis"})
        assert result["isError"] is True and "Lisbon" in result["content"][0]["text"]

    def test_convert_currency_uses_the_fixed_rates(self, mod):
        result = _call(mod, "convert_currency", {"amount": 261, "from_currency": "eur", "to_currency": "GBP"})
        assert result["structuredContent"]["converted"] == 208.8
        assert result["structuredContent"]["rate"] == 0.8

    def test_convert_currency_refuses_other_currencies(self, mod):
        assert _call(mod, "convert_currency", {"amount": 1, "from_currency": "JPY", "to_currency": "GBP"})["isError"]

    def test_convert_currency_refuses_an_amount_that_is_not_a_number(self, mod):
        assert _call(mod, "convert_currency", {"amount": "lots", "from_currency": "EUR",
                                               "to_currency": "GBP"})["isError"]

    def test_mileage_rate(self, mod):
        assert _call(mod, "get_mileage_rate", {"vehicle": "Car"})["structuredContent"] == {
            "vehicle": "car", "pencePerMile": 47}

    def test_unknown_vehicle_is_a_tool_error(self, mod):
        assert _call(mod, "get_mileage_rate", {"vehicle": "horse"})["isError"]


def test_the_official_mcp_client_can_initialise_list_and_call(mod):
    """The platform's container uses this client and transport, so this is the protocol check that matters."""
    httpx2 = pytest.importorskip("httpx2")
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    def lambda_url(request):
        event = {"requestContext": {"http": {"method": request.method}},
                 "headers": dict(request.headers), "body": request.content.decode(), "isBase64Encoded": False}
        response = mod.handler(event, MagicMock())
        return httpx2.Response(response["statusCode"], headers=response.get("headers", {}),
                               content=response.get("body", ""))

    async def run():
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda_url), headers={"x-api-key": API_KEY})
        async with streamable_http_client("https://example.lambda-url.eu-west-1.on.aws/", http_client=client) \
                as (read, write, *_), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            called = await session.call_tool("convert_currency",
                                             {"amount": 100, "from_currency": "GBP", "to_currency": "EUR"})
            return [t.name for t in tools.tools], called

    names, called = asyncio.run(run())
    assert names == ["get_daily_allowance", "convert_currency", "get_mileage_rate"]
    assert called.is_error is False
    assert json.loads(called.content[0].text)["converted"] == 125.0


def test_convert_currency_refuses_a_missing_or_true_amount(mod):
    for amount in (None, True):
        assert _call(mod, "convert_currency", {"amount": amount, "from_currency": "EUR",
                                               "to_currency": "GBP"})["isError"]
