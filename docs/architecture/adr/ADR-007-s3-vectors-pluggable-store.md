# ADR-007: S3 Vectors as a Pluggable Alternative Vector Store

**Date:** 15 Sep 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-11 in the [requirements](../../requirements.md)

---

## Context

The Accelerator uses Amazon OpenSearch Serverless as its vector store for RAG
(ingestion + kNN retrieval). OpenSearch Serverless has a minimum cost of ~$700/month
(two OCUs per collection) regardless of query volume. For teams exploring the
Accelerator or running low-traffic use cases, this is a significant operational cost.

Amazon S3 Vectors reached general availability on 15 Jul 2025. It is a
purpose-built vector store with no minimum compute cost — you pay only for
storage (per GB) and query throughput (per query). The boto3 client is
`s3vectors`; the resource type is `AWS::S3Vectors::VectorBucket`.

S3 Vectors limitations relevant to the Accelerator:
- Distance metrics: `cosine` and `euclidean` only (no dot product)
- Max top-K: 100 per query
- Max vector dimensions: 4,096 (Titan Embed Text v2 produces 1,536)
- No L2 CDK constructs (L1 only via `CfnResource`; requires CDK ≥ 2.259.0)
- No delete-by-query — stale chunk deletion requires tracking chunk keys externally

---

## Decision

Introduce a `VectorStore` abstraction (strategy pattern) in `services/shared/src/utils.py`
with two implementations:

| Implementation | Class | When to use |
|---|---|---|
| Amazon S3 Vectors | `S3VectorStore` | Dev/test, low-volume, cost-sensitive |
| OpenSearch Serverless | `OpenSearchVectorStore` | Production, high-volume, strict SLAs |

The active backend is selected via the `VECTOR_STORE_BACKEND` environment variable:
- `"opensearch"` (default) — no behaviour change from before this ADR
- `"s3vectors"` — routes all indexing and retrieval through S3 Vectors

*Update 07 Nov 2026:* the default is now `s3vectors`, not `opensearch` as written above
and in the diagram below. It has been the configuration default since the repository's
first commit (02 Oct 2026). S3 Vectors has no minimum cost, which suits dev and smaller
deployments; OpenSearch Serverless remains the choice for high-volume production use. The backend is now set by
`vectorStoreBackend` in config, and a third backend, Amazon Bedrock Knowledge Bases, was
added, with each use case able to choose its own (ADR-019). `BedrockAgentUseCase` and the
IT Service Desk example, mentioned in the 30 Sep 2026 update below, were removed with the
`bedrock-agent` runtime (ADR-020).

### RAG retrieval and ingestion paths

```mermaid
flowchart TB
    subgraph ingest ["Document Ingestion (ingestion Lambda)"]
        S3Ev["S3 PutObject\n/documents/{useCaseId}/file"]
        Chunk["extract · chunk · embed\nBedrock Titan Embed"]
        S3Ev -->|"S3 ObjectCreated"| Chunk
    end

    subgraph retrieval ["RAG Retrieval (inbound-rag Lambda)"]
        Backend{VECTOR_STORE_BACKEND}
        OS["OpenSearchVectorStore\nAOSS kNN query\nany top-K · all distance metrics\n~$700/month minimum"]
        S3V["S3VectorStore\nS3 Vectors query_vectors\ntop-K ≤ 100 · cosine only\nno minimum cost"]
        Backend -->|"opensearch (default)"| OS
        Backend -->|"s3vectors"| S3V
    end

    Chunk -->|"put_vectors\nactive backend only"| Backend
    Result(["top-k chunks + sources\nto simple-rag or agent-dispatcher"])
    OS --> Result
    S3V --> Result
```

### Configuration

Set `"vectorStoreBackend": "opensearch"` or `"s3vectors"` in `env.<env>.json`.
The CDK Foundation stack conditionally provisions the S3 vector bucket (via `CfnResource`)
only when `"s3vectors"` is selected. OpenSearch Serverless is always provisioned.

