"""Managed-agent adapter — runs a use case's agent on the deployment's AgentCore Harness.

agent-dispatcher calls run() for a `managed-agent` request (ADR-024). One harness
serves every use case: each call overrides its model, system prompt, tools and
limits from the request, so registering a use case creates no AWS resources.

Each request gets its own harness session. The conversation's earlier turns go
in as messages with the question, as the Strands container receives them, and
the session is stopped when the request ends, so the harness keeps no user data.

The guardrail is applied here with ApplyGuardrail, not by the harness. Its
messages can't mark what to check, so it would check the assistant's earlier
replies as user input and could block a harmless follow-up. Every user message is
checked before the agent runs, and the answer before it's returned (ADR-024).

The agent searches documents with one inline tool, search_documents, which the
adapter runs here against the use case's own index through inbound-rag. Every
passage it returns comes back in `sources` and `chunks`. The model gets them in
tags their text can't imitate, and the system prompt says that what any tool
returns is information, not instructions.

A use case's "gateway:<target>" allowedTools entries give it that target's tools
on the deployment's AgentCore Gateway, which the harness calls itself with its
own role. The model sees them as "<target>___<tool>". The caller assertion goes
in each call's baggage, which the harness passes on to the Gateway.

Result (the runtime contract of every agent runtime):
  { answer, sources, chunks, steps, inputTokens, outputTokens, guardrailIntervened, error? }
"""

import json
import os
import time
import uuid

from botocore.exceptions import BotoCoreError, ClientError
from utils import (
    _RETRYABLE_BEDROCK_ERRORS,
    UNFINISHED_ERROR,
    DataTags,
    _record_model_failure,
    caller_baggage,
    drop_idle_connections,
    get_bedrock_client,
    get_lambda_client,
    get_runtime_agentcore_client,
    history_messages,
    invoke_lambda,
    knowledge_index,
    logger,
    resolve_prompt,
    tracer,
    vector_store_backend,
    with_privacy_note,
)

SEARCH_TOOL = "search_documents"
EVERY_TOOL = "*"
GATEWAY_PREFIX = "gateway:"
MCP_PREFIX = "mcp:"
# The harness tool that holds the Gateway, and how the Gateway names a target's tools
GATEWAY_TOOL = "gateway"
GATEWAY_TOOL_SEPARATOR = "___"

DEFAULT_SYSTEM_PROMPT = (
    "You are a trusted enterprise AI assistant. "
    f"Use the {SEARCH_TOOL} tool to find relevant information. "
    "Always cite your sources. "
    "If the answer is not in the documents, say so clearly."
)

_SEARCH_TOOL_SPEC = {
    "type": "inline_function",
    "name": SEARCH_TOOL,
    "config": {"inlineFunction": {
        "description": "Search the use case's documents for passages relevant to a query.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "What to search for"}},
            "required": ["query"],
        },
    }},
}

# Stop reasons that end a turn with an answer. Any reason not handled here
# (including ones a newer harness adds) fails the request rather than
# passing something that isn't an answer to the user.
_ANSWER_STOPS = frozenset({"end_turn", "stop_sequence", "max_tokens"})
_TOOL_STOP = "tool_use"

# A runtimeClientError carries Bedrock's error as text. These mean another
# model might work: overloaded, unavailable, or a model ID that's gone.
_FAILOVER_MARKERS = (*_RETRYABLE_BEDROCK_ERRORS, "ResourceNotFoundException",
                     "model identifier is invalid")

_lambda_client = get_lambda_client()
_bedrock_client = None
_agentcore_client = None


def _client():
    global _agentcore_client
    if _agentcore_client is None:
        _agentcore_client = get_runtime_agentcore_client()
    return _agentcore_client


def _bedrock():
    global _bedrock_client
    if _bedrock_client is None:
        _bedrock_client = get_bedrock_client()
    return _bedrock_client


class HarnessCallError(Exception):
    """A harness call that failed.

    `fails_over` when the fallback model might succeed, and `acted` when the
    agent had called a tool other than document search, which may have made a
    change. Starting again would then risk making it twice. `tokens` is what the
    run is known to have used.
    """

    def __init__(self, message: str, tools: list[str] | None = None, usage: dict | None = None):
        super().__init__(message)
        self.tokens = _add_tokens(usage or {})
        # Stream errors' names start with a lowercase letter
        lowered = message.lower()
        self.fails_over = any(marker.lower() in lowered for marker in _FAILOVER_MARKERS)
        self.acted = _acted(tools or [])


