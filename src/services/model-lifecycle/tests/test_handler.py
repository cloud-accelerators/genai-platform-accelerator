"""Unit tests for model-lifecycle — warns before a Bedrock model in use is retired."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

# Set per test, so other Lambdas' tests in the same run keep their own values
ENV = {
    "AWS_REGION":              "eu-west-2",
    "BEDROCK_MODEL_ID":        "eu.anthropic.claude-sonnet-4-6",
    "JUDGE_MODEL_ID":          "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
    "FALLBACK_MODEL_ID":       "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
    "JUDGE_FALLBACK_MODEL_ID": "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
    "EMBEDDING_MODEL_ID":      "amazon.titan-embed-text-v2:0",
    "USE_CASE_REGISTRY_TABLE": "accelerator-use-case-registry",
    "ALERT_TOPIC_ARN":         "arn:aws:sns:eu-west-2:123456789012:accelerator-alerts",
    "RESOURCE_PREFIX":         "accelerator",
}

NOW = datetime.now(UTC)
PROFILE_REGIONS = ["eu-west-1", "eu-west-2"]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)


def _ctx():
    ctx = MagicMock()
    ctx.function_name = "accelerator-model-lifecycle"
    ctx.function_memory_size = 256
    ctx.aws_request_id = "test-request-id"
    ctx.invoked_function_arn = "arn:aws:lambda:eu-west-2:123456789012:function:test"
    return ctx


def _client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "Op")


def _profile(model_id):
    base = model_id.split(".", 1)[1]
    return {"models": [{"modelArn": f"arn:aws:bedrock:{r}::foundation-model/{base}"} for r in PROFILE_REGIONS]}


class FakeBedrock:
    """Bedrock control plane for one Region, with lifecycles keyed by model ID."""

    def __init__(self, region, lifecycles, missing):
        self.region, self.lifecycles, self.missing = region, lifecycles, missing

    def get_inference_profile(self, inferenceProfileIdentifier):
        if inferenceProfileIdentifier in self.missing:
            raise _client_error("ResourceNotFoundException")
        return _profile(inferenceProfileIdentifier)

    def get_prompt_router(self, promptRouterArn):
        return {"models": [{"modelArn": f"arn:aws:bedrock:{self.region}::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0"}]}

    def get_foundation_model(self, modelIdentifier):
        if modelIdentifier in self.missing:
            raise _client_error("ValidationException")
        if self.region == "eu-south-1":
            raise _client_error("UnrecognizedClientException")
        return {"modelDetails": {"modelLifecycle": self.lifecycles.get(modelIdentifier, {"status": "ACTIVE"})}}


@pytest.fixture
def run():
    """Run the handler against fake Bedrock, registry and SNS; returns (result, sns mock)."""
    def _run(lifecycles=None, missing=(), use_cases=(), event=None, flags=None):
        import handler
        handler._bedrock_clients.clear()
        table = MagicMock()
        table.scan.return_value = {"Items": list(use_cases)}
        dynamodb = MagicMock()
        dynamodb.Table.return_value = table
        sns = MagicMock()
        with patch("handler.boto3.client",
                   side_effect=lambda svc, region_name: FakeBedrock(region_name, lifecycles or {}, set(missing))), \
             patch("handler.get_dynamodb_resource", return_value=dynamodb), \
             patch("handler.get_sns_client", return_value=sns), \
             patch("handler.read_flags", return_value=flags or {}):
            result = handler.handler(event or {}, _ctx())
        return result, sns
    return _run


def _legacy(days_left, legacy_days_ago=30):
    return {"status": "LEGACY", "legacyTime": NOW - timedelta(days=legacy_days_ago),
            "endOfLifeTime": NOW + timedelta(days=days_left, hours=1)}


# ── Collecting models ─────────────────────────────────────────────────────────

def test_checks_each_configured_model_once_with_every_setting_that_uses_it(run):
    result, _ = run()
    used = {c["configuredId"]: c["usedBy"] for c in result["checked"]}
    assert used["eu.anthropic.claude-haiku-4-5-20251001-v1:0"] == ["judgeModelId", "fallbackModelId", "judgeFallbackModelId"]
    assert used["amazon.titan-embed-text-v2:0"] == ["embeddingModelId"]
    assert len(used) == 3


def test_includes_the_knowledge_bases_parsing_model_when_set(run, monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_BASE_PARSING_MODEL_ID", "eu.amazon.nova-lite-v1:0")
    result, _ = run()
    used = {c["configuredId"]: c["usedBy"] for c in result["checked"]}
    assert used["eu.amazon.nova-lite-v1:0"] == ["knowledgeBaseParsingModelId"]


def test_checks_the_rerank_model_in_the_region_it_is_called_in(run, monkeypatch):
    monkeypatch.setenv("RERANK_MODEL_ID", "amazon.rerank-v1:0")
    monkeypatch.setenv("RERANK_REGION", "eu-central-1")
    result, sns = run(lifecycles={"amazon.rerank-v1:0": _legacy(14)})
    rerank = next(c for c in result["checked"] if c["usedBy"] == ["rerankModelId"])
    assert rerank["configuredId"] == "arn:aws:bedrock:eu-central-1::foundation-model/amazon.rerank-v1:0"
    assert [(c["region"], c["modelId"]) for c in rerank["checks"]] == [("eu-central-1", "amazon.rerank-v1:0")]
    # Retiring: its email names the setting to change
    assert [p["usedBy"] for p in result["problems"]] == [["rerankModelId"]]
    assert "rerankModelId" in sns.publish.call_args.kwargs["Message"]


# ── Knowledge Bases' embedding models ─────────────────────────────────────────

TITAN_ARN = "arn:aws:bedrock:eu-west-2::foundation-model/amazon.titan-embed-text-v2:0"
COHERE_ARN = "arn:aws:bedrock:eu-west-2::foundation-model/cohere.embed-multilingual-v3"


@pytest.fixture
def knowledge_bases(monkeypatch):
    """Set the embedding model ARN (or error) of each Knowledge Base; returns the bedrock-agent mock."""
    import handler
    client = MagicMock()

    def _set(models):
        def get(knowledgeBaseId):
            model = models[knowledgeBaseId]
            if isinstance(model, Exception):
                raise model
            config = {"type": "VECTOR", "vectorKnowledgeBaseConfiguration": {"embeddingModelArn": model}} \
                if model else {"type": "KENDRA"}
            return {"knowledgeBase": {"knowledgeBaseConfiguration": config}}
        client.get_knowledge_base.side_effect = get
        return client
    monkeypatch.setattr(handler, "_bedrock_agent", client)
    # As the Region is read when the module loads, before ENV is set
    monkeypatch.setattr(handler, "REGION", ENV["AWS_REGION"])
    return _set


def test_warns_when_a_knowledge_bases_embedding_model_is_retiring(run, knowledge_bases, monkeypatch):
    monkeypatch.setenv("BEDROCK_KB_ID", "KB1")
    knowledge_bases({"KB1": COHERE_ARN})
    result, sns = run(lifecycles={"cohere.embed-multilingual-v3": _legacy(30)})
    assert [(p["configuredId"], p["usedBy"]) for p in result["problems"]] == [
        ("cohere.embed-multilingual-v3", ["embedding model of Knowledge Base KB1"])]
    assert "embedding model of Knowledge Base KB1" in sns.publish.call_args.kwargs["Message"]


def test_a_knowledge_base_on_the_deployments_embedding_model_adds_no_second_entry(run, knowledge_bases, monkeypatch):
    monkeypatch.setenv("BEDROCK_KB_ID", "KB1")
    knowledge_bases({"KB1": TITAN_ARN})
    result, _ = run()
    used = {c["configuredId"]: c["usedBy"] for c in result["checked"]}
    assert used["amazon.titan-embed-text-v2:0"] == ["embeddingModelId", "embedding model of Knowledge Base KB1"]
    assert len(used) == 3


def test_checks_the_judges_own_knowledge_base_too(run, knowledge_bases, monkeypatch):
    monkeypatch.setenv("BEDROCK_KB_ID", "KB1")
    monkeypatch.setenv("JUDGE_KB_ID", "KB2")
    knowledge_bases({"KB1": TITAN_ARN, "KB2": COHERE_ARN})
    result, _ = run()
    used = {c["configuredId"]: c["usedBy"] for c in result["checked"]}
    assert used["cohere.embed-multilingual-v3"] == ["embedding model of Knowledge Base KB2"]


def test_looks_a_shared_knowledge_base_up_once(run, knowledge_bases, monkeypatch):
    monkeypatch.setenv("BEDROCK_KB_ID", "KB1")
    monkeypatch.setenv("JUDGE_KB_ID", "KB1")
    client = knowledge_bases({"KB1": TITAN_ARN})
    run()
    client.get_knowledge_base.assert_called_once_with(knowledgeBaseId="KB1")


def test_looks_nothing_up_without_a_knowledge_base(run, knowledge_bases):
    client = knowledge_bases({})
    result, _ = run()
    client.get_knowledge_base.assert_not_called()
    assert len(result["checked"]) == 3


def test_a_knowledge_base_that_cant_be_read_doesnt_stop_the_check(run, knowledge_bases, monkeypatch):
    import handler
    monkeypatch.setenv("BEDROCK_KB_ID", "KB1")
    monkeypatch.setenv("JUDGE_KB_ID", "KB2")
    knowledge_bases({"KB1": _client_error("AccessDeniedException"), "KB2": COHERE_ARN})
    with patch.object(handler.logger, "warning") as warning:
        result, _ = run()
    assert warning.call_args.args == ("model_lifecycle_without_knowledge_base",)
    assert warning.call_args.kwargs["extra"] == {"knowledge_base_id": "KB1"}
    used = {c["configuredId"] for c in result["checked"]}
    assert {"eu.anthropic.claude-sonnet-4-6", "cohere.embed-multilingual-v3"} <= used


def test_a_knowledge_base_without_an_embedding_model_adds_nothing(run, knowledge_bases, monkeypatch):
    monkeypatch.setenv("BEDROCK_KB_ID", "KB1")
    knowledge_bases({"KB1": None})
    result, _ = run()
    assert len(result["checked"]) == 3


def _rerank_arn(model_id):
    return f"arn:aws:bedrock:eu-central-1::foundation-model/{model_id}"


@pytest.fixture
def reranks(monkeypatch):
    monkeypatch.setenv("RERANK_MODEL_ID", "amazon.rerank-v1:0")
    monkeypatch.setenv("RERANK_REGION", "eu-central-1")
    monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", "[]")


def test_checks_each_use_cases_rerank_model_in_the_rerank_region(run, reranks):
    result, _ = run(use_cases=[{"useCaseId": "legal", "rerankModelId": "cohere.rerank-v3-5:0"}])
    used = {c["configuredId"]: c["usedBy"] for c in result["checked"]}
    assert used[_rerank_arn("cohere.rerank-v3-5:0")] == ["use case legal (rerankModelId)"]


def test_checks_only_the_listed_rerank_models(run, reranks, monkeypatch):
    # With no list, a known model may not be offered in the rerank Region, so isn't checked
    result, _ = run()
    assert _rerank_arn("cohere.rerank-v3-5:0") not in {c["configuredId"] for c in result["checked"]}
    monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", '["amazon.rerank-v1:0", "cohere.rerank-v3-5:0"]')
    result, _ = run()
    used = {c["configuredId"]: c["usedBy"] for c in result["checked"]}
    assert used[_rerank_arn("cohere.rerank-v3-5:0")] == ["allowedRerankModelIds"]
    assert used[_rerank_arn("amazon.rerank-v1:0")] == ["rerankModelId", "allowedRerankModelIds"]


def test_a_use_cases_rerank_model_isnt_checked_when_the_deployment_reranks_nothing(run):
    result, _ = run(use_cases=[{"useCaseId": "legal", "rerankModelId": "cohere.rerank-v3-5:0"}])
    assert not any("rerank" in c["configuredId"] for c in result["checked"])


def test_includes_models_use_cases_override_with(run):
    result, _ = run(use_cases=[{"useCaseId": "legal", "modelId": "anthropic.claude-3-sonnet-20240229-v1:0"}])
    used = {c["configuredId"]: c["usedBy"] for c in result["checked"]}
    assert used["anthropic.claude-3-sonnet-20240229-v1:0"] == ["use case legal (modelId)"]


def test_includes_models_changed_in_appconfig_its_allowed_list_and_overrides(run):
    result, _ = run(flags={
        "activeModel": "eu.anthropic.claude-sonnet-4-6",          # as deployed: not repeated
        "judgeModel": "eu.amazon.nova-lite-v1:0",                  # changed in AppConfig
        "allowedModelIds": ["eu.anthropic.claude-sonnet-4-6", "eu.meta.llama3-2-3b-instruct-v1:0"],
        "modelOverrides": {"eu.anthropic.claude-sonnet-4-6": "eu.amazon.nova-pro-v1:0"},
    })
    used = {c["configuredId"]: c["usedBy"] for c in result["checked"]}
    assert used["eu.anthropic.claude-sonnet-4-6"] == ["bedrockModelId", "allowedModelIds"]
    assert used["eu.amazon.nova-lite-v1:0"] == ["AppConfig judgeModel"]
    assert used["eu.meta.llama3-2-3b-instruct-v1:0"] == ["allowedModelIds"]
    assert used["eu.amazon.nova-pro-v1:0"] == ["AppConfig modelOverrides (in place of eu.anthropic.claude-sonnet-4-6)"]


ALLOWED = {"allowedModelIds": ["eu.anthropic.claude-sonnet-4-6"]}


def test_emails_the_use_cases_whose_model_isnt_allowed(run):
    result, sns = run(flags=ALLOWED, use_cases=[
        {"useCaseId": "legal", "modelId": "eu.meta.llama3-2-3b-instruct-v1:0", "active": True},
        {"useCaseId": "hr", "modelId": "eu.anthropic.claude-sonnet-4-6"},
        {"useCaseId": "old", "fallbackModelId": "eu.meta.llama3-2-3b-instruct-v1:0", "active": False},
    ])
    assert result["notAllowed"] == [{"useCaseId": "legal", "setting": "modelId",
                                     "modelId": "eu.meta.llama3-2-3b-instruct-v1:0"}]
    assert "doesn't allow" in sns.publish.call_args.kwargs["Subject"]
    assert "legal: modelId eu.meta.llama3-2-3b-instruct-v1:0" in sns.publish.call_args.kwargs["Message"]
    assert len(sns.publish.call_args.kwargs["Subject"]) <= 100


def test_the_deployments_own_models_are_always_allowed(run):
    # The judge model isn't listed, but a use case may still fall back to it
    result, sns = run(flags={**ALLOWED, "judgeModel": "eu.anthropic.claude-haiku-4-5-20251001-v1:0"},
                      use_cases=[{"useCaseId": "hr", "fallbackModelId": "eu.anthropic.claude-haiku-4-5-20251001-v1:0"}])
    assert result["notAllowed"] == [] and not sns.publish.called


def test_without_an_allowed_list_no_use_case_is_reported(run):
    result, sns = run(use_cases=[{"useCaseId": "legal", "modelId": "eu.meta.llama3-2-3b-instruct-v1:0"}])
    assert result["notAllowed"] == [] and not sns.publish.called


def test_the_deploy_time_list_applies_when_the_flags_cant_be_read(run, monkeypatch):
    monkeypatch.setenv("ALLOWED_MODEL_IDS", '["eu.anthropic.claude-sonnet-4-6"]')
    result, _ = run(use_cases=[{"useCaseId": "legal", "modelId": "eu.meta.llama3-2-3b-instruct-v1:0"}])
    assert [f["useCaseId"] for f in result["notAllowed"]] == ["legal"]


def test_emails_the_use_cases_whose_rerank_model_isnt_allowed(run, reranks, monkeypatch):
    monkeypatch.setenv("ALLOWED_RERANK_MODEL_IDS", '["amazon.rerank-v1:0"]')
    result, sns = run(use_cases=[
        {"useCaseId": "legal", "rerankModelId": "cohere.rerank-v3-5:0"},
        {"useCaseId": "hr", "rerankModelId": "amazon.rerank-v1:0"},
    ])
    assert result["notAllowed"] == [{"useCaseId": "legal", "setting": "rerankModelId",
                                     "modelId": "cohere.rerank-v3-5:0"}]
    message = sns.publish.call_args.kwargs["Message"]
    assert "legal: rerankModelId cohere.rerank-v3-5:0" in message and "allowedRerankModelIds" in message


def test_no_use_case_is_reported_for_its_rerank_model_when_the_deployment_reranks_nothing(run):
    result, _ = run(use_cases=[{"useCaseId": "legal", "rerankModelId": "cohere.rerank-v3-5:0"}])
    assert result["notAllowed"] == []


def test_not_allowed_isnt_emailed_with_notify_false(run):
    result, sns = run(flags=ALLOWED, event={"notify": False},
                      use_cases=[{"useCaseId": "legal", "modelId": "eu.meta.llama3-2-3b-instruct-v1:0"}])
    assert result["notAllowed"] and not sns.publish.called


def test_reads_every_page_of_the_registry():
    import handler
    table = MagicMock()
    table.scan.side_effect = [
        {"Items": [{"useCaseId": "a", "modelId": "m1"}], "LastEvaluatedKey": {"useCaseId": "a"}},
        {"Items": [{"useCaseId": "b", "fallbackModelId": "m2"}]},
    ]
    dynamodb = MagicMock()
    dynamodb.Table.return_value = table
    with patch("handler.get_dynamodb_resource", return_value=dynamodb):
        used = handler.models_in_use()
    assert used["m1"] == ["use case a (modelId)"] and used["m2"] == ["use case b (fallbackModelId)"]
    assert table.scan.call_args_list[1].kwargs["ExclusiveStartKey"] == {"useCaseId": "a"}


# ── Resolving IDs ─────────────────────────────────────────────────────────────

def test_follows_an_inference_profile_to_each_region(run):
    result, _ = run()
    sonnet = next(c for c in result["checked"] if c["configuredId"] == "eu.anthropic.claude-sonnet-4-6")
    assert [(c["region"], c["modelId"]) for c in sonnet["checks"]] == [
        ("eu-west-1", "anthropic.claude-sonnet-4-6"), ("eu-west-2", "anthropic.claude-sonnet-4-6")]


def test_follows_a_prompt_router_to_its_models():
    import handler
    handler._bedrock_clients.clear()
    arn = "arn:aws:bedrock:eu-west-2:123456789012:default-prompt-router/anthropic.claude:1"
    with patch("handler.boto3.client", side_effect=lambda svc, region_name: FakeBedrock(region_name, {}, set())):
        assert handler.resolve(arn) == [("eu-west-2", "anthropic.claude-haiku-4-5-20251001-v1:0")]


def test_skips_custom_and_provisioned_models(run):
    arn = "arn:aws:bedrock:eu-west-2:123456789012:custom-model/abc"
    result, sns = run(use_cases=[{"useCaseId": "tuned", "modelId": arn}])
    tuned = next(c for c in result["checked"] if c["configuredId"] == arn)
    assert tuned["skipped"] and tuned["checks"] == []
    assert result["problems"] == [] and not sns.publish.called


# ── Problems and emails ───────────────────────────────────────────────────────

def test_no_email_when_every_model_is_active(run):
    result, sns = run()
    assert result["problems"] == [] and result["emailed"] is False
    sns.publish.assert_not_called()


def test_emails_the_day_a_model_turns_legacy(run):
    result, sns = run(lifecycles={"anthropic.claude-sonnet-4-6": _legacy(170, legacy_days_ago=0)})
    assert result["emailed"] is True
    subject = sns.publish.call_args.kwargs["Subject"]
    body = sns.publish.call_args.kwargs["Message"]
    assert "retires in 170 days" in subject
    assert "eu.anthropic.claude-sonnet-4-6" in body and "bedrockModelId" in body
    assert "eu-west-1, eu-west-2" in body


@pytest.mark.parametrize("days_left, emailed", [(90, True), (89, False), (30, True), (8, False), (7, True), (1, True), (-2, True)])
def test_reminds_on_set_days_and_every_day_of_the_last_week(run, days_left, emailed):
    result, sns = run(lifecycles={"amazon.titan-embed-text-v2:0": _legacy(days_left)})
    assert len(result["problems"]) == 1
    assert result["emailed"] is emailed
    assert sns.publish.called is emailed


def test_emails_every_day_a_model_cant_be_found(run):
    result, sns = run(missing={"eu.anthropic.claude-sonnet-4-6"})
    assert result["problems"][0]["status"] == "NOT_FOUND"
    assert "can't be found" in sns.publish.call_args.kwargs["Subject"]


def test_a_region_that_cant_be_checked_isnt_a_problem(run):
    global PROFILE_REGIONS
    original, PROFILE_REGIONS = PROFILE_REGIONS, ["eu-west-2", "eu-south-1"]
    try:
        result, sns = run()
    finally:
        PROFILE_REGIONS = original
    statuses = {c["status"] for e in result["checked"] for c in e["checks"]}
    assert "UNCHECKED" in statuses
    assert result["problems"] == [] and not sns.publish.called


def test_notify_false_reports_without_emailing(run):
    result, sns = run(lifecycles={"amazon.titan-embed-text-v2:0": _legacy(7)}, event={"notify": False})
    assert result["problems"] and result["emailed"] is False
    sns.publish.assert_not_called()


def test_publishes_the_metrics_the_alarm_watches(run):
    import handler
    with patch.object(handler.metrics, "add_metric") as add_metric:
        run(lifecycles={"amazon.titan-embed-text-v2:0": _legacy(45)})
    published = {c.args[0]: c.args[2] for c in add_metric.call_args_list}
    assert published["ModelsRetiring"] == 1
    assert published["ModelDaysToEndOfLife"] == 45


def test_subject_fits_sns_limit(run):
    _, sns = run(lifecycles={"amazon.titan-embed-text-v2:0": _legacy(7)})
    assert len(sns.publish.call_args.kwargs["Subject"]) <= 100


# ── Prompt routers (ADR-016) ──────────────────────────────────────────────────

NOVA_ROUTER = "arn:aws:bedrock:eu-west-2:123456789012:prompt-router/nova1"
PROFILE_ARN = "arn:aws:bedrock:eu-west-2:123456789012:inference-profile/"
ROUTERS = {"nova": {"arn": NOVA_ROUTER, "models": ["eu.amazon.nova-lite-v1:0", "eu.amazon.nova-pro-v1:0"]}}


class NovaRouterBedrock(FakeBedrock):
    """A router as Bedrock returns one: inference-profile ARNs, its default given apart as fallbackModel."""

    def get_prompt_router(self, promptRouterArn):
        if promptRouterArn in self.missing:
            raise _client_error("ResourceNotFoundException")
        return {"models": [{"modelArn": f"{PROFILE_ARN}eu.amazon.nova-lite-v1:0"}],
                "fallbackModel": {"modelArn": f"{PROFILE_ARN}eu.amazon.nova-pro-v1:0"}}


@pytest.fixture
def run_routers(monkeypatch):
    """Run the handler with the deployment's routers, against a Bedrock that returns profile ARNs."""
    def _run(lifecycles=None, missing=(), use_cases=(), flags=None, routers=None):
        import handler
        handler._bedrock_clients.clear()
        monkeypatch.setattr(handler, "prompt_routers", lambda: ROUTERS if routers is None else routers)
        monkeypatch.setattr("utils.prompt_routers", lambda: ROUTERS if routers is None else routers)
        table = MagicMock()
        table.scan.return_value = {"Items": list(use_cases)}
        dynamodb = MagicMock()
        dynamodb.Table.return_value = table
        sns = MagicMock()
        with patch("handler.boto3.client",
                   side_effect=lambda svc, region_name: NovaRouterBedrock(region_name, lifecycles or {}, set(missing))), \
             patch("handler.get_dynamodb_resource", return_value=dynamodb), \
             patch("handler.get_sns_client", return_value=sns), \
             patch("handler.read_flags", return_value=flags or {}):
            result = handler.handler({}, _ctx())
        return result, sns
    return _run


