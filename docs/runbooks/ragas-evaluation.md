# Runbook: RAGAS Evaluation Alerts

## What this is

The RAGAS evaluation Lambda (`genai-accelerator-model-eval`) runs nightly at 02:00 UTC against a golden dataset stored in S3. It scores the RAG pipeline across four metrics and fires CloudWatch alarms if any score drops below threshold.

This is **not** the same as LLM-as-Judge, which gates individual live responses. RAGAS is systemic monitoring — it detects structural degradation in retrieval or generation quality before it becomes visible to users.

| | LLM-as-Judge | RAGAS Evaluation |
|---|---|---|
| When | Every live request | Nightly |
| Input | Real user query + response | Synthetic golden dataset |
| Action on failure | Escalate to HITL | Alert platform team |
| Protects | Individual users | The platform as a whole |

---

## Alert thresholds

| Metric | Threshold | Namespace |
|---|---|---|
| `Faithfulness` | < 0.75 | `GenAIAccelerator/Evaluation` |
| `AnswerRelevancy` | < 0.70 | `GenAIAccelerator/Evaluation` |
| `ContextPrecision` | < 0.65 | `GenAIAccelerator/Evaluation` |
| `ContextRecall` | < 0.65 | `GenAIAccelerator/Evaluation` |

Scores are on a 0–1 scale. The Lambda publishes each score twice: per use case (`UseCaseId` and `Environment` dimensions), and for the whole environment (`Environment` only). The alarms watch the environment-wide score with the `Minimum` statistic, so they fire when any use case evaluated that day falls below its threshold. The alarm doesn't say which use case it was: the Lambda's own email does, or check the per-use-case metrics below before investigating.

When a threshold is breached you will receive two emails: one from the Lambda directly (with full score JSON), one from CloudWatch (with a metric graph link). Both go to `alarmEmailAddress` in your config.

---

## Before investigating: check the golden dataset first

Score drops are often caused by a **stale golden dataset** rather than a real system problem. If the knowledge base has been updated since the dataset was last reviewed, the questions and contexts in the dataset may no longer match what is actually indexed.

Check whether the dataset is still current before chasing a retrieval or generation bug:

```bash
aws s3 cp s3://genai-accelerator-knowledge-{account}-{region}/eval/golden-dataset.jsonl - | head -20
```

If the dataset references documents that have been updated, removed, or replaced, update the dataset first and re-run the evaluation manually before drawing conclusions:

```bash
aws lambda invoke \
  --function-name genai-accelerator-model-eval \
  --payload '{"useCaseId": "hr-assistant"}' \
  /tmp/eval-result.json && cat /tmp/eval-result.json
```

---

## Diagnosing by metric

### Faithfulness drops (< 0.75)

**What it means:** Claims in the generated answer are not supported by the retrieved context. The model is hallucinating beyond what the chunks contain.

**Likely causes:**

- System prompt does not explicitly constrain the model to the provided context
- Model was upgraded and the new version is more willing to draw on training data
- Knowledge base has gaps — the model fills them rather than saying it doesn't know

**How to fix:**

1. Review the system prompt for the affected use case in the registry. Add or strengthen: *"Answer only from the provided context. If the answer is not in the context, say so clearly."*
2. Check the audit log (`genai-accelerator-metrics` DynamoDB table) for recent responses with low judge scores — these show the actual answers being flagged.
3. If the knowledge base has genuine gaps, add the missing documents and re-ingest.
4. Consider lowering `maxTokens` for the use case — longer answers have more surface area for hallucination.

---

### Answer relevancy drops (< 0.70)

**What it means:** Answers are factually grounded but don't address what was actually asked. The model is going off-topic or giving generic responses.

**Likely causes:**

- User query types have shifted — users are asking questions the system prompt wasn't designed for
- Semantic cache is serving a cached answer to a superficially similar but meaningfully different question
- System prompt scope is too broad

**How to fix:**

1. Pull recent queries from the audit log and review what users are actually asking — look for patterns that don't match the original use case design.
2. If semantic cache hits are the issue, lower `similarityThreshold` for the use case so cache hits require a closer match. Legal and contract use cases should be at 0.97+.
3. Update the system prompt to address the new query types, or register a separate use case if the scope has genuinely expanded.

---

### Context precision drops (< 0.65)

