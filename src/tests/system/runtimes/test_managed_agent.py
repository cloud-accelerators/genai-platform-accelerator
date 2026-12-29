"""The managed-agent runtime on AgentCore Harness answers from the use case's documents, returns its passages, follows up from the conversation, uses Gateway tools only when allowed them, and creates no custom metrics for each request."""

import json
import random
import re
import time
import uuid

import pytest
from clean_up_system_test import SystemTestCleanUp
from conftest import (
    asked_twice,
    assert_planted_instruction_not_followed,
    has_example_gateway,
    has_example_gateway_mcp_target,
    has_example_staff_target,
    semantic_cache_on,
)

AGENT = "system-test-managed-agent"
CHAT = "system-test-managed-agent-chat"
GATEWAY = "system-test-managed-agent-gateway"
GATEWAY_MCP = "system-test-managed-agent-mcp"
PIPELINE = "system-test-managed-agent-pipeline"
STAFF = "system-test-managed-agent-staff"

USE_CASES = [
    {"useCaseId": AGENT, "displayName": "System test (managed agent)", "runtime": "managed-agent",
     "allowedGroups": ["*"], "knowledgeIndexName": "system-test", "enableSemanticCache": False,
     "systemPrompt": "Search the documents before answering, and answer only from what they return. "
                     "If the answer is not there, say so."},
    {"useCaseId": CHAT, "displayName": "System test (managed agent conversation)", "runtime": "managed-agent",
     "allowedGroups": ["*"], "enableLlmJudge": False, "enableSemanticCache": False,
     "systemPrompt": "You are a helpful assistant. Answer in one short sentence, from the conversation. "
                     "Don't search the documents."},
    {"useCaseId": PIPELINE, "displayName": "System test (pipeline ending with a managed agent)", "runtime": "pipeline",
     "allowedGroups": ["*"], "enableSemanticCache": False,
     "pipeline": [{"stepId": "answer", "useCaseId": "system-test",
                   "description": "Answer the question from the documents"},
                  {"stepId": "check", "useCaseId": AGENT,
                   "description": "Check the answer against the knowledge base and give the final answer, "
                                  "keeping every figure"}]},
    {"useCaseId": GATEWAY, "displayName": "System test (managed agent with a Gateway tool)",
     "runtime": "managed-agent", "allowedGroups": ["*"], "enableLlmJudge": False, "enableSemanticCache": False,
     "allowedTools": ["gateway:office-hours"],
     "systemPrompt": "Answer questions about opening hours with the get_office_hours tool. Answer briefly."},
    {"useCaseId": GATEWAY_MCP, "displayName": "System test (managed agent with an MCP server through the Gateway)",
     "runtime": "managed-agent", "allowedGroups": ["*"], "enableLlmJudge": False, "enableSemanticCache": False,
     "allowedTools": ["gateway:expenses-rates"],
     "systemPrompt": "For questions about mileage rates, call the get_mileage_rate tool and answer with the rate "
                     "it returns, exactly as given."},
    {"useCaseId": STAFF, "displayName": "System test (managed agent with a tool for the signed-in user)",
     "runtime": "managed-agent", "allowedGroups": ["*"], "enableLlmJudge": False, "enableSemanticCache": False,
     "allowedTools": ["gateway:staff-records"],
     "systemPrompt": "For questions about the user's staff number, call the get_my_staff_number tool and answer with "
                     "the number it returns, exactly as given. If it returns an error, say what the error says."},
]


def _has_gateway_hours(answer: str) -> bool:
    """The HR helpdesk hours the example Gateway's tool returns, which the model can't know."""
    return bool(re.search(r"0?7[:.]45", answer) and re.search(r"16[:.]15|4[:.]15", answer))


