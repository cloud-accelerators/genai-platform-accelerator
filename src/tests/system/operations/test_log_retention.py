"""Every log group the deployment writes to keeps its logs for logRetentionDays (docs/configuration.md).

Checks the log groups the stacks' Lambdas write to, rather than every group with
the deployment's name, so groups left behind by an earlier deployment don't count.
"""


def _resources(deployment, resource_type: str) -> list[tuple[str, str]]:
    """The (logical ID, name) of each resource of a type in the deployment's stacks."""
    pages = deployment.session.client("cloudformation").get_paginator("list_stack_resources")
    return [(r["LogicalResourceId"], r["PhysicalResourceId"])
            for kind in deployment.stacks
            for page in pages.paginate(StackName=deployment.stack(kind))
            for r in page["StackResourceSummaries"] if r["ResourceType"] == resource_type]


def test_every_log_group_has_the_retention_period(deployment):
    functions = deployment.session.client("lambda")
    expected = {name for _, name in _resources(deployment, "AWS::Logs::LogGroup")}
    for logical_id, name in _resources(deployment, "AWS::Lambda::Function"):
        # CDK's log retention Lambda keeps its own logs for a day
        if not logical_id.startswith("LogRetention"):
            expected.add(functions.get_function_configuration(FunctionName=name)["LoggingConfig"]["LogGroup"])
    # API Gateway makes this one itself
    apis = deployment.session.client("apigateway").get_rest_apis(limit=500)["items"]
    expected |= {f"API-Gateway-Execution-Logs_{api['id']}/v1" for api in apis
                 if api["name"] == deployment.names.rest_api}

    pages = deployment.session.client("logs").get_paginator("describe_log_groups").paginate()
    kept = {g["logGroupName"]: g.get("retentionInDays") for page in pages for g in page["logGroups"]}
    days = deployment.config.get("logRetentionDays", 90)
    wrong = {name: kept.get(name, "no such log group") for name in expected if kept.get(name) != days}
    assert not wrong, f"should keep logs for {days} days (None means forever): {wrong}"


def test_old_versions_of_files_are_deleted_after_90_days(deployment):
    s3 = deployment.session.client("s3")
    for kind in ("knowledge", "feedback"):
        rules = s3.get_bucket_lifecycle_configuration(Bucket=deployment.names.bucket(kind))["Rules"]
        assert any(r["Status"] == "Enabled" and r.get("NoncurrentVersionExpiration", {}).get("NoncurrentDays") == 90
                   and r.get("Expiration", {}).get("ExpiredObjectDeleteMarker") for r in rules), (kind, rules)
