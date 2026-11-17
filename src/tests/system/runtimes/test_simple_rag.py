"""The simple-rag runtime answers from its documents, lists its sources, and says when they don't cover a question."""

import pytest

QUESTION = "How much is the home office allowance, and how do I claim it?"
# Ways a model says the documents don't cover a question
NOT_IN_DOCUMENTS = ("don't have", "do not have", "not contain", "doesn't contain", "does not contain",
                    "don't contain", "don't include", "doesn't include",
                    "no information", "not mentioned", "not covered", "doesn't mention", "does not mention",
                    "unable to find", "couldn't find", "could not find", "not in the", "no details")


@pytest.fixture(scope="module")
def allowance(api, test_use_cases, test_documents):
    return api.ask("system-test", QUESTION)


def test_answers_from_the_use_case_documents(allowance):
    assert allowance["httpStatus"] == 200, allowance
    assert "340" in allowance["answer"]


def test_answer_lists_its_sources(allowance):
    assert any("remote-working-policy" in s for s in allowance.get("sources", [])), allowance.get("sources")


def test_says_so_when_documents_dont_cover_the_question(api, test_use_cases, test_documents):
    result = api.ask("system-test", "What is the company car allowance?")
    assert result["httpStatus"] == 200, result
    assert any(p in result["answer"].lower() for p in NOT_IN_DOCUMENTS), result["answer"]