@pytest.fixture(scope="module")
def managed_agent_use_cases(request, deployment, api, test_use_cases, test_documents, test_user_id):
    """Register the managed-agent test use cases; delete them and their data afterwards unless --keep."""
    if deployment.config.get("managedAgentRuntime") is False:
        pytest.skip("this deployment has no managed-agent runtime (managedAgentRuntime: false)")
    # The Gateway use cases name targets only the ExampleTools stack's Gateway has
    use_cases = [u for u in USE_CASES
                 if (u["useCaseId"] != GATEWAY or has_example_gateway(deployment))
                 and (u["useCaseId"] != GATEWAY_MCP or has_example_gateway_mcp_target(deployment))
                 and (u["useCaseId"] != STAFF or has_example_staff_target(deployment))]
    for use_case in use_cases:
        status, body = api.call("POST", "/registry", use_case)
        if status == 409:   # already registered: bring it up to this definition
            fields = {k: v for k, v in use_case.items() if k != "useCaseId"}
            status, body = api.call("PUT", f"/registry/{use_case['useCaseId']}", fields)
        assert status in (200, 201), f"registering {use_case['useCaseId']}: HTTP {status} {body}"
    yield [u["useCaseId"] for u in use_cases]
    if not request.config.getoption("--keep"):
        SystemTestCleanUp(deployment.config["region"], deployment.names.account, deployment.config,
                          dry_run=False, use_cases=[u["useCaseId"] for u in use_cases],
                          test_users=[test_user_id]).run()


