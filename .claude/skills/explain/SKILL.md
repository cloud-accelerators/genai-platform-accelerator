---
name: explain
description: Explain a file, concept or request flow in the Accelerator codebase concisely, using a quick reference of the core mechanisms. Use when asked how part of the platform works.
---

Explain a specific part of the Accelerator codebase concisely.

## How to use this command

Provide either:
- A file path: `/explain src/services/runtime-router/src/handler.py`
- A concept: `/explain how conversation memory works`
- A flow: `/explain what happens when a judge score is low`

## Key concepts quick reference (use these to avoid re-reading files — check the code if a detail matters)

### Request lifecycle (runtime-router)
1. Parse query + user_id + use_case_id from API Gateway event
2. Circuit breaker — AppConfig flags (the enableAI kill switch, feature switches, budgets, modelOverrides); it never switches models itself
3. Cost check — DynamoDB atomic counters vs the global and per-user daily token budgets
4. Use-case registry lookup and access check — DynamoDB → runtime type + overrides; the caller's groups vs allowedGroups
5. Pre-validation — Comprehend (language, PII); the image check (Rekognition) is built but unused, since requests can't carry an image yet. Then the use case's own daily token budget
6. Conversation history load — DynamoDB ConversationStore (skipped if no sessionId); long-term memories from AgentCore Memory when enabled
7. Semantic cache lookup — embedding cosine similarity (skipped for multi-turn)
8. Runtime dispatch (models chosen first: use case's or AppConfig's, fallback first if `choose_models` finds the model's circuit open) → simple-rag runs sync; strands | managed-agent | pipeline return 202 and run in the `<appName>-agent-execution` SFN, where async-postprocessor does steps 9–13 and writes to `<appName>-async-results`
9. Cost usage recording — atomic ADD to DynamoDB counters
10. Conversation turn save — append user + assistant turn to DynamoDB
11. LLM-as-Judge — the judge model (`judgeModelId`, usually a cheaper model) checks the answer against the source chunks (scores 1–5)
12. Quality exception — if score < threshold: `<appName>-hitl-workflow` SFN → expert email → wait for task token (24h) → user email
13. Cache write + audit log → return response

### RuntimeResult contract
Every runtime returns: `{answer, sources, chunks, inputTokens, outputTokens, error?}`
The router handles everything else — runtimes only retrieve + generate.

### ConversationStore
- Key: one session per conversation, a new ID from the router unless the client continues one; the session record (turnIndex -1) names its owner, checked on every question
- Stores turns as {role, content} in DynamoDB with turnIndex sort key
- TTL: 7 days by default
- Pruning: removes oldest 2 items (1 turn pair) when at max_turns
- History injected as prior messages in Bedrock Converse API format

### CostEnforcer
- Tracks: `user:{userId}` and `usecase:{useCaseId}` keys, date-scoped, in `<appName>-cost-budgets`
- Uses atomic ADD — safe for concurrent Lambda invocations
- Check happens BEFORE Bedrock is called — 429 if exceeded
- Record happens AFTER successful inference

### Chunking strategies
- semantic (default): split on sentence boundaries using regex; max_chunk_words limit
- hierarchical: split on ## headings, index parent sections + child paragraphs separately
- fixed: word windows with overlap — fastest, least coherent

### LLM-as-Judge
- Uses judgeModelId (usually a cheaper model than bedrockModelId)
- Structured JSON prompt: returns {score:1-5, reasoning, unsupportedClaims:[]}
- score < judgeConfidenceThreshold (1–6, default 3; 6 sends every answer to review) → HITL escalation

### Vector store
- Pluggable via `vectorStoreBackend`: OpenSearch Serverless, S3 Vectors (ADR-007) or Bedrock Knowledge Base (ADR-019), per deployment and per use case
- Code reads the use case's backend with `vector_store_backend(use_case)` and goes through `get_vector_store(backend)` in `utils.py` — never call a backend directly

### Semantic cache namespace
- Cache key: SHA256(namespace:query.strip().lower())[:32]
- namespace = useCaseId — HR answers never pollute contract-review cache
- Skipped for multi-turn conversations (history makes cached answers wrong)
- Lookup: queries the `byNamespace` index for up to 5,000 of the use case's unexpired entries (vectors stored as binary), compares them in the Lambda, then reads a match's answer from the table. ADR-002 has the migration path to a vector index
