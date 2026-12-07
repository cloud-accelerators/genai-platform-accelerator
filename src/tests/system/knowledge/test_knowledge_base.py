"""A use case on the Bedrock Knowledge Base answers from its own documents, alongside use cases on the deployment's backend.

The tests marked knowledge_base run where the deployment has a Knowledge Base
(vectorStoreBackend "bedrock-kb", enableBedrockKnowledgeBase or
bedrockKnowledgeBaseId). They register system-test-kb on it, upload the test
policy under a file name with a space (S3 sends keys URL-encoded and ingestion
must decode them), and check neither it nor system-test sees the other's
documents. The registry check runs on every deployment.
"""

import json
from pathlib import Path

import pytest
from clean_up_system_test import KNOWLEDGE_BASE_TEST_USE_CASE, SystemTestCleanUp
from conftest import delete_document, has_knowledge_base, skip_without, wait_for_status

POLICY = Path(__file__).resolve().parents[2] / "data" / "documents" / "remote-working-policy.txt"

QUESTION = "How much is the home office allowance?"
KEY = f"documents/{KNOWLEDGE_BASE_TEST_USE_CASE}/remote working policy.txt"


@pytest.fixture(scope="module")
def kb_use_case(request, deployment, api, test_use_cases, test_documents, upload_and_ingest):
    """Register system-test-kb on the Knowledge Base, ingest its document, and clean it up afterwards."""
    skip_without("knowledge_base", deployment)
    definition = {
        "useCaseId": KNOWLEDGE_BASE_TEST_USE_CASE, "displayName": "System test (Knowledge Base)",
        "runtime": "simple-rag", "allowedGroups": ["*"], "knowledgeIndexName": KNOWLEDGE_BASE_TEST_USE_CASE,
        "vectorStoreBackend": "bedrock-kb", "enableSemanticCache": False,
        "systemPrompt": "Answer only from the provided documents. If the answer is not in them, say so.",
    }
    status, body = api.call("POST", "/registry", definition)
    if status == 409:
        fields = {k: v for k, v in definition.items() if k != "useCaseId"}
        status, body = api.call("PUT", f"/registry/{KNOWLEDGE_BASE_TEST_USE_CASE}", fields)
    assert status in (200, 201), f"registering {KNOWLEDGE_BASE_TEST_USE_CASE}: HTTP {status} {body}"

    records = upload_and_ingest({"policy": (POLICY, KEY)})
    yield records.get("policy")
    if not request.config.getoption("--keep"):
        SystemTestCleanUp(deployment.config["region"], deployment.names.account, deployment.config,
                          dry_run=False, use_cases=[KNOWLEDGE_BASE_TEST_USE_CASE]).run()


def test_registry_refuses_a_backend_the_deployment_doesnt_have(api, deployment, test_use_cases):
    backend = deployment.config.get("vectorStoreBackend", "s3vectors")
    if backend != "opensearch":
        missing = "opensearch"
    elif not has_knowledge_base(deployment.config):
        missing = "bedrock-kb"
    else:
        pytest.skip("this deployment has every backend a use case can choose")
    status, body = api.call("POST", "/registry", {
        "useCaseId": "system-test-no-such-backend", "runtime": "simple-rag", "allowedGroups": ["*"],
        "vectorStoreBackend": missing})
    assert status == 400, (status, body)
    assert "vectorStoreBackend must be one of" in json.dumps(body), body


@pytest.mark.knowledge_base
def test_document_is_ingested_into_the_knowledge_base(kb_use_case):
    assert kb_use_case, "the document wasn't ingested within 5 minutes"
    assert kb_use_case["status"] == "COMPLETE", kb_use_case
    assert kb_use_case.get("vectorBackend") == "bedrock-kb", kb_use_case


@pytest.mark.knowledge_base
def test_document_gets_metadata_naming_its_use_case(deployment, kb_use_case):
    s3 = deployment.session.client("s3")
    obj = s3.get_object(Bucket=deployment.outputs["KnowledgeBucketName"], Key=f"{KEY}.metadata.json")
    assert KNOWLEDGE_BASE_TEST_USE_CASE in obj["Body"].read().decode()


@pytest.mark.knowledge_base
def test_answers_only_from_its_own_documents(api, kb_use_case):
    result = api.ask(KNOWLEDGE_BASE_TEST_USE_CASE, QUESTION)
    assert result["httpStatus"] == 200, result
    assert "340" in result["answer"], result["answer"]
    sources = result.get("sources", [])
    assert sources and all(f"documents/{KNOWLEDGE_BASE_TEST_USE_CASE}/" in s for s in sources), sources


@pytest.mark.knowledge_base
def test_other_use_cases_dont_see_its_documents(api, kb_use_case):
    result = api.ask("system-test", QUESTION)
    assert result["httpStatus"] == 200, result
    assert not any(KNOWLEDGE_BASE_TEST_USE_CASE in s for s in result.get("sources", [])), result.get("sources")


@pytest.mark.knowledge_base
def test_deleted_document_leaves_the_knowledge_base(deployment, kb_use_case, upload_and_ingest, tmp_path):
    key = f"documents/{KNOWLEDGE_BASE_TEST_USE_CASE}/short-lived note.txt"
    path = tmp_path / "note.txt"
    path.write_text("A short-lived test note that is deleted straight after it's synced.\n")
    ingested = upload_and_ingest({"note": (path, key)}).get("note")
    assert ingested and ingested["status"] == "COMPLETE", ingested

    delete_document(deployment, key)
    record = wait_for_status(deployment, key, ("DELETED", "FAILED"))
    assert record.get("status") == "DELETED", f"not marked DELETED within 5 minutes: {record}"
    s3 = deployment.session.client("s3")
    listed = s3.list_objects_v2(Bucket=deployment.outputs["KnowledgeBucketName"], Prefix=key)
    assert not listed.get("KeyCount"), "the metadata file was left behind"
