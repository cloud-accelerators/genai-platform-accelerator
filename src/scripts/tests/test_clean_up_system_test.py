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


# ── OpenSearch Serverless indexes ─────────────────────────────────────────────

def lambda_reply(payload: dict, error: bool = False) -> dict:
    body = MagicMock()
    body.read.return_value = json.dumps(payload).encode()
    return {"Payload": body, **({"FunctionError": "Unhandled"} if error else {})}


def index_clean_up(listed: dict, others: list[dict]) -> SystemTestCleanUp:
    """A clean-up of system-test whose knowledge-index Lambda lists these indexes."""
    c = SystemTestCleanUp.__new__(SystemTestCleanUp)
    c.names = ResourceNames(CONFIG, "111122223333", "eu-west-1")
    c.use_cases = ["system-test", "system-test-move"]
    c.registry = MagicMock()
    c.registry.scan.return_value = {"Items": others}
    c.lambda_ = MagicMock()
    c.lambda_.invoke.return_value = lambda_reply({"orphans": [], "indexes": listed})
    return c


def test_lists_the_test_use_cases_opensearch_indexes_through_the_lambda():
    c = index_clean_up({"opensearch": ["system-test", "system-test-move-b", "hr"], "s3vectors": ["system-test-move"]},
                       others=[{"knowledgeIndexName": "hr"}])
    records = [{"useCaseId": "system-test"}, {"useCaseId": "system-test-move", "knowledgeIndexName": "system-test-move-b"}]

    assert c.find_opensearch_indexes(records) == ["system-test", "system-test-move-b"]
    sent = c.lambda_.invoke.call_args.kwargs
    assert sent["FunctionName"] == "gen-ai-accelerator-knowledge-index"
    assert json.loads(sent["Payload"]) == {"checkOrphans": True, "notify": False}


def test_an_index_another_use_case_uses_is_kept():
    c = index_clean_up({"opensearch": ["system-test"]}, others=[{"knowledgeIndexName": "system-test"}])
    assert c.find_opensearch_indexes([{"useCaseId": "system-test"}]) == []


def test_a_deployment_without_a_collection_lists_none():
    c = index_clean_up({"s3vectors": ["system-test"]}, others=[])
    assert c.find_opensearch_indexes([{"useCaseId": "system-test"}]) == []


def test_a_lambda_that_fails_lists_none(capsys):
    c = index_clean_up({}, others=[])
    c.lambda_.invoke.return_value = lambda_reply({"errorMessage": "boom"}, error=True)
    assert c.find_opensearch_indexes([{"useCaseId": "system-test"}]) == []
    assert "boom" in capsys.readouterr().out


# ── Recorded changes ──────────────────────────────────────────────────────────

def test_finds_only_the_test_use_cases_changes():
    c = index_clean_up({}, others=[])
    c.history = MagicMock()
    c.history.scan.return_value = {"Items": [{"useCaseId": "system-test", "changeId": "2026-12-29#1"}]}
    assert c.find_history() == [{"useCaseId": "system-test", "changeId": "2026-12-29#1"}]
    condition = c.history.scan.call_args.kwargs["FilterExpression"].get_expression()
    assert condition["values"][1] == ["system-test", "system-test-move"]
