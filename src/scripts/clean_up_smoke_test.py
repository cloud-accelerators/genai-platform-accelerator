#!/usr/bin/env python3
"""Smoke test full clean-up — deletes the records the smoke test leaves behind.

The smoke test guide's clean-up deregisters its use cases and deletes its
documents, test user and vector index. This removes what that keeps, for the
three smoke test use cases (smoke-test, smoke-test-hitl, kb-smoke-test) only:

  - human reviews, after stopping the workflow of any still pending, and their
    correction files in the feedback bucket
  - conversation turns, found through the sessions in the audit records
  - audit records
  - ingestion status records
  - the use cases' registry records (the guide's DELETE only marks them inactive)

It doesn't touch cached answers (their keys don't record the use case; they
expire after 24 hours), AgentCore Memory events (no per-session delete; they
expire after 90 days), or logs and traces. See "Clean up" in
docs/guides/smoke-test.md for what each level of clean-up leaves.

Usage:
  python src/scripts/clean_up_smoke_test.py dev            # dry run: lists what would go
  python src/scripts/clean_up_smoke_test.py dev --delete   # deletes it
"""

import argparse
import json
import sys
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

USE_CASES = ["smoke-test", "smoke-test-hitl", "kb-smoke-test"]


def scan_all(table, **kwargs) -> list[dict]:
    """Every item a scan returns, across pages."""
    items, start = [], None
    while True:
        page = table.scan(**kwargs, **({"ExclusiveStartKey": start} if start else {}))
        items += page.get("Items", [])
        start = page.get("LastEvaluatedKey")
        if not start:
            return items


class SmokeTestCleanUp:
    """Finds and deletes the smoke test's leftover records in one account and Region."""

    def __init__(self, region: str, account: str, dry_run: bool):
        self.dry_run = dry_run
        session = boto3.Session(region_name=region)
        dynamodb = session.resource("dynamodb")
        self.registry      = dynamodb.Table("accelerator-use-case-registry")
        self.ingestion     = dynamodb.Table("accelerator-ingestion")
        self.reviews       = dynamodb.Table("accelerator-hitl-queue")
        self.metrics       = dynamodb.Table("accelerator-metrics")
        self.conversations = dynamodb.Table("accelerator-conversations")
        self.s3  = session.client("s3")
        self.sfn = session.client("stepfunctions")
        self.feedback_bucket = f"accelerator-feedback-{account}-{region}"

    # ── Discovery ────────────────────────────────────────────────────────────

    def find_registry_records(self) -> list[str]:
        """The smoke test use cases that have a registry record, active or not."""
        return [uc for uc in USE_CASES if self.registry.get_item(Key={"useCaseId": uc}).get("Item")]

    def find_ingestion_records(self) -> list[str]:
        """Document IDs of ingestion records for files under the use cases' prefixes."""
        condition = Attr("s3Key").begins_with(f"documents/{USE_CASES[0]}/")
        for uc in USE_CASES[1:]:
            condition = condition | Attr("s3Key").begins_with(f"documents/{uc}/")
        return [i["documentId"] for i in scan_all(self.ingestion, FilterExpression=condition,
                                                  ProjectionExpression="documentId")]

    def find_reviews(self) -> list[dict]:
        """The use cases' reviews, with their status and any waiting workflow's task token."""
        return scan_all(self.reviews, FilterExpression=Attr("useCaseId").is_in(USE_CASES),
                        ProjectionExpression="reviewId, #s, taskToken",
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
        return scan_all(self.metrics, FilterExpression=Attr("useCaseId").is_in(USE_CASES),
                        ProjectionExpression="pk, sk, sessionId")

    def find_conversation_turns(self, audit_records: list[dict]) -> list[dict]:
        """Turns in the sessions those audit records belong to."""
        turns = []
        for session_id in sorted({r["sessionId"] for r in audit_records if r.get("sessionId")}):
            page = self.conversations.query(KeyConditionExpression=Key("sessionId").eq(session_id),
                                            ProjectionExpression="sessionId, turnIndex")
            turns += page.get("Items", [])
        return turns

    # ── Run ──────────────────────────────────────────────────────────────────

    def run(self) -> None:
        """List what's left, then delete it unless this is a dry run."""
        reviews     = self.find_reviews()
        pending     = [r for r in reviews if r.get("status") == "PENDING" and r.get("taskToken")]
        corrections = self.find_correction_files(reviews)
        audit       = self.find_audit_records()
        turns       = self.find_conversation_turns(audit)
        ingestion   = self.find_ingestion_records()
        registry    = self.find_registry_records()

        print(f"\nSmoke test records for {', '.join(USE_CASES)}:")
        print(f"  human reviews:        {len(reviews)} ({len(pending)} pending, whose workflows will be stopped)")
        print(f"  correction files:     {len(corrections)}")
        print(f"  conversation turns:   {len(turns)}")
        print(f"  audit records:        {len(audit)}")
        print(f"  ingestion records:    {len(ingestion)}")
        print(f"  registry records:     {', '.join(registry) or 'none'}")

        if self.dry_run:
            print("\nDry run: nothing deleted. Run again with --delete to delete all of the above.")
            return

        for review in pending:
            try:
                self.sfn.send_task_failure(taskToken=review["taskToken"], error="SmokeTestCleanUp",
                                           cause="Review deleted by clean_up_smoke_test.py")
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
        for use_case_id in registry:
            self.registry.delete_item(Key={"useCaseId": use_case_id})

        print("\nDone. Cached answers expire within 24 hours and AgentCore Memory events within 90 days.")


def main() -> None:
    """Parse arguments, resolve the account and Region, and run the clean-up."""
    parser = argparse.ArgumentParser(description="Delete the records the smoke test leaves behind.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    parser.add_argument("--delete", action="store_true", help="actually delete (default is a dry run)")
    args = parser.parse_args()

    config_path = Path(__file__).resolve().parents[1] / "infra" / "config" / f"env.{args.env}.json"
    if not config_path.exists():
        sys.exit(f"No config at {config_path}")
    region  = json.loads(config_path.read_text())["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]

    SmokeTestCleanUp(region, account, dry_run=not args.delete).run()


if __name__ == "__main__":
    main()