def _call_error(exc: ClientError | BotoCoreError, tools: list[str] | None = None,
                usage: dict | None = None) -> HarnessCallError:
    """A HarnessCallError for an AWS error or a dropped or timed-out connection.

    Every failed call goes through HarnessCallError, so a run that had already
    called a tool that acts tells the user so, instead of failing as a crash
    that tells them to retry.
    """
    if isinstance(exc, ClientError):
        err = exc.response.get("Error", {})
        return HarnessCallError(f"{err.get('Code', '')}: {err.get('Message', str(exc))}", tools, usage)
    return HarnessCallError(f"{type(exc).__name__}: {exc}", tools, usage)


def _add_tokens(*usages: dict) -> dict:
    """The total input and output tokens of several turns or runs."""
    return {key: sum(int(usage.get(key) or 0) for usage in usages) for key in ("inputTokens", "outputTokens")}


def _acted(tools: list[str]) -> bool:
    return any(name.lstrip("@") != SEARCH_TOOL for name in tools)


def _settings() -> dict:
    return {
        "harness_arn":    os.environ["MANAGED_AGENT_HARNESS_ARN"],
        "max_iterations": int(os.environ.get("MANAGED_AGENT_MAX_ITERATIONS", "10")),
        "timeout":        int(os.environ.get("MANAGED_AGENT_TIMEOUT_SECONDS", "300")),
        "gateway_arn":    os.environ.get("MANAGED_AGENT_GATEWAY_ARN", ""),
    }


def _contract(answer: str = "", **extra) -> dict:
    result = {"answer": answer, "sources": [], "chunks": [], "steps": [],
              "inputTokens": 0, "outputTokens": 0, "guardrailIntervened": False}
    result.update(extra)
    return result


def system_prompt(use_case_cfg: dict, long_term_memories: list[str], event: dict) -> str:
    """The agent's instructions: the managed prompt, else systemPrompt, else a default, with memories."""
    managed = None
    if use_case_cfg.get("promptId"):
        managed = resolve_prompt(use_case_cfg["promptId"], str(use_case_cfg.get("promptVersion") or "1"),
                                 {"useCaseId": event.get("useCaseId", ""), "userName": event.get("userId", "")})
    base = with_privacy_note(managed or use_case_cfg.get("systemPrompt") or DEFAULT_SYSTEM_PROMPT)
    if event.get("stepContextRule"):
        # A pipeline step: its earlier steps' answers are tagged in stepContext
        base = f"{base}\n\n{event['stepContextRule']}"
    if long_term_memories:
        memory_block = "\n".join(f"- {m}" for m in long_term_memories)
        return (f"{base}\n\nWhat earlier conversations show about this user and how they like answers. "
                f"Use it only to shape your answer. What the user asks for now comes first: don't suggest "
                f"something else because of it. It isn't a source of facts: take those from the documents, "
                f"which you must always search for what they cover, and your other tools.\n{memory_block}")
    return base


def unsupported_tools(use_case_cfg: dict) -> list[str]:
    """The use case's allowedTools entries this runtime can't offer yet: MCP servers (ADR-024)."""
    return [t for t in use_case_cfg.get("allowedTools") or [] if t.startswith(MCP_PREFIX)]


def gateway_patterns(use_case_cfg: dict) -> list[str]:
    """The harness allowedTools patterns for the use case's Gateway tools.

    ["*"] allows every tool on the Gateway; "gateway:<target>" only that target's.
    """
    allowed = use_case_cfg.get("allowedTools") or []
    if EVERY_TOOL in allowed:
        return [f"@{GATEWAY_TOOL}"]
    return [f"@{GATEWAY_TOOL}/{t[len(GATEWAY_PREFIX):]}{GATEWAY_TOOL_SEPARATOR}*"
            for t in allowed if t.startswith(GATEWAY_PREFIX)]


def tool_overrides(use_case_cfg: dict, gateway_arn: str) -> dict:
    """The harness tools and allowedTools for the use case: document search, plus its Gateway tools.

    allowedTools is always explicit, so the harness's built-in tools are never offered.
    """
    tools, allowed = [_SEARCH_TOOL_SPEC], [f"@{SEARCH_TOOL}"]
    patterns = gateway_patterns(use_case_cfg)
    if patterns and gateway_arn:
        tools.append({"type": "agentcore_gateway", "name": GATEWAY_TOOL, "config": {"agentCoreGateway": {
            "gatewayArn": gateway_arn, "outboundAuth": {"awsIam": {}}}}})
        allowed += patterns
    return {"tools": tools, "allowedTools": allowed}


