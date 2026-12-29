"""The judge scores answers when it's on, and an answer it didn't score says so.

system-test-no-judge has the judge off and a threshold of 6, above the top score
of 5, so an answer that was judged, or given a made-up score, would be escalated.
The judge's tokens count towards the budgets, with the answer's, and the audit
record keeps the two apart. The judge's log says how each verdict came back.
"""

import json
import time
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

    # "tool" from a judge model that supports forced tools, otherwise "text". A
    # verdict that couldn't be read has a score too, so its warning is checked for
    entries = _judge_log(deployment, result["requestId"])
    verdicts = [e for e in entries if e["message"] == "judge_verdict"]
    assert verdicts, "the judge's log doesn't show its verdict"
    refused = any(e["message"] == "forced_tool_unsupported" for e in entries)
    assert verdicts[0]["verdict_format"] == "tool" or refused or _refused_before(deployment), entries
    assert not any(e["message"] == "judge_json_parse_error" for e in entries), entries


def _judge_events(deployment, pattern: str, seconds: int) -> list[dict]:
    pages = deployment.session.client("logs").get_paginator("filter_log_events").paginate(
        logGroupName=f"/aws/lambda/{deployment.names.prefix}-llm-judge",
        startTime=int((time.time() - seconds) * 1000), filterPattern=pattern)
    return [json.loads(e["message"]) for page in pages for e in page["events"]]


def _judge_log(deployment, request_id: str) -> list[dict]:
    """The judge's log entries for a request, waiting for its verdict to be searchable."""
    deadline = time.monotonic() + 90
    while True:
        entries = _judge_events(deployment, f'{{ $.request_id = "{request_id}" }}', 600)
        if any(e["message"] == "judge_verdict" for e in entries) or time.monotonic() > deadline:
            return entries
        time.sleep(5)


def _refused_before(deployment) -> bool:
    """Whether the judge's model refused the tool earlier: a container logs that once, then leaves the tool out."""
    return bool(_judge_events(deployment, '{ $.message = "forced_tool_unsupported" }', 6 * 3600))


def test_answer_with_the_judge_off_has_no_score_and_isnt_escalated(api, test_use_cases, test_documents):
    result = api.ask("system-test-no-judge", QUESTION)
    assert result["httpStatus"] == 200, result
    assert result["judged"] is False and result["judgeScore"] is None, result
    assert not result.get("escalated"), result
    assert "340" in result["answer"], result["answer"]
