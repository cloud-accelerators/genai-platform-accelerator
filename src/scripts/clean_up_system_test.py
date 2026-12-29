#!/usr/bin/env python3
"""System test clean-up — deletes everything the system tests' use cases left behind, except the test user.

For the system tests' use cases only (those in src/tests/data/use-cases.json,
plus system-test-kb, which the Knowledge Base test registers), or the test use
cases named with --use-case instead, it deletes:

  - their documents under documents/<useCaseId>/, with any Knowledge Base
    metadata files and saved corrections
  - their S3 Vectors and OpenSearch Serverless indexes, unless another use case
    uses the same index; OpenSearch ones through the knowledge-index Lambda, since
    the collection only answers inside the VPC, once the registry records are gone
  - human reviews, after stopping the workflow of any still pending (so the
    review workflow failure alarm isn't set off), and their
    correction files in the feedback bucket
  - conversations: their sessions' records and turns, found through the session
    records and the audit records
  - those sessions' AgentCore Memory events, and the memories extracted from them
  - audit records
  - ingestion status records
  - cached answers stored for the use cases
  - the use cases' registry records (the API's DELETE only marks them inactive)
    and the history of their changes

then, if it deleted any documents and the deployment has a Knowledge Base,
starts a sync so their chunks leave it. It needs no sign-in token or shell variables, so
it works however the use cases were created.

It doesn't touch the test user, cached answers
stored before entries recorded their use case (they expire within 24 hours), memories
AgentCore is still extracting in the minutes after a run, the history entry that
deleting each registry record adds a moment later (the next run deletes those),
or logs and traces. The system tests run it when they finish; run it by hand after --keep
or an interrupted run. See "Test data and clean-up" in docs/guides/testing.md.

Usage:
  python src/scripts/clean_up_system_test.py dev            # dry run: lists what would go
  python src/scripts/clean_up_system_test.py dev --delete   # deletes it
  python src/scripts/clean_up_system_test.py dev --use-case hitl-demo --delete

--use-case deletes everything belonging to that use case, so only name test use
cases with it.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import boto3
from accelerator_config import ConfigError, load_config
from boto3.dynamodb.conditions import Attr, ConditionBase, Key
from botocore.exceptions import ClientError
from resource_names import MEMORY_NAMESPACE_ROOT, ResourceNames, memory_session

# The system tests' use cases: those the tests register for every run, and the
# one the Knowledge Base test adds where the deployment has a Knowledge Base
_TEST_DATA = Path(__file__).resolve().parents[1] / "tests" / "data" / "use-cases.json"
KNOWLEDGE_BASE_TEST_USE_CASE = "system-test-kb"
# The user the system tests sign in as; its AgentCore Memory holds only test data
SYSTEM_TEST_USER = "system-test@example.com"
SYSTEM_TEST_USE_CASES = [u["useCaseId"] for u in json.loads(_TEST_DATA.read_text())] + [KNOWLEDGE_BASE_TEST_USE_CASE]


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

    def __init__(self, region: str, account: str, config: dict, dry_run: bool, use_cases: list[str],
                 test_users: Sequence[str] = ()):
        """Set up the clients; test_users are user IDs whose whole AgentCore Memory is test data."""
        self.dry_run = dry_run
        self.use_cases = use_cases
        self.test_users = list(test_users)
        self.config = config
        # The Knowledge Base the Foundation stack creates, and its own index, are
        # the stack's to delete, never this script's
        self.names = ResourceNames(config, account, region)
        session = boto3.Session(region_name=region)
        dynamodb = session.resource("dynamodb")
        self.registry      = dynamodb.Table(self.names.table("use-case-registry"))
        self.history       = dynamodb.Table(self.names.table("use-case-history"))
        self.ingestion     = dynamodb.Table(self.names.table("ingestion"))
        self.reviews       = dynamodb.Table(self.names.table("hitl-queue"))
        self.metrics       = dynamodb.Table(self.names.table("metrics"))
        self.conversations = dynamodb.Table(self.names.table("conversations"))
        self.cache         = dynamodb.Table(self.names.table("semantic-cache"))
        self.s3  = session.client("s3")
        self.s3vectors = session.client("s3vectors")
        self.bedrock_agent = session.client("bedrock-agent")
        self.lambda_ = session.client("lambda")
        self.sfn = session.client("stepfunctions")
        self.agentcore = session.client("bedrock-agentcore")
        self.agentcore_control = session.client("bedrock-agentcore-control")
        self.knowledge_bucket = self.names.bucket("knowledge")
        self.feedback_bucket  = self.names.bucket("feedback")
        self.vector_bucket    = self.names.vector_bucket

    # ── Discovery ────────────────────────────────────────────────────────────

    def find_registry_records(self) -> list[dict]:
        """The use cases' registry records, active or not, and the records of their deletions.

        A deletion record is kept for good in a real deployment; for a test use
        case, deleted in every run, it would only pile up.
        """
        found = []
        for uc in self.use_cases:
            item = self.registry.get_item(Key={"useCaseId": uc}).get("Item")
            if item:
                found.append(item)
        condition: ConditionBase = Attr("useCaseId").begins_with(f"deletion#{self.use_cases[0]}#")
        for uc in self.use_cases[1:]:
            condition = condition | Attr("useCaseId").begins_with(f"deletion#{uc}#")
        found += scan_all(self.registry, FilterExpression=condition)
        return found

    def find_history(self) -> list[dict]:
        """Keys of the recorded changes to the use cases, kept for good in a real deployment."""
        return scan_all(self.history, FilterExpression=Attr("useCaseId").is_in(self.use_cases),
                        ProjectionExpression="useCaseId, changeId")

    def find_documents(self) -> list[str]:
        """Keys under the use cases' documents/ prefixes, including metadata files."""
        keys = []
        paginator = self.s3.get_paginator("list_objects_v2")
        for uc in self.use_cases:
            for page in paginator.paginate(Bucket=self.knowledge_bucket, Prefix=f"documents/{uc}/"):
                keys += [o["Key"] for o in page.get("Contents", [])]
        return keys

    def index_candidates(self, records: list[dict]) -> list[str]:
        """Index names the use cases used that no other use case uses.

        Index names come from the registry records, or the use case ID when the
        record has gone; the test use cases name their index after the use case.
        """
        candidates = ({r.get("knowledgeIndexName") or r["useCaseId"] for r in records if r.get("kind") != "deletion"}
                      | set(self.use_cases))
        others = scan_all(self.registry, FilterExpression=~Attr("useCaseId").is_in(self.use_cases),
                          ProjectionExpression="knowledgeIndexName")
        in_use = {r.get("knowledgeIndexName") for r in others}
        return sorted(candidates - in_use - {self.names.knowledge_base_index})

    def find_vector_indexes(self, records: list[dict]) -> list[str]:
        """S3 Vectors indexes the use cases used that no other use case uses."""
        found = []
        for name in self.index_candidates(records):
            try:
                self.s3vectors.get_index(vectorBucketName=self.vector_bucket, indexName=name)
                found.append(name)
            except ClientError:
                pass
        return found

    def invoke_knowledge_index(self, event: dict) -> dict:
        """Run a knowledge-index Lambda job and return its result; errors raise RuntimeError."""
        response = self.lambda_.invoke(FunctionName=self.names.knowledge_index_function,
                                       Payload=json.dumps(event).encode())
        payload = json.loads(response["Payload"].read() or b"{}")
        if response.get("FunctionError"):
            raise RuntimeError(payload.get("errorMessage") or json.dumps(payload))
        return payload

    def find_opensearch_indexes(self, records: list[dict]) -> list[str]:
        """OpenSearch Serverless indexes the use cases used that no other use case uses.

        The collection only answers inside the VPC, so the knowledge-index
        Lambda lists them; a deployment without a collection lists none.
        """
        try:
            listed = self.invoke_knowledge_index({"checkOrphans": True, "notify": False})["indexes"]
        except (ClientError, RuntimeError, KeyError) as exc:
            print(f"  OpenSearch Serverless indexes not listed: {exc}")
            return []
        existing = set(listed.get("opensearch", []))
        return [name for name in self.index_candidates(records) if name in existing]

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
        condition: ConditionBase = Attr("s3Key").begins_with(f"documents/{self.use_cases[0]}/")
        for uc in self.use_cases[1:]:
            condition = condition | Attr("s3Key").begins_with(f"documents/{uc}/")
        return [i["documentId"] for i in scan_all(self.ingestion, FilterExpression=condition,
                                                  ProjectionExpression="documentId")]

    def find_cache_entries(self) -> list[str]:
        """Cache keys of the use cases' cached answers (entries record their use case as namespace)."""
        return [i["cacheKey"] for i in scan_all(self.cache, FilterExpression=Attr("namespace").is_in(self.use_cases),
                                                ProjectionExpression="cacheKey")]

    def find_reviews(self) -> list[dict]:
        """The use cases' reviews, with their status, any waiting workflow's task token, the asker and request."""
        return scan_all(self.reviews, FilterExpression=Attr("useCaseId").is_in(self.use_cases),
                        ProjectionExpression="reviewId, #s, taskToken, userId, useCaseId, requestId",
                        ExpressionAttributeNames={"#s": "status"})

    def find_review_workflows(self, pending: list[dict]) -> dict[str, str]:
        """The running review workflow of each pending review, by review ID.

        A review doesn't record its workflow, but the workflow's input holds the
        request the review is for.
        """
        wanted = {r["requestId"]: r["reviewId"] for r in pending if r.get("requestId")}
        if not wanted:
            return {}
        name = f"{self.names.prefix}-hitl-workflow"
        machines = [m["stateMachineArn"] for page in self.sfn.get_paginator("list_state_machines").paginate()
                    for m in page["stateMachines"] if m["name"] == name]
        found = {}
        for machine in machines:
            for page in self.sfn.get_paginator("list_executions").paginate(
                    stateMachineArn=machine, statusFilter="RUNNING"):
                for execution in page["executions"]:
                    arn = execution["executionArn"]
                    request_id = json.loads(self.sfn.describe_execution(executionArn=arn)["input"]).get("requestId")
                    if request_id in wanted:
                        found[wanted[request_id]] = arn
        return found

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
                        ProjectionExpression="pk, sk, sessionId, userId")

    def find_sessions(self, audit_records: list[dict]) -> set[tuple[str, str]]:
        """(userId, sessionId) of every session with a test use case.

        A session's record names its owner and use case; the audit records add
        sessions whose record has already gone.
        """
        records = scan_all(self.conversations,
                           FilterExpression=Attr("turnIndex").eq(-1) & Attr("useCaseId").is_in(self.use_cases),
                           ProjectionExpression="sessionId, userId")
        return ({(r.get("userId", ""), r["sessionId"]) for r in records}
                | {(r.get("userId", ""), r["sessionId"]) for r in audit_records if r.get("sessionId")})

    def find_conversation_turns(self, sessions: set[tuple[str, str]]) -> list[dict]:
        """Every item of those sessions: their records and turns."""
        items = []
        for session_id in sorted({s for _, s in sessions}):
            kwargs: dict[str, Any] = {"KeyConditionExpression": Key("sessionId").eq(session_id),
                      "ProjectionExpression": "sessionId, turnIndex"}
            while True:
                page = self.conversations.query(**kwargs)
                items += page.get("Items", [])
                if "LastEvaluatedKey" not in page:
                    break
                kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return items

    def find_memory_id(self) -> str | None:
        """The deployment's AgentCore Memory, if it has one."""
        token = None
        while True:
            kwargs: dict[str, Any] = {"nextToken": token} if token else {}
            page = self.agentcore_control.list_memories(**kwargs)
            for memory in page.get("memories", []):
                if memory["id"].startswith(f"{self.names.agentcore_memory}-"):
                    return memory["id"]
            token = page.get("nextToken")
            if not token:
                return None

    def _pages(self, call, items: str, **kwargs) -> list[dict]:
        """Every item an AgentCore list call returns, across pages."""
        found, token = [], None
        while True:
            page = call(**kwargs, **({"nextToken": token} if token else {}))
            found += page.get(items, [])
            token = page.get("nextToken")
            if not token:
                return found

    def find_memory(self, memory_id: str | None, test_sessions: set[tuple[str, str]]) -> dict:
        """AgentCore Memory events and extracted memories of the test sessions.

        Sessions come from find_sessions. For each test user,
        every session AgentCore holds events for, and every memory filed under
        the user, are included too: memories are extracted a few minutes after a
        turn, often after a run's clean-up, so the next run's clean-up removes them.
        """
        if not memory_id:
            return {"events": [], "records": []}
        sessions = {(user, session) for user, session in test_sessions if user}
        for user in self.test_users:
            sessions |= {(user, s["sessionId"]) for s in self._pages(
                self.agentcore.list_sessions, "sessionSummaries", memoryId=memory_id, actorId=user)}

        events = [(user, session, e["eventId"]) for user, session in sorted(sessions)
                  for e in self._pages(self.agentcore.list_events, "events",
                                       memoryId=memory_id, actorId=user, sessionId=session)]
        records = set()
        for user in {user for user, _ in sessions} | set(self.test_users):
            for record in self._pages(self.agentcore.list_memory_records, "memoryRecordSummaries",
                                      memoryId=memory_id, namespacePath=f"{MEMORY_NAMESPACE_ROOT}/{user}/"):
                filed = {memory_session(namespace, user) for namespace in record.get("namespaces", [])} - {None}
                if filed and (user in self.test_users or any((user, session) in sessions for session in filed)):
                    records.add(record["memoryRecordId"])
        return {"events": events, "records": sorted(records)}

    # ── Run ──────────────────────────────────────────────────────────────────

    def run(self) -> None:
        """List what's left, then delete it unless this is a dry run."""
        registry    = self.find_registry_records()
        history     = self.find_history()
        documents   = self.find_documents()
        indexes     = self.find_vector_indexes(registry)
        os_indexes  = self.find_opensearch_indexes(registry)
        # Only a deleted document needs a sync to leave the Knowledge Base
        kb          = self.find_knowledge_base() if documents else None
        reviews     = self.find_reviews()
        pending     = [r for r in reviews if r.get("status") == "PENDING" and r.get("taskToken")]
        corrections = self.find_correction_files(reviews)
        audit       = self.find_audit_records()
        sessions    = self.find_sessions(audit)
        turns       = self.find_conversation_turns(sessions)
        memory_id   = self.find_memory_id()
        memory      = self.find_memory(memory_id, sessions)
        ingestion   = self.find_ingestion_records()
        cached      = self.find_cache_entries()

        print(f"\nLeftovers for {', '.join(self.use_cases)}:")
        print(f"  documents:            {len(documents)}")
        print(f"  S3 Vectors indexes:   {', '.join(indexes) or 'none'}")
        print(f"  OpenSearch indexes:   {', '.join(os_indexes) or 'none'}")
        print(f"  Knowledge Base sync:  {kb[0] if kb else 'not needed'}")
        print(f"  human reviews:        {len(reviews)} ({len(pending)} pending, whose workflows will be stopped)")
        print(f"  correction files:     {len(corrections)}")
        print(f"  conversations:        {len(sessions)} ({len(turns)} records and turns)")
        print(f"  AgentCore Memory:     {len(memory['events'])} events, "
              f"{len(memory['records'])} extracted memories")
        print(f"  audit records:        {len(audit)}")
        print(f"  ingestion records:    {len(ingestion)}")
        print(f"  cached answers:       {len(cached)}")
        print(f"  registry records:     {', '.join(r['useCaseId'] for r in registry) or 'none'}")
        print(f"  recorded changes:     {len(history)}")

        if self.dry_run:
            print("\nDry run: nothing deleted. Run again with --delete to delete all of the above.")
            return

        for key in documents:
            self.s3.delete_object(Bucket=self.knowledge_bucket, Key=key)
        for name in indexes:
            self.s3vectors.delete_index(vectorBucketName=self.vector_bucket, indexName=name)
        # Stopped, not failed, so the review workflow failure alarm doesn't email
        workflows = self.find_review_workflows(pending)
        for review in pending:
            try:
                if review["reviewId"] in workflows:
                    self.sfn.stop_execution(executionArn=workflows[review["reviewId"]], error="SystemTestCleanUp",
                                            cause="Review deleted by clean_up_system_test.py")
                else:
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
        if memory_id:   # without a memory, find_memory finds no events or records
            for user, session, event_id in memory["events"]:
                self.agentcore.delete_event(memoryId=memory_id, actorId=user, sessionId=session, eventId=event_id)
            for start in range(0, len(memory["records"]), 100):
                self.agentcore.batch_delete_memory_records(
                    memoryId=memory_id, records=[{"memoryRecordId": r} for r in memory["records"][start:start + 100]])
        with self.metrics.batch_writer() as batch:
            for record in audit:
                batch.delete_item(Key={"pk": record["pk"], "sk": record["sk"]})
        with self.ingestion.batch_writer() as batch:
            for document_id in ingestion:
                batch.delete_item(Key={"documentId": document_id})
        with self.cache.batch_writer() as batch:
            for key in cached:
                batch.delete_item(Key={"cacheKey": key})
        with self.history.batch_writer() as batch:
            for change in history:
                batch.delete_item(Key={"useCaseId": change["useCaseId"], "changeId": change["changeId"]})
        for record in registry:
            self.registry.delete_item(Key={"useCaseId": record["useCaseId"]})
        # Only now: the Lambda refuses to delete an index a registered use case uses
        for name in os_indexes:
            try:
                self.invoke_knowledge_index({"deleteIndex": {"index": name, "backend": "opensearch"}})
            except (ClientError, RuntimeError) as exc:
                print(f"  OpenSearch index {name} not deleted: {exc}")
        if kb:
            self.sync_knowledge_base(*kb)

        print("\nDone. Memories AgentCore is still extracting appear within a few minutes; "
              "run this again then to delete them.")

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


