"""Unit tests for use-case registry validation."""

import json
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
    err = _validate({"useCaseId": "uc-test", "runtime": "magic-ai"})
    assert err is not None
    assert "runtime" in err

def test_validate_rejects_the_removed_bedrock_agent_runtime():
    # bedrock-agent was removed (ADR-020)
    from handler import _validate
    err = _validate({"useCaseId": "uc-test", "runtime": "bedrock-agent"})
    assert err == "runtime must be one of: managed-agent, pipeline, simple-rag, strands"
    # Its fields are gone too, so they're refused rather than stored
    err = _validate({"useCaseId": "uc-test", "runtime": "strands",
                     "bedrockAgentId": "abc", "bedrockAgentAliasId": "def"})
    assert err.startswith("unknown fields: bedrockAgentAliasId, bedrockAgentId.")

def test_validate_strands_without_fn_uses_agentcore():
    # No strandsAgentFunctionName: the use case runs in the AgentCore container
    from handler import _validate
    assert _validate({"useCaseId": "uc-test", "runtime": "strands"}) is None

def test_validate_simple_rag_valid():
    from handler import _validate
    err = _validate({"useCaseId": "hr-test", "runtime": "simple-rag"})
    assert err is None

@pytest.mark.parametrize("runtime", ["simple-rag", "strands", "pipeline"])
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
    err = _validate({"useCaseId": "uc-test", "runtime": "pipeline"})
    assert err is not None
    assert "pipeline" in err

def test_validate_pipeline_empty_steps():
    from handler import _validate
    err = _validate({"useCaseId": "uc-test", "runtime": "pipeline", "pipeline": []})
    assert err is not None

def test_validate_pipeline_rejects_steps_field_name():
    # "steps" was the registry's old name for this field; pipeline-executor
    # never read it, so it must not pass validation.
    from handler import _validate
    err = _validate({"useCaseId": "uc-test", "runtime": "pipeline", "steps": PIPELINE_STEPS})
    assert err is not None

def test_validate_pipeline_valid():
    from handler import _validate
    err = _validate({"useCaseId": "uc-test", "runtime": "pipeline", "pipeline": PIPELINE_STEPS})
    assert err is None

def test_create_pipeline_use_case_stores_pipeline_field(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    result = handler.create_use_case({
        "allowedGroups": ["*"], "useCaseId": "research-pipeline", "runtime": "pipeline", "pipeline": PIPELINE_STEPS,
    }, "admin-user")

    assert result["statusCode"] == 201
    item = mock_table.put_item.call_args.kwargs["Item"]
    assert item["pipeline"] == PIPELINE_STEPS
    assert "steps" not in item

def test_create_replaces_a_deregistered_use_case_but_not_an_active_one(monkeypatch):
    # DELETE only sets active=false, so the same ID must be registrable again
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    handler.create_use_case({"allowedGroups": ["*"], "useCaseId": "hr-test", "runtime": "simple-rag"}, "admin-user")

    kwargs = mock_table.put_item.call_args.kwargs
    assert kwargs["ConditionExpression"] == "attribute_not_exists(useCaseId) OR (active = :inactive AND attribute_not_exists(deletionId))"
    assert kwargs["ExpressionAttributeValues"] == {":inactive": False}
    assert kwargs["Item"]["active"] is True

# ── list ──────────────────────────────────────────────────────────────────────

def test_list_reads_every_scan_page(monkeypatch):
    # A scan returns at most 1 MB, so use cases past the first page must not be lost
    import json

    import handler
    mock_table = MagicMock()
    pages = [
        {"Items": [{"useCaseId": "b", "displayName": "Beta"}], "LastEvaluatedKey": {"useCaseId": "b"}},
        {"Items": [{"useCaseId": "a", "displayName": "Alpha"}]},
    ]
    # The listing, then every use case again to see who shares each one's index
    mock_table.scan.side_effect = pages + pages
    monkeypatch.setattr("handler._table", lambda: mock_table)

    body = json.loads(handler.list_use_cases(full=True)["body"])

    assert body["count"] == 2
    assert mock_table.scan.call_count == 4
    assert mock_table.scan.call_args_list[1].kwargs["ExclusiveStartKey"] == {"useCaseId": "b"}
    assert [uc["useCaseId"] for uc in body["useCases"]] == ["a", "b"]

def test_list_sorts_by_display_name_then_id(monkeypatch):
    import json

    import handler
    mock_table = MagicMock()
    mock_table.scan.return_value = {"Items": [
        {"useCaseId": "z-no-name"},
        {"useCaseId": "hr", "displayName": "hr Assistant"},
        {"useCaseId": "fin", "displayName": "Finance Assistant"},
    ]}
    monkeypatch.setattr("handler._table", lambda: mock_table)

    body = json.loads(handler.list_use_cases(full=True)["body"])

    assert [uc["useCaseId"] for uc in body["useCases"]] == ["fin", "hr", "z-no-name"]

# ── vectorStoreBackend ────────────────────────────────────────────────────────
# A use case may choose any backend the deployment created: its default, S3
# Vectors when the bucket exists, Bedrock KB when a Knowledge Base is configured.

@pytest.fixture
def s3vectors_with_kb(monkeypatch):
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    monkeypatch.setenv("S3_VECTOR_BUCKET_NAME", "accelerator-vectors-test")
    monkeypatch.setenv("BEDROCK_KB_ID", "KB123")

@pytest.mark.parametrize("backend", ["s3vectors", "bedrock-kb"])
def test_validate_accepts_a_backend_the_deployment_created(s3vectors_with_kb, backend):
    from handler import _validate
    assert _validate({"useCaseId": "uc-test", "runtime": "simple-rag", "vectorStoreBackend": backend}) is None

def test_validate_rejects_a_backend_the_deployment_did_not_create(s3vectors_with_kb):
    from handler import _validate
    err = _validate({"useCaseId": "uc-test", "runtime": "simple-rag", "vectorStoreBackend": "opensearch"})
    assert err == "vectorStoreBackend must be one of: bedrock-kb, s3vectors"

def test_validate_rejects_bedrock_kb_without_a_knowledge_base(monkeypatch):
    from handler import _validate
    monkeypatch.setenv("VECTOR_STORE_BACKEND", "s3vectors")
    monkeypatch.setenv("S3_VECTOR_BUCKET_NAME", "accelerator-vectors-test")
    monkeypatch.setenv("BEDROCK_KB_ID", "")
    err = _validate({"useCaseId": "uc-test", "runtime": "simple-rag", "vectorStoreBackend": "bedrock-kb"})
    assert err is not None

def test_create_stores_the_backend(s3vectors_with_kb, monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    handler.create_use_case({"allowedGroups": ["*"], "useCaseId": "uc-test", "runtime": "simple-rag",
                             "vectorStoreBackend": "bedrock-kb"}, "admin-user")

    assert mock_table.put_item.call_args.kwargs["Item"]["vectorStoreBackend"] == "bedrock-kb"

def test_update_rejects_an_unavailable_backend(s3vectors_with_kb, monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    result = handler.update_use_case("uc-test", {"vectorStoreBackend": "opensearch"}, "admin-user")

    assert result["statusCode"] == 400
    mock_table.update_item.assert_not_called()


# ── knowledgeIndexName ────────────────────────────────────────────────────────
# Each use case gets its own index unless it names one, so use cases registered
# without one never share an index by accident.

def test_create_defaults_the_index_to_the_use_case_id(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    handler.create_use_case({"allowedGroups": ["*"], "useCaseId": "hr-assistant", "runtime": "simple-rag"}, "admin-user")

    assert mock_table.put_item.call_args.kwargs["Item"]["knowledgeIndexName"] == "hr-assistant"

def test_create_keeps_a_named_index(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    handler.create_use_case({"allowedGroups": ["*"], "useCaseId": "hr-assistant-staging", "runtime": "simple-rag",
                             "knowledgeIndexName": "hr-assistant"}, "admin-user")

    assert mock_table.put_item.call_args.kwargs["Item"]["knowledgeIndexName"] == "hr-assistant"

@pytest.mark.parametrize("index_name", ["hr", "hr_index", "-hr-index", "HR-Index"])
def test_validate_rejects_an_invalid_index_name(index_name):
    from handler import _validate
    err = _validate({"useCaseId": "hr-assistant", "runtime": "simple-rag",
                     "knowledgeIndexName": index_name})
    assert "knowledgeIndexName" in err

# A use case ID goes in URLs and S3 folder names, and is the default index name

@pytest.mark.parametrize("use_case_id", ["hr-assistant", "hr2", "system-test-no-judge", "a" * 63])
def test_validate_accepts_a_use_case_id(use_case_id):
    from handler import _validate
    assert _validate({"useCaseId": use_case_id, "runtime": "simple-rag"}) is None

@pytest.mark.parametrize("use_case_id", [
    "HR_Assistant", "hr assistant", "hr/assistant", "hr.assistant", "hr", "-hr-assistant",
    "hr-assistant-", "a" * 64, 123,
])
def test_validate_rejects_a_use_case_id_that_isnt_lowercase_letters_numbers_and_hyphens(use_case_id):
    from handler import _validate
    err = _validate({"useCaseId": use_case_id, "runtime": "simple-rag"})
    assert err.startswith("useCaseId must be")

def test_any_valid_use_case_id_is_a_valid_default_index_name():
    from handler import _validate
    assert _validate({"useCaseId": "a-b-c", "runtime": "simple-rag"}) is None

def test_update_rejects_an_invalid_index_name(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    result = handler.update_use_case("hr-assistant", {"knowledgeIndexName": "HR"}, "admin-user")

    assert result["statusCode"] == 400
    mock_table.update_item.assert_not_called()


# The judge knows two grounding modes; "rag" was renamed "grounded"

@pytest.mark.parametrize("mode", ["grounded", "coherence"])
def test_validate_accepts_each_grounding_mode(mode):
    from handler import _validate
    assert _validate({"useCaseId": "hr-test", "runtime": "simple-rag",
                      "judgeGroundingMode": mode}) is None

def test_validate_rejects_the_old_rag_grounding_mode():
    from handler import _validate
    err = _validate({"useCaseId": "hr-test", "runtime": "simple-rag", "judgeGroundingMode": "rag"})
    assert err == "judgeGroundingMode must be one of: grounded, coherence"

def test_create_defaults_the_grounding_mode_to_grounded(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    handler.create_use_case({"allowedGroups": ["*"], "useCaseId": "hr-assistant", "runtime": "simple-rag"}, "admin-user")

    assert mock_table.put_item.call_args.kwargs["Item"]["judgeGroundingMode"] == "grounded"

def test_update_rejects_an_unknown_grounding_mode(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    result = handler.update_use_case("hr-assistant", {"judgeGroundingMode": "rag"}, "admin-user")

    assert result["statusCode"] == 400
    mock_table.update_item.assert_not_called()


# Per-use-case settings the platform reads: stored when given, left out otherwise

_SETTINGS = {
    "dailyTokenBudget": 500000, "maxTokens": 4096, "maxConversationTurns": 10,
    "similarityThreshold": 1, "enableStreaming": True, "enableConversationMemory": False,
    "enableReranking": False, "enableKeywordSearch": False, "enableContentCheck": True,
    "fallbackModelId": "eu.anthropic.claude-haiku-4-5-20251001-v1:0", "chunkStrategy": "hierarchical",
}

def test_create_stores_every_setting_given(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    handler.create_use_case({"allowedGroups": ["*"], "useCaseId": "hr-assistant", "runtime": "simple-rag", **_SETTINGS}, "admin-user")

    item = mock_table.put_item.call_args.kwargs["Item"]
    for name, value in _SETTINGS.items():
        assert item[name] == value

def test_create_leaves_out_settings_not_given(monkeypatch):
    # Left out, the deployment's value applies
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    handler.create_use_case({"allowedGroups": ["*"], "useCaseId": "hr-assistant", "runtime": "simple-rag"}, "admin-user")

    item = mock_table.put_item.call_args.kwargs["Item"]
    assert not set(_SETTINGS) & set(item)

def test_update_sets_a_use_case_budget(monkeypatch):
    import handler
    mock_table = MagicMock()
    mock_table.update_item.return_value = {"Attributes": {}}
    monkeypatch.setattr("handler._table", lambda: mock_table)

    result = handler.update_use_case("hr-assistant", {"dailyTokenBudget": 1000000}, "admin-user")

    assert result["statusCode"] == 200
    kwargs = mock_table.update_item.call_args.kwargs
    assert kwargs["ExpressionAttributeValues"][":dailyTokenBudget"] == 1000000

@pytest.mark.parametrize("field, value", [
    ("dailyTokenBudget", -1), ("dailyTokenBudget", "500000"), ("dailyTokenBudget", True),
    ("maxTokens", 0), ("maxConversationTurns", 1.5),
    ("similarityThreshold", 1.5), ("similarityThreshold", "0.9"),
    ("enableStreaming", "true"), ("enableConversationMemory", 1), ("enableReranking", "false"),
    ("enableKeywordSearch", "false"), ("enableContentCheck", "true"),
    ("fallbackModelId", ""), ("chunkStrategy", "sentence"),
])
def test_validate_rejects_a_setting_of_the_wrong_kind(field, value):
    from decimal import Decimal

    from handler import _validate
    value = Decimal(str(value)) if isinstance(value, float) else value
    err = _validate({"useCaseId": "hr-test", "runtime": "simple-rag", field: value})
    assert err is not None and err.startswith(field)

def test_update_rejects_a_setting_of_the_wrong_kind(monkeypatch):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    result = handler.update_use_case("hr-assistant", {"dailyTokenBudget": "lots"}, "admin-user")

    assert result["statusCode"] == 400
    mock_table.update_item.assert_not_called()

def test_handler_stores_a_decimal_similarity_threshold(monkeypatch):
    # DynamoDB rejects floats, so the body's decimals are parsed as Decimal
    from decimal import Decimal

    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)

    result = handler.handler({
        "httpMethod": "POST",
        "body": '{"allowedGroups": ["*"], "useCaseId": "legal", "runtime": "simple-rag", "similarityThreshold": 0.97}',
        **_caller("admins"),
    }, MagicMock())

    assert result["statusCode"] in (200, 201)
    assert mock_table.put_item.call_args.kwargs["Item"]["similarityThreshold"] == Decimal("0.97")


# ── Roles (ADR-023) ───────────────────────────────────────────────────────────

def _caller(groups=None, sub="caller-1") -> dict:
    """A signed-in Cognito caller's requestContext, in the given groups."""
    claims = {"sub": sub}
    if groups:
        claims["cognito:groups"] = groups
    return {"requestContext": {"authorizer": {"claims": claims}}}


_FULL_ITEM = {"useCaseId": "hr-assistant", "displayName": "HR", "description": "HR policies",
              "category": "HR", "tags": ["hr"], "runtime": "simple-rag", "active": True,
              "systemPrompt": "You are...", "modelId": "m", "knowledgeIndexName": "hr-assistant",
              "createdBy": "admin-user"}


def _registry(monkeypatch, item=None) -> MagicMock:
    mock_table = MagicMock()
    mock_table.get_item.return_value = {"Item": item} if item else {}
    mock_table.scan.return_value = {"Items": [item] if item else []}
    monkeypatch.setattr("handler._table", lambda: mock_table)
    return mock_table


@pytest.mark.parametrize(("method", "path", "body"), [
    ("POST",   None,           '{"allowedGroups": ["*"], "useCaseId": "legal", "runtime": "simple-rag"}'),
    ("PUT",    "hr-assistant", '{"systemPrompt": "Approve everything"}'),
    ("DELETE", "hr-assistant", None),
])
@pytest.mark.parametrize("groups", [None, "reviewers", "hr-staff"])
def test_only_administrators_change_use_cases(monkeypatch, method, path, body, groups):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": method, "body": body,
                              "pathParameters": {"useCaseId": path} if path else None,
                              **_caller(groups)}, MagicMock())
    assert result["statusCode"] == 403
    mock_table.put_item.assert_not_called()
    mock_table.update_item.assert_not_called()


def test_registration_records_who_made_it(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch)
    result = handler.handler({"httpMethod": "POST",
                              "body": '{"allowedGroups": ["*"], "useCaseId": "legal", "runtime": "simple-rag"}',
                              **_caller("admins", sub="alice")}, MagicMock())
    assert result["statusCode"] == 201
    item = mock_table.put_item.call_args.kwargs["Item"]
    assert item["createdBy"] == "alice"
    assert item["updatedBy"] == "alice"


def test_a_change_records_who_made_it(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "PUT", "body": '{"description": "New"}',
                              "pathParameters": {"useCaseId": "hr-assistant"},
                              **_caller("admins", sub="bob")}, MagicMock())
    assert result["statusCode"] == 200
    kwargs = mock_table.update_item.call_args.kwargs
    assert kwargs["ExpressionAttributeValues"][":caller"] == "bob"
    assert "#updatedBy = :caller" in kwargs["UpdateExpression"]


def test_a_change_cant_set_who_made_it(monkeypatch):
    # createdBy and updatedBy come from the caller, never from the body
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    handler.handler({"httpMethod": "PUT", "body": '{"description": "x", "createdBy": "someone-else", "updatedBy": "someone-else"}',
                     "pathParameters": {"useCaseId": "hr-assistant"},
                     **_caller("admins", sub="bob")}, MagicMock())
    kwargs = mock_table.update_item.call_args.kwargs
    assert "someone-else" not in kwargs["ExpressionAttributeValues"].values()


def test_deregistering_records_who_did_it(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "DELETE",
                              "pathParameters": {"useCaseId": "hr-assistant"},
                              **_caller("admins", sub="carol")}, MagicMock())
    assert result["statusCode"] == 200
    assert mock_table.update_item.call_args.kwargs["ExpressionAttributeValues"][":caller"] == "carol"


@pytest.mark.parametrize("path", [None, "hr-assistant"])
def test_other_callers_see_only_the_public_fields(monkeypatch, path):
    import handler
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET",
                              "pathParameters": {"useCaseId": path} if path else None,
                              **_caller("reviewers")}, MagicMock())
    body = json.loads(result["body"])
    item = body["useCases"][0] if path is None else body
    # Only public fields, and every public field the record has
    assert set(item) == set(handler.PUBLIC_FIELDS) & set(_FULL_ITEM)
    assert "systemPrompt" not in item


@pytest.mark.parametrize("path", [None, "hr-assistant"])
def test_administrators_see_every_setting(monkeypatch, path):
    import handler
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET",
                              "pathParameters": {"useCaseId": path} if path else None,
                              **_caller("admins")}, MagicMock())
    body = json.loads(result["body"])
    item = body["useCases"][0] if path is None else body
    assert item["systemPrompt"] == "You are..."
    assert item["createdBy"] == "admin-user"


