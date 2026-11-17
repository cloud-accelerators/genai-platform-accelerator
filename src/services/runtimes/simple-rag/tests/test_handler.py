"""Unit tests for Simple RAG Runtime Lambda."""

import os
from unittest.mock import MagicMock, patch


def _ctx():
    return MagicMock()

os.environ.update({
    "BEDROCK_MODEL_ID":            "anthropic.claude-3-5-sonnet-20241022-v2:0",
    "INBOUND_RAG_FN":              "accelerator-inbound-rag",
    "RAG_TOP_K":                   "5",
    "MAX_TOKENS":                  "2048",
    "METRICS_TABLE":               "accelerator-metrics",
    "POWERTOOLS_SERVICE_NAME":     "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE":"GenAIAccelerator",
})

RAG_CHUNKS   = [{"source": "hr-policy-v4.pdf", "text": "Employees get 25 days leave.", "chunkType": "standard"}]
RAG_RESPONSE = {"chunks": RAG_CHUNKS, "sources": ["hr-policy-v4.pdf"]}
MODEL_RESPONSE = {
    "content":    "Employees receive 25 days of annual leave per year.",
    "usage":      {"inputTokens": 100, "outputTokens": 50},
    "modelUsed":  os.environ["BEDROCK_MODEL_ID"],
    "stopReason": "end_turn",
}

def _event(query="What is the policy?", history=None, streaming=False, conn_id=None):
    return {
        "requestId":           "req-abc",
        "query":               query,
        "useCaseConfig":       {"knowledgeIndexName": "hr-knowledge", "systemPrompt": "You are an HR assistant."},
        "activeModel":         os.environ["BEDROCK_MODEL_ID"],
        "guardrailId":         "",
        "conversationHistory": history or [],
        "enableStreaming":      streaming,
        "connectionId":        conn_id,
    }

def test_handler_sends_the_use_case_backend_to_inbound_rag(monkeypatch):
    import handler
    payloads = []
    monkeypatch.setattr("handler._invoke", lambda fn, payload: payloads.append(payload) or RAG_RESPONSE)
    event = _event()
    event["useCaseConfig"]["vectorStoreBackend"] = "bedrock-kb"
    with patch("handler.invoke_model", return_value=MODEL_RESPONSE):
        handler.handler(event, _ctx())
    assert payloads[0]["vectorStoreBackend"] == "bedrock-kb"
    assert payloads[0]["indexName"] == "hr-knowledge"

def test_handler_returns_answer_and_sources(monkeypatch):
    import handler
    monkeypatch.setattr("handler._invoke", lambda fn, payload: RAG_RESPONSE)
    with patch("handler.invoke_model", return_value=MODEL_RESPONSE):
        result = handler.handler(_event(), _ctx())
    assert result["answer"] == MODEL_RESPONSE["content"]
    assert result["sources"] == ["hr-policy-v4.pdf"]
    assert result["inputTokens"] == 100

def test_handler_flags_guardrail_block(monkeypatch):
    import handler
    monkeypatch.setattr("handler._invoke", lambda fn, payload: RAG_RESPONSE)
    blocked = {**MODEL_RESPONSE, "content": "Sorry, I can't help with that.",
               "stopReason": "guardrail_intervened"}
    with patch("handler.invoke_model", return_value=blocked):
        result = handler.handler(_event(), _ctx())
    assert result["guardrailIntervened"] is True
    assert result["answer"] == "Sorry, I can't help with that."

def test_handler_does_not_flag_normal_answer(monkeypatch):
    import handler
    monkeypatch.setattr("handler._invoke", lambda fn, payload: RAG_RESPONSE)
    with patch("handler.invoke_model", return_value=MODEL_RESPONSE):
        result = handler.handler(_event(), _ctx())
    assert result["guardrailIntervened"] is False

def test_handler_returns_error_dict_on_exception(monkeypatch):
    import handler
    monkeypatch.setattr("handler._invoke", MagicMock(side_effect=Exception("RAG failed")))
    result = handler.handler(_event(), _ctx())
    assert "error" in result
    assert result["answer"] == ""

def test_build_context_joins_standard_chunks():
    import handler
    chunks = [
        {"source": "doc-a.pdf", "text": "First paragraph.",  "chunkType": "standard"},
        {"source": "doc-b.pdf", "text": "Second paragraph.", "chunkType": "standard"},
    ]
    context = handler._build_context(chunks)
    assert "First paragraph." in context
    assert "[Source: doc-a.pdf]" in context

def test_build_context_groups_hierarchical_chunks():
    import handler
    chunks = [
        {"source": "doc.pdf", "text": "Parent intro.",   "chunkType": "parent", "parentId": "p-1"},
        {"source": "doc.pdf", "text": "Child detail A.", "chunkType": "child",  "parentId": "p-1"},
        {"source": "doc.pdf", "text": "Child detail B.", "chunkType": "child",  "parentId": "p-1"},
    ]
    context = handler._build_context(chunks)
    assert "Child detail A." in context
    assert "Child detail B." in context

def test_build_context_returns_placeholder_for_empty_chunks():
    import handler
    assert "No relevant documents" in handler._build_context([])

