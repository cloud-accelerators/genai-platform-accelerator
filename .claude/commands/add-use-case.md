Add a new use case to the Accelerator registry.

## What to do

1. Ask me for: useCaseId, name, description, runtime (simple-rag / bedrock-agent / strands / pipeline), and any overrides needed
2. Validate the runtime choice against the use case requirements:
   - simple-rag: single retrieval + generation, document Q&A, policy lookup
   - bedrock-agent: multi-step workflows with defined action groups, API calls
   - strands: flexible reasoning, tool-heavy tasks, iterative research
   - pipeline: sequential stages that build on each other (research → analysis → summary), chaining existing use cases
3. Generate the registry entry JSON
4. Generate the curl command to register it
5. If runtime is simple-rag, suggest an appropriate systemPrompt
6. If a new OpenSearch index is needed (knowledgeIndexName different from existing ones), note that the index will be auto-created on first document ingestion

## Key files to reference

- `services/use-case-registry/src/handler.py` — validation rules and schema
- `infra/config/env.example.json` — example use case definitions
- `services/runtimes/` — runtime-specific requirements

## Runtime-specific requirements to flag

bedrock-agent needs: bedrockAgentId + bedrockAgentAliasId (get from AWS console after creating the agent)
strands needs: strandsAgentFunctionName (Lambda function name of the Strands agent)
pipeline needs: pipeline — a non-empty list of steps, each `{stepId, useCaseId, description}`. Ask me for the steps in order. Every step's useCaseId must be an already-registered, active, non-pipeline use case (no nesting). The field is named `pipeline`, not `steps`.

## Output format

Provide:
1. The JSON body for POST /registry
2. The curl command
3. The s3 cp command to upload documents (if simple-rag)
4. Any CDK changes needed (usually none — registry is runtime)
