# ADR-005: RAGAS-Style Evaluation Using LLM-as-Evaluator

**Date:** 15-09-2026  
**Status:** Accepted, amended 18-11-2026 (evaluate each use case) and 30-11-2026 (remove the Bedrock modes)  
**Deciders:** Platform Engineering  
**Requirement:** FR-25, and FR-127 for Bedrock RAG evaluation, in the [requirements](../../requirements.md)

---

The sections up to Updates describe the decision as first made: they evaluate one dataset's own passages. Read the [amendment](#amendment-18-11-2026-evaluate-each-use-case) for how the evaluation works now.

## Context

The original nightly eval was a stub. We need objective, automated measurement
of RAG quality that doesn't require human labellers on every run.

## Decision

Implement RAGAS-style metrics using the judge model (Claude Haiku) as evaluator.
[RAGAS](https://github.com/explodinggradients/ragas) is an open-source framework
for scoring RAG quality with an LLM as the grader. It scores retrieval (context
precision and recall) and generation (faithfulness and answer relevancy)
separately, so a drop points at which half of the pipeline is at fault.

| Metric | Measures | Threshold |
|---|---|---|
| Answer relevancy | Answer addresses the question | 0.70 |
| Context precision | Retrieved chunks are useful | 0.65 |
| Context recall | Context covers ground truth | 0.65 |
| Faithfulness | Claims grounded in retrieved context | 0.75 |

All metrics computed by prompting the judge model, not the RAGAS Python library.
This avoids a heavy dependency and works model-agnostically.

## Maintenance

Each use case's golden dataset (`eval/{useCaseId}/golden-dataset.jsonl`, since
the amendment below) must be curated and kept up to date as its documents
change. Target: ≥20 Q&A pairs per use case. The thresholds are `evaluationThresholds`,
the same for every use case.

## Consequences

Written up on 10-11-2026; the decision above was recorded with only its first reason.

**Positive:**
- The evaluation Lambda stays a small zip package: no LangChain, Hugging Face `datasets`, pandas or NumPy, which the RAGAS library pulls in. A zip package is limited to 250 MB unpacked, and those would take most of it and slow every cold start.
- Any Bedrock model can be the judge, through the same `invoke_model` helper as the rest of the platform, with its fallback model and failure counting. The RAGAS library is built around OpenAI models by default and needs adapter packages for Bedrock.
- No dependency on the RAGAS API, which has changed often between versions.

**Negative:**
- The metrics are simplified versions of RAGAS's. Faithfulness asks the judge to count supported claims in one prompt, where RAGAS splits the answer into statements and checks each one. Context precision is a plain yes or no per passage, where RAGAS weights passages by rank. Answer relevancy follows RAGAS's method but with Titan Text Embeddings v2.
- The scores aren't comparable with published RAGAS results, so thresholds taken from RAGAS conventions may not fit. Answer relevancy's 0.70 alarmed on every run and became 0.45 (see Updates).
- The metric prompts have been tested by this project alone, not by RAGAS's many users.
- A failed judge call has to be handled here. Today context precision counts it as "not relevant" without logging it, and the other metrics score 0.

## Updates

- **Update (10-11-2026):** as built, the evaluation doesn't retrieve or ask the use cases. It answers each golden-dataset question from the dataset's own `contexts` with a generic prompt, so context precision and recall score the dataset, not retrieval, and a drop can't point at retrieval as this ADR intends. It also reads one dataset for the whole deployment. Scoring each use case's own retrieval and answers is FR-25's gap in the requirements; the amendment below builds it.
- **Update (10-11-2026):** the thresholds are now a setting, `evaluationThresholds`, used by both the Lambda's emails and the alarms. Answer relevancy's default is 0.45, not 0.70: it compares Titan Text Embeddings v2 vectors, which score questions that mean the same thing around 0.5–0.7, so 0.70 alarmed on every run.
- **Update (02-12-2026):** fixed thresholds missed a score that fell a long way but stayed above them. Each run now also compares its scores with the use case's last completed run of the same dataset and alarms on a fall of 0.1 or more (`ScoreDrop`), and alarms when 20% or more of the questions get no answer (`FailedQuestionRatio`). Context precision is scored only against a row's `ground_truth`: judged against the use case's own answer, it only repeated faithfulness. The judge's prompts keep questions, answers and passages inside tags whose names end in a random value, so text in them can't pass as part of the prompt.

## Amendment (18-11-2026): evaluate each use case

**Context.** As built, the evaluation didn't ask the use cases (see the first update above), so it couldn't see a failed ingestion, a broken index or a bad prompt: the things it exists to catch. It also read one dataset for the whole deployment and called the deploy-time models with no fallback. This amendment was to decide, too, whether to move to the RAGAS library in a container-image Lambda.

**Decision.**

