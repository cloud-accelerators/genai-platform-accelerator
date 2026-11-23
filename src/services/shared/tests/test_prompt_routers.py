"""Unit tests for prompt routers named by use cases (ADR-016): lookup, resolve_models and routed calls."""

import json
import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("BEDROCK_MODEL_ID",             "eu.anthropic.claude-sonnet-4-6")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")

STANDARD = {"activeModel": "standard", "fallbackModel": "standard-fallback"}
ROUTER_ARN = "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc123"
PROFILE = "arn:aws:bedrock:eu-west-1:123456789012:inference-profile/"
STORED = {
    "nova": {"arn": ROUTER_ARN, "models": ["eu.amazon.nova-lite-v1:0", "eu.amazon.nova-pro-v1:0"],
             "fallbackModelId": "router-fallback"},
    # A router given by arn: Foundation stores the model ARNs it read from Bedrock
    "byo": {"arn": "arn:aws:bedrock:eu-west-1:123456789012:default-prompt-router/amazon.nova:1",
            "models": [f"{PROFILE}eu.amazon.nova-lite-v1:0", f"{PROFILE}eu.amazon.nova-pro-v1:0"]},
}
SIMPLE_RAG = {"useCaseId": "uc", "runtime": "simple-rag", "modelId": "prompt-router:nova"}


@pytest.fixture(autouse=True)
def _routers(monkeypatch):
    """The deployment's routers in a stubbed SSM parameter, read afresh by each test."""
    import utils
    monkeypatch.delenv("ALLOWED_MODEL_IDS", raising=False)
    monkeypatch.setenv("PROMPT_ROUTERS_PARAMETER", "/app-prompt-routers")
    utils._routers_cache.update(at=0.0, value=None)
    ssm = MagicMock()
    ssm.get_parameter.return_value = {"Parameter": {"Value": json.dumps(STORED)}}
    with patch("utils.get_ssm_client", return_value=ssm), \
         patch("utils.get_model_failure_count", return_value=0):
        yield ssm
    utils._routers_cache.update(at=0.0, value=None)


class TestPromptRouters:
    def test_reads_the_routers_by_name_with_model_ids(self):
        from utils import prompt_routers
        routers = prompt_routers()
        assert routers["nova"]["arn"] == ROUTER_ARN
        assert routers["byo"]["models"] == ["eu.amazon.nova-lite-v1:0", "eu.amazon.nova-pro-v1:0"]

    def test_none_without_the_parameter(self, monkeypatch):
        from utils import prompt_routers
        monkeypatch.delenv("PROMPT_ROUTERS_PARAMETER")
        assert prompt_routers() == {}

    def test_read_once_while_warm(self, _routers):
        from utils import prompt_routers
        prompt_routers()
        prompt_routers()
        assert _routers.get_parameter.call_count == 1

    def test_the_last_value_is_kept_when_ssm_fails(self, _routers):
        import utils
        utils.prompt_routers()
        utils._routers_cache["at"] = 0.0
        _routers.get_parameter.side_effect = RuntimeError("ssm down")
        assert "nova" in utils.prompt_routers()


class TestPromptRouterProblem:
    def test_a_configured_router_on_simple_rag_is_fine(self):
        from utils import prompt_router_problem
        assert prompt_router_problem("prompt-router:nova", STANDARD, "simple-rag") is None

    def test_a_router_not_in_the_config(self):
        from utils import prompt_router_problem
        assert "isn't configured" in prompt_router_problem("prompt-router:gone", STANDARD, "simple-rag")

    def test_a_runtime_that_doesnt_route(self):
        from utils import prompt_router_problem
        assert "doesn't use prompt routers" in prompt_router_problem("prompt-router:nova", STANDARD, "strands")

    def test_a_raw_router_arn(self):
        from utils import prompt_router_problem
        assert "by name" in prompt_router_problem(ROUTER_ARN, STANDARD, "simple-rag")

    def test_switched_off_when_appconfig_drops_its_name(self, monkeypatch):
        from utils import prompt_router_problem
        monkeypatch.setenv("ALLOWED_MODEL_IDS", json.dumps(
            ["prompt-router:nova", "eu.amazon.nova-lite-v1:0", "eu.amazon.nova-pro-v1:0"]))
        flags = {**STANDARD, "allowedModelIds": ["eu.amazon.nova-lite-v1:0", "eu.amazon.nova-pro-v1:0"]}
        assert "switched off" in prompt_router_problem("prompt-router:nova", flags, "simple-rag")

    def test_switched_off_when_appconfig_drops_either_model(self, monkeypatch):
        # Otherwise a model taken out of use would still be called through the router
        from utils import prompt_router_problem
        monkeypatch.setenv("ALLOWED_MODEL_IDS", json.dumps(
            ["prompt-router:nova", "eu.amazon.nova-lite-v1:0", "eu.amazon.nova-pro-v1:0"]))
        flags = {**STANDARD, "allowedModelIds": ["prompt-router:nova", "eu.amazon.nova-lite-v1:0"]}
        problem = prompt_router_problem("prompt-router:nova", flags, "simple-rag")
        assert "switched off" in problem and "nova-pro" in problem


