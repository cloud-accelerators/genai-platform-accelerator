"""Unit tests for circuit breaker model failover logic."""

import os
from unittest.mock import patch

# Minimal env so utils and handler can be imported without real AWS
os.environ.setdefault("BEDROCK_MODEL_ID",             "anthropic.claude-3-5-sonnet-20241022-v2:0")
os.environ.setdefault("FALLBACK_MODEL_ID",            "anthropic.claude-3-haiku-20240307-v1:0")
os.environ.setdefault("MODEL_FAILOVER_THRESHOLD",     "5")
os.environ.setdefault("COST_BUDGET_TABLE",            "accelerator-cost-budgets")
os.environ.setdefault("APPCONFIG_APP_ID",             "")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",           "amazon.titan-embed-text-v2:0")

class TestApplyModelFailover:
    def _apply(self, flags: dict, failure_count: int = 0, threshold: int = 5):
        from handler import _apply_model_failover

        with patch("handler.get_model_failure_count", return_value=failure_count):
            return _apply_model_failover(flags)

    def test_below_threshold_keeps_active_model(self):
        flags = {"activeModel": "primary", "fallbackModel": "fallback"}
        result = self._apply(flags, failure_count=4, threshold=5)
        assert result["activeModel"] == "primary"

    def test_at_threshold_promotes_fallback(self):
        flags = {"activeModel": "primary", "fallbackModel": "fallback"}
        result = self._apply(flags, failure_count=5, threshold=5)
        assert result["activeModel"] == "fallback"

    def test_no_fallback_configured_leaves_flags_unchanged(self):
        flags = {"activeModel": "primary", "fallbackModel": ""}
        result = self._apply(flags, failure_count=99)
        assert result["activeModel"] == "primary"

    def test_same_model_skips_check(self):
        flags = {"activeModel": "same-model", "fallbackModel": "same-model"}
        result = self._apply(flags, failure_count=99)
        assert result["activeModel"] == "same-model"

    def test_other_flags_preserved_after_promotion(self):
        flags = {
            "activeModel": "primary",
            "fallbackModel": "fallback",
            "enableAI": True,
            "maintenanceMode": False,
        }
        result = self._apply(flags, failure_count=10)
        assert result["activeModel"] == "fallback"
        assert result["enableAI"] is True
        assert result["maintenanceMode"] is False
