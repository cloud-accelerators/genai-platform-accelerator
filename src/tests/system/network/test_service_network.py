"""Network: the deployment is built the way its serviceNetwork setting says (docs/configuration.md#service-network)."""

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


def _expected_endpoints(config: dict) -> set[str]:
    """The VPC endpoints Foundation creates for these settings."""
    if config.get("serviceNetwork", "vpc") == "public":
        return set()
    services = {"s3", "dynamodb", "bedrock-runtime", "textract"}
    if config.get("enablePreValidation", True) or config.get("enablePiiScrubbing", False):
        services.add("comprehend")
    if config.get("networkMode", "regional-waf") != "regional-waf":
        services.add("execute-api")
    if config.get("vectorStoreBackend") == "opensearch":
        services.add("aoss")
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


def test_no_leftover_lambda_security_group(deployment):
    groups = deployment.session.client("ec2").describe_security_groups(
        Filters=[{"Name": "group-name", "Values": [deployment.names.lambda_security_group]}])["SecurityGroups"]
    owned = set(_stack_resources(deployment, "Foundation", "AWS::EC2::SecurityGroup"))
    leftover = [g["GroupId"] for g in groups if g["GroupId"] not in owned]
    assert leftover == [], (
        f"left behind by an earlier teardown or switch: {leftover}. Once nothing holds it, run the teardown "
        "script again or delete it (docs/runbooks/teardown-failures.md)")
