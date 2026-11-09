"""Smoke: the Strands agent on AgentCore Runtime answers (smoke test guide, step 9)."""

import pytest


@pytest.mark.agentcore
def test_strands_agent_on_agentcore_answers(api, test_use_cases, test_documents):
    result = api.ask("system-test-agent", "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result
    assert "340" in result["answer"]
