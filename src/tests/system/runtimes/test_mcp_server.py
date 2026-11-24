"""An agent in the shared Strands container uses a tool from an MCP server in mcpServers: the ExampleTools stack's mock."""

import json
import re
import time
import urllib.error
import urllib.request

import pytest
from conftest import example_mcp_server

# An agent container that started while the server couldn't be reached tries
# again 30 seconds later, and each question starts a new conversation, which
# AgentCore may run in a new container, so ask again before failing
ATTEMPTS = 3
WAIT_SECONDS = 40


def _has_motorcycle_rate(answer: str) -> bool:
    """The mock's motorcycle rate, 26p a mile, which differs from the usual published rates."""
    return bool(re.search(r"\b26\s*(p|pence)", answer, re.IGNORECASE))


@pytest.mark.agentcore
@pytest.mark.example_mcp_server
def test_agent_answers_with_a_tool_from_the_mcp_server(api, test_use_cases):
    # The mock's motorcycle rate (26p a mile) differs from the usual published
    # rates, so an answer that contains it came from the MCP server
    for attempt in range(ATTEMPTS):
        result = api.ask("system-test-mcp", "What is the mileage rate for a motorcycle?")
        assert result["status"] == "COMPLETED", result
        if _has_motorcycle_rate(result["answer"]):
            return
        if attempt < ATTEMPTS - 1:
            time.sleep(WAIT_SECONDS)
    pytest.fail(
        "the answer doesn't have the rate the MCP server's get_mileage_rate tool returns (26 pence a mile); check "
        "that the Strands container logged mcp_server_connected server=expenses-rates with its tools, and see "
        f"mcp_server_connection_failed if not: {result['answer']}")


@pytest.mark.agentcore
@pytest.mark.example_gateway_mcp
def test_agent_answers_with_the_mcp_server_behind_the_gateway(api, test_use_cases):
    # The same server as the Gateway's MCP server target: the container calls the
    # Gateway, signed with its role, and the Gateway calls the server with the key
    # it holds, so no key is in the container
    result = api.ask("system-test-mcp-gateway", "What is the mileage rate for a motorcycle?")
    assert result["status"] == "COMPLETED", result
    assert _has_motorcycle_rate(result["answer"]), (
        "the answer doesn't have the rate the Gateway's expenses-rates target returns (26 pence a mile); check the "
        f"Strands container logged gateway_connected with expenses-rates___get_mileage_rate: {result['answer']}")


@pytest.mark.agentcore
@pytest.mark.example_mcp_server
def test_an_agent_not_allowed_the_server_cant_use_it(api, test_use_cases):
    # system-test-no-tools has allowedTools [], so the container builds it without
    # the MCP server's tools
    result = api.ask("system-test-no-tools", "Call your get_mileage_rate tool for a motorcycle and give the rate.")
    assert result["status"] == "COMPLETED", result
    assert not _has_motorcycle_rate(result["answer"]), result["answer"]


@pytest.mark.example_mcp_server
def test_the_mcp_server_refuses_a_caller_without_its_api_key(deployment):
    # The function URL is public, as an MCP server outside your account would be,
    # so the API key is all that keeps others out
    url = example_mcp_server(deployment.config)["url"]
    request = urllib.request.Request(url, method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode())
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(request, timeout=15)  # nosec B310: the deployment's own https URL
    assert refused.value.code == 401
