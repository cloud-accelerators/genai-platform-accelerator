---
name: test-prompt
description: Test a Bedrock Prompt Management prompt version through the full pipeline via a staging use case before promoting it to a live use case. Use when changing or rolling out a use case's prompt.
---

Test a Bedrock Prompt Management prompt version before promoting it to a live use case.

## What to ask for

Provide any of:
- A prompt ID: `/test-prompt ABCDEF1234`
- A prompt ID and version: `/test-prompt ABCDEF1234 version=2`
- A use case ID to test its current prompt: `/test-prompt useCaseId=policy-assistant`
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
Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Sign in as an administrator (step 6 of `docs/getting-started.md` sets `API` and `TOKEN`; registering needs a user in an `adminGroups` group), and set the prompt:
```bash
export PROMPT_ID=ABCDEF1234 PROMPT_VERSION=2
```
Register a staging variant of the use case pointing to the new prompt version. It searches the live use case's index, so give it the live use case's `allowedGroups` (`["*"]` here): the registry refuses to share an index between use cases that different groups may ask. `"userFacing": false` keeps it out of the chat apps' lists:
```bash
curl -X POST "${API}/registry" -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" -d "{\"useCaseId\": \"policy-assistant-staging\", \"runtime\": \"simple-rag\", \"allowedGroups\": [\"*\"], \"userFacing\": false, \"promptId\": \"${PROMPT_ID}\", \"promptVersion\": \"${PROMPT_VERSION}\", \"knowledgeIndexName\": \"policy-assistant\", \"judgeGroundingMode\": \"grounded\", \"judgeConfidenceThreshold\": 4}"
```
Then run your test queries against `policy-assistant-staging`.

**Option C — Golden dataset scoring of the new version:**
The evaluation asks a use case its golden questions with that use case's own prompt, so score the staging use case from Option B against the live one's dataset and compare. Each question costs Bedrock tokens, twice over here:
```bash
aws s3 cp s3://${APP}-knowledge-${ACCOUNT}-${REGION}/eval/policy-assistant/golden-dataset.jsonl s3://${APP}-knowledge-${ACCOUNT}-${REGION}/eval/policy-assistant-staging/golden-dataset.jsonl
```
```bash
aws lambda invoke --cli-read-timeout 900 --function-name ${APP}-model-eval --cli-binary-format raw-in-base64-out --payload '{"useCaseId": "policy-assistant-staging"}' staging.json
```
```bash
aws lambda invoke --cli-read-timeout 900 --function-name ${APP}-model-eval --cli-binary-format raw-in-base64-out --payload '{"useCaseId": "policy-assistant"}' live.json
```
Compare `ragasScores` in the two files (see the `golden-dataset` skill).

**Promote, then clean up.** When satisfied, update the live use case:
```bash
curl -X PUT "${API}/registry/policy-assistant" -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" -d "{\"promptId\": \"${PROMPT_ID}\", \"promptVersion\": \"${PROMPT_VERSION}\"}"
```
Remove the staging use case. `DELETE` only deregisters it; the second call deletes it for good, with its conversations, reviews, cached answers and its copy of the golden dataset. It has no documents of its own, so the live use case's documents and the shared index stay:
```bash
curl -X DELETE "${API}/registry/policy-assistant-staging" -H "Authorization: Bearer ${TOKEN}"
```
```bash
curl -X POST "${API}/registry/policy-assistant-staging/deletion" -H "Authorization: Bearer ${TOKEN}"
```

## Interpreting results

When reviewing prompt test output, check:

| Signal | What it means |
|---|---|
| Judge score drops from v1 to v2 | The new prompt produces answers that are harder to verify against source chunks |
| More HITL escalations on test queries | Confidence threshold is too high for the new prompt style, or the prompt is less precise |
| Sources change | The prompt doesn't affect retrieval (simple-rag searches with the question as asked), so the index changed between runs, such as documents uploaded; compare runs made close together |
| Sources unchanged but answer quality improves | Good — the prompt is guiding the model better without changing retrieval |

## Promoting a prompt version

Once satisfied with a new version, update the live registry without redeploying CDK:
```bash
export USE_CASE_ID=policy-assistant
```
```bash
curl -X PUT "${API}/registry/${USE_CASE_ID}" -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" -d "{\"promptId\": \"${PROMPT_ID}\", \"promptVersion\": \"${PROMPT_VERSION}\"}"
```

`resolve_prompt()` caches each prompt version for 5 minutes in a warm Lambda, but a new version has its own cache key, so it's used from the next question — no Lambda redeployment required. The admin console's Use cases tab can make the same change.
