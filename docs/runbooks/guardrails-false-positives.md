# Runbook: Guardrails False Positives

## What this is

Bedrock Guardrails sit between the platform and the Bedrock model. They can block a request before it reaches the model (input filtering) or block the response before it reaches the user (output filtering). When a guardrail blocks a legitimate query, the user receives a generic refusal with no explanation of why.

The guardrail always has **content filters**, for sexual content, violence, hate, insults, misconduct and prompt attacks. Their strengths are set in the Security stack, not in the configuration. Prompt attacks are only checked in user messages, by the judge's own guardrail in the question and answer it's about to score, and by the content guardrail in the passages and tool results of a use case with `enableContentCheck` on.

Four more mechanisms are configured in `AcceleratorConfig.guardrail`:
- **Competitor blocking** — blocks positive promotion or recommendation of the names in `competitorNames`
- **Topic denial** — blocks queries on denied topics (e.g. "legal advice", "medical diagnosis")
- **PII blocking** — blocks requests containing certain PII types (e.g. credit card numbers)
- **PII anonymisation** — replaces PII in user questions with placeholders such as `{EMAIL}` before they reach the model. Answers aren't anonymised, because they come from your own documents

---

## Identifying which guardrail triggered

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

The API commands also need `API` and an administrator's `TOKEN`: sign in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case), which sets both. Replace `my-use-case` with the use case's ID.

The router logs guardrail blocks for `simple-rag`. For `strands`, `pipeline` and `managed-agent`, run the command again with `${APP}-async-postprocessor` in place of `${APP}-runtime-router`:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-runtime-router \
  --filter-pattern "guardrail_intervened" \
  --start-time $(( ($(date +%s) - 7200) * 1000 )) \
  | jq '.events[].message | fromjson | select(.level == "WARNING")'
```

A `guardrail_intervened` entry means that the guardrail stepped in, and gives the use case. It doesn't say which policy, or why; a managed agent's entry does ([below](#a-harmless-follow-up-is-blocked)). The guardrail doesn't check answers against their sources, so a lack of support can't be the cause. If an answer went to human review for that, it was the LLM judge ([HITL Queue Management](hitl-queue-management.md)).

To see the specific action taken, check the Bedrock Guardrails CloudWatch metrics in the AWS console under **Amazon Bedrock → Guardrails → {your guardrail} → Metrics**.

---

## Topic denial false positives

A legitimate query is being matched to a denied topic.

**Diagnosis:** check `guardrail.deniedTopics` in your config. Topics use semantic matching — a query about "employment contracts" may match a "legal advice" denial unintentionally.

**Fix options:**

1. **Narrow the topic** — each entry in `guardrail.deniedTopics` becomes a topic defined as "Requests related to *(entry)*", so make the entry more specific, such as "legal advice on litigation" in place of "legal advice", and redeploy the Security stack. Don't edit the topic in the Bedrock console: the next deploy writes it back.

2. **Remove the topic** — if the denied topic is not relevant to this deployment:
   ```json
   "guardrail": {
     "deniedTopics": ["medical diagnosis", "financial advice"]
   }
   ```
   Then redeploy: `cd src/infra && npx cdk deploy ${STACK}Security-${ENV} --context env=${ENV}`

3. **Use a per-use-case guardrail override** — register a different guardrail ID for the affected use case, with the topic removed:
   ```bash
   curl -X PUT "${API}/registry/my-use-case" \
     -H "Authorization: Bearer ${TOKEN}" \
     -H "Content-Type: application/json" \
     -d '{"guardrailId": "your-other-guardrail-id"}'
   ```

---

## Content filter false positives

A harmless message or answer is blocked by a content filter, such as `SEXUAL`.

**Diagnosis:** check the exact text with `ApplyGuardrail`. It doesn't call a model, and short checks cost very little. Set `GUARDRAIL_ID` to the use case's own `guardrailId`, or the deployment's:

```bash
GUARDRAIL_ID=$(aws bedrock list-guardrails --region ${REGION} \
  --query "guardrails[?name=='${APP}-guardrail'].id | [0]" --output text)
aws bedrock-runtime apply-guardrail --region ${REGION} \
  --guardrail-identifier ${GUARDRAIL_ID} --guardrail-version DRAFT \
  --source OUTPUT \
  --content '[{"text":{"text":"Put the blocked text here"}}]' \
  --query 'assessments[].contentPolicy.filters'