def test_follows_a_routers_profile_models_and_its_default_to_each_region(run_routers):
    result, _ = run_routers()
    router = next(c for c in result["checked"] if c["configuredId"] == "prompt-router:nova")
    assert {(c["region"], c["modelId"]) for c in router["checks"]} == {
        (r, m) for r in PROFILE_REGIONS for m in ("amazon.nova-lite-v1:0", "amazon.nova-pro-v1:0")}


def test_a_router_names_the_use_cases_on_it(run_routers):
    result, _ = run_routers(use_cases=[{"useCaseId": "faq", "runtime": "simple-rag", "modelId": "prompt-router:nova"}])
    router = next(c for c in result["checked"] if c["configuredId"] == "prompt-router:nova")
    assert router["usedBy"] == ["promptRouters.nova", "use case faq (modelId)"]


@pytest.mark.parametrize("days_left, emailed", [(270, True), (269, False), (180, True)])
def test_a_router_is_reminded_about_earlier(run_routers, days_left, emailed):
    # The router's default model, only reachable through it
    result, sns = run_routers(lifecycles={"amazon.nova-pro-v1:0": _legacy(days_left)})
    assert result["emailed"] is emailed
    if emailed:
        assert "A prompt router" in sns.publish.call_args.kwargs["Message"]


