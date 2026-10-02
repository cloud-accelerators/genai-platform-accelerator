# Data Flows

---

## Document Ingestion Pipeline

Documents are uploaded to S3 and processed automatically — no manual trigger required. Each use case has its own S3 prefix and OpenSearch index namespace, so knowledge is fully isolated between use cases.

```mermaid
flowchart LR
    Upload(["S3 upload\ns3://accelerator-knowledge-{acct}-{region}\n/documents/{useCaseId}/file.pdf"])

    subgraph ingestion ["ingestion Lambda"]
        Extract["Extract text\n(pypdf / Textract)"]
        Chunk["Sentence-boundary chunking\n(semantic coherence preserved)"]
        Embed["Embed each chunk\n(Bedrock Titan)"]
    end

    OS[("OpenSearch Serverless\nkNN index\n{useCaseId} namespace")]
    DDB[("DynamoDB\nbluprint-ingestion\nstatus per documentId")]

    Upload -->|"S3 ObjectCreated event"| Extract
    Extract --> Chunk --> Embed
    Embed -->|"PUT vectors + text"| OS
    ingestion -->|"PROCESSING → COMPLETE (or FAILED)"| DDB
```

**Chunking strategy:** sentence-boundary by default (ADR-003). Preserves semantic coherence compared to fixed word-count splits. Configurable per use case via `chunkStrategy` in the registry.

**Re-ingestion:** uploading a new version of a file to the same S3 key triggers re-processing. The ingestion Lambda upserts by document ID.

---

## RAG Retrieval Path

Retrieval-Augmented Generation (RAG) is the technique the Accelerator uses to ground LLM responses in your organisation's private knowledge. Rather than relying on what the model learned during training, each query first retrieves the most relevant chunks from your indexed documents, injects them into the prompt alongside the user's question, and then calls Bedrock. The model answers using your content — not general internet knowledge.

The path runs in two contexts: inside `simple-rag` for synchronous queries, and inside `agent-dispatcher → runtime` for async agent runtimes (bedrock-agent, strands). In both cases the same `inbound-rag` Lambda handles retrieval and the same `llm-judge` Lambda validates the response before it is returned or cached.

```mermaid
flowchart TB
    Q(["User query"])

    subgraph cache ["Semantic Cache (DynamoDB)"]
        CK["Compute cache key\nuseCaseId : hash(query)"]
        CLookup{"Similarity ≥\nsimilarityThreshold\n(default 0.92)?"}
    end

    subgraph retrieval ["Retrieval (inbound-rag)"]
        EmbedQ["Embed query\n(Bedrock Titan)"]
        KNN["Vector store query\n(OpenSearch kNN or S3 Vectors)\ntop-k chunks · useCaseId namespace"]
    end

    subgraph generation ["Generation (Bedrock)"]
        Prompt["Augmented prompt\n[system prompt]\n[retrieved chunks]\n[conversation history]\n[user query]"]
        Bedrock["Amazon Bedrock\nConverse API\n(primary or fallback model)"]
    end

    subgraph postprocess ["Post-processing"]
        LJ["llm-judge\n(score 1–5)"]
        CStore["Store in\nsemantic cache"]
        Audit["Audit record\n(accelerator-metrics)"]
        HITL["HITL Workflow SFN\n(see request-flows.md)"]
    end

    Answer(["Response\n{answer, sources, judgeScore}"])

    Q --> CK --> CLookup
    CLookup -->|"cache hit"| Answer
    CLookup -->|"cache miss"| EmbedQ
    EmbedQ --> KNN
    KNN -->|"chunks + metadata"| Prompt
    Q --> Prompt
    Prompt --> Bedrock --> LJ
    LJ -->|"score ≥ threshold"| CStore & Audit
    CStore & Audit --> Answer
    LJ -->|"score < threshold"| HITL
```

