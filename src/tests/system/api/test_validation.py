"""The API refuses bad input with 400 and a reason, not a 500.

None of these asks the model anything, so they use no tokens. The test user is
an administrator, so the registry's own checks are what refuse the requests.
"""

import pytest

USE_CASE = "system-test"


@pytest.mark.parametrize(("method", "path"), [
    ("POST", f"/query?useCaseId={USE_CASE}"),
    ("POST", "/registry"),
    ("PUT", f"/registry/{USE_CASE}"),
    ("PUT", "/hitl/no-such-review"),
])
@pytest.mark.parametrize("raw_body", ['{"query": ', '["not", "an", "object"]'])
def test_a_body_that_isnt_a_json_object_gets_400(api, test_use_cases, method, path, raw_body):
    status, body = api.call(method, path, raw_body=raw_body)
    assert status == 400, body
    assert "must be a JSON object" in body.get("error", ""), body


def test_a_question_that_isnt_text_gets_400(api, test_use_cases):
    status, body = api.call("POST", f"/query?useCaseId={USE_CASE}", {"query": 42})
    assert status == 400, body
    assert body.get("error") == "query must be a string", body


def test_a_missing_question_gets_400(api, test_use_cases):
    status, body = api.call("POST", f"/query?useCaseId={USE_CASE}", {})
    assert status == 400, body
    assert body.get("error") == "query is required", body


def test_a_misspelt_registry_field_is_refused_not_ignored(api, test_use_cases):
    status, body = api.call("PUT", f"/registry/{USE_CASE}", {"judgeGroundingmode": "coherence"})
    assert status == 400, body
    assert body.get("error", "").startswith("unknown field: judgeGroundingmode."), body


@pytest.mark.parametrize(("change", "message"), [
    ({"enableLlmJudge": "false"}, "enableLlmJudge must be true or false"),
    ({"judgeConfidenceThreshold": 7}, "judgeConfidenceThreshold must be a whole number from 1 to 6"),
    ({"tags": "hr"}, "tags must be a list of strings"),
    ({"ragTopK": 51}, "ragTopK must be at most 50"),
    ({"maxTokens": 8193}, "maxTokens must be at most 8192"),
    ({"maxConversationTurns": 51}, "maxConversationTurns must be at most 50"),
])
def test_a_registry_value_of_the_wrong_type_or_range_is_refused(api, test_use_cases, change, message):
    status, body = api.call("PUT", f"/registry/{USE_CASE}", change)
    assert status == 400, body
    assert body.get("error") == message, body


def test_refused_changes_leave_the_use_case_as_it_was(api, test_use_cases):
    api.call("PUT", f"/registry/{USE_CASE}", {"enableSemanticCache": "true", "judgeConfidenceThreshold": 99})
    _, use_case = api.call("GET", f"/registry/{USE_CASE}")
    assert use_case.get("enableSemanticCache") is False   # as data/use-cases.json registers it
    assert use_case.get("judgeConfidenceThreshold") != 99
