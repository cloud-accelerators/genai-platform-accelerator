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
