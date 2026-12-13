"""Changing a use case's knowledge index moves its documents, and indexes no use case uses are found.

Uses two use cases the test registers itself: system-test-move, with one
document, and system-test-move-reader, with none, pointed at the mover's index
so the two share it. The run moves the mover between two indexes
(system-test-move-a and system-test-move-b), starting from wherever a run kept
with --keep left it. While the reader shares the old index, the move keeps it;
once the reader moves away too, the old index is deleted. Then the daily
orphaned index check runs without emailing and mustn't report either index.
Finally the re-ingestion after an embedding model change is planned, with one
rebuild for the index both now share, and that rebuild is run: the index is
deleted, created again by the document's re-ingestion, and still answers.
Afterwards both use cases, their document and index are deleted, unless --keep.

Runs on S3 Vectors and OpenSearch Serverless, whichever the deployment uses.
The index checks read what the orphan check lists, as an OpenSearch Serverless
collection can't be listed from outside the VPC.
"""

import hashlib
import json
import time
import uuid

import pytest
from clean_up_system_test import SystemTestCleanUp

MOVER, READER = "system-test-move", "system-test-move-reader"
INDEXES = ("system-test-move-a", "system-test-move-b")
KEY = f"documents/{MOVER}/locker-rules.txt"
FACT = "Harbourline Logistics staff lockers are emptied every Friday at 18:30."


@pytest.fixture(scope="module")
def backend(deployment) -> str:
    """The deployment's vector store, which the test's use cases follow."""
    backend = deployment.config.get("vectorStoreBackend", "s3vectors")
    if backend not in ("s3vectors", "opensearch"):
        pytest.skip("a Knowledge Base has no index of its own per use case")
    return backend


def _indexes(deployment, backend: str) -> set[str]:
    """The indexes in the deployment's store, as the orphan check lists them."""
    return set(_knowledge_index(deployment, {"checkOrphans": True, "notify": False})["indexes"].get(backend, []))


def _register(api, use_case_id: str, index: str) -> None:
    """Register the use case on the index, or point it there if it's already registered."""
    body = {"useCaseId": use_case_id, "runtime": "simple-rag", "allowedGroups": ["*"], "knowledgeIndexName": index,
            "displayName": use_case_id, "description": "System test: moving a knowledge index",
            "systemPrompt": "Answer only from the documents.", "enableSemanticCache": False}
    status, result = api.call("POST", "/registry", body)
    if status == 409:
        status, result = api.call("PUT", f"/registry/{use_case_id}", {"knowledgeIndexName": index})
    assert status in (200, 201), result


def _wait_for_index(deployment, index: str, timeout: int = 300, after: str = "") -> dict:
    """Wait for the document to be ingested into the index, later than `after`; its ingestion record."""
    table = deployment.session.resource("dynamodb").Table(deployment.names.table("ingestion"))
    doc_id = hashlib.sha256(f"{deployment.outputs['KnowledgeBucketName']}/{KEY}".encode()).hexdigest()[:24]
    deadline = time.monotonic() + timeout
    while True:
        # Read at least once, so timeout=0 gives the record as it is now
        record = table.get_item(Key={"documentId": doc_id}).get("Item") or {}
        if (record.get("indexName") == index and record.get("status") == "COMPLETE"
                and record.get("ingestedAt", "") > after) or time.monotonic() >= deadline:
            return record
        time.sleep(5)


@pytest.fixture(scope="module")
def start(request, deployment, api, backend, upload_and_ingest, tmp_path_factory, test_user_id):
    """The mover on its current index, with its document ingested there; yields that index.

    Afterwards deletes both use cases and what they left (document, index,
    records) unless --keep, as the other tests' use cases are.
    """
    status, current = api.call("GET", f"/registry/{MOVER}")
    index = current.get("knowledgeIndexName") if status == 200 else None
    index = index if index in INDEXES else INDEXES[0]
    _register(api, MOVER, index)
    path = tmp_path_factory.mktemp("move") / "locker-rules.txt"
    path.write_text(FACT + "\n")
    ingested = upload_and_ingest({"doc": (path, KEY)}).get("doc")
    assert ingested and ingested["status"] == "COMPLETE" and ingested["indexName"] == index, ingested
    yield index
    if not request.config.getoption("--keep"):
        SystemTestCleanUp(deployment.config["region"], deployment.names.account, deployment.config,
                          dry_run=False, use_cases=[MOVER, READER], test_users=[test_user_id]).run()


def test_a_use_case_sharing_an_index_is_named(api, start):
    _register(api, READER, start)
    status, mover = api.call("GET", f"/registry/{MOVER}")
    assert status == 200 and mover.get("indexSharedWith") == [READER], mover
    status, listing = api.call("GET", "/registry")
    reader = next(u for u in listing["useCases"] if u["useCaseId"] == READER)
    assert reader.get("indexSharedWith") == [MOVER], reader


