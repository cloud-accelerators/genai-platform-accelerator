---
name: test-prompt
description: Test a Bedrock Prompt Management prompt version through the full pipeline via a staging use case before promoting it to a live use case. Use when changing or rolling out a use case's prompt.
---

Test a Bedrock Prompt Management prompt version before promoting it to a live use case.

## What to ask for

Provide any of:
- A prompt ID: `/test-prompt ABCDEF1234`
- A prompt ID and version: `/test-prompt ABCDEF1234 version=2`
- A use case ID to test its current prompt: `/test-prompt useCaseId=hr-assistant`
- Test queries to run: `/test-prompt ABCDEF1234 queries="What is the leave policy? | What are working hours?"`

## What this command does

1. Resolves the prompt ID and version (from the argument, or by looking up the use case registry)
2. Fetches the prompt template from Bedrock Prompt Management
3. Shows the rendered template with standard Accelerator variables substituted (using realistic test values)
4. Generates a `curl` command to invoke the full query pipeline against a test query using the specified prompt version — without changing the live registry
5. If golden dataset queries are available for the use case, generates the command to run evaluation against the specific prompt version

## How to test without affecting production

To test a new prompt version before updating the live registry:

**Option A — Direct Bedrock invocation (prompt only, no RAG or judge):**
```bash
aws bedrock-agent get-prompt \
  --prompt-identifier {PROMPT_ID} \
  --prompt-version {VERSION}
```

**Option B — Full pipeline test via a staging use case:**
Register a staging variant of the use case pointing to the new prompt version:
```bash
curl -X POST https://{API_ENDPOINT}/registry \
  -H "Authorization: Bearer {TOKEN}" \
  -d '{
    "useCaseId": "hr-assistant-staging",
    "runtime": "simple-rag",
    "allowedGroups": ["*"],
    "promptId": "{PROMPT_ID}",
    "promptVersion": "2",
    "knowledgeIndexName": "hr-assistant",
    "judgeGroundingMode": "grounded",
    "judgeConfidenceThreshold": 4
  }'
```
Then run your test queries against `hr-assistant-staging`. When satisfied, update the live use case:
```bash
curl -X PUT https://{API_ENDPOINT}/registry/hr-assistant \
  -H "Authorization: Bearer {TOKEN}" \
  -d '{"promptId": "{PROMPT_ID}", "promptVersion": "2"}'
```
Delete the staging entry when done:
```bash
curl -X DELETE https://{API_ENDPOINT}/registry/hr-assistant-staging \
  -H "Authorization: Bearer {TOKEN}"
```

**Option C — Golden dataset scoring of the new version:**
The evaluation Lambda can't switch prompt versions, and if a dataset row has no `answer` it generates one without the use case's prompt. So run the golden questions against `hr-assistant-staging` (Option B), put each response in the row's `answer` field, upload the file to the `goldenDatasetS3Key` location and invoke `genai-accelerator-evaluation` — see the `golden-dataset` skill. Restore the original dataset afterwards so the nightly run isn't scoring staging answers.

## Interpreting results

When reviewing prompt test output, check:

| Signal | What it means |
|---|---|
| Judge score drops from v1 to v2 | The new prompt produces answers that are harder to verify against source chunks |
| More HITL escalations on test queries | Confidence threshold is too high for the new prompt style, or the prompt is less precise |
| Sources unchanged but answer quality improves | Good — the prompt is guiding the model better without changing retrieval |
| Sources change significantly | The prompt is influencing RAG retrieval (via query reformulation) — verify this is intentional |

## Promoting a prompt version

Once satisfied with a new version, update the live registry without redeploying CDK:
```bash
curl -X PUT https://{API_ENDPOINT}/registry/{USE_CASE_ID} \
  -H "Authorization: Bearer {TOKEN}" \
  -d '{"promptId": "{PROMPT_ID}", "promptVersion": "{NEW_VERSION}"}'
```

The 5-minute cache in `resolve_prompt()` means the new version is live within 5 minutes of the registry update — no Lambda redeployment required.
