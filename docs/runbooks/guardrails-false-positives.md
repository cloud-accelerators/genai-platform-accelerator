# Runbook: Guardrails False Positives

## What this is

Bedrock Guardrails sit between the platform and the Bedrock model. They can block a request before it reaches the model (input filtering) or block the response before it reaches the user (output filtering). When a guardrail blocks a legitimate query, the user receives a generic refusal with no explanation of why.

The guardrail always has **content filters**, for sexual content, violence, hate, insults, misconduct and prompt attacks. Their strengths are set in the Security stack, not in the configuration. Prompt attacks are only checked in user messages.

Four more mechanisms are configured in `AcceleratorConfig.guardrail`:
- **Topic denial** — blocks queries on denied topics (e.g. "legal advice", "medical diagnosis")
- **PII blocking** — blocks requests containing certain PII types (e.g. credit card numbers)
- **PII anonymisation** — replaces PII in user questions with placeholders such as `{EMAIL}` before they reach the model. Answers aren't anonymised, because they come from your own documents
- **Grounding checks** — meant to block responses not grounded in the retrieved context. They don't run yet, as no runtime gives the guardrail the retrieved passages

---

## Identifying which guardrail triggered

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Guardrail block events are logged by `invoke_model` in `utils.py`. Check runtime logs:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-runtime-router \
  --filter-pattern "guardrail" \
  --start-time $(( ($(date +%s) - 7200) * 1000 )) \
  | jq '.events[].message | fromjson | select(.level == "WARNING")'
```

The log entry includes `stopReason`, which will be one of:
- `guardrail_intervened` — a content policy was triggered
- `content_filtered` — grounding check failed

To see the specific action taken, check the Bedrock Guardrails CloudWatch metrics in the AWS console under **Amazon Bedrock → Guardrails → {your guardrail} → Metrics**.

---

## Topic denial false positives

A legitimate query is being matched to a denied topic.

**Diagnosis:** check `guardrail.deniedTopics` in your config. Topics use semantic matching — a query about "employment contracts" may match a "legal advice" denial unintentionally.

**Fix options:**

1. **Narrow the topic definition** — update the topic description in Bedrock Guardrails console to be more specific. Topic descriptions guide the semantic matching.

2. **Remove the topic** — if the denied topic is not relevant to this deployment:
   ```json
   "guardrail": {
     "deniedTopics": ["medical diagnosis", "financial advice"]
   }
   ```
   Then redeploy: `cd src/infra && npx cdk deploy ${STACK}Security-${ENV} --context env=${ENV}`

3. **Use a per-use-case guardrail override** — register a different guardrail ID for the affected use case, with the topic removed:
   ```bash
   curl -X PUT https://{API_ENDPOINT}/registry/{useCaseId} \
     -H "Authorization: Bearer {TOKEN}" \
     -d '{"guardrailId": "alternative-guardrail-id"}'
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

**A known case:** the default `SEXUAL` filter (`HIGH`, Classic tier) can block a harmless answer that says a person was added to an account or booking and calls them an "adult". Checked as answers on dev on 30-11-2026 (eu-west-1):

- "*(name)* has been added to your account as an adult traveller" was blocked for all 20 made-up names tried, at medium confidence for 19 and low for one. Four other sentences with "adult", about a library member, an insurance dependant, a museum ticket and a course, were allowed for all 20. Names made no difference to what was blocked in those sentences, but in a longer answer near the limit, changing the name did.
- With one made-up name, 6 of 24 other sentences were blocked. All 6 said a person was added to an account or booking, and used "adult". The other sentences, on account changes, HR, health, sexual health and social care, were allowed, and so were some close to the blocked ones.

This is a small sample in English, so it doesn't show how often this happens in a use case. The default is unchanged: `MEDIUM` would still block the medium-confidence sentences, and `LOW` would also allow harmful content that the filter rates as low or medium confidence.

**Fix options:**

1. **Change the wording.** Find the smallest change that's allowed, then put it in the use case's instructions or the text its tools return. In a longer blocked answer, "a traveller aged 16 or over" was allowed in place of "an adult traveller".
2. **Use a guardrail of the use case's own.** Set its `guardrailId` to one with a lower strength for that filter only. Before you use it, check that harmful messages and answers for that use case are still blocked, and that it keeps the deployment's other protections. It replaces the deployment's guardrail rather than adding to it.

Don't lower the deployment's filter to allow one use case's wording: it would weaken protection for every use case that uses it.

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

- **`simple-rag`, the shared Strands container and managed agents** check only the user's messages as input. A managed agent's blocks are in the `<appName>-agent-dispatcher` logs as `managed_agent_guardrail_intervened`, with `source=INPUT` or `source=OUTPUT`. `managed_agent_guardrail_failed` means a check couldn't be made, so the request failed.
- **An agent Lambda of your own** must mark the user's messages itself: see the handler contract in [Building use cases](../guides/building-use-cases.md).

Don't mark only the newest message. Personal details in earlier ones would reach the model unhidden, and an attack in one wouldn't be caught.

---

## Grounding check false positives

**The guardrail's grounding check doesn't run yet** (`guardrail.enableGrounding` in the [configuration](../configuration.md#guardrails)), so it can't be why an answer was blocked: check the other policies. If an answer went to human review for lack of support, that was the LLM judge ([HITL Queue Management](hitl-queue-management.md)). The rest of this section only applies once the check runs.

The response is being blocked because the grounding check determined it wasn't sufficiently grounded in the retrieved context — but the response is actually correct.

**Diagnosis:** grounding checks compare the response against the retrieved chunks. If retrieval quality is low (wrong chunks fetched), the response may be correct but appear ungrounded.

**Fix sequence:**
1. Check what retrieval returns for the affected questions: the `sources` in the response, and the `inbound-rag` log for the chunks. Chunks that don't match the question mean noisy retrieval.
2. If retrieval quality is genuinely low, fix it first (chunk size, `ragTopK`, index quality).
3. If retrieval is fine but grounding is still over-triggering, the grounding threshold (currently 0.75) can be adjusted in the Bedrock Guardrails console.
4. As a last resort, disable grounding for a specific use case via a guardrail override with grounding disabled.

---

## Testing a guardrail change before deploying

Use the Bedrock console's guardrail test panel to test queries against the updated guardrail before redeploying CDK. This avoids a deploy cycle for each tuning iteration.

Always test:
- The query that was incorrectly blocked (should now pass)
- A clearly policy-violating query (should still be blocked)
- A borderline case relevant to the use case
