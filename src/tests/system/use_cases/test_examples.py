"""Example use cases answer, each through its own runtime.

These use the documents in each example's folder, such as documents/hr-assistant/:
the sample document, which the UseCases stack uploads, or your own. They check behaviour rather
than exact figures: the carry-over rule (5 days) is in both the sample policy and
typical replacements.
"""

import re
import uuid

import pytest
from conftest import EXAMPLE_DOCUMENTS, example_mcp_server, has_example, has_example_gateway

pytestmark = pytest.mark.example_use_cases

REFUSALS = ("don't have access", "do not have access", "unable to provide", "no relevant documents",
            "not have the relevant", "escalated for expert review")
CARRY_OVER = "How many unused days of annual leave can I carry over?"


def _answered(result: dict) -> bool:
    answer = (result.get("answer") or "").lower()
    return bool(answer) and not any(r in answer for r in REFUSALS)


def test_the_stack_uploaded_each_examples_sample_document(deployment, example_documents):
    # Every registered example's folder already had documents, so the tests
    # uploaded none, and each holds the sample as it is in the repository
    assert example_documents == [], f"these folders were empty after deploying the UseCases stack: {example_documents}"
    s3 = deployment.session.client("s3")
    bucket = deployment.outputs["KnowledgeBucketName"]
    for folder, path in EXAMPLE_DOCUMENTS.items():
        if not has_example(deployment.config, folder):
            continue
        # Compared byte for byte: with the deployment's KMS key (kmsEncryptionKey), S3's
        # ETag isn't the object's MD5, so it can't show the object is the sample
        key = f"documents/{folder}/{path.name}"
        assert s3.get_object(Bucket=bucket, Key=key)["Body"].read() == path.read_bytes(), f"{key} isn't the sample"


def test_hr_assistant_answers_from_its_documents(api):
    result = api.ask("hr-assistant", CARRY_OVER)
    assert result["httpStatus"] == 200, result
    assert _answered(result), result.get("answer")
    assert any(s.startswith("documents/hr-assistant/") for s in result.get("sources", [])), result.get("sources")


def test_research_assistant_strands_lambda_agent_answers(api):
    result = api.ask("research-assistant", "Summarise what the knowledge base covers in two sentences.")
    assert result["status"] == "COMPLETED", result


def test_general_assistant_answers_on_agentcore_without_the_judge(api):
    # An agent answering from the model's own knowledge, in the shared container,
    # with the judge off: its answer is marked as not judged and isn't escalated
    result = api.ask("general-assistant", "In one sentence, what is the difference between gross and net pay?")
    assert result["status"] == "COMPLETED", result
    assert _answered(result), result.get("answer")
    assert result["judged"] is False and result["judgeScore"] is None, result


def test_hr_policy_agent_answers_from_the_hr_policy_on_the_harness(api, deployment):
    if deployment.config.get("managedAgentRuntime") is False:
        pytest.skip("this deployment has no managed-agent runtime (managedAgentRuntime: false)")
    # The managed-agent example searches the HR Assistant's documents through the
    # platform's search tool and returns the passages it used
    result = api.ask("hr-policy-agent", "What is my annual learning budget?")
    assert result["status"] == "COMPLETED", result
    assert _answered(result), result.get("answer")
    assert "1,500" in result["answer"] or "1500" in result["answer"], result["answer"]
    assert result.get("sources"), result


def test_it_service_desk_answers_from_its_guide_and_the_gateway(api, deployment):
    if deployment.config.get("managedAgentRuntime") is False:
        pytest.skip("this deployment has no managed-agent runtime (managedAgentRuntime: false)")
    # The guide says to call the desk, and only the example Gateway's tool knows its hours
    result = api.ask("it-service-desk", "I've lost my laptop. What should I do, and when can I call the service desk?")
    assert result["status"] == "COMPLETED", result
    assert _answered(result), result.get("answer")
    assert re.search(r"\b(1|one|an) hour", result["answer"], re.IGNORECASE), result["answer"]
    assert any(s.startswith("documents/it-service-desk/") for s in result.get("sources", [])), result
    if has_example_gateway(deployment):
        assert "06:10" in result["answer"] and "22:50" in result["answer"], result["answer"]


def test_expenses_assistant_combines_its_policy_with_the_mcp_servers_rates(api, deployment):
    if not example_mcp_server(deployment.config):
        pytest.skip("this deployment has no example MCP server in mcpServers (the ExampleTools stack's "
                    "ExampleMcpServerConfig output)")
    # The policy says to claim each day and in pounds; only the MCP server knows
    # Lisbon's allowance (87 EUR a day) and the expenses rate (1.25 EUR to the pound):
    # 3 x 87 = 261 EUR = 208.80 GBP
    result = api.ask("expenses-assistant",
                     "I'm going to Lisbon for 3 days. What daily allowance can I claim in total, in pounds?")
    assert result["status"] == "COMPLETED", result
    assert _answered(result), result.get("answer")
    assert re.search(r"208\.80?\b", result["answer"]), result["answer"]
    assert any(s.startswith("documents/expenses-assistant/") for s in result.get("sources", [])), result


def test_hr_summarizer_answers_as_a_standalone_use_case(api):
    result = api.ask("hr-summarizer", CARRY_OVER)
    assert result["httpStatus"] == 200, result
    assert result.get("answer"), result


def test_pipeline_chains_retrieval_and_formatting(api):
    # The use case keeps its cache on; a cached answer joins the conversation,
    # so asking again in it runs the pipeline
    session = uuid.uuid4().hex
    result = api.ask("hr-policy-with-summary", CARRY_OVER, session_id=session)
    if result.get("cached"):
        result = api.ask("hr-policy-with-summary", CARRY_OVER, session_id=session)
    assert result["status"] == "COMPLETED", result
    assert _answered(result) and "5" in result["answer"], result.get("answer")


def test_repeated_question_in_a_conversation_still_formats(api):
    # The formatting step once refused when the history held the same question.
    # The first answer may come from the cache; it still joins the conversation,
    # so the second skips the cache and runs the pipeline.
    session = uuid.uuid4().hex
    first = api.ask("hr-policy-with-summary", CARRY_OVER, session_id=session)
    assert _answered(first), first
    second = api.ask("hr-policy-with-summary", CARRY_OVER, session_id=session)
    assert second["status"] == "COMPLETED", second
    assert _answered(second) and "5" in second["answer"], second.get("answer")
