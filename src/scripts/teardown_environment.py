#!/usr/bin/env python3
"""Environment teardown — deletes a deployed accelerator completely, so it can be redeployed from scratch.

``cdk destroy`` isn't enough on its own. Several resources are kept when their
stack is deleted (the S3 buckets, DynamoDB tables, ECR repository and Cognito
user pool), and they have fixed names, so a later deploy fails with "already
exists". The S3 Vectors bucket can't be deleted while it holds indexes, and
some log groups are created by AWS services rather than the stacks.

This script, in order:
  1. deletes the stacks, newest first (UseCases → Foundation), waiting for each;
     the S3 Vectors indexes ingestion created are deleted just before
     Foundation (the stack deletes its own Knowledge Base and index)
  2. empties and deletes the kept S3 buckets (every object version)
  3. deletes the kept DynamoDB tables and the ECR repository
  4. deletes the Cognito user pool, only if the stack created it
  5. deletes leftover accelerator log groups

It doesn't touch the VPC, CDK bootstrap, Bedrock model access or the API
Gateway CloudWatch Logs role; those belong to the account or Landing Zone.

Resource names aren't per environment (for example ``accelerator-metrics``), so
this removes the accelerator from the whole account and Region, whichever
environment name you pass.

Usage:
  python src/scripts/teardown_environment.py dev            # dry run: lists what would go
  python src/scripts/teardown_environment.py dev --delete   # deletes, after you confirm
"""

import argparse
import json
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError, WaiterError

STACKS = ["UseCases", "Observability", "Orchestration", "Knowledge", "Security", "Foundation"]
TABLES = [
    "accelerator-semantic-cache", "accelerator-metrics", "accelerator-hitl-queue",
    "accelerator-use-case-registry", "accelerator-conversations", "accelerator-cost-budgets",
    "accelerator-ingestion", "accelerator-ws-connections",
]
BUCKET_KINDS = ["knowledge", "audit", "feedback"]
ECR_REPOSITORY = "accelerator-strands-runtime"
# Indexes the Foundation stack owns, for the Knowledge Base it creates. CloudFormation
# deletes them before the bucket, so the script leaves them alone.
STACK_INDEXES = {"accelerator-bedrock-kb"}
KNOWLEDGE_BASE_NAME = "accelerator-knowledge-base"
USER_POOL_NAME = "accelerator-users"
LOG_GROUP_PREFIXES = [
    "/aws/lambda/accelerator-", "/aws/states/accelerator-", "/accelerator/",
    "/aws/bedrock-agentcore/runtimes/accelerator_strands_agent-",
]


