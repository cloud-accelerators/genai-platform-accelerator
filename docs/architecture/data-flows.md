# Data Flows

---

## Document Ingestion Pipeline

Documents are uploaded to S3 and processed automatically — no manual trigger required. Each use case has its own S3 prefix and, unless it's set to share another use case's, its own index (its `knowledgeIndexName`), so knowledge is isolated between use cases that don't share one ([knowledge indexes](../guides/documents-and-knowledge-indexes.md#knowledge-indexes)). This diagram shows the S3 Vectors and OpenSearch Serverless path; for a use case on a Bedrock Knowledge Base, see [Vector Store Backends](#vector-store-backends).

```mermaid
flowchart LR
    Upload(["S3 upload\ns3://{appName}-knowledge-{acct}-{region}\n/documents/{useCaseId}/file.pdf"])

    subgraph ingestion ["ingestion Lambda"]
        Extract["Extract text\n(PDF text, or Textract for scans;\nWord, HTML, CSV, text)"]
        Chunk["Sentence-boundary chunking\n(semantic coherence preserved)"]
        Embed["Embed each chunk\n(embeddingModelId)"]
    end

    VS[("S3 Vectors or OpenSearch Serverless\nthe use case's index\n(knowledgeIndexName)")]
    DDB[("DynamoDB\n{appName}-ingestion\nstatus per documentId")]

    Upload -->|"S3 ObjectCreated → SQS"| Extract
    Extract --> Chunk --> Embed
    Embed -->|"put vectors + text"| VS
    ingestion -->|"PROCESSING → COMPLETE (or FAILED)"| DDB
```

**Chunking strategy:** sentence-boundary by default (ADR-003). Preserves semantic coherence compared to fixed word-count splits. Configurable per use case via `chunkStrategy` in the registry.

**Re-ingestion:** uploading a new version of a file to the same S3 key triggers re-processing. The ingestion Lambda deletes the document's previous chunks, using the chunk keys recorded in `<appName>-ingestion`, then indexes the new version.

---

## RAG Retrieval Path

Retrieval-Augmented Generation (RAG) is the technique the Accelerator uses to ground LLM responses in your organisation's private knowledge. Rather than relying on what the model learned during training, each query first retrieves the most relevant chunks from your indexed documents, injects them into the prompt alongside the user's question, and then calls Bedrock. The model answers using your content — not general internet knowledge.

The path runs in two contexts: inside `simple-rag` for synchronous queries, and inside `agent-dispatcher → runtime` for async agent runtimes (`strands` and `managed-agent`). In both cases the same `inbound-rag` Lambda handles retrieval and the same `llm-judge` Lambda validates the response before it is returned or cached.

```mermaid
flowchart TB
    Q(["User query"])

    subgraph cache ["Semantic Cache (DynamoDB)"]
        CK["Compute cache key\nuseCaseId : hash(query)"]
        CLookup{"Similarity ≥\nsimilarityThreshold\n(default 0.92)?"}
    end

    subgraph retrieval ["Retrieval (inbound-rag)"]
        EmbedQ["Embed query\n(embeddingModelId)"]
        KNN["Use case's backend\n(S3 Vectors, OpenSearch Serverless kNN\nor Bedrock KB Retrieve)\ntop-k chunks · knowledgeIndexName"]
    end

    subgraph generation ["Generation (Bedrock)"]
        Prompt["Augmented prompt\n[system prompt]\n[retrieved chunks]\n[conversation history]\n[user query]"]
        Bedrock["Amazon Bedrock\nConverse API\n(primary or fallback model)"]
    end

    subgraph postprocess ["Post-processing"]
        LJ["llm-judge\n(score 1–5)"]
        CStore["Store in\nsemantic cache"]
        Audit["Audit record\n({appName}-metrics)"]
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
    LJ --> Audit
    LJ -->|"score ≥ threshold"| CStore
    CStore --> Answer
    LJ -->|"score < threshold"| HITL
```

**Model failover:** `invoke_model` and `invoke_model_stream` both accept a `fallback_model_id`. On a retryable error (throttling, service unavailable) the failure is counted per model in DynamoDB, and the call is retried with the fallback. A streamed answer is retried only if no text has been sent, and an agent only if it hasn't called a tool other than document search, so neither text nor a change is repeated. Wherever a request's models are chosen (the router, each pipeline step and the judge), `choose_models` reads the model's failures in the last 15 minutes; once they reach `modelFailoverThreshold`, the fallback is called first, until the failures stop ([ADR-010](adr/ADR-010-model-failover.md)).

