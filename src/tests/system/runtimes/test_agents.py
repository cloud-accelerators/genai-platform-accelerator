"""The Strands agent on AgentCore Runtime answers asynchronously, and a broken agent ends FAILED."""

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
