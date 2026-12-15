# Runbook: Semantic Cache Invalidation

## What this is

The semantic cache (`<appName>-semantic-cache` DynamoDB table) stores validated answers keyed by a hash of `{namespace}:{query}` with an embedding similarity check on retrieval. Answers are scoped per use case namespace, so one use case's cached answers are never served for another.

A cached answer can be served for `semanticCacheTtlSeconds` (24 hours by default) from when it's stored, so an out-of-date answer can be served for that long after a knowledge base update. An expired answer is never served, though it can stay in the table for days until DynamoDB deletes it. To stop an answer being served sooner, delete it as below. Every match is read from the table itself, so once an answer is deleted, new lookups can't return it.

---

## When to invalidate

- After uploading new or corrected documents to the knowledge base
- After updating a use case system prompt
- After a reviewed answer is added to or removed from the knowledge base (an older cached answer may still be served)

There's no need to after changing `embeddingModelId`: answers cached with another model are never matched, and expire as usual.

---

## Checking what's cached

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

The API commands also need `API` and an administrator's `TOKEN`: sign in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case), which sets both. Replace `my-use-case` with the use case's ID.

Count cached entries per use case namespace:

```bash
aws dynamodb scan \
  --table-name ${APP}-semantic-cache \
  --projection-expression "namespace" \
  | jq '.Items | group_by(.namespace.S) | map({namespace: .[0].namespace.S, count: length})'
```

The namespace is the use case's ID. The counts include expired entries that DynamoDB hasn't deleted yet.

View specific cached entries for a use case:

```bash
aws dynamodb scan \
  --table-name ${APP}-semantic-cache \
  --filter-expression "namespace = :ns" \
  --expression-attribute-values '{":ns": {"S": "my-use-case"}}' \
  --projection-expression "cacheKey, query, #ttl" \
  --expression-attribute-names '{"#ttl": "ttl"}'
```

`ttl` is when the answer expires, in seconds since 1970. This shows users' questions, so treat the output as personal data.

---

## Invalidating cache for a specific use case

There is no single-command namespace clear — DynamoDB requires deleting items individually. Use this script:

```bash
USE_CASE_ID="my-use-case"
TABLE="${APP}-semantic-cache"
```

Get all cache keys for the use case:

```bash
KEYS=$(aws dynamodb scan \
  --table-name ${TABLE} \
  --filter-expression "namespace = :ns" \
  --expression-attribute-values "{\":ns\":{\"S\":\"${USE_CASE_ID}\"}}" \
  --projection-expression "cacheKey" \
  | jq -r '.Items[].cacheKey.S')
```

Delete each item:

```bash
echo "${KEYS}" | while read -r key; do
  if [ -n "${key}" ]; then
    aws dynamodb delete-item \
      --table-name ${TABLE} \
      --key "{\"cacheKey\":{\"S\":\"${key}\"}}" && echo "Deleted: ${key}"
  fi
done
```

Then count the entries again to check that they've gone. Questions asked since may have added new ones.

---

## Invalidating the entire cache

```bash
TABLE="${APP}-semantic-cache"

KEYS=$(aws dynamodb scan \
  --table-name ${TABLE} \
  --projection-expression "cacheKey" \
  | jq -r '.Items[].cacheKey.S')

echo "${KEYS}" | while read -r key; do
  if [ -n "${key}" ]; then
    aws dynamodb delete-item \
      --table-name ${TABLE} \
      --key "{\"cacheKey\":{\"S\":\"${key}\"}}" && echo "Deleted: ${key}"
  fi
done
```

This deletes one entry at a time, so a large cache takes a while. [Turn the cache off](#disabling-the-cache-temporarily) first if old answers mustn't be served in the meantime.

---

## Disabling the cache temporarily

To prevent the cache from serving stale answers during a knowledge base update, disable it via AppConfig without a CDK deploy:

Follow the steps in [emergency budget increase](cost-budget-exhaustion.md#immediate-relief--emergency-budget-increase), in the console or with the CLI, setting `"enableSemanticCache": false` in the `circuit-breakers` profile instead of the budgets.

The circuit breaker Lambda picks this up within 15 seconds. Re-enable once the knowledge base update and cache invalidation are complete. A deploy that changes any of the AppConfig settings in `env.<env>.json` writes all of them back to AppConfig, undoing this change ([changing settings without a deploy](../configuration.md#changing-settings-without-a-deploy-appconfig)), which here turns the cache back on.

Alternatively, disable for a specific use case via the registry (no AppConfig change needed):

```bash
curl -X PUT "${API}/registry/my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"enableSemanticCache": false}'
```

---

## Cache not being used (zero hit rate)

If the cache exists but is never being hit, likely causes:

| Cause | Check | Fix |
|---|---|---|
| Embeddings incompatible | `embeddingModelId` changed recently, so answers cached before that aren't matched | No action needed: new answers fill the cache |
| Entries skipped | The `CacheEntriesSkipped` metric, and `cache_entries_skipped` in the log, which names the use case. It has more than 5,000 unexpired answers, so the ones that expire first aren't compared | Lower `semanticCacheTtlSeconds` |
| Follow-up questions exempt | Expected — the cache is skipped once the conversation has turns (a cached answer counts as one) | No action needed |
| Lookups failing | Look for errors in the `<appName>-semantic-cache` log. A failed lookup counts as a miss, so questions are still answered. If the index can't be found, check that the table's `byNamespace` index exists and is `ACTIVE` | Deploy Foundation, which creates the index, before Orchestration |
| `similarityThreshold` too high | The use case's `similarityThreshold`, or the deployment's (default 0.92) | Lower the threshold, in the use case or the config |
| Use case has `enableSemanticCache: false` | Check registry entry for the use case | Update registry entry |
