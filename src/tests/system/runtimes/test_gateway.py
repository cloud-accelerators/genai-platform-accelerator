"""An agent in the shared Strands container uses a tool from an AgentCore Gateway."""

import re

import pytest


@pytest.mark.agentcore
@pytest.mark.example_gateway
def test_agent_answers_with_a_tool_from_the_example_gateway(api, test_use_cases):
    # The example Gateway's get_office_hours tool returns hours the model can't
    # know, so an answer that contains them came from the Gateway
    result = api.ask("system-test-gateway", "When is the HR helpdesk open?")
    assert result["status"] == "COMPLETED", result
    answer = result["answer"]
    assert re.search(r"0?7[:.]45", answer) and re.search(r"16[:.]15|4[:.]15", answer), (
        "the answer doesn't have the hours the Gateway tool returns (Monday to Thursday, "
        f"07:45 to 16:15); check the Strands container logged gateway_connected: {answer}")