**What it means:** A large fraction of the retrieved chunks are not relevant to the question. Retrieval is noisy — fetching too much irrelevant material.

**Likely causes:**

- `ragTopK` is set too high — more chunks are fetched than needed
- Chunk size is too large — chunks span multiple topics, so a partial match retrieves an off-topic chunk
- The index contains documents that don't belong to this use case

**How to fix:**

1. Reduce `ragTopK` for the use case via the registry API (no redeployment needed):
   ```bash
   curl -X PUT https://{api}/registry/hr-assistant \
     -H "Authorization: Bearer {token}" \
     -d '{"ragTopK": 3}'
   ```
2. If chunk size is the issue, re-ingest with a smaller `chunkSize` in config. This requires re-uploading documents to S3 to trigger re-ingestion.
3. Audit what is indexed — check the use case's index in its vector store (S3 Vectors, OpenSearch Serverless or Knowledge Base) for documents that should not be in it and remove them.

---

### Context recall drops (< 0.65)

**What it means:** The retrieved context does not contain the information needed to produce the correct answer. The right content exists in the knowledge base but retrieval is not finding it.

**Likely causes:**

- Recent document ingestion failed silently
- `ragTopK` is too low — the relevant chunk exists but falls outside the top K
- The embedding model was changed, making existing vectors incompatible with new queries
- Chunking cut across a key answer — the relevant content is split at chunk boundaries

**How to fix:**

1. Check the ingestion status table for failed documents:
   ```bash
   aws dynamodb scan \
     --table-name genai-accelerator-ingestion \
     --filter-expression "#s = :failed" \
     --expression-attribute-names '{"#s":"status"}' \
     --expression-attribute-values '{":failed":{"S":"FAILED"}}'
   ```
   Re-upload any failed documents to S3 to trigger re-ingestion.

2. Increase `ragTopK` for the use case if the relevant chunks exist but aren't being retrieved.

3. If the embedding model was changed (check `embeddingModelId` in your config against what was used at ingestion time): existing vectors are incompatible. Re-ingest all documents — there is no shortcut.

4. If boundary splitting is suspected, re-ingest with a larger `chunkOverlap` value in config.

---

## Maintaining the golden dataset

The golden dataset does not update itself. It must be reviewed and updated manually when:

- New documents are added to the knowledge base
- Existing documents are updated or replaced (policy changes, product updates, etc.)
- A new use case is registered
- Score drops are found to be caused by stale questions rather than a system problem

### Dataset format

Each line is a JSON object:

```json
{"question": "How many days of annual leave are employees entitled to?", "ground_truth": "Full-time employees are entitled to 25 days per year, rising to 28 days after 5 years of service.", "contexts": ["Annual Leave Policy v3.2: Full-time employees accrue 25 days..."]}
```

| Field | Required | Notes |
|---|---|---|
| `question` | Yes | A question a real user would ask |
| `ground_truth` | Yes | The correct answer a human expert would give |
| `contexts` | Yes | The document chunks that should be retrieved for this question — use actual chunks from the use case's vector store (S3 Vectors or OpenSearch Serverless), not the raw document |
| `answer` | No | If omitted, the Lambda generates one at runtime. Include a pre-generated answer to freeze what is being evaluated (useful for regression testing after a model upgrade) |

### Updating the dataset

```bash
# Edit locally, then upload
aws s3 cp ./golden-dataset.jsonl \
  s3://genai-accelerator-knowledge-{account}-{region}/eval/golden-dataset.jsonl
```

### How many items do you need?

Twenty well-chosen questions catch more real problems than a hundred straightforward ones. Prioritise:

- Questions that cover known edge cases and failure modes
- Questions where the answer requires synthesising across multiple documents
- Questions that have caused HITL escalations in production — these are confirmed hard cases
- At least two questions per major topic area in the knowledge base

---

## Checking evaluation history

CloudWatch metrics are retained for 15 months. To view score trends for a use case:

```
Namespace:  GenAIAccelerator/Evaluation
Dimensions: UseCaseId = hr-assistant, Environment = dev
Metrics:    Faithfulness, AnswerRelevancy, ContextPrecision, ContextRecall
```

Set the period to 1 day and view as a line graph to see trends over time. A sudden drop on a specific date usually correlates with a knowledge base update or a config change — check git history and ingestion logs for that date.
