# Runbook: RAGAS Evaluation Alerts

## What RAGAS is

[RAGAS](https://github.com/explodinggradients/ragas) (Retrieval Augmented Generation Assessment) is an open-source framework for checking the quality of answers from an assistant that searches its documents before answering. It works like an exam: a **golden dataset** holds questions, the correct answers, and the passages each answer comes from. The questions are put to the assistant, and a second AI model marks the results on four metrics:

| Metric | Question it answers |
|---|---|
| Answer relevancy | Does the answer address the question asked? |
| Context precision | Were the passages it found relevant, or mostly noise? |
| Context recall | Did search find the passages the correct answer needs? |
| Faithfulness | Does the answer stick to those passages, or make things up? |

Run every night against the same questions, falling scores show quality drifting before users notice. The platform computes these four metrics with its own prompts to its judge model, following RAGAS's methods, rather than using the RAGAS library; [ADR-005](../architecture/adr/ADR-005-ragas-evaluation.md) explains why and what that costs.

## What this is

The evaluation Lambda (`<appName>-model-eval`) runs nightly at 02:00 UTC (`evaluationSchedule`). It evaluates every active simple-rag use case that has a golden dataset at `eval/{useCaseId}/golden-dataset.jsonl` in the knowledge bucket: it asks the use case each question, scores the passages it retrieved and the answer it gave on four metrics, and fires CloudWatch alarms if any score is below its threshold, any score fell by 0.1 or more since the last run, or 20% or more of the questions got no answer.

This is **not** the same as LLM-as-Judge, which gates individual live responses.

| | LLM-as-Judge | RAGAS Evaluation |
|---|---|---|
| Action on failure | Escalate to HITL | Alert platform team |
| Input | Real user query + response | Golden dataset |
| Protects | Individual users | The platform as a whole |
| When | Every live request | Nightly |

---

## What the scores measure

The nightly run starts one run of the Lambda per use case, so each has the Lambda's full 15 minutes. Each run asks the use case its golden questions through the simple-rag runtime, invoked directly with the settings the router would give it: its index, `ragTopK`, system prompt or Prompt Management prompt, guardrail, `maxTokens`, and its models as a request would get them (its own if allowed, any AppConfig override, and the fallback first while the model's circuit is open). It doesn't go through the API, so it spends no token budget, doesn't read or fill the semantic cache, skips the live judge and opens no reviews. The judge model (`judgeModel` in AppConfig, with `judgeFallbackModel`) does the scoring.

| Metric | How it's scored | What can change it |
|---|---|---|
| `AnswerRelevancy` | Three questions are generated from the answer and compared with the real one; an evasive answer ("I can't find that") scores 0 | The model, the prompt, retrieval (an answer from nothing is evasive), or the embedding model |
| `ContextPrecision` | Each retrieved passage is judged useful for the correct answer or not, and useful passages count for more the higher they're ranked | The documents, ingestion, the index, `ragTopK`, or the embedding model |
| `ContextRecall` | The correct answer is split into statements, and each is checked against the retrieved passages | The documents, ingestion, the index, `ragTopK`, or the embedding model |
| `Faithfulness` | The answer is split into statements, and each is checked against the retrieved passages | The model, the prompt, the guardrail, or what retrieval finds |

The judge's prompts keep each question, answer, correct answer and passage inside tags whose names end in a random value, new for every prompt, and say that what's inside them is content to assess, not instructions. Text in a document or an answer can't guess the value, so it can't close the tag and pass itself off as part of the prompt. The live judge does the same.

**It detects** a failed or missing ingestion, a broken or wrong index, documents that have gone out of date, a prompt or guardrail change, and a model change or failover. Nothing retrieved scores 0 on both context metrics.

**It doesn't evaluate** `strands`, `managed-agent` or `pipeline` use cases yet: it asks use cases through the `simple-rag` runtime. The nightly log lists any that have a dataset (`runtime_not_evaluated`).

**Unscored, not 0:** when the judge fails or replies with something unreadable, that question is left out of that metric's average instead of scoring 0, so a judge outage doesn't look like bad answers. An answer that makes no claims, such as "the documents don't cover this", has nothing to check for faithfulness and isn't scored on it; its answer relevancy is 0 instead. A metric no question could be scored on isn't published that night, and the run's result lists it under `unscored`.

**Needs a correct answer:** context precision and context recall compare the passages with the row's `ground_truth`, so a question without one isn't scored on either. A dataset with no `ground_truth` at all is scored on faithfulness and answer relevancy only, and its result lists the other two under `needsGroundTruth`; that's expected, not an alert.