class TestResolveModelsWithRouters:
    def test_a_router_name_becomes_its_arn_with_the_routers_fallback(self):
        from utils import resolve_models
        assert resolve_models(SIMPLE_RAG, STANDARD) == (ROUTER_ARN, "router-fallback")

    def test_the_use_cases_own_fallback_wins_over_the_routers(self):
        from utils import resolve_models
        use_case = {**SIMPLE_RAG, "fallbackModelId": "own-fallback"}
        assert resolve_models(use_case, STANDARD) == (ROUTER_ARN, "own-fallback")

    def test_a_router_without_a_fallback_gets_the_standard_one(self):
        from utils import resolve_models
        use_case = {**SIMPLE_RAG, "modelId": "prompt-router:byo"}
        assert resolve_models(use_case, STANDARD) == (STORED["byo"]["arn"], "standard-fallback")

    def test_a_removed_router_answers_with_the_standard_model_and_warns(self):
        from utils import resolve_models
        use_case = {**SIMPLE_RAG, "modelId": "prompt-router:gone"}
        with patch("utils.single_metric") as single, patch("utils.logger.warning") as warning:
            assert resolve_models(use_case, STANDARD) == ("standard", "standard-fallback")
        assert single.call_args.args[0] == "UseCaseModelNotAllowed"
        assert warning.call_args.args[0] == "use_case_prompt_router_unavailable"

    def test_a_removed_router_answers_with_the_use_cases_own_fallback_first(self):
        from utils import resolve_models
        use_case = {**SIMPLE_RAG, "modelId": "prompt-router:gone", "fallbackModelId": "own-fallback"}
        assert resolve_models(use_case, STANDARD) == ("own-fallback", "standard-fallback")

    def test_a_router_on_another_runtime_isnt_used(self):
        from utils import resolve_models
        use_case = {**SIMPLE_RAG, "runtime": "strands"}
        assert resolve_models(use_case, STANDARD) == ("standard", "standard-fallback")

    def test_a_router_as_fallback_is_never_used(self):
        from utils import resolve_models
        use_case = {"useCaseId": "uc", "runtime": "simple-rag", "fallbackModelId": "prompt-router:nova"}
        assert resolve_models(use_case, STANDARD) == ("standard", "standard-fallback")

    def test_an_override_of_the_router_name_replaces_it(self):
        from utils import resolve_models
        flags = {**STANDARD, "modelOverrides": {"prompt-router:nova": "replacement"}}
        assert resolve_models(SIMPLE_RAG, flags)[0] == "replacement"

    def test_the_circuit_counts_failures_against_the_router(self):
        from utils import resolve_models
        with patch("utils.get_model_failure_count", return_value=99):
            assert resolve_models(SIMPLE_RAG, STANDARD) == ("router-fallback", ROUTER_ARN)


class TestWithinDeployedModelsRefusesRouters:
    def test_a_model_flag_naming_a_router_gets_the_deploy_time_value(self, monkeypatch):
        from utils import within_deployed_models
        monkeypatch.setenv("BEDROCK_MODEL_ID", "deployed-model")
        assert within_deployed_models({"activeModel": "prompt-router:nova"})["activeModel"] == "deployed-model"
        assert within_deployed_models({"activeModel": ROUTER_ARN})["activeModel"] == "deployed-model"

    def test_an_override_to_a_router_is_dropped(self):
        from utils import within_deployed_models
        flags = within_deployed_models({"modelOverrides": {"a": "prompt-router:nova", "b": "c"}})
        assert flags["modelOverrides"] == {"b": "c"}


class TestRoutedCalls:
    def _trace(self, model: str) -> dict:
        return {"promptRouter": {"invokedModelId": f"{PROFILE}{model}"}}

    def test_invoke_model_counts_the_call_by_router_name_and_model(self):
        from utils import invoke_model
        client = MagicMock()
        client.converse.return_value = {
            "output": {"message": {"content": [{"text": "hi"}]}}, "usage": {"inputTokens": 1, "outputTokens": 1},
            "stopReason": "end_turn", "trace": self._trace("eu.amazon.nova-pro-v1:0")}
        metric = MagicMock()
        with patch("utils.get_bedrock_client", return_value=client), \
             patch("utils.single_metric") as single:
            single.return_value.__enter__.return_value = metric
            result = invoke_model(ROUTER_ARN, [{"role": "user", "content": "hi"}])
        assert result["modelUsed"] == f"{PROFILE}eu.amazon.nova-pro-v1:0"
        assert single.call_args.args[0] == "PromptRouterCalls"
        metric.add_dimension.assert_any_call("PromptRouter", "nova")
        metric.add_dimension.assert_any_call("InvokedModel", "eu.amazon.nova-pro-v1:0")

    def test_invoke_model_stream_reads_the_model_from_the_metadata_trace(self):
        from utils import invoke_model_stream
        client = MagicMock()
        client.converse_stream.return_value = {"stream": [
            {"contentBlockDelta": {"delta": {"text": "Hi"}}},
            {"messageStop": {"stopReason": "end_turn"}},
            {"metadata": {"usage": {"inputTokens": 1, "outputTokens": 1},
                          "trace": self._trace("eu.amazon.nova-lite-v1:0")}},
        ]}
        with patch("utils.get_bedrock_client", return_value=client), patch("utils.single_metric"):
            gen = invoke_model_stream(ROUTER_ARN, [{"role": "user", "content": "hi"}])
            chunks = []
            try:
                while True:
                    chunks.append(next(gen))
            except StopIteration as done:
                summary = done.value
        assert chunks == ["Hi"]
        assert summary["modelUsed"] == f"{PROFILE}eu.amazon.nova-lite-v1:0"

    def test_a_plain_model_call_isnt_counted_as_routed(self):
        from utils import invoke_model
        client = MagicMock()
        client.converse.return_value = {
            "output": {"message": {"content": [{"text": "hi"}]}}, "usage": {"inputTokens": 1, "outputTokens": 1},
            "stopReason": "end_turn"}
        with patch("utils.get_bedrock_client", return_value=client), patch("utils.single_metric") as single:
            invoke_model("standard", [{"role": "user", "content": "hi"}])
        single.assert_not_called()
