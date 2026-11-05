# Runbook: Pre-Validation False Positives

## What this is

Every request passes through `genai-accelerator-pre-validation` before reaching the runtime router. Two AWS services are used:

- **Amazon Rekognition** — checks image content in multimodal requests (not applicable to text-only queries)
- **Amazon Comprehend** — detects the query's dominant language and sentiment

If either check fails its threshold, the request is rejected before any Bedrock call is made. The user receives a rejection with no detail about why.

For most deployments running text-only queries in a single language, Comprehend false positives are the main concern.

---

## Identifying a pre-validation block

Check Lambda logs:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/genai-accelerator-pre-validation \
  --filter-pattern "validation_failed" \
  --start-time $(( ($(date +%s) - 7200) * 1000 )) \
  | jq '.events[].message | fromjson'
```

The log entry includes `reason`, which will indicate which check failed:
- `language_not_supported` — Comprehend detected a language other than the configured list
- `sentiment_rejected` — query sentiment fell outside acceptable bounds
- `image_content_unsafe` — Rekognition flagged image content (multimodal only)

---

## Language detection false positives

Comprehend detects the dominant language of the query. If a query contains significant technical terminology, proper nouns, or mixed-language content, the detection may be unreliable.

**Common scenario:** a query like `"What does the KPI for EBITDA mean?"` may detect as a non-English language due to the acronyms.

**Fix options:**

1. **Expand the supported language list** in the pre-validation Lambda environment:
   ```bash
   aws lambda update-function-configuration \
     --function-name genai-accelerator-pre-validation \
     --environment Variables='{
       "SUPPORTED_LANGUAGES": "en,fr,de",
       ...existing vars...
     }'
   ```

2. **Raise the confidence threshold** so low-confidence language detections are treated as acceptable rather than as mismatches. Check the handler code for the `LANGUAGE_CONFIDENCE_THRESHOLD` environment variable.

3. **Disable language checking** entirely if your user base is multilingual and language validation adds no value:
   - Set `LANGUAGE_CHECK_ENABLED=false` in the Lambda environment via the AWS console
   - This does not require a CDK redeploy

---

## Sentiment false positives

If sentiment checking is enabled, highly negative sentiment may be rejected (e.g. a query about a workplace grievance, a complaint-handling use case, or any query using words like "terrible" or "wrong").

**Fix:** disable sentiment rejection if the use case legitimately handles negative-sentiment queries. Check the handler for `SENTIMENT_REJECTION_ENABLED` environment variable and set to `false`.

If sentiment rejection is genuinely needed (e.g. to block hostile queries in a consumer-facing tool), tune the threshold rather than disabling:
```bash
aws lambda update-function-configuration \
  --function-name genai-accelerator-pre-validation \
  --environment Variables='{
    "SENTIMENT_REJECTION_THRESHOLD": "0.95",
    ...
  }'
```

A threshold of 0.95 only rejects queries where Comprehend is highly confident the sentiment is negative — reducing false positives from ambiguous queries.

---

## Testing pre-validation in isolation

Invoke the Lambda directly to test a specific query:

```bash
aws lambda invoke \
  --function-name genai-accelerator-pre-validation \
  --payload '{
    "query": "What is our EBITDA target for Q4?",
    "userId": "test-user",
    "useCaseId": "hr-assistant"
  }' \
  /tmp/pre-val-result.json && cat /tmp/pre-val-result.json
```

A passing response returns `{"valid": true}`. A failing response returns `{"valid": false, "reason": "..."}`.

---

## Rekognition false positives (multimodal)

If the platform is processing images and Rekognition is flagging legitimate content:

1. Check the Rekognition moderation labels that triggered the block — these are logged in the Lambda CloudWatch logs
2. Adjust the `REKOGNITION_CONFIDENCE_THRESHOLD` environment variable (default 80) — raising it reduces false positives at the cost of potentially missing genuinely unsafe content
3. For specific label categories that are inappropriate for your use case (e.g. "Rude Gestures" for a document-processing tool), add them to a `REKOGNITION_IGNORED_CATEGORIES` list in the handler environment
