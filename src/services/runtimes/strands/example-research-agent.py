"""
Example Strands Agent — Research Assistant.

A concrete Strands agent implementation for the "research-assistant"
use case. Demonstrates how to build a Strands agent that the
runtime adapter can call.

Tools available to this agent:
  - search_knowledge_base  : RAG retrieval from OpenSearch
  - web_search             : Tavily / Bedrock web search (optional)
  - summarise_document     : Fetch and summarise an S3 document
  - calculate              : Basic arithmetic for data tasks

Install: pip install strands-agents strands-agents-tools

This function is deployed separately from the Accelerator stacks.
Its name is registered in the use-case registry as:
  strandsAgentFunctionName: "accelerator-strands-research"

It receives the standard Strands runtime payload from the adapter
and must return the standard RuntimeResult shape.
"""

import json
import os
import sys

import boto3

sys.path.insert(0, "/opt/python")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../shared/src"))

from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
from utils import get_lambda_client, logger, metrics, tracer

# Strands imports — install via requirements.txt
try:
    from strands import Agent, tool
    from strands.models import BedrockModel
    STRANDS_AVAILABLE = True
except ImportError:
    STRANDS_AVAILABLE = False
    logger.warning("strands_not_installed",
                   extra=dict(hint="pip install strands-agents strands-agents-tools"))

_lambda_client = get_lambda_client()
_bedrock_runtime = boto3.client("bedrock-runtime")


# ── Tool definitions ─────────────────────────────────────────────────────────

if STRANDS_AVAILABLE:
    @tool
    def search_knowledge_base(query: str, top_k: int = 5) -> str:
        """
        Search the Accelerator knowledge base using semantic similarity.

        Use this to find relevant information from corporate documents.

        Args:
            query: The search query
            top_k: Number of documents to retrieve (default 5)

        Returns:
            Formatted string of retrieved document chunks with source citations
        """
        resp = _lambda_client.invoke(
            FunctionName=os.environ["INBOUND_RAG_FN"],
            InvocationType="RequestResponse",
            Payload=json.dumps({"query": query, "topK": top_k}).encode(),
        )
        result = json.loads(resp["Payload"].read())
        chunks = result.get("chunks", [])

        if not chunks:
            return "No relevant documents found in the knowledge base."

        return "\n\n".join(
            f"[Source: {c['source']}]\n{c['text']}" for c in chunks
        )

    @tool
    def summarise_document(s3_key: str, focus: str = "") -> str:
        """
        Fetch and summarise a specific document from S3.

        Use when you need detail from a specific source document.

        Args:
            s3_key: The S3 object key (path) of the document
            focus:  Optional aspect to focus the summary on

        Returns:
            A summary of the document content
        """
        try:
            s3 = boto3.client("s3")
            obj = s3.get_object(
                Bucket=os.environ["KNOWLEDGE_BUCKET"],
                Key=s3_key,
            )
            content = obj["Body"].read().decode("utf-8", errors="ignore")[:8000]
            focus_instruction = f" Focus on: {focus}." if focus else ""
            return f"Document content from {s3_key}:{focus_instruction}\n\n{content[:4000]}"
        except Exception as exc:
            return f"Could not retrieve document {s3_key}: {exc}"

    @tool
    def calculate(expression: str) -> str:
        """
        Evaluate a mathematical expression safely.

        Use for numeric calculations needed during research.

        Args:
            expression: A Python math expression e.g. "1234 * 0.15 + 200"

        Returns:
            The result as a string
        """
        import ast
        import operator

        allowed_ops = {
            ast.Add: operator.add, ast.Sub: operator.sub,
            ast.Mult: operator.mul, ast.Div: operator.truediv,
            ast.Pow: operator.pow, ast.USub: operator.neg,
        }

        def _eval(node):
            if isinstance(node, ast.Constant):
                return node.value
            if isinstance(node, ast.BinOp):
                return allowed_ops[type(node.op)](_eval(node.left), _eval(node.right))
            if isinstance(node, ast.UnaryOp):
                return allowed_ops[type(node.op)](_eval(node.operand))
            raise ValueError(f"Unsupported: {node}")

        try:
            tree = ast.parse(expression, mode="eval")
            result = _eval(tree.body)
            return str(result)
        except Exception as exc:
            return f"Calculation error: {exc}"


RESEARCH_SYSTEM_PROMPT = """\
You are an expert research assistant with access to a corporate knowledge base.

Your approach:
1. ALWAYS start by searching the knowledge base for relevant information
2. If you need more detail on a specific document, use summarise_document
3. Use calculate for any numeric work
4. Synthesise findings into a clear, cited answer
5. Always cite your sources — include the document name for every claim

Never make claims you cannot support from the retrieved documents.
If you cannot find relevant information, say so clearly."""


# ── Handler ──────────────────────────────────────────────────────────────────

@tracer.capture_lambda_handler
@logger.inject_lambda_context(log_event=False)
@metrics.log_metrics(capture_cold_start_metric=True)
def handler(event: dict, context: LambdaContext) -> dict:
    request_id   = event.get("requestId", "")
    query        = event.get("query", "")
    active_model = event.get("activeModel", os.environ.get("BEDROCK_MODEL_ID", ""))

    logger.append_keys(request_id=request_id, runtime="strands-research")

    if not STRANDS_AVAILABLE:
        return {
            "error":  "Strands not installed — run: pip install strands-agents",
            "answer": "", "sources": [], "chunks": [],
        }

    try:
        model = BedrockModel(
            model_id=active_model,
            boto3_session=boto3.Session(),
        )

        agent = Agent(
            model=model,
            tools=[search_knowledge_base, summarise_document, calculate],
            system_prompt=RESEARCH_SYSTEM_PROMPT,
            max_iterations=10,
        )

        with tracer.provider.in_subsegment("strands-agent-loop"):
            result = agent(query)

        # Extract sources from tool calls the agent made
        sources = []
        chunks  = []
        steps   = []
        input_tokens  = 0
        output_tokens = 0

        for msg in result.messages:
            if msg.get("role") == "assistant":
                for content_block in msg.get("content", []):
                    if content_block.get("type") == "tool_use":
                        tool_name  = content_block.get("name", "")
                        tool_input = content_block.get("input", {})
                        steps.append({"tool": tool_name, "input": str(tool_input)})

            if msg.get("role") == "user":
                for content_block in msg.get("content", []):
                    if content_block.get("type") == "tool_result":
                        tool_output = content_block.get("content", "")
                        # Extract source citations from RAG results
                        for line in str(tool_output).split("\n"):
                            if line.startswith("[Source:"):
                                src = line.replace("[Source:", "").replace("]", "").strip()
                                if src and src not in sources:
                                    sources.append(src)
                                    chunks.append({"text": str(tool_output)[:500],
                                                   "source": src})

        if hasattr(result, "usage"):
            input_tokens  = result.usage.get("inputTokens", 0)
            output_tokens = result.usage.get("outputTokens", 0)

        answer = str(result)
        logger.info("strands_research_complete",
                    extra=dict(steps=len(steps), sources=len(sources)))
        metrics.add_metric("StrandsResearchSteps", MetricUnit.Count, len(steps))

        return {
            "answer":       answer,
            "sources":      sources,
            "chunks":       chunks,
            "steps":        steps,
            "inputTokens":  input_tokens,
            "outputTokens": output_tokens,
        }

    except Exception:
        logger.exception("strands_research_agent_error")
        return {"error": "Research agent failed", "answer": "",
                "sources": [], "chunks": [], "steps": []}
