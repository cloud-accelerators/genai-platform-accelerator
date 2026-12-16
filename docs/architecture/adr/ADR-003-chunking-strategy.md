# ADR-003: Chunking Strategy — Semantic by Default

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-9 in the [requirements](../../requirements.md)

---

## Context

Fixed word-count chunking (ADR initial scaffold) splits documents at arbitrary
word boundaries, destroying semantic coherence. A sentence split across two
chunks produces retrieval results where neither chunk contains a complete thought.

## Decision

Default to **semantic chunking** (sentence-boundary splits). Each use case can
override to `fixed` or `hierarchical` via the registry.

| Strategy | When to use |
|---|---|
| `fixed` | High-volume ingestion where speed matters more than precision |
| `hierarchical` | Long structured documents (policies, manuals) where section context matters |
| `semantic` | General-purpose document Q&A — best quality/cost ratio |

## Trade-offs

Semantic chunking is ~3× slower than fixed at ingest time (sentence tokenisation).
At typical enterprise document volumes (<10k docs) this is unnoticeable.
For bulk imports, `fixed` is available as an override.
