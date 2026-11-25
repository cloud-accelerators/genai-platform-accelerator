"""Example use cases: the UseCases stack registers one per runtime (README "Try the example use cases")."""

import pytest
from conftest import has_example

pytestmark = pytest.mark.example_use_cases

EXAMPLES = {"hr-assistant": "simple-rag", "research-assistant": "strands",
            "hr-summarizer": "simple-rag", "hr-policy-with-summary": "pipeline",
            "general-assistant": "strands", "hr-policy-agent": "managed-agent",
            "it-service-desk": "managed-agent", "expenses-assistant": "strands",
            "airline-assistant": "strands", "airline-assistant-managed": "managed-agent"}


def test_example_use_cases_are_registered(api, deployment):
    status, body = api.call("GET", "/registry")
    assert status == 200, body
    registered = {u["useCaseId"]: u["runtime"] for u in body.get("useCases", [])}
    # The managed-agent examples are left out of a deployment without the harness,
    # and the expenses assistant without the example MCP server
    expected = {k: v for k, v in EXAMPLES.items() if has_example(deployment.config, k)}
    assert {k: registered.get(k) for k in expected} == expected
