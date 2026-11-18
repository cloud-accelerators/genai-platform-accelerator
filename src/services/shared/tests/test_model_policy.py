"""Unit tests for the models a use case may use: allowed_model_ids, override_model and resolve_models."""

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("BEDROCK_MODEL_ID",             "eu.anthropic.claude-sonnet-4-6")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")

STANDARD = {"activeModel": "standard", "fallbackModel": "standard-fallback"}


@pytest.fixture(autouse=True)
def _no_deploy_time_list(monkeypatch):
    monkeypatch.delenv("ALLOWED_MODEL_IDS", raising=False)


@pytest.fixture(autouse=True)
def _circuit_closed():
    with patch("utils.get_model_failure_count", return_value=0):
        yield


class TestAllowedModelIds:
    def test_none_without_a_list(self):
        from utils import allowed_model_ids
        assert allowed_model_ids(STANDARD) is None
        assert allowed_model_ids({**STANDARD, "allowedModelIds": []}) is None

    def test_the_list_and_the_deployments_own_models(self):
        from utils import allowed_model_ids
        flags = {**STANDARD, "judgeModel": "judge", "allowedModelIds": ["listed"]}
        assert allowed_model_ids(flags) == {"listed", "standard", "standard-fallback", "judge"}

    def test_the_deploy_time_list_when_the_flags_have_none(self, monkeypatch):
        from utils import allowed_model_ids
        monkeypatch.setenv("ALLOWED_MODEL_IDS", '["from-env"]')
        assert "from-env" in allowed_model_ids(STANDARD)

    def test_the_flags_win_over_the_deploy_time_list(self, monkeypatch):
        from utils import allowed_model_ids
        monkeypatch.setenv("ALLOWED_MODEL_IDS", '["from-env"]')
        assert "from-env" not in allowed_model_ids({**STANDARD, "allowedModelIds": ["listed"]})


class TestResolveModels:
    def test_a_use_case_without_models_gets_the_standard_ones(self):
        from utils import resolve_models
        assert resolve_models({"useCaseId": "hr"}, STANDARD) == ("standard", "standard-fallback")

    def test_a_use_case_keeps_its_own_models_without_a_list(self):
        from utils import resolve_models
        use_case = {"useCaseId": "hr", "modelId": "own", "fallbackModelId": "own-fallback"}
        assert resolve_models(use_case, STANDARD) == ("own", "own-fallback")

    def test_an_allowed_model_is_kept(self):
        from utils import resolve_models
        flags = {**STANDARD, "allowedModelIds": ["own"]}
        assert resolve_models({"useCaseId": "hr", "modelId": "own"}, flags) == ("own", "standard-fallback")

    def test_a_model_that_isnt_allowed_gets_the_standard_one_with_a_warning(self):
        from utils import resolve_models
        flags = {**STANDARD, "allowedModelIds": ["other"]}
        use_case = {"useCaseId": "hr", "modelId": "own", "fallbackModelId": "own-fallback"}
        with patch("utils.metrics.add_metric") as add_metric, patch("utils.logger.warning") as warning:
            assert resolve_models(use_case, flags) == ("standard", "standard-fallback")
        assert [c.args[0] for c in add_metric.call_args_list] == ["UseCaseModelNotAllowed"] * 2
        assert warning.call_args.args[0] == "use_case_model_not_allowed"

    def test_an_override_replaces_the_model_it_names(self):
        from utils import resolve_models
        flags = {**STANDARD, "modelOverrides": {"standard": "replacement"}}
        assert resolve_models({"useCaseId": "hr"}, flags) == ("replacement", "standard-fallback")

    def test_an_override_applies_to_a_use_cases_own_model_too(self):
        from utils import resolve_models
        flags = {**STANDARD, "modelOverrides": {"own-fallback": "replacement"}}
        use_case = {"useCaseId": "hr", "modelId": "own", "fallbackModelId": "own-fallback"}
        assert resolve_models(use_case, flags) == ("own", "replacement")

    def test_the_circuit_is_checked_last(self):
        from utils import resolve_models
        flags = {**STANDARD, "modelOverrides": {"standard": "replacement"}}
        with patch("utils.get_model_failure_count", side_effect=lambda m: 99 if m == "replacement" else 0):
            assert resolve_models({"useCaseId": "hr"}, flags) == ("standard-fallback", "replacement")


@pytest.mark.parametrize("overrides", [None, {}, {"other": "x"}, {"standard": ""}, "not-a-map"])
def test_override_model_leaves_a_model_without_a_replacement(overrides):
    from utils import override_model
    assert override_model("standard", {"modelOverrides": overrides}) == "standard"
