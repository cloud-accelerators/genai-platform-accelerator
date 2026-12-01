"""Unit tests for AgentCoreMemoryStore: keeping use cases and users apart, saving events and erasing a session."""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

ROOT = "/accelerator/users"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("AGENTCORE_MEMORY_NAMESPACE_ROOT", ROOT)
    monkeypatch.setenv("POWERTOOLS_SERVICE_NAME", "accelerator-test")


def _store(client):
    from utils import AgentCoreMemoryStore
    patcher = patch("utils.get_agentcore_client", return_value=client)
    patcher.start()
    return AgentCoreMemoryStore("mem-123"), patcher


def _record(record_id, path):
    return {"memoryRecordId": record_id, "content": {"text": record_id}, "namespaces": [f"{ROOT}/{path}"]}


def _retrieve(records, user_id="user-1", use_case_id="hr-assistant"):
    client = MagicMock()
    client.retrieve_memory_records.return_value = {"memoryRecordSummaries": records}
    store, patcher = _store(client)
    try:
        return store.retrieve_memories(user_id, use_case_id, "holiday"), client
    finally:
        patcher.stop()


def test_retrieves_memories_from_every_session_with_the_use_case():
    memories, client = _retrieve([
        _record("Prefers bullet points", "user-1/use-cases/hr-assistant/s1/preferences/"),
        _record("Works part-time", "user-1/use-cases/hr-assistant/s2/preferences"),
    ])
    assert memories == ["Prefers bullet points", "Works part-time"]
    # namespacePath matches everything below the use case; namespace only one exact namespace
    kwargs = client.retrieve_memory_records.call_args.kwargs
    assert kwargs["namespacePath"] == f"{ROOT}/user-1/use-cases/hr-assistant/"
    assert "namespace" not in kwargs


@pytest.mark.parametrize("path", [
    "user-1/use-cases/legal-assistant/s1/preferences/",   # another use case
    "user-1/use-cases/hr-assistant-2/s1/preferences/",    # one whose ID starts the same
    "user-2/use-cases/hr-assistant/s1/preferences/",      # another user
    "user-1/b/use-cases/hr-assistant/s1/preferences/",    # a user whose ID starts with this one's
    "user-1/s1/preferences/",                             # older, from before use cases were kept apart
    "user-1/hr-assistant/preferences/",                   # older, in a session named after the use case
    "user-1/use-cases/preferences/",                      # older, in a session named use-cases
    "user-1/use-cases/hr-assistant/s1/summaries/",        # another type, which would restate earlier answers
    "user-1/use-cases/hr-assistant/s1/x/preferences/",
])
def test_no_other_memory_is_used_even_if_agentcore_returns_it(path):
    assert _retrieve([_record("private", path)])[0] == []


def test_a_users_memories_are_never_used_for_one_whose_arn_is_the_start_of_theirs():
    arn = "arn:aws:iam::123456789012:user/a"
    theirs = _record("theirs", f"{arn}/b/use-cases/hr-assistant/s1/preferences/")
    mine = _record("mine", f"{arn}/use-cases/hr-assistant/s1/preferences/")
    assert _retrieve([theirs, mine], user_id=arn)[0] == ["mine"]


def test_an_event_says_which_use_case_its_memories_are_for():
    client = MagicMock()
    store, patcher = _store(client)
    try:
        store.store_event("s1", "user-1", "hr-assistant", "Question", "Answer")
    finally:
        patcher.stop()
    # Without it, AgentCore keeps the event but extracts nothing, with no error
    assert client.create_event.call_args.kwargs["extractionConfig"] == {
        "namespaceVariables": {"usecase": "hr-assistant"}}


def test_the_sdk_accepts_the_event():
    """A fake client takes any field; this checks them against the SDK's own definition of the call.

    The SDK is the one installed here, not the boto3 the router and async
    post-processor bundle: a system test checks that one.
    """
    import boto3
    from botocore.config import Config
    from botocore.stub import ANY, Stubber
    client = boto3.client("bedrock-agentcore", region_name="eu-west-1", config=Config(retries={"max_attempts": 0}),
                          aws_access_key_id="test", aws_secret_access_key="test")
    store, patcher = _store(client)
    memory_id = "memory_test-0123456789"
    store._memory_id = memory_id
    try:
        with Stubber(client) as stub, patch("utils.metrics") as metrics:
            stub.add_response("create_event", {"event": {
                "memoryId": memory_id, "actorId": "u", "sessionId": "s", "eventId": "0000001#abcdef01",
                "eventTimestamp": datetime(2026, 12, 1, tzinfo=UTC), "payload": []}},
                {"memoryId": ANY, "actorId": ANY, "sessionId": ANY, "eventTimestamp": ANY, "payload": ANY,
                 "extractionConfig": {"namespaceVariables": {"usecase": "a" * 63}}})
            # The longest use case ID the registry allows
            store.store_event("s1", "arn:aws:iam::123456789012:user/a/b", "a" * 63, "Question", "Answer")
            stub.assert_no_pending_responses()
        metrics.add_metric.assert_not_called()
    finally:
        patcher.stop()