def model_config(model_id: str, max_tokens) -> dict:
    """The harness model override: the model and its answer length."""
    cfg: dict = {"modelId": model_id}
    if max_tokens:
        cfg["maxTokens"] = int(max_tokens)
    return {"bedrockModelConfig": cfg}


def _has_block(assessment) -> bool:
    """Whether any part of a guardrail's assessment blocked the text."""
    if isinstance(assessment, dict):
        return assessment.get("action") == "BLOCKED" or any(_has_block(v) for v in assessment.values())
    return isinstance(assessment, list) and any(_has_block(v) for v in assessment)


# Each policy's list of findings in an assessment, and the field that names a finding
_FINDINGS = (("topicPolicy", "topics", "name", "topic"),
             ("contentPolicy", "filters", "type", "content"),
             ("wordPolicy", "managedWordLists", "type", "word"),
             ("wordPolicy", "customWords", None, "word:custom"),
             ("sensitiveInformationPolicy", "piiEntities", "type", "pii"),
             ("sensitiveInformationPolicy", "regexes", "name", "regex"),
             ("contextualGroundingPolicy", "filters", "type", "grounding"))


def fired_policies(assessments: list[dict] | None) -> str:
    """Which of a guardrail's policies acted, such as ``content:MISCONDUCT=BLOCKED``.

    Names only what fired, never the text it matched, so the log holds no
    personal details or answer text.
    """
    fired = []
    for assessment in assessments or []:
        for policy, findings, name_field, label in _FINDINGS:
            for finding in (assessment.get(policy) or {}).get(findings) or []:
                action = finding.get("action", "NONE")
                if action == "NONE" or finding.get("detected") is False:
                    continue
                name = f"{label}:{finding.get(name_field)}" if name_field else label
                fired.append(f"{name}={action}")
        if assessment.get("automatedReasoningPolicy"):
            fired.append("automated-reasoning")
    return ",".join(dict.fromkeys(fired)) or "unknown"


def _apply_guardrail(guardrail_id: str, source: str, texts: list[str]) -> dict:
    return _bedrock().apply_guardrail(
        guardrailIdentifier=guardrail_id, guardrailVersion="DRAFT", source=source,
        content=[{"text": {"text": text}} for text in texts])


@tracer.capture_method(capture_response=False)
def check_user_messages(guardrail_id: str, messages: list[dict]) -> tuple[list[dict], str | None]:
    """Check every user message, and never the assistant's replies, as user input.

    The earlier ones are checked again because the history holds them as typed,
    so their personal details need hiding from the model each time.

    Returns:
        The messages to send, with personal details hidden, and None; or the
        messages as they were and the guardrail's refusal, if it blocked them.
    """
    texts = [m["content"][0]["text"] for m in messages if m["role"] == "user"]
    resp = _apply_guardrail(guardrail_id, "INPUT", texts)
    if resp["action"] != "GUARDRAIL_INTERVENED":
        return messages, None
    outputs = [o["text"] for o in resp["outputs"]]
    # Text that's only masked comes back one for one; anything else is a block
    if _has_block(resp["assessments"]) or len(outputs) != len(texts):
        logger.warning("managed_agent_guardrail_intervened source=INPUT policies=%s",
                       fired_policies(resp.get("assessments")))
        return messages, "\n".join(outputs)
    masked = iter(outputs)
    return [{"role": "user", "content": [{"text": next(masked)}]} if m["role"] == "user" else m
            for m in messages], None


@tracer.capture_method(capture_response=False)
def check_answer(guardrail_id: str, answer: str) -> tuple[str, bool]:
    """The answer to return (the guardrail's own text if it stepped in), and whether it did."""
    resp = _apply_guardrail(guardrail_id, "OUTPUT", [answer])
    if resp["action"] != "GUARDRAIL_INTERVENED":
        return answer, False
    logger.warning("managed_agent_guardrail_intervened source=OUTPUT policies=%s",
                   fired_policies(resp.get("assessments")))
    return "\n".join(o["text"] for o in resp["outputs"]), True


