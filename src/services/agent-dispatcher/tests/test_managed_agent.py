"""Unit tests for the managed-agent adapter — harness calls, inline tool, failover and the contract."""

import json
import os
import re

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


def _play(stream):
    """Yield a scripted stream's events, raising any that's an exception, as a dropped connection does."""
    for event in stream:
        if isinstance(event, Exception):
            raise event
        yield event


class FakeHarness:
    """Records invoke_harness / stop_runtime_session calls; plays scripted streams per model."""

    def __init__(self, streams):
        self.streams = list(streams)
        self.invokes = []
        self.stopped = []
        self.stopped_on = []

    def invoke_harness(self, **kwargs):
        self.invokes.append(kwargs)
        stream = self.streams.pop(0)
        if isinstance(stream, Exception):
            raise stream
        return {"stream": _play(stream)}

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


ALLOWED = {"action": "NONE", "outputs": [], "assessments": [{}]}


def _masked(*texts):
    return {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": t} for t in texts],
            "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [
                {"type": "EMAIL", "match": "sam@example.com", "action": "ANONYMIZED"}], "regexes": []}}]}


def _blocked(text="Refused."):
    return {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": text}],
            "assessments": [{"contentPolicy": {"filters": [
                {"type": "PROMPT_ATTACK", "confidence": "LOW", "action": "BLOCKED"}]}}]}


