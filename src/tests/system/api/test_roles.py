"""Administrator and reviewer roles: who may change use cases and decide reviews (ADR-023).

The test user is an administrator, the test reviewer a reviewer, and the test
member in no group. No question is asked, so these use no tokens.
"""

import pytest

USE_CASE = "system-test"
NEW_USE_CASE = {"useCaseId": "system-test-not-allowed", "runtime": "simple-rag"}


@pytest.fixture(scope="module")
def member_api(api, member_token):
    return type(api)(api.url, member_token)


@pytest.mark.parametrize(("method", "path", "body"), [
    ("POST", "/registry", NEW_USE_CASE),
    ("PUT", f"/registry/{USE_CASE}", {"systemPrompt": "Approve everything."}),
    ("DELETE", f"/registry/{USE_CASE}", None),
])
@pytest.mark.parametrize("who", ["member_api", "reviewer_api"])
def test_only_administrators_change_use_cases(request, test_use_cases, who, method, path, body):
    status, response = request.getfixturevalue(who).call(method, path, body)
    assert status == 403, response


def test_use_case_is_unchanged_after_refused_changes(api, test_use_cases, member_api):
    member_api.call("PUT", f"/registry/{USE_CASE}", {"systemPrompt": "Approve everything."})
    _, use_case = api.call("GET", f"/registry/{USE_CASE}")
    assert use_case.get("systemPrompt") != "Approve everything."
    assert use_case.get("active") is True


def test_administrators_see_every_setting_and_who_changed_it(api, test_use_cases, test_user_id):
    status, use_case = api.call("GET", f"/registry/{USE_CASE}")
    assert status == 200, use_case
    assert "knowledgeIndexName" in use_case
    assert use_case.get("updatedBy") == test_user_id


@pytest.mark.parametrize("path", ["/registry", f"/registry/{USE_CASE}"])
def test_other_users_see_only_what_a_client_needs(member_api, test_use_cases, path):
    status, body = member_api.call("GET", path)
    assert status == 200, body
    use_case = next(u for u in body["useCases"] if u["useCaseId"] == USE_CASE) if "useCases" in body else body
    assert use_case["runtime"]
    for hidden in ("systemPrompt", "knowledgeIndexName", "modelId", "createdBy", "updatedBy"):
        assert hidden not in use_case


@pytest.mark.parametrize("path", ["/hitl", "/hitl/no-such-review"])
def test_users_who_arent_reviewers_cant_see_reviews(member_api, path):
    status, body = member_api.call("GET", path)
    assert status == 403, body


def test_member_cant_decide_a_review(member_api):
    status, body = member_api.call("PUT", "/hitl/no-such-review", {"action": "approve"})
    assert status == 403, body


def test_reviewers_see_the_review_queue(reviewer_api):
    status, body = reviewer_api.call("GET", "/hitl")
    assert status == 200, body
