#!/usr/bin/env python3
"""System test clean-up — deletes everything the system tests' use cases left behind, except the test user.

For the system tests' use cases only (those in src/tests/data/use-cases.json,
plus system-test-kb, which the Knowledge Base test registers), or the test use
cases named with --use-case instead, it deletes:

  - their documents under documents/<useCaseId>/, with any Knowledge Base
    metadata files and saved corrections
  - their S3 Vectors indexes, unless another use case uses the same index
  - human reviews, after stopping the workflow of any still pending, and their
    correction files in the feedback bucket
  - conversation turns, found through the sessions in the audit records and reviews
  - audit records
  - ingestion status records
  - cached answers stored for the use cases
  - the use cases' registry records (the API's DELETE only marks them inactive)

then, if it deleted any documents and the deployment has a Knowledge Base,
starts a sync so their chunks leave it. It needs no sign-in token or shell variables, so
it works however the use cases were created.

It doesn't touch the test user, cached answers
stored before entries recorded their use case (they expire within 24 hours), AgentCore
Memory events (no per-session delete; they expire after 90 days), or logs and
traces. The system tests run it when they finish; run it by hand after --keep
or an interrupted run. See "Test data and clean-up" in docs/guides/testing.md.

Usage:
  python src/scripts/clean_up_system_test.py dev            # dry run: lists what would go
  python src/scripts/clean_up_system_test.py dev --delete   # deletes it
  python src/scripts/clean_up_system_test.py dev --use-case hitl-demo --delete

--use-case deletes everything belonging to that use case, so only name test use
cases with it.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
from resource_names import ResourceNames

# The system tests' use cases: those the tests register for every run, and the
# one the Knowledge Base test adds where the deployment has a Knowledge Base
_TEST_DATA = Path(__file__).resolve().parents[1] / "tests" / "data" / "use-cases.json"
KNOWLEDGE_BASE_TEST_USE_CASE = "system-test-kb"
SYSTEM_TEST_USE_CASES = [u["useCaseId"] for u in json.loads(_TEST_DATA.read_text())] + [KNOWLEDGE_BASE_TEST_USE_CASE]


def default_session_id(user_id: str, use_case_id: str) -> str:
    """The router's session ID for a user and use case when the client sends none.

    Matches ConversationStore.session_id_for in the shared utils.
    """
    return hashlib.sha256(f"{user_id}:{use_case_id}".encode()).hexdigest()[:32]


def scan_all(table, **kwargs) -> list[dict]:
    """Every item a scan returns, across pages."""
    items, start = [], None
    while True:
        page = table.scan(**kwargs, **({"ExclusiveStartKey": start} if start else {}))
        items += page.get("Items", [])
        start = page.get("LastEvaluatedKey")
        if not start:
            return items


class SystemTestCleanUp:
    """Finds and deletes test use cases' leftovers in one account and Region."""

    def __init__(self, region: str, account: str, config: dict, dry_run: bool, use_cases: list[str]):
        self.dry_run = dry_run
        self.use_cases = use_cases
        self.config = config
        # The Knowledge Base the Foundation stack creates, and its own index, are
        # the stack's to delete, never this script's
        self.names = ResourceNames(config, account, region)
        session = boto3.Session(region_name=region)
        dynamodb = session.resource("dynamodb")
        self.registry      = dynamodb.Table(self.names.table("use-case-registry"))
        self.ingestion     = dynamodb.Table(self.names.table("ingestion"))
        self.reviews       = dynamodb.Table(self.names.table("hitl-queue"))
        self.metrics       = dynamodb.Table(self.names.table("metrics"))
        self.conversations = dynamodb.Table(self.names.table("conversations"))
        self.cache         = dynamodb.Table(self.names.table("semantic-cache"))
        self.s3  = session.client("s3")
        self.s3vectors = session.client("s3vectors")
        self.bedrock_agent = session.client("bedrock-agent")
        self.sfn = session.client("stepfunctions")
        self.knowledge_bucket = self.names.bucket("knowledge")
        self.feedback_bucket  = self.names.bucket("feedback")
        self.vector_bucket    = self.names.vector_bucket

    # ── Discovery ────────────────────────────────────────────────────────────

    def find_registry_records(self) -> list[dict]:
        """The use cases' registry records, active or not."""
        found = []
        for uc in self.use_cases:
            item = self.registry.get_item(Key={"useCaseId": uc}).get("Item")
            if item:
                found.append(item)
        return found

    def find_documents(self) -> list[str]:
        """Keys under the use cases' documents/ prefixes, including metadata files."""
        keys = []
        paginator = self.s3.get_paginator("list_objects_v2")
        for uc in self.use_cases:
            for page in paginator.paginate(Bucket=self.knowledge_bucket, Prefix=f"documents/{uc}/"):
                keys += [o["Key"] for o in page.get("Contents", [])]
        return keys

    def find_vector_indexes(self, records: list[dict]) -> list[str]:
        """S3 Vectors indexes the use cases used that no other use case uses.

        Index names come from the registry records, or the use case ID when the
        record has gone; the test use cases name their index after the use case.
        """
        candidates = {r.get("knowledgeIndexName") or r["useCaseId"] for r in records} | set(self.use_cases)
        others = scan_all(self.registry, FilterExpression=~Attr("useCaseId").is_in(self.use_cases),
                          ProjectionExpression="knowledgeIndexName")
        in_use = {r.get("knowledgeIndexName") for r in others}
        found = []
        for name in sorted(candidates - in_use - {self.names.knowledge_base_index}):
            try:
                self.s3vectors.get_index(vectorBucketName=self.vector_bucket, indexName=name)
                found.append(name)
            except ClientError:
                pass
        return found

    def find_knowledge_base(self) -> tuple[str, str] | None:
        """(Knowledge Base ID, data source ID) to sync, or None if there's none."""
        if self.config.get("bedrockKnowledgeBaseId"):
            return self.config["bedrockKnowledgeBaseId"], self.config.get("bedrockKnowledgeBaseDataSourceId", "")
        try:
            summaries = self.bedrock_agent.list_knowledge_bases(maxResults=100)["knowledgeBaseSummaries"]
            kb_id = next((kb["knowledgeBaseId"] for kb in summaries if kb["name"] == self.names.knowledge_base), None)
            if not kb_id:
                return None
            sources = self.bedrock_agent.list_data_sources(knowledgeBaseId=kb_id)["dataSourceSummaries"]
            return (kb_id, sources[0]["dataSourceId"]) if sources else None
        except ClientError:
            return None

    def find_ingestion_records(self) -> list[str]:
        """Document IDs of ingestion records for files under the use cases' prefixes."""
        condition = Attr("s3Key").begins_with(f"documents/{self.use_cases[0]}/")
        for uc in self.use_cases[1:]:
            condition = condition | Attr("s3Key").begins_with(f"documents/{uc}/")
        return [i["documentId"] for i in scan_all(self.ingestion, FilterExpression=condition,
                                                  ProjectionExpression="documentId")]

    def find_cache_entries(self) -> list[str]:
        """Cache keys of the use cases' cached answers (entries record their use case as namespace)."""
        return [i["cacheKey"] for i in scan_all(self.cache, FilterExpression=Attr("namespace").is_in(self.use_cases),
                                                ProjectionExpression="cacheKey")]

    def find_reviews(self) -> list[dict]:
        """The use cases' reviews, with their status, any waiting workflow's task token and the asker."""
        return scan_all(self.reviews, FilterExpression=Attr("useCaseId").is_in(self.use_cases),
                        ProjectionExpression="reviewId, #s, taskToken, userId, useCaseId",
                        ExpressionAttributeNames={"#s": "status"})

    def find_correction_files(self, reviews: list[dict]) -> list[str]:
        """Correction files in the feedback bucket for those reviews."""
        found = []
        for review in reviews:
            key = f"corrections/{review['reviewId']}.json"
            try:
                self.s3.head_object(Bucket=self.feedback_bucket, Key=key)
                found.append(key)
            except ClientError:
                pass
        return found

    def find_audit_records(self) -> list[dict]:
        """Keys and session IDs of the use cases' audit records."""
        return scan_all(self.metrics, FilterExpression=Attr("useCaseId").is_in(self.use_cases),
                        ProjectionExpression="pk, sk, sessionId")

    def find_conversation_turns(self, audit_records: list[dict], reviews: list[dict]) -> list[dict]:
        """Turns in the sessions of those audit records and reviews.

        Escalated requests weren't audited before the router and async
        post-processor were fixed, so their sessions are also worked out from
        the reviews, using the router's default session ID for a user and use case.
        """
        session_ids = {r["sessionId"] for r in audit_records if r.get("sessionId")}
        session_ids |= {default_session_id(r["userId"], r["useCaseId"])
                        for r in reviews if r.get("userId") and r.get("useCaseId")}
        turns = []
        for session_id in sorted(session_ids):
            page = self.conversations.query(KeyConditionExpression=Key("sessionId").eq(session_id),
                                            ProjectionExpression="sessionId, turnIndex")
            turns += page.get("Items", [])
        return turns

    # ── Run ──────────────────────────────────────────────────────────────────

    def run(self) -> None:
        """List what's left, then delete it unless this is a dry run."""
        registry    = self.find_registry_records()
        documents   = self.find_documents()
        indexes     = self.find_vector_indexes(registry)
        # Only a deleted document needs a sync to leave the Knowledge Base
        kb          = self.find_knowledge_base() if documents else None
        reviews     = self.find_reviews()
        pending     = [r for r in reviews if r.get("status") == "PENDING" and r.get("taskToken")]
        corrections = self.find_correction_files(reviews)
        audit       = self.find_audit_records()
        turns       = self.find_conversation_turns(audit, reviews)
        ingestion   = self.find_ingestion_records()
        cached      = self.find_cache_entries()

        print(f"\nLeftovers for {', '.join(self.use_cases)}:")
        print(f"  documents:            {len(documents)}")
        print(f"  S3 Vectors indexes:   {', '.join(indexes) or 'none'}")
        print(f"  Knowledge Base sync:  {kb[0] if kb else 'not needed'}")
        print(f"  human reviews:        {len(reviews)} ({len(pending)} pending, whose workflows will be stopped)")
        print(f"  correction files:     {len(corrections)}")
        print(f"  conversation turns:   {len(turns)}")
        print(f"  audit records:        {len(audit)}")
        print(f"  ingestion records:    {len(ingestion)}")
        print(f"  cached answers:       {len(cached)}")
        print(f"  registry records:     {', '.join(r['useCaseId'] for r in registry) or 'none'}")

        if self.dry_run:
            print("\nDry run: nothing deleted. Run again with --delete to delete all of the above.")
            return

        for key in documents:
            self.s3.delete_object(Bucket=self.knowledge_bucket, Key=key)
        for name in indexes:
            self.s3vectors.delete_index(vectorBucketName=self.vector_bucket, indexName=name)
        for review in pending:
            try:
                self.sfn.send_task_failure(taskToken=review["taskToken"], error="SystemTestCleanUp",
                                           cause="Review deleted by clean_up_system_test.py")
            except ClientError as exc:
                # The workflow may already have timed out or finished
                print(f"  workflow for review {review['reviewId']} not stopped: {exc.response['Error']['Code']}")
        for key in corrections:
            self.s3.delete_object(Bucket=self.feedback_bucket, Key=key)
        with self.reviews.batch_writer() as batch:
            for review in reviews:
                batch.delete_item(Key={"reviewId": review["reviewId"]})
        with self.conversations.batch_writer() as batch:
            for turn in turns:
                batch.delete_item(Key={"sessionId": turn["sessionId"], "turnIndex": turn["turnIndex"]})
        with self.metrics.batch_writer() as batch:
            for record in audit:
                batch.delete_item(Key={"pk": record["pk"], "sk": record["sk"]})
        with self.ingestion.batch_writer() as batch:
            for document_id in ingestion:
                batch.delete_item(Key={"documentId": document_id})
        with self.cache.batch_writer() as batch:
            for key in cached:
                batch.delete_item(Key={"cacheKey": key})
        for record in registry:
            self.registry.delete_item(Key={"useCaseId": record["useCaseId"]})
        if kb:
            self.sync_knowledge_base(*kb)

        print("\nDone. AgentCore Memory events expire within 90 days.")

    def sync_knowledge_base(self, kb_id: str, data_source_id: str) -> None:
        """Start a sync so the deleted documents' chunks leave the Knowledge Base."""
        try:
            self.bedrock_agent.start_ingestion_job(knowledgeBaseId=kb_id, dataSourceId=data_source_id)
            print(f"  started a sync of Knowledge Base {kb_id}")
        except ClientError as exc:
            # ConflictException: a sync is already running and may have started
            # before the deletes, so run this again once it finishes
            print(f"  Knowledge Base sync not started ({exc.response['Error']['Code']}); "
                  "run this again in a few minutes to sync")


def main() -> None:
    """Parse arguments, resolve the account and Region, and run the clean-up."""
    parser = argparse.ArgumentParser(description="Delete what the system tests, or another test use case, leave behind.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    parser.add_argument("--delete", action="store_true", help="actually delete (default is a dry run)")
    parser.add_argument("--use-case", action="append", dest="use_cases", metavar="ID",
                        help="clean up this test use case instead of the system tests'; repeat for more. "
                             "Deletes everything belonging to it, so only use it for test use cases")
    args = parser.parse_args()

    config_path = Path(__file__).resolve().parents[1] / "infra" / "config" / f"env.{args.env}.json"
    if not config_path.exists():
        sys.exit(f"No config at {config_path}")
    config  = json.loads(config_path.read_text())
    region  = config["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]

    use_cases = args.use_cases or SYSTEM_TEST_USE_CASES
    SystemTestCleanUp(region, account, config, dry_run=not args.delete, use_cases=use_cases).run()


if __name__ == "__main__":
    main()
