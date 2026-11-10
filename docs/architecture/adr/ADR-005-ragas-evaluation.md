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

## Updates

- **Update (10-11-2026):** as built, the evaluation doesn't retrieve or ask the use cases. It answers each golden-dataset question from the dataset's own `contexts` with a generic prompt, so context precision and recall score the dataset, not retrieval, and a drop can't point at retrieval as this ADR intends. It also reads one dataset for the whole deployment. Scoring each use case's own retrieval and answers is FR-25's gap in the requirements; this ADR gets an amendment when that's built.
- **Update (10-11-2026):** the thresholds are now a setting, `evaluationThresholds`, used by both the Lambda's emails and the alarms. Answer relevancy's default is 0.45, not 0.70: it compares Titan Text Embeddings v2 vectors, which score questions that mean the same thing around 0.5–0.7, so 0.70 alarmed on every run.
