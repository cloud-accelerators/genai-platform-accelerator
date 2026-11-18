# ADR-002: Semantic Cache Implementation

**Date:** 15-09-2026  
**Status:** Accepted, with noted migration path  
**Deciders:** Platform Engineering  
**Requirements:** FR-13 and FR-78 in the [requirements](../../requirements.md)

---

## Context

We need a semantic cache that returns verified answers to queries that are
semantically similar (not just identical) to previously answered questions.
Options evaluated:
- DynamoDB scan + client-side cosine similarity
- OpenSearch kNN query (same collection as the RAG index)
- Amazon ElastiCache for Redis with RediSearch VSS
- Dedicated vector DB (Pinecone, Weaviate)

## Decision

Start with **DynamoDB scan + client-side cosine similarity**, with a documented
migration path to **OpenSearch kNN** when the cache grows beyond ~5,000 entries.

## Reasons

1. **Zero new infrastructure.** DynamoDB is already deployed for the metrics and
   HITL tables. Adding a third table has no operational overhead.

2. **Acceptable at launch scale.** At <1,000 cached entries, a scanned similarity
   check takes ~150ms — well within the orchestrator's 60-second timeout and
   below human perception for an async response.

3. **Simple to reason about.** Client-side cosine similarity is 10 lines of
   Python. An OpenSearch kNN query requires managing index mappings, ANN tuning
   (HNSW parameters), and SigV4 auth. Not the right trade-off for v1.

## Migration path

When `accelerator-semantic-cache` scan latency exceeds 300ms (monitor via
CloudWatch metric `SemanticCacheLookupDuration`):

1. Create a `cache-index` in the existing OpenSearch Serverless collection
   with `knn_vector` mapping (same dimension as the knowledge index).
2. Backfill existing DynamoDB entries by re-embedding and indexing.
3. Update `semantic-cache/src/handler.py` to use the kNN path.
4. Keep DynamoDB as the source of truth for cache TTL management.

## Cache lookup flow

```mermaid
flowchart TB
    Query(["Incoming query"])
    Skip{"Multi-turn session?\nsessionId present"}
    Embed["Embed query\nBedrock Titan"]
    Scan["Scan accelerator-semantic-cache\nfiltered to useCaseId namespace"]
    Cosine["Client-side cosine similarity\nfor each cached entry"]
    Hit{"max similarity ≥\nsimilarityThreshold\ndefault 0.92?"}
    CacheHit(["Return cached answer\nno Bedrock invocation"])
    Continue["Continue to inbound-rag\n+ Bedrock + llm-judge"]
    Store["Store answer in cache\nonly if judgeScore ≥ threshold\nand no information is missing"]

    Query --> Skip
    Skip -->|"yes — skip cache entirely"| Continue
    Skip -->|"no"| Embed --> Scan --> Cosine --> Hit
    Hit -->|"yes"| CacheHit
    Hit -->|"no"| Continue --> Store
```

**Update (18-11-2026):** each cached answer also records `embeddingModel`, and a
lookup only compares with entries from the current embedding model, or untagged
ones stored before the tag existed, so a changed `embeddingModelId` never matches
a question against another model's vector.

**Amended 04-11-2026.** Testing in dev found that the lookup never applied the
namespace filter shown above: entries didn't record their use case, so a
question could be answered from another use case's cached answer and documents.
Entries now store their `namespace` (the use case ID), and the lookup scans only
that namespace, reading past the first page up to 5,000 entries. Answers the
judge marks `informationMissing` (they say any of what was asked isn't in the
documents) are no longer stored, so a document uploaded later is used straight
away rather than after the entry expires. The judge first returned a broader
`answersQuestion`, but in dev it marked "the policy contains no provisions on
bereavement leave" as answering about half the time; the narrower question was
right in every one of 36 live checks.

## Trade-offs

- DynamoDB scan does not scale beyond ~10k entries without noticeable latency.
- Cosine similarity computed in Lambda uses Lambda CPU — negligible at low volume,
  adds ~10–20ms per 1000 entries.
- This is a conscious "build for now, migrate when needed" decision.