class Teardown:
    """Finds and deletes one environment's resources in a single account and Region."""

    def __init__(self, env: str, region: str, account: str, config: dict, dry_run: bool):
        self.env, self.region, self.account, self.dry_run = env, region, account, dry_run
        self.config = config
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

    # ── Discovery ────────────────────────────────────────────────────────────

    def stack_name(self, short: str) -> str:
        """Full stack name, e.g. AcceleratorFoundation-dev."""
        return f"Accelerator{short}-{self.env}"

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

    def user_pool_to_delete(self) -> str | None:
        """The stack-created user pool's ID; None if config uses an existing pool."""
        if self.config.get("cognitoUserPoolId"):
            return None
        pool_id = self.stack_output("Security", "UserPoolId")
        if not pool_id:
            pools = self.cognito.list_user_pools(MaxResults=60)["UserPools"]
            matches = [p["Id"] for p in pools if p["Name"] == USER_POOL_NAME]
            pool_id = matches[0] if len(matches) == 1 else None
        return pool_id

    def rest_api_ids(self) -> list[str]:
        """IDs of REST APIs named accelerator-api, for their execution log groups."""
        apis = self.apigw.get_rest_apis(limit=500)["items"]
        return [a["id"] for a in apis if a["name"] == "accelerator-api"]

    def vector_bucket(self) -> str:
        """The S3 Vectors bucket name the Foundation stack uses."""
        return f"accelerator-vectors-{self.account}-{self.region}"

    def vector_indexes(self) -> list[str]:
        """Names of the indexes ingestion created in the S3 Vectors bucket, or [] if it doesn't exist.

        Leaves out STACK_INDEXES: CloudFormation deletes those with the stack.
        """
        names, token = [], None
        while True:
            kwargs = {"vectorBucketName": self.vector_bucket()}
            if token:
                kwargs["nextToken"] = token
            try:
                page = self.s3vectors.list_indexes(**kwargs)
            except ClientError:
                return names
            names += [i["indexName"] for i in page.get("indexes", [])
                      if i["indexName"] not in STACK_INDEXES]
            token = page.get("nextToken")
            if not token:
                return names

    def knowledge_base(self) -> str | None:
        """ID of the Knowledge Base the Foundation stack created, or None."""
        try:
            summaries = self.bedrock_agent.list_knowledge_bases(maxResults=100)["knowledgeBaseSummaries"]
        except ClientError:
            return None
        return next((kb["knowledgeBaseId"] for kb in summaries if kb["name"] == KNOWLEDGE_BASE_NAME), None)

    def existing_buckets(self) -> list[str]:
        """The kept S3 buckets that exist."""
        names = [f"accelerator-{k}-{self.account}-{self.region}" for k in BUCKET_KINDS]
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
        for name in TABLES:
            try:
                self.dynamodb.describe_table(TableName=name)
                found.append(name)
            except ClientError:
                pass
        return found

    def ecr_exists(self) -> bool:
        """True if the Strands ECR repository exists."""
        try:
            self.ecr.describe_repositories(repositoryNames=[ECR_REPOSITORY])
            return True
        except ClientError:
            return False

    def log_groups(self, api_ids: list[str]) -> list[str]:
        """Accelerator log groups, including API Gateway execution logs for the APIs.

        Also covers the Lambdas CDK adds itself (bucket notifications, custom
        resources): their log groups are named after the stack and outlive it.
        """
        prefixes = (
            LOG_GROUP_PREFIXES
            + [f"/aws/lambda/{self.stack_name(s)}-" for s in STACKS]
            + [f"API-Gateway-Execution-Logs_{i}/" for i in api_ids]
        )
        names = []
        paginator = self.logs.get_paginator("describe_log_groups")
        for prefix in prefixes:
            for page in paginator.paginate(logGroupNamePrefix=prefix):
                names += [g["logGroupName"] for g in page["logGroups"]]
        return names

    # ── Deletion ─────────────────────────────────────────────────────────────

    def delete_stack(self, short: str) -> None:
        """Delete one stack and wait; stop with the first failure reason if it fails."""
        name = self.stack_name(short)
        if not self.stack_exists(name):
            return
        print(f"Deleting stack {name} (VPC Lambdas can take 10–40 minutes to release network interfaces)...")
        self.cfn.delete_stack(StackName=name)
        try:
            self.cfn.get_waiter("stack_delete_complete").wait(
                StackName=name, WaiterConfig={"Delay": 30, "MaxAttempts": 180})
        except WaiterError:
            events = self.cfn.describe_stack_events(StackName=name)["StackEvents"]
            failed = [e for e in events if e["ResourceStatus"] == "DELETE_FAILED"]
            reason = failed[0].get("ResourceStatusReason", "") if failed else "unknown"
            sys.exit(f"Stack {name} didn't delete: {reason}\nFix it and run this script again; it skips what's already gone.")
        print(f"  deleted {name}")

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

        print(f"\nAccount {self.account}, Region {self.region}, environment '{self.env}':")
        print(f"  stacks:            {', '.join(stacks) or 'none'}")
        print(f"  vector indexes:    {', '.join(indexes) or 'none'}")
        if knowledge_base:
            print(f"  Knowledge Base:    {knowledge_base}, with its index; deleted with the Foundation stack")
        print(f"  S3 buckets:        {', '.join(buckets) or 'none'}")
        print(f"  DynamoDB tables:   {len(tables)}")
        print(f"  ECR repository:    {ECR_REPOSITORY if ecr else 'none'}")
        if self.config.get("cognitoUserPoolId"):
            print("  Cognito user pool: kept (config uses an existing pool)")
        else:
            print(f"  Cognito user pool: {pool_id or 'none'}")
        print(f"  log groups now:    {len(log_groups)} (more may be left once the stacks are gone)")

        if self.dry_run:
            print("\nDry run: nothing deleted. Run again with --delete to delete all of the above.")
            return

        answer = input(f"\nThis permanently deletes the accelerator and its data. Type the account ID ({self.account}) to continue: ")
        if answer.strip() != self.account:
            sys.exit("Account ID didn't match; nothing deleted.")

        for short in STACKS:
            if short == "Foundation":
                self.delete_vector_indexes()
            self.delete_stack(short)

        for name in self.existing_buckets():
            self.delete_bucket(name)
        for name in self.existing_tables():
            self.delete_table(name)
        if self.ecr_exists():
            self.ecr.delete_repository(repositoryName=ECR_REPOSITORY, force=True)
            print(f"  deleted ECR repository {ECR_REPOSITORY}")
        if pool_id:
            try:
                self.cognito.delete_user_pool(UserPoolId=pool_id)
                print(f"  deleted user pool {pool_id}")
            except ClientError as exc:
                print(f"  couldn't delete user pool {pool_id}: {exc}")
        for name in self.log_groups(api_ids):
            self.logs.delete_log_group(logGroupName=name)
            print(f"  deleted log group {name}")

        print("\nDone. Kept on purpose: the VPC, CDK bootstrap, Bedrock model access and the API Gateway "
              "CloudWatch Logs role. Redeploy with the README's Getting Started steps.")


def main() -> None:
    """Parse arguments, resolve the account and Region, and run the teardown."""
    parser = argparse.ArgumentParser(description="Delete a deployed accelerator completely.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    parser.add_argument("--delete", action="store_true", help="actually delete (default is a dry run)")
    args = parser.parse_args()

    config_path = Path(__file__).resolve().parents[1] / "infra" / "config" / f"env.{args.env}.json"
    if not config_path.exists():
        sys.exit(f"No config at {config_path}")
    config = json.loads(config_path.read_text())
    region = config["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]

    Teardown(args.env, region, account, config, dry_run=not args.delete).run()


if __name__ == "__main__":
    main()