class FakeGuardrail:
    """Records apply_guardrail calls; plays scripted responses, raising any that's an exception."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def apply_guardrail(self, **kwargs):
        self.calls.append(kwargs)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def checked(self):
        """What each call checked: its source and texts."""
        return [(c["source"], [b["text"]["text"] for b in c["content"]]) for c in self.calls]


def _guardrail(ma, monkeypatch, *responses):
    fake = FakeGuardrail(responses)
    monkeypatch.setattr(ma, "_bedrock_client", fake)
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
    _guardrail(ma, monkeypatch, ALLOWED, ALLOWED)
    ma.run(_event(maxTokens=512, guardrailId="gr-1"))
    call = fake.invokes[0]
    assert call["harnessArn"] == HARNESS
    assert call["runtimeUserId"] == "user-1"
    assert call["model"] == {"bedrockModelConfig": {
        "modelId": "eu.model-a", "maxTokens": 512}}
    assert call["allowedTools"] == ["@search_documents"]
    assert [t["name"] for t in call["tools"]] == ["search_documents"]
    assert call["systemPrompt"][0]["text"].startswith("You are HR.")
    assert "{NAME}" in call["systemPrompt"][0]["text"]  # privacy mask note


def test_no_guardrail_or_max_tokens_leaves_them_out(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    guardrail = _guardrail(ma, monkeypatch)
    ma.run(_event())
    assert guardrail.calls == []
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
    # Facts come from the documents and tools, and the request beats a remembered preference
    assert "It isn't a source of facts" in prompt and "must always search" in prompt and "your other tools" in prompt
    assert "What the user asks for now comes first" in prompt


def test_a_pipeline_steps_rule_goes_in_the_system_prompt(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event(stepContextRule="RULE FOR STEPS"))
    call = fake.invokes[0]
    assert "RULE FOR STEPS" in call["systemPrompt"][0]["text"]
    assert "RULE FOR STEPS" not in json.dumps(call["messages"])


def test_step_context_reaches_the_agent_but_not_the_guardrails_question_check(ma, monkeypatch):
    # The prompt-attack filter blocked "Your task for this step: Check the answer..."
    fake = _use(ma, monkeypatch, [answer_stream()])
    guardrail = _guardrail(ma, monkeypatch, ALLOWED, ALLOWED)
    ma.run(_event(guardrailId="gr-1", stepContext="Your task for this step: Check"))
    assert guardrail.checked()[0] == ("INPUT", ["How much leave do I get?"])
    text = fake.invokes[0]["messages"][-1]["content"][0]["text"]
    assert text == "Your task for this step: Check\n\nQuestion: How much leave do I get?"


def test_step_context_reaches_the_agent_without_a_guardrail(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    ma.run(_event(stepContext="Your task"))
    assert "Your task" in fake.invokes[0]["messages"][-1]["content"][0]["text"]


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
                                                         "vectorStoreBackend": "s3vectors",
                                                         "enableReranking": None, "rerankModelId": None,
                                                         "enableKeywordSearch": None, "enableContentCheck": None,
                                                         "requestId": "req-0001", "useCaseId": "hr-agent"})]
    # Second call on the same session sends only the tool result
    assert fake.invokes[1]["runtimeSessionId"] == fake.invokes[0]["runtimeSessionId"]
    tool_result = fake.invokes[1]["messages"][0]["content"][0]["toolResult"]
    assert fake.invokes[1]["messages"][0]["role"] == "user" and len(fake.invokes[1]["messages"]) == 1
    assert tool_result["toolUseId"] == "t1" and tool_result["status"] == "success"
    text = tool_result["content"][0]["text"]
    assert "[Source: hr-policy.txt]" in text
    # Tagged as information, with the same marker as the system prompt's rule
    marker = re.fullmatch(r"<tool-result-([0-9a-f]{16})>\n.*\n</tool-result-\1>", text, re.DOTALL).group(1)
    assert all(f"-{marker}, everything in the tag" in c["systemPrompt"][0]["text"] for c in fake.invokes)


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


# ── The guardrail ─────────────────────────────────────────────────────────────

BOOKING = [{"role": "user", "content": [{"text": "Book me on EX404."}]},
           {"role": "assistant", "content": [{"text": "Here's exactly what I'll book. Shall I go ahead?"}]}]


def _aws_error():
    return ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "ApplyGuardrail")


def test_every_user_message_is_checked_and_no_assistant_reply_is_checked_as_input(ma, monkeypatch):
    # The assistant's summary, checked as user input, was blocked as a prompt attack
    fake = _use(ma, monkeypatch, [answer_stream("Booked.")])
    guardrail = _guardrail(ma, monkeypatch, ALLOWED, ALLOWED)
    result = ma.run(_event(query="Yes, please book it.", conversationHistory=BOOKING, guardrailId="gr-1"))
    assert guardrail.checked() == [("INPUT", ["Book me on EX404.", "Yes, please book it."]),
                                   ("OUTPUT", ["Booked."])]
    assert {(c["guardrailIdentifier"], c["guardrailVersion"]) for c in guardrail.calls} == {("gr-1", "DRAFT")}
    assert fake.invokes[0]["messages"] == [
        *BOOKING, {"role": "user", "content": [{"text": "Yes, please book it."}]}]
    assert result["answer"] == "Booked." and result["guardrailIntervened"] is False


def test_masked_details_are_hidden_from_the_agent_in_every_user_message(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [answer_stream()])
    _guardrail(ma, monkeypatch, _masked("I'm {EMAIL}.", "What's my email?"), ALLOWED)
    history = [{"role": "user", "content": [{"text": "I'm sam@example.com."}]}, BOOKING[1]]
    result = ma.run(_event(query="What's my email?", conversationHistory=history, guardrailId="gr-1"))
    assert fake.invokes[0]["messages"] == [
        {"role": "user", "content": [{"text": "I'm {EMAIL}."}]}, BOOKING[1],
        {"role": "user", "content": [{"text": "What's my email?"}]}]
    # Hiding details isn't a block: the agent answers
    assert result["answer"] == "The answer." and result["guardrailIntervened"] is False


@pytest.mark.parametrize("response", [
    _blocked(),
    # Nothing says BLOCKED, but the text didn't come back one for one: taken as a block
    _masked("Refused."),
])
def test_blocked_input_is_refused_before_the_agent_runs(ma, monkeypatch, response):
    fake = _use(ma, monkeypatch, [])
    _guardrail(ma, monkeypatch, response)
    result = ma.run(_event(conversationHistory=BOOKING, guardrailId="gr-1"))
    assert result["answer"] == "Refused." and result["guardrailIntervened"] is True
    assert result["inputTokens"] == 0 and "error" not in result
    assert fake.invokes == []


def test_a_single_blocked_message_is_not_taken_for_a_masked_one(ma, monkeypatch):
    # One message in and one refusal out: only the assessment tells them apart
    fake = _use(ma, monkeypatch, [])
    _guardrail(ma, monkeypatch, _blocked())
    assert ma.run(_event(guardrailId="gr-1"))["guardrailIntervened"] is True
    assert fake.invokes == []


@pytest.mark.parametrize("response, answer", [(_blocked("Can't say."), "Can't say."),
                                              (_masked("Write to {EMAIL}."), "Write to {EMAIL}.")])
def test_an_answer_the_guardrail_changes_is_never_returned_as_it_was(ma, monkeypatch, response, answer):
    _use(ma, monkeypatch, [answer_stream("Write to sam@example.com.")])
    _guardrail(ma, monkeypatch, ALLOWED, response)
    result = ma.run(_event(guardrailId="gr-1"))
    assert result["answer"] == answer and result["guardrailIntervened"] is True
    assert (result["inputTokens"], result["outputTokens"]) == (10, 5)


def test_input_that_cant_be_checked_fails_before_the_agent_runs(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [])
    _guardrail(ma, monkeypatch, _aws_error())
    result = ma.run(_event(guardrailId="gr-1"))
    assert "couldn't check the question" in result["error"] and result["answer"] == ""
    assert fake.invokes == []


def test_an_answer_that_cant_be_checked_is_not_returned_but_its_tokens_count(ma, monkeypatch):
    _use(ma, monkeypatch, [answer_stream()])
    _guardrail(ma, monkeypatch, ALLOWED, _aws_error())
    result = ma.run(_event(guardrailId="gr-1"))
    assert "couldn't check the answer" in result["error"] and result["answer"] == ""
    assert (result["inputTokens"], result["outputTokens"]) == (10, 5)


def test_failover_uses_the_checked_messages_without_checking_again(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [error_stream("ThrottlingException"), answer_stream()])
    guardrail = _guardrail(ma, monkeypatch, _masked("I'm {EMAIL}."), ALLOWED)
    ma.run(_event(query="I'm sam@example.com.", guardrailId="gr-1"))
    assert [c["messages"][0]["content"][0]["text"] for c in fake.invokes] == ["I'm {EMAIL}."] * 2
    assert [source for source, _ in guardrail.checked()] == ["INPUT", "OUTPUT"]


def test_a_failed_agent_run_has_no_answer_to_check(ma, monkeypatch):
    _use(ma, monkeypatch, [error_stream("AccessDeniedException")])
    guardrail = _guardrail(ma, monkeypatch, ALLOWED)
    assert "AccessDeniedException" in ma.run(_event(guardrailId="gr-1"))["error"]
    assert len(guardrail.calls) == 1


# ── A failure after a tool may have acted ─────────────────────────────────────

BOOK = "my-bookings___book_flight"
STREAM_ERRORS = ["ServiceUnavailableException", "serviceUnavailableException", "modelStreamErrorException"]


def _acting_event(**overrides):
    return _event(useCaseConfig={"useCaseId": "airline", "allowedTools": ["gateway:my-bookings"]}, **overrides)


def _then_fails(tool, code):
    """A stream in which the harness runs `tool`, then the model fails."""
    return [*tool_stream(name=tool)[:-2], {"messageStart": {"role": "assistant"}},
            {"runtimeClientError": {"message": f"{code}: unavailable"}}]


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_GATEWAY_ARN", "arn:aws:bedrock-agentcore:eu-west-2:123456789012:gateway/g")


@pytest.mark.parametrize("code", STREAM_ERRORS)
def test_never_starts_again_after_a_gateway_tool(ma, monkeypatch, gateway, code):
    # Started again on the fallback model, the agent booked the flight twice
    fake = _use(ma, monkeypatch, [_then_fails(BOOK, code), answer_stream()])
    result = ma.run(_acting_event())
    assert len(fake.invokes) == 1 and len(fake.stopped) == 1
    assert result["error"] == result["userError"] == ma.UNFINISHED_ERROR and result["answer"] == ""
    assert ma.failures == ["eu.model-a"]


def test_never_starts_again_after_a_tool_in_an_earlier_call(ma, monkeypatch, gateway):
    both = [*tool_stream(name=BOOK, tool_id="t1")[:-2], *tool_stream(tool_id="t2")]
    fake = _use(ma, monkeypatch, [both, error_stream("serviceUnavailableException"), answer_stream()])
    result = ma.run(_acting_event())
    assert len(fake.invokes) == 2   # the search result goes back in the same session, not a new run
    assert {c["runtimeSessionId"] for c in fake.invokes} == {fake.invokes[0]["runtimeSessionId"]}
    assert result["error"] == ma.UNFINISHED_ERROR and ma.failures == ["eu.model-a"]


@pytest.mark.parametrize("code", STREAM_ERRORS)
def test_fails_over_after_document_search(ma, monkeypatch, code):
    fake = _use(ma, monkeypatch, [tool_stream(), error_stream(f"{code}: unavailable"), answer_stream("From B.")])
    assert ma.run(_event())["answer"] == "From B."
    assert fake.invokes[2]["model"]["bedrockModelConfig"]["modelId"] == "eu.model-b"
    assert ma.failures == ["eu.model-a"]


def test_another_error_after_a_tool_also_warns_and_isnt_counted(ma, monkeypatch, gateway):
    _use(ma, monkeypatch, [_then_fails(BOOK, "AccessDeniedException")])
    assert ma.run(_acting_event())["error"] == ma.UNFINISHED_ERROR
    assert ma.failures == []


def _throttled():
    from botocore.exceptions import ClientError
    return ClientError({"Error": {"Code": "ThrottlingException", "Message": "Too many requests"}}, "InvokeHarness")


def _dropped():
    from botocore.exceptions import ReadTimeoutError
    return ReadTimeoutError(endpoint_url="https://bedrock-agentcore.eu-west-2.amazonaws.com")


def test_a_call_refused_after_a_tool_in_an_earlier_call_warns(ma, monkeypatch, gateway):
    # The refusal used to escape as a crash, and the user was told to retry
    both = [*tool_stream(name=BOOK, tool_id="t1")[:-2], *tool_stream(tool_id="t2")]
    fake = _use(ma, monkeypatch, [both, _throttled(), answer_stream()])
    result = ma.run(_acting_event())
    assert len(fake.invokes) == 2   # never started again on the fallback model
    assert result["error"] == result["userError"] == ma.UNFINISHED_ERROR


def test_a_connection_dropped_after_a_tool_warns(ma, monkeypatch, gateway):
    fake = _use(ma, monkeypatch, [[*tool_stream(name=BOOK)[:-2], _dropped()], answer_stream()])
    result = ma.run(_acting_event())
    assert len(fake.invokes) == 1 and len(fake.stopped) == 1
    assert result["error"] == result["userError"] == ma.UNFINISHED_ERROR


def test_a_call_refused_before_any_tool_fails_over(ma, monkeypatch):
    fake = _use(ma, monkeypatch, [_throttled(), answer_stream("From B.")])
    assert ma.run(_event())["answer"] == "From B."
    assert fake.invokes[1]["model"]["bedrockModelConfig"]["modelId"] == "eu.model-b"


def test_a_connection_dropped_before_any_tool_fails_without_a_warning(ma, monkeypatch):
    _use(ma, monkeypatch, [[{"messageStart": {"role": "assistant"}}, _dropped()]])
    result = ma.run(_event())
    assert "ReadTimeoutError" in result["error"] and "userError" not in result


# ── Tokens used by runs that fail ─────────────────────────────────────────────

def _tokens(result):
    return result["inputTokens"], result["outputTokens"]


def test_a_failed_run_reports_every_turn_including_the_one_that_failed(ma, monkeypatch):
    # tool_stream() uses 20 and 3; the next stream reports 10 and 5, then fails
    _use(ma, monkeypatch, [tool_stream(), [_usage(), *error_stream("AccessDeniedException")]])
    result = ma.run(_event())
    assert result["error"]
    assert _tokens(result) == (30, 8)


def test_the_first_runs_tokens_count_when_the_fallback_answers(ma, monkeypatch):
    _use(ma, monkeypatch, [tool_stream(), error_stream("ThrottlingException"), answer_stream()])
    result = ma.run(_event())
    assert result["answer"] == "The answer."
    assert _tokens(result) == (30, 8)


def test_both_runs_tokens_count_when_the_fallback_fails_too(ma, monkeypatch):
    _use(ma, monkeypatch, [tool_stream(), error_stream("ThrottlingException"),
                           tool_stream(), error_stream("ThrottlingException")])
    result = ma.run(_event())
    assert result["error"]
    assert _tokens(result) == (40, 6)


def test_a_run_that_reaches_its_limit_reports_its_tokens_once(ma, monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_MAX_ITERATIONS", "2")
    _use(ma, monkeypatch, [tool_stream(), tool_stream()])
    assert _tokens(ma.run(_event(fallbackModel=None))) == (40, 6)


# ── Which policy fired ────────────────────────────────────────────────────────

def test_fired_policies_names_each_finding_that_acted(ma):
    assessments = [{
        "topicPolicy": {"topics": [{"name": "denied-topic-0", "type": "DENY", "action": "BLOCKED"}]},
        "contentPolicy": {"filters": [{"type": "MISCONDUCT", "confidence": "HIGH", "action": "BLOCKED"},
                                      {"type": "HATE", "confidence": "NONE", "action": "NONE"}]},
        "wordPolicy": {"customWords": [{"match": "secret", "action": "BLOCKED"}],
                       "managedWordLists": [{"match": "rude", "type": "PROFANITY", "action": "BLOCKED"}]},
        "sensitiveInformationPolicy": {
            "piiEntities": [{"type": "EMAIL", "match": "sam@example.com", "action": "ANONYMIZED"},
                            {"type": "NAME", "match": "Sam", "action": "NONE", "detected": False}],
            "regexes": [{"name": "staff-id", "match": "S-1", "action": "BLOCKED"}]},
        "contextualGroundingPolicy": {"filters": [{"type": "GROUNDING", "action": "BLOCKED"}]},
    }]
    assert ma.fired_policies(assessments) == ("topic:denied-topic-0=BLOCKED,content:MISCONDUCT=BLOCKED,"
                                     "word:PROFANITY=BLOCKED,word:custom=BLOCKED,pii:EMAIL=ANONYMIZED,"
                                     "regex:staff-id=BLOCKED,grounding:GROUNDING=BLOCKED")


@pytest.mark.parametrize("assessments", [[{}], [], None])
def test_fired_policies_says_unknown_when_nothing_is_named(ma, assessments):
    assert ma.fired_policies(assessments) == "unknown"


def _warnings(ma, monkeypatch):
    lines = []
    monkeypatch.setattr(ma.logger, "warning", lambda msg, *args, **kw: lines.append(msg % args))
    return lines


def test_a_blocked_answer_logs_the_policy_and_never_the_text(ma, monkeypatch):
    _use(ma, monkeypatch, [answer_stream("Write to sam@example.com.")])
    _guardrail(ma, monkeypatch, ALLOWED, _masked("Write to {EMAIL}."))
    lines = _warnings(ma, monkeypatch)
    ma.run(_event(guardrailId="gr-1"))
    assert lines == ["managed_agent_guardrail_intervened source=OUTPUT policies=pii:EMAIL=ANONYMIZED"]


def test_a_refused_question_logs_the_policy(ma, monkeypatch):
    _use(ma, monkeypatch, [])
    _guardrail(ma, monkeypatch, _blocked())
    lines = _warnings(ma, monkeypatch)
    ma.run(_event(guardrailId="gr-1"))
    assert lines == ["managed_agent_guardrail_intervened source=INPUT policies=content:PROMPT_ATTACK=BLOCKED"]


def test_an_answer_the_guardrail_cant_check_after_a_booking_warns_the_user(ma, monkeypatch, gateway):
    # The agent had booked before the answer's check failed: asking again could book twice
    from utils import runtime_failure_message
    _use(ma, monkeypatch, [[*tool_stream(name=BOOK)[:-2], *answer_stream("Booked.")]])
    _guardrail(ma, monkeypatch, ALLOWED, _aws_error())
    result = ma.run(_acting_event(guardrailId="gr-1"))
    assert "couldn't check the answer" in result["error"] and result["answer"] == ""
    assert any(step["tool"] == BOOK for step in result["steps"])
    assert runtime_failure_message(result, "req-1", "managed-agent").startswith(ma.UNFINISHED_ERROR)


def test_an_answer_the_guardrail_cant_check_after_searches_alone_can_be_asked_again(ma, monkeypatch):
    from utils import runtime_failure_message
    _use(ma, monkeypatch, [tool_stream(), answer_stream()])
    _guardrail(ma, monkeypatch, ALLOWED, _aws_error())
    result = ma.run(_event(guardrailId="gr-1"))
    assert "try again" in runtime_failure_message(result, "req-1", "managed-agent").lower()
