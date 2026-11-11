"""Unit tests for AgentCoreMemoryStore: where memories are read from, and erasing a session."""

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


def test_retrieves_memories_from_every_session_of_the_user():
    client = MagicMock()
    client.retrieve_memory_records.return_value = {"memoryRecordSummaries": [
        {"content": {"text": "Prefers bullet points"}, "namespaces": [f"{ROOT}/user-1/sess-1/preferences/"]}]}
    store, patcher = _store(client)
    try:
        assert store.retrieve_memories("user-1", "holiday") == ["Prefers bullet points"]
    finally:
        patcher.stop()
    # namespacePath matches everything below the user; namespace only one exact namespace
    assert client.retrieve_memory_records.call_args.kwargs["namespacePath"] == f"{ROOT}/user-1/"
    assert "namespace" not in client.retrieve_memory_records.call_args.kwargs


def test_only_preferences_are_passed_on():
    # Summaries and facts filed before extraction was limited to preferences restate
    # earlier answers, so they mustn't reach a runtime in place of the documents
    client = MagicMock()
    client.retrieve_memory_records.return_value = {"memoryRecordSummaries": [
        {"content": {"text": "Works part-time"}, "namespaces": [f"{ROOT}/user-1/s1/preferences/"]},
        {"content": {"text": "The allowance is 340 pounds"}, "namespaces": [f"{ROOT}/user-1/s1/summaries/"]},
        {"content": {"text": "Allowance claimed via portal"}, "namespaces": [f"{ROOT}/user-1/s2/knowledge/"]},
    ]}
    store, patcher = _store(client)
    try:
        assert store.retrieve_memories("user-1", "allowance") == ["Works part-time"]
    finally:
        patcher.stop()


def test_session_namespace_sits_under_the_user():
    from utils import AgentCoreMemoryStore
    assert AgentCoreMemoryStore.session_namespace("user-1", "sess-9") == f"{ROOT}/user-1/sess-9/"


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


def test_erase_deletes_the_sessions_memories_in_batches_of_100():
    client = MagicMock()
    client.list_events.return_value = {"events": []}
    client.list_memory_records.side_effect = [
        {"memoryRecordSummaries": [{"memoryRecordId": f"r{i}"} for i in range(100)], "nextToken": "t"},
        {"memoryRecordSummaries": [{"memoryRecordId": f"r{i}"} for i in range(100, 150)]},
    ]
    client.batch_delete_memory_records.side_effect = lambda memoryId, records: {
        "successfulRecords": [{"memoryRecordId": r["memoryRecordId"]} for r in records], "failedRecords": []}
    store, patcher = _store(client)
    try:
        result = store.erase_session("sess-9", "user-1")
    finally:
        patcher.stop()
    assert result["memories"] == 150
    assert client.list_memory_records.call_args_list[0].kwargs["namespacePath"] == f"{ROOT}/user-1/sess-9/"
    assert "namespace" not in client.list_memory_records.call_args_list[0].kwargs
    assert [len(c.kwargs["records"]) for c in client.batch_delete_memory_records.call_args_list] == [100, 50]


def test_erase_raises_when_memories_arent_deleted():
    client = MagicMock()
    client.list_events.return_value = {"events": []}
    client.list_memory_records.return_value = {"memoryRecordSummaries": [{"memoryRecordId": "r1"}]}
    client.batch_delete_memory_records.return_value = {
        "successfulRecords": [], "failedRecords": [{"memoryRecordId": "r1", "errorMessage": "throttled"}]}
    store, patcher = _store(client)
    try:
        with pytest.raises(RuntimeError, match="didn't delete 1"):
            store.erase_session("sess-9", "user-1")
    finally:
        patcher.stop()


def test_erase_does_nothing_when_memory_is_off():
    from utils import AgentCoreMemoryStore
    with patch("utils.get_agentcore_client") as get_client:
        assert AgentCoreMemoryStore("").erase_session("sess-9", "user-1") == {"events": 0, "memories": 0}
    get_client.assert_not_called()
