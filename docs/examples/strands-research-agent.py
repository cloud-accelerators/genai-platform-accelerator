"""
Example: Strands Research Agent
================================
A reference implementation of a Strands agent that performs multi-hop
research queries — fetches web sources, synthesises findings, and
returns a structured answer.

This is an EXAMPLE file for reference and local experimentation.
It is NOT deployed as part of the Accelerator infrastructure.

To use as a starting point for a real Strands runtime, copy to:
  services/runtimes/strands/src/handler.py

and update the handler signature to match the runtime adapter contract
(see services/runtimes/strands/src/handler.py for the production version).
"""

import os
import json
import boto3

# Strands imports — install via: pip install strands-agents
try:
    from strands import Agent, tool
    from strands.models.bedrock import BedrockModel
except ImportError:
    raise ImportError(
        "strands-agents not installed. Run: pip install strands-agents"
    )

# ── Tools available to the agent ─────────────────────────────────────────────

@tool
def search_knowledge_base(query: str, top_k: int = 5) -> str:
    """Search the enterprise knowledge base for relevant documents."""
    lambda_client = boto3.client("lambda")
    resp = lambda_client.invoke(
        FunctionName=os.environ.get("INBOUND_RAG_FN", "accelerator-inbound-rag"),
        Payload=json.dumps({"query": query, "topK": top_k}).encode(),
    )
    result = json.loads(resp["Payload"].read())
    chunks = result.get("chunks", [])
    if not chunks:
        return "No relevant documents found."
    return "\n\n".join(
        f"[Source: {c['source']}]\n{c['text']}" for c in chunks
    )


@tool
def summarise_findings(findings: list[str], question: str) -> str:
    """Synthesise multiple research findings into a coherent answer."""
    combined = "\n\n---\n\n".join(findings)
    return f"Based on the research:\n\n{combined}\n\nAnswer to '{question}':"


# ── Agent definition ──────────────────────────────────────────────────────────

def create_research_agent(model_id: str | None = None) -> Agent:
    model = BedrockModel(
        model_id=model_id or os.environ.get(
            "BEDROCK_MODEL_ID",
            "eu.anthropic.claude-sonnet-4-6"
        )
    )
    return Agent(
        model=model,
        tools=[search_knowledge_base, summarise_findings],
        system_prompt=(
            "You are an enterprise research assistant. "
            "Use the search_knowledge_base tool to find relevant information. "
            "Always cite your sources. "
            "If you cannot find the answer in the knowledge base, say so clearly."
        ),
    )


# ── Example usage ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    agent = create_research_agent()

    questions = [
        "What is our current capital allocation policy?",
        "What were the key EBITDA drivers last quarter?",
    ]

    for question in questions:
        print(f"\nQ: {question}")
        print("-" * 60)
        result = agent(question)
        print(f"A: {result}")