1. **Ask each use case.** The nightly run finds every active simple-rag use case with a dataset at `eval/{useCaseId}/golden-dataset.jsonl` and starts one asynchronous run of the evaluation Lambda for each, so each has the full 15 minutes and Lambda queues them when concurrency is short. A run invokes the simple-rag runtime Lambda directly with the settings the router would give it (index, `ragTopK`, prompt, guardrail, `maxTokens`, and models from `resolve_models()`), so the answer is what a user would get, but it spends no token budget, uses no cache, skips the live judge and opens no reviews. Invoking the runtime, rather than `inbound-rag` plus a copy of the prompt-building, keeps one implementation of the answer path. The metrics score the passages retrieved and the answer; the dataset's `contexts` become an optional note.
2. **One dataset per use case, no setting.** `goldenDatasetS3Key` is removed, and synth refuses a config that still has it, with what to do instead. The accelerator hadn't been published, so a breaking change was cheap; one fixed location per use case needs no rules about which file wins.
3. **Keep the platform's own metric prompts, with RAGAS's methods.** Faithfulness now splits the answer into statements and checks each, as RAGAS does; context precision weights useful passages by rank (RAGAS's average precision); context recall checks each statement of the correct answer; answer relevancy scores an evasive answer 0, as RAGAS's noncommittal check does. A judge failure, or an answer with no claims to check, is left out of the average instead of scoring 0, and a metric no question could be scored on isn't published. The judge's models come from AppConfig (`judgeModel`, `judgeFallbackModel`) through the circuit, like the live judge.
4. **The RAGAS library isn't adopted.** It would add standard, comparable scores, more metrics (including agent metrics) and test-set generation, at the cost of a container image with LangChain, pandas and NumPy, a Bedrock adapter that bypasses the platform's failover, circuit and allowed-model checks, frequent API changes, two to four times the model calls and new thresholds. Most of the measurement gain comes from its methods, adopted above. Offering it as an `evaluationMode` value (such as `"ragas-library"`) is left for a concrete need: a deployer who must report standard RAGAS scores, or a side-by-side comparison. Generating test sets with it could be a developer script, outside the deployed platform.
5. **A failed run alarms.** Each run is asynchronous, so a run that fails (no question answered, or a timeout) would only leave scores missing, which the score alarms treat as OK. Runs aren't retried, which would score the same questions twice, and the `<appName>-eval-errors` alarm fires instead.

**Consequences.**

- Scores now move with retrieval, documents, prompts and models, as the Decision section intended; they shift once when this is deployed, so recheck the thresholds after a few nights.
- Only simple-rag use cases are evaluated. Strands and pipeline use cases need their runtimes to return the passages they used.
- A run asks at most 50 questions, four at a time, to fit the Lambda's 15 minutes.
- The Bedrock Model Evaluation mode now runs per use case, with the use case's model; it still calls the model without retrieval or the use case's prompt.
- Deployers move their dataset to `eval/{useCaseId}/golden-dataset.jsonl` and delete `goldenDatasetS3Key` ([runbook](../../runbooks/ragas-evaluation.md#moving-from-one-dataset-for-the-whole-deployment)).

## Amendment (30-11-2026): remove the Bedrock modes

**Context.** The `"bedrock"` and `"both"` modes were meant to offer Bedrock as an alternative to the RAGAS-style metrics, or to run alongside them. They used a Bedrock *model* evaluation job, which sent each golden question straight to the use case's model, without its documents or prompt. That tests the model, not the use case, so it couldn't show a broken index or a bad prompt.

The modes were never run on a deployment, and the request didn't match the API definition in the AWS SDK. It asked for metrics that need a judge model without setting `evaluatorModelConfig`, and `Builtin.NotHarmful` and `Builtin.NotRefused` aren't in the SDK's list of metrics. If a job couldn't be submitted, the error was only logged and the run was still marked as completed. Scores from a job that ran would have gone to S3, with no alarms.

**Decision.**

1. **Remove `"bedrock"` and `"both"`,** with their code, IAM role and permissions. `evaluationMode` is `"ragas"` or `"disabled"`. Synth refuses any other value, and for these two says why they were removed and what to use instead.
2. **Keep the goal of a Bedrock alternative, as FR-127.** Bedrock *RAG* evaluation is the type that fits. It can score passages and answers the platform supplies (`precomputedRagSourceConfig` in the SDK), so it shouldn't depend on which vector store found them. A trial on dev comes first, to check Region and judge model support and compare its scores and cost with the RAGAS-style metrics.

**Consequences.**

- The RAGAS-style metrics are the only evaluation until FR-127 is built.
- Bedrock's metrics don't match the RAGAS-style ones one for one, so they'll need their own thresholds. The SDK lists the context metrics only for retrieval-only jobs, so scoring both retrieval and answers would take two jobs for each use case.
- The jobs run in the background, so FR-127 also has to collect their scores, send them to CloudWatch and raise an alarm if a job fails.
- Deleting a use case still clears `bedrock-eval-input/` and `bedrock-eval-results/`, in case an earlier run left files there.

## Alternatives considered

- **The RAGAS library in the Lambda.** Rejected for the reasons under Consequences: package size, OpenAI-first model setup and API churn. It gives standard, widely used metrics whose scores can be compared with published results.
- **The RAGAS library in a container image.** A Lambda packaged as a container image can be up to 10 GB, which removes the size limit; the Bedrock setup and API churn remain. Not considered in September 2026; weighed and not adopted in the 18-11-2026 amendment.
- **Bedrock Model Evaluation only.** Managed, with built-in metrics (correctness, completeness, helpfulness and others), but its results go to S3, not CloudWatch, so there are no alarms. First kept as the `"bedrock"` and `"both"` evaluation modes, which the 30-11-2026 amendment removed.
