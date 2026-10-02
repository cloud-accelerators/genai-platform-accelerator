"""Unit tests for use-case registry validation."""

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("USE_CASE_REGISTRY_TABLE",     "accelerator-use-case-registry")
os.environ.setdefault("METRICS_TABLE",               "accelerator-metrics")
os.environ.setdefault("POWERTOOLS_SERVICE_NAME",     "accelerator-test")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE","GenAIAccelerator")
os.environ.setdefault("EMBEDDING_MODEL_ID",          "amazon.titan-embed-text-v2:0")

def test_validate_missing_use_case_id():
    from handler import _validate
    err = _validate({"runtime": "simple-rag"})
    assert err is not None
    assert "useCaseId" in err

def test_validate_invalid_runtime():
    from handler import _validate
    err = _validate({"useCaseId": "x", "runtime": "magic-ai"})
    assert err is not None
    assert "runtime" in err

def test_validate_bedrock_agent_missing_ids():
    from handler import _validate
    err = _validate({"useCaseId": "x", "runtime": "bedrock-agent"})
    assert err is not None
    assert "bedrockAgentId" in err

def test_validate_bedrock_agent_valid():
    from handler import _validate
    err = _validate({
        "useCaseId": "x", "runtime": "bedrock-agent",
        "bedrockAgentId": "abc", "bedrockAgentAliasId": "def",
    })
    assert err is None

def test_validate_strands_missing_fn():
    from handler import _validate
    err = _validate({"useCaseId": "x", "runtime": "strands"})
    assert err is not None
    assert "strandsAgentFunctionName" in err

def test_validate_simple_rag_valid():
    from handler import _validate
    err = _validate({"useCaseId": "hr", "runtime": "simple-rag"})
    assert err is None

@pytest.mark.parametrize("runtime", ["simple-rag", "bedrock-agent", "strands", "pipeline"])
def test_all_valid_runtimes_accepted(runtime):
    from handler import VALID_RUNTIMES
    assert runtime in VALID_RUNTIMES

# ── pipeline ──────────────────────────────────────────────────────────────────
# The steps field is "pipeline" — the name pipeline-executor reads from
# useCaseConfig and the MultiAgentPipeline CDK construct writes.

PIPELINE_STEPS = [
    {"stepId": "research",  "useCaseId": "research-assistant", "description": "Find info"},
    {"stepId": "summarise", "useCaseId": "hr-assistant",       "description": "Summarise"},
]

def test_validate_pipeline_missing_steps():
    from handler import _validate
    err = _validate({"useCaseId": "x", "runtime": "pipeline"})
    assert err is not None
    assert "pipeline" in err

def test_validate_pipeline_empty_steps():
    from handler import _validate
    err = _validate({"useCaseId": "x", "runtime": "pipeline", "pipeline": []})
    assert err is not None

def test_validate_pipeline_rejects_steps_field_name():
    # "steps" was the registry's old name for this field; pipeline-executor
    # never read it, so it must not pass validation.
    from handler import _validate
    err = _validate({"useCaseId": "x", "runtime": "pipeline", "steps": PIPELINE_STEPS})
    assert err is not None

def test_validate_pipeline_valid():
    from handler import _validate
    err = _validate({"useCaseId": "x", "runtime": "pipeline", "pipeline": PIPELINE_STEPS})
    assert err is None

def test_create_pipeline_use_case_stores_pipeline_field(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    result = handler.create_use_case({
        "useCaseId": "research-pipeline", "runtime": "pipeline", "pipeline": PIPELINE_STEPS,
    })

    assert result["statusCode"] == 201
    item = mock_table.put_item.call_args.kwargs["Item"]
    assert item["pipeline"] == PIPELINE_STEPS
    assert "steps" not in item
