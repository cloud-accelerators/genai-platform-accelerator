# ADR-005: RAGAS-Style Evaluation Using LLM-as-Evaluator

**Date:** 15-09-2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-25 in the [requirements](../../requirements.md)

---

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
| Faithfulness | Claims grounded in retrieved context | 0.75 |
| Answer relevancy | Answer addresses the question | 0.70 |
| Context precision | Retrieved chunks are useful | 0.65 |
| Context recall | Context covers ground truth | 0.65 |

All metrics computed by prompting the judge model, not the RAGAS Python library.
This avoids a heavy dependency and works model-agnostically.

## Maintenance

Golden dataset (`eval/golden-dataset.jsonl`) must be curated and expanded as
new use cases are added. Target: ≥20 Q&A pairs per use case.
Each metric alert threshold can be tuned per use case via CloudWatch alarm config.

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

- **Update (10-11-2026):** as built, the evaluation doesn't retrieve or ask the use cases. It answers each golden-dataset question from the dataset's own `contexts` with a generic prompt, so context precision and recall score the dataset, not retrieval, and a drop can't point at retrieval as this ADR intends. It also reads one dataset for the whole deployment. Scoring each use case's own retrieval and answers is FR-25's gap in the requirements; this ADR gets an amendment when that's built.
- **Update (10-11-2026):** the thresholds are now a setting, `evaluationThresholds`, used by both the Lambda's emails and the alarms. Answer relevancy's default is 0.45, not 0.70: it compares Titan Text Embeddings v2 vectors, which score questions that mean the same thing around 0.5–0.7, so 0.70 alarmed on every run.

## Alternatives considered

- **The RAGAS library in the Lambda.** Rejected for the reasons under Consequences: package size, OpenAI-first model setup and API churn. It gives standard, widely used metrics whose scores can be compared with published results.
- **The RAGAS library in a container image.** A Lambda packaged as a container image can be up to 10 GB, which removes the size limit; the Bedrock setup and API churn remain. Not considered in September 2026; worth weighing when FR-25 reworks the evaluation and amends this ADR.
- **Bedrock Model Evaluation only.** Managed, with built-in metrics (correctness, completeness, helpfulness and others), but its results go to S3, not CloudWatch, so there are no alarms. Kept as the `"bedrock"` and `"both"` evaluation modes.