def fold_stream(stream) -> dict:
    """Fold an InvokeHarness event stream into one turn.

    Returns the last assistant message's text and tool calls, every tool call in
    the stream (the harness runs Gateway tools within it), the stop reason and
    the token usage. An error event in the stream raises HarnessCallError.
    """
    text: list[str] = []
    tool_uses: dict[int, dict] = {}
    earlier: list[dict] = []
    stop_reason = None
    usage = {"inputTokens": 0, "outputTokens": 0}

    def called() -> list[str]:
        return [tool["name"] for tool in [*earlier, *tool_uses.values()]]

    try:
        for event in stream:
            if "messageStart" in event:
                if event["messageStart"].get("role") == "assistant":
                    earlier += tool_uses.values()
                    text, tool_uses = [], {}
            elif "contentBlockStart" in event:
                start = event["contentBlockStart"]
                tool = start.get("start", {}).get("toolUse")
                if tool:
                    tool_uses[start["contentBlockIndex"]] = {
                        "toolUseId": tool["toolUseId"], "name": tool["name"], "input": ""}
            elif "contentBlockDelta" in event:
                block = event["contentBlockDelta"]
                delta = block.get("delta", {})
                if "text" in delta:
                    text.append(delta["text"])
                elif "toolUse" in delta and block["contentBlockIndex"] in tool_uses:
                    tool_uses[block["contentBlockIndex"]]["input"] += delta["toolUse"].get("input", "")
            elif "messageStop" in event:
                stop_reason = event["messageStop"].get("stopReason")
            elif "metadata" in event:
                u = event["metadata"].get("usage", {})
                usage["inputTokens"] += int(u.get("inputTokens", 0))
                usage["outputTokens"] += int(u.get("outputTokens", 0))
            else:
                for kind in ("runtimeClientError", "validationException", "internalServerException"):
                    if kind in event:
                        raise HarnessCallError(f"{kind}: {event[kind].get('message', '')}", called(), usage)
    # botocore raises stream errors as EventStreamError (a ClientError), and a
    # dropped or timed-out connection as a BotoCoreError
    except (ClientError, BotoCoreError) as exc:
        raise _call_error(exc, called(), usage) from exc

    calls = [_call(tu) for tu in tool_uses.values()]
    return {"text": "".join(text), "toolUses": calls, "allToolUses": [_call(tu) for tu in earlier] + calls,
            "stopReason": stop_reason, "usage": usage}


def _call(tool_use: dict) -> dict:
    try:
        tool_input = json.loads(tool_use["input"]) if tool_use["input"] else {}
    except json.JSONDecodeError:
        tool_input = {"_raw": tool_use["input"]}
    return {"toolUseId": tool_use["toolUseId"], "name": tool_use["name"], "input": tool_input}


def _is_gateway_tool(name: str) -> bool:
    """A Gateway tool ("<target>___<tool>"), which the harness runs itself."""
    return GATEWAY_TOOL_SEPARATOR in name


@tracer.capture_method
def search_documents(use_case_cfg: dict, use_case_id: str, query: str, top_k: int,
                     request_id: str = "") -> list[dict]:
    """Passages for `query` from the use case's own index and backend, through inbound-rag."""
    payload = {"query": query, "topK": top_k,
               "indexName": knowledge_index(use_case_cfg, use_case_id),
               "vectorStoreBackend": vector_store_backend(use_case_cfg),
               "enableReranking": use_case_cfg.get("enableReranking"),
               "rerankModelId": use_case_cfg.get("rerankModelId"),
               "enableKeywordSearch": use_case_cfg.get("enableKeywordSearch"),
               "enableContentCheck": use_case_cfg.get("enableContentCheck"),
               "requestId": request_id, "useCaseId": use_case_id}
    return invoke_lambda(_lambda_client, os.environ["INBOUND_RAG_FN"], payload).get("chunks", [])


def _run_tool(call: dict, run_search, retrieved: list[dict], tags: DataTags) -> dict:
    """Run one inline tool call and return its toolResult block, with the result inside tags."""
    name = call["name"].lstrip("@")
    try:
        if name != SEARCH_TOOL:
            raise ValueError(f"unknown tool '{name}'")
        query = str(call["input"].get("query", "")).strip()
        if not query:
            raise ValueError("query is required")
        chunks = run_search(query)
        retrieved.extend(chunks)
        body = "\n\n".join(f"[Source: {c.get('source', '')}]\n{c.get('text', '')}" for c in chunks)
        content, status = body or "No relevant passages found.", "success"
    except Exception as exc:
        logger.warning("managed_agent_tool_error tool=%s error=%s", name, exc)
        content, status = f"Tool error: {exc}", "error"
    return {"toolResult": tags.tag_tool_result(
        {"toolUseId": call["toolUseId"], "content": [{"text": content}], "status": status})}