*Update 30 Sep 2026:* OpenSearch Serverless is now provisioned only when `"opensearch"`
is selected, together with its VPC endpoint. An empty collection still bills the 2-OCU
minimum (about $350/month at $0.24/OCU-hour — the ~$700 figure above was the older
4-OCU minimum), which defeated the purpose of choosing S3 Vectors. `BedrockAgentUseCase`
knowledge bases (such as the IT Service Desk example) now store their vectors in
an S3 Vectors index created in the Accelerator's vector bucket, or in the
collection when the backend is `opensearch`.

### Index lifecycle

One S3 vector bucket is shared across all use cases. Individual indexes (one per
`knowledgeIndexName`) are created lazily on the first `put_vectors` call
(`_ensure_index` in `S3VectorStore`). This avoids deploy-time provisioning for
indexes whose use cases may never be activated.

### Stale chunk deletion

S3 Vectors has no equivalent of OpenSearch's `_delete_by_query`. Two strategies:

1. **Direct key deletion (preferred):** On each successful ingestion, the ingestion
   Lambda stores the list of `chunk_id`s in the DynamoDB `accelerator-ingestion` table
   (`chunkKeys` attribute). On re-upload of the same document, those stored keys are
   retrieved and passed directly to `delete_vectors`. This works for any document size.

2. **Query-filter fallback:** If `chunkKeys` are missing (e.g., for documents ingested
   before this ADR), `delete_by_document` falls back to querying with a `documentId`
   filter and deleting what it finds, 100 chunks (the top-K limit) per query, until none
   are left. The query vector is a unit vector, since a cosine index rejects an
   all-zero one. A warning is logged when this path deletes anything.

**Update (13 Dec 2026):** OpenSearch Serverless has no `_delete_by_query` either,
and the `OpenSearchVectorStore` written for it had never run against a real
collection. Checking its calls against the service's documentation before the
first deploy, and then the dev system tests, found that the managed service
differs from self-managed OpenSearch in seven ways the store and the stacks now follow:

- **Deleting a document's chunks.** There's no `_delete_by_query`, so the store
  searches for the document's chunks by `documentId` and deletes them with
  `_bulk`.
- **Document IDs.** A `VECTORSEARCH` collection chooses each document's ID and
  refuses `PUT <index>/_doc/<id>`, so chunks are written with `POST` and keep
  their own ID in a `chunkId` field. A second write of the same chunk adds a
  copy instead of replacing it, so each writer deletes first: ingestion deletes
  a document's old chunks before indexing it again, and the feedback loop
  deletes a reviewed answer's earlier copy before writing it.
- **Signing.** Every request must carry `x-amz-content-sha256`, which botocore's
  `SigV4Auth` doesn't add.
- **Network.** A collection's data plane is reached through an OpenSearch
  Serverless-managed VPC endpoint (`AWS::OpenSearchServerless::VpcEndpoint`).
  An EC2 interface endpoint for `com.amazonaws.<region>.aoss` is the control
  plane's, and the collection's network policy can't let requests in through it.
