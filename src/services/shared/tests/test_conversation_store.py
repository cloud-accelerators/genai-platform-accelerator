"""Unit tests for ConversationStore in shared utils."""

import os
from unittest.mock import MagicMock, patch

os.environ.setdefault("CONVERSATION_TABLE",          "accelerator-conversations")
os.environ.setdefault("EMBEDDING_MODEL_ID",          "amazon.titan-embed-text-v2:0")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",     "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE","GenAIAccelerator")

def test_session_id_deterministic():
    from utils import ConversationStore
    sid1 = ConversationStore.session_id_for("user123", "hr-assistant")
    sid2 = ConversationStore.session_id_for("user123", "hr-assistant")
    assert sid1 == sid2

def test_session_id_user_isolated():
    from utils import ConversationStore
    sid1 = ConversationStore.session_id_for("user-A", "hr-assistant")
    sid2 = ConversationStore.session_id_for("user-B", "hr-assistant")
    assert sid1 != sid2

def test_session_id_use_case_isolated():
    from utils import ConversationStore
    sid1 = ConversationStore.session_id_for("user123", "hr-assistant")
    sid2 = ConversationStore.session_id_for("user123", "contract-review")
    assert sid1 != sid2

def test_session_id_length():
    from utils import ConversationStore
    sid = ConversationStore.session_id_for("u", "uc")
    assert len(sid) == 32

def test_get_history_empty():
    from utils import ConversationStore
    mock_table = MagicMock()
    mock_table.query.return_value = {"Items": []}
    with patch("utils.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        store   = ConversationStore("session-x", max_turns=20)
        history = store.get_history()
    assert history == []

def test_get_history_formats_correctly():
    from utils import ConversationStore
    mock_table = MagicMock()
    mock_table.query.return_value = {"Items": [
        {"sessionId": "s", "turnIndex": 0, "role": "user",      "content": "Hello"},
        {"sessionId": "s", "turnIndex": 1, "role": "assistant",  "content": "Hi!"},
    ]}
    with patch("utils.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        store   = ConversationStore("s", max_turns=20)
        history = store.get_history()
    assert len(history) == 2
    assert history[0]["role"] == "user"
    assert history[0]["content"] == [{"text": "Hello"}]
    assert history[1]["role"] == "assistant"