def find_test_user_id(region: str, names: ResourceNames) -> str | None:
    """The system test user's ID (its Cognito sub), if the user pool has it."""
    cognito = boto3.client("cognito-idp", region_name=region)
    for page in cognito.get_paginator("list_user_pools").paginate(PaginationConfig={"PageSize": 60}):
        pool = next((p for p in page["UserPools"] if p["Name"] == names.user_pool), None)
        if pool:
            try:
                user = cognito.admin_get_user(UserPoolId=pool["Id"], Username=SYSTEM_TEST_USER)
            except ClientError:
                return None
            return next((a["Value"] for a in user["UserAttributes"] if a["Name"] == "sub"), None)
    return None


def main() -> None:
    """Parse arguments, resolve the account and Region, and run the clean-up."""
    parser = argparse.ArgumentParser(description="Delete what the system tests, or another test use case, leave behind.")
    parser.add_argument("env", nargs="?", default="dev", help="environment name, as in env.<name>.json")
    parser.add_argument("--delete", action="store_true", help="actually delete (default is a dry run)")
    parser.add_argument("--use-case", action="append", dest="use_cases", metavar="ID",
                        help="clean up this test use case instead of the system tests'; repeat for more. "
                             "Deletes everything belonging to it, so only use it for test use cases")
    args = parser.parse_args()

    try:
        config = load_config(args.env)
    except ConfigError as exc:
        sys.exit(str(exc))
    region  = config["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]

    # The test user's whole AgentCore Memory goes with the system tests' use cases,
    # never with a use case named by --use-case
    test_users = []
    if not args.use_cases:
        test_user = find_test_user_id(region, ResourceNames(config, account, region))
        test_users = [test_user] if test_user else []
    use_cases = args.use_cases or SYSTEM_TEST_USE_CASES
    SystemTestCleanUp(region, account, config, dry_run=not args.delete, use_cases=use_cases,
                      test_users=test_users).run()


if __name__ == "__main__":
    main()