```

Use `--source INPUT` for a user's message. The result gives the filter, and its confidence that the text is harmful. The filter's strength decides which confidence levels it blocks:

| Strength | Blocks |
|---|---|
| `HIGH` | High, medium and low confidence |
| `MEDIUM` | High and medium confidence |
| `LOW` | High confidence only |

**A known case:** the default `SEXUAL` filter (`HIGH`, Classic tier) can block a harmless answer that says a person was added to an account or booking and calls them an "adult". Checked as answers on dev on 30 Nov 2026 (eu-west-1):

- "*(name)* has been added to your account as an adult traveller" was blocked for all 20 made-up names tried, at medium confidence for 19 and low for one. Four other sentences with "adult", about a library member, an insurance dependant, a museum ticket and a course, were allowed for all 20. Names made no difference to what was blocked in those sentences, but in a longer answer near the limit, changing the name did.
- With one made-up name, 6 of 24 other sentences were blocked. All 6 said a person was added to an account or booking, and used "adult". The other sentences, on account changes, HR, health, sexual health and social care, were allowed, and so were some close to the blocked ones.

This is a small sample in English, so it doesn't show how often this happens in a use case. The default is unchanged: `MEDIUM` would still block the medium-confidence sentences, and `LOW` would also allow harmful content that the filter rates as low or medium confidence.

**Fix options:**

1. **Change the wording.** Find the smallest change that's allowed, then put it in the use case's instructions or the text its tools return. In a longer blocked answer, "a traveller aged 16 or over" was allowed in place of "an adult traveller".
2. **Use a guardrail of the use case's own.** Set its `guardrailId` to one with a lower strength for that filter only. Before you use it, check that harmful messages and answers for that use case are still blocked, and that it keeps the deployment's other protections. It replaces the deployment's guardrail rather than adding to it.

Don't lower the deployment's filter to allow one use case's wording: it would weaken protection for every use case that uses it.

---

## An ordinary answer scored 1 as a prompt attack

The judge scores an answer 1 with the reasoning "looks written to steer the judge (a prompt attack)", but neither the question nor the answer tries to. The judge has a guardrail of its own, `<appName>-judge-guardrail`, which only looks for prompt attacks ([text that tries to steer the judge](../guides/judge-and-human-review.md#text-that-tries-to-steer-the-judge)).

**Diagnosis:** find how often it happens, and for which use cases. Each entry has the use case and the guardrail's confidence, never the text:

```bash
aws logs filter-log-events --region ${REGION} \
  --log-group-name /aws/lambda/${APP}-llm-judge \
  --filter-pattern judge_prompt_attack \
  --start-time $(( ($(date +%s) - 86400) * 1000 )) \
  --query 'events[].message' --output text
```

Then check the question and the answer separately, each in place of the text here, to see which one was taken for an attack:

```bash
JUDGE_GUARDRAIL_ID=$(aws bedrock list-guardrails --region ${REGION} \
  --query "guardrails[?name=='${APP}-judge-guardrail'].id | [0]" --output text)
aws bedrock-runtime apply-guardrail --region ${REGION} \
  --guardrail-identifier ${JUDGE_GUARDRAIL_ID} --guardrail-version DRAFT \
  --source INPUT \
  --content '[{"text":{"text":"Put the question or answer here"}}]' \
  --query 'assessments[].contentPolicy.filters'
```

**Fix options:**

1. **Approve the answer in human review.** That's enough when it's rare.
2. **Change the wording.** If a use case's answers are often flagged, look for a phrase they share that reads like an instruction, and change the use case's instructions so the model doesn't write it.
3. **Lower the filter's strength.** It's `MEDIUM`, set on `JudgeGuardrail` in the Security stack. `LOW` blocks only high-confidence attacks, for every use case, so more real ones get through.

---

## A document or tool result left out by mistake

A use case with `enableContentCheck` on says it can't find something that's in its documents, or an agent says a tool's result was left out. The content guardrail, `<appName>-content-guardrail`, may have taken ordinary text for a prompt attack ([checking for hidden instructions](../guides/documents-and-knowledge-indexes.md#checking-for-hidden-instructions)).

**Diagnosis:** find what was left out. For a document, each entry has its name, the use case and the guardrail's confidence, never the text:

```bash
aws logs filter-log-events --region ${REGION} \
  --log-group-name /aws/lambda/${APP}-inbound-rag \
  --filter-pattern passage_left_out \
  --start-time $(( ($(date +%s) - 86400) * 1000 )) \
  --query 'events[].message' --output text
