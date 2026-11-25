"""Unit tests for the managed-agent adapter — harness calls, inline tool, failover and the contract."""

import os

import pytest
from botocore.exceptions import ClientError

os.environ.update({
    "POWERTOOLS_SERVICE_NAME":      "accelerator-test",
    "POWERTOOLS_METRICS_NAMESPACE": "GenAIAccelerator",
    "METRICS_TABLE":                "accelerator-metrics",
    "BEDROCK_MODEL_ID":             "eu.model-standard",
    "INBOUND_RAG_FN":               "accelerator-inbound-rag",
})

HARNESS = "arn:aws:bedrock-agentcore:eu-west-2:123456789012:harness/managed_agent"


# ── Stream builders ───────────────────────────────────────────────────────────

def _usage(i=10, o=5):
    return {"metadata": {"usage": {"inputTokens": i, "outputTokens": o, "totalTokens": i + o},
                         "metrics": {"latencyMs": 1}}}


def answer_stream(text="The answer.", stop="end_turn"):
    return [{"messageStart": {"role": "assistant"}},
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text[:4]}}},
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text[4:]}}},
            {"messageStop": {"stopReason": stop}}, _usage()]


def tool_stream(query="leave", name="@search_documents", tool_id="t1"):
    half = len(f'{{"query": "{query}"}}') // 2
    raw = f'{{"query": "{query}"}}'
    return [{"messageStart": {"role": "assistant"}},
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Let me search."}}},
            {"contentBlockStart": {"contentBlockIndex": 1, "start": {"toolUse": {"toolUseId": tool_id, "name": name}}}},
            {"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"toolUse": {"input": raw[:half]}}}},
            {"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"toolUse": {"input": raw[half:]}}}},
            {"contentBlockStop": {"contentBlockIndex": 1}},
            {"messageStop": {"stopReason": "tool_use"}}, _usage(20, 3)]


def error_stream(message):
    return [{"messageStart": {"role": "assistant"}}, {"runtimeClientError": {"message": message}}]


class FakeHarness:
    """Records invoke_harness / stop_runtime_session calls; plays scripted streams per model."""

    def __init__(self, streams):
        self.streams = list(streams)
        self.invokes = []
        self.stopped = []
        self.stopped_on = []

    def invoke_harness(self, **kwargs):
        self.invokes.append(kwargs)
        return {"stream": iter(self.streams.pop(0))}

    def stop_runtime_session(self, **kwargs):
        self.stopped.append(kwargs["runtimeSessionId"])
        self.stopped_on.append(kwargs["agentRuntimeArn"])


@pytest.fixture
def ma(monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_HARNESS_ARN", HARNESS)
    import managed_agent
    failures = []
    searches = []
    monkeypatch.setattr(managed_agent, "_record_model_failure", failures.append)

    def fake_invoke_lambda(client, fn, payload):
        searches.append((fn, payload))
        return {"chunks": [{"source": "hr-policy.txt", "text": "25 days leave."}]}

    monkeypatch.setattr(managed_agent, "invoke_lambda", fake_invoke_lambda)
    managed_agent.failures = failures
    managed_agent.searches = searches
    return managed_agent


def _use(ma, monkeypatch, streams):
    fake = FakeHarness(streams)
    monkeypatch.setattr(ma, "_agentcore_client", fake)
    return fake


def _event(**overrides):
    event = {"requestId": "req-0001", "query": "How much leave do I get?", "userId": "user-1",
             "useCaseId": "hr-agent", "runtime": "managed-agent",
             "activeModel": "eu.model-a", "fallbackModel": "eu.model-b",
             "useCaseConfig": {"useCaseId": "hr-agent", "systemPrompt": "You are HR."}}
    event.update(overrides)
    return event


# ── A plain answer ────────────────────────────────────────────────────────────

def test_answer_without_tools_returns_contract(ma, monkeypatch):
    _use(ma, monkeypatch, [answer_stream()])
    result = ma.run(_event())
    assert result == {"answer": "The answer.", "sources": [], "chunks": [], "steps": [],
                      "inputTokens": 10, "outputTokens": 5, "guardrailIntervened": False}
    assert "error" not in result


def test_call_overrides_model_prompt_and_only_allows_search_tool(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event(maxTokens=512, guardrailId="gr-1"))
    call = fake.invokes[0]
    assert call["harnessArn"] == HARNESS
    assert call["runtimeUserId"] == "user-1"
    assert call["model"] == {"bedrockModelConfig": {
        "modelId": "eu.model-a", "maxTokens": 512,
        "additionalParams": {"guardrailConfig": {"guardrailIdentifier": "gr-1", "guardrailVersion": "DRAFT"}}}}
    assert call["allowedTools"] == ["@search_documents"]
    assert [t["name"] for t in call["tools"]] == ["search_documents"]
    assert call["systemPrompt"][0]["text"].startswith("You are HR.")
    assert "{NAME}" in call["systemPrompt"][0]["text"]  # privacy mask note


def test_no_guardrail_or_max_tokens_leaves_them_out(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event())
    assert fake.invokes[0]["model"] == {"bedrockModelConfig": {"modelId": "eu.model-a"}}


def test_default_model_when_no_active_model(ma, monkeypatch):
    monkeypatch.setenv("BEDROCK_MODEL_ID", "eu.model-standard")
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event(activeModel=None))
    assert fake.invokes[0]["model"]["bedrockModelConfig"]["modelId"] == "eu.model-standard"


def test_history_sent_before_question(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    history = [{"role": "user", "content": [{"text": "Hi"}]},
               {"role": "assistant", "content": [{"text": "Hello"}]}]
    ma.run(_event(conversationHistory=history))
    messages = fake.invokes[0]["messages"]
    assert messages[-1] == {"role": "user", "content": [{"text": "How much leave do I get?"}]}
    assert messages[:2] == history


def test_memories_and_default_prompt(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event(useCaseConfig={"useCaseId": "hr-agent"}, longTermMemories=["Prefers short answers"]))
    prompt = fake.invokes[0]["systemPrompt"][0]["text"]
    assert prompt.startswith(ma.DEFAULT_SYSTEM_PROMPT)
    assert "- Prefers short answers" in prompt


def test_session_per_request_and_stopped(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event())
    session = fake.invokes[0]["runtimeSessionId"]
    assert "req-0001" in session and len(session) >= 33
    assert fake.stopped == [session]
    # Through the harness: its runtime refuses a stop sent to it directly
    assert fake.stopped_on == [HARNESS]


def test_stop_session_failure_does_not_fail_request(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])

    def boom(**kwargs):
        raise RuntimeError("stop failed")
    monkeypatch.setattr(fake, "stop_runtime_session", boom)
    assert ma.run(_event())["answer"] == "The answer."


# ── The inline search tool ────────────────────────────────────────────────────

def test_tool_round_trip_returns_passages(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [tool_stream(), answer_stream("You get 25 days.")])
    result = ma.run(_event(ragTopK=3, useCaseConfig={"useCaseId": "hr-agent", "knowledgeIndexName": "hr-idx",
                                                     "vectorStoreBackend": "s3vectors"}))
    assert result["answer"] == "You get 25 days."
    assert result["sources"] == ["hr-policy.txt"]
    assert result["chunks"] == [{"source": "hr-policy.txt", "text": "25 days leave."}]
    assert result["steps"] == [{"tool": "search_documents", "input": {"query": "leave"}}]
    assert (result["inputTokens"], result["outputTokens"]) == (30, 8)
    assert ma.searches == [("accelerator-inbound-rag", {"query": "leave", "topK": 3, "indexName": "hr-idx",
                                                         "vectorStoreBackend": "s3vectors"})]
    # Second call on the same session sends only the tool result
    assert fake.invokes[1]["runtimeSessionId"] == fake.invokes[0]["runtimeSessionId"]
    tool_result = fake.invokes[1]["messages"][0]["content"][0]["toolResult"]
    assert fake.invokes[1]["messages"][0]["role"] == "user" and len(fake.invokes[1]["messages"]) == 1
    assert tool_result["toolUseId"] == "t1" and tool_result["status"] == "success"
    assert "[Source: hr-policy.txt]" in tool_result["content"][0]["text"]


def test_unknown_tool_gets_error_result(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [tool_stream(name="shell"), answer_stream()])
    result = ma.run(_event())
    tool_result = fake.invokes[1]["messages"][0]["content"][0]["toolResult"]
    assert tool_result["status"] == "error"
    assert ma.searches == []
    assert result["answer"] == "The answer."


def test_tool_rounds_limited(ma, monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_MAX_ITERATIONS", "2")
    fake = _use(ma, monkeypatch, [tool_stream(), tool_stream()])
    result = ma.run(_event(fallbackModel=None))
    assert "no answer after 2 tool rounds" in result["error"]
    assert len(fake.invokes) == 2 and len(fake.stopped) == 1


# ── Stop reasons and errors ───────────────────────────────────────────────────

def test_guardrail_intervention(ma, monkeypatch):
    _use(ma, monkeypatch, [answer_stream("Sorry, I can't help with that.", stop="guardrail_intervened")])
    result = ma.run(_event())
    assert result["guardrailIntervened"] is True
    assert result["answer"] == "Sorry, I can't help with that."


def test_unknown_stop_reason_fails(ma, monkeypatch):
    _use(ma, monkeypatch, [answer_stream(stop="something_new")])
    result = ma.run(_event())
    assert "unexpected stop reason 'something_new'" in result["error"]
    assert result["answer"] == ""
    assert ma.failures == []


def test_non_failover_error_fails_without_retry(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [error_stream("AccessDeniedException: not allowed")])
    result = ma.run(_event())
    assert "AccessDeniedException" in result["error"]
    assert len(fake.invokes) == 1 and ma.failures == []


def test_throttle_fails_over_in_new_session(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [error_stream("ThrottlingException: slow down"), answer_stream("From B.")])
    result = ma.run(_event())
    assert result["answer"] == "From B."
    assert ma.failures == ["eu.model-a"]
    assert fake.invokes[1]["model"]["bedrockModelConfig"]["modelId"] == "eu.model-b"
    assert fake.invokes[0]["runtimeSessionId"] != fake.invokes[1]["runtimeSessionId"]
    assert fake.stopped == [fake.invokes[0]["runtimeSessionId"], fake.invokes[1]["runtimeSessionId"]]


def test_fallback_failure_counted_too(ma, monkeypatch):
    _use(ma, monkeypatch, [error_stream("ServiceUnavailableException"), error_stream("ThrottlingException")])
    result = ma.run(_event())
    assert "ThrottlingException" in result["error"]
    assert ma.failures == ["eu.model-a", "eu.model-b"]


def test_no_fallback_counts_failure_and_fails(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [error_stream("ModelNotReadyException")])
    result = ma.run(_event(fallbackModel="eu.model-a"))
    assert "ModelNotReadyException" in result["error"]
    assert ma.failures == ["eu.model-a"] and len(fake.invokes) == 1


def test_event_stream_client_error_is_folded(ma):
    def stream():
        yield {"messageStart": {"role": "assistant"}}
        raise ClientError({"Error": {"Code": "runtimeClientError",
                                     "Message": "ValidationException: The provided model identifier is invalid."}},
                          "InvokeHarness")
    with pytest.raises(ma.HarnessCallError) as exc:
        ma.fold_stream(stream())
    assert exc.value.fails_over


# ── Gateway and MCP tools ─────────────────────────────────────────────────────

GATEWAY = "arn:aws:bedrock-agentcore:eu-west-2:123456789012:gateway/example-gw"


def gateway_answer_stream(answer="Open 06:10 to 22:50.", tool_id="g1"):
    """One stream in which the harness runs a Gateway tool itself, then answers."""
    return [{"messageStart": {"role": "assistant"}},
            {"contentBlockStart": {"contentBlockIndex": 0, "start": {"toolUse": {
                "toolUseId": tool_id, "name": "office-hours___get_office_hours"}}}},
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"toolUse": {"input": '{"office": "it"}'}}}},
            {"messageStop": {"stopReason": "tool_use"}},
            {"messageStart": {"role": "user"}},
            {"contentBlockStart": {"contentBlockIndex": 0, "start": {"toolResult": {
                "toolUseId": tool_id, "status": "success"}}}},
            {"messageStop": {"stopReason": "tool_result"}},
            *answer_stream(answer)]


