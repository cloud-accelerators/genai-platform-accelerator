---
name: golden-dataset
description: Build a golden dataset (JSONL) for the nightly RAGAS evaluation of a use case — format, question quality rules, capturing contexts, upload and an immediate eval run. Use when setting up or refreshing evaluation data.
---

Generate a golden dataset for RAGAS evaluation of a use case.

## What this is for

The evaluation Lambda (`src/services/evaluation/src/handler.py`) runs nightly and
scores four metrics for each simple-rag use case that has a golden dataset. It asks
the use case each question through the simple-rag runtime (its own retrieval,
prompt, guardrail and models) and scores the passages retrieved and the answer.
A use case without a dataset isn't evaluated. Agent and pipeline use cases (`strands`,
`managed-agent`, `pipeline`) aren't evaluated yet. See "What the scores measure" in `docs/runbooks/ragas-evaluation.md`
before telling the user what a score means.

Golden dataset location: `s3://<appName>-knowledge-{account}-{region}/eval/{useCaseId}/golden-dataset.jsonl`,
one file per use case. There's no setting for it (`goldenDatasetS3Key` was removed).
The dataset belongs to the use case, not its knowledge index: use cases sharing an
index each need their own (copy one to compare them on the same questions), and it
doesn't follow a change of `knowledgeIndexName`, so after one check its questions are
still about documents the use case searches.

## JSONL format (one JSON object per line)

```jsonl
{"question": "What is the annual leave entitlement for full-time employees?", "ground_truth": "Full-time employees are entitled to 25 days of annual leave per year, plus bank holidays."}
{"question": "How do I apply for parental leave?", "ground_truth": "Parental leave applications must be submitted at least 8 weeks in advance using Form HR-22, available on the intranet."}
```

Fields:
- `question` — a realistic question a user would ask (REQUIRED; rows without one are skipped)
- `ground_truth` — the correct, complete answer (needed for context_recall; context_precision uses it as the reference)
- `contexts` — OPTIONAL: the passages you expect the answer to come from. Not scored (the evaluation scores what the use case retrieves); a note for whoever checks a drop

The evaluation ignores any other field, such as `useCaseId` (the file's location decides) or `answer` (the use case is always asked), but an upload through the console or API refuses them, so leave them out. At most 50 questions.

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

Bad questions:
- ❌ "Tell me everything about X" — too broad, no clear ground truth
- ❌ "Is this a good policy?" — opinion, not factual
- ❌ Questions where the answer requires reading 5+ documents
- ❌ Exact phrases copied from the document — too easy, doesn't test retrieval
- ❌ Questions the documents don't answer: the use case rightly says it can't find it, which scores 0 on answer relevancy and the context metrics and sets off the alarms. Test refusals with the system tests or a staging use case instead

### Step 3 — Check the answers are in the documents (optional contexts)

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

`contexts` isn't needed, but checking what the use case retrieves for each
question catches questions its documents can't answer before they set off the
alarms. To see the chunks, and copy them into `contexts` as a note, set the question and
the use case's index (its `knowledgeIndexName`, or its useCaseId when that isn't set) and
run the retrieval Lambda. A use case on a different backend from the deployment's also
needs `"vectorStoreBackend"` in the payload.

```bash
export QUESTION="What is the annual leave entitlement?" INDEX_NAME=policy-assistant
```

```bash
aws lambda invoke --function-name ${APP}-inbound-rag --cli-binary-format raw-in-base64-out --payload "{\"query\": \"${QUESTION}\", \"topK\": 5, \"indexName\": \"${INDEX_NAME}\"}" rag_result.json && python3 -c "import json; [print('---', c['text'][:300], sep='\n') for c in json.load(open('rag_result.json')).get('chunks', [])]"
```

### Step 4 — Upload it

Easiest: the admin console, the use case's **Documents** screen, **Golden dataset**, **Upload dataset**.
It checks the file first and lists problems by line. Or through the API (administrators):
`POST /registry/{USE_CASE_ID}/golden-dataset` with `{"size": <bytes>}` for an upload URL, PUT the file
to it with `Content-Type: application/jsonl`, then `PUT /registry/{USE_CASE_ID}/golden-dataset` to check
it and put it in place (see "Golden dataset and evaluation" in `docs/api-reference.md`). Or copy it
straight to S3, without the checks:

```bash
export USE_CASE_ID=policy-assistant
```

```bash
aws s3 cp golden-dataset.jsonl s3://${APP}-knowledge-${ACCOUNT}-${REGION}/eval/${USE_CASE_ID}/golden-dataset.jsonl
```

### Step 5 — Run evaluation immediately (don't wait for nightly)

Each question costs Bedrock tokens, for the answer and for the scoring.

```bash
aws lambda invoke --cli-read-timeout 900 --function-name ${APP}-model-eval --cli-binary-format raw-in-base64-out --payload "{\"useCaseId\": \"${USE_CASE_ID}\"}" eval_result.json && cat eval_result.json
```

Expected output (with `evaluationMode` = `ragas`):
```json
{
  "status": "completed",
  "useCaseId": "policy-assistant",
  "evalMode": "ragas",
  "datasetSize": 20,
  "model": "eu.anthropic.claude-sonnet-4-6",
  "ragasScores": {
    "faithfulness": 0.87,
    "answer_relevancy": 0.82,
    "context_precision": 0.79,
    "context_recall": 0.74
  },
  "scoredQuestions": {"faithfulness": 19, "answer_relevancy": 20, "context_precision": 20, "context_recall": 20},
  "questionsFailed": 0,
  "failedQuestionRatio": 0.0,
  "guardrailIntervened": 0,
  "unscored": [],
  "needsGroundTruth": [],
  "ragasAlerts": [],
  "scoreDrops": {"faithfulness": 0.02, "answer_relevancy": 0.0, "context_precision": 0.0, "context_recall": 0.01},
  "droppedSinceLastRun": [],
  "comparedWith": "2026-06-14T...",
  "datasetHash": "51ccdf9fe451a6b6",
  "ragasEvaluatedAt": "2026-06-15T...",
  "judgeModel": "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
}
```

A `skipped` status gives the reason (no dataset at that key, not a simple-rag use
case, deregistered). Fewer `scoredQuestions` than `datasetSize` is normal for
faithfulness: an answer that makes no claims isn't scored on it. `ragasAlerts` lists
the metrics below their threshold, and `droppedSinceLastRun` those that fell too far
since the run in `comparedWith` (`scoreDrops` has each fall). Either, a failed question
or an `unscored` metric sends the alert email. `needsGroundTruth` lists the metrics
left unscored because the dataset has no `ground_truth` answers.

## Minimum viable dataset sizes

| Use case maturity | Minimum Q&A pairs |
|---|---|
| Initial validation | 10 |
| Pre-production | 20 |
| Production | 30+ with quarterly refresh |

## Alerting thresholds (defaults; `evaluationThresholds` in config)

| Metric | Alert threshold | Meaning if below |
|---|---|---|
| answer_relevancy | 0.45 | The answers don't address the question, or say they can't find the answer |
| context_precision | 0.65 | Retrieval finds mostly unhelpful passages, or ranks the useful ones low |
| context_recall | 0.65 | The retrieved passages lack what the correct answers need |
| faithfulness | 0.75 | The use case's answers claim things the retrieved passages don't support |

To adjust thresholds, set `evaluationThresholds` in the env config (see `docs/configuration.md`) and deploy the Observability stack; the Lambda's emails and the alarms both use it.
