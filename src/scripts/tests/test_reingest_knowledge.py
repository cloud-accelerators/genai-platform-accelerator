"""Tests for reingest_knowledge.py: planning through the knowledge-index Lambda and starting each job, with a mocked Lambda client."""

import io
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reingest_knowledge import LambdaError, plan_request, run  # noqa: E402

FUNCTION = "gen-ai-accelerator-knowledge-index"
MOVE = {"move": {"useCaseId": "legal", "fromIndex": "legal", "fromBackend": "bedrock-kb",
                 "toIndex": "legal", "toBackend": "s3vectors"}, "useCaseIds": ["legal"], "documents": 3}
REINDEX = {"reindex": {"index": "legal", "backend": "s3vectors"}, "useCaseIds": ["contracts", "legal"],
           "documents": 5}


def lambda_client(plan: dict, error: bool = False) -> MagicMock:
    """A Lambda client whose synchronous invocations return the plan."""
    client = MagicMock()
    response = {"Payload": io.BytesIO(json.dumps(plan).encode())}
    if error:
        response["FunctionError"] = "Unhandled"
    client.invoke.side_effect = lambda **kw: (response if kw["InvocationType"] == "RequestResponse"
                                              else {"StatusCode": 202})
    return client


def started(client: MagicMock) -> list[dict]:
    return [json.loads(c.kwargs["Payload"]) for c in client.invoke.call_args_list
            if c.kwargs["InvocationType"] == "Event"]


def test_a_dry_run_lists_the_jobs_and_starts_none(capsys):
    client = lambda_client({"jobs": [MOVE]})
    assert run(client, FUNCTION, "backend", "bedrock-kb", queue=False) == 0
    assert started(client) == []
    assert "move legal: index legal, bedrock-kb → s3vectors; 3 documents" in capsys.readouterr().out


def test_one_document_is_singular(capsys):
    run(lambda_client({"jobs": [{**MOVE, "documents": 1}]}), FUNCTION, "backend", "bedrock-kb", queue=False)
    assert "s3vectors; 1 document\n" in capsys.readouterr().out


def test_queue_starts_each_job_without_the_plans_counts():
    client = lambda_client({"jobs": [MOVE, REINDEX]})
    assert run(client, FUNCTION, "embedding-model", None, queue=True) == 2
    assert started(client) == [{"move": MOVE["move"]}, {"reindex": REINDEX["reindex"]}]


def test_nothing_to_do_starts_nothing(capsys):
    client = lambda_client({"jobs": []})
    assert run(client, FUNCTION, "embedding-model", None, queue=True) == 0
    assert "Nothing to re-ingest" in capsys.readouterr().out


def test_a_refused_plan_raises_its_message():
    client = lambda_client({"errorMessage": "fromBackend must name the deployment's backend"}, error=True)
    with pytest.raises(LambdaError, match="fromBackend"):
        run(client, FUNCTION, "backend", "s3vectors", queue=True)


def test_plan_requests_name_the_lambdas_change():
    assert plan_request("embedding-model", None) == {"plan": {"change": "embeddingModel"}}
    assert plan_request("backend", "opensearch") == {"plan": {"change": "backend", "fromBackend": "opensearch"}}