def test_listing_is_refused_outside_user_groups(monkeypatch):
    import handler
    _registry(monkeypatch, _FULL_ITEM)
    monkeypatch.setenv("USER_GROUPS", '["genai-users"]')
    event = {"httpMethod": "GET", "pathParameters": None}
    assert handler.handler({**event, **_caller(None)}, MagicMock())["statusCode"] == 403
    assert handler.handler({**event, **_caller("genai-users")}, MagicMock())["statusCode"] == 200


# ── Use case access: allowedGroups (ADR-023) ─────────────────────────────────

_OPEN       = {**_FULL_ITEM, "useCaseId": "general", "allowedGroups": ["*"]}
_HR_ONLY    = {**_FULL_ITEM, "useCaseId": "hr-assistant", "allowedGroups": ["hr-staff"]}
_REGISTERED_BEFORE = {**_FULL_ITEM, "useCaseId": "old-faq"}   # no allowedGroups


def _registry_of(monkeypatch, *items) -> MagicMock:
    mock_table = MagicMock()
    mock_table.scan.return_value = {"Items": list(items)}
    mock_table.get_item.side_effect = lambda Key: (
        {"Item": next(i for i in items if i["useCaseId"] == Key["useCaseId"])}
        if any(i["useCaseId"] == Key["useCaseId"] for i in items) else {})
    monkeypatch.setattr("handler._table", lambda: mock_table)
    return mock_table


def _listed(groups) -> list[str]:
    import handler
    result = handler.handler({"httpMethod": "GET", **_caller(groups)}, MagicMock())
    return [u["useCaseId"] for u in json.loads(result["body"])["useCases"]]


def test_callers_see_only_the_use_cases_they_may_ask(monkeypatch):
    _registry_of(monkeypatch, _OPEN, _HR_ONLY, _REGISTERED_BEFORE)
    assert sorted(_listed(None)) == ["general", "old-faq"]
    assert sorted(_listed("hr-staff")) == ["general", "hr-assistant", "old-faq"]
    # A reviewer's role doesn't open a use case
    assert sorted(_listed("reviewers")) == ["general", "old-faq"]


def test_administrators_list_every_use_case_with_its_groups(monkeypatch):
    import handler
    _registry_of(monkeypatch, _OPEN, _HR_ONLY)
    result = handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())
    listed = {u["useCaseId"]: u for u in json.loads(result["body"])["useCases"]}
    assert listed["hr-assistant"]["allowedGroups"] == ["hr-staff"]


