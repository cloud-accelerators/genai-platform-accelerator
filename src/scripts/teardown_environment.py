#!/usr/bin/env python3
"""Environment teardown — deletes a deployed accelerator completely, so it can be redeployed from scratch.

``cdk destroy`` isn't enough on its own. Several resources are kept when their
stack is deleted (the S3 buckets, DynamoDB tables and Cognito user pool),
and they have fixed names, so a later deploy fails with "already
exists". The S3 Vectors bucket can't be deleted while it holds indexes, and
some log groups are created by AWS services rather than the stacks.

This script, in order:
  1. stops running Step Functions executions, such as answers waiting for human
     review, because a state machine with running executions is slow to delete
  2. deletes the stacks, newest first (UseCases → Foundation), waiting for each;
     the S3 Vectors indexes ingestion created are deleted just before
     Foundation (the stack deletes its own Knowledge Base and index). A stack
     that fails only because Lambda refused to remove two of a function's API
     Gateway permissions at once (409) is deleted again, up to three times
  3. empties and deletes the kept S3 buckets (every object version)
  4. deletes the kept DynamoDB tables, and the Strands image repository that
     deployments from before CDK built the image left behind
  5. deletes the Cognito user pool, only if the stack created it
  6. deletes leftover accelerator log groups, including the ones a stack's
     custom-resource Lambdas recreate after the stack deleted them
  7. deletes the security groups a stack deletion left behind, once nothing holds them
     (clean_up_network.py does only this, for example after a switch to "public")
  8. with kmsEncryptionKey "create", schedules the deletion of the KMS key the
     Foundation stack created and kept, once nothing it encrypts is left, and
     deletes its alias. KMS waits 30 days before deleting it, and the script
     prints how to cancel. A key given by ARN is never touched

With serviceNetwork "vpc", a security group can't be deleted while AWS still
holds network interfaces in it. The script deletes detached Lambda interfaces
in the Lambdas' group itself. The AgentCore Runtime has its own group, which
the Foundation stack keeps when it's deleted, because AgentCore can hold its
interfaces for up to 8 hours after the runtime is deleted. If they're still
there, the script leaves the group behind and prints the command that deletes
it. The group's name is generated, so it doesn't block a new deploy.
See docs/runbooks/teardown-failures.md.

It doesn't touch the VPC, CDK bootstrap, Bedrock model access, the API
Gateway CloudWatch Logs role or a KMS key given by ARN in kmsEncryptionKey;
those belong to the account or Landing Zone.

Resource names come from the config's appName, not the environment (for example
``genai-accelerator-metrics``), so this removes every deployment with that appName
from the account and Region; the environment name only picks the stacks.

Usage:
  python src/scripts/teardown_environment.py dev            # dry run: lists what would go
  python src/scripts/teardown_environment.py dev --delete   # deletes, after you confirm
"""

import argparse
import io
import sys
import time
from typing import Any

import boto3
from accelerator_config import ConfigError, load_config
from botocore.exceptions import ClientError, WaiterError
from resource_names import DATA_KEY_TAG, KEPT_BUCKET_KINDS, KEPT_TABLE_KINDS, ResourceNames

STACKS = ["UseCases", "Observability", "Orchestration", "Knowledge", "ExampleFrontends", "Security", "ExampleTools",
          "Foundation"]

# How much of the stack name CloudFormation keeps in a Lambda function name it generates
GENERATED_NAME_STACK_CHARS = 25

# CloudFormation removes a function's API Gateway permissions all at once, and
# Lambda takes one change to a function's policy at a time, refusing the others
# with a 409 that CloudFormation doesn't retry. Deleting the stack again gets past it.
PERMISSION_CONFLICT = "concurrent update operation"
PERMISSION_CONFLICT_RETRIES = 3
PERMISSION_CONFLICT_PAUSE_SECONDS = 30

