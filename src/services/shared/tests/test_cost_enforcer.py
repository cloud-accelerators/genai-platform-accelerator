"""Unit tests for CostEnforcer in shared utils."""

import os
from unittest.mock import MagicMock, patch

import pytest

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


# ── Budgets from the AppConfig flags ─────────────────────────────────────────

def test_flag_budgets_override_the_env_budgets():
    enforcer = _make_enforcer(user_tokens=150, global_tokens=1500)
    allowed, _ = enforcer.check_budget("user-a", global_budget=2000, per_user_budget=200)
    assert allowed is True


def test_lower_flag_budget_blocks_sooner():
    enforcer = _make_enforcer(user_tokens=60, global_tokens=0)
    allowed, reason = enforcer.check_budget("user-a", per_user_budget=50)
    assert allowed is False
    assert "user daily" in reason


def test_whole_float_flag_budget_is_used():
    enforcer = _make_enforcer(user_tokens=150, global_tokens=0)
    allowed, _ = enforcer.check_budget("user-a", per_user_budget=200.0)
    assert allowed is True


@pytest.mark.parametrize("bad", [0, -5, "200", True, 150.5, [200]])
def test_invalid_flag_budget_falls_back_to_the_env_budget(bad):
    enforcer = _make_enforcer(user_tokens=100, global_tokens=0)
    with patch("utils.logger") as logger:
        allowed, _ = enforcer.check_budget("user-a", per_user_budget=bad)
    assert allowed is False  # the env budget of 100 applies
    assert logger.warning.call_args_list[0].args == ("budget_override_invalid",)


# ── Budgets that can't be checked, and use that can't be recorded ────────────

def _failing_for(failing: str, used: int = 0):
    """An enforcer whose table can't read keys containing `failing`; the others have used `used` tokens."""
    enforcer = _make_enforcer()

    def get_item(Key):
        if failing in Key["budgetKey"]:
            raise RuntimeError("DynamoDB is unavailable")
        return {"Item": {"tokensUsed": used}}
    enforcer._table.get_item.side_effect = get_item
    return enforcer


@pytest.mark.parametrize("failing", ["user:", "global:"])
def test_a_budget_that_cant_be_checked_refuses_and_is_counted(failing):
    from utils import BudgetUncheckedError
    with patch("utils._count_budget_table_error") as count, pytest.raises(BudgetUncheckedError):
        _failing_for(failing).check_budget("user-a")
    count.assert_called_once()


@pytest.mark.parametrize("failing", ["user:", "global:"])
def test_the_override_allows_it_but_still_counts_the_error(failing):
    with patch("utils._count_budget_table_error") as count:
        assert _failing_for(failing).check_budget("user-a", allow_unchecked=True) == (True, "")
    count.assert_called_once()


@pytest.mark.parametrize("override", [False, True])
def test_a_used_up_budget_refuses_even_if_the_other_cant_be_checked(override):
    allowed, reason = _failing_for("user:", used=1000).check_budget("user-a", allow_unchecked=override)
    assert allowed is False
    assert "global daily" in reason


def test_a_use_case_budget_that_cant_be_checked():
    from utils import BudgetUncheckedError
    with patch("utils._count_budget_table_error") as count:
        with pytest.raises(BudgetUncheckedError):
            _failing_for("usecase:").check_use_case_budget("hr", 100)
        assert _failing_for("usecase:").check_use_case_budget("hr", 100, allow_unchecked=True) == (True, "")
        # With no budget there's nothing to check
        assert _failing_for("usecase:").check_use_case_budget("hr", 0) == (True, "")
    assert count.call_count == 2


def test_the_override_does_not_lift_a_used_up_use_case_budget():
    allowed, _ = _failing_for("none", used=100).check_use_case_budget("hr", 100, allow_unchecked=True)
    assert allowed is False


def test_use_that_cant_be_recorded_is_counted_and_the_other_counters_still_updated():
    enforcer = _make_enforcer()
    enforcer._table.update_item.side_effect = [RuntimeError("unavailable"), {}, {}]
    with patch("utils._count_budget_table_error") as count:
        enforcer.record_usage("user-a", 50, "hr")
    count.assert_called_once()
    assert enforcer._table.update_item.call_count == 3


def test_no_use_writes_nothing():
    enforcer = _make_enforcer()
    enforcer.record_usage("user-a", 0, "hr")
    enforcer._table.update_item.assert_not_called()


def test_the_error_metric_stays_out_of_the_callers_dimensions(capsys):
    """The alarm watches the service dimension alone; the router adds UseCaseId to its other metrics."""
    import json

    import utils
    utils.metrics.add_dimension(name="UseCaseId", value="hr")
    try:
        utils._count_budget_table_error()
    finally:
        utils.metrics.clear_metrics()
    emitted = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert "BudgetTableErrors" in emitted
    assert "UseCaseId" not in emitted


@pytest.mark.parametrize(("result", "tokens"), [
    ({"inputTokens": 10, "outputTokens": 5}, 15),
    ({"error": "failed", "inputTokens": 10}, 10),
    ({"inputTokens": None, "outputTokens": None}, 0),
    ({}, 0),
])
def test_tokens_used(result, tokens):
    from utils import tokens_used
    assert tokens_used(result) == tokens
