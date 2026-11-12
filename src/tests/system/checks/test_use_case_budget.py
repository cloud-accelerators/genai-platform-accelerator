"""A use case's own daily token budget, set through the registry, refuses questions once used up."""


def test_a_use_case_budget_set_through_the_registry_refuses_questions_once_used(api, test_use_cases):
    # system-test-budget has a daily budget of 1 token, so the first answer uses it up.
    # A run earlier the same day has already used it, so the first question may be refused too.
    refusals = []
    for _ in range(2):
        status, body = api.call("POST", "/query?useCaseId=system-test-budget",
                                {"query": "What is two plus two?"}, budget_refusal_expected=True)
        if status == 429:
            refusals.append(body)
            break
        assert status == 200, (status, body)
    assert refusals, "the use case's 1-token daily budget never refused a question"
    assert "system-test-budget" in refusals[0].get("error", ""), refusals[0]