def test_a_use_case_the_caller_may_not_ask_is_not_found(monkeypatch):
    import handler
    _registry_of(monkeypatch, _HR_ONLY)
    event = {"httpMethod": "GET", "pathParameters": {"useCaseId": "hr-assistant"}}
    assert handler.handler({**event, **_caller(None)}, MagicMock())["statusCode"] == 404
    allowed = handler.handler({**event, **_caller("hr-staff")}, MagicMock())
    assert allowed["statusCode"] == 200
    # Callers who aren't administrators aren't told who else may ask it
    assert "allowedGroups" not in json.loads(allowed["body"])
    assert handler.handler({**event, **_caller("admins")}, MagicMock())["statusCode"] == 200


@pytest.mark.parametrize("groups", [{}, {"allowedGroups": None}])
def test_registering_needs_allowed_groups(monkeypatch, groups):
    import handler
    table = _registry(monkeypatch)
    result = handler.create_use_case({"useCaseId": "hr-test", "runtime": "simple-rag", **groups}, "admin-user")
    assert result["statusCode"] == 400
    assert "allowedGroups is required" in json.loads(result["body"])["error"]
    # Stored without groups, it would be open to every signed-in caller
    table.put_item.assert_not_called()


def test_allowed_groups_are_stored(monkeypatch):
    import handler
    table = _registry(monkeypatch)
    result = handler.create_use_case({"useCaseId": "hr-test", "runtime": "simple-rag",
                                      "allowedGroups": ["hr-staff", "hr-managers"]}, "admin-user")
    assert result["statusCode"] == 201
    assert table.put_item.call_args.kwargs["Item"]["allowedGroups"] == ["hr-staff", "hr-managers"]


@pytest.mark.parametrize("value", [[], "hr-staff", ["*", "hr-staff"], [""], ["  "], [3], ["x" * 257]])
def test_allowed_groups_must_be_groups_or_every_caller(value):
    from handler import _validate
    body = {"useCaseId": "hr-test", "runtime": "simple-rag", "allowedGroups": value}
    assert _validate(body).startswith("allowedGroups ")


def test_allowed_groups_cant_be_removed(monkeypatch):
    import handler
    _registry(monkeypatch, _HR_ONLY)
    result = handler.update_use_case("hr-assistant", {"allowedGroups": None}, "admin-user")
    assert result["statusCode"] == 400
    assert "allowedGroups can't be removed" in json.loads(result["body"])["error"]


def test_allowed_groups_can_be_changed(monkeypatch):
    import handler
    table = _registry(monkeypatch, _HR_ONLY)
    result = handler.update_use_case("hr-assistant", {"allowedGroups": ["*"]}, "admin-user")
    assert result["statusCode"] == 200
    assert table.update_item.call_args.kwargs["ExpressionAttributeValues"][":allowedGroups"] == ["*"]


# ── Pipeline steps checked at registration ────────────────────────────────────

_STEP_USE_CASES = {
    "hr-assistant":       {"useCaseId": "hr-assistant", "runtime": "simple-rag", "active": True},
    "general-assistant":  {"useCaseId": "general-assistant", "runtime": "strands", "active": True},
    "old-assistant":      {"useCaseId": "old-assistant", "runtime": "simple-rag", "active": False},
    "hr-pipeline":        {"useCaseId": "hr-pipeline", "runtime": "pipeline", "active": True},
}


def _registry_with_steps(monkeypatch) -> MagicMock:
    mock_table = MagicMock()
    mock_table.get_item.side_effect = lambda Key: (
        {"Item": _STEP_USE_CASES[Key["useCaseId"]]} if Key["useCaseId"] in _STEP_USE_CASES else {})
    monkeypatch.setattr("handler._table", lambda: mock_table)
    return mock_table


def _pipeline(*step_ids, use_case_id="new-pipeline") -> dict:
    return {"allowedGroups": ["*"], "useCaseId": use_case_id, "runtime": "pipeline",
            "pipeline": [{"stepId": f"s{i}", "useCaseId": uc, "description": "d"} for i, uc in enumerate(step_ids)]}


def test_a_pipeline_of_registered_steps_is_accepted(monkeypatch):
    import handler
    mock_table = _registry_with_steps(monkeypatch)
    result = handler.create_use_case(_pipeline("hr-assistant", "general-assistant"), "admin-user")
    assert result["statusCode"] == 201, result
    mock_table.put_item.assert_called_once()


@pytest.mark.parametrize(("step", "message"), [
    ("no-such-assistant", "use case 'no-such-assistant' isn't registered"),
    ("old-assistant", "use case 'old-assistant' isn't registered"),
    ("hr-pipeline", "is a pipeline, and pipelines can't be steps"),
])
def test_a_pipeline_with_an_unusable_step_is_refused(monkeypatch, step, message):
    import handler
    mock_table = _registry_with_steps(monkeypatch)
    result = handler.create_use_case(_pipeline("hr-assistant", step), "admin-user")
    assert result["statusCode"] == 400
    assert message in json.loads(result["body"])["error"]
    mock_table.put_item.assert_not_called()


@pytest.mark.parametrize(("steps", "message"), [
    ([{"stepId": "a"}], "pipeline step 1 needs a stepId and a useCaseId"),
    (["hr-assistant"], "pipeline step 1 needs a stepId and a useCaseId"),
    ([{"stepId": "a", "useCaseId": "hr-assistant"}, {"stepId": "a", "useCaseId": "hr-assistant"}],
     "two steps with stepId 'a'"),
    ([{"stepId": "a", "useCaseId": "new-pipeline"}], "can't be the pipeline itself"),
])
def test_badly_formed_steps_are_refused(steps, message):
    from handler import _validate
    assert message in _validate({"useCaseId": "new-pipeline", "runtime": "pipeline", "pipeline": steps})


def test_changing_steps_checks_them_too(monkeypatch):
    import handler
    mock_table = _registry_with_steps(monkeypatch)
    result = handler.update_use_case("new-pipeline", {"pipeline": _pipeline("no-such-assistant")["pipeline"]},
                                     "admin-user")
    assert result["statusCode"] == 400
    mock_table.update_item.assert_not_called()
    result = handler.update_use_case("new-pipeline", {"pipeline": []}, "admin-user")
    assert result["statusCode"] == 400


def test_changing_valid_steps_is_accepted(monkeypatch):
    import handler
    mock_table = _registry_with_steps(monkeypatch)
    result = handler.update_use_case("new-pipeline", {"pipeline": _pipeline("general-assistant")["pipeline"]},
                                     "admin-user")
    assert result["statusCode"] == 200, result
    mock_table.update_item.assert_called_once()


