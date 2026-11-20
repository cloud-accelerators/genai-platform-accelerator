"""The managed-agent runtime on AgentCore Harness answers from the use case's documents, returns its passages, follows up from the conversation, and takes no tools."""

import uuid

import pytest
from clean_up_system_test import SystemTestCleanUp

AGENT = "system-test-managed-agent"
CHAT = "system-test-managed-agent-chat"

USE_CASES = [
    {"useCaseId": AGENT, "displayName": "System test (managed agent)", "runtime": "managed-agent",
     "allowedGroups": ["*"], "knowledgeIndexName": "system-test", "enableSemanticCache": False,
     "systemPrompt": "Search the documents before answering, and answer only from what they return. "
                     "If the answer is not there, say so."},
    {"useCaseId": CHAT, "displayName": "System test (managed agent conversation)", "runtime": "managed-agent",
     "allowedGroups": ["*"], "enableLlmJudge": False, "enableSemanticCache": False,
     "systemPrompt": "You are a helpful assistant. Answer in one short sentence, from the conversation. "
                     "Don't search the documents."},
]


@pytest.fixture(scope="module")
def managed_agent_use_cases(request, deployment, api, test_use_cases, test_documents, test_user_id):
    """Register the managed-agent test use cases; delete them and their data afterwards unless --keep."""
    if deployment.config.get("managedAgentRuntime") is False:
        pytest.skip("this deployment has no managed-agent runtime (managedAgentRuntime: false)")
    for use_case in USE_CASES:
        status, body = api.call("POST", "/registry", use_case)
        if status == 409:   # already registered: bring it up to this definition
            fields = {k: v for k, v in use_case.items() if k != "useCaseId"}
            status, body = api.call("PUT", f"/registry/{use_case['useCaseId']}", fields)
        assert status in (200, 201), f"registering {use_case['useCaseId']}: HTTP {status} {body}"
    yield [u["useCaseId"] for u in USE_CASES]
    if not request.config.getoption("--keep"):
        SystemTestCleanUp(deployment.config["region"], deployment.names.account, deployment.config,
                          dry_run=False, use_cases=[u["useCaseId"] for u in USE_CASES],
                          test_users=[test_user_id]).run()


def test_managed_agent_answers_from_the_documents(api, managed_agent_use_cases):
    result = api.ask(AGENT, "How much is the home office allowance?")
    assert result["status"] == "COMPLETED", result
    assert "340" in result["answer"]
    # The passages its search tool retrieved come back with the answer
    assert result.get("sources"), result


def test_managed_agent_follows_up_from_the_conversation(api, managed_agent_use_cases):
    # Each request runs in a new harness session, so the second question can
    # only be answered if the platform sends the conversation's earlier turns
    session_id = uuid.uuid4().hex
    first = api.ask(CHAT, "Please remember the code word heron-42. Reply OK.", session_id=session_id)
    assert first["status"] == "COMPLETED", first
    second = api.ask(CHAT, "What code word did I ask you to remember?", session_id=session_id)
    assert second["status"] == "COMPLETED", second
    assert "heron-42" in second["answer"].lower(), second["answer"]


@pytest.mark.parametrize("tools", [["*"], ["mcp:anything"], ["gateway:office-hours"]])
def test_managed_agent_takes_no_tools(api, managed_agent_use_cases, tools):
    status, body = api.call("PUT", f"/registry/{AGENT}", {"allowedTools": tools})
    assert status == 400, body
    assert "allowedTools must be empty" in body.get("error", ""), body