**Each use case separately:** scores are published per use case (`UseCaseId` dimension) and for the whole environment; the alarms watch the environment's lowest score each day, so one weak use case is enough. The email names the use case.

---

## Alert thresholds

| Metric | Default threshold | Namespace |
|---|---|---|
| `AnswerRelevancy` | < 0.45 | `GenAIAccelerator/Evaluation` |
| `ContextPrecision` | < 0.65 | `GenAIAccelerator/Evaluation` |
| `ContextRecall` | < 0.65 | `GenAIAccelerator/Evaluation` |
| `Faithfulness` | < 0.75 | `GenAIAccelerator/Evaluation` |

Scores are on a 0–1 scale. The thresholds are the same for every use case. Change one with `evaluationThresholds` in your config ([configuration reference](../configuration.md#evaluation)) and deploy the Observability stack; the Lambda's emails and the alarms use the same values. Answer relevancy compares the question with questions generated from the answer, using Titan Text Embeddings v2, which scores questions that mean the same thing around 0.5–0.7; hence its default is lower than the usual RAGAS 0.70. To set a threshold from your own baseline, run the evaluation for a few nights, then set it a little below the lowest normal score. The Lambda publishes each score twice: for the use case (`UseCaseId` and `Environment` dimensions), and for the whole environment (`Environment` only). The alarms watch the environment-wide score with the `Minimum` statistic.

A fixed threshold misses a score that falls a long way but stays above it, so each run is also compared with the use case's last one, and two more metrics alarm:

| Metric | Alarms when | What it is |
|---|---|---|
| `FailedQuestionRatio` | ≥ 0.2 | The share of the golden questions that got no answer, after one more try each |
| `ScoreDrop` | ≥ 0.1 | The biggest fall of any of the four scores since the use case's last completed run. A score that rose counts as 0. Not published for the first run, or when the dataset has changed since the last run, whose scores aren't comparable. A failed run in between is skipped over |

Both are published for every run that completes, per use case and for the whole environment, and the alarms watch the environment-wide value with the `Maximum` statistic. The limits are fixed for now; they're not in `evaluationThresholds`.

When an alarm fires you will receive two emails: one from the Lambda directly, naming the use case, with its scores, any that fell since the last run (`droppedSinceLastRun`) and any questions it failed to answer, and one from CloudWatch, with a metric graph link. Both go to `alarmEmailAddress` in your config. A use case run that fails outright fires the `<appName>-eval-errors` alarm instead ([A run failed](#a-run-failed)).

---

## Running it by hand

For one use case, the admin console's **Run evaluation now** (on the use case's Documents screen, under Golden dataset), or `POST /registry/{useCaseId}/golden-dataset/run`, starts a run in the background; its scores show there as the last evaluation a few minutes later. Each run's result is kept at `eval/{useCaseId}/last-result.json` in the knowledge bucket.

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

To wait for its scores instead:

```bash
aws lambda invoke --cli-read-timeout 900 \
  --function-name ${APP}-model-eval \
  --cli-binary-format raw-in-base64-out \
  --payload '{"useCaseId": "policy-assistant"}' \
  eval-result.json && cat eval-result.json
```

It takes about a minute for the sample dataset, and up to about 10 minutes for 50 questions. The result lists the four scores (`ragasScores`), how many questions each was scored on (`scoredQuestions`), any `questionsFailed` (and `failedQuestionRatio`), any `unscored` metrics, and any that need a `ground_truth` (`needsGroundTruth`). `scoreDrops` gives each score's fall since the run at `comparedWith`, or is empty when there was nothing to compare with. A `skipped` status gives the reason: the use case isn't registered or is deregistered, isn't a simple-rag use case, or has no dataset. A `FunctionError` means the run failed (the reason is in `eval-result.json`). The `use_cases/` system tests run it the same way ([testing guide](../guides/testing.md)).

For every use case, as the nightly schedule does, send an empty payload (`'{}'`). That returns at once with the use cases it started (`useCases`), those with a dataset whose runtime isn't evaluated yet (`notEvaluated`), active simple-rag use cases with no dataset (`withoutDataset`), and datasets whose use case isn't registered (`datasetsWithoutUseCase`); each use case's scores follow in its own run's log.

---

## Diagnosing a drop

### First: which use case, and which questions?

The Lambda's email names the use case. In CloudWatch, view the metric with the `UseCaseId` dimension to see each use case's trend. In the Lambda's log, each run's lines carry `use_case_id`, and an `eval_question_scored` line gives each question's scores and how many passages it retrieved, so you can see which questions pull a metric down. A question scoring 0 on context recall with 0 passages, or 0 on answer relevancy, usually means its answer isn't in the use case's documents: either the documents are missing something, or the question doesn't belong in the dataset.

### A run failed

The `<appName>-eval-errors` alarm means a use case's run failed, so it has no scores today. Search the `/aws/lambda/<appName>-model-eval` log for `ERROR`:

- `answered none of its ... golden questions`: every question failed in the simple-rag runtime. Look for `evaluation_question_failed` and the runtime's own log (`<appName>-runtime-simple-rag`) at the same time: a model the use case can't call, a missing index, throttling.
- `no metric could be scored`: every judge call failed. The `faithfulness_unscored` and similar warnings carry the error, such as a judge model the role can't call or throttling.
- `Task timed out after 900` seconds: the dataset is too big or answers are slow. A run uses the first 50 questions; trim the dataset, or check for Bedrock throttling.

### Questions got no answer

The `<appName>-eval-failed-questions` alarm means a use case left 20% or more of its golden questions unanswered (`questionsFailed` and `failedQuestionRatio` in the email). It has the same causes as a failed run, on a smaller scale; look for `evaluation_question_failed` in the log.

**Lambda concurrency.** The nightly run starts every use case's evaluation at once, and each asks 4 questions at a time, each using the simple-rag runtime and `inbound-rag`: up to 9 Lambdas running per use case. In an account with a low Lambda concurrency limit (new accounts can have 10), or alongside busy live traffic, calls are throttled (`TooManyRequestsException` in the runtime's log). A throttled call is retried with back-off, and a question that still fails gets one more try after the others, but with many use cases the account needs room for them; see the [scale envelope](../design-envelope.md#scale-envelope), and ask for a higher limit in Service Quotas if needed. The evaluation's questions count against the same limit as users' questions while they run.

### A score fell since the last run

The `<appName>-eval-score-drop` alarm means a score fell by 0.1 or more since the use case's last completed run of the same dataset, even if it's still above its threshold. The email lists the scores that fell (`droppedSinceLastRun`) and when the earlier run was (`lastRunAt`); the run's result has every score's fall (`scoreDrops`). Something changed between the two runs: work through the checks below for that period. A fall in the judge's scores alone, after a change of `judgeModel`, is expected; rerun the evaluation by hand, and the next run is compared with that one.

### Then: a metric left unscored

A metric listed under `unscored` (logged as `evaluation_metrics_unscored`) means the judge couldn't score it on any question. Look for `faithfulness_unscored`, `context_recall_unscored` and similar warnings, and fix the cause (a judge model the role can't call, throttling) before reading anything into the other scores. Metrics under `needsGroundTruth` aren't a problem: the dataset has no correct answers to score them with.

### Then: did the documents or index change?

`ContextPrecision` and `ContextRecall` follow retrieval. A drop to near 0 usually means nothing relevant is being found: check the use case's documents were ingested ([Document ingestion failures](document-ingestion-failures.md)), that its `knowledgeIndexName` and `vectorStoreBackend` are right (after a change of index, the golden dataset can ask about documents the use case no longer searches, such as another use case's it used to share: see [changing a use case's index](../guides/documents-and-knowledge-indexes.md#knowledge-indexes)), and that `embeddingModelId` hasn't changed since the documents were indexed. A smaller drop after documents were replaced may mean the dataset's correct answers are now out of date.

### Then: did the dataset change?

Every score depends on the dataset. If someone edited or replaced it, compare the old and new versions:

```bash
aws s3 cp s3://${APP}-knowledge-${ACCOUNT}-${REGION}/eval/policy-assistant/golden-dataset.jsonl - | head -20
```

### Then: did a model or prompt change?

Check for changes on that date to the use case's `modelId`, `systemPrompt`, `promptId`/`promptVersion` or `guardrailId`, to `bedrockModelId`, `judgeModelId` or `embeddingModelId`, or the AppConfig models; calls failing over (the `ModelFailover` metric, and `model_circuit_open` in the logs; see [Circuit Breaker and Failover](circuit-breaker-failover.md)); or a Bedrock model lifecycle change ([Bedrock model access](bedrock-model-access.md)). The result's `model` and `judgeModel` show which were used.

| Score that dropped | Most likely cause | What to do |
|---|---|---|
| `AnswerRelevancy` | Answers are evasive (nothing found) or off-topic, or the embedding model changed | If the context metrics dropped too, it's retrieval: see above. After an embedding model change, a shift in this score is expected |
| `ContextPrecision` or `ContextRecall` | Retrieval finds the wrong passages, or none | See "did the documents or index change?" above; after a judge model change, expect the scores to shift and recheck the thresholds |
| `Faithfulness` | The model adds claims the passages don't support, or a prompt change lets it answer from general knowledge | If a new or fallback model caused it, compare it on the golden dataset before keeping it; check the prompt still says to answer only from the documents |

Re-run the evaluation by hand after any fix, and watch the next nightly run.

---

## Maintaining the golden dataset

Each use case has its own golden dataset, at `eval/{useCaseId}/golden-dataset.jsonl` in the knowledge bucket. A use case without one isn't evaluated, and its scores are simply missing, which the score alarms treat as OK. So the nightly run counts the active simple-rag use cases without one: the dashboard's **Use cases evaluated vs without a golden dataset** graph (`UseCasesWithoutGoldenDataset`), and an `evaluation_use_cases_without_dataset` warning in the Lambda's log naming them. Nothing uploads a dataset for you, not even after a teardown and redeploy (the `use_cases/` system tests put back the example use cases' sample only). A use case that only reformats earlier pipeline steps' output, such as a pipeline step that rewrites an earlier step's answer, has no documents to evaluate: leave it without a dataset, and expect it in the count. The datasets don't update themselves. Review and update one when:

- The use case's documents are updated or replaced (policy changes, product updates, etc.), so the correct answers stay true
- A score drop turns out to come from stale questions rather than a real problem
- Users start asking about something new

### Dataset format

Each line is a JSON object:

```json
{"question": "How many days of annual leave are employees entitled to?", "ground_truth": "Full-time employees are entitled to 25 days per year, rising to 28 days after 5 years of service."}
```

| Field | Required | Notes |
|---|---|---|
| `contexts` | No | The passages you expect the answer to come from. Not scored (the evaluation scores what the use case retrieves); useful as a note when you check a drop |
| `ground_truth` | Yes, for context precision and recall | The correct answer a human expert would give. Without it, neither is scored for that question |
| `question` | Yes | A question a real user would ask. Rows without one are skipped |

A run uses the first 50 questions. The evaluation ignores other fields, such as a `useCaseId` (the file's location decides the use case) or an `answer` (the use case is always asked); an upload through the admin console or API refuses them, so a misspelt `ground_truth` is caught, and refuses more than 50 questions.

### Updating a dataset

The easiest way is the admin console: open the use case's **Documents**, then **Golden dataset**, and choose **Upload dataset**. The file is checked before it replaces the old one, and any problems are listed by line. The same is available through the API for administrators ([golden dataset and evaluation](../api-reference.md#golden-dataset-and-evaluation)). Copying the file to S3 directly also works, without the checks:

```bash
aws s3 cp ./golden-dataset.jsonl \
  s3://${APP}-knowledge-${ACCOUNT}-${REGION}/eval/policy-assistant/golden-dataset.jsonl
```

The next nightly run uses it; run the evaluation by hand to see its scores at once.

Deleting a use case for good deletes its dataset and any Bedrock Model Evaluation files with it, so a use case registered later with the same ID starts without one. Its scores stay in CloudWatch until they expire after 15 months ([removing a use case](../guides/building-use-cases.md#removing-a-use-case)).

### Moving from one dataset for the whole deployment

Before per-use-case datasets, one file (`goldenDatasetS3Key`, default `eval/golden-dataset.jsonl`) was scored for the whole deployment, and that setting now stops `cdk synth` with an error. Delete it from `env.<env>.json`, and split the old file by use case into `eval/{useCaseId}/golden-dataset.jsonl`. Its rows' `useCaseId` field says which use case each belongs to. The old file is then unused; delete it when you're done.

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
Dimensions: UseCaseId = policy-assistant, Environment = dev   (one use case)
            Environment = dev                               (every use case; the alarms' series)
Metrics:    Faithfulness, AnswerRelevancy, ContextPrecision, ContextRecall,
            ScoreDrop, FailedQuestionRatio
```

Set the period to 1 day and view as a line graph to see trends over time. A sudden drop on a specific date usually correlates with a document, prompt, model or dataset change; check when the use case was last changed and by whom (its `updatedAt` and `updatedBy`), the ingestion table and config for that date. Scores from before per-use-case evaluation scored the dataset's own passages, not retrieval, so expect a step change when it started.
