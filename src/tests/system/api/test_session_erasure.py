"""Erasing a session deletes its conversation turns and the caller's AgentCore Memory events.

Memories AgentCore extracts from the events take a few minutes to appear, so
this test checks the events; unit tests cover deleting extracted memories.
"""

import time
import uuid

import pytest
from boto3.dynamodb.conditions import Key

QUESTION = "How much is the home office allowance?"


@pytest.fixture(scope="module")
def memory_id(deployment) -> str:
    memory = deployment.outputs.get("AgentCoreMemoryId")
    if not memory:
        pytest.skip("this deployment has no AgentCore Memory")
    return memory


def _events(deployment, memory_id: str, user_id: str, session_id: str) -> list[dict]:
    client = deployment.session.client("bedrock-agentcore")
    return client.list_events(memoryId=memory_id, actorId=user_id, sessionId=session_id).get("events", [])


def _turns(deployment, session_id: str) -> list[dict]:
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("conversations"))
    return table.query(KeyConditionExpression=Key("sessionId").eq(session_id)).get("Items", [])


def test_erasing_a_session_deletes_its_turns_and_memory_events(api, deployment, test_use_cases, test_documents,
                                                               memory_id, test_user_id):
    session_id = uuid.uuid4().hex
    answer = api.ask("system-test", QUESTION, session_id=session_id)
    assert answer["httpStatus"] == 200, answer

    deadline = time.monotonic() + 30
    while not _events(deployment, memory_id, test_user_id, session_id) and time.monotonic() < deadline:
        time.sleep(3)
    assert _events(deployment, memory_id, test_user_id, session_id), "the turn wasn't saved to AgentCore Memory"
    assert _turns(deployment, session_id), "the turn wasn't saved to the conversation"

    status, body = api.call("DELETE", f"/sessions/{session_id}")
    assert status == 200, body
    assert body["deleted"] is True and body["memoryEventsDeleted"] >= 1, body

    assert _events(deployment, memory_id, test_user_id, session_id) == []
    assert _turns(deployment, session_id) == []


def test_erasing_a_session_that_has_nothing_succeeds(api, test_use_cases):
    status, body = api.call("DELETE", f"/sessions/{uuid.uuid4().hex}")
    assert status == 200, body
    assert body["memoryEventsDeleted"] == 0 and body["memoriesDeleted"] == 0, body