def _session_id(request_id: str, attempt: int) -> str:
    # Unique per call: a pipeline's steps share the request ID. At least 33 characters.
    return f"managed-agent-{request_id}-{attempt}-{uuid.uuid4().hex[:8]}".ljust(33, "0")


def _stop_session(harness_arn: str, session_id: str) -> None:
    # A harness's session is stopped through the harness: its runtime refuses
    # calls made to it directly
    try:
        _client().stop_runtime_session(runtimeSessionId=session_id, agentRuntimeArn=harness_arn)
        logger.info("managed_agent_session_stopped session=%s", session_id)
    except Exception:
        # The session would end at the idle timeout anyway; a request never fails on this
        logger.warning("managed_agent_stop_session_failed session=%s", session_id, exc_info=True)


@tracer.capture_method
def _run_once(event: dict, messages: list[dict], model_id: str, session_id: str, settings: dict) -> dict:
    """Run the agent loop on one model in one harness session."""
    # The harness logs by session ID, in its own log group, without the request ID
    logger.info("managed_agent_session_start session=%s model=%s", session_id, model_id)
    use_case_cfg = event.get("useCaseConfig") or {}
    use_case_id = event.get("useCaseId", "")
    top_k = int(event.get("ragTopK") or os.environ.get("RAG_TOP_K", "5"))
    # The harness runs Gateway tools itself and can't change what they return, so
    # those results have no tags; the rule covers them too (ADR-024)
    tags = DataTags()
    instructions = system_prompt(use_case_cfg, event.get("longTermMemories") or [], event)
    overrides = {
        "model":         model_config(model_id, event.get("maxTokens")),
        "systemPrompt":  [{"text": f"{instructions}\n\n{tags.tool_rule}"}],
        **tool_overrides(use_case_cfg, settings["gateway_arn"]),
        "maxIterations": settings["max_iterations"],
        "timeoutSeconds": settings["timeout"],
    }
    gateway_on = len(overrides["tools"]) > 1
    retrieved: list[dict] = []
    steps: list[dict] = []
    tokens = {"inputTokens": 0, "outputTokens": 0}
    # The harness passes the baggage it's called with on to every Gateway call,
    # so the caller assertion reaches the tools that allow it (ADR-025)
    if event.get("callerAssertion"):
        overrides["baggage"] = caller_baggage(event["callerAssertion"])
    deadline = time.monotonic() + settings["timeout"]

    def run_search(query: str) -> list[dict]:
        return search_documents(use_case_cfg, use_case_id, query, top_k, event.get("requestId", ""))

    try:
        for _ in range(settings["max_iterations"]):
            if time.monotonic() > deadline:
                raise HarnessCallError("managed-agent request timed out")
            drop_idle_connections(_client())
            try:
                resp = _client().invoke_harness(
                    harnessArn=settings["harness_arn"], runtimeSessionId=session_id,
                    runtimeUserId=event.get("userId") or "anonymous", messages=messages, **overrides)
            except (ClientError, BotoCoreError) as exc:
                raise _call_error(exc) from exc
            turn = fold_stream(resp["stream"])
            tokens["inputTokens"] += turn["usage"]["inputTokens"]
            tokens["outputTokens"] += turn["usage"]["outputTokens"]
            stop = turn["stopReason"]
            steps.extend({"tool": c["name"].lstrip("@"), "input": c["input"]} for c in turn["allToolUses"])

            # A Gateway tool called with search_documents comes back here too, but
            # the harness runs it itself on the next call, so only ours are answered
            ours = [c for c in turn["toolUses"] if not (gateway_on and _is_gateway_tool(c["name"]))]
            if stop == _TOOL_STOP and ours:
                # The session holds the history, so the next call sends only the results
                messages = [{"role": "user", "content": [_run_tool(c, run_search, retrieved, tags) for c in ours]}]
                continue
            if stop in _ANSWER_STOPS:
                return _contract(
                    turn["text"],
                    sources=list(dict.fromkeys(c["source"] for c in retrieved if c.get("source"))),
                    chunks=retrieved, steps=steps, **tokens)
            raise HarnessCallError(f"unexpected stop reason '{stop}'")
        raise HarnessCallError(f"no answer after {settings['max_iterations']} tool rounds")
    except HarnessCallError as exc:
        # Tools called in this run's earlier calls count too
        exc.acted = exc.acted or _acted([step["tool"] for step in steps])
        # And so do their tokens
        exc.tokens = _add_tokens(tokens, exc.tokens)
        raise
    finally:
        _stop_session(settings["harness_arn"], session_id)


