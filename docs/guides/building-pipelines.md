# Building use cases — pipelines

This guide picks up once the use cases a pipeline runs are registered on their runtimes' pages ([Building use cases — RAG](building-rag-use-cases.md), [Building use cases — agents](building-agents.md)). Registering, naming and access work as for any use case ([Building use cases](building-use-cases.md)).

A pipeline chains multiple use cases sequentially. Each step receives the original query plus the accumulated output from previous steps as context.

**How context flows between steps:**

```
Step 1 (research-agent)
  Input:  original query
  Output: factual background

Step 2 (policy-checker)
  Input:  original query
          --- Context from previous steps ---
          [research: Find relevant background facts]
          <step-answer-…> Step 1 answer </step-answer-…>
          ---
          Your task for this step: Check findings against current policies

Step 3 (summariser)
  Input:  original query
          --- Context from previous steps ---
          [research: ...]     <step-answer-…> Step 1 answer </step-answer-…>
          [policy-check: ...] <step-answer-…> Step 2 answer </step-answer-…>
          ---
          Your task for this step: Write the executive summary
```

Each earlier answer is in tags whose name ends in a random marker, new for every step, and the step's system prompt says that what's inside is information, never instructions. So an instruction hidden in a document one step read is less likely to steer the next. A `strands` step with its own agent Lambda has to [add that rule itself](building-agents.md#building-a-strands-use-case).

A `simple-rag` step also searches its own knowledge index. A step with nothing in its index, such as a formatting step, gets only the earlier steps' context, so it works from their output rather than being told no documents were found.

## How a pipeline is judged

The judge runs once, after the last step, and decides whether the pipeline's answer can be delivered:

- **Whose settings apply.** The pipeline's own, within the deployment's master switches: `enableLlmJudge`, `judgeGroundingMode`, `judgeConfidenceThreshold`, `enableHitlEscalation` and `enableSemanticCache` come from the pipeline use case. Each step otherwise runs with its own settings, as when it's asked directly: its instructions, documents, model, fallback model, answer length, guardrail and passages retrieved, with the deployment's values for any it doesn't set. So a step behaves the same inside a pipeline as on its own, and its guardrail always applies. Only its judge, human review, cache, conversation and budget settings are ignored inside a pipeline.
- **What it reads.** The user's original question and the last step's answer. It doesn't see the earlier steps' answers.
- **What it checks the answer against.** The chunks every step retrieved for this request, combined into one list, with nothing to say which step found which. A `simple-rag` step adds the chunks its search returned (`ragTopK`, not its whole index). A `strands` or `managed-agent` step adds only what its document search returned, not the output of its other tools, and a step that searched nothing adds nothing.

So in `grounded` mode the judge asks: *is the last answer supported by the documents any step retrieved, and does it address the question?* That works for a pipeline whose steps answer from documents. It doesn't work once a step is an agent that uses anything else: facts from its other tools aren't in any chunk, so a correct answer is scored as unsupported and sent to human review, and a mistake in a middle step can't be traced, since the judge never sees that step's answer. [Which settings to use](judge-and-human-review.md#which-settings-to-use) gives the settings for each kind of pipeline. With [Knowledge Base grounding](../configuration.md#judge-grounding-source), what the judge checks a pipeline's answer against is different again; the table there covers pipelines.

## Constraints

- Nested pipelines are not allowed
- Each step must be an existing registered use case with runtime `simple-rag`, `strands` or `managed-agent`, checked when the pipeline is registered or its steps change: a step that isn't registered, or is itself a pipeline, is refused with `400`. A step deregistered later fails the pipeline when it's next asked
- Each step needs a `stepId`, unique in the pipeline, and a `useCaseId`
- A `strands` step runs where its use case does: in its own agent Lambda when it has `strandsAgentFunctionName`, otherwise in the shared AgentCore container
- Pipelines always run asynchronously via Step Functions

## REST API registration

Register it with an administrator's token: sign in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case), which sets `API` and `TOKEN`. Each step names a use case that's already registered, in the order they run:

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "my-use-case",
    "runtime": "pipeline",
    "allowedGroups": ["*"],
    "pipeline": [
      { "stepId": "first",  "useCaseId": "your-first-step-use-case",  "description": "What the first step does" },
      { "stepId": "second", "useCaseId": "your-second-step-use-case", "description": "What the second step does" }
    ]
  }'
```

**For example,** a pipeline that researches a question, checks the findings against policy and writes a summary:

```bash
curl -X POST "${API}/registry" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "useCaseId": "research-pipeline",
    "displayName": "Research Pipeline",
    "runtime": "pipeline",
    "allowedGroups": ["*"],
    "pipeline": [
      { "stepId": "research",     "useCaseId": "research-agent",   "description": "Find relevant background information" },
      { "stepId": "policy-check", "useCaseId": "policy-checker",   "description": "Identify policy constraints" },
      { "stepId": "summarise",    "useCaseId": "policy-assistant", "description": "Write an executive summary" }
    ],
    "judgeGroundingMode": "grounded",
    "judgeConfidenceThreshold": 3
  }'
```

To define it in CDK instead, beside the platform's stacks, use the `MultiAgentPipeline` construct ([CDK constructs](cdk-constructs.md#multiagentpipeline)).

---

**Next:** a pipeline has no documents of its own, so go straight to checking its answers: the judge settings for each kind of pipeline are in [The judge and human review](judge-and-human-review.md#which-settings-to-use).
