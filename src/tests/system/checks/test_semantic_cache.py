"""A repeated question is answered from the semantic cache, which finds it through its index."""

import json

from conftest import asked_twice, semantic_cache_on

USE_CASE = "system-test-no-judge"
QUESTION = "How much is the home office allowance?"


def test_the_index_is_ready_and_holds_no_questions_or_answers(deployment):
    table = deployment.session.client("dynamodb").describe_table(
        TableName=deployment.names.table("semantic-cache"))["Table"]
    index = next(i for i in table.get("GlobalSecondaryIndexes", []) if i["IndexName"] == "byNamespace")
    assert index["IndexStatus"] == "ACTIVE"
    assert [k["AttributeName"] for k in index["KeySchema"]] == ["namespace", "ttl"]
    assert index["Projection"]["ProjectionType"] == "INCLUDE"
    assert set(index["Projection"]["NonKeyAttributes"]) == {"vector", "embeddingModel"}


def test_a_repeated_question_is_answered_from_its_own_use_cases_cache(deployment, api, test_use_cases,
                                                                      test_documents):
    # Judge off, so the first answer is always cached
    with semantic_cache_on(api, USE_CASE):
        first, second = asked_twice(api, USE_CASE, QUESTION)
    assert first["httpStatus"] == second["httpStatus"] == 200, (first, second)
    assert second.get("cached") is True, "the answer wasn't found in the cache; check the semantic-cache Lambda's log"
    assert second["answer"] == first["answer"]

    # Lookups alone from here, so no model answers
    def found(namespace: str) -> bool:
        response = deployment.session.client("lambda").invoke(
            FunctionName=f"{deployment.names.prefix}-semantic-cache",
            Payload=json.dumps({"action": "lookup", "query": QUESTION, "namespace": namespace}).encode())
        result = json.loads(response["Payload"].read())
        assert "FunctionError" not in response, result
        return result["hit"]

    assert found(USE_CASE)
    assert not found("system-test-no-such-use-case")
