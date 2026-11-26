# Runbook: Semantic Cache Invalidation

## What this is

The semantic cache (`<appName>-semantic-cache` DynamoDB table) stores validated answers keyed by a hash of `{namespace}:{query}` with an embedding similarity check on retrieval. Answers are scoped per use case namespace — the HR assistant cache doesn't affect contract review.

The cache is permanent — there is no TTL. A cached answer remains until explicitly removed. This means stale answers can be served to users after a knowledge base update.

---

## When to invalidate

- After uploading new or corrected documents to the knowledge base
- After updating a use case system prompt
- After a HITL correction has been approved (the corrected answer is indexed in the vector store but the old cached answer may still be served)
- After changing `embeddingModelId` (all cache entries become invalid — their embeddings are incompatible with new query embeddings)

---

## Checking what's cached

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

Count cached entries per use case namespace:

```bash
aws dynamodb scan \
  --table-name ${APP}-semantic-cache \
  --projection-expression "cacheKey, useCaseId, #q, cachedAt" \
  --expression-attribute-names '{"#q": "query"}' \
  | jq '.Items | group_by(.useCaseId.S) | map({namespace: .[0].useCaseId.S, count: length})'
```

View specific cached entries for a use case:

```bash
aws dynamodb scan \
  --table-name ${APP}-semantic-cache \
  --filter-expression "useCaseId = :uid" \
  --expression-attribute-values '{":uid": {"S": "policy-assistant"}}' \
  --projection-expression "cacheKey, #q, cachedAt" \
  --expression-attribute-names '{"#q": "query"}'
```

---

## Invalidating cache for a specific use case

There is no single-command namespace clear — DynamoDB requires deleting items individually. Use this script:

```bash
USE_CASE_ID="policy-assistant"
TABLE="${APP}-semantic-cache"
```

Get all cache keys for the use case:

```bash
KEYS=$(aws dynamodb scan \
  --table-name ${TABLE} \
  --filter-expression "useCaseId = :uid" \
  --expression-attribute-values "{\":uid\":{\"S\":\"${USE_CASE_ID}\"}}" \
  --projection-expression "cacheKey" \
  | jq -r '.Items[].cacheKey.S')
```

Delete each item:

```bash
for key in ${KEYS}; do
  aws dynamodb delete-item \
    --table-name ${TABLE} \
    --key "{\"cacheKey\":{\"S\":\"${key}\"}}"
  echo "Deleted: ${key}"
done
```

---

## Invalidating the entire cache

```bash
TABLE="${APP}-semantic-cache"

KEYS=$(aws dynamodb scan \
  --table-name ${TABLE} \
  --projection-expression "cacheKey" \
  | jq -r '.Items[].cacheKey.S')

for key in ${KEYS}; do
  aws dynamodb delete-item \
    --table-name ${TABLE} \
    --key "{\"cacheKey\":{\"S\":\"${key}\"}}"
done

echo "Cache cleared"
```

For very large caches (> 1,000 items), use AWS CLI's batch-write-item with 25-item batches, or temporarily disable the cache while the table is recreated.

---

## Disabling the cache temporarily

To prevent the cache from serving stale answers during a knowledge base update, disable it via AppConfig without a CDK deploy:

1. Go to **AWS AppConfig → Applications → your `appName` → Configuration profiles → circuit-breakers**
2. Set `enableSemanticCache: false`
3. Deploy the new configuration

The circuit breaker Lambda picks this up within 15 seconds. Re-enable once the knowledge base update and cache invalidation are complete. A deploy that changes any of the AppConfig settings in `env.<env>.json` writes all of them back to AppConfig, undoing this change ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)), which here turns the cache back on.

Alternatively, disable for a specific use case via the registry (no AppConfig change needed):

```bash
curl -X PUT https://{API_ENDPOINT}/registry/policy-assistant \
  -H "Authorization: Bearer {TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"enableSemanticCache": false}'
```

---

## Cache not being used (zero hit rate)

If the cache exists but is never being hit, likely causes:

| Cause | Check | Fix |
|---|---|---|
| `similarityThreshold` too high | Check config — default 0.92, legal use cases may be set at 0.97+ | Lower threshold for general use cases |
| Follow-up questions exempt | Expected — the cache is skipped once the conversation has turns (a cached answer counts as one) | No action needed |
| Embeddings incompatible | `embeddingModelId` changed since cache was populated | Clear cache and re-populate |
| Use case has `enableSemanticCache: false` | Check registry entry for the use case | Update registry entry |