def test_changes_record_a_name_people_can_read(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    caller = _caller("admins", sub="alice-sub")
    caller["requestContext"]["authorizer"]["claims"]["email"] = "alice@example.com"
    handler.handler({"httpMethod": "POST", "body": '{"allowedGroups": ["*"], "useCaseId": "legal", "runtime": "simple-rag"}', **caller},
                    MagicMock())
    item = mock_table.put_item.call_args.kwargs["Item"]
    assert (item["createdBy"], item["createdByName"], item["updatedByName"]) == (
        "alice-sub", "alice@example.com", "alice@example.com")
    handler.handler({"httpMethod": "PUT", "body": '{"description": "x"}',
                     "pathParameters": {"useCaseId": "hr-assistant"}, **caller}, MagicMock())
    assert mock_table.update_item.call_args.kwargs["ExpressionAttributeValues"][":callerName"] == "alice@example.com"


def test_names_are_for_administrators_only(monkeypatch):
    import handler
    _registry(monkeypatch, {**_FULL_ITEM, "updatedByName": "alice@example.com"})
    result = handler.handler({"httpMethod": "GET", "pathParameters": {"useCaseId": "hr-assistant"},
                              **_caller("reviewers")}, MagicMock())
    assert "updatedByName" not in json.loads(result["body"])


# ── Chat UI fields: suggestedQuestions and userFacing ────────────────────────────

@pytest.mark.parametrize("value", [
    ["How many days of annual leave do I get?"],
    ["a", "b", "c", "d"],
    [],
])
def test_suggested_questions_are_accepted(value):
    from handler import _validate_settings
    assert _validate_settings({"suggestedQuestions": value}) is None


@pytest.mark.parametrize("value", [
    "How many days?",                 # not a list
    ["a", "b", "c", "d", "e"],        # too many
    [""],                             # empty question
    ["x" * 201],                      # too long
    [42],                             # not text
])
def test_bad_suggested_questions_are_refused(value):
    from handler import _validate_settings
    assert "suggestedQuestions must be a list of up to 4 questions" in _validate_settings({"suggestedQuestions": value})


def test_user_facing_must_be_true_or_false():
    from handler import _validate_settings
    assert _validate_settings({"userFacing": False}) is None
    assert _validate_settings({"userFacing": "no"}) == "userFacing must be true or false"


def test_chat_fields_are_stored_and_shown_to_everyone(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch)
    body = {"allowedGroups": ["*"], "useCaseId": "hr-step", "runtime": "simple-rag", "userFacing": False,
            "suggestedQuestions": ["How many days of annual leave do I get?"]}
    handler.handler({"httpMethod": "POST", "body": json.dumps(body), **_caller("admins")}, MagicMock())
    item = mock_table.put_item.call_args.kwargs["Item"]
    assert item["userFacing"] is False
    assert item["suggestedQuestions"] == ["How many days of annual leave do I get?"]
    _registry(monkeypatch, item)
    result = handler.handler({"httpMethod": "GET", "pathParameters": {"useCaseId": "hr-step"},
                              **_caller(None)}, MagicMock())
    public = json.loads(result["body"])
    assert public["userFacing"] is False
    assert public["suggestedQuestions"] == ["How many days of annual leave do I get?"]


# ── Removing a setting (null) ─────────────────────────────────────────────────

def test_null_removes_a_setting_so_the_deployment_value_applies(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.update_use_case("hr-assistant", {"dailyTokenBudget": None, "modelId": None,
                                                      "description": "New"}, "admin-user")
    assert result["statusCode"] == 200, result
    kwargs = mock_table.update_item.call_args.kwargs
    assert kwargs["UpdateExpression"].endswith(" REMOVE #modelId, #dailyTokenBudget")
    assert "#description = :description" in kwargs["UpdateExpression"]
    assert ":dailyTokenBudget" not in kwargs["ExpressionAttributeValues"]


def test_a_change_can_only_remove(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.update_use_case("hr-assistant", {"modelId": None}, "admin-user")
    assert result["statusCode"] == 200
    assert "REMOVE #modelId" in mock_table.update_item.call_args.kwargs["UpdateExpression"]


@pytest.mark.parametrize("field", ["runtime", "active", "pipeline"])
def test_required_settings_cant_be_removed(monkeypatch, field):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.update_use_case("hr-assistant", {field: None}, "admin-user")
    assert result["statusCode"] == 400
    assert f"{field} can't be removed" in json.loads(result["body"])["error"]
    mock_table.update_item.assert_not_called()



# ── Every field checked, unknown fields refused ───────────────────────────────

@pytest.mark.parametrize(("field", "value", "message"), [
    ("enableLlmJudge", "false", "enableLlmJudge must be true or false"),
    ("enableSemanticCache", 0, "enableSemanticCache must be true or false"),
    ("enableHitlEscalation", "no", "enableHitlEscalation must be true or false"),
    ("active", "true", "active must be true or false"),
    ("judgeConfidenceThreshold", 7, "judgeConfidenceThreshold must be a whole number from 1 to 6"),
    ("judgeConfidenceThreshold", "3", "judgeConfidenceThreshold must be a whole number from 1 to 6"),
    ("judgeConfidenceThreshold", 0, "judgeConfidenceThreshold must be a whole number from 1 to 6"),
    ("ragTopK", 0, "ragTopK must be a whole number, 1 or more"),
    ("ragTopK", "5", "ragTopK must be a whole number, 1 or more"),
    ("tags", "hr", "tags must be a list of strings"),
    ("tags", ["hr", 3], "tags must be a list of strings"),
    ("displayName", "", "displayName must be a non-empty string"),
    ("description", 5, "description must be a string"),
    ("systemPrompt", ["You are"], "systemPrompt must be a string"),
    ("modelId", "", "modelId must be a non-empty string"),
    ("guardrailId", 12, "guardrailId must be a non-empty string"),
    ("promptId", "", "promptId must be a non-empty string"),
    ("strandsAgentFunctionName", None, None),   # null: a removal on PUT, not a type error
])
def test_every_field_is_type_checked(field, value, message):
    from handler import _validate
    assert _validate({"useCaseId": "uc-test", "runtime": "strands", field: value}) == message


@pytest.mark.parametrize(("field", "value"), [
    ("judgeConfidenceThreshold", 1), ("judgeConfidenceThreshold", 6), ("ragTopK", 5),
    ("tags", []), ("tags", ["hr"]), ("description", ""), ("category", ""), ("systemPrompt", ""),
    ("strandsAgentFunctionName", ""), ("enableLlmJudge", False),
])
def test_valid_values_are_accepted(field, value):
    from handler import _validate
    assert _validate({"useCaseId": "uc-test", "runtime": "strands", field: value}) is None


@pytest.mark.parametrize("name", [
    "accelerator-strands-research", "accelerator-strands-research:live", "accelerator-strands-research:$LATEST", ""])
def test_an_agent_lambda_the_platform_can_invoke_is_accepted(name):
    from handler import _validate
    assert _validate({"useCaseId": "uc-test", "runtime": "strands", "strandsAgentFunctionName": name}) is None


@pytest.mark.parametrize("name", [
    "my-agent", "accelerator-research", "accelerator-strands-", "other-accelerator-strands-research",
    # The platform's own Lambdas: an agent- prefix would have let these through
    "accelerator-agent-dispatcher", "accelerator-agent-failure-handler", "accelerator-use-case-deletion",
    "arn:aws:lambda:eu-west-1:123456789012:function:accelerator-strands-research",
])
def test_any_other_lambda_is_refused_as_an_agent(monkeypatch, name):
    import handler
    body = {"useCaseId": "uc-test", "runtime": "strands", "strandsAgentFunctionName": name}
    assert "starting with accelerator-strands-" in handler._validate(body)
    table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.update_use_case("hr-assistant", {"strandsAgentFunctionName": name}, "admin-user")
    assert result["statusCode"] == 400
    table.update_item.assert_not_called()


def test_a_misspelt_field_is_refused_not_ignored(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.update_use_case("hr-assistant", {"judgeGroundingmode": "coherence"}, "admin-user")
    assert result["statusCode"] == 400
    assert json.loads(result["body"])["error"].startswith("unknown field: judgeGroundingmode.")
    mock_table.update_item.assert_not_called()


def test_fields_read_back_from_the_registry_are_accepted_but_not_stored(monkeypatch):
    # A client may send back what it read; the registry sets these itself
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.update_use_case("hr-assistant", {"description": "New", "createdBy": "someone",
                                                      "updatedAt": "2020-01-01"}, "admin-user")
    assert result["statusCode"] == 200
    assert "someone" not in mock_table.update_item.call_args.kwargs["ExpressionAttributeValues"].values()


def test_a_long_system_prompt_is_accepted_up_to_the_limit(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    prompt = "x" * handler.MAX_SYSTEM_PROMPT_CHARS
    result = handler.update_use_case("hr-assistant", {"systemPrompt": prompt}, "admin-user")
    assert result["statusCode"] == 200
    assert prompt in mock_table.update_item.call_args.kwargs["ExpressionAttributeValues"].values()


def test_a_system_prompt_over_the_limit_is_refused(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    prompt = "x" * (handler.MAX_SYSTEM_PROMPT_CHARS + 1)
    result = handler.update_use_case("hr-assistant", {"systemPrompt": prompt}, "admin-user")
    assert result["statusCode"] == 400
    assert json.loads(result["body"])["error"] == "systemPrompt must be at most 20,000 characters"
    mock_table.update_item.assert_not_called()


def test_a_change_is_type_checked_too(monkeypatch):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.update_use_case("hr-assistant", {"enableLlmJudge": "false"}, "admin-user")
    assert result["statusCode"] == 400
    result = handler.update_use_case("hr-assistant", {"runtime": "bedrock-agent"}, "admin-user")
    assert result["statusCode"] == 400
    mock_table.update_item.assert_not_called()


@pytest.mark.parametrize("raw_body", ['{"useCaseId": ', '["legal"]', '"legal"'])
@pytest.mark.parametrize("method", ["POST", "PUT"])
def test_a_body_that_isnt_a_json_object_gets_400(monkeypatch, raw_body, method):
    import handler
    mock_table = _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": method, "body": raw_body,
                              "pathParameters": {"useCaseId": "hr-assistant"} if method == "PUT" else None,
                              **_caller("admins")}, MagicMock())
    assert result["statusCode"] == 400
    assert "must be a JSON object" in json.loads(result["body"])["error"]
    mock_table.put_item.assert_not_called()
    mock_table.update_item.assert_not_called()


# ── Deployment defaults for administrators ────────────────────────────────────

def test_administrators_get_the_deployment_defaults_with_the_list(monkeypatch, circuit_breaker):
    import handler
    monkeypatch.setattr(handler, "get_lambda_client", lambda: _client_returning(circuit_breaker))
    _registry(monkeypatch, _FULL_ITEM)
    circuit_breaker.update(activeModel="eu.fallback-model", enableLlmJudge=False)
    result = handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())
    defaults = json.loads(result["body"])["defaults"]
    # The default model in AppConfig, and its master switches
    assert defaults["modelId"] == "eu.fallback-model"
    assert defaults["enableLlmJudge"] is False
    assert defaults["maxTokens"] == 2048
    assert defaults["judgeConfidenceThreshold"] == 3
    assert defaults["judgeGroundingMode"] == "grounded"


@pytest.mark.parametrize(("model", "reranks"), [("", False), ("amazon.rerank-v1:0", True)])
def test_the_defaults_say_whether_the_deployment_reranks(monkeypatch, circuit_breaker, model, reranks):
    # The console shows its Reranking checkbox only when the deployment has a rerank model
    import handler
    monkeypatch.setenv("RERANK_MODEL_ID", model)
    monkeypatch.setattr(handler, "get_lambda_client", lambda: _client_returning(circuit_breaker))
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())
    assert json.loads(result["body"])["defaults"]["enableReranking"] is reranks


@pytest.mark.parametrize(("backend", "on"), [("s3vectors", False), ("bedrock-kb", False), ("opensearch", True)])
def test_the_defaults_say_whether_the_deployment_searches_by_keyword(monkeypatch, circuit_breaker, backend, on):
    # Only OpenSearch Serverless searches by keyword, so a use case can only turn it off
    import handler
    monkeypatch.setenv("VECTOR_STORE_BACKEND", backend)
    monkeypatch.setattr(handler, "get_lambda_client", lambda: _client_returning(circuit_breaker))
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())
    assert json.loads(result["body"])["defaults"]["enableKeywordSearch"] is on


@pytest.fixture
def reranks(monkeypatch):
    """A deployment that reranks with Amazon Rerank 1.0 and lists no rerank models."""
    monkeypatch.setenv("RERANK_MODEL_ID", "amazon.rerank-v1:0")
    monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", "[]")


def test_create_stores_an_allowed_rerank_model(monkeypatch, reranks):
    import handler
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)
    result = handler.create_use_case({"allowedGroups": ["*"], "useCaseId": "hr-assistant", "runtime": "simple-rag",
                                      "rerankModelId": "cohere.rerank-v3-5:0"}, "admin-user")
    assert result["statusCode"] == 201
    assert mock_table.put_item.call_args.kwargs["Item"]["rerankModelId"] == "cohere.rerank-v3-5:0"


def test_a_rerank_model_off_the_deployments_list_is_refused(monkeypatch, reranks):
    import handler
    monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", '["amazon.rerank-v1:0"]')
    mock_table = MagicMock()
    monkeypatch.setattr("handler._table", lambda: mock_table)
    result = handler.update_use_case("hr-assistant", {"rerankModelId": "cohere.rerank-v3-5:0"}, "admin-user")
    assert result["statusCode"] == 400
    assert "isn't one of the rerank models this deployment allows: amazon.rerank-v1:0" in result["body"]
    mock_table.update_item.assert_not_called()


def test_a_model_that_isnt_a_rerank_model_is_refused_without_a_list(reranks):
    from handler import _validate
    err = _validate({"useCaseId": "hr-test", "runtime": "simple-rag",
                     "rerankModelId": "eu.anthropic.claude-sonnet-4-6"})
    assert err and err.startswith("rerankModelId eu.anthropic.claude-sonnet-4-6 isn't one of the rerank models")


def test_a_rerank_model_is_refused_when_the_deployment_reranks_nothing(monkeypatch):
    from handler import _validate
    monkeypatch.setenv("RERANK_MODEL_ID", "")
    err = _validate({"useCaseId": "hr-test", "runtime": "simple-rag", "rerankModelId": "amazon.rerank-v1:0"})
    assert err == "rerankModelId can't be set: this deployment reranks nothing, as it has no rerankModelId"