**Multi-turn sessions:** each conversation is its own session, started by a question without a `sessionId` and owned by the caller who started it; its history is retrieved from `<appName>-conversations` (keyed by `sessionId`) and injected into the prompt. Sessions skip the semantic cache to avoid returning stale answers mid-conversation.

---

## Retries and back-off

Retries the platform controls back off exponentially with random jitter, so calls that failed together don't all retry at the same moment. What's retried depends on whether a second attempt could do the work twice:

| Where | Retried | Back-off | Not retried, and why |
|---|---|---|---|
| A golden question in the nightly evaluation | A question the use case didn't answer, such as one still throttled after the retries above | Once, after the other questions, one at a time | A second failure counts as a failed question, in the run's result and email |
| Calls to a runtime: the router, agent dispatcher, pipeline executor and nightly evaluation calling a runtime Lambda or the AgentCore Runtime, and the simple-rag runtime calling `inbound-rag` | Throttling only (`TooManyRequestsException`, `ThrottlingException`), counted by the `RuntimeInvokeThrottled` metric | 5 attempts, waiting 0.5, 1, 2 and 4 s, each plus a random extra of up to half again: 7.5 to 11 s in all | Timeouts and other errors: the run may already have started, and an agent run must never start twice |
| Document ingestion and the feedback loop (SQS) | Any failure | The message reappears after the queue's fixed visibility timeout, without back-off | After 3 attempts it moves to the queue's dead-letter queue |
| Model calls (Bedrock) | Throttling and service errors | 3 attempts with full jitter (boto3 standard mode), then up to 1 s of jitter and the fallback model; after repeated failures in 15 minutes, every request calls that model's fallback first | — |
| Other AWS calls from the Lambdas (DynamoDB, S3, retrieval and the judge) | Throttling and transient errors | boto3's default retries, with jitter | — |
| Step Functions Lambda tasks (agent execution and human review) | Throttling (`Lambda.TooManyRequestsException`) and Lambda's service errors | Full jitter: a random wait of up to 1, 2, 4, 8 and 16 s for throttles (at most about 30 s), and up to 2, 4, 8, 16, 32 and 64 s for service errors | Errors from the task's own code go to the failure step, which records the request as `FAILED`. The agent dispatch, post-processing and review-record tasks don't retry client timeouts or SDK errors, which can follow a started run: repeating them could run the agent twice or open a second review |
| The API itself (API Gateway) | Nothing on the server | — | If the router can't start, for example at the account's Lambda concurrency quota, the client gets `500`. Clients should retry `429` and `5xx` with exponential back-off and jitter, sending the same `X-Idempotency-Key` with every try, including the first, so that a retry isn't answered or run twice. If a retry gets `409`, the first request is still being processed, so try again shortly. Some `500`s are repeated on purpose ([retrying a request](../api-reference.md#retrying-a-request)) |

Retries cover brief bursts. Sustained load beyond the account's quotas still fails requests, so size the quotas for it ([From users to load](../design-envelope.md#from-users-to-load)).

---

## Vector Store Backends

