---
name: add-use-case
description: Register a new use case in the Accelerator registry — picks the runtime, builds the POST /registry JSON, curl and S3 upload commands. Use when adding or onboarding a use case.
---

Add a new use case to the Accelerator registry.

## What to do

1. Ask me for: useCaseId, name, description, runtime (simple-rag / bedrock-agent / strands / pipeline), and any overrides needed
2. Validate the runtime choice against the use case requirements:
   - simple-rag: single retrieval + generation, document Q&A, policy lookup
   - bedrock-agent: legacy (ADR-020) — only to bring in an existing Bedrock Agent in an account that already uses them; recommend strands for new agents
   - strands: flexible reasoning, tool-heavy tasks, iterative research
   - pipeline: sequential stages that build on each other (research → analysis → summary), chaining existing use cases
3. Generate the registry entry JSON
4. Generate the curl command to register it
5. If runtime is simple-rag, suggest an appropriate systemPrompt
6. If a new index is needed (knowledgeIndexName different from existing ones), note that it is created automatically in the vector store (OpenSearch Serverless or S3 Vectors) on first document ingestion
7. If the use case should use a different backend from the deployment's, add `"vectorStoreBackend": "s3vectors"` or `"bedrock-kb"`; the registry rejects one the deployment didn't create (see "Per-use-case backends" in `docs/configuration.md`)

## Key files to reference

- `src/services/use-case-registry/src/handler.py` — validation rules and schema
- `src/infra/lib/stacks/use-cases.ts` and `docs/examples/getting-started.md` — one example use case per runtime
- `src/services/runtimes/` — runtime-specific requirements

Use cases are registered at runtime — they are **not** defined in `src/infra/config/env.*.json`.

## Runtime-specific requirements to flag

bedrock-agent needs: bedrockAgentId + bedrockAgentAliasId (get from AWS console after creating the agent)
strands: strandsAgentFunctionName (the agent Lambda) is optional — set it to run the use case in that Lambda, leave it out to run it in the shared AgentCore Runtime container
pipeline needs: pipeline — a non-empty list of steps, each `{stepId, useCaseId, description}`. Ask me for the steps in order. Every step's useCaseId must be an already-registered, active, non-pipeline use case (no nesting). The field is named `pipeline`, not `steps`.

## Output format

Provide:
1. The JSON body for POST /registry
2. The curl command
3. The s3 cp command to upload documents (if simple-rag)
4. Any CDK changes needed (usually none — registry is runtime)