def test_changing_the_index_moves_the_documents(deployment, api, backend, start):
    old, new = start, INDEXES[1] if start == INDEXES[0] else INDEXES[0]
    status, result = api.call("PUT", f"/registry/{MOVER}", {"knowledgeIndexName": new})
    assert status == 200 and result.get("indexMove", {}).get("toIndex") == new, result

    record = _wait_for_index(deployment, new)
    assert record.get("indexName") == new and record.get("status") == "COMPLETE", record
    passages = _wait_until_searchable(deployment, new)
    assert any("18:30" in t for t in passages), passages
    answer = api.ask(MOVER, "When are the staff lockers emptied?")
    assert answer["httpStatus"] == 200 and "18:30" in answer["answer"], answer
    # The reader still uses the old index, so it's kept
    assert {old, new} <= _indexes(deployment, backend)

    # Once the reader moves away too, no use case uses the old index, and it's deleted
    _register(api, READER, new)
    deadline = time.monotonic() + 120
    while old in _indexes(deployment, backend) and time.monotonic() < deadline:
        time.sleep(5)
    assert old not in _indexes(deployment, backend), f"{old} was left behind"


def test_the_orphan_check_reports_neither_index(deployment, api, backend, start):
    response = deployment.session.client("lambda").invoke(
        FunctionName=deployment.names.knowledge_index_function,
        Payload=json.dumps({"checkOrphans": True, "notify": False}))
    report = json.loads(response["Payload"].read())
    assert "FunctionError" not in response, report
    orphaned = {o["index"] for o in report["orphans"]}
    assert not orphaned & set(INDEXES), f"reported as orphans: {orphaned & set(INDEXES)}"


def _knowledge_index(deployment, event: dict) -> dict:
    """Invoke the knowledge-index Lambda and wait for its result."""
    response = deployment.session.client("lambda").invoke(
        FunctionName=deployment.names.knowledge_index_function, Payload=json.dumps(event))
    result = json.loads(response["Payload"].read())
    assert "FunctionError" not in response, result
    return result


def _wait_until_searchable(deployment, index: str, timeout: int = 240) -> list[str]:
    """Search the index for the document's fact until it's found; the passages last found.

    A COMPLETE ingestion record means the passage is stored. On OpenSearch
    Serverless a new index's first passages can take a couple of minutes more
    to show in searches, so this searches (no model call) before the test asks.
    """
    lam = deployment.session.client("lambda")
    deadline, texts = time.monotonic() + timeout, []
    while True:
        response = lam.invoke(FunctionName=f"{deployment.names.prefix}-inbound-rag", Payload=json.dumps({
            "query": "When are the staff lockers emptied?", "topK": 3, "indexName": index,
            "requestId": str(uuid.uuid4()), "useCaseId": MOVER}))
        result = json.loads(response["Payload"].read())
        assert "FunctionError" not in response and not result.get("error"), result
        texts = [c.get("text", "") for c in result.get("chunks", [])]
        if any("18:30" in t for t in texts) or time.monotonic() >= deadline:
            return texts
        time.sleep(10)


def _shared_index(api) -> str:
    status, mover = api.call("GET", f"/registry/{MOVER}")
    assert status == 200, mover
    return mover["knowledgeIndexName"]


def test_an_embedding_model_change_plans_one_rebuild_of_a_shared_index(deployment, api, start):
    index = _shared_index(api)
    plan = _knowledge_index(deployment, {"plan": {"change": "embeddingModel"}})
    rebuilds = [j for j in plan["jobs"] if j["reindex"]["index"] == index]
    assert len(rebuilds) == 1, plan
    assert rebuilds[0]["useCaseIds"] == sorted([MOVER, READER]) and rebuilds[0]["documents"] == 1, rebuilds


def test_rebuilding_an_index_ingests_its_documents_again(deployment, api, backend, start):
    index = _shared_index(api)
    before = _wait_for_index(deployment, index, timeout=0).get("ingestedAt", "")
    # As reingest_knowledge.py does, in the background
    deployment.session.client("lambda").invoke(
        FunctionName=deployment.names.knowledge_index_function, InvocationType="Event",
        Payload=json.dumps({"reindex": {"index": index, "backend": backend}}))
    record = _wait_for_index(deployment, index, after=before)
    assert record.get("ingestedAt", "") > before and record.get("status") == "COMPLETE", record
    assert index in _indexes(deployment, backend)
    passages = _wait_until_searchable(deployment, index)
    assert any("18:30" in t for t in passages), passages
    answer = api.ask(MOVER, "When are the staff lockers emptied?")
    assert answer["httpStatus"] == 200 and "18:30" in answer["answer"], answer
