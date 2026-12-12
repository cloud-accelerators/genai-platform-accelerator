"""Unit tests for the rerank model a use case may use: allowed_rerank_model_ids and rerank_model."""

import json
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")

AMAZON = "amazon.rerank-v1:0"
COHERE = "cohere.rerank-v3-5:0"


@pytest.fixture(autouse=True)
def _deployment_reranks(monkeypatch):
    monkeypatch.setenv("RERANK_MODEL_ID", AMAZON)
    monkeypatch.delenv("ALLOWED_RERANK_MODEL_IDS", raising=False)


class TestAllowedRerankModelIds:
    def test_none_when_the_deployment_reranks_nothing(self, monkeypatch):
        from utils import allowed_rerank_model_ids
        monkeypatch.setenv("RERANK_MODEL_ID", "")
        assert allowed_rerank_model_ids() is None

    def test_every_known_model_and_the_deployments_without_a_list(self, monkeypatch):
        from utils import allowed_rerank_model_ids
        monkeypatch.setenv("RERANK_MODEL_ID", "acme.rerank-v9:0")
        monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", "[]")
        assert allowed_rerank_model_ids() == {AMAZON, COHERE, "acme.rerank-v9:0"}

    def test_only_the_listed_models_with_a_list(self, monkeypatch):
        from utils import allowed_rerank_model_ids
        monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", json.dumps([AMAZON]))
        assert allowed_rerank_model_ids() == {AMAZON}

    def test_an_unreadable_list_allows_the_known_models(self, monkeypatch):
        from utils import allowed_rerank_model_ids
        monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", "not json")
        assert allowed_rerank_model_ids() == {AMAZON, COHERE}

    def test_the_known_models_match_the_config_check(self):
        from utils import KNOWN_RERANK_MODELS
        config = (Path(__file__).parents[3] / "infra/lib/config.ts").read_text()
        block = re.search(r"KNOWN_RERANK_MODELS = new Set\(\[(.*?)\]\)", config, re.DOTALL)
        assert block and re.findall(r'"([^"]+)"', block[1]) == list(KNOWN_RERANK_MODELS)


class TestRerankModel:
    def test_the_deployments_model_when_the_use_case_names_none(self):
        from utils import rerank_model
        assert rerank_model(None) == AMAZON
        assert rerank_model("") == AMAZON

    def test_the_use_cases_own_model_when_allowed(self):
        from utils import rerank_model
        assert rerank_model(COHERE) == COHERE

    def test_the_deployments_model_when_the_use_cases_was_taken_off_the_list(self, monkeypatch):
        from utils import rerank_model
        monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", json.dumps([AMAZON]))
        assert rerank_model(COHERE) == AMAZON

    def test_nothing_when_the_deployment_reranks_nothing(self, monkeypatch):
        from utils import rerank_model
        monkeypatch.setenv("RERANK_MODEL_ID", "")
        assert rerank_model(COHERE) == ""


def test_rerank_model_arn_is_in_the_rerank_region():
    from utils import rerank_model_arn
    assert rerank_model_arn(AMAZON, "eu-central-1") == \
        "arn:aws:bedrock:eu-central-1::foundation-model/amazon.rerank-v1:0"
