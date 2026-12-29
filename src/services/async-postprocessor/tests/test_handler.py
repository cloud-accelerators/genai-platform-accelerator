"""Unit tests for async-postprocessor — judge, HITL, cache, WebSocket push."""

import json
import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.update({
    "ASYNC_RESULTS_TABLE":        "accelerator-async-results",
    "METRICS_TABLE":              "accelerator-metrics",
    "COST_BUDGET_TABLE":          "accelerator-cost-budgets",
    "CONVERSATION_TABLE":         "accelerator-conversations",
    "LLM_JUDGE_FN":               "accelerator-llm-judge",
    "SEMANTIC_CACHE_FN":          "accelerator-semantic-cache",
    "HITL_SFN_ARN":               "arn:aws:states:eu-west-1:123456789012:stateMachine:hitl",
    "WS_CALLBACK_URL":            "https://ws.execute-api.eu-west-1.amazonaws.com/prod",
    "MAX_CONVERSATION_TURNS":     "20",
    "POWERTOOLS_SERVICE_NAME":    "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
})


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-async-postprocessor"
    ctx.function_memory_size = 512
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-1:123456789012:function:test"
    return ctx


def _base_event(**overrides):
    event = {
        "requestId":              "req-001",
        "query":                  "What is the parental leave policy?",
        "userId":                 "user-123",
        "useCaseId":              "hr-assistant",
        "runtime":                "strands",
        "sessionId":              "session-abc",
        "connectionId":           None,
        "useCaseConfig":          {},
        "startedAt":              "2026-07-15T10:00:00Z",
        "judgeConfidenceThreshold": 3,
        "enableLlmJudge":         True,
        "enableHitlEscalation":   True,
        "enableSemanticCache":    True,
        "enableConversationMemory": True,
        "similarityThreshold":    0.92,
        "useCache":               False,
        "activeModel":            "anthropic.claude-3-5-sonnet-20241022-v2:0",
        "runtimeResult": {
            "answer":       "You get 26 weeks.",
            "sources":      ["s3://bucket/policy.pdf"],
            "chunks":       [{"text": "26 weeks paid leave", "source": "s3://bucket/policy.pdf"}],
            "steps":        [{"tool": "search_knowledge_base", "input": {"query": "parental leave"}}],
            "inputTokens":  100,
            "outputTokens": 50,
        },
    }
    event.update(overrides)
    return event


def _judge_pass():
    return {"score": 5, "reasoning": "Grounded and accurate."}


def _judge_fail():
    return {"score": 1, "reasoning": "Answer is not supported by the sources."}


# ── Happy path ────────────────────────────────────────────────────────────────

def test_successful_completion_writes_ddb_and_returns_completed(monkeypatch):
    import handler
    monkeypatch.setattr("handler._invoke", lambda fn, p: _judge_pass())
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        result = handler.handler(_base_event(), _ctx())

    assert result["status"] == "COMPLETED"
    assert result["requestId"] == "req-001"
    mock_db.return_value.Table.return_value.put_item.assert_called_once()
    # Only who asked can poll for it
    item = mock_db.return_value.Table.return_value.put_item.call_args.kwargs["Item"]
    assert item["userId"] == "user-123"


def test_judge_gets_the_use_case_index_and_backend(monkeypatch):
    # The judge needs them to scope Knowledge Base grounding to this use case
    import handler
    payloads = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: payloads.append(p) or _judge_pass())
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        handler.handler(_base_event(useCaseConfig={"knowledgeIndexName": "hr-index",
                                                   "vectorStoreBackend": "bedrock-kb"}), _ctx())

    judge_payload = next(p for p in payloads if "contextChunks" in p)
    assert judge_payload["knowledgeIndexName"] == "hr-index"
    assert judge_payload["vectorStoreBackend"] == "bedrock-kb"


def test_judge_gets_the_judge_models_the_router_sent(monkeypatch):
    import handler
    payloads = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: payloads.append(p) or _judge_pass())
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        handler.handler(_base_event(judgeModel="judge-a", judgeFallbackModel="judge-b"), _ctx())

    judge_payload = next(p for p in payloads if "contextChunks" in p)
    assert (judge_payload["judgeModel"], judge_payload["judgeFallbackModel"]) == ("judge-a", "judge-b")


