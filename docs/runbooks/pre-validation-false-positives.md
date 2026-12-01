# Runbook: Pre-Validation False Positives

## What this is

Before any AI model sees a question, the runtime router sends it to the `<appName>-pre-validation` Lambda for quick checks. A question that fails one is refused with `400` and a short message, before it costs anything. The checks, in order:

| Check | Refused when | Message the user gets |
|---|---|---|
| Length | Shorter than 3 characters, or longer than 10,000 | "Query is too short." / "Query exceeds maximum length." |
| Language (Amazon Comprehend) | Comprehend is more than 80% sure the question is in a language other than English, German, French, Spanish, Italian, Dutch or Portuguese | "This service currently supports English and major European languages." |
| Personal data (Amazon Comprehend) | Comprehend is more than 90% sure that any part of the question contains a card number, a US Social Security number or a passport number | "Your query contains sensitive personal information. Please remove it and try again." |

The lists and thresholds are in the handler's code (`src/services/pre-validation/src/handler.py`), not settings: changing them means changing the code and deploying the Orchestration stack. There are two settings: `enablePreValidation` turns all the checks on or off for the deployment, and `enableHighRiskPiiCheck` turns the personal data check on or off.

The same Lambda has an image check (Amazon Rekognition), but no request can carry an image yet, so it never runs.

---

## Identifying a pre-validation block

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

The user sees `400` with one of the messages above. The router counts each refusal in the `PreValidationRejected` metric. The Lambda logs the language and personal data refusals (replace the prefix if your `appName` isn't the default):

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-pre-validation \
  --filter-pattern '?language_rejected ?pii_detected' \
  --start-time $(( ($(date +%s) - 7200) * 1000 )) \
  --query "events[].message" --output text
```

`language_rejected` records the language Comprehend detected; `pii_detected` records which kinds of personal data it found, never the values.

---

## Language false positives

Comprehend judges the language from the question's first 300 characters. Short questions full of acronyms, product names or code can be detected as another language, such as "KPI EBITDA Q4?".

**Fixes, quickest first:**

1. **Ask users to write a full sentence.** A question in ordinary language is detected reliably.
2. **Add the language,** if your users genuinely ask in it: add its code to `supported` in `validate_text()` and deploy the Orchestration stack.
3. **Turn pre-validation off** for the deployment ([below](#turning-pre-validation-off)), if your users ask in many languages and the check adds nothing.

---

## Personal data false positives

Only three kinds of personal data are refused, and only when Comprehend is over 90% sure, so false positives are rare: usually a long number that looks like a card number, such as an order or account number with the same length.

**Fixes:**

1. **Ask users to leave the number out,** or to write it with spaces or dashes in the middle.
2. **Change the check** in `validate_text()`: remove a type from the list or raise its threshold, then deploy the Orchestration stack. Bear in mind the check exists so these numbers never reach the model, the audit records or the conversation history.

---

## Turning pre-validation off

Set `enablePreValidation` to `false`. It takes effect within about 15 seconds in AppConfig, or on the next deploy in `env.<env>.json` ([configuration](../configuration.md#quality-and-hitl)). A deploy that changes any AppConfig setting in `env.<env>.json` writes them all back, so change both if it should last ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)).

With it off, questions go straight to the use case, and the router counts them in `PreValidationSkipped`. The guardrail still checks every question and answer.

---

## Turning off only the personal data check

Set `enableHighRiskPiiCheck` to `false` in `env.<env>.json` and deploy the Orchestration stack. It can't be changed in AppConfig. The length and language checks stay on. This saves Comprehend's charge for finding personal data in each question, and the time that takes.

**Know the risk before turning it off, even if the guardrail handles these numbers:**

- **This check runs before the question is stored or looked up in the cache.** The guardrail runs later, when a model is called, and only checks what the model is sent. It doesn't stop the platform storing the question, such as in the conversation, the audit record or the cache.
- **`enablePiiScrubbing` doesn't replace it.** It only scrubs the question and answer in the audit record, not conversations, the cache or anything else.

So only turn it off if you accept these numbers being stored.

---

## Testing pre-validation in isolation

Invoke the Lambda directly with the question that was refused:

```bash
aws lambda invoke \
  --function-name ${APP}-pre-validation \
  --cli-binary-format raw-in-base64-out \
  --payload '{"query": "What is our EBITDA target for Q4?"}' \
  pre-val-result.json && cat pre-val-result.json
```

A passing question returns `{"valid": true}`. A refused one returns `{"valid": false, "reason": "...", "message": "..."}`, where `reason` is `too_short`, `too_long`, `unsupported_language` or `pii_detected`.
