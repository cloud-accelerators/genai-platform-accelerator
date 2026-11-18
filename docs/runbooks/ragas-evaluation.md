# Runbook: RAGAS Evaluation Alerts

## What RAGAS is

[RAGAS](https://github.com/explodinggradients/ragas) (Retrieval Augmented Generation Assessment) is an open-source framework for checking the quality of answers from an assistant that searches its documents before answering. It works like an exam: a **golden dataset** holds questions, the correct answers, and the passages each answer comes from. The questions are put to the assistant, and a second AI model marks the results on four metrics:

| Metric | Question it answers |
|---|---|
| Context recall | Did search find the passages the correct answer needs? |
| Context precision | Were the passages it found relevant, or mostly noise? |
| Faithfulness | Does the answer stick to those passages, or make things up? |
| Answer relevancy | Does the answer address the question asked? |

Run every night against the same questions, falling scores show quality drifting before users notice. The platform computes these four metrics with its own prompts to its judge model, rather than using the RAGAS library; [ADR-005](../architecture/adr/ADR-005-ragas-evaluation.md) explains why and what that costs. How its evaluation differs from asking the live assistants is under [What the scores measure](#what-the-scores-measure).

## What this is

The RAGAS evaluation Lambda (`genai-accelerator-model-eval`) runs nightly at 02:00 UTC against a golden dataset stored in S3. It scores four metrics and fires CloudWatch alarms if any score drops below its threshold.

This is **not** the same as LLM-as-Judge, which gates individual live responses.

| | LLM-as-Judge | RAGAS Evaluation |
|---|---|---|
| When | Every live request | Nightly |
| Input | Real user query + response | Golden dataset |
| Action on failure | Escalate to HITL | Alert platform team |
| Protects | Individual users | The platform as a whole |

---

## What the scores measure

The evaluation doesn't send the questions to your use cases. For each question in the golden dataset, it gives the model (`bedrockModelId`) the passages written in the dataset's `contexts`, with a generic "answer only from the provided context" prompt, and scores that answer. The judge model (`judgeModelId`) does the scoring. So:

| Metric | What it measures today | What can change it |
|---|---|---|
| `Faithfulness` | Whether the model's answer sticks to the dataset's passages | The model, the judge model, or the dataset |
| `AnswerRelevancy` | Whether the model's answer addresses the question | The model, the judge model, the embedding model, or the dataset |
| `ContextPrecision` | Whether the dataset's passages are relevant to the question | The judge model or the dataset only |
| `ContextRecall` | Whether the dataset's passages contain what the correct answer needs | The judge model or the dataset only |

**It detects** a change in how well the model answers from given passages: after changing `bedrockModelId`, when its calls fail over to `fallbackModelId`, or when Bedrock changes a model.

**It doesn't detect** problems in a use case's retrieval, documents, system prompt or runtime: a failed ingestion, a broken or wrong index, a changed embedding model for stored documents, a prompt edit or a pipeline fault leave every score unchanged. For those, watch the live judge scores and human review rate on the dashboard, and the ingestion runbooks.

**Use cases:** there's one golden dataset for the whole deployment (`goldenDatasetS3Key`), scored as one set. The `useCaseId` field on each row is ignored. The nightly run labels its scores `default`; a manual run labels them with the `useCaseId` you pass, which changes only the label.

---

## Alert thresholds

| Metric | Default threshold | Namespace |
|---|---|---|
| `Faithfulness` | < 0.75 | `GenAIAccelerator/Evaluation` |
| `AnswerRelevancy` | < 0.45 | `GenAIAccelerator/Evaluation` |
| `ContextPrecision` | < 0.65 | `GenAIAccelerator/Evaluation` |
| `ContextRecall` | < 0.65 | `GenAIAccelerator/Evaluation` |

Scores are on a 0–1 scale. Change a threshold with `evaluationThresholds` in your config ([configuration reference](../configuration.md#evaluation)) and deploy the Observability stack; the Lambda's emails and the alarms use the same values. Answer relevancy compares the question with questions generated from the answer, using Titan Text Embeddings v2, which scores questions that mean the same thing around 0.5–0.7; hence its default is lower than the usual RAGAS 0.70. To set a threshold from your own baseline, run the evaluation for a few nights, then set it a little below the lowest normal score. The Lambda publishes each score twice: with the run's label (`UseCaseId` and `Environment` dimensions), and for the whole environment (`Environment` only). The alarms watch the environment-wide score with the `Minimum` statistic.

When a threshold is breached you will receive two emails: one from the Lambda directly (with full score JSON), one from CloudWatch (with a metric graph link). Both go to `alarmEmailAddress` in your config.

---

## Running it by hand

```bash
aws lambda invoke --region eu-west-2 --cli-read-timeout 900 \
  --function-name genai-accelerator-model-eval \
  --cli-binary-format raw-in-base64-out \
  --payload '{"useCaseId": "hr-assistant"}' \
  eval-result.json && cat eval-result.json
```

It takes about a minute for the sample dataset. The result lists the four scores; a `FunctionError` in the response means the run failed before publishing them, and the reason is in `eval-result.json`. A score of exactly 0 means that metric's scoring failed: look for errors in the `/aws/lambda/genai-accelerator-model-eval` log. The `use_cases/` system tests run the evaluation the same way and check both ([testing guide](../guides/testing.md)).

---

## Diagnosing a drop

### First: a score of exactly 0

A metric at exactly 0 almost always means its scoring failed, not that quality collapsed. Check the Lambda's log for `faithfulness_score_error`, `answer_relevancy_score_error` and similar, and fix the cause (a missing setting, a model the role can't call, throttling) before reading anything into the score.

### Then: did the dataset change?

`ContextPrecision` and `ContextRecall` depend only on the dataset and the judge model, and every score depends on the dataset. If someone edited or replaced it, compare the old and new versions before anything else:

```bash
aws s3 cp s3://genai-accelerator-knowledge-{account}-{region}/eval/golden-dataset.jsonl - | head -20
```

### Then: did a model change?

Check for changes to `bedrockModelId`, `judgeModelId` or `embeddingModelId` on that date, calls failing over to `fallbackModelId` (the `ModelFailover` metric, and `model_circuit_open` in the logs; see [Circuit Breaker and Failover](circuit-breaker-failover.md)), or a Bedrock model lifecycle change ([Bedrock model access](bedrock-model-access.md)).

| Score that dropped | Most likely cause | What to do |
|---|---|---|
| `Faithfulness` | The answering model adds claims the passages don't support | If a new or fallback model caused it, compare it on the golden dataset before keeping it; consider a model that follows instructions more closely |
| `AnswerRelevancy` | The answering model gives vaguer or off-topic answers, or the embedding model changed | As above; after an embedding model change, a shift in this score is expected and isn't a quality drop |
| `ContextPrecision` or `ContextRecall` | The dataset or the judge model changed | Check the dataset's passages still match its questions and correct answers; after a judge model change, expect the scores to shift and recheck the thresholds |

Re-run the evaluation by hand after any fix, and watch the next nightly run.

---

## Maintaining the golden dataset

The golden dataset does not update itself. Review and update it when:

- Existing documents are updated or replaced (policy changes, product updates, etc.), so the passages and correct answers stay true
- A new use case is registered, if you want its kind of question represented
- A score drop turns out to come from stale questions rather than a model change

### Dataset format

Each line is a JSON object:

```json
{"useCaseId": "hr-assistant", "question": "How many days of annual leave are employees entitled to?", "ground_truth": "Full-time employees are entitled to 25 days per year, rising to 28 days after 5 years of service.", "contexts": ["Annual Leave Policy v3.2: Full-time employees accrue 25 days..."]}
```

| Field | Required | Notes |
|---|---|---|
| `question` | Yes | A question a real user would ask |
| `ground_truth` | Yes | The correct answer a human expert would give |
| `contexts` | Yes | The passages the answer should come from. Use actual chunks from the use case's vector store (S3 Vectors or OpenSearch Serverless), not the raw document |
| `useCaseId` | No | Which use case the question belongs to. Recorded for your reference; the evaluation doesn't use it |
| `answer` | No | If omitted, the Lambda generates one at runtime. A pre-generated answer freezes what is scored, so only a judge model change moves the scores |

### Updating the dataset

```bash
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

CloudWatch metrics are retained for 15 months. To view score trends:

```
Namespace:  GenAIAccelerator/Evaluation
Dimensions: Environment = dev
Metrics:    Faithfulness, AnswerRelevancy, ContextPrecision, ContextRecall
```

Set the period to 1 day and view as a line graph to see trends over time. A sudden drop on a specific date usually correlates with a model or dataset change; check git history and config for that date.