def test_a_single_model_isnt_reminded_at_270_days(run):
    result, _ = run(lifecycles={"amazon.titan-embed-text-v2:0": _legacy(270)})
    assert result["emailed"] is False


def test_a_router_given_by_arn_that_no_longer_exists_is_emailed(run_routers):
    result, sns = run_routers(missing={NOVA_ROUTER})
    problem = next(p for p in result["problems"] if p["configuredId"] == "prompt-router:nova")
    assert problem["status"] == "NOT_FOUND" and sns.publish.called


def test_emails_the_use_cases_on_a_router_that_was_removed(run_routers):
    result, sns = run_routers(routers={}, use_cases=[
        {"useCaseId": "faq", "runtime": "simple-rag", "modelId": "prompt-router:nova"}])
    assert result["notAllowed"] == [{"useCaseId": "faq", "setting": "modelId", "modelId": "prompt-router:nova",
                                     "problem": "prompt router nova isn't configured in this deployment"}]
    # Not reported as a model that can't be found: the use case still answers
    assert result["problems"] == []
    assert "router" in sns.publish.call_args.kwargs["Subject"]


def test_emails_the_use_cases_on_a_router_switched_off_in_appconfig(run_routers, monkeypatch):
    monkeypatch.setenv("ALLOWED_MODEL_IDS", '["prompt-router:nova", "eu.amazon.nova-lite-v1:0", "eu.amazon.nova-pro-v1:0"]')
    result, _ = run_routers(flags={"allowedModelIds": ["eu.amazon.nova-lite-v1:0"]}, use_cases=[
        {"useCaseId": "faq", "runtime": "simple-rag", "modelId": "prompt-router:nova"}])
    assert "switched off" in result["notAllowed"][0]["problem"]


def test_a_router_in_use_isnt_reported_when_it_can_be_used(run_routers):
    result, _ = run_routers(use_cases=[{"useCaseId": "faq", "runtime": "simple-rag", "modelId": "prompt-router:nova"}])
    assert result["notAllowed"] == []
