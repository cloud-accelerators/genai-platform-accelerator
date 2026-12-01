"""The judge scores answers when it's on, and an answer it didn't score says so.

system-test-no-judge has the judge off and a threshold of 6, above the top score
of 5, so an answer that was judged, or given a made-up score, would be escalated.
The judge's tokens count towards the budgets, with the answer's, and the audit
record keeps the two apart.
"""

from datetime import UTC, datetime

from boto3.dynamodb.conditions import Key

QUESTION = "How much is the home office allowance?"


def test_answer_with_the_judge_on_is_judged_and_its_tokens_count(deployment, api, test_use_cases, test_documents):
    dynamodb = deployment.session.resource("dynamodb")
    budgets = dynamodb.Table(deployment.names.table("cost-budgets"))
    key = {"budgetKey": f"usecase:system-test:{datetime.now(UTC):%Y-%m-%d}"}

    def used() -> int:
        return int(budgets.get_item(Key=key, ConsistentRead=True).get("Item", {}).get("tokensUsed", 0))

    before = used()
    result = api.ask("system-test", QUESTION)
    assert result["httpStatus"] == 200, result
    assert result["judged"] is True
    assert isinstance(result["judgeScore"], int) and 1 <= result["judgeScore"] <= 5, result

    audit = dynamodb.Table(deployment.names.table("metrics"))
    record = audit.query(KeyConditionExpression=Key("pk").eq(f"REQUEST#{result['requestId']}"),
                         ConsistentRead=True)["Items"][0]
    answer = int(record["inputTokens"] + record["outputTokens"])
    judge = int(record["judgeInputTokens"] + record["judgeOutputTokens"])
    assert answer > 0 and judge > 0, (answer, judge)
    assert used() - before == answer + judge


def test_answer_with_the_judge_off_has_no_score_and_isnt_escalated(api, test_use_cases, test_documents):
    result = api.ask("system-test-no-judge", QUESTION)
    assert result["httpStatus"] == 200, result
    assert result["judged"] is False and result["judgeScore"] is None, result
    assert not result.get("escalated"), result
    assert "340" in result["answer"], result["answer"]
