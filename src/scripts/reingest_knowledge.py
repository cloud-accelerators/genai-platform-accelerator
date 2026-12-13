#!/usr/bin/env python3
"""Re-ingestion — ingests every affected use case's documents and reviewed answers again after a deployment change.

Run it after deploying a change to the deployment's vectorStoreBackend or
embeddingModelId: until then, the use cases affected find nothing.

  backend          each use case with no vectorStoreBackend of its own moves from
                   the old backend, named with --from, to the deployment's new one:
                   its passages leave the old index, which is deleted when no other
                   use case uses it, and its documents and reviewed answers are
                   ingested into the new one
  embedding-model  every index not in a Knowledge Base is deleted, so it's created
                   again at the new model's vector size, and the documents and
                   reviewed answers of every use case on it are ingested again. A
                   Knowledge Base embeds its documents itself

The deployment's knowledge-index Lambda works out what to do, so the script
sees the use cases and settings as deployed. Without --queue it only lists the
jobs; with it, it starts each one asynchronously and ingestion runs in the
background. Follow progress in the ingestion table or the knowledge-index and
ingestion Lambdas' logs (docs/runbooks/knowledge-indexes.md).

Usage:
  python src/scripts/reingest_knowledge.py dev embedding-model             # dry run: lists the jobs
  python src/scripts/reingest_knowledge.py dev embedding-model --queue     # starts them
  python src/scripts/reingest_knowledge.py dev backend --from bedrock-kb --queue
"""

import argparse
import json
import sys

import boto3
from accelerator_config import ConfigError, load_config
from resource_names import ResourceNames

BACKENDS = ["bedrock-kb", "opensearch", "s3vectors"]
# The change names the Lambda takes for each command-line change
CHANGES = {"backend": "backend", "embedding-model": "embeddingModel"}


class LambdaError(Exception):
    """The knowledge-index Lambda failed, or refused the request."""


def invoke(client, function: str, event: dict, wait: bool = True) -> dict:
    """Invoke the Lambda: synchronously for its result, or asynchronously (wait=False) to start a job."""
    response = client.invoke(FunctionName=function, InvocationType="RequestResponse" if wait else "Event",
                             Payload=json.dumps(event).encode())
    if not wait:
        return {}
    payload = json.loads(response["Payload"].read() or b"{}")
    if response.get("FunctionError"):
        raise LambdaError(payload.get("errorMessage") or json.dumps(payload))
    return payload


def plan_request(change: str, from_backend: str | None) -> dict:
    """The Lambda's plan event for a command-line change."""
    request = {"change": CHANGES[change]}
    if change == "backend" and from_backend:
        request["fromBackend"] = from_backend
    return {"plan": request}


def job_event(job: dict) -> dict:
    """The event that runs one planned job: its move or reindex, without the plan's counts."""
    return {k: v for k, v in job.items() if k in ("move", "reindex")}


def describe(job: dict) -> str:
    """One line saying what a planned job does."""
    if "move" in job:
        m = job["move"]
        what = f"move {m['useCaseId']}: index {m['toIndex']}, {m['fromBackend']} → {m['toBackend']}"
    else:
        r = job["reindex"]
        what = f"rebuild index {r['index']} ({r['backend']}) for {', '.join(job['useCaseIds'])}"
    count = job["documents"]
    return f"{what}; {count} document{'' if count == 1 else 's'}"


def run(client, function: str, change: str, from_backend: str | None, queue: bool) -> int:
    """Plan the jobs, list them and, with queue, start each; returns how many were started."""
    jobs = invoke(client, function, plan_request(change, from_backend))["jobs"]
    if not jobs:
        print("Nothing to re-ingest: no registered use case is affected.")
        return 0
    for job in jobs:
        print(f"  {describe(job)}")
    if not queue:
        print(f"\nDry run: {len(jobs)} jobs. Run again with --queue to start them.")
        return 0
    for job in jobs:
        invoke(client, function, job_event(job), wait=False)
    print(f"\nStarted {len(jobs)} jobs. Reviewed answers are replayed with each. Ingestion runs in the background.")
    return len(jobs)


def main() -> None:
    """Parse arguments, find the deployment's knowledge-index Lambda and run the re-ingestion."""
    parser = argparse.ArgumentParser(
        description="Ingest every affected use case's documents again after a backend or embedding model change.")
    parser.add_argument("env", help="environment name, as in env.<name>.json")
    parser.add_argument("change", choices=sorted(CHANGES), help="what the last deploy changed")
    parser.add_argument("--from", dest="from_backend", choices=BACKENDS,
                        help="with backend: the deployment's vectorStoreBackend before the change")
    parser.add_argument("--queue", action="store_true", help="start the jobs (default is a dry run)")
    args = parser.parse_args()
    if args.change == "backend" and not args.from_backend:
        parser.error("backend needs --from: the deployment's vectorStoreBackend before the change")

    try:
        config = load_config(args.env)
    except ConfigError as exc:
        sys.exit(str(exc))
    region = config["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    function = ResourceNames(config, account, region).knowledge_index_function
    try:
        run(boto3.client("lambda", region_name=region), function, args.change, args.from_backend, args.queue)
    except LambdaError as exc:
        sys.exit(f"{function} refused: {exc}")


if __name__ == "__main__":
    main()