def mixed_tool_stream():
    """The model calls search_documents and a Gateway tool together."""
    stream = tool_stream()
    gateway_call = [{"contentBlockStart": {"contentBlockIndex": 2, "start": {"toolUse": {
                        "toolUseId": "g1", "name": "office-hours___get_office_hours"}}}},
                    {"contentBlockStop": {"contentBlockIndex": 2}}]
    return stream[:6] + gateway_call + stream[6:]


@pytest.mark.parametrize(("allowed", "patterns"), [
    (["gateway:office-hours"], ["@gateway/office-hours___*"]),
    (["gateway:office-hours", "gateway:hr-records"], ["@gateway/office-hours___*", "@gateway/hr-records___*"]),
    (["*"], ["@gateway"]),
])
def test_gateway_tools_offered_through_the_gateway(ma, monkeypatch, allowed, patterns):
    monkeypatch.setenv("MANAGED_AGENT_GATEWAY_ARN", GATEWAY)
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event(useCaseConfig={"useCaseId": "it-desk", "allowedTools": allowed}))
    call = fake.invokes[0]
    assert call["allowedTools"] == ["@search_documents", *patterns]
    assert call["tools"][1] == {"type": "agentcore_gateway", "name": "gateway", "config": {
        "agentCoreGateway": {"gatewayArn": GATEWAY, "outboundAuth": {"awsIam": {}}}}}


