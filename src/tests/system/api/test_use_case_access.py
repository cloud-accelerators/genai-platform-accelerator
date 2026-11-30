"""Use case access: only callers in a use case's allowedGroups may see or ask it (ADR-023).

system-test-restricted is open to the reviewers group only, so the test reviewer
may ask it, while the test member (no groups) and the test user (an administrator,
who gets no bypass) may not. system-test-restricted-pipeline is open to everyone,
but its only step is system-test-restricted, so it's refused to them too.
Only the reviewer's one question uses tokens.
"""

import pytest
from conftest import DATA

RESTRICTED = "system-test-restricted"
RESTRICTED_PIPELINE = "system-test-restricted-pipeline"
QUESTION = "How much is the home office allowance?"


def _listed(client) -> set[str]:
    status, body = client.call("GET", "/registry")
    assert status == 200, body
    return {u["useCaseId"] for u in body["useCases"]}


def test_a_restricted_use_case_is_listed_only_for_its_groups_and_administrators(api, reviewer_api, member_api,
                                                                               test_use_cases):
    assert RESTRICTED in _listed(reviewer_api)
    assert RESTRICTED not in _listed(member_api)
    # Administrators see every use case, to manage it, though they may not ask it
    assert RESTRICTED in _listed(api)
    # An open pipeline is listed for everyone; asking it checks its steps
    assert RESTRICTED_PIPELINE in _listed(member_api)


def test_a_restricted_use_case_isnt_found_by_callers_outside_its_groups(reviewer_api, member_api, test_use_cases):
    status, body = member_api.call("GET", f"/registry/{RESTRICTED}")
    assert status == 404, body
    status, body = reviewer_api.call("GET", f"/registry/{RESTRICTED}")
    assert status == 200, body
    assert "allowedGroups" not in body


@pytest.mark.parametrize("who", ["member_api", "api"])
@pytest.mark.parametrize("use_case", [RESTRICTED, RESTRICTED_PIPELINE])
def test_callers_outside_its_groups_cant_ask_it_administrators_included(request, test_use_cases, who, use_case):
    status, body = request.getfixturevalue(who).call("POST", f"/query?useCaseId={use_case}", {"query": QUESTION})
    assert status == 403, body


def test_a_caller_in_its_groups_gets_an_answer(reviewer_api, test_use_cases, upload_and_ingest):
    # Its own index and document: it can't share system-test's, which everyone may ask
    name = "remote-working-policy.txt"
    records = upload_and_ingest({name: (DATA / "documents" / name, f"documents/{RESTRICTED}/{name}")})
    assert records.get(name, {}).get("status") == "COMPLETE", records
    result = reviewer_api.ask(RESTRICTED, QUESTION)
    assert result["httpStatus"] == 200, result
    assert "340" in result["answer"]


@pytest.mark.parametrize(("change", "message"), [
    ({}, "allowedGroups is required"),
    ({"allowedGroups": ["*", "reviewers"]}, "allowedGroups can't mix"),
    ({"allowedGroups": []}, "allowedGroups must be"),
])
def test_registering_needs_a_clear_answer_to_who_may_ask(api, test_use_cases, change, message):
    status, body = api.call("POST", "/registry",
                            {"useCaseId": "system-test-no-access-given", "runtime": "simple-rag", **change})
    assert status == 400, body
    assert message in body.get("error", ""), body


def test_allowed_groups_cant_be_removed(api, test_use_cases):
    status, body = api.call("PUT", f"/registry/{RESTRICTED}", {"allowedGroups": None})
    assert status == 400, body
    _, use_case = api.call("GET", f"/registry/{RESTRICTED}")
    assert use_case["allowedGroups"] == ["reviewers"]


def test_an_index_cant_be_shared_with_a_use_case_for_other_groups(api, test_use_cases):
    # Either way round, everyone who may ask system-test could read the reviewers' documents
    status, body = api.call("PUT", f"/registry/{RESTRICTED}", {"knowledgeIndexName": "system-test"})
    assert status == 400 and "system-test" in body["error"], body
    status, body = api.call("POST", "/registry", {
        "useCaseId": "system-test-not-shared", "runtime": "simple-rag", "allowedGroups": ["*"],
        "knowledgeIndexName": RESTRICTED})
    assert status == 400 and RESTRICTED in body["error"], body


def test_the_default_index_is_reserved(api, test_use_cases):
    status, body = api.call("POST", "/registry", {
        "useCaseId": "system-test-not-default", "runtime": "simple-rag", "allowedGroups": ["*"],
        "knowledgeIndexName": "accelerator-knowledge"})
    assert status == 400 and "reserved" in body["error"], body