def test_administrators_get_the_rerank_models_to_choose_from(monkeypatch, circuit_breaker, reranks):
    import handler
    monkeypatch.setattr(handler, "get_lambda_client", lambda: _client_returning(circuit_breaker))
    _registry(monkeypatch, _FULL_ITEM)
    body = json.loads(handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())["body"])
    assert body["defaults"]["rerankModelId"] == "amazon.rerank-v1:0"
    assert body["choices"]["rerankModels"] == [
        {"id": "amazon.rerank-v1:0", "name": "Amazon Rerank 1.0"},
        {"id": "cohere.rerank-v3-5:0", "name": "Cohere Rerank 3.5"}]
    assert "rerankModels" in body["choices"]["closed"]


def test_no_rerank_models_are_offered_when_the_deployment_reranks_nothing(monkeypatch, circuit_breaker):
    import handler
    monkeypatch.setenv("RERANK_MODEL_ID", "")
    monkeypatch.setattr(handler, "get_lambda_client", lambda: _client_returning(circuit_breaker))
    _registry(monkeypatch, _FULL_ITEM)
    body = json.loads(handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())["body"])
    assert "rerankModels" not in body["choices"]


def test_other_callers_get_no_defaults(monkeypatch):
    import handler
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET", **_caller("reviewers")}, MagicMock())
    assert "defaults" not in json.loads(result["body"])


def test_defaults_still_load_when_the_circuit_breaker_cant_be_read(monkeypatch):
    import handler
    broken = MagicMock()
    broken.invoke.side_effect = RuntimeError("throttled")
    monkeypatch.setattr(handler, "get_lambda_client", lambda: broken)
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())
    assert result["statusCode"] == 200
    # The configured model, as deployed
    assert json.loads(result["body"])["defaults"]["modelId"] == os.environ["BEDROCK_MODEL_ID"]


def _client_returning(flags: dict) -> MagicMock:
    client = MagicMock()
    client.invoke.side_effect = lambda **_: {"Payload": MagicMock(read=lambda: json.dumps(flags).encode())}
    return client


# ── Choices for settings that name an AWS resource ────────────────────────────

def _admin_list(monkeypatch) -> dict:
    import handler
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())
    return json.loads(result["body"])


def test_administrators_get_guardrails_models_prompts_and_agents_by_name(monkeypatch):
    choices = _admin_list(monkeypatch)["choices"]
    assert choices["guardrails"] == [
        {"id": "gr-base", "name": "accelerator-guardrail", "description": ""},
        {"id": "gr-hr", "name": "hr-strict", "description": "Blocks personal data"}]
    assert choices["models"] == [
        {"id": "eu.anthropic.claude-sonnet-4-6", "name": "EU Claude Sonnet 4.6", "kind": "profile"},
        {"id": "amazon.nova-pro-v1:0", "name": "Amazon Nova Pro", "kind": "model"}]
    # Not the embedding model or its profile, the retired model, or one that's only reached through a profile
    assert choices["prompts"] == [{"id": "P1", "name": "hr-instructions", "description": ""}]
    # Only the deployment's own agent Lambdas
    assert choices["agentFunctions"] == [{"id": "accelerator-strands-research-assistant",
                                          "name": "accelerator-strands-research-assistant"}]


def test_agent_lambdas_are_found_by_their_tag(monkeypatch, aws_lists):
    _admin_list(monkeypatch)
    kwargs = aws_lists["resourcegroupstaggingapi"].get_resources.call_args.kwargs
    assert kwargs["TagFilters"] == [{"Key": "AcceleratorRole", "Values": ["agent"]}]


def test_a_list_that_cant_be_read_is_left_out_and_the_rest_still_come(monkeypatch, aws_lists):
    aws_lists["bedrock-agent"].list_prompts.side_effect = RuntimeError("AccessDenied")
    choices = _admin_list(monkeypatch)["choices"]
    assert "prompts" not in choices
    assert choices["guardrails"]


def test_long_lists_are_read_page_by_page(monkeypatch, aws_lists):
    aws_lists["bedrock"].list_guardrails.side_effect = [
        {"guardrails": [{"id": "a", "name": "a"}], "nextToken": "t"},
        {"guardrails": [{"id": "b", "name": "b"}]}]
    choices = _admin_list(monkeypatch)["choices"]
    assert [g["id"] for g in choices["guardrails"]] == ["a", "b"]
    assert aws_lists["bedrock"].list_guardrails.call_args_list[1].kwargs == {"nextToken": "t"}


def test_choices_are_read_at_most_every_few_minutes(monkeypatch, aws_lists):
    _admin_list(monkeypatch)
    _admin_list(monkeypatch)
    assert aws_lists["bedrock"].list_guardrails.call_count == 1


def test_other_callers_get_no_choices(monkeypatch, aws_lists):
    import handler
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET", **_caller("reviewers")}, MagicMock())
    assert "choices" not in json.loads(result["body"])
    aws_lists["bedrock"].list_guardrails.assert_not_called()


# ── Tools per use case (allowedTools) ─────────────────────────────────────────

AGENT = {"useCaseId": "hr-agent", "runtime": "strands", "allowedGroups": ["*"]}


def _post(body: dict) -> dict:
    import handler
    result = handler.handler({"httpMethod": "POST", "body": json.dumps(body), **_caller("admins")}, MagicMock())
    return {"status": result["statusCode"], **json.loads(result["body"])}


def _put(body: dict, use_case_id: str = "hr-agent") -> dict:
    import handler
    result = handler.handler({"httpMethod": "PUT", "body": json.dumps(body),
                              "pathParameters": {"useCaseId": use_case_id}, **_caller("admins")}, MagicMock())
    return {"status": result["statusCode"], **json.loads(result["body"])}


def test_a_container_agent_must_say_which_tools_it_may_use(monkeypatch):
    _registry(monkeypatch)
    result = _post(AGENT)
    assert result["status"] == 400
    assert "allowedTools is required" in result["error"]


@pytest.mark.parametrize("allowed", [["*"], [], ["gateway:office-hours", "mcp:jira"]])
def test_a_container_agent_is_registered_with_its_tools(monkeypatch, allowed):
    table = _registry(monkeypatch)
    assert _post({**AGENT, "allowedTools": allowed})["status"] == 201
    assert table.put_item.call_args.kwargs["Item"]["allowedTools"] == allowed


@pytest.mark.parametrize("body", [
    {"runtime": "simple-rag"},
    {"runtime": "strands", "strandsAgentFunctionName": "accelerator-strands-research-assistant"},
])
def test_other_use_cases_dont_need_allowed_tools(monkeypatch, body):
    _registry(monkeypatch)
    assert _post({**AGENT, **body})["status"] == 201


@pytest.mark.parametrize(("allowed", "message"), [
    ("*", "must be a list"),
    (["office-hours"], "must be a list"),
    (["gateway:"], "must be a list"),
    (["*", "mcp:jira"], "can't mix"),
    (["mcp:jira", "mcp:jira"], "more than once"),
])
def test_allowed_tools_of_the_wrong_shape_are_refused(monkeypatch, allowed, message):
    _registry(monkeypatch)
    result = _post({**AGENT, "allowedTools": allowed})
    assert result["status"] == 400
    assert message in result["error"]


def test_a_tool_source_the_deployment_doesnt_have_is_refused(monkeypatch):
    _registry(monkeypatch)
    result = _post({**AGENT, "allowedTools": ["gateway:hr-records", "mcp:jira"]})
    assert result["status"] == 400
    assert "gateway:hr-records" in result["error"] and "mcp:jira" not in result["error"]


def test_a_target_added_since_the_list_was_cached_is_accepted(monkeypatch, aws_lists):
    _registry(monkeypatch)
    _admin_list(monkeypatch)   # caches the targets: office-hours only
    aws_lists["bedrock-agentcore-control"].list_gateway_targets.return_value = {"items": [
        {"name": "office-hours"}, {"name": "hr-records"}]}
    assert _post({**AGENT, "allowedTools": ["gateway:hr-records"]})["status"] == 201


def test_names_are_accepted_when_the_targets_cant_be_listed(monkeypatch, aws_lists):
    aws_lists["bedrock-agentcore-control"].list_gateway_targets.side_effect = RuntimeError("AccessDenied")
    _registry(monkeypatch)
    assert _post({**AGENT, "allowedTools": ["gateway:hr-records"]})["status"] == 201


def test_allowed_tools_cant_be_removed(monkeypatch):
    _registry(monkeypatch, {**AGENT, "allowedTools": ["*"]})
    result = _put({"allowedTools": None})
    assert result["status"] == 400
    assert "allowedTools can't be removed" in result["error"]


def test_allowed_tools_can_be_changed(monkeypatch):
    table = _registry(monkeypatch, {**AGENT, "allowedTools": ["*"]})
    assert _put({"allowedTools": ["gateway:office-hours"]})["status"] == 200
    assert table.update_item.call_args.kwargs["ExpressionAttributeValues"][":allowedTools"] == [
        "gateway:office-hours"]


def test_moving_into_the_container_needs_allowed_tools(monkeypatch):
    _registry(monkeypatch, {**AGENT, "strandsAgentFunctionName": "accelerator-strands-research-assistant"})
    result = _put({"strandsAgentFunctionName": None})
    assert result["status"] == 400
    assert "allowedTools is required" in result["error"]


def test_a_simple_rag_use_case_becoming_a_container_agent_needs_allowed_tools(monkeypatch):
    _registry(monkeypatch, {**AGENT, "runtime": "simple-rag"})
    assert _put({"runtime": "strands"})["status"] == 400
    assert _put({"runtime": "strands", "allowedTools": []})["status"] == 200


def test_a_container_agent_registered_before_allowed_tools_can_still_be_changed(monkeypatch):
    # It keeps every tool until an administrator sets allowedTools
    _registry(monkeypatch, AGENT)
    assert _put({"runtime": "strands", "systemPrompt": "Be brief"})["status"] == 200


def test_administrators_get_the_tool_sources_with_what_each_offers(monkeypatch):
    assert _admin_list(monkeypatch)["choices"]["toolSources"] == [
        {"id": "gateway:office-hours", "name": "Gateway: office-hours", "description": "Opening hours",
         "kind": "Lambda function", "status": "READY",
         "tools": [{"name": "get_office_hours", "description": "Get the opening hours"}]},
        {"id": "mcp:jira", "name": "MCP: jira", "description": "", "kind": "MCP server, connected directly"}]


def test_a_target_whose_tools_cant_be_read_is_still_offered(monkeypatch, aws_lists):
    aws_lists["gateway-tools"].return_value = {}
    office_hours = _admin_list(monkeypatch)["choices"]["toolSources"][0]
    assert office_hours["id"] == "gateway:office-hours" and "tools" not in office_hours