# How long KMS waits before deleting the data key, the longest it allows, so a
# key scheduled by mistake can be recovered
KEY_DELETION_WAIT_DAYS = 30


class Teardown:
    """Finds and deletes one environment's resources in a single account and Region."""

    def __init__(self, env: str, region: str, account: str, config: dict, dry_run: bool):
        self.env, self.region, self.account, self.dry_run = env, region, account, dry_run
        self.config = config
        self.names = ResourceNames(config, account, region)
        session = boto3.Session(region_name=region)
        self.cfn = session.client("cloudformation")
        self.s3 = session.resource("s3")
        self.s3vectors = session.client("s3vectors")
        self.ecr = session.client("ecr")
        self.dynamodb = session.client("dynamodb")
        self.cognito = session.client("cognito-idp")
        self.logs = session.client("logs")
        self.apigw = session.client("apigateway")
        self.bedrock_agent = session.client("bedrock-agent")
        self.ec2 = session.client("ec2")
        self.sfn = session.client("stepfunctions")
        self.kms = session.client("kms")
        self.left_behind: list[str] = []   # what this run couldn't delete, and why

    # ── Discovery ────────────────────────────────────────────────────────────

    def stack_name(self, short: str) -> str:
        """Full stack name, e.g. GenaiAcceleratorFoundation-dev."""
        return self.names.stack(short, self.env)

    def stack_exists(self, name: str) -> bool:
        """True if the stack exists and isn't already deleted."""
        try:
            status = self.cfn.describe_stacks(StackName=name)["Stacks"][0]["StackStatus"]
        except ClientError:
            return False
        return status != "DELETE_COMPLETE"

    def stack_output(self, short: str, key: str) -> str | None:
        """Value of one stack output, or None."""
        try:
            outputs = self.cfn.describe_stacks(StackName=self.stack_name(short))["Stacks"][0].get("Outputs", [])
        except ClientError:
            return None
        return next((o["OutputValue"] for o in outputs if o["OutputKey"] == key), None)

    def data_key_to_delete(self) -> str | None:
        """The ID of the KMS key the Foundation stack created and kept, or None.

        Only with kmsEncryptionKey "create", and only a key that carries the
        platform's tag for this appName: a key given by ARN, or any other key
        that has the alias, is never deleted. None once it's scheduled for deletion.
        """
        if self.config.get("kmsEncryptionKey") != "create":
            return None
        try:
            key = self.kms.describe_key(KeyId=self.names.data_key_alias)["KeyMetadata"]
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NotFoundException":
                return None
            raise
        if key["KeyState"] == "PendingDeletion":
            return None
        tags = self.kms.list_resource_tags(KeyId=key["KeyId"]).get("Tags", [])
        if not any(t["TagKey"] == DATA_KEY_TAG and t["TagValue"] == self.names.prefix for t in tags):
            self.left_behind.append(f"KMS key {key['KeyId']} ({self.names.data_key_alias}), which has the "
                                    "alias but not the platform's tag, so it wasn't created by this deployment")
            return None
        return str(key["KeyId"])

    def data_key_summary(self, key_id: str | None) -> str:
        """What happens to the deployment's KMS key, for the list of what exists."""
        setting = self.config.get("kmsEncryptionKey", "aws-managed")
        if setting == "aws-managed":
            return "none (kmsEncryptionKey is aws-managed)"
        if setting != "create":
            return "kept (kmsEncryptionKey is an existing key, which the deployment doesn't own)"
        if not key_id:
            return "none"
        return f"{key_id} ({self.names.data_key_alias}), scheduled for deletion last, after a {KEY_DELETION_WAIT_DAYS}-day wait"

    def delete_data_key(self, key_id: str) -> None:
        """Delete the data key's alias and schedule the key's deletion, saying how to cancel it."""
        self.kms.delete_alias(AliasName=self.names.data_key_alias)
        deletion = self.kms.schedule_key_deletion(KeyId=key_id, PendingWindowInDays=KEY_DELETION_WAIT_DAYS)
        print(f"  scheduled KMS key {key_id} for deletion on {deletion['DeletionDate']:%d %b %Y} and deleted its alias")
        print("  To keep the key, before then run:")
        print(f"    aws kms cancel-key-deletion --key-id {key_id} --region {self.region}")
        print(f"    aws kms enable-key --key-id {key_id} --region {self.region}")

    def user_pool_to_delete(self) -> str | None:
        """The stack-created user pool's ID; None if config uses an existing pool."""
        if self.config.get("cognitoUserPoolId"):
            return None
        pool_id = self.stack_output("Security", "UserPoolId")
        if not pool_id:
            pools = self.cognito.list_user_pools(MaxResults=60)["UserPools"]
            matches = [p["Id"] for p in pools if p["Name"] == self.names.user_pool]
            pool_id = matches[0] if len(matches) == 1 else None
        return pool_id

    def rest_api_ids(self) -> list[str]:
        """IDs of the deployment's REST APIs, for their execution log groups."""
        apis = self.apigw.get_rest_apis(limit=500)["items"]
        return [a["id"] for a in apis if a["name"] == self.names.rest_api]

    def vector_bucket(self) -> str:
        """The S3 Vectors bucket name the Foundation stack uses."""
        return self.names.vector_bucket

    def vector_indexes(self) -> list[str]:
        """Names of the indexes ingestion created in the S3 Vectors bucket, or [] if it doesn't exist.

        Leaves out the Knowledge Base's index: CloudFormation deletes it with the stack.
        """
        names: list[str] = []
        token = None
        while True:
            kwargs: dict[str, Any] = {"vectorBucketName": self.vector_bucket()}
            if token:
                kwargs["nextToken"] = token
            try:
                page = self.s3vectors.list_indexes(**kwargs)
            except ClientError:
                return names
            names += [i["indexName"] for i in page.get("indexes", [])
                      if i["indexName"] != self.names.knowledge_base_index]
            token = page.get("nextToken")
            if not token:
                return names

    def knowledge_base(self) -> str | None:
        """ID of the Knowledge Base the Foundation stack created, or None."""
        try:
            summaries = self.bedrock_agent.list_knowledge_bases(maxResults=100)["knowledgeBaseSummaries"]
        except ClientError:
            return None
        return next((kb["knowledgeBaseId"] for kb in summaries if kb["name"] == self.names.knowledge_base), None)

    def existing_buckets(self) -> list[str]:
        """The kept S3 buckets that exist."""
        names = [self.names.bucket(k) for k in KEPT_BUCKET_KINDS]
        found = []
        for name in names:
            try:
                self.s3.meta.client.head_bucket(Bucket=name)
                found.append(name)
            except ClientError:
                pass
        return found

    def existing_tables(self) -> list[str]:
        """The kept DynamoDB tables that exist."""
        found = []
        for name in (self.names.table(k) for k in KEPT_TABLE_KINDS):
            try:
                self.dynamodb.describe_table(TableName=name)
                found.append(name)
            except ClientError:
                pass
        return found

    def ecr_exists(self) -> bool:
        """True if the old Strands image repository, which older deployments left behind, exists."""
        try:
            self.ecr.describe_repositories(repositoryNames=[self.names.ecr_repository])
            return True
        except ClientError:
            return False

    def running_executions(self) -> list[str]:
        """ARNs of running executions of the deployment's state machines."""
        machines = [m["stateMachineArn"]
                    for page in self.sfn.get_paginator("list_state_machines").paginate()
                    for m in page["stateMachines"] if m["name"] in self.names.state_machines]
        arns = []
        for machine in machines:
            for page in self.sfn.get_paginator("list_executions").paginate(
                    stateMachineArn=machine, statusFilter="RUNNING"):
                arns += [e["executionArn"] for e in page["executions"]]
        return arns

    def lambda_security_groups(self) -> list[str]:
        """IDs of security groups with the Lambdas' security group name, in any VPC."""
        groups = self.ec2.describe_security_groups(
            Filters=[{"Name": "group-name", "Values": [self.names.lambda_security_group]}])["SecurityGroups"]
        return [g["GroupId"] for g in groups]

    def agentcore_security_groups(self) -> list[str]:
        """IDs of security groups tagged as the AgentCore Runtime's, in any VPC."""
        groups = self.ec2.describe_security_groups(
            Filters=[{"Name": "tag:Name", "Values": [self.names.agentcore_security_group]}])["SecurityGroups"]
        return [g["GroupId"] for g in groups]

    def managed_security_groups(self) -> set[str]:
        """The security groups the Foundation stack still manages: none once it's gone, or on "public".

        A group Foundation stopped managing, such as the Lambdas' after a switch to
        "public", isn't in its resources any more, even when CloudFormation's
        clean-up failed to delete it.
        """
        name = self.stack_name("Foundation")
        if not self.stack_exists(name):
            return set()
        managed, token = set(), None
        while True:
            page = self.cfn.list_stack_resources(StackName=name, **({"NextToken": token} if token else {}))
            managed |= {r["PhysicalResourceId"] for r in page.get("StackResourceSummaries", [])
                        if r.get("ResourceType") == "AWS::EC2::SecurityGroup"}
            token = page.get("NextToken")
            if not token:
                return managed

    def interfaces_in(self, group_id: str) -> list[Any]:
        """The network interfaces that use a security group."""
        return self.ec2.describe_network_interfaces(
            Filters=[{"Name": "group-id", "Values": [group_id]}])["NetworkInterfaces"]

    def log_groups(self, api_ids: list[str]) -> list[str]:
        """Accelerator log groups, including API Gateway execution logs for the APIs.

        Also covers the Lambdas CDK adds itself (bucket notifications, custom
        resources): their log groups are named after the stack and outlive it.
        CloudFormation keeps only the first 25 characters of the stack name in
        those function names (``GenAiAcceleratorFoundatio-BucketNotificationsHandl-…``),
        so environments whose stack names differ only after that share a prefix,
        as every name that comes from ``appName`` does.

        And the log groups the stacks give those Lambdas, named after the whole
        stack (``GenAiAcceleratorFoundation-dev-CdkHelperLogGroup…``). The stack
        deletes them, but a custom resource's Lambda answers CloudFormation before
        its last logs arrive, and Lambda then creates the group again, with no
        retention, after the stack has gone. The script looks for log groups
        once every stack is deleted, so it finds them.
        """
        prefixes = (
            self.names.log_group_prefixes
            + sorted({f"/aws/lambda/{self.stack_name(s)[:GENERATED_NAME_STACK_CHARS]}-" for s in STACKS})
            + [f"{self.stack_name(s)}-" for s in STACKS]
            + [f"API-Gateway-Execution-Logs_{i}/" for i in api_ids]
        )
        names: dict[str, None] = {}   # ordered, and a group two prefixes match is listed once
        paginator = self.logs.get_paginator("describe_log_groups")
        for prefix in prefixes:
            for page in paginator.paginate(logGroupNamePrefix=prefix):
                names.update(dict.fromkeys(g["logGroupName"] for g in page["logGroups"]))
        return list(names)

    # ── Deletion ─────────────────────────────────────────────────────────────

    def stop_executions(self, arns: list[str]) -> None:
        """Stop running executions, so their state machines delete promptly."""
        for arn in arns:
            try:
                self.sfn.stop_execution(executionArn=arn, cause="Deployment teardown")
                print(f"  stopped execution {arn.rsplit(':', 1)[-1]}")
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ExecutionDoesNotExist":
                    raise

    def delete_detached_lambda_interfaces(self, group_id: str) -> None:
        """Delete the Lambda network interfaces in a group that Lambda has detached but not yet deleted."""
        for eni in self.interfaces_in(group_id):
            if eni["Status"] == "available" and eni.get("Description", "").startswith("AWS Lambda VPC ENI-"):
                try:
                    self.ec2.delete_network_interface(NetworkInterfaceId=eni["NetworkInterfaceId"])
                    print(f"  deleted detached Lambda network interface {eni['NetworkInterfaceId']}")
                except ClientError as exc:   # Lambda deleted it first
                    if exc.response["Error"]["Code"] != "InvalidNetworkInterfaceID.NotFound":
                        raise

    def holders(self, group_id: str) -> str:
        """Who still holds network interfaces in a group, such as "2 AgentCore Runtime"."""
        kinds: dict[str, int] = {}
        for eni in self.interfaces_in(group_id):
            if eni.get("InterfaceType") == "agentic_ai":
                kind = "AgentCore Runtime"
            elif eni.get("Description", "").startswith("AWS Lambda VPC ENI-"):
                kind = f"Lambda ({eni['Status']})"
            else:
                kind = eni.get("InterfaceType") or "other"
            kinds[kind] = kinds.get(kind, 0) + 1
        return ", ".join(f"{n} {kind}" for kind, n in kinds.items())

    def failed_resources(self, name: str) -> list[Any]:
        """The resources whose latest event in the stack's latest deletion is DELETE_FAILED.

        Reads the events newest first, page by page, back to the stack's latest
        DELETE_IN_PROGRESS. One page isn't enough: CloudFormation goes on deleting
        other resources after one fails, and can write hundreds of events before
        it marks the stack DELETE_FAILED.
        """
        latest: dict[str, Any] = {}
        request = {"StackName": name}
        while True:
            page = self.cfn.describe_stack_events(**request)
            for event in page["StackEvents"]:   # newest first, so the first event per resource is its state
                if event["LogicalResourceId"] == name:
                    if event["ResourceStatus"] == "DELETE_IN_PROGRESS":   # where this deletion started
                        return [e for e in latest.values() if e["ResourceStatus"] == "DELETE_FAILED"]
                    continue
                latest.setdefault(event["LogicalResourceId"], event)
            if "NextToken" not in page:
                return [e for e in latest.values() if e["ResourceStatus"] == "DELETE_FAILED"]
            request["NextToken"] = page["NextToken"]

    def wait_for_delete(self, name: str) -> list[dict]:
        """Wait for a stack deletion; return the resources that failed to delete, or [] if it's gone."""
        try:
            self.cfn.get_waiter("stack_delete_complete").wait(
                StackName=name, WaiterConfig={"Delay": 30, "MaxAttempts": 180})
            return []
        except WaiterError:
            status = self.cfn.describe_stacks(StackName=name)["Stacks"][0]["StackStatus"]
            if status != "DELETE_FAILED":
                return [{"LogicalResourceId": name, "ResourceStatusReason": f"still {status} after 90 minutes"}]
            # A stack that failed to delete is never taken as deleted, even if no failed resource is found
            return self.failed_resources(name) or [{
                "LogicalResourceId": name,
                "ResourceStatusReason": self.cfn.describe_stacks(StackName=name)["Stacks"][0].get(
                    "StackStatusReason", "DELETE_FAILED")}]

    @staticmethod
    def only_security_group_failed(short: str, failed: list[dict]) -> bool:
        """True if Foundation failed to delete only because of its Lambda security group."""
        return (short == "Foundation" and bool(failed)
                and all(e["LogicalResourceId"].startswith("LambdaSecurityGroup") for e in failed))

    @staticmethod
    def only_permission_conflicts(failed: list[dict]) -> bool:
        """True if every failed resource is a Lambda permission Lambda refused to remove with a 409."""
        return bool(failed) and all(
            e.get("ResourceType") == "AWS::Lambda::Permission"
            and PERMISSION_CONFLICT in e.get("ResourceStatusReason", "") for e in failed)

    def retry_permission_conflicts(self, name: str, failed: list[dict]) -> list[dict]:
        """Delete a stack again while it fails only on Lambda permission 409s; return what still failed."""
        for attempt in range(1, PERMISSION_CONFLICT_RETRIES + 1):
            if not self.only_permission_conflicts(failed):
                break
            print(f"  Lambda refused to remove {len(failed)} permission(s) while removing others (409); "
                  f"deleting {name} again ({attempt} of {PERMISSION_CONFLICT_RETRIES})...")
            time.sleep(PERMISSION_CONFLICT_PAUSE_SECONDS)
            self.cfn.delete_stack(StackName=name)
            failed = self.wait_for_delete(name)
        return failed

    def delete_stack(self, short: str) -> None:
        """Delete one stack and wait; stop with the failure reason if it fails.

        A stack that fails only on Lambda permission 409s is deleted again, up
        to three times (see PERMISSION_CONFLICT). The other failure it handles
        is Foundation's Lambda security group, still
        held by network interfaces: it deletes detached Lambda ones and retries,
        and if AgentCore Runtime still holds some, it finishes deleting the
        stack without the group, which a later run deletes. If an earlier
        attempt already failed that way, it goes straight to that step.
        """
        name = self.stack_name(short)
        if not self.stack_exists(name):
            return
        status = self.cfn.describe_stacks(StackName=name)["Stacks"][0]["StackStatus"]
        failed = self.failed_resources(name) if status == "DELETE_FAILED" else []
        if self.only_security_group_failed(short, failed):
            print(f"Stack {name} already failed to delete on its Lambda security group...")
        else:
            print(f"Deleting stack {name} (with serviceNetwork vpc, this waits for AWS to release network interfaces)...")
            self.cfn.delete_stack(StackName=name)
            failed = self.retry_permission_conflicts(name, self.wait_for_delete(name))
        held_group = self.only_security_group_failed(short, failed)
        if held_group:
            for group_id in self.lambda_security_groups():
                self.delete_detached_lambda_interfaces(group_id)
            if not any(self.interfaces_in(g) for g in self.lambda_security_groups()):
                print(f"  retrying {name} now the security group's network interfaces are gone...")
                self.cfn.delete_stack(StackName=name)
                failed = self.wait_for_delete(name)
            else:
                retained = [e["LogicalResourceId"] for e in failed]
                print(f"  the Lambda security group is still held; deleting {name} without it...")
                self.cfn.delete_stack(StackName=name, RetainResources=retained)
                failed = self.wait_for_delete(name)
        if failed:
            reason = failed[0].get("ResourceStatusReason", "unknown")
            sys.exit(f"Stack {name} didn't delete: {failed[0]['LogicalResourceId']}: {reason}\n"
                     "See docs/runbooks/teardown-failures.md, then run this script again; it skips what's already gone.")
        print(f"  deleted {name}")

    def delete_leftover_security_groups(self) -> None:
        """Delete the security groups a stack deletion or a switch to "public" left behind, once nothing holds them.

        Groups the Foundation stack still manages are never touched.
        """
        managed = self.managed_security_groups()
        for group_id in [g for g in self.lambda_security_groups() if g not in managed]:
            self.delete_detached_lambda_interfaces(group_id)
            holders = self.holders(group_id)
            if holders:
                self.left_behind.append(
                    f"security group {group_id} ({self.names.lambda_security_group}), still held by {holders} "
                    "network interfaces. AWS deletes detached ones in its own time, and releases AgentCore Runtime's "
                    "within about 8 hours of the runtime being deleted; then delete the group with python "
                    f"src/scripts/clean_up_network.py {self.env} --delete. Until then, a deploy with "
                    'serviceNetwork "vpc" fails because the name is taken; "public" is unaffected')
                continue
            self.ec2.delete_security_group(GroupId=group_id)
            print(f"  deleted security group {group_id}")
        for group_id in [g for g in self.agentcore_security_groups() if g not in managed]:
            holders = self.holders(group_id)
            if holders:
                self.left_behind.append(
                    f"AgentCore Runtime security group {group_id}, still held by {holders} network interfaces. "
                    "AWS releases them within about 8 hours of the runtime being deleted. Its name is generated, "
                    "so it doesn't block a new deploy. Delete it then with: aws ec2 delete-security-group "
                    f"--region {self.region} --group-id {group_id}, or python src/scripts/clean_up_network.py "
                    f"{self.env} --delete (running the teardown again would also delete any deployment made since)")
                continue
            self.ec2.delete_security_group(GroupId=group_id)
            print(f"  deleted AgentCore Runtime security group {group_id}")

    def clean_up_network(self) -> None:
        """List, then delete unless a dry run, only the security groups left behind (clean_up_network.py)."""
        foundation = self.stack_name("Foundation")
        if self.stack_exists(foundation):
            status = self.cfn.describe_stacks(StackName=foundation)["Stacks"][0]["StackStatus"]
            if status.endswith("_IN_PROGRESS"):
                sys.exit(f"{foundation} is {status}: wait for it to finish, then run this again.")
        managed = self.managed_security_groups()
        groups = [g for g in self.lambda_security_groups() if g not in managed]
        agentcore_groups = [g for g in self.agentcore_security_groups() if g not in managed]
        print(f"\nAccount {self.account}, Region {self.region}, environment '{self.env}':")
        if not groups and not agentcore_groups:
            print("  no security groups left behind")
            return
        for group_id in groups:
            held = self.holders(group_id)
            print(f"  Lambdas' security group: {group_id}" + (f", held by {held} network interfaces" if held else ""))
        for group_id in agentcore_groups:
            held = self.holders(group_id)
            print(f"  AgentCore Runtime security group: {group_id}"
                  + (f", held by {held} network interfaces" if held else ""))
        if self.dry_run:
            print("\nDry run: nothing deleted. Run again with --delete to delete detached Lambda network "
                  "interfaces, then each group nothing holds.")
            return
        self.delete_leftover_security_groups()
        for item in self.left_behind:
            print(f"\nLeft behind: {item}. See docs/runbooks/teardown-failures.md.")

    def delete_vector_indexes(self) -> None:
        """Delete every index in the S3 Vectors bucket so the stack can delete the bucket."""
        for index in self.vector_indexes():
            self.s3vectors.delete_index(vectorBucketName=self.vector_bucket(), indexName=index)
            print(f"  deleted vector index {index}")

    def delete_bucket(self, name: str) -> None:
        """Delete every object version and delete marker, then the bucket."""
        bucket = self.s3.Bucket(name)
        bucket.object_versions.delete()
        bucket.delete()
        print(f"  deleted bucket {name}")

    def delete_table(self, name: str) -> None:
        """Delete a DynamoDB table and wait until it's gone."""
        self.dynamodb.delete_table(TableName=name)
        self.dynamodb.get_waiter("table_not_exists").wait(TableName=name)
        print(f"  deleted table {name}")

    # ── Run ──────────────────────────────────────────────────────────────────

    def run(self) -> None:
        """List what exists, then delete it unless this is a dry run."""
        stacks = [self.stack_name(s) for s in STACKS if self.stack_exists(self.stack_name(s))]
        pool_id = self.user_pool_to_delete()
        api_ids = self.rest_api_ids()
        indexes = self.vector_indexes()
        knowledge_base = self.knowledge_base()
        buckets = self.existing_buckets()
        tables = self.existing_tables()
        ecr = self.ecr_exists()
        log_groups = self.log_groups(api_ids)
        executions = self.running_executions()
        groups = self.lambda_security_groups()
        agentcore_groups = self.agentcore_security_groups()
        data_key = self.data_key_to_delete()

        print(f"\nAccount {self.account}, Region {self.region}, environment '{self.env}':")
        print(f"  running executions: {len(executions)} (stopped first, including answers waiting for review)")
        print(f"  stacks:            {', '.join(stacks) or 'none'}")
        if groups and self.stack_name("Foundation") not in stacks:
            for group_id in groups:
                print(f"  left-behind security group: {group_id}"
                      + (f", still held by {h} network interfaces" if (h := self.holders(group_id)) else ""))
        for group_id in agentcore_groups:
            held = self.holders(group_id)
            print(f"  AgentCore Runtime security group: {group_id}, deleted at the end once nothing holds it"
                  + (f" (now held by {held} network interfaces)" if held else ""))
        print(f"  vector indexes:    {', '.join(indexes) or 'none'}")
        if knowledge_base:
            print(f"  Knowledge Base:    {knowledge_base}, with its index; deleted with the Foundation stack")
        print(f"  S3 buckets:        {', '.join(buckets) or 'none'}")
        print(f"  DynamoDB tables:   {len(tables)}")
        print(f"  ECR repository:    {self.names.ecr_repository if ecr else 'none'}")
        if self.config.get("cognitoUserPoolId"):
            print("  Cognito user pool: kept (config uses an existing pool)")
        else:
            print(f"  Cognito user pool: {pool_id or 'none'}")
        print(f"  log groups now:    {len(log_groups)} (more may be left once the stacks are gone)")
        print(f"  KMS key:           {self.data_key_summary(data_key)}")

        if self.dry_run:
            print("\nDry run: nothing deleted. Run again with --delete to delete all of the above.")
            return

        answer = input(f"\nThis permanently deletes the accelerator and its data. Type the account ID ({self.account}) to continue: ")
        if answer.strip() != self.account:
            sys.exit("Account ID didn't match; nothing deleted.")

        self.stop_executions(executions)
        for short in STACKS:
            if short == "Foundation":
                self.delete_vector_indexes()
            self.delete_stack(short)

        for name in self.existing_buckets():
            self.delete_bucket(name)
        for name in self.existing_tables():
            self.delete_table(name)
        if self.ecr_exists():
            self.ecr.delete_repository(repositoryName=self.names.ecr_repository, force=True)
            print(f"  deleted ECR repository {self.names.ecr_repository}")
        if pool_id:
            try:
                self.cognito.delete_user_pool(UserPoolId=pool_id)
                print(f"  deleted user pool {pool_id}")
            except ClientError as exc:
                print(f"  couldn't delete user pool {pool_id}: {exc}")
        for name in self.log_groups(api_ids):
            self.logs.delete_log_group(logGroupName=name)
            print(f"  deleted log group {name}")
        self.delete_leftover_security_groups()
        if data_key:
            self.delete_data_key(data_key)

        kept = ["the VPC", "CDK bootstrap", "Bedrock model access", "the API Gateway CloudWatch Logs role"]
        if self.config.get("kmsEncryptionKey") not in (None, "aws-managed", "create"):
            kept.append("your KMS key")
        print(f"\nDone. Kept on purpose: {', '.join(kept[:-1])} and {kept[-1]}. "
              "Redeploy with the steps in docs/getting-started.md.")
        for item in self.left_behind:
            print(f"\nLeft behind: {item}. See docs/runbooks/teardown-failures.md.")


def main() -> None:
    """Parse arguments, resolve the account and Region, and run the teardown."""
    # Show each line as it's printed, also when the output is piped to tee
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description="Delete a deployed accelerator completely.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    parser.add_argument("--delete", action="store_true", help="actually delete (default is a dry run)")
    args = parser.parse_args()

    try:
        config = load_config(args.env)
    except ConfigError as exc:
        sys.exit(str(exc))
    region = config["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]

    Teardown(args.env, region, account, config, dry_run=not args.delete).run()


if __name__ == "__main__":
    main()
