---
name: golden-dataset
description: Build a golden dataset (JSONL) for the nightly RAGAS evaluation of a use case — format, question quality rules, capturing contexts, upload and an immediate eval run. Use when setting up or refreshing evaluation data.
---

Generate a golden dataset for RAGAS evaluation of a use case.

## What this is for

The evaluation Lambda (`src/services/evaluation/src/handler.py`) runs nightly and
scores four metrics. It is useless without a golden dataset. It doesn't query the
use cases: it answers each question from the dataset's own `contexts` and scores
that, so it tracks the model's answer quality, not retrieval. See "What the scores
measure" in `docs/runbooks/ragas-evaluation.md` before telling the user what a score means.

Golden dataset location: `s3://genai-accelerator-knowledge-{account}-{region}/{goldenDatasetS3Key}` — the key is the
`goldenDatasetS3Key` config field (default `eval/golden-dataset.jsonl`). The Lambda reads that one key; the
`useCaseId` in its payload only labels the metrics and alerts.

## JSONL format (one JSON object per line)

```jsonl
{"question": "What is the annual leave entitlement for full-time employees?", "ground_truth": "Full-time employees are entitled to 25 days of annual leave per year, plus bank holidays.", "contexts": ["Section 4.2: Annual Leave\nFull-time employees receive 25 days annual leave per year in addition to public holidays..."]}
{"question": "How do I apply for parental leave?", "ground_truth": "Parental leave applications must be submitted at least 8 weeks in advance using Form HR-22, available on the intranet.", "contexts": ["Section 7.1: Parental Leave\nEmployees wishing to take parental leave must submit Form HR-22 a minimum of 8 weeks before the leave start date..."]}
```

Fields:
- `question` — a realistic question a user would ask (REQUIRED)
- `ground_truth` — the correct, complete answer (REQUIRED for context_recall)
- `contexts` — the document chunks that should be retrieved (REQUIRED for faithfulness + precision)
- `answer` — a pre-generated answer to evaluate (OPTIONAL — if absent, evaluation generates one from `contexts` with the judge model, not through the use case's runtime or prompt. To score what the use case really says, capture its answers and put them here)

## How to generate a good dataset

### Step 1 — I'll help generate questions

Tell me:
- The use case ID
- 3–5 sample document excerpts (paste actual text from your knowledge base)
- The domain (HR / legal / IT / finance / etc.)

I will generate 20 Q&A pairs in the correct JSONL format.

### Step 2 — Quality criteria for questions

Good questions:
- ✅ Specific enough that the answer is unambiguous
- ✅ Representative of what real users actually ask
- ✅ Answerable from a single document chunk (not requiring synthesis)
- ✅ Mix of simple lookups and slightly complex retrievals
- ✅ Include some questions where the answer is NOT in the documents (tests hallucination resistance)

Bad questions:
- ❌ "Tell me everything about X" — too broad, no clear ground truth
- ❌ "Is this a good policy?" — opinion, not factual
- ❌ Questions where the answer requires reading 5+ documents
- ❌ Exact phrases copied from the document — too easy, doesn't test retrieval

### Step 3 — Generate contexts

For each question, contexts should be the actual chunks that *should* be
retrieved. The easiest way is to query your deployed system and capture the
chunks it retrieves:

```bash
# Query your system and capture chunks (requires deployed stack)
aws lambda invoke \
  --function-name genai-accelerator-inbound-rag \
  --cli-binary-format raw-in-base64-out \
  --payload "{\"query\": \"YOUR QUESTION HERE\", \"topK\": 5, \"indexName\": \"YOUR_INDEX\"}" \
  rag_result.json && \
  cat rag_result.json | python3 -c "
import json,sys
data = json.load(sys.stdin)
for c in data.get('chunks',[]):
    print('---')
    print(c['text'][:300])
"
```

Copy the relevant chunk text into the `contexts` array.

### Step 4 — Upload to S3

```bash
aws s3 cp golden-dataset.jsonl \
  s3://genai-accelerator-knowledge-{ACCOUNT}-{REGION}/eval/golden-dataset.jsonl
```

If you changed `goldenDatasetS3Key`, upload to that key instead.

### Step 5 — Run evaluation immediately (don't wait for nightly)

```bash
aws lambda invoke --cli-read-timeout 900 \
  --function-name genai-accelerator-model-eval \
  --cli-binary-format raw-in-base64-out \
  --payload "{\"useCaseId\": \"{USE_CASE_ID}\"}" \
  eval_result.json && cat eval_result.json
```

Expected output (with `evaluationMode` = `ragas`):
```json
{
  "useCaseId": "hr-assistant",
  "evalMode": "ragas",
  "datasetSize": 20,
  "ragasScores": {
    "faithfulness": 0.87,
    "answer_relevancy": 0.82,
    "context_precision": 0.79,
    "context_recall": 0.74
  },
  "ragasAlerts": [],
  "ragasEvaluatedAt": "2026-06-15T..."
}
```

## Minimum viable dataset sizes

| Use case maturity | Minimum Q&A pairs |
|---|---|
| Initial validation | 10 |
| Pre-production | 20 |
| Production | 30+ with quarterly refresh |

## Alerting thresholds (defaults; `evaluationThresholds` in config)

| Metric | Alert threshold | Meaning if below |
|---|---|---|
| faithfulness | 0.75 | The model's answers claim things the dataset's passages don't support |
| answer_relevancy | 0.45 | The model's answers don't address the question |
| context_precision | 0.65 | The dataset's passages are mostly irrelevant to its questions |
| context_recall | 0.65 | The dataset's passages lack what its correct answers need |

To adjust thresholds, set `evaluationThresholds` in the env config (see `docs/configuration.md`) and deploy the Observability stack; the Lambda's emails and the alarms both use it.
