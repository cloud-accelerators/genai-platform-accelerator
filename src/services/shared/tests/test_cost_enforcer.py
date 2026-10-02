"""Unit tests for CostEnforcer in shared utils."""

import os
from unittest.mock import MagicMock, patch

os.environ.setdefault("COST_BUDGET_TABLE",            "accelerator-cost-budgets")
os.environ.setdefault("GLOBAL_DAILY_TOKEN_BUDGET",    "1000")
os.environ.setdefault("PER_USER_DAILY_TOKEN_BUDGET",  "100")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",      "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",           "amazon.titan-embed-text-v2:0")

def _make_enforcer(user_tokens: int = 0, global_tokens: int = 0):
    from utils import CostEnforcer
    mock_table = MagicMock()

    def get_item(Key):
        key = Key["budgetKey"]
        if "user:" in key:
            return {"Item": {"tokensUsed": user_tokens}} if user_tokens else {}
        return {"Item": {"tokensUsed": global_tokens}} if global_tokens else {}

    mock_table.get_item.side_effect = get_item

    with patch("utils.get_dynamodb_resource") as mock_db:
        mock_db.return_value.Table.return_value = mock_table
        enforcer = CostEnforcer()
        enforcer._table = mock_table
        enforcer._per_user_budget = 100
        enforcer._global_budget   = 1000
        return enforcer

def test_allows_when_under_budget():
    enforcer        = _make_enforcer(user_tokens=50, global_tokens=500)
    allowed, reason = enforcer.check_budget("user-a")
    assert allowed is True
    assert reason == ""

def test_blocks_when_user_over_budget():
    enforcer        = _make_enforcer(user_tokens=100, global_tokens=0)
    allowed, reason = enforcer.check_budget("user-a")
    assert allowed is False
    assert "user daily" in reason

def test_blocks_when_global_over_budget():
    enforcer        = _make_enforcer(user_tokens=0, global_tokens=1000)
    allowed, reason = enforcer.check_budget("user-a")
    assert allowed is False
    assert "global daily" in reason

def test_allows_first_use():
    enforcer        = _make_enforcer(user_tokens=0, global_tokens=0)
    allowed, reason = enforcer.check_budget("new-user")
    assert allowed is True
