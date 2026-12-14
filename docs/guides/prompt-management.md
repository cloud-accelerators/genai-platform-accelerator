# Prompt management

This guide picks up once you've written a use case's instructions ([Building use cases — RAG](building-rag-use-cases.md#1-write-its-instructions)), and covers keeping them in Bedrock Prompt Management instead of in the registry's `systemPrompt`. The examples use a use case called `policy-assistant`; they aren't part of the platform.

| Approach | Best for |
|---|---|
| Bedrock Prompt Management (`promptId` + `promptVersion`) | Production — versioned, testable, updateable without any code or infrastructure change |
| Inline `systemPrompt` | Getting started, simple prompts, no versioning needed |

## CDK-managed prompts

```typescript
import { AcceleratorPrompt, SimpleRagUseCase } from "../constructs";

const policyPrompt = new AcceleratorPrompt(this, "PolicySystemPrompt", {
  name: names.name("policy-assistant"),
  templateText: [
    "You are an HR policy assistant.",
    "Answer ONLY from the provided HR policy documents.",
    "Today is {{date}}. Responding to: {{userName}}.",
  ].join("\n"),
  inputVariables: ["useCaseId", "date", "userName"],
  tags: props.tags,
});

new SimpleRagUseCase(this, "PolicyAssistant", {
  useCaseId:     "policy-assistant",
  promptId:      policyPrompt.promptId,
  promptVersion: policyPrompt.promptVersion,
  ...
});
```

To publish version 2:
```typescript
const v2 = new AcceleratorPromptVersion(this, "PolicyPromptV2", {
  promptArn:   policyPrompt.promptArn,
  description: "v2 — added language instruction",
});
// Then update the live registry (no infrastructure redeploy needed):
// PUT /registry/policy-assistant  { "promptVersion": v2.promptVersion }
```

## Standard prompt variables

| Variable | Value |
|---|---|
| `{{date}}` | Today's date (YYYY-MM-DD UTC) |
| `{{language}}` | BCP-47 language code detected by Comprehend |
| `{{promptId}}` | The prompt's ID |
| `{{promptVersion}}` | The prompt version in use |
| `{{sessionId}}` | Conversation session ID |
| `{{useCaseId}}` | Use case ID (e.g. `policy-assistant`) |
| `{{userName}}` | Authenticated user's sub / IAM principal ID |

## Testing a prompt version before promoting

1. Edit the prompt in the Bedrock console (or update `templateText` in CDK and redeploy)
2. Publish the new version
3. Register a staging clone: `useCaseId: "policy-assistant-staging"`, same `knowledgeIndexName`, new `promptVersion`
4. Run test queries against staging; compare judge scores and sources
5. When satisfied: `PUT /registry/policy-assistant { "promptVersion": "2" }`
6. Delete the staging entry

The 5-minute `resolve_prompt()` cache means the live use case picks up the new version within 5 minutes — no Lambda or CDK redeployment needed. Use `/test-prompt` in Claude Code to generate these commands automatically.

---

**Next:** to limit how many tokens a use case, a user or the deployment uses in a day, [Cost budgets](cost-budgets.md).
