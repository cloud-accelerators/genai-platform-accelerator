"""The judge scores answers when it's on, and an answer it didn't score says so.

system-test-no-judge has the judge off and a threshold of 6, above the top score
of 5, so an answer that was judged, or given a made-up score, would be escalated.
"""

QUESTION = "How much is the home office allowance?"


def test_answer_with_the_judge_on_is_judged(api, test_use_cases, test_documents):
    result = api.ask("system-test", QUESTION)
    assert result["httpStatus"] == 200, result
    assert result["judged"] is True
    assert isinstance(result["judgeScore"], int) and 1 <= result["judgeScore"] <= 5, result


def test_answer_with_the_judge_off_has_no_score_and_isnt_escalated(api, test_use_cases, test_documents):
    result = api.ask("system-test-no-judge", QUESTION)
    assert result["httpStatus"] == 200, result
    assert result["judged"] is False and result["judgeScore"] is None, result
    assert not result.get("escalated"), result
    assert "340" in result["answer"], result["answer"]
