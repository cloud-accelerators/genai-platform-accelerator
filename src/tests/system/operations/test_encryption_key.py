"""The buckets, tables and queues are encrypted with the key kmsEncryptionKey chose (docs/guides/encryption-keys.md).

Skipped with the default, aws-managed. With create, also checks the key the
Foundation stack created: rotation on, the platform's tag and its alias.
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
