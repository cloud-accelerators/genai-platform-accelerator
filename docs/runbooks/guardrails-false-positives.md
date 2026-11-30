# Runbook: Guardrails False Positives

## What this is

Bedrock Guardrails sit between the platform and the Bedrock model. They can block a request before it reaches the model (input filtering) or block the response before it reaches the user (output filtering). When a guardrail blocks a legitimate query, the user receives a generic refusal with no explanation of why.

Four guardrail mechanisms are configured in `AcceleratorConfig.guardrail`:
- **Topic denial** — blocks queries on denied topics (e.g. "legal advice", "medical diagnosis")
- **PII blocking** — blocks requests containing certain PII types (e.g. credit card numbers)
- **PII anonymisation** — replaces PII in user questions with placeholders such as `{EMAIL}` before they reach the model. Answers aren't anonymised, because they come from your own documents
- **Grounding checks** — blocks responses not grounded in the retrieved context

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