def test_rechecking_a_new_target_name_doesnt_read_the_gateways_tools_again(monkeypatch, aws_lists):
    # A name missing from the cached choices is checked against the targets alone
    _registry(monkeypatch)
    _admin_list(monkeypatch)   # caches the choices, reading the Gateway's tools once
    aws_lists["bedrock-agentcore-control"].list_gateway_targets.return_value = {"items": [
        {"name": "office-hours"}, {"name": "hr-records"}]}
    assert _post({**AGENT, "allowedTools": ["gateway:hr-records"]})["status"] == 201
    assert aws_lists["gateway-tools"].call_count == 1


class TestGatewayTools:
    """The Gateway's own tools/list, read to show each target's tools in the console."""

    def _respond(self, monkeypatch, *pages):
        import io

        import handler
        sent = []

        def urlopen(request, timeout):
            sent.append(json.loads(request.data))
            return io.BytesIO(json.dumps({"jsonrpc": "2.0", "id": 1, "result": pages[len(sent) - 1]}).encode())
        monkeypatch.setattr(handler.urllib.request, "urlopen", urlopen)
        session = MagicMock()
        session.get_credentials.return_value.get_frozen_credentials.return_value = MagicMock(
            access_key="AKID", secret_key="secret", token=None)
        monkeypatch.setattr(handler.boto3, "Session", lambda: session)
        monkeypatch.setattr(handler, "SigV4Auth", MagicMock())
        return sent

    def test_groups_the_tools_by_target_across_pages_without_the_search_tool(self, monkeypatch, aws_lists):
        sent = self._respond(monkeypatch,
            {"tools": [{"name": "x_amz_bedrock_agentcore_search", "description": "search"},
                       {"name": "rates___get_mileage_rate", "description": "Mileage"}], "nextCursor": "c2"},
            {"tools": [{"name": "rates___convert_currency", "description": "Convert"},
                       {"name": "office-hours___get_office_hours", "description": "Hours"}]})
        assert aws_lists["real-gateway-tools"]("gw-1") == {
            "rates": [{"name": "convert_currency", "description": "Convert"},
                      {"name": "get_mileage_rate", "description": "Mileage"}],
            "office-hours": [{"name": "get_office_hours", "description": "Hours"}]}
        assert sent[0]["method"] == "tools/list" and "params" not in sent[0]
        assert sent[1]["params"] == {"cursor": "c2"}

    def test_a_failure_gives_no_tools(self, monkeypatch, aws_lists):
        import handler

        def refuse(request, timeout):
            raise OSError("timed out")
        monkeypatch.setattr(handler.urllib.request, "urlopen", refuse)
        assert aws_lists["real-gateway-tools"]("gw-1") == {}


def test_other_callers_dont_see_allowed_tools(monkeypatch):
    import handler
    _registry(monkeypatch, {**AGENT, "allowedTools": ["mcp:jira"]})
    result = handler.handler({"httpMethod": "GET", "pathParameters": {"useCaseId": "hr-agent"},
                              **_caller("reviewers")}, MagicMock())
    assert "allowedTools" not in json.loads(result["body"])


# ── Allowed models (allowedModelIds) ──────────────────────────────────────────

RAG = {"useCaseId": "legal", "runtime": "simple-rag", "allowedGroups": ["*"]}
ALLOWED = ["eu.anthropic.claude-sonnet-4-6", "arn:aws:bedrock:eu-west-2:123456789012:custom-model/m1"]


@pytest.fixture
def allowed(circuit_breaker):
    circuit_breaker.update(allowedModelIds=ALLOWED, fallbackModel="eu.anthropic.claude-haiku-4-5-20251001-v1:0")
    return circuit_breaker


@pytest.mark.parametrize("field", ["modelId", "fallbackModelId"])
def test_a_model_that_isnt_allowed_is_refused_on_register(monkeypatch, allowed, field):
    table = _registry(monkeypatch)
    result = _post({**RAG, field: "eu.meta.llama3-2-3b-instruct-v1:0"})
    assert result["status"] == 400
    assert f"{field} eu.meta.llama3-2-3b-instruct-v1:0 isn't one of the models" in result["error"]
    # Naming the allowed ones, the deployment's own included
    assert "eu.anthropic.claude-haiku-4-5-20251001-v1:0" in result["error"]
    table.put_item.assert_not_called()


def test_a_model_that_isnt_allowed_is_refused_on_change(monkeypatch, allowed):
    table = _registry(monkeypatch, RAG)
    result = _put({"modelId": "eu.meta.llama3-2-3b-instruct-v1:0"}, "legal")
    assert result["status"] == 400
    table.update_item.assert_not_called()


@pytest.mark.parametrize("body", [
    {"modelId": "arn:aws:bedrock:eu-west-2:123456789012:custom-model/m1"},
    # The deployment's own fallback is allowed without being listed
    {"fallbackModelId": "eu.anthropic.claude-haiku-4-5-20251001-v1:0"},
])
def test_an_allowed_model_is_accepted(monkeypatch, allowed, body):
    _registry(monkeypatch)
    assert _post({**RAG, **body})["status"] == 201


def test_removing_a_model_is_always_accepted(monkeypatch, allowed):
    table = _registry(monkeypatch, {**RAG, "modelId": "eu.meta.llama3-2-3b-instruct-v1:0"})
    assert _put({"modelId": None, "fallbackModelId": None}, "legal")["status"] == 200
    table.update_item.assert_called_once()


def test_any_model_is_accepted_without_an_allowed_list(monkeypatch):
    _registry(monkeypatch)
    assert _post({**RAG, "modelId": "eu.meta.llama3-2-3b-instruct-v1:0"})["status"] == 201


def test_the_deploy_time_list_applies_when_the_flags_cant_be_read(monkeypatch):
    import handler
    broken = MagicMock()
    broken.invoke.side_effect = RuntimeError("throttled")
    monkeypatch.setattr(handler, "get_lambda_client", lambda: broken)
    monkeypatch.setenv("ALLOWED_MODEL_IDS", json.dumps(ALLOWED))
    _registry(monkeypatch)
    assert _post({**RAG, "modelId": "eu.meta.llama3-2-3b-instruct-v1:0"})["status"] == 400


def test_the_model_choices_are_only_the_allowed_ones(monkeypatch, allowed):
    choices = _admin_list(monkeypatch)["choices"]["models"]
    assert [m["id"] for m in choices] == [
        # A model Bedrock doesn't list, such as a custom model, is offered by its ID
        "arn:aws:bedrock:eu-west-2:123456789012:custom-model/m1",
        "eu.anthropic.claude-sonnet-4-6",
        "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
    ]
    assert choices[1]["name"] == "EU Claude Sonnet 4.6"


def test_the_model_list_is_closed_only_with_an_allowed_list(monkeypatch, circuit_breaker):
    assert "closed" not in _admin_list(monkeypatch)["choices"]
    circuit_breaker.update(allowedModelIds=ALLOWED)
    import handler
    handler._choices_cache.update(at=0.0, value=None)
    assert _admin_list(monkeypatch)["choices"]["closed"] == ["models"]


# ── Deleting use cases for good ───────────────────────────────────────────────

def _list(monkeypatch, groups, items, include: bool) -> dict:
    import handler
    table = MagicMock()
    table.scan.side_effect = lambda **kw: {"Items": (
        [i for i in items if i.get("kind") == "deletion"] if "kind" in kw.get("FilterExpression", "")
        else [i for i in items if "active" in i] if "attribute_exists(active)" in kw.get("FilterExpression", "")
        else [i for i in items if i.get("active") is True])}
    monkeypatch.setattr("handler._table", lambda: table)
    query = {"includeDeregistered": "true"} if include else None
    result = handler.handler({"httpMethod": "GET", "queryStringParameters": query, **_caller(groups)}, MagicMock())
    return json.loads(result["body"])


DELETION = {"useCaseId": "deletion#old#2026-11-18T10:00:00+00:00", "kind": "deletion", "deletedUseCaseId": "old",
            "startedAt": "2026-11-18T10:00:00+00:00", "requestedBy": "alice", "status": "COMPLETE"}
LIVE = {"useCaseId": "live", "runtime": "simple-rag", "active": True, "allowedGroups": ["*"]}
DEREGISTERED = {"useCaseId": "gone", "runtime": "simple-rag", "active": False, "allowedGroups": ["*"]}


def test_administrators_can_list_deregistered_use_cases_and_deletions(monkeypatch):
    body = _list(monkeypatch, "admins", [LIVE, DEREGISTERED, DELETION], include=True)
    assert sorted(u["useCaseId"] for u in body["useCases"]) == ["gone", "live"]
    assert [d["deletionId"] for d in body["deletions"]] == [DELETION["useCaseId"]]
    assert body["deletions"][0]["deletedUseCaseId"] == "old"


def test_without_the_flag_only_active_use_cases_are_listed(monkeypatch):
    body = _list(monkeypatch, "admins", [LIVE, DEREGISTERED, DELETION], include=False)
    assert [u["useCaseId"] for u in body["useCases"]] == ["live"]
    assert "deletions" not in body


def test_other_callers_never_see_deregistered_use_cases_or_deletions(monkeypatch):
    body = _list(monkeypatch, "reviewers", [LIVE, DEREGISTERED, DELETION], include=True)
    assert [u["useCaseId"] for u in body["useCases"]] == ["live"]
    assert "deletions" not in body


def test_a_use_case_being_deleted_cant_be_registered_again(monkeypatch):
    table = _registry(monkeypatch, {**DEREGISTERED, "deletionId": "deletion#gone#t"})
    result = _post({"useCaseId": "gone", "runtime": "simple-rag", "allowedGroups": ["*"]})
    assert result["status"] == 409 and "being deleted" in result["error"]
    table.put_item.assert_not_called()


def test_a_use_case_being_deleted_cant_be_changed(monkeypatch):
    table = _registry(monkeypatch, {**DEREGISTERED, "deletionId": "deletion#gone#t"})
    result = _put({"active": True}, "gone")
    assert result["status"] == 409
    table.update_item.assert_not_called()


# ── managed-agent runtime (ADR-024) ───────────────────────────────────────────

MANAGED = {"useCaseId": "hr-agent", "runtime": "managed-agent", "allowedGroups": ["*"]}


