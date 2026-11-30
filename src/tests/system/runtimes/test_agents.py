"""The Strands agent on AgentCore Runtime answers asynchronously and follows up from the conversation, and a broken agent ends FAILED."""

import uuid

import pytest


@pytest.mark.agentcore
def test_strands_agent_on_agentcore_answers(api, test_use_cases, test_documents):
    result = api.ask("system-test-agent", "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result
    assert "340" in result["answer"]


def test_agent_whose_lambda_is_missing_ends_failed_not_running(api, test_use_cases):
    # A failed agent run must be recorded as FAILED, not left showing RUNNING
    result = api.ask("system-test-broken-agent", "Hello?", timeout=180)
    assert result["status"] == "FAILED", result
    # The caller gets the request ID to quote, and nothing about what went wrong
    assert result["requestId"] in result["error"], result
    assert not any(detail in result["error"] for detail in ("arn:", "strands", "Lambda", "adapter")), result


@pytest.mark.agentcore
def test_strands_agent_follows_up_from_the_conversation(api, test_use_cases):
    # The second question can only be answered from the first: the agent must
    # start from the conversation's earlier turns
    session_id = uuid.uuid4().hex
    first = api.ask("system-test-agent-chat", "Please remember the code word heron-42. Reply OK.",
                    session_id=session_id)
    assert first["status"] == "COMPLETED", first
    second = api.ask("system-test-agent-chat", "What code word did I ask you to remember?", session_id=session_id)
    assert second["status"] == "COMPLETED", second
    assert "heron-42" in second["answer"].lower(), second["answer"]
