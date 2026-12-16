"""The stores, log groups, topics and state machines use the key kmsEncryptionKey chose.

See docs/guides/encryption-keys.md. Skipped with the default, aws-managed. With
create, also checks the key the Foundation stack created: rotation on, the
platform's tag and its alias.
"""

import pytest
from resource_names import DATA_KEY_TAG


def _resources(deployment, resource_type: str) -> list[str]:
    """The physical ID of each resource of a type in the deployment's stacks."""
    pages = deployment.session.client("cloudformation").get_paginator("list_stack_resources")
    return [r["PhysicalResourceId"]
            for kind in deployment.stacks
            for page in pages.paginate(StackName=deployment.stack(kind))
            for r in page["StackResourceSummaries"] if r["ResourceType"] == resource_type]


@pytest.fixture(scope="module")
def key_arn(deployment) -> str:
    """The ARN of the key the deployment's stores should use."""
    setting = deployment.config.get("kmsEncryptionKey", "aws-managed")
    if setting == "aws-managed":
        pytest.skip("kmsEncryptionKey is aws-managed")
    key_id = deployment.names.data_key_alias if setting == "create" else setting
    return str(deployment.session.client("kms").describe_key(KeyId=key_id)["KeyMetadata"]["Arn"])


def test_the_created_key_rotates_and_carries_the_platforms_tag(deployment, key_arn):
    if deployment.config.get("kmsEncryptionKey") != "create":
        pytest.skip("only a key the platform creates")
    kms = deployment.session.client("kms")
    assert kms.get_key_rotation_status(KeyId=key_arn)["KeyRotationEnabled"]
    tags = {t["TagKey"]: t["TagValue"] for t in kms.list_resource_tags(KeyId=key_arn)["Tags"]}
    assert tags.get(DATA_KEY_TAG) == deployment.names.prefix


def test_the_buckets_use_the_key(deployment, key_arn):
    s3 = deployment.session.client("s3")
    for kind in ("knowledge", "feedback"):
        rule = s3.get_bucket_encryption(Bucket=deployment.names.bucket(kind))[
            "ServerSideEncryptionConfiguration"]["Rules"][0]
        assert rule["ApplyServerSideEncryptionByDefault"] == {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": key_arn}, kind
        assert rule["BucketKeyEnabled"], kind


def test_every_table_uses_the_key(deployment, key_arn):
    dynamodb = deployment.session.client("dynamodb")
    tables = _resources(deployment, "AWS::DynamoDB::Table")
    assert tables
    wrong = {}
    for name in tables:
        sse = dynamodb.describe_table(TableName=name)["Table"].get("SSEDescription", {})
        if sse.get("KMSMasterKeyArn") != key_arn:
            wrong[name] = sse
    assert not wrong, f"should be encrypted with {key_arn}: {wrong}"


def test_every_queue_uses_the_key(deployment, key_arn):
    sqs = deployment.session.client("sqs")
    queues = _resources(deployment, "AWS::SQS::Queue")
    assert queues
    wrong = {}
    for url in queues:
        key = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["KmsMasterKeyId"])["Attributes"].get("KmsMasterKeyId")
        if key != key_arn:
            wrong[url] = key
    assert not wrong, f"should be encrypted with {key_arn}: {wrong}"


def test_the_vector_bucket_uses_the_key(deployment, key_arn):
    s3vectors = deployment.session.client("s3vectors")
    try:
        bucket = s3vectors.get_vector_bucket(vectorBucketName=deployment.names.vector_bucket)["vectorBucket"]
    except s3vectors.exceptions.NotFoundException:
        pytest.skip("no S3 Vectors bucket: vectorStoreBackend is opensearch, with no Knowledge Base the stack creates")
    assert bucket.get("encryptionConfiguration") == {"sseType": "aws:kms", "kmsKeyArn": key_arn}


def test_agentcore_memory_uses_the_key_from_its_own_account(deployment, key_arn):
    memory = deployment.session.client("bedrock-agentcore-control").get_memory(
        memoryId=deployment.outputs["AgentCoreMemoryId"])["memory"]
    account = deployment.session.client("sts").get_caller_identity()["Account"]
    # Memory only accepts a key in its own account, and otherwise keeps the AWS-managed key
    expected = key_arn if key_arn.split(":")[4] == account else None
    assert memory.get("encryptionKeyArn") == expected


def test_every_log_group_uses_the_key(deployment, key_arn):
    # The stacks' own log groups, and the ones API Gateway and AgentCore create, named by their retention settings
    names = _resources(deployment, "AWS::Logs::LogGroup") + _resources(deployment, "Custom::LogRetention")
    assert names
    logs = deployment.session.client("logs")
    wrong = {}
    for name in names:
        groups = [g for g in logs.describe_log_groups(logGroupNamePrefix=name)["logGroups"] if g["logGroupName"] == name]
        # A log group a service creates may not exist yet, until it first writes
        if groups and groups[0].get("kmsKeyId") != key_arn:
            wrong[name] = groups[0].get("kmsKeyId")
    assert not wrong, f"should be encrypted with {key_arn}: {wrong}"


def test_every_topic_uses_the_key(deployment, key_arn):
    sns = deployment.session.client("sns")
    topics = _resources(deployment, "AWS::SNS::Topic")
    assert topics
    wrong = {}
    for arn in topics:
        key = sns.get_topic_attributes(TopicArn=arn)["Attributes"].get("KmsMasterKeyId")
        if key != key_arn:
            wrong[arn] = key
    assert not wrong, f"should be encrypted with {key_arn}: {wrong}"


def test_every_state_machine_uses_the_key(deployment, key_arn):
    sfn = deployment.session.client("stepfunctions")
    machines = _resources(deployment, "AWS::StepFunctions::StateMachine")
    assert machines
    wrong = {}
    for arn in machines:
        encryption = sfn.describe_state_machine(stateMachineArn=arn).get("encryptionConfiguration", {})
        if encryption.get("kmsKeyId") != key_arn:
            wrong[arn] = encryption
    assert not wrong, f"should be encrypted with {key_arn}: {wrong}"