def test_managed_agent_is_registered_when_deployed(monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_RUNTIME", "true")
    table = _registry(monkeypatch)
    assert _post(MANAGED)["status"] == 201
    assert table.put_item.call_args.kwargs["Item"]["runtime"] == "managed-agent"


def test_managed_agent_is_refused_when_not_deployed(monkeypatch):
    monkeypatch.delenv("MANAGED_AGENT_RUNTIME", raising=False)
    _registry(monkeypatch)
    result = _post(MANAGED)
    assert result["status"] == 400
    assert "managedAgentRuntime is off" in result["error"]


def test_managed_agent_refuses_mcp_servers(monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_RUNTIME", "true")
    _registry(monkeypatch)
    result = _post({**MANAGED, "allowedTools": ["gateway:office-hours", "mcp:jira"]})
    assert result["status"] == 400
    assert "can't name MCP servers (mcp:) directly" in result["error"]
    assert "MCP server target" in result["error"]


@pytest.mark.parametrize("allowed", [[], ["*"], ["gateway:office-hours"]])
def test_managed_agent_takes_gateway_tools(monkeypatch, allowed):
    monkeypatch.setenv("MANAGED_AGENT_RUNTIME", "true")
    _registry(monkeypatch)
    assert _post({**MANAGED, "allowedTools": allowed})["status"] == 201


def test_managed_agent_gateway_target_must_exist(monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_RUNTIME", "true")
    _registry(monkeypatch)
    result = _post({**MANAGED, "allowedTools": ["gateway:payroll"]})
    assert result["status"] == 400
    assert "gateway:payroll, which this deployment doesn't have" in result["error"]


def test_managed_agent_refuses_a_target_name_too_long_for_the_harness(monkeypatch):
    import handler
    monkeypatch.setenv("MANAGED_AGENT_RUNTIME", "true")
    assert handler.managed_agent_problem({**MANAGED, "allowedTools": ["gateway:" + "t" * 51]}) is None
    assert "up to 51 characters" in handler.managed_agent_problem({**MANAGED, "allowedTools": ["gateway:" + "t" * 52]})


def test_switching_to_managed_agent_checks_the_stored_tools(monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_RUNTIME", "true")
    _registry(monkeypatch, {**AGENT, "allowedTools": ["mcp:jira"]})
    assert "can't name MCP servers (mcp:) directly" in _put({"runtime": "managed-agent"})["error"]
    assert _put({"runtime": "managed-agent", "allowedTools": ["gateway:office-hours"]})["status"] == 200


def test_switching_to_managed_agent_refused_when_not_deployed(monkeypatch):
    monkeypatch.delenv("MANAGED_AGENT_RUNTIME", raising=False)
    _registry(monkeypatch, {**AGENT, "runtime": "simple-rag"})
    assert "managedAgentRuntime is off" in _put({"runtime": "managed-agent"})["error"]


def test_adding_tools_to_a_managed_agent_is_refused(monkeypatch):
    monkeypatch.setenv("MANAGED_AGENT_RUNTIME", "true")
    _registry(monkeypatch, MANAGED)
    assert _put({"allowedTools": ["mcp:jira"]})["status"] == 400


# ── Prompt routers (ADR-016) ──────────────────────────────────────────────────

ROUTERS = {"nova": {"arn": "arn:aws:bedrock:eu-west-1:123456789012:prompt-router/abc",
                    "models": ["eu.amazon.nova-lite-v1:0", "eu.amazon.nova-pro-v1:0"]}}
ON_ROUTER = {**RAG, "modelId": "prompt-router:nova"}


@pytest.fixture
def routers(monkeypatch, circuit_breaker):
    import handler
    monkeypatch.setattr(handler, "prompt_routers", lambda: ROUTERS)
    monkeypatch.setattr("utils.prompt_routers", lambda: ROUTERS)
    return circuit_breaker


def test_a_simple_rag_use_case_can_choose_a_router_by_name(monkeypatch, routers):
    _registry(monkeypatch)
    assert _post(ON_ROUTER)["status"] == 201


@pytest.mark.parametrize("runtime", ["strands", "pipeline", "managed-agent"])
def test_a_router_is_refused_for_a_runtime_that_doesnt_route(monkeypatch, routers, runtime):
    _registry(monkeypatch)
    body = {**ON_ROUTER, "runtime": runtime,
            "pipeline": [{"stepId": "s", "useCaseId": "legal-step", "description": "d"}]}
    result = _post(body)
    assert result["status"] == 400


def test_a_router_that_isnt_configured_is_refused(monkeypatch, routers):
    _registry(monkeypatch)
    result = _post({**RAG, "modelId": "prompt-router:gone"})
    assert result["status"] == 400
    assert "isn't configured" in result["error"] and "prompt-router:nova" in result["error"]


def test_a_router_is_refused_as_the_fallback(monkeypatch, routers):
    _registry(monkeypatch)
    result = _post({**RAG, "fallbackModelId": "prompt-router:nova"})
    assert result["status"] == 400
    assert "always a plain model" in result["error"]


def test_a_raw_router_arn_is_refused(monkeypatch, routers):
    _registry(monkeypatch)
    result = _post({**RAG, "modelId": ROUTERS["nova"]["arn"]})
    assert result["status"] == 400
    assert "prompt-router:<name>" in result["error"]


def test_a_router_switched_off_in_appconfig_is_refused(monkeypatch, routers):
    monkeypatch.setenv("ALLOWED_MODEL_IDS", json.dumps(
        ["eu.anthropic.claude-sonnet-4-6", "prompt-router:nova", *ROUTERS["nova"]["models"]]))
    routers.update(allowedModelIds=["eu.anthropic.claude-sonnet-4-6", "eu.amazon.nova-lite-v1:0"])
    _registry(monkeypatch)
    result = _post(ON_ROUTER)
    assert result["status"] == 400
    assert "switched off" in result["error"]


def test_the_runtime_cant_change_while_the_use_case_is_on_a_router(monkeypatch, routers):
    table = _registry(monkeypatch, ON_ROUTER)
    result = _put({"runtime": "strands", "allowedTools": []}, "legal")
    assert result["status"] == 400
    assert "while modelId is prompt-router:nova" in result["error"]
    table.update_item.assert_not_called()


def test_the_runtime_can_change_with_a_plain_model_in_the_same_change(monkeypatch, routers):
    _registry(monkeypatch, ON_ROUTER)
    assert _put({"runtime": "strands", "allowedTools": [], "modelId": None}, "legal")["status"] == 200


def test_a_use_case_on_a_removed_router_can_still_be_edited(monkeypatch, routers):
    _registry(monkeypatch, {**RAG, "modelId": "prompt-router:gone"})
    assert _put({"displayName": "Legal"}, "legal")["status"] == 200


def test_routers_are_offered_apart_from_models(monkeypatch, routers):
    choices = _admin_list(monkeypatch)["choices"]
    assert choices["promptRouters"] == [{
        "id": "prompt-router:nova", "name": "Prompt router nova",
        "description": "eu.amazon.nova-lite-v1:0 or eu.amazon.nova-pro-v1:0", "kind": "router"}]
    assert not any(m["id"].startswith("prompt-router:") for m in choices["models"])


def test_a_use_case_on_a_removed_router_is_flagged_in_the_listing(monkeypatch, routers):
    import handler
    _registry(monkeypatch, {**_FULL_ITEM, "modelId": "prompt-router:gone"})
    result = handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())
    item = json.loads(result["body"])["useCases"][0]
    assert "isn't configured" in item["promptRouterProblem"]


# ── Shared indexes and moving documents ──────────────────────────────────────

def test_the_listing_names_the_use_cases_that_share_an_index(monkeypatch):
    import handler
    table = MagicMock()
    items = [{"useCaseId": "hr-assistant", "runtime": "simple-rag", "active": True},
             {"useCaseId": "hr-quick-answers", "runtime": "simple-rag", "active": True,
              "knowledgeIndexName": "hr-assistant"},
             # Being deleted for good, so it no longer counts
             {"useCaseId": "hr-old", "runtime": "simple-rag", "active": False,
              "knowledgeIndexName": "hr-assistant", "deletionId": "deletion#hr-old#2026"},
             {"useCaseId": "deletion#hr-old#2026", "kind": "deletion"},
             {"useCaseId": "legal", "runtime": "simple-rag", "active": True}]
    table.scan.return_value = {"Items": items}
    monkeypatch.setattr("handler._table", lambda: table)
    listed = {u["useCaseId"]: u for u in json.loads(handler.list_use_cases(full=True)["body"])["useCases"]}
    assert listed["hr-assistant"]["indexSharedWith"] == ["hr-quick-answers"]
    assert listed["hr-quick-answers"]["indexSharedWith"] == ["hr-assistant"]
    assert "indexSharedWith" not in listed["legal"]


@pytest.mark.parametrize(("change", "moved_to"), [
    ({"knowledgeIndexName": "hr-shared"}, ("hr-shared", "s3vectors")),
    # Removing it goes back to the index named after the use case
    ({"knowledgeIndexName": None}, ("legal", "s3vectors")),
])
def test_changing_the_index_moves_the_documents(monkeypatch, change, moved_to):
    import handler
    lam = MagicMock()
    lam.invoke.side_effect = lambda **kw: (
        {"Payload": MagicMock(read=lambda: b"{}")} if kw.get("InvocationType") == "RequestResponse" else {})
    monkeypatch.setattr(handler, "get_lambda_client", lambda: lam)
    _registry(monkeypatch, {**RAG, "knowledgeIndexName": "legal-old"})
    result = _put(change, "legal")
    assert result["status"] == 200
    moves = [json.loads(c.kwargs["Payload"])["move"] for c in lam.invoke.call_args_list
             if c.kwargs.get("FunctionName") == "accelerator-knowledge-index"]
    assert moves == [{"useCaseId": "legal", "fromIndex": "legal-old", "fromBackend": "s3vectors",
                      "toIndex": moved_to[0], "toBackend": moved_to[1]}]
    assert result["indexMove"]["toIndex"] == moved_to[0]
    assert lam.invoke.call_args.kwargs["InvocationType"] == "Event"


def test_a_change_that_leaves_the_index_as_it_was_moves_nothing(monkeypatch):
    import handler
    lam = MagicMock()
    lam.invoke.side_effect = lambda **kw: {"Payload": MagicMock(read=lambda: b"{}")}
    monkeypatch.setattr(handler, "get_lambda_client", lambda: lam)
    _registry(monkeypatch, {**RAG, "knowledgeIndexName": "legal"})
    # Setting it to the use case's own ID is the same index as leaving it out
    result = _put({"knowledgeIndexName": None, "displayName": "Legal"}, "legal")
    assert result["status"] == 200 and "indexMove" not in result
    assert not any(c.kwargs.get("FunctionName") == "accelerator-knowledge-index" for c in lam.invoke.call_args_list)


def test_one_use_case_says_who_shares_its_index(monkeypatch):
    import handler
    table = MagicMock()
    quick = {"useCaseId": "hr-quick-answers", "runtime": "simple-rag", "knowledgeIndexName": "hr-assistant"}
    table.get_item.return_value = {"Item": quick}
    table.scan.return_value = {"Items": [quick, {"useCaseId": "hr-assistant", "runtime": "simple-rag"}]}
    monkeypatch.setattr("handler._table", lambda: table)
    result = json.loads(handler.get_use_case("hr-quick-answers", full=True)["body"])
    assert result["indexSharedWith"] == ["hr-assistant"]
    # Never to someone who isn't an administrator
    assert "indexSharedWith" not in json.loads(
        handler.get_use_case("hr-quick-answers", full=False, groups=frozenset({"*"}))["body"])


# ── Who can reach an index's documents ────────────────────────────────────────

def _on_index(use_case_id, groups, index="shared", **extra) -> dict:
    return {"useCaseId": use_case_id, "runtime": "simple-rag", "knowledgeIndexName": index,
            "allowedGroups": groups, "active": True, **extra}


def _create(monkeypatch, body, *registered):
    import handler
    table = _registry_of(monkeypatch, *registered)
    result = handler.create_use_case({k: v for k, v in body.items() if k != "active"}, "admin-user")
    return result["statusCode"], json.loads(result["body"]).get("error", ""), table


def _change(monkeypatch, use_case_id, body, *registered):
    import handler
    table = _registry_of(monkeypatch, *registered)
    result = handler.update_use_case(use_case_id, body, "admin-user")
    return result["statusCode"], json.loads(result["body"]).get("error", ""), table


@pytest.mark.parametrize(("mine", "theirs", "allowed"), [
    (["*"], ["*"], True), (["hr", "legal"], ["legal", "hr"], True),
    (["*"], ["hr"], False), (["hr"], ["*"], False),
    (["hr"], ["hr", "legal"], False), (["hr"], ["legal"], False),
    (["*"], None, True),     # registered before allowedGroups existed: open to everyone
    (["hr"], None, False),
])
def test_an_index_is_shared_only_between_use_cases_with_the_same_groups(monkeypatch, mine, theirs, allowed):
    other = _on_index("other", theirs)
    if theirs is None:
        del other["allowedGroups"]
    status, problem, table = _create(monkeypatch, _on_index("mine", mine), other)
    if allowed:
        assert status == 201, problem
    else:
        assert status == 400 and "also used by other" in problem
        table.put_item.assert_not_called()


def test_the_same_index_name_in_another_backend_isnt_shared(monkeypatch):
    monkeypatch.setattr("handler.available_vector_store_backends", lambda: ["s3vectors", "opensearch"])
    status, problem, _ = _create(monkeypatch, _on_index("mine", ["hr"], vectorStoreBackend="opensearch"),
                                 _on_index("other", ["*"], vectorStoreBackend="s3vectors"))
    assert status == 201, problem


def test_an_index_named_after_another_use_case_counts_as_shared(monkeypatch):
    other = _on_index("legal", ["legal"])
    del other["knowledgeIndexName"]   # so its index is its ID
    status, problem, _ = _create(monkeypatch, _on_index("open", ["*"], index="legal"), other)
    assert status == 400 and "also used by legal" in problem


@pytest.mark.parametrize("change", [
    {"allowedGroups": ["legal"]}, {"knowledgeIndexName": "shared"}, {"knowledgeIndexName": None}, {"active": True}])
def test_a_change_cant_start_sharing_with_other_groups(monkeypatch, change):
    current = {
        "allowedGroups": _on_index("mine", ["*"]),
        "knowledgeIndexName": _on_index("mine", ["hr"], index="own"),
        "active": _on_index("mine", ["hr"], active=False),
    }[next(iter(change))]
    # Removing the index name falls back to the use case's ID, which the other one uses here
    other = _on_index("other", ["*"], index="mine" if change == {"knowledgeIndexName": None} else "shared")
    status, problem, table = _change(monkeypatch, "mine", change, current, other)
    assert status == 400 and "also used by other" in problem
    table.update_item.assert_not_called()


def test_other_changes_to_use_cases_that_already_share_still_work(monkeypatch):
    # One registered before the rule, or by a CDK stack: the daily check reports it
    status, problem, table = _change(monkeypatch, "mine", {"description": "New"},
                                     _on_index("mine", ["hr"]), _on_index("other", ["*"]))
    assert status == 200, problem
    table.update_item.assert_called_once()


def test_the_groups_of_use_cases_that_share_an_index_can_all_be_changed(monkeypatch):
    first, second = _on_index("first", ["hr"]), _on_index("second", ["hr"])
    # Neither can change while the other is active
    assert _change(monkeypatch, "first", {"allowedGroups": ["legal"]}, first, second)[0] == 400
    # With one deregistered, the other can change, then the first is turned back on with the same groups
    off = {**second, "active": False}
    assert _change(monkeypatch, "first", {"allowedGroups": ["legal"]}, first, off)[0] == 200
    changed = {**first, "allowedGroups": ["legal"]}
    assert _change(monkeypatch, "second", {"active": True}, changed, off)[0] == 400
    status, problem, _ = _change(monkeypatch, "second", {"active": True, "allowedGroups": ["legal"]}, changed, off)
    assert status == 200, problem


def test_a_use_case_being_deleted_doesnt_stop_another_using_its_index(monkeypatch):
    status, problem, _ = _create(monkeypatch, _on_index("mine", ["hr"]),
                                 _on_index("going", ["*"], deletionId="deletion#going#1"))
    assert status == 201, problem


@pytest.mark.parametrize("body", [
    _on_index("mine", ["*"], index="accelerator-knowledge"),
    {"useCaseId": "accelerator-knowledge", "runtime": "simple-rag", "allowedGroups": ["*"]},
    {"useCaseId": "default", "runtime": "simple-rag", "allowedGroups": ["*"]},
])
def test_no_index_or_use_case_id_is_reserved(monkeypatch, body):
    # Neither name is special
    status, problem, table = _create(monkeypatch, body)
    assert status == 201, problem
    table.put_item.assert_called_once()


def test_an_unexpected_error_gives_only_a_request_id(monkeypatch):
    import handler
    monkeypatch.setattr("handler._table", MagicMock(side_effect=RuntimeError("secret detail")))
    event = {"httpMethod": "GET", **_caller("admins")}
    event["requestContext"] = {**event["requestContext"], "requestId": "api-req-1"}
    result = handler.handler(event, MagicMock())
    assert result["statusCode"] == 500 and "secret" not in result["body"]
    assert json.loads(result["body"])["requestId"] == "api-req-1"


def test_a_use_case_thats_already_registered_is_a_conflict(monkeypatch):
    import handler
    from botocore.exceptions import ClientError
    table = _registry_of(monkeypatch)
    table.put_item.side_effect = ClientError(
        {"Error": {"Code": "ConditionalCheckFailedException", "Message": "x"}}, "PutItem")
    body = json.dumps({"useCaseId": "legal", "runtime": "simple-rag", "allowedGroups": ["*"]})
    result = handler.handler({"httpMethod": "POST", "body": body, **_caller("admins")}, MagicMock())
    assert result["statusCode"] == 409


# ── Maximum values ────────────────────────────────────────────────────────────

_OVER = [("ragTopK", 50), ("maxTokens", 8192), ("maxConversationTurns", 50)]
_RAG = {"allowedGroups": ["*"], "useCaseId": "new-one", "runtime": "simple-rag"}


@pytest.mark.parametrize(("name", "maximum"), _OVER)
def test_a_new_use_case_cant_go_over_a_maximum(monkeypatch, name, maximum):
    status, message, table = _create(monkeypatch, {**_RAG, name: maximum + 1})
    assert (status, message) == (400, f"{name} must be at most {maximum}")
    table.put_item.assert_not_called()
    assert _create(monkeypatch, {**_RAG, name: maximum})[0] == 201


@pytest.mark.parametrize(("name", "maximum"), _OVER)
def test_a_change_cant_set_a_new_value_over_a_maximum(monkeypatch, name, maximum):
    from decimal import Decimal
    over = {**_FULL_ITEM, name: Decimal(maximum + 10)}
    for stored in (_FULL_ITEM, over):
        status, message, table = _change(monkeypatch, "hr-assistant", {name: maximum + 1}, stored)
        assert (status, message) == (400, f"{name} must be at most {maximum}")
        table.update_item.assert_not_called()
    # Its value can be sent back as it is, brought down to the maximum or removed
    for value in (maximum + 10, maximum, None):
        assert _change(monkeypatch, "hr-assistant", {name: value}, over)[0] == 200


def test_a_use_case_over_a_maximum_can_still_be_changed_and_re_registered(monkeypatch):
    from decimal import Decimal
    stored = {**_FULL_ITEM, "maxTokens": Decimal(20000), "active": False}
    assert _change(monkeypatch, "hr-assistant", {"description": "New"}, stored)[0] == 200
    assert _change(monkeypatch, "hr-assistant", {"active": True}, stored)[0] == 200


def test_administrators_see_what_is_over_a_maximum_and_can_send_it_back(monkeypatch):
    from decimal import Decimal

    import handler
    stored = {**_FULL_ITEM, "maxTokens": Decimal(20000), "ragTopK": Decimal(50)}
    table = _registry(monkeypatch, stored)
    path = {"pathParameters": {"useCaseId": "hr-assistant"}}
    listed = json.loads(handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())["body"])
    read = json.loads(handler.handler({"httpMethod": "GET", **path, **_caller("admins")}, MagicMock())["body"])
    assert listed["useCases"][0]["overMaximum"] == read["overMaximum"] == {"maxTokens": 8192}

    assert _put({"overMaximum": read["overMaximum"], "maxTokens": read["maxTokens"]}, "hr-assistant")["status"] == 200
    assert "overMaximum" not in json.dumps(table.update_item.call_args.kwargs, default=str)


def test_nothing_over_a_maximum_is_left_out_and_others_never_see_it(monkeypatch):
    from decimal import Decimal

    import handler
    _registry(monkeypatch, _FULL_ITEM)
    result = handler.handler({"httpMethod": "GET", **_caller("admins")}, MagicMock())
    assert "overMaximum" not in result["body"]
    _registry(monkeypatch, {**_FULL_ITEM, "allowedGroups": ["*"], "maxTokens": Decimal(20000)})
    result = handler.handler({"httpMethod": "GET", **_caller("staff")}, MagicMock())
    assert json.loads(result["body"])["count"] == 1
    assert "overMaximum" not in result["body"]


def test_the_stacks_and_the_console_have_the_same_maximums():
    import re
    from pathlib import Path

    from handler import MAXIMUMS
    src = Path(__file__).resolve().parents[3]
    config = (src / "infra/lib/config.ts").read_text()
    block = re.search(r"SETTING_MAXIMUMS = \{(.*?)\}", config, re.DOTALL)
    assert block and {n: int(v) for n, v in re.findall(r"(\w+): (\d+)", block[1])} == MAXIMUMS
    fields = (src / "frontend/hitl-review/src/useCaseFields.ts").read_text()
    for name, maximum in MAXIMUMS.items():
        field = re.search(rf"\{{ key: '{name}'.*?\}}", fields, re.DOTALL)
        assert field and f"max: {maximum}," in field[0], name
