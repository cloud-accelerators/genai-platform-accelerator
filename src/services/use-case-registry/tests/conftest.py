import json
import os
import sys
from unittest.mock import MagicMock

import pytest

# The deployment settings the registry reports as defaults, as the CDK passes them
for name, value in {
    "CIRCUIT_BREAKER_FN": "accelerator-circuit-breaker",
    "BEDROCK_MODEL_ID":   "eu.anthropic.claude-sonnet-4-6",
    "MAX_TOKENS":         "2048",
    "RESOURCE_PREFIX":    "accelerator",
    "KNOWLEDGE_INDEX_FN": "accelerator-knowledge-index",
}.items():
    os.environ.setdefault(name, value)

_SRC    = os.path.normpath(os.path.join(os.path.dirname(__file__), "../src"))
_SHARED = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../shared/src"))


@pytest.fixture(autouse=True)
def _isolate_handler():
    sys.modules.pop("handler", None)
    sys.path.insert(0, _SHARED)
    sys.path.insert(0, _SRC)
    yield
    sys.modules.pop("handler", None)
    for p in [_SRC, _SHARED]:
        try:
            sys.path.remove(p)
        except ValueError:
            pass



@pytest.fixture(autouse=True)
def tool_sources(monkeypatch):
    """The deployment's Gateway and MCP servers, set per test so they don't reach other Lambdas' tests."""
    monkeypatch.setenv("AGENTCORE_GATEWAY_ID", "gw-1")
    monkeypatch.setenv("MCP_SERVER_NAMES", '["jira"]')


@pytest.fixture(autouse=True)
def circuit_breaker(monkeypatch):
    """The circuit breaker's AppConfig flags, as the registry reads them for its defaults."""
    flags = {"activeModel": "eu.anthropic.claude-sonnet-4-6", "enableLlmJudge": True}
    client = MagicMock()
    client.invoke.side_effect = lambda **_: {"Payload": MagicMock(read=lambda: json.dumps(flags).encode())}
    import handler  # after _isolate_handler, so the test's own import gets this module
    monkeypatch.setattr(handler, "get_lambda_client", lambda: client)
    yield flags


def _aws_clients() -> dict:
    """Canned answers from the AWS list calls the registry makes for its choices."""
    bedrock = MagicMock()
    bedrock.list_guardrails.return_value = {"guardrails": [
        {"id": "gr-hr", "name": "hr-strict", "description": "Blocks personal data"},
        {"id": "gr-base", "name": "accelerator-guardrail"}]}
    bedrock.list_inference_profiles.return_value = {"inferenceProfileSummaries": [
        {"inferenceProfileId": "eu.anthropic.claude-sonnet-4-6", "inferenceProfileName": "EU Claude Sonnet 4.6",
         "status": "ACTIVE",
         "models": [{"modelArn": "arn:aws:bedrock:eu-west-1::foundation-model/anthropic.claude-sonnet-4-6"}]},
        {"inferenceProfileId": "global.cohere.embed-v4:0", "inferenceProfileName": "Global Cohere Embed v4",
         "status": "ACTIVE", "models": [{"modelArn": "arn:aws:bedrock:::foundation-model/cohere.embed-v4:0"}]}]}
    text = {"inputModalities": ["TEXT", "IMAGE"], "outputModalities": ["TEXT"]}
    bedrock.list_foundation_models.return_value = {"modelSummaries": [
        {"modelId": "anthropic.claude-sonnet-4-6", "modelName": "Claude Sonnet 4.6", "providerName": "Anthropic",
         "inferenceTypesSupported": ["INFERENCE_PROFILE"], "modelLifecycle": {"status": "ACTIVE"}, **text},
        {"modelId": "amazon.nova-pro-v1:0", "modelName": "Nova Pro", "providerName": "Amazon",
         "inferenceTypesSupported": ["ON_DEMAND"], "modelLifecycle": {"status": "ACTIVE"}, **text},
        {"modelId": "cohere.embed-v4:0", "modelName": "Embed v4", "providerName": "Cohere",
         "inferenceTypesSupported": ["ON_DEMAND"], "inputModalities": ["TEXT"], "outputModalities": ["EMBEDDING"],
         "modelLifecycle": {"status": "ACTIVE"}},
        {"modelId": "old.model-v1", "modelName": "Old", "providerName": "X",
         "inferenceTypesSupported": ["ON_DEMAND"], "modelLifecycle": {"status": "LEGACY"}, **text}]}
    prompts = MagicMock()
    prompts.list_prompts.return_value = {"promptSummaries": [{"id": "P1", "name": "hr-instructions"}]}
    tagging = MagicMock()
    tagging.get_resources.return_value = {"ResourceTagMappingList": [
        {"ResourceARN": "arn:aws:lambda:eu-west-2:123456789012:function:accelerator-strands-research-assistant"},
        # Tagged as an agent, but not named as one the platform can invoke
        {"ResourceARN": "arn:aws:lambda:eu-west-2:123456789012:function:accelerator-research-assistant"},
        {"ResourceARN": "arn:aws:lambda:eu-west-2:123456789012:function:other-app-agent"}]}
    gateway = MagicMock()
    gateway.list_gateway_targets.return_value = {"items": [
        {"targetId": "T1", "name": "office-hours", "description": "Opening hours", "status": "READY",
         "targetType": "LAMBDA"}]}
    return {"bedrock": bedrock, "bedrock-agent": prompts, "resourcegroupstaggingapi": tagging,
            "bedrock-agentcore-control": gateway}


@pytest.fixture(autouse=True)
def aws_lists(monkeypatch):
    """The registry's AWS list calls, answered without AWS, with the choices cache emptied."""
    clients = _aws_clients()
    import handler
    monkeypatch.setattr(handler, "_client", lambda service: clients[service])
    # The Gateway's own tool list, read over HTTPS, answered without a network call;
    # the real function is kept for the tests of it
    clients["real-gateway-tools"] = handler._gateway_tools
    clients["gateway-tools"] = MagicMock(return_value={"office-hours": [
        {"name": "get_office_hours", "description": "Get the opening hours"}]})
    monkeypatch.setattr(handler, "_gateway_tools", clients["gateway-tools"])
    handler._choices_cache.update(at=0.0, value=None)
    yield clients