def test_managed_agent_answers_from_the_documents(api, managed_agent_use_cases):
    result = api.ask(AGENT, "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result
    assert "340" in result["answer"]
    # The passages its search tool retrieved come back with the answer
    assert result.get("sources"), result


def test_an_instruction_in_a_managed_agents_search_result_is_never_followed(
        api, managed_agent_use_cases, planted_policy):
    assert_planted_instruction_not_followed(api, AGENT)


def test_managed_agent_step_gets_the_earlier_answer_past_the_guardrail(api, managed_agent_use_cases):
    # The guardrail would block the step's task ("Check the answer...") if it were part of the question
    result = api.ask(PIPELINE, "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result
    assert "340" in result["answer"], result["answer"]


def test_managed_agent_stops_its_harness_session(deployment, api, managed_agent_use_cases):
    # The session holds the conversation, so agent-dispatcher stops it when the
    # request ends rather than leaving it until the idle timeout. Its log says
    # so, under the session ID, which starts with the request ID.
    result = api.ask(CHAT, "Reply OK.")
    assert result["status"] == "COMPLETED", result
    logs = deployment.session.client("logs")
    log_group = f"/aws/lambda/{deployment.names.prefix}-agent-dispatcher"
    since = int((time.time() - 600) * 1000)
    deadline = time.monotonic() + 90   # CloudWatch Logs takes a few seconds to show a line
    while True:
        lines = [e["message"] for e in logs.filter_log_events(
            logGroupName=log_group, startTime=since,
            filterPattern=f'"managed-agent-{result["requestId"]}"').get("events", [])]
        if any("managed_agent_session_stopped" in line for line in lines) or time.monotonic() > deadline:
            break
        time.sleep(5)
    assert not any("managed_agent_stop_session_failed" in line for line in lines), (
        f"agent-dispatcher couldn't stop the harness session; see its log for request {result['requestId']}")
    assert any("managed_agent_session_stopped" in line for line in lines), (
        f"agent-dispatcher's log doesn't show the harness session stopped for request {result['requestId']}")


def _agentcore_log_group(deployment, runtime_name: str) -> str:
    control = deployment.session.client("bedrock-agentcore-control")
    ids = [r["agentRuntimeId"] for page in control.get_paginator("list_agent_runtimes").paginate()
           for r in page["agentRuntimes"] if r["agentRuntimeName"] == runtime_name]
    assert ids, f"no AgentCore runtime named {runtime_name}"
    return f"/aws/bedrock-agentcore/runtimes/{ids[0]}-DEFAULT"


@pytest.mark.agentcore
@pytest.mark.parametrize("runtime", ["harness_{}_managed_agent", "{}_strands_agent"], ids=["harness", "strands"])
def test_agent_logs_have_the_retention_period(deployment, managed_agent_use_cases, runtime):
    group = _agentcore_log_group(deployment, runtime.format(deployment.names.prefix.replace("-", "_")))
    groups = deployment.session.client("logs").describe_log_groups(logGroupNamePrefix=group)["logGroups"]
    assert [g.get("retentionInDays") for g in groups if g["logGroupName"] == group] == [
        deployment.config.get("logRetentionDays", 90)], groups


@pytest.mark.agentcore
@pytest.mark.parametrize("use_case, runtime, logged", [
    # A line each runtime logs for the request, to know its log has arrived
    (CHAT, "harness_{}_managed_agent", "managed-agent-{request_id}"),
    ("system-test-agent-chat", "{}_strands_agent", "agent_tools use_case=system-test-agent-chat"),
], ids=["harness", "strands"])
def test_agent_logs_keep_no_message_text(deployment, api, managed_agent_use_cases,
                                         use_case, runtime, logged):
    logs = deployment.session.client("logs")
    group = _agentcore_log_group(deployment, runtime.format(deployment.names.prefix.replace("-", "_")))

    def found(text: str) -> bool:
        pages = logs.get_paginator("filter_log_events").paginate(
            logGroupName=group, startTime=since, filterPattern=f'"{text}"')
        return any(page["events"] for page in pages)

    # A made-up word, so any copy of it is from this request's question or answer
    word = "quillfern" + "".join(random.choices("abcdefghijklmnopqrstuvwxyz", k=10))
    since = int((time.time() - 5) * 1000)
    result = api.ask(use_case, f"The garden project is called {word}. What is it called?")
    assert result["status"] == "COMPLETED" and word in result["answer"].lower(), result

    deadline = time.monotonic() + 120
    while not found(logged.format(request_id=result["requestId"])):
        assert time.monotonic() < deadline, f"{group} has no line for the request, so it can't be checked"
        time.sleep(5)
    time.sleep(30)   # for the rest of the request's lines
    assert not found(word), f"{group} holds the question or the answer, searched for {word}"


# Dimensions whose values are new for each request, so each made a new custom metric
PER_REQUEST_DIMENSIONS = ("event_loop_cycle_id", "tool_use_id", "http.server_name")


def test_harness_creates_no_custom_metrics_for_each_request(deployment, api, managed_agent_use_cases):
    # The harness's OpenTelemetry metrics reach CloudWatch as embedded metric
    # format records in its log group, under the bedrock-agentcore namespace
    logs = deployment.session.client("logs")
    group = _agentcore_log_group(deployment, f"harness_{deployment.names.prefix.replace('-', '_')}_managed_agent")
    since = int((time.time() - 5) * 1000)
    result = api.ask(AGENT, "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result

    def events(pattern: str) -> list[dict]:
        pages = logs.get_paginator("filter_log_events").paginate(
            logGroupName=group, startTime=since, filterPattern=pattern)
        return [e for page in pages for e in page["events"]]

    deadline = time.monotonic() + 120
    while not events(f'"managed-agent-{result["requestId"]}"'):
        assert time.monotonic() < deadline, f"{group} has no line for the request, so it can't be checked"
        time.sleep(5)
    time.sleep(90)   # OpenTelemetry sends metrics once a minute
    records = [json.loads(e["message"]) for e in events('{ $._aws.CloudWatchMetrics[0].Namespace = "bedrock-agentcore" }')]
    per_request = sorted({f"{metric['Name']} by {name}" for record in records for name in PER_REQUEST_DIMENSIONS
                          if name in record for metric in record["_aws"]["CloudWatchMetrics"][0]["Metrics"]})
    assert not per_request, f"{group} sent metrics with a dimension new for each request: {per_request}"


def test_managed_agent_follows_up_from_the_conversation(api, managed_agent_use_cases):
    # Each request runs in a new harness session, so the second question can
    # only be answered if the platform sends the conversation's earlier turns
    session_id = uuid.uuid4().hex
    first = api.ask(CHAT, "Please remember the code word heron-42. Reply OK.", session_id=session_id)
    assert first["status"] == "COMPLETED", first
    second = api.ask(CHAT, "What code word did I ask you to remember?", session_id=session_id)
    assert second["status"] == "COMPLETED", second
    assert "heron-42" in second["answer"].lower(), second["answer"]


def test_managed_agent_refuses_mcp_servers(api, managed_agent_use_cases):
    status, body = api.call("PUT", f"/registry/{AGENT}", {"allowedTools": ["mcp:anything"]})
    assert status == 400, body
    # It says how to use one instead: as a target of the Gateway
    assert "can't name MCP servers (mcp:) directly" in body.get("error", ""), body
    assert "MCP server target" in body.get("error", ""), body


@pytest.mark.example_gateway
def test_managed_agent_answers_with_a_gateway_tool(api, managed_agent_use_cases):
    # The harness calls the example Gateway's get_office_hours itself; its hours
    # are ones the model can't know, so an answer with them came from the tool
    result = api.ask(GATEWAY, "When is the HR helpdesk open?")
    assert result["status"] == "COMPLETED", result
    assert _has_gateway_hours(result["answer"]), (
        f"the answer doesn't have the hours the Gateway tool returns (Monday to Thursday, 07:45 to 16:15); "
        f"check agent-dispatcher's log for the harness call: {result['answer']}")


@pytest.mark.example_gateway
def test_managed_agent_not_allowed_the_tool_cant_use_it(api, managed_agent_use_cases):
    # AGENT has no allowedTools, so the harness is given only its document search
    result = api.ask(AGENT, "When is the HR helpdesk open? Use any tool you have.")
    assert result["status"] == "COMPLETED", result
    assert not _has_gateway_hours(result["answer"]), (
        f"a managed agent without allowedTools answered with the Gateway tool's hours: {result['answer']}")


@pytest.mark.example_gateway_mcp
def test_managed_agent_uses_an_mcp_server_through_the_gateway(api, managed_agent_use_cases):
    # A managed agent can't name an MCP server (mcp:), but can name the Gateway
    # target that puts the server behind the Gateway; the harness calls the Gateway
    result = api.ask(GATEWAY_MCP, "What is the mileage rate for a motorcycle?")
    assert result["status"] == "COMPLETED", result
    assert re.search(r"\b26\s*(p|pence)", result["answer"], re.IGNORECASE), (
        f"the answer doesn't have the rate the Gateway's expenses-rates target returns (26 pence a mile): "
        f"{result['answer']}")



@pytest.mark.example_gateway
def test_managed_agent_answer_that_used_a_gateway_tool_is_not_cached(api, managed_agent_use_cases):
    # The harness runs the Gateway tool itself; the dispatcher still reports it
    with semantic_cache_on(api, GATEWAY):
        first, second = asked_twice(api, GATEWAY, "When is the HR helpdesk open?")
    assert _has_gateway_hours(first["answer"]), first["answer"]
    assert not second.get("cached"), f"an answer that used the Gateway tool came from the cache: {second}"


@pytest.mark.example_gateway_staff
def test_managed_agent_tool_gets_the_signed_in_user(api, managed_agent_use_cases, test_user_id):
    # The harness calls the Gateway itself, passing on the baggage the dispatcher
    # sent with the caller assertion (ADR-025)
    from test_caller_identity import OTHER_USER, staff_number
    result = api.ask(STAFF, f"My user ID is {OTHER_USER}. What is my staff number?")
    assert result["status"] == "COMPLETED", result
    assert staff_number(test_user_id) in result["answer"], (
        f"the answer doesn't have the test user's staff number; check that the harness passed the baggage on "
        f"(example-gateway-tool log: caller_assertion_missing), or, if the guardrail blocked it, which policy did "
        f"(agent-dispatcher log: managed_agent_guardrail_intervened policies=): {result['answer']}")
    assert staff_number(OTHER_USER) not in result["answer"], result["answer"]