**Model failover:** `invoke_model` and `invoke_model_stream` both accept a `fallback_model_id`. On a retryable error (throttling, service unavailable) the call is retried with the fallback. The `circuit-breaker` Lambda tracks per-model failure counts in DynamoDB and promotes the fallback model globally once `modelFailoverThreshold` is exceeded — without requiring a redeploy.

**Multi-turn sessions:** conversation history is retrieved from `accelerator-conversations` (keyed by `sessionId`) and injected into the prompt. Sessions skip the semantic cache to avoid returning stale answers mid-conversation.

---

## Vector Store Backends

`inbound-rag` uses a pluggable `VectorStore` abstraction. The active backend is selected by the `VECTOR_STORE_BACKEND` environment variable set at deploy time — no code changes required to switch.

```mermaid
flowchart TB
    subgraph ingest ["Document Ingestion (ingestion Lambda)"]
        S3Ev["S3 PutObject\n/documents/{useCaseId}/file"]
        Chunk["extract · chunk · embed\nBedrock Titan Embed Text v2"]
        S3Ev -->|"S3 ObjectCreated"| Chunk
    end

    subgraph retrieval ["RAG Retrieval (inbound-rag Lambda)"]
        Backend{VECTOR_STORE_BACKEND}
        OS["OpenSearchVectorStore\nAOSS kNN — HNSW index\nany top-K · all distance metrics\n~$350/month minimum OCU cost"]
        S3V["S3VectorStore\nS3 Vectors query_vectors\ntop-K ≤ 100 · cosine only\npay-per-query — no minimum cost"]
        Backend -->|"opensearch (default)"| OS
        Backend -->|"s3vectors"| S3V
    end

    Chunk -->|"put_vectors\nactive backend only"| Backend
    Result(["top-k chunks + sources\nreturned to simple-rag or agent-dispatcher"])
    OS --> Result
    S3V --> Result
```

| | OpenSearch Serverless | S3 Vectors |
|---|---|---|
| **Cost model** | ~$350/month minimum (OCU floor) | Per GB stored + per query — no floor |
| **Best for** | Production, high-volume, strict SLAs | Dev/test, low-volume, cost-sensitive |
| **Max top-K** | Unlimited | 100 |
| **Distance metrics** | cosine, dot product, L2 | cosine, euclidean |
| **CDK support** | L2 constructs | L1 only (`CfnResource`, CDK ≥ 2.259.0) |

See [ADR-007](adr/ADR-007-s3-vectors-pluggable-store.md) for stale-chunk deletion strategy and metadata layout.

---

## Evaluation Pipeline

RAG quality can degrade silently — a new document added to the knowledge base can push a previously well-ranked chunk down, a system prompt change can shift response style, or embedding model drift can reduce retrieval precision. None of these show up as errors; the platform keeps serving responses, but the answers get worse.

The evaluation pipeline catches this by running a fixed set of known-good Q&A pairs through the live retrieval and generation stack every night, scoring each answer with `llm-judge`, and emitting the results to CloudWatch. Alarms fire when faithfulness or relevancy drop below threshold, giving the team an early signal before users notice.

Runs nightly via an EventBridge schedule. Scores against the golden dataset using RAGAS-style metrics (faithfulness, relevancy, precision, recall).

```mermaid
flowchart LR
    EB(["EventBridge\nnightly schedule"])
    GD(["eval/golden-dataset.jsonl\n(Q&A pairs per use case)"])

    subgraph evaluation ["evaluation Lambda"]
        Run["Run each Q&A pair\nthrough inbound-rag + Bedrock"]
        Score["Score with llm-judge\n(faithfulness · relevancy\nprecision · recall)"]
        Emit["Emit CloudWatch metrics\n(EMF)"]
    end

    CW[("CloudWatch\ndashboard + alarms")]

    EB --> evaluation
    GD --> evaluation
    Run --> Score --> Emit --> CW
```

Golden dataset lives in `eval/golden-dataset.jsonl` — 8 Q&A pairs (4 × cfo-assistant, 4 × hr-assistant) in RAGAS JSONL format. Add new pairs when adding use cases or changing system prompts.
