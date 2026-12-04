"""A question must name its use case: there's no built-in default use case.

A question that names no use case, or names `default` when no use case has that
ID, is refused before anything runs, so the test uses no tokens.
"""

import pytest


@pytest.mark.parametrize(("path", "status_code", "error"), [
    ("/query", 400, "useCaseId is required"),
    ("/query?useCaseId=default", 404, "Use case 'default' not found or inactive"),
])
def test_a_question_must_name_a_registered_use_case(api, path, status_code, error):
    status, body = api.call("POST", path, {"query": "What is the leave policy?"})
    assert status == status_code, body
    assert body.get("error") == error, body