def test_no_gateway_tool_without_gateway_entries(ma, monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_GATEWAY_ARN", GATEWAY)
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event(useCaseConfig={"useCaseId": "hr-agent", "allowedTools": []}))
    assert [t["name"] for t in fake.invokes[0]["tools"]] == ["search_documents"]
    assert fake.invokes[0]["allowedTools"] == ["@search_documents"]


def test_gateway_tool_run_by_harness_is_a_step(ma, monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_GATEWAY_ARN", GATEWAY)
    fake = _use(ma, monkeypatch, [gateway_answer_stream()])
    result = ma.run(_event(useCaseConfig={"allowedTools": ["gateway:office-hours"]}))
    assert result["answer"] == "Open 06:10 to 22:50."
    assert result["steps"] == [{"tool": "office-hours___get_office_hours", "input": {"office": "it"}}]
    assert len(fake.invokes) == 1


def test_only_search_answered_when_called_with_a_gateway_tool(ma, monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_GATEWAY_ARN", GATEWAY)
    fake = _use(ma, monkeypatch, [mixed_tool_stream(), answer_stream("Both.")])
    result = ma.run(_event(useCaseConfig={"allowedTools": ["gateway:office-hours"]}))
    assert result["answer"] == "Both."
    content = fake.invokes[1]["messages"][0]["content"]
    assert [c["toolResult"]["toolUseId"] for c in content] == ["t1"]
    assert [s["tool"] for s in result["steps"]] == ["search_documents", "office-hours___get_office_hours"]
    assert result["sources"] == ["hr-policy.txt"]


def test_gateway_tools_without_a_gateway_fail(ma, monkeypatch):
    monkeypatch.delenv("MANAGED_AGENT_GATEWAY_ARN", raising=False)
    fake = _use(ma, monkeypatch, [])
    result = ma.run(_event(useCaseConfig={"allowedTools": ["gateway:office-hours"]}))
    assert "no AgentCore Gateway for these tools: gateway:office-hours" in result["error"]
    assert fake.invokes == []


def test_mcp_tools_refused(ma, monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_GATEWAY_ARN", GATEWAY)
    fake = _use(ma, monkeypatch, [])
    result = ma.run(_event(useCaseConfig={"allowedTools": ["mcp:github", "gateway:office-hours"]}))
    assert result["error"].endswith("these tools yet: mcp:github")
    assert fake.invokes == []


# ── Dispatcher routing ────────────────────────────────────────────────────────

def test_dispatcher_routes_managed_agent(monkeypatch):
    from unittest.mock import MagicMock
    monkeypatch.setenv("MANAGED_AGENT_HARNESS_ARN", HARNESS)
    import handler
    monkeypatch.setattr(handler.managed_agent, "run", lambda e: {"answer": "ma-ok"})
    ctx = MagicMock(function_name="d", function_memory_size=256, aws_request_id="r",
                    invoked_function_arn="arn:aws:lambda:eu-west-2:123456789012:function:d")
    assert handler.handler(_event(), ctx) == {"answer": "ma-ok"}


def test_dispatcher_refuses_managed_agent_when_not_deployed(monkeypatch):
    from unittest.mock import MagicMock
    monkeypatch.delenv("MANAGED_AGENT_HARNESS_ARN", raising=False)
    import handler
    ctx = MagicMock(function_name="d", function_memory_size=256, aws_request_id="r",
                    invoked_function_arn="arn:aws:lambda:eu-west-2:123456789012:function:d")
    assert "not deployed" in handler.handler(_event(), ctx)["error"]


# ── Caller assertion (ADR-025) ────────────────────────────────────────────────

def test_the_caller_assertion_goes_in_every_harness_calls_baggage(ma, monkeypatch):
    # The harness passes the baggage on to the Gateway tools it calls
    fake = _use(ma, monkeypatch, [tool_stream(), answer_stream()])
    ma.run(_event(callerAssertion="aaa.bbb.ccc"))
    assert [i["baggage"] for i in fake.invokes] == ["x-accelerator-caller=aaa.bbb.ccc"] * 2


def test_without_an_assertion_there_is_no_baggage(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event())
    assert "baggage" not in fake.invokes[0]
