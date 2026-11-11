"""Example use cases: the UseCases stack registers one per runtime (README "Try the example use cases")."""

import pytest

pytestmark = pytest.mark.example_use_cases

EXAMPLES = {"hr-assistant": "simple-rag", "research-assistant": "strands",
            "hr-summarizer": "simple-rag", "hr-policy-with-summary": "pipeline",
            "general-assistant": "strands"}


def test_example_use_cases_are_registered(api):
    status, body = api.call("GET", "/registry")
    assert status == 200, body
    registered = {u["useCaseId"]: u["runtime"] for u in body.get("useCases", [])}
    assert {k: registered.get(k) for k in EXAMPLES} == EXAMPLES
