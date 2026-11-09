"""Network: the AgentCore Runtime's network matches serviceNetwork and agentcoreInVpc."""

import pytest

pytestmark = pytest.mark.agentcore


def test_agentcore_runtime_network_matches_agentcore_in_vpc(deployment):
    control = deployment.session.client("bedrock-agentcore-control")
    name = f"{deployment.names.prefix.replace('-', '_')}_strands_agent"
    runtimes = [r for page in control.get_paginator("list_agent_runtimes").paginate()
                for r in page["agentRuntimes"] if r["agentRuntimeName"] == name]
    assert runtimes, f"no AgentCore Runtime named {name}"
    network = control.get_agent_runtime(agentRuntimeId=runtimes[0]["agentRuntimeId"])["networkConfiguration"]
    in_vpc = deployment.service_network == "vpc" and deployment.config.get("agentcoreInVpc", True)
    assert network["networkMode"] == ("VPC" if in_vpc else "PUBLIC")