Ingestion, `inbound-rag` and the feedback loop use the use case's backend: its `vectorStoreBackend` registry field, or else the deployment's `VECTOR_STORE_BACKEND`. A use case can choose any backend the deployment created ([letting use cases choose](../guides/choosing-a-vector-store.md#letting-use-cases-choose)). S3 Vectors and OpenSearch Serverless go through the `VectorStore` abstraction in `utils.py`; for Bedrock Knowledge Bases, Bedrock does the chunking, embedding and search.

Deleting a file from `documents/{useCaseId}/` sends an `ObjectRemoved` event down the same path. Ingestion deletes the document's chunks from the index its ingestion record names. For the Knowledge Base, it deletes the metadata file and syncs again instead.

```mermaid
flowchart TB
    S3Ev["S3 PutObject\n/documents/{useCaseId}/file"]
    Choose{"Use case's backend\n(registry field, else\nVECTOR_STORE_BACKEND)"}
    S3Ev -->|"S3 ObjectCreated → SQS\n→ ingestion Lambda"| Choose

    subgraph own ["Accelerator-managed index"]
        Chunk["extract · chunk · embed\n(embeddingModelId)"]
        S3V["S3VectorStore\nS3 Vectors query_vectors\ntop-K ≤ 100 · cosine\npay-per-query — no minimum cost"]
        OS["OpenSearchVectorStore\nAOSS kNN — HNSW index\nany top-K · all distance metrics\n~$350/month minimum OCU cost"]
        Chunk -->|"s3vectors (default)"| S3V
        Chunk -->|"opensearch"| OS
    end

    subgraph kb ["Bedrock Knowledge Base (one per deployment)"]
        Meta["write file.metadata.json\nindexName = knowledgeIndexName"]
        Sync["start data source sync\nwait · SYNCING → COMPLETE"]
        KBStore["Bedrock chunks + embeds\ninto the KB's S3 Vectors index"]
        Meta --> Sync --> KBStore
    end

    Choose -->|"s3vectors / opensearch"| Chunk
    Choose -->|"bedrock-kb"| Meta

    Retrieve["inbound-rag\nsearch the use case's backend\n(KB: Retrieve filtered on indexName)"]
    S3V --> Retrieve
    OS --> Retrieve
    KBStore --> Retrieve
    Result(["top-k chunks + sources\nreturned to simple-rag or agent-dispatcher"])
    Retrieve --> Result
```

| | S3 Vectors (default) | OpenSearch Serverless | Bedrock Knowledge Base |
|---|---|---|---|
| **Best for** | Most deployments; dev/test, low-volume, cost-sensitive | Production, high-volume, strict SLAs | Managed ingestion with no chunking to tune; Bedrock data source integrations |
| **CDK support** | L1 only (`CfnResource`, CDK ≥ 2.259.0) | L2 constructs | L1 (`CfnKnowledgeBase`, `CfnDataSource`) |
| **Chunking** | Accelerator: fixed, semantic or hierarchical | Accelerator: fixed, semantic or hierarchical | Bedrock's default chunking |
| **Cost model** | Per GB stored + per query — no floor | ~$350/month minimum (OCU floor) | No floor: the Knowledge Base the stack creates stores its vectors in S3 Vectors; Bedrock charges for embedding during syncs |
| **Distance metrics** | cosine, euclidean | cosine, dot product, L2 | cosine (the stack-created index) |
| **Max top-K** | 100 | Unlimited | 100 |
| **Per use case** | Yes | No — deployment-wide only | Yes |

See [ADR-007](adr/ADR-007-s3-vectors-pluggable-store.md) for the stale-chunk deletion strategy and metadata layout, and [ADR-019](adr/ADR-019-bedrock-knowledge-bases-backend.md) for the Knowledge Base design.

---

## Evaluation Pipeline

Runs nightly via an EventBridge schedule, in the Observability stack's `model-eval` Lambda. The nightly run finds every active simple-rag use case with a golden dataset at `eval/{useCaseId}/golden-dataset.jsonl` and starts one run of the Lambda for each. A run asks the use case each question through the simple-rag runtime, invoked directly with the settings the router would give it, so it spends no token budget, uses no cache and opens no reviews. The judge model then scores four RAGAS-style metrics on the passages retrieved and the answer: faithfulness, answer relevancy, context precision and context recall. It publishes the scores to CloudWatch, per use case and for the whole environment, where alarms fire when one is below its `evaluationThresholds` value or has fallen by 0.1 or more since the use case's last run of the same dataset, or when 20% or more of the questions got no answer, and emails that use case's scores ([what the scores measure](../runbooks/ragas-evaluation.md#what-the-scores-measure)).

```mermaid
flowchart LR
    EB(["EventBridge\nnightly schedule"])
    REG[("Use case registry")]
    GD(["eval/{useCaseId}/golden-dataset.jsonl\n(questions, correct answers)"])

    subgraph evaluation ["model-eval Lambda, one run per use case"]
        Ask["Ask each question\n(simple-rag runtime:\nretrieval + prompt + model)"]
        Score["Score with the judge model\n(faithfulness · relevancy\nprecision · recall)"]
        Emit["Publish scores\n(PutMetricData)"]
    end

    CW[("CloudWatch\ndashboard + alarms")]
    SNS(["Alerts topic\n(email)"])

    EB --> evaluation
    REG --> evaluation
    GD --> evaluation
    Ask --> Score --> Emit --> CW
    Score -->|below threshold or fallen| SNS
    CW -->|alarm| SNS
```

Each use case's golden dataset is at `eval/{useCaseId}/golden-dataset.jsonl` in the knowledge bucket; a use case without one isn't evaluated.