def test_runtime_error_writes_failed_and_returns_failed(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    event = _base_event(runtimeResult={"error": "Agent timed out", "answer": "",
                                        "sources": [], "chunks": []})
    with patch("handler.get_dynamodb_resource") as mock_db, patch("handler.count_platform_wide") as count:
        result = handler.handler(event, _ctx())

    assert result["status"] == "FAILED"
    # Counted where its alarm looks, apart from the use case's other metrics
    count.assert_called_once_with("AsyncAgentFailed")
    item = mock_db.return_value.Table.return_value.put_item.call_args[1]["Item"]
    assert item["status"] == "FAILED"
    # The runtime's own error goes to the log; the caller gets the ID to quote
    assert "Agent timed out" not in item["error"]
    assert item["requestId"] in item["error"]
    assert item["userId"] == "user-123"
    # It didn't say which tools it had called, so one may have made a change
    from utils import UNFINISHED_ERROR
    assert item["error"].startswith(UNFINISHED_ERROR)


def test_a_failed_runs_reported_tokens_count(monkeypatch):
    import handler
    enforcer = MagicMock()
    monkeypatch.setattr("handler._cost_enforcer", enforcer)
    event = _base_event(runtimeResult={"error": "failed", "answer": "", "inputTokens": 30, "outputTokens": 4})
    with patch("handler.get_dynamodb_resource"):
        assert handler.handler(event, _ctx())["status"] == "FAILED"
    enforcer.record_usage.assert_called_once_with("user-123", 34, event["useCaseId"])


def test_a_crashed_runs_tokens_are_recorded_before_the_execution_fails(monkeypatch):
    import handler
    enforcer = MagicMock()
    monkeypatch.setattr("handler._cost_enforcer", enforcer)
    event = _base_event(runtimeResult={
        "error": "detail", "crashed": True, "answer": "", "inputTokens": 30, "outputTokens": 4})
    with patch("handler.get_dynamodb_resource") as mock_db, pytest.raises(handler.AgentRunCrashedError) as exc:
        handler.handler(event, _ctx())
    enforcer.record_usage.assert_called_once_with("user-123", 34, event["useCaseId"])
    # The state machine's failure handler writes the result and tells the user
    mock_db.return_value.Table.return_value.put_item.assert_not_called()
    assert "detail" not in str(exc.value)


@pytest.mark.parametrize(("sent", "kept"), [({"maxConversationTurns": 40}, 40), ({}, 20)])
def test_the_conversation_keeps_the_use_cases_turns(monkeypatch, sent, kept):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setattr("handler._invoke", lambda fn, p: {"score": 5, "reasoning": "ok"})
    event = _base_event(sessionId="s1", enableConversationMemory=True, **sent)
    with patch("handler.get_dynamodb_resource"), patch("handler.write_audit_record"), \
         patch("handler.ConversationStore") as store, patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        handler.handler(event, _ctx())
    assert store.call_args.kwargs["max_turns"] == kept


def test_the_judges_tokens_count_and_are_audited_separately(monkeypatch):
    import handler
    enforcer = MagicMock()
    monkeypatch.setattr("handler._cost_enforcer", enforcer)
    monkeypatch.setattr("handler._invoke", lambda fn, p: {
        "score": 5, "reasoning": "ok", "inputTokens": 100, "outputTokens": 50}
        if "contextChunks" in p else {})
    event = _base_event()
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record") as audit, \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        handler.handler(event, _ctx())
    runtime = event["runtimeResult"]
    answer_tokens = runtime.get("inputTokens", 0) + runtime.get("outputTokens", 0)
    assert [c.args[1] for c in enforcer.record_usage.call_args_list] == [answer_tokens, 150]
    record = audit.call_args.args[0]
    assert (record["judgeInputTokens"], record["judgeOutputTokens"]) == (100, 50)
    assert record["inputTokens"] == runtime.get("inputTokens", 0)


def test_a_failure_the_user_must_act_on_is_shown_by_polling_and_push(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setenv("WS_CALLBACK_URL", "https://ws.example")
    pushed = []
    monkeypatch.setattr("handler._push_ws_result", lambda connection, url, payload: pushed.append(payload))
    event = _base_event(connectionId="c1", runtimeResult={
        "error": "detail", "userError": "An action may already have been made.", "answer": ""})
    with patch("handler.get_dynamodb_resource") as mock_db:
        handler.handler(event, _ctx())
    item = mock_db.return_value.Table.return_value.put_item.call_args[1]["Item"]
    assert item["error"] == pushed[0]["error"] == "An action may already have been made."


# ── HITL escalation ───────────────────────────────────────────────────────────

def test_low_judge_score_triggers_hitl_escalation(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setattr("handler._invoke", lambda fn, p: _judge_fail())
    mock_sfn = MagicMock()
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.get_sfn_client", return_value=mock_sfn), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        result = handler.handler(_base_event(), _ctx())

    assert result["status"] == "ESCALATED"
    mock_sfn.start_execution.assert_called_once()
    sfn_input = json.loads(mock_sfn.start_execution.call_args[1]["input"])
    assert sfn_input["requestId"] == "req-001"
    assert sfn_input["sessionId"] == "session-abc"
    assert sfn_input["judgeScore"] == 1


def test_metrics_are_per_use_case(monkeypatch):
    """The platform-wide escalation count comes from quality-exception alone."""
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setattr("handler._invoke", lambda fn, p: _judge_fail())
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.get_sfn_client"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem, \
         patch.object(handler.metrics, "add_dimension") as add_dimension:
        mock_mem.return_value.is_enabled.return_value = False
        handler.handler(_base_event(), _ctx())

    add_dimension.assert_called_once_with(name="UseCaseId", value="hr-assistant")


def test_escalated_request_is_audited(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setattr("handler._invoke", lambda fn, p: _judge_fail())
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record") as mock_audit, \
         patch("handler.get_sfn_client", return_value=MagicMock()), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        handler.handler(_base_event(), _ctx())

    mock_audit.assert_called_once()
    record = mock_audit.call_args[0][0]
    assert record["escalated"] is True
    assert record["requestId"] == "req-001"
    assert record["judgeScore"] == 1


def test_hitl_not_triggered_when_disabled(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setattr("handler._invoke", lambda fn, p: _judge_fail())
    mock_sfn = MagicMock()
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.get_sfn_client", return_value=mock_sfn), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        result = handler.handler(_base_event(enableHitlEscalation=False), _ctx())

    mock_sfn.start_execution.assert_not_called()
    assert result["status"] == "COMPLETED"


# ── WebSocket push ────────────────────────────────────────────────────────────

def test_websocket_push_fires_when_connection_id_present(monkeypatch):
    import handler
    monkeypatch.setattr("handler._invoke", lambda fn, p: _judge_pass())
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    push_calls = []
    monkeypatch.setattr("handler._push_ws_result",
                        lambda conn_id, url, payload: push_calls.append(payload))
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        result = handler.handler(_base_event(connectionId="conn-xyz"), _ctx())

    assert result["status"] == "COMPLETED"
    assert len(push_calls) == 1
    assert push_calls[0]["requestId"] == "req-001"
    assert push_calls[0]["status"] == "COMPLETED"


def test_websocket_push_skipped_when_no_connection_id(monkeypatch):
    import handler
    monkeypatch.setattr("handler._invoke", lambda fn, p: _judge_pass())
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    push_calls = []
    monkeypatch.setattr("handler._push_ws_result",
                        lambda conn_id, url, payload: push_calls.append(payload))
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        result = handler.handler(_base_event(connectionId=None), _ctx())

    assert len(push_calls) == 0
    assert result["status"] == "COMPLETED"


def test_gone_exception_inside_push_ws_result_does_not_propagate(monkeypatch):
    # _push_ws_result catches GoneException internally so the SFN task succeeds.
    # Test the function directly rather than through handler.handler().
    import handler
    gone_exc = Exception("GoneException")
    gone_exc.response = {"Error": {"Code": "GoneException"}}
    mock_client = MagicMock()
    mock_client.post_to_connection.side_effect = gone_exc
    with patch("handler.boto3") as mock_boto3:
        mock_boto3.client.return_value = mock_client
        # Must not raise
        handler._push_ws_result("stale-conn", "https://ws.example.com/prod",
                                {"requestId": "r1", "status": "COMPLETED"})


# ── Judge disabled ────────────────────────────────────────────────────────────

def test_judge_disabled_skips_validation_and_completes(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    invoke_calls = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: invoke_calls.append(fn) or {})
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        result = handler.handler(_base_event(enableLlmJudge=False), _ctx())

    judge_calls = [c for c in invoke_calls if "judge" in c]
    assert len(judge_calls) == 0
    assert result["status"] == "COMPLETED"


def test_judge_off_records_no_score_and_caches(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    stores = []
    monkeypatch.setattr("handler._invoke",
                        lambda fn, p: stores.append(p) if p.get("action") == "store" else {})
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.write_audit_record") as mock_audit, \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = False
        handler.handler(_base_event(enableLlmJudge=False, useCache=True), _ctx())

    record = mock_audit.call_args[0][0]
    assert record["judged"] is False and record["judgeScore"] is None
    item = mock_db.return_value.Table.return_value.put_item.call_args.kwargs["Item"]
    assert item["judged"] is False and item["judgeScore"] is None
    assert len(stores) == 1 and stores[0]["judgeScore"] is None


def test_guardrail_block_skips_judge_hitl_cache_and_history(monkeypatch):
    # The blocked message must not be judged, escalated, cached or remembered
    import handler
    invoked = []
    monkeypatch.setattr("handler._invoke", lambda fn, p: invoked.append(fn) or _judge_fail())
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    mock_sfn = MagicMock()
    event = _base_event(useCache=True, runtimeResult={
        "answer": "Sorry, I can't help with that request.", "sources": [], "chunks": [],
        "inputTokens": 10, "outputTokens": 5, "guardrailIntervened": True,
    })
    with patch("handler.get_dynamodb_resource") as mock_db, \
         patch("handler.write_audit_record") as mock_audit, \
         patch("handler.get_sfn_client", return_value=mock_sfn), \
         patch("handler.ConversationStore") as mock_conv, \
         patch("handler.AgentCoreMemoryStore") as mock_mem, \
         patch("handler.count_platform_wide") as count, \
         patch.object(handler.logger, "append_keys") as keys:
        result = handler.handler(event, _ctx())

    assert result["status"] == "COMPLETED"
    # Counted where its alarm looks, and logged with the caller for the dashboard's count
    count.assert_called_once_with("GuardrailIntervened")
    assert keys.call_args.kwargs["user_id"] == event["userId"]
    assert invoked == []                       # no judge, no cache store
    mock_sfn.start_execution.assert_not_called()
    mock_conv.assert_not_called()
    mock_mem.assert_not_called()
    record = mock_audit.call_args[0][0]
    assert record["guardrailIntervened"] is True
    assert record["judged"] is False and record["judgeScore"] is None
    item = mock_db.return_value.Table.return_value.put_item.call_args.kwargs["Item"]
    assert item["guardrailIntervened"] is True


def _stores_for(monkeypatch, judge: dict, steps="unchanged", added_metrics=None) -> list:
    import handler
    stores = []
    def invoke(fn, p):
        if fn == os.environ["SEMANTIC_CACHE_FN"]:
            stores.append(p)
            return {}
        return judge
    monkeypatch.setattr("handler._invoke", invoke)
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem, \
         patch.object(handler.metrics, "add_metric") as add_metric:
        mock_mem.return_value.is_enabled.return_value = False
        event = _base_event(useCache=True)
        if steps != "unchanged":
            event["runtimeResult"] = {**event["runtimeResult"], "steps": steps}
        handler.handler(event, _ctx())
    if added_metrics is not None:
        added_metrics.extend(c.kwargs.get("name") or c.args[0] for c in add_metric.call_args_list)
    return stores


def test_async_answer_that_doesnt_answer_is_not_cached(monkeypatch):
    assert _stores_for(monkeypatch, {"score": 5, "reasoning": "honest", "answersQuestion": False}) == []


def test_async_real_answer_is_cached_under_its_use_case(monkeypatch):
    stores = _stores_for(monkeypatch, {"score": 5, "reasoning": "ok", "answersQuestion": True})
    assert len(stores) == 1 and stores[0]["namespace"] == "hr-assistant"


def test_a_saved_turn_says_which_use_case_its_memories_are_for(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setattr("handler._invoke", lambda fn, p: {"score": 5, "reasoning": "ok", "answersQuestion": True})
    with patch("handler.get_dynamodb_resource"), patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), patch("handler.AgentCoreMemoryStore") as mock_mem:
        handler.handler(_base_event(), _ctx())
    assert mock_mem.return_value.store_event.call_args.args[2] == "hr-assistant"


def test_an_escalated_answer_is_kept_as_waiting_for_review_not_as_the_draft(monkeypatch):
    import handler
    from utils import ESCALATED_ANSWER
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setattr("handler._invoke", lambda fn, p: _judge_fail())
    conv = MagicMock()
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.get_sfn_client"), \
         patch("handler.ConversationStore", return_value=conv), \
         patch("handler.AgentCoreMemoryStore") as mock_mem:
        mock_mem.return_value.is_enabled.return_value = True
        handler.handler(_base_event(), _ctx())
    appended = [c.args for c in conv.append.call_args_list]
    assert appended[0] == ("user", "What is the parental leave policy?")
    assert appended[1] == ("assistant", ESCALATED_ANSWER, {"requestId": "req-001", "review": "PENDING"})
    # Nothing is learned from a draft nobody has checked
    mock_mem.return_value.store_event.assert_not_called()


# ── No caching after a tool other than document search ───────────────────────

_PASS = {"score": 5, "reasoning": "ok", "answersQuestion": True}


def test_answer_from_document_search_alone_is_cached(monkeypatch):
    # Both runtimes' search tools; the managed agent's can come back with an "@"
    steps = [{"tool": "search_knowledge_base", "input": {}}, {"tool": "@search_documents", "input": {}}]
    assert len(_stores_for(monkeypatch, _PASS, steps=steps)) == 1


def test_answer_with_no_tool_calls_is_cached(monkeypatch):
    assert len(_stores_for(monkeypatch, _PASS, steps=[])) == 1


def test_answer_that_used_another_tool_is_not_cached(monkeypatch):
    # It may have acted for this user (their bookings) or read live data
    added: list = []
    steps = [{"tool": "search_knowledge_base", "input": {}},
             {"tool": "office-hours___get_office_hours", "input": {"office": "hr-helpdesk"}}]
    assert _stores_for(monkeypatch, _PASS, steps=steps, added_metrics=added) == []
    assert "CacheSkippedToolUsed" in added


def test_answer_from_an_agent_that_doesnt_report_its_steps_is_not_cached(monkeypatch):
    # An agent Lambda that leaves steps out could have used any tool
    added: list = []
    assert _stores_for(monkeypatch, _PASS, steps=None, added_metrics=added) == []
    assert "CacheSkippedToolUsed" in added


def test_tool_use_is_not_counted_when_the_cache_is_off(monkeypatch):
    import handler
    monkeypatch.setattr("handler._cost_enforcer", MagicMock())
    monkeypatch.setattr("handler._invoke", lambda fn, p: _PASS)
    event = _base_event(useCache=False)
    event["runtimeResult"] = {**event["runtimeResult"], "steps": [{"tool": "get_office_hours"}]}
    with patch("handler.get_dynamodb_resource"), \
         patch("handler.write_audit_record"), \
         patch("handler.ConversationStore"), \
         patch("handler.AgentCoreMemoryStore") as mock_mem, \
         patch.object(handler.metrics, "add_metric") as add_metric:
        mock_mem.return_value.is_enabled.return_value = False
        handler.handler(event, _ctx())
    assert "CacheSkippedToolUsed" not in [c.kwargs.get("name") or c.args[0] for c in add_metric.call_args_list]