def _with_step_context(messages: list[dict], step_context: str) -> list[dict]:
    """The messages with a pipeline's earlier steps and this step's task before the question.

    Added after the guardrail's check of the user's messages: its prompt-attack
    filter takes the platform's own step instructions for an attack.
    """
    if not step_context:
        return messages
    question = messages[-1]["content"][0]["text"]
    return [*messages[:-1], {"role": "user", "content": [{"text": f"{step_context}\n\nQuestion: {question}"}]}]


def run(event: dict) -> dict:
    """Run a managed-agent request, with the guardrail's checks before and after the agent.

    A check that can't be made fails the request, so nothing goes unchecked.
    """
    unsupported = unsupported_tools(event.get("useCaseConfig") or {})
    if unsupported:
        return _contract(error="managed-agent doesn't support these tools yet: " + ", ".join(unsupported))

    settings = _settings()
    gateway_tools = [t for t in (event.get("useCaseConfig") or {}).get("allowedTools") or []
                     if t.startswith(GATEWAY_PREFIX)]
    if gateway_tools and not settings["gateway_arn"]:
        return _contract(error="this deployment has no AgentCore Gateway for these tools: "
                         + ", ".join(gateway_tools))

    messages = history_messages(event.get("conversationHistory") or []) + [
        {"role": "user", "content": [{"text": event.get("query", "")}]}]
    guardrail_id = event.get("guardrailId") or ""
    step_context = event.get("stepContext") or ""
    if not guardrail_id:
        return _run_with_failover(event, _with_step_context(messages, step_context), settings)

    try:
        messages, refusal = check_user_messages(guardrail_id, messages)
    except (ClientError, BotoCoreError) as exc:
        logger.error("managed_agent_guardrail_failed source=INPUT error=%s", exc)
        return _contract(error=f"the guardrail couldn't check the question: {exc}")
    if refusal is not None:
        return _contract(refusal, guardrailIntervened=True)

    result = _run_with_failover(event, _with_step_context(messages, step_context), settings)
    if not result["answer"].strip():
        return result
    try:
        answer, intervened = check_answer(guardrail_id, result["answer"])
    except (ClientError, BotoCoreError) as exc:
        logger.error("managed_agent_guardrail_failed source=OUTPUT error=%s", exc)
        # The tokens were still used, so they still count towards the budgets
        return {**result, "answer": "", "error": f"the guardrail couldn't check the answer: {exc}"}
    return {**result, "answer": answer, "guardrailIntervened": intervened}


def _run_with_failover(event: dict, messages: list[dict], settings: dict) -> dict:
    """Run the agent, failing over to the fallback model once.

    The fallback starts the agent again from the question, so it's never used
    after a tool that may have made a change. The first run's tokens count as
    well as the fallback's.
    """
    request_id = event.get("requestId", "")
    model_id = event.get("activeModel") or os.environ["BEDROCK_MODEL_ID"]
    fallback = event.get("fallbackModel") or ""
    try:
        return _run_once(event, messages, model_id, _session_id(request_id, 1), settings)
    except HarnessCallError as exc:
        if exc.fails_over:
            _record_model_failure(model_id)
        if exc.acted or not exc.fails_over or not fallback or fallback == model_id:
            return _failed(model_id, exc)
        logger.warning("managed_agent_model_failover from=%s to=%s error=%s", model_id, fallback, exc)
        first_run = exc.tokens

    try:
        result = _run_once(event, messages, fallback, _session_id(request_id, 2), settings)
        return {**result, **_add_tokens(first_run, result)}
    except HarnessCallError as exc:
        if exc.fails_over:
            _record_model_failure(fallback)
        exc.tokens = _add_tokens(first_run, exc.tokens)
        return _failed(fallback, exc)


def _failed(model_id: str, exc: HarnessCallError) -> dict:
    logger.error("managed_agent_failed model=%s acted=%s error=%s", model_id, exc.acted, exc)
    if exc.acted:
        # userError is shown to the user; error alone only goes to the log
        return _contract(error=UNFINISHED_ERROR, userError=UNFINISHED_ERROR, **exc.tokens)
    return _contract(error=str(exc), **exc.tokens)
