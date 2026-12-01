"""The capacity, personal data check and idle timeout settings reach AWS as configured. Only reads settings."""

import pytest


@pytest.fixture
def lambda_client(deployment):
    return deployment.session.client("lambda")


def test_ingestion_has_its_concurrency_limit(deployment, lambda_client):
    (source,) = lambda_client.list_event_source_mappings(
        FunctionName=f"{deployment.names.prefix}-ingestion")["EventSourceMappings"]
    assert source["State"] == "Enabled"
    assert source.get("ScalingConfig") == {
        "MaximumConcurrency": deployment.config.get("ingestionMaxConcurrency", 5)}


def test_the_router_has_concurrency_reserved_only_if_its_set(deployment, lambda_client):
    reserved = lambda_client.get_function_concurrency(FunctionName=f"{deployment.names.prefix}-runtime-router")
    assert reserved.get("ReservedConcurrentExecutions") == deployment.config.get("routerReservedConcurrency")


def test_pre_validation_has_the_personal_data_check_setting(deployment, lambda_client):
    variables = lambda_client.get_function_configuration(
        FunctionName=f"{deployment.names.prefix}-pre-validation")["Environment"]["Variables"]
    expected = deployment.config.get("enableHighRiskPiiCheck", True)
    assert variables["ENABLE_HIGH_RISK_PII_CHECK"] == str(expected).lower()


@pytest.mark.agentcore
def test_idle_strands_sessions_end_after_15_minutes(deployment):
    client = deployment.session.client("bedrock-agentcore-control")
    name = f"{deployment.names.prefix.replace('-', '_')}_strands_agent"
    runtimes = [r for page in client.get_paginator("list_agent_runtimes").paginate() for r in page["agentRuntimes"]]
    runtime_id = next(r["agentRuntimeId"] for r in runtimes if r["agentRuntimeName"] == name)
    runtime = client.get_agent_runtime(agentRuntimeId=runtime_id)
    assert runtime["status"] == "READY"
    assert runtime["lifecycleConfiguration"]["idleRuntimeSessionTimeout"] == 900