def test_build_messages_appends_query_at_end():
    import handler
    history = [
        {"role": "user",      "content": [{"text": "Previous question"}]},
        {"role": "assistant", "content": [{"text": "Previous answer"}]},
    ]
    messages = handler._build_messages("New question?", "Context text", history)
    assert len(messages) == 3
    assert messages[-1]["role"] == "user"
    context_block, question_block = messages[-1]["content"]
    assert "Context text" in context_block["text"]
    assert "New question?" in question_block["guardContent"]["text"]["text"]

def test_build_messages_guards_only_the_question():
    """The guardrail anonymises PII in guardContent; documents must stay plain text."""
    import handler
    content = handler._build_messages("Who do I ask?", "Contact Jane in Leeds", [])[-1]["content"]
    assert "guardContent" not in content[0]
    assert "Contact Jane in Leeds" in content[0]["text"]
    assert content[1]["guardContent"]["text"]["text"] == "Question: Who do I ask?"

def test_build_messages_keeps_pipeline_step_context_out_of_the_guarded_question():
    # The guardrail's prompt-attack filter blocked step instructions sent as the question
    import handler
    content = handler._build_messages("Can I carry over leave?", "docs", [],
                                      "--- Context from previous steps ---\nDraft\n---")[-1]["content"]
    assert "Context from previous steps" in content[1]["text"]
    assert "guardContent" not in content[1]
    assert content[2]["guardContent"]["text"]["text"] == "Question: Can I carry over leave?"

def test_build_messages_leaves_out_an_empty_documents_block():
    import handler
    content = handler._build_messages("Can I carry over leave?", "", [],
                                      "--- Context from previous steps ---\nDraft\n---")[-1]["content"]
    assert len(content) == 2
    assert "Context documents" not in content[0]["text"]
    assert "Context from previous steps" in content[0]["text"]

def _content_sent(monkeypatch, rag_response, step_context=""):
    """The user message the handler sends to the model."""
    import handler
    captured = {}
    def fake_invoke(**kwargs):
        captured["messages"] = kwargs["messages"]
        return MODEL_RESPONSE
    monkeypatch.setattr("handler._invoke", lambda fn, payload: rag_response)
    event = {**_event(), "stepContext": step_context}
    with patch("handler.invoke_model", side_effect=fake_invoke):
        handler.handler(event, _ctx())
    return " ".join(part.get("text", "") for part in captured["messages"][-1]["content"])

def test_pipeline_step_without_documents_works_from_the_earlier_steps(monkeypatch):
    # "No relevant documents found" next to the draft made a formatting step refuse
    sent = _content_sent(monkeypatch, {"chunks": [], "sources": []},
                         step_context="--- Context from previous steps ---\nDraft answer\n---")
    assert "No relevant documents" not in sent
    assert "Draft answer" in sent

def test_pipeline_step_with_documents_still_gets_them(monkeypatch):
    sent = _content_sent(monkeypatch, RAG_RESPONSE, step_context="--- Context from previous steps ---\nDraft\n---")
    assert "Context documents" in sent and "Draft" in sent

def test_use_case_without_documents_is_still_told_none_were_found(monkeypatch):
    # Outside a pipeline, the placeholder is what makes the model say it doesn't know
    assert "No relevant documents found" in _content_sent(monkeypatch, {"chunks": [], "sources": []})

def test_build_messages_with_no_history():
    import handler
    messages = handler._build_messages("Single question?", "Context", [])
    assert len(messages) == 1

def test_handler_passes_conversation_history_to_model(monkeypatch):
    import handler
    history = [
        {"role": "user",      "content": [{"text": "Prior question"}]},
        {"role": "assistant", "content": [{"text": "Prior answer"}]},
    ]
    captured = {}
    def fake_invoke(**kwargs):
        captured["messages"] = kwargs["messages"]
        return MODEL_RESPONSE
    monkeypatch.setattr("handler._invoke", lambda fn, payload: RAG_RESPONSE)
    with patch("handler.invoke_model", side_effect=fake_invoke):
        handler.handler(_event(history=history), _ctx())
    assert len(captured["messages"]) == 3

def test_handler_uses_sync_path_when_streaming_disabled(monkeypatch):
    import handler
    monkeypatch.setattr("handler._invoke", lambda fn, payload: RAG_RESPONSE)
    with patch("handler.invoke_model", return_value=MODEL_RESPONSE) as mock_sync, \
         patch("handler._stream_response") as mock_stream:
        handler.handler(_event(streaming=False), _ctx())
    mock_sync.assert_called_once()
    mock_stream.assert_not_called()


def test_instructions_explain_the_guardrail_s_privacy_masks(monkeypatch):
    # Without it the model reads {NAME} as an unfilled template and tells the user so
    import handler
    from utils import PRIVACY_MASK_NOTE
    monkeypatch.setattr("handler._invoke", lambda fn, payload: RAG_RESPONSE)
    with patch("handler.invoke_model", return_value=MODEL_RESPONSE) as invoke:
        handler.handler(_event(), _ctx())
    assert invoke.call_args.kwargs["system_prompt"].endswith(PRIVACY_MASK_NOTE)
