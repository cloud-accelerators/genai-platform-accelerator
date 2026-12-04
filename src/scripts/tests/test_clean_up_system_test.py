"""Tests for clean_up_system_test.py: finding pending reviews' workflows, with a mocked Step Functions client."""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clean_up_system_test import SystemTestCleanUp  # noqa: E402
from resource_names import ResourceNames  # noqa: E402

CONFIG = {"appName": "gen-ai-accelerator"}
MACHINE = "arn:aws:states:eu-west-1:111122223333:stateMachine:gen-ai-accelerator-hitl-workflow"


def paginator(pages: list[dict]) -> MagicMock:
    p = MagicMock()
    p.paginate.return_value = pages
    return p


def clean_up(executions: dict[str, str]) -> SystemTestCleanUp:
    """A clean-up whose review workflow has running executions {arn: requestId}."""
    c = SystemTestCleanUp.__new__(SystemTestCleanUp)
    c.names = ResourceNames(CONFIG, "111122223333", "eu-west-1")
    c.sfn = MagicMock()
    machines = [{"name": "gen-ai-accelerator-hitl-workflow", "stateMachineArn": MACHINE},
                {"name": "gen-ai-accelerator-agent-execution", "stateMachineArn": "other"}]
    c.sfn.get_paginator.side_effect = lambda op: paginator(
        [{"stateMachines": machines}] if op == "list_state_machines"
        else [{"executions": [{"executionArn": arn} for arn in executions]}])
    c.sfn.describe_execution.side_effect = lambda executionArn: {
        "input": json.dumps({"requestId": executions[executionArn]})}
    return c


def test_matches_running_workflows_to_reviews_by_request():
    c = clean_up({"exec-1": "req-1", "exec-2": "req-other"})
    found = c.find_review_workflows([{"reviewId": "rev-1", "requestId": "req-1"},
                                     {"reviewId": "rev-2", "requestId": "req-2"}])
    assert found == {"rev-1": "exec-1"}


def test_only_lists_running_executions_of_the_review_workflow():
    c = clean_up({"exec-1": "req-1"})
    executions = paginator([{"executions": []}])
    c.sfn.get_paginator.side_effect = lambda op: paginator(
        [{"stateMachines": [{"name": "gen-ai-accelerator-hitl-workflow", "stateMachineArn": MACHINE},
                            {"name": "gen-ai-accelerator-agent-execution", "stateMachineArn": "other"}]}]
    ) if op == "list_state_machines" else executions
    c.find_review_workflows([{"reviewId": "rev-1", "requestId": "req-1"}])
    executions.paginate.assert_called_once_with(stateMachineArn=MACHINE, statusFilter="RUNNING")


def test_reviews_without_a_request_list_nothing():
    c = clean_up({"exec-1": "req-1"})
    assert c.find_review_workflows([{"reviewId": "rev-1"}]) == {}
    c.sfn.get_paginator.assert_not_called()