def test_a_failed_save_is_counted_and_never_raised():
    client = MagicMock()
    client.create_event.side_effect = RuntimeError("Unknown parameter: extractionConfig")
    store, patcher = _store(client)
    try:
        with patch("utils.metrics") as metrics:
            store.store_event("s1", "user-1", "hr-assistant", "Question", "Answer")
    finally:
        patcher.stop()
    assert metrics.add_metric.call_args.args[0] == "MemorySaveFailed"


def test_erase_deletes_every_page_of_the_callers_events():
    client = MagicMock()
    client.list_events.side_effect = [
        {"events": [{"eventId": "e1"}, {"eventId": "e2"}], "nextToken": "t"},
        {"events": [{"eventId": "e3"}]},
    ]
    client.list_memory_records.return_value = {"memoryRecordSummaries": []}
    store, patcher = _store(client)
    try:
        result = store.erase_session("sess-9", "user-1")
    finally:
        patcher.stop()
    assert result["events"] == 3
    for call in client.list_events.call_args_list:
        assert call.kwargs["actorId"] == "user-1" and call.kwargs["sessionId"] == "sess-9"
    assert client.list_events.call_args_list[1].kwargs["nextToken"] == "t"
    deleted = [c.kwargs for c in client.delete_event.call_args_list]
    assert [d["eventId"] for d in deleted] == ["e1", "e2", "e3"]
    assert all(d["actorId"] == "user-1" for d in deleted)


def _erase(pages, user_id="user-1", failed=False):
    client = MagicMock()
    client.list_events.return_value = {"events": []}
    client.list_memory_records.side_effect = pages
    client.batch_delete_memory_records.side_effect = lambda memoryId, records: (
        {"successfulRecords": [], "failedRecords": records} if failed
        else {"successfulRecords": records, "failedRecords": []})
    store, patcher = _store(client)
    try:
        return store.erase_session("sess-9", user_id), client
    finally:
        patcher.stop()


def _deleted(client):
    return [r["memoryRecordId"] for c in client.batch_delete_memory_records.call_args_list
            for r in c.kwargs["records"]]


def test_erase_deletes_the_sessions_memories_in_batches_of_100():
    records = [_record(f"r{i}", "user-1/use-cases/hr-assistant/sess-9/preferences/") for i in range(150)]
    result, client = _erase([{"memoryRecordSummaries": records[:100], "nextToken": "t"},
                             {"memoryRecordSummaries": records[100:]}])
    assert result["memories"] == 150
    # Needs no use case, so it also works once the conversation's record is gone
    for call in client.list_memory_records.call_args_list:
        assert call.kwargs["namespacePath"] == f"{ROOT}/user-1/" and "namespace" not in call.kwargs
    assert client.list_memory_records.call_args_list[1].kwargs["nextToken"] == "t"
    assert [len(c.kwargs["records"]) for c in client.batch_delete_memory_records.call_args_list] == [100, 50]


def test_erase_deletes_only_that_sessions_memories_older_ones_included():
    _, client = _erase([{"memoryRecordSummaries": [
        _record("new", "user-1/use-cases/hr-assistant/sess-9/preferences/"),
        _record("older", "user-1/sess-9/preferences/"),
        _record("older-type", "user-1/sess-9/summaries/"),
        _record("other-session", "user-1/use-cases/hr-assistant/sess-8/preferences/"),
        _record("older-other-session", "user-1/sess-8/preferences/"),
        _record("use-case-named-like-it", "user-1/use-cases/sess-9/sess-8/preferences/"),
        _record("other-user", "user-1/b/use-cases/hr-assistant/sess-9/preferences/"),
        _record("older-other-user", "user-1/b/sess-9/preferences/"),
    ]}])
    assert _deleted(client) == ["new", "older", "older-type"]


def test_erase_raises_when_memories_arent_deleted():
    with pytest.raises(RuntimeError, match="didn't delete 1"):
        _erase([{"memoryRecordSummaries": [_record("r1", "user-1/sess-9/preferences/")]}], failed=True)


def test_erase_does_nothing_when_memory_is_off():
    from utils import AgentCoreMemoryStore
    with patch("utils.get_agentcore_client") as get_client:
        assert AgentCoreMemoryStore("").erase_session("sess-9", "user-1") == {"events": 0, "memories": 0}
    get_client.assert_not_called()
