"""The pipeline runtime runs every step and returns the last step's answer."""

import pytest


def test_pipeline_runs_every_step_and_completes(api, test_use_cases, test_documents):
    result = api.ask("system-test-pipeline", "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result
    assert "340" in result["answer"]


@pytest.mark.agentcore
def test_pipeline_step_runs_in_the_strands_container(api, test_use_cases, test_documents):
    # The first step is an agent with no agent Lambda of its own, so it runs in the shared container
    result = api.ask("system-test-agent-pipeline", "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result
    assert "340" in result["answer"]


def test_pipeline_with_an_unregistered_step_is_refused(api):
    status, body = api.call("POST", "/registry", {
        "useCaseId": "system-test-bad-pipeline", "runtime": "pipeline", "allowedGroups": ["*"],
        "pipeline": [{"stepId": "missing", "useCaseId": "system-test-no-such-use-case", "description": "x"}]})
    assert status == 400, body
    assert "isn't registered" in body.get("error", ""), body