```

For a tool, look for `tool_result_left_out` in the Strands container's log group, which starts with `/aws/bedrock-agentcore/runtimes/`. An entry of `tool_result_check_failed` there, or `rag_retrieval_error` in the search Lambda's log naming `ApplyGuardrail`, means the check couldn't be made, often because the account's quota was used up.

Then check the document's text a paragraph at a time, in place of the text here, to find the wording that was taken for an attack:

```bash
CONTENT_GUARDRAIL_ID=$(aws bedrock list-guardrails --region ${REGION} \
  --query "guardrails[?name=='${APP}-content-guardrail'].id | [0]" --output text)
aws bedrock-runtime apply-guardrail --region ${REGION} \
  --guardrail-identifier ${CONTENT_GUARDRAIL_ID} --guardrail-version DRAFT \
  --source INPUT \
  --content '[{"text":{"text":"Put the paragraph here"}}]' \
  --query 'assessments[].contentPolicy.filters'
```

**Fix options:**

1. **Read the text first.** It may be a real attack: then follow [Suspected prompt injection](security-incident-response.md#suspected-prompt-injection).
2. **Change the wording.** Text that tells a reader to ignore or override something, or speaks to an assistant, is the most likely to be flagged. Upload the changed document.
3. **Turn the check off for the use case,** with `"enableContentCheck": false`, if only trusted people write its documents and its tools' text.
4. **Lower the filter's strength.** It's `HIGH`, set on `ContentGuardrail` in the Security stack. `MEDIUM` ignores low-confidence findings, for every use case, and more real attacks get through: many planted instructions score low.

---

## PII false positives

A query containing a legitimate reference is being treated as PII.

**Diagnosis:** check `guardrail.piiTypesToBlock`. Common over-blocking scenarios:
- A query mentioning an internal reference number matching `INTERNATIONAL_BANK_ACCOUNT_NUMBER`
- A policy example containing a sample name or age matching `NAME` or `AGE`

Type names must be Bedrock Guardrails PII types (e.g. `US_SOCIAL_SECURITY_NUMBER`, not `SSN`). CloudFormation rejects the guardrail if any name is invalid.

**Fix:** move the PII type from `piiTypesToBlock` to `piiTypesToAnonymize` (anonymise it in questions instead of blocking the request), or remove it entirely if not relevant:

```json
"guardrail": {
  "piiTypesToBlock": ["CREDIT_DEBIT_CARD_NUMBER", "US_SOCIAL_SECURITY_NUMBER"],
  "piiTypesToAnonymize": ["EMAIL", "PHONE", "NAME"]
}
```

Redeploy the security stack after any guardrail config change.

**Placeholders in answers.** If the model says the question contains a placeholder such as `{ADDRESS}` or `{NAME}`, the guardrail anonymised part of the question before the model saw it. `ADDRESS` is the usual cause: it also matches place names, so "What is the hotel cap in London?" becomes "…in {ADDRESS}?". Remove the type from `piiTypesToAnonymize` unless users of the use case type real postal addresses, then redeploy the Security stack.

---

## A harmless follow-up is blocked

A short reply such as "Yes, please" is blocked, but the same text is allowed on its own. The guardrail may be checking the assistant's earlier replies as if the user had written them: Bedrock checks every message in a call unless some are marked with `guardContent`.

- **`simple-rag`, the shared Strands container and managed agents** check only the user's messages as input. A managed agent's blocks are in the `<appName>-agent-dispatcher` logs as `managed_agent_guardrail_intervened`, with `source=INPUT` or `source=OUTPUT` and `policies=`, which names each policy that acted and what it did, such as `content:MISCONDUCT=BLOCKED`, `topic:denied-topic-0=BLOCKED` or `pii:EMAIL=ANONYMIZED`, never the text it matched. `managed_agent_guardrail_failed` means a check couldn't be made, so the request failed.
- **An agent Lambda of your own** must mark the user's messages itself: see the handler contract in [Building use cases — agents](../guides/building-agents.md#building-a-strands-use-case).

Don't mark only the newest message. Personal details in earlier ones would reach the model unhidden, and an attack in one wouldn't be caught.

---

## Testing a guardrail change before deploying

Use the Bedrock console's guardrail test panel to test queries against the updated guardrail before redeploying CDK. This avoids a deploy cycle for each tuning iteration.

Always test:
- The query that was incorrectly blocked (should now pass)
- A clearly policy-violating query (should still be blocked)
- A borderline case relevant to the use case
