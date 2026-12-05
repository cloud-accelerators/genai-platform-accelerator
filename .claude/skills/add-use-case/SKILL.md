---
name: add-use-case
description: Register a new use case in the Accelerator registry — picks the runtime, builds the POST /registry JSON, curl and S3 upload commands. Use when adding or onboarding a use case.
---

Add a new use case to the Accelerator registry.

## What to do

1. Ask me for: useCaseId (3–63 lowercase letters, numbers or hyphens), `displayName` (not `name`, which the registry refuses), description, runtime (simple-rag / strands / managed-agent / pipeline), who may ask it (`allowedGroups`: `["*"]` for everyone signed in, or the groups whose members may), and any overrides needed. `allowedGroups` is required; administrators need one of its groups to ask it too, and a pipeline also needs access to every step, so check the steps' groups. For a `strands` agent in the shared container (no `strandsAgentFunctionName`), also ask which tools it may use (`allowedTools`: `"gateway:<target name>"` and `"mcp:<server name>"` entries, `["*"]` for every tool, or `[]` for none); it's required there, and each name must exist in the deployment: `GET /registry` with an administrator's token lists them as `choices.toolSources`, and the admin console offers them in a drop-down. A `managed-agent` use case may name only Gateway targets (`"gateway:<target name>"`, `["*"]` for every Gateway tool, or `[]`/left out for none): the registry refuses `mcp:` entries for it, so an MCP server has to be added to the Gateway as a target first
2. Validate the runtime choice against the use case requirements, using the simplest runtime that does the job (decision guide in `docs/guides/choosing-a-runtime.md`):
   - simple-rag: answers from documents — document Q&A, policy lookup. Fastest and cheapest, and gets every check (judge, human review, cache)
   - managed-agent: an agent that acts through Gateway tools and needs only settings (instructions, model, documents, guardrail), no code; runs on AgentCore Harness and needs `managedAgentRuntime` on in the deployment
   - strands: an agent that needs code, Python tools or MCP servers of its own
   - pipeline: sequential stages that build on each other (research → analysis → summary), chaining existing use cases
3. Generate the registry entry JSON
4. Generate the curl command to register it
5. If runtime is simple-rag, suggest an appropriate systemPrompt
6. The use case gets its own index, named after its useCaseId, unless knowledgeIndexName is set (it must be 3–63 lowercase letters, numbers, hyphens or dots). Note that documents go under `documents/{useCaseId}/`, and that with OpenSearch Serverless or S3 Vectors the index is created automatically on first document ingestion; with a Bedrock Knowledge Base the documents go into the deployment's one Knowledge Base, each with a metadata file, and retrieval filters to the use case's index name
   - To share another use case's index (`knowledgeIndexName` naming it), both must have the same `allowedGroups`: the registry refuses otherwise, so that one group's callers can't read documents meant for another. Check the other use case's groups first
7. If the use case should use a different backend from the deployment's, add `"vectorStoreBackend": "s3vectors"` or `"bedrock-kb"`; the registry rejects one the deployment didn't create (see "Per-use-case backends" in `docs/configuration.md`)
8. Offer `suggestedQuestions` (up to 4) for chat apps, and set `"userFacing": false` for a use case people don't ask directly, such as a pipeline step that rewrites an earlier step's answer
9. Leave `modelId` and `fallbackModelId` out to use the deployment's default models. When the use case needs its own, each must be in the deployment's `allowedModelIds` (when that's set); the registry refuses any other with `400`. A `simple-rag` use case can instead name one of the deployment's prompt routers as `"modelId": "prompt-router:<name>"` (never as `fallbackModelId`)
10. Set the judge, human review and cache to suit the runtime, from "Which settings to use" in `docs/guides/building-use-cases.md`. They're all on by default, which suits `simple-rag` answering from documents. An agent (`strands` or `managed-agent`) that uses tools, live data or the model's own knowledge needs `"enableLlmJudge": false`: the judge only counts the documents it retrieved as grounding, so it scores every other answer low and sends it to human review. So does a pipeline with such an agent as a step. Turn the cache off too (`"enableSemanticCache": false`) when answers depend on live data, such as bookings or stock levels, or the user's own records
11. For a simple-rag use case, offer a golden dataset so the nightly evaluation scores it (the `/golden-dataset` skill); without one it isn't evaluated
12. Use only fields listed in the registry table in `docs/api-reference.md`: the registry refuses an unknown or misspelt field, a wrong type or an out-of-range value with `400`. Numbers and booleans go unquoted

Registering needs a token for a user in an administrator group (`adminGroups`, `admins` by default); anyone else gets `403`. Mention that the admin console (`src/frontend/hitl-review`, Use cases tab) does the same with a form and drop-downs.

## Key files to reference

- `src/services/use-case-registry/src/handler.py` — validation rules and schema
- `src/infra/lib/stacks/use-cases.ts` and `docs/examples/README.md` — the example use cases, at least one per runtime
- `src/services/runtimes/` — runtime-specific requirements

Use cases are registered at runtime — they are **not** defined in `src/infra/config/env.*.json`.

## Runtime-specific requirements to flag

managed-agent: the deployment must have `managedAgentRuntime` on, or the registry refuses it; Gateway target names in `allowedTools` can be at most 51 characters
strands: strandsAgentFunctionName (the agent Lambda) is optional — set it to run the use case in that Lambda, leave it out to run it in the shared AgentCore Runtime container. The Lambda's name must start with `<appName>-strands-`: the platform can't invoke any other
pipeline needs: pipeline — a non-empty list of steps, each `{stepId, useCaseId, description}`. Ask me for the steps in order. Every step's useCaseId must be an already-registered, active, non-pipeline use case (no nesting). The field is named `pipeline`, not `steps`.

## Output format

Provide:
1. The JSON body for POST /registry
2. The curl command, on one line with `-H "Content-Type: application/json"`, using `${API}` and `${TOKEN}` from the README's step 6
3. The s3 cp command to upload documents (if simple-rag), and mention they can also be uploaded from the admin console (the use case's Documents screen)
4. Any CDK changes needed (usually none — registry is runtime)