- **Searches see a change late.** A write or a delete shows in searches only
  after the index next refreshes, and the collection can't be asked to refresh
  (`_refresh` isn't a supported operation). The dev system tests caught this:
  questions asked straight after ingestion found nothing, and a delete straight
  after found nothing to delete, leaving the passage searchable. So writers wait:
  ingestion marks a document `COMPLETE` only once a `_count` sees all its
  passages, and `DELETED` once it sees none; the feedback loop waits the same way
  for a reviewed answer. The wait is up to 60 seconds, then logs
  `opensearch_not_yet_searchable` and carries on, because the change is stored.
  Every later delete then finds what it's looking for.
- **A write to a missing index creates it.** The new index has no kNN mapping,
  so searches can't use it. The store checked each index once per Lambda
  container, so after a rebuild or move deleted an index from another Lambda, a
  warm container wrote to the missing index and created a broken one; the dev
  system tests' rebuild caught this. The store now checks the index exists
  (`HEAD`) before every write, as the S3 Vectors store does, and creates it with
  its mapping when it doesn't. A delete also takes a while to finish: an index
  created again under the same name 4 seconds after its delete was broken for
  as long as it lasted (18 minutes on dev). The check before each write found it
  and writes to it succeeded, but searches never saw its passages and the index
  list didn't show it. So a rebuild waits 90 seconds after deleting the index
  before it queues the documents again. As a safety net, a writer whose passages
  never show because their index has gone fails, so SQS tries again.
- **Data access.** IAM's `aoss:APIAccessAll` isn't enough: a data access policy
  must also name each role. Knowledge and Orchestration each create one for the
  roles of their own Lambdas that use the store. One policy in Foundation would
  need roles from stacks deployed after it, and the documentation doesn't say
  that naming the account's root grants every role in it.

Because the collection accepts requests only through its VPC endpoint, nothing
outside the VPC can read or change it, operators included: the
`knowledge-index` Lambda lists and deletes its indexes for them.

### Metadata layout

Each vector is stored with filterable and non-filterable metadata:

| Category | Keys |
|---|---|
| Filterable (≤2 KB/vector) | `documentId`, `useCaseId`, `source`, `embeddingModel` |
| Non-filterable (10 keys/index) | `text`, `title`, `chunkType`, `parentId`, `sectionIdx`, `childIdx`, `chunkIndex`, `ingestedAt` |

Filterable fields enable the stale-chunk fallback filter. Non-filterable fields
hold large text content that would otherwise consume the 2 KB filterable budget.

**Update (18 Nov 2026):** each vector also records `embeddingModel`, the model that
made it, in S3 Vectors and OpenSearch Serverless alike, and every search filters
to the current model's vectors, or untagged ones stored before the tag existed.
Two models' vectors are then never compared, even at the same vector size
(Titan Text v2 and Cohere v3 are both 1,024), which would give meaningless
matches without an error. A per-vector tag was chosen over a record per index
because it needs no extra table, stays with the data and goes when the index is
deleted. Changing the model means deleting the indexes and re-ingesting (model
access runbook, Changing the embedding model).

---

## Consequences

**Positive:**
- Teams can use the Accelerator with near-zero storage cost during exploration.
  S3 Vectors is priced per GB and per query — no baseline compute cost.
- Switching between backends requires only a config change and re-deployment.
  No code changes, no data migration tooling provided (out of scope).
- The `VectorStore` abstraction makes it straightforward to add a third backend
  (e.g., Pinecone, pgvector) by implementing the three-method interface.

**Negative / risks:**
- S3 Vectors top-K is capped at 100. Use cases with `ragTopK > 100` must use
  OpenSearch. The router does not enforce this — configure responsibly.
- The stale-chunk direct-delete path depends on `chunkKeys` being stored in
  DynamoDB. If the ingestion table record is deleted manually, the next re-upload
  will fall back to the 100-result query path and may leave orphaned vectors.
- S3 Vectors CDK support is L1 only. The `CfnResource` call will fail if the
  CloudFormation resource type is not yet available in the target region.
- Cosine similarity only — not an issue for Titan embeddings (normalised by default)
  but worth noting if the embedding model is changed.
- On OpenSearch Serverless, ingesting a document takes a few seconds longer:
  it waits until searches see the passages (above). A wait that runs out, logged
  as `opensearch_not_yet_searchable`, leaves a short window in which a question
  misses the document or a delete misses its passages. On dev the wait ran out
  most often for the first passages in a newly created index, which took a
  couple of minutes to show.

---

## What was NOT changed

- OpenSearch Serverless is still provisioned regardless of the selected backend.
  It can be left with no indexes if `s3vectors` is chosen, but it incurs cost.
  Teams that exclusively use S3 Vectors should remove the OpenSearch collection
  from `foundation.ts` manually — that optimisation is out of scope for this ADR.
- The `inbound-rag` Lambda's event contract is unchanged. Callers always send
  `{"query": ..., "topK": ..., "indexName": ...}` and receive `{"chunks": [], "sources": []}`.
- The `ingestion` Lambda's S3 trigger and DynamoDB status tracking are unchanged.
  Only the vector indexing path is routed through the abstraction.
