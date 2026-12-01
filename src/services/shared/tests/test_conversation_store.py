"""Unit tests for ConversationStore in shared utils."""

import os
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("CONVERSATION_TABLE",          "accelerator-conversations")
os.environ.setdefault("EMBEDDING_MODEL_ID",          "amazon.titan-embed-text-v2:0")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",     "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE","GenAIAccelerator")
os.environ.setdefault("AWS_DEFAULT_REGION",          "eu-west-1")


@pytest.fixture
def table():
    """The conversations table, as Foundation creates it, with the byUser index."""
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="eu-west-1")
        t = ddb.create_table(
            TableName=os.environ["CONVERSATION_TABLE"],
            KeySchema=[{"AttributeName": "sessionId", "KeyType": "HASH"},
                       {"AttributeName": "turnIndex", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "sessionId", "AttributeType": "S"},
                                  {"AttributeName": "turnIndex", "AttributeType": "N"},
                                  {"AttributeName": "userId", "AttributeType": "S"},
                                  {"AttributeName": "updatedAt", "AttributeType": "S"}],
            GlobalSecondaryIndexes=[{
                "IndexName": "byUser",
                "KeySchema": [{"AttributeName": "userId", "KeyType": "HASH"},
                              {"AttributeName": "updatedAt", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "ALL"},
            }],
            BillingMode="PAY_PER_REQUEST",
        )
        with patch("utils.get_dynamodb_resource", return_value=ddb):
            yield t


def _record(table, session_id):
    return table.get_item(Key={"sessionId": session_id, "turnIndex": -1}).get("Item")


# ── Session IDs and owners ────────────────────────────────────────────────────

def test_new_session_ids_differ():
    from utils import ConversationStore
    assert ConversationStore.new_session_id() != ConversationStore.new_session_id()


def test_new_session_ids_pass_the_session_id_check():
    from utils import SESSION_ID_PATTERN, ConversationStore
    assert SESSION_ID_PATTERN.match(ConversationStore.new_session_id())


@pytest.mark.parametrize("session_id", ["", "-starts-with-hyphen", "has space", "a" * 65, "semi;colon"])
def test_session_id_check_refuses(session_id):
    from utils import SESSION_ID_PATTERN
    assert not SESSION_ID_PATTERN.match(session_id)


def test_claim_makes_the_caller_the_owner(table):
    from utils import ConversationStore
    record = ConversationStore("s-1").claim("user-a", "hr-assistant", "  How   many days\nleave? ")
    assert record["userId"] == "user-a"
    stored = _record(table, "s-1")
    assert stored["useCaseId"] == "hr-assistant"
    assert stored["title"] == "How many days leave?"


def test_claim_keeps_the_first_owner(table):
    from utils import ConversationStore
    ConversationStore("s-1").claim("user-a", "hr-assistant", "Q")
    record = ConversationStore("s-1").claim("user-b", "it-helpdesk", "Q")
    assert record["userId"] == "user-a"
    assert record["useCaseId"] == "hr-assistant"


def test_title_is_cut_short(table):
    from utils import SESSION_TITLE_CHARS, ConversationStore
    ConversationStore("s-1").claim("user-a", "hr-assistant", "x" * 500)
    assert len(_record(table, "s-1")["title"]) == SESSION_TITLE_CHARS


# ── Turns ─────────────────────────────────────────────────────────────────────

def test_get_history_empty(table):
    from utils import ConversationStore
    assert ConversationStore("s-x").get_history() == []


def test_history_leaves_out_the_session_record(table):
    from utils import ConversationStore
    store = ConversationStore("s-1")
    store.claim("user-a", "hr-assistant", "Hello")
    store.append("user", "Hello")
    store.append("assistant", "Hi!")
    assert store.get_history() == [
        {"role": "user", "content": [{"text": "Hello"}]},
        {"role": "assistant", "content": [{"text": "Hi!"}]},
    ]
    assert [t["content"] for t in store.turns()] == ["Hello", "Hi!"]


def test_pruning_keeps_the_newest_turns_in_order(table):
    from utils import ConversationStore
    store = ConversationStore("s-1", max_turns=2)
    store.claim("user-a", "hr-assistant", "q0")
    for i in range(4):
        store.append("user", f"q{i}")
        store.append("assistant", f"a{i}")
    # Two turns kept, the newest, none overwritten
    assert [t["content"] for t in store.turns()] == ["q2", "a2", "q3", "a3"]
    assert _record(table, "s-1") is not None


def test_append_marks_the_session_as_just_used(table):
    from utils import ConversationStore
    store = ConversationStore("s-1")
    store.claim("user-a", "hr-assistant", "Q")
    table.update_item(Key={"sessionId": "s-1", "turnIndex": -1},
                      UpdateExpression="SET updatedAt = :u, #t = :t",
                      ExpressionAttributeNames={"#t": "ttl"},
                      ExpressionAttributeValues={":u": "2000-01-01T00:00:00+00:00", ":t": 1})
    store.append("user", "Q")
    record = _record(table, "s-1")
    assert record["updatedAt"] > "2000-01-01T00:00:00+00:00"
    assert record["ttl"] > 1


def test_append_without_a_session_record_doesnt_make_one(table):
    from utils import ConversationStore
    ConversationStore("s-1").append("user", "Q")
    assert _record(table, "s-1") is None


def test_clear_deletes_the_turns_and_the_record(table):
    from utils import ConversationStore
    store = ConversationStore("s-1")
    store.claim("user-a", "hr-assistant", "Q")
    store.append("user", "Q")
    store.append("assistant", "A")
    store.clear()
    assert table.scan()["Items"] == []


# ── Listing ───────────────────────────────────────────────────────────────────

def test_list_for_returns_only_the_callers_sessions_newest_first(table):
    from utils import ConversationStore
    for sid, user in (("s-1", "user-a"), ("s-2", "user-b"), ("s-3", "user-a")):
        store = ConversationStore(sid)
        store.claim(user, "hr-assistant", sid)
        store.append("user", sid)
    assert [s["sessionId"] for s in ConversationStore.list_for("user-a")] == ["s-3", "s-1"]


# ── Reviews ───────────────────────────────────────────────────────────────────

def _waiting(store):
    from utils import ESCALATED_ANSWER
    store.claim("user-a", "hr-assistant", "Q")
    store.append("user", "Q")
    store.append("assistant", ESCALATED_ANSWER, {"requestId": "req-1", "review": "PENDING"})


def test_turns_show_an_answer_waiting_for_review(table):
    from utils import ConversationStore
    store = ConversationStore("s-1")
    _waiting(store)
    answer = store.turns()[1]
    assert answer["requestId"] == "req-1" and answer["review"] == "PENDING"
    assert "reviewerNotes" not in answer


def test_an_approved_answer_replaces_the_one_waiting(table):
    from utils import ConversationStore
    store = ConversationStore("s-1")
    _waiting(store)
    assert store.record_review("req-1", "APPROVED", "25 days.", "Checked the handbook") is True
    answer = store.turns()[1]
    assert answer["content"] == "25 days."
    assert answer["review"] == "APPROVED" and answer["reviewerNotes"] == "Checked the handbook"
    assert answer["reviewedAt"]
    # Later questions see the approved answer
    assert store.get_history()[1]["content"] == [{"text": "25 days."}]


def test_a_rejected_answer_says_it_couldnt_be_confirmed(table):
    from utils import REJECTED_ANSWER, ConversationStore
    store = ConversationStore("s-1")
    _waiting(store)
    assert store.record_review("req-1", "REJECTED", notes="Out of scope") is True
    answer = store.turns()[1]
    assert answer["content"] == REJECTED_ANSWER
    assert answer["review"] == "REJECTED" and answer["reviewerNotes"] == "Out of scope"


def test_a_review_of_an_answer_no_longer_kept_changes_nothing(table):
    from utils import ConversationStore
    store = ConversationStore("s-1")
    _waiting(store)
    assert store.record_review("req-other", "APPROVED", "x") is False
    assert store.turns()[1]["review"] == "PENDING"


# ── Saving a turn ─────────────────────────────────────────────────────────────

class _Memory:
    """An AgentCore Memory store that records the events it's given."""
    def __init__(self):
        self.events = []

    def is_enabled(self):
        return True

    def store_event(self, *args):
        self.events.append(args)


def test_save_turn_adds_the_question_and_answer(table):
    from utils import ConversationStore, save_turn
    store = ConversationStore("s-1")
    store.claim("user-1", "hr-assistant", "How many days leave?")
    memory = _Memory()
    save_turn(store, memory, "s-1", "user-1", "hr-assistant", "How many days leave?", "25 days.", "req-1")
    assert [t["content"] for t in store.turns()] == ["How many days leave?", "25 days."]
    assert memory.events == [("s-1", "user-1", "hr-assistant", "How many days leave?", "25 days.")]


def test_a_late_answer_after_the_conversation_was_deleted_isnt_saved(table):
    from utils import ConversationStore, save_turn
    store = ConversationStore("s-1")
    store.claim("user-1", "hr-assistant", "How many days leave?")
    store.clear()   # DELETE /sessions/s-1 while an agent was still answering
    memory = _Memory()
    save_turn(store, memory, "s-1", "user-1", "hr-assistant", "How many days leave?", "25 days.", "req-1")
    assert store.turns() == []
    assert _record(table, "s-1") is None
    assert memory.events == []
