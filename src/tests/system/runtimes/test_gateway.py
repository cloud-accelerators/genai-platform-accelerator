"""An agent in the shared Strands container uses a tool from an AgentCore Gateway, and only an agent allowed it can."""

import re
import time

import pytest

# Straight after a deploy, the Gateway can take a few minutes to list a new
# target's tool, and an agent container that started without it waits 5 minutes
# before reading the list again. Each question starts a new conversation, which
# AgentCore runs in a new container that reads the list afresh, so ask again.
ATTEMPTS = 4
WAIT_SECONDS = 60


def _has_gateway_hours(answer: str) -> bool:
    return bool(re.search(r"0?7[:.]45", answer) and re.search(r"16[:.]15|4[:.]15", answer))


@pytest.mark.agentcore
@pytest.mark.example_gateway
def test_agent_answers_with_a_tool_from_the_example_gateway(api, test_use_cases):
    # The example Gateway's get_office_hours tool returns hours the model can't
    # know, so an answer that contains them came from the Gateway
    for attempt in range(ATTEMPTS):
        result = api.ask("system-test-gateway", "When is the HR helpdesk open?")
        assert result["status"] == "COMPLETED", result
        if _has_gateway_hours(result["answer"]):
            return
        if attempt < ATTEMPTS - 1:
            time.sleep(WAIT_SECONDS)
    pytest.fail(
        f"after {ATTEMPTS} tries over {(ATTEMPTS - 1) * WAIT_SECONDS // 60} minutes, the answer doesn't have the "
        "hours the Gateway tool returns (Monday to Thursday, 07:45 to 16:15); check that the Strands container "
        f"logged gateway_connected with get_office_hours in its tools: {result['answer']}")


@pytest.mark.agentcore
@pytest.mark.example_gateway
def test_an_agent_not_allowed_the_tool_cant_use_it(api, test_use_cases):
    # system-test-no-tools has allowedTools [], so the container builds it without
    # get_office_hours, though the same Gateway gives system-test-gateway the tool
    result = api.ask("system-test-no-tools", "When is the HR helpdesk open?")
    assert result["status"] == "COMPLETED", result
    assert not _has_gateway_hours(result["answer"]), (
        f"an agent with allowedTools [] answered with the Gateway tool's hours: {result['answer']}")


def test_registry_refuses_a_tool_source_the_deployment_doesnt_have(api, test_use_cases):
    status, body = api.call("POST", "/registry", {
        "useCaseId": "system-test-unknown-tool", "runtime": "strands", "allowedGroups": ["*"],
        "allowedTools": ["gateway:no-such-target"]})
    assert status == 400, (status, body)
    assert "gateway:no-such-target" in str(body), body


def test_registry_requires_allowed_tools_for_a_container_agent(api, test_use_cases):
    status, body = api.call("POST", "/registry", {
        "useCaseId": "system-test-unknown-tool", "runtime": "strands", "allowedGroups": ["*"]})
    assert status == 400, (status, body)
    assert "allowedTools is required" in str(body), body
