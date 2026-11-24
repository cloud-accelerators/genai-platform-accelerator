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
    if in_vpc:
        # Its own security group, not the Lambdas', so a teardown doesn't wait for AgentCore
        resources = [r for page in deployment.session.client("cloudformation").get_paginator(
                         "list_stack_resources").paginate(StackName=deployment.stack("Foundation"))
                     for r in page["StackResourceSummaries"]]
        agentcore_group = [r["PhysicalResourceId"] for r in resources
                           if r["LogicalResourceId"].startswith("AgentCoreSecurityGroup")
                           and r["ResourceType"] == "AWS::EC2::SecurityGroup"]
        assert network["networkModeConfig"]["securityGroups"] == agentcore_group


def test_managed_agent_harness_network_matches_agentcore_in_vpc(deployment):
    if not deployment.config.get("managedAgentRuntime", True):
        pytest.skip("managedAgentRuntime is false, so the deployment has no harness")
    control = deployment.session.client("bedrock-agentcore-control")
    name = f"{deployment.names.prefix.replace('-', '_')}_managed_agent"
    harnesses = [h for h in control.list_harnesses()["harnesses"] if h["harnessName"] == name]
    assert harnesses, f"no AgentCore Harness named {name}"
    harness = control.get_harness(harnessId=harnesses[0]["harnessId"])["harness"]
    network = harness["environment"]["agentCoreRuntimeEnvironment"]["networkConfiguration"]
    in_vpc = deployment.service_network == "vpc" and deployment.config.get("agentcoreInVpc", True)
    assert network["networkMode"] == ("VPC" if in_vpc else "PUBLIC")
