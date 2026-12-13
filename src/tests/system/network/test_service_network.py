"""Network: the deployment is built the way its serviceNetwork setting says (docs/configuration.md#service-network)."""

import pytest

# Authorizers handle only tokens, so they run outside the VPC with either setting
AUTHORIZERS = ("ws-authorizer", "oidc-authorizer")


def _platform_functions(deployment) -> dict[str, dict]:
    """The deployment's Lambda functions, except the authorizers, by name."""
    prefix = deployment.names.prefix
    functions = {}
    for page in deployment.session.client("lambda").get_paginator("list_functions").paginate():
        for fn in page["Functions"]:
            name = fn["FunctionName"]
            if name.startswith(f"{prefix}-") and not name.endswith(AUTHORIZERS):
                functions[name] = fn
    return functions


def _stack_resources(deployment, kind: str, resource_type: str) -> list[str]:
    """Physical IDs of one stack's resources of a type."""
    paginator = deployment.session.client("cloudformation").get_paginator("list_stack_resources")
    return [r["PhysicalResourceId"]
            for page in paginator.paginate(StackName=deployment.stack(kind))
            for r in page["StackResourceSummaries"] if r["ResourceType"] == resource_type]


def _leftover(deployment, filters: list[dict]) -> list[dict]:
    """Security groups matching the filters that Foundation doesn't own: left behind by a teardown or switch."""
    groups = deployment.session.client("ec2").describe_security_groups(Filters=filters)["SecurityGroups"]
    owned = set(_stack_resources(deployment, "Foundation", "AWS::EC2::SecurityGroup"))
    return [g for g in groups if g["GroupId"] not in owned]


def _expected_endpoints(config: dict) -> set[str]:
    """The EC2 VPC endpoints Foundation creates for these settings.

    OpenSearch Serverless's endpoint is its own kind, not one of these: see
    test_opensearch_is_reached_only_through_its_own_endpoint.
    """
    if config.get("serviceNetwork", "public") == "public":
        return set()
    services = {"s3", "dynamodb", "bedrock-runtime", "textract"}
    if config.get("enablePreValidation", True) or config.get("enablePiiScrubbing", False):
        services.add("comprehend")
    if config.get("networkMode", "regional-waf") != "regional-waf":
        services.add("execute-api")
    return services


def test_lambdas_are_placed_as_service_network_says(deployment):
    functions = _platform_functions(deployment)
    assert functions, "found none of the deployment's Lambda functions"
    in_vpc = {name: fn.get("VpcConfig", {}).get("VpcId") for name, fn in functions.items()
              if fn.get("VpcConfig", {}).get("VpcId")}
    if deployment.service_network == "public":
        assert in_vpc == {}, f"in a VPC with serviceNetwork public: {sorted(in_vpc)}"
    else:
        outside = sorted(set(functions) - set(in_vpc))
        assert outside == [], f"outside the VPC with serviceNetwork vpc: {outside}"
        assert set(in_vpc.values()) == {deployment.config["vpcId"]}


def test_vpc_endpoints_match_the_settings(deployment):
    ids = _stack_resources(deployment, "Foundation", "AWS::EC2::VPCEndpoint")
    endpoints = deployment.session.client("ec2").describe_vpc_endpoints(VpcEndpointIds=ids)["VpcEndpoints"] if ids else []
    services = {e["ServiceName"].rsplit(".", 1)[-1] for e in endpoints}
    assert services == _expected_endpoints(deployment.config)


def test_opensearch_is_reached_only_through_its_own_endpoint(deployment):
    # An EC2 endpoint for com.amazonaws.<region>.aoss is the control plane's: the
    # collection's network policy can't let requests in through it
    if deployment.config.get("vectorStoreBackend") != "opensearch":
        pytest.skip("no OpenSearch Serverless collection")
    ids = _stack_resources(deployment, "Foundation", "AWS::OpenSearchServerless::VpcEndpoint")
    assert len(ids) == 1, ids
    aoss = deployment.session.client("opensearchserverless")
    endpoint = aoss.batch_get_vpc_endpoint(ids=ids)["vpcEndpointDetails"][0]
    assert endpoint["status"] == "ACTIVE" and endpoint["vpcId"] == deployment.config["vpcId"], endpoint
    policy = aoss.get_security_policy(name=f"{deployment.names.prefix}-net-policy", type="network")
    rules = policy["securityPolicyDetail"]["policy"]
    assert [(r["AllowFromPublic"], r["SourceVPCEs"]) for r in rules] == [(False, ids)], rules


def test_no_leftover_lambda_security_group(deployment):
    leftover = [g["GroupId"] for g in _leftover(
        deployment, [{"Name": "group-name", "Values": [deployment.names.lambda_security_group]}])]
    assert leftover == [], (
        f"left behind by an earlier teardown or switch: {leftover}. Run python src/scripts/clean_up_network.py "
        "<env> --delete, which deletes Lambda's detached network interfaces and then the group "
        "(docs/runbooks/teardown-failures.md)")


def test_no_leftover_agentcore_security_group(deployment):
    """Foundation keeps the AgentCore Runtime's group when it's deleted; the teardown script deletes it later."""
    leftover = [g["GroupId"] for g in _leftover(
        deployment, [{"Name": "tag:Name", "Values": [deployment.names.agentcore_security_group]}])]
    ec2 = deployment.session.client("ec2")
    held = [g for g in leftover if ec2.describe_network_interfaces(
        Filters=[{"Name": "group-id", "Values": [g]}])["NetworkInterfaces"]]
    free = sorted(set(leftover) - set(held))
    assert free == [], (
        f"AgentCore Runtime security groups left behind and no longer held: {free}. Run python "
        "src/scripts/clean_up_network.py <env> --delete (docs/runbooks/teardown-failures.md)")
    if held:
        pytest.skip(f"AgentCore Runtime security groups left behind, still held by network interfaces: {held}. "
                    "AgentCore releases them within about 8 hours; then run python src/scripts/clean_up_network.py "
                    "<env> --delete")
