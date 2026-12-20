# ADR-027: Hybrid Search and Reranking

**Date:** 10 Dec 2026  
**Status:** Accepted (reranking built 12 Dec 2026, with a use case's own rerank model; keyword search on OpenSearch Serverless built 13 Dec 2026, with a per-use-case switch)  
**Deciders:** Platform Engineering  
**Requirement:** FR-49 in the [requirements](../../requirements.md)

> **Updated 20 Dec 2026.** The platform no longer has default models: since 17 Dec 2026 the deployer sets all four in `env.<env>.json`, and synth fails until they do ([ADR-028](ADR-028-no-default-models.md)). Where point 1 compares the rerank Region with "the default models", read the EU inference profiles the docs use as examples. Reranking never had a default model: with none set, nothing is reranked.

---

## Context

Retrieval finds passages by meaning only. `inbound-rag` embeds the question and asks the use case's backend for the nearest vectors. Every caller goes through it: `simple-rag`, each `pipeline` step, the document search tool of the `strands` and `managed-agent` runtimes, and the nightly evaluation.

This has two weaknesses:

- **Exact terms get missed.** A question about a product code, a policy number or a person's name can miss the passage that holds it, because vectors capture meaning, not spelling.
- **The nearest vectors aren't always the most useful passages.** The model gets the top few by vector distance, in that order.

Keyword (BM25) search fixes the first, and a reranking model fixes the second. But the three backends can't do the same things:

| Backend | Keyword search | Notes |
|---|---|---|
| Bedrock Knowledge Bases | Only on an OpenSearch Serverless store with a filterable text field | The Knowledge Base the Foundation stack creates stores its vectors in S3 Vectors ([ADR-019](ADR-019-bedrock-knowledge-bases-backend.md)), so it can only search by meaning |
| OpenSearch Serverless | Yes | Each index already maps the chunk's `text` as a text field, so existing indexes can be searched by keyword |
| S3 Vectors (the default) | No | It's a vector store only |

Bedrock's Rerank API offers two models, Amazon Rerank 1.0 and Cohere Rerank 3.5. **Neither is offered in eu-west-1 or eu-west-2.** In Europe, both are offered only in eu-central-1 (Frankfurt). Cohere Rerank 3.5 is also offered in us-east-1, where Amazon Rerank 1.0 isn't. Cohere Rerank 3.5 costs $2.00 per 1,000 queries, and Amazon Rerank 1.0 about $1.00, going by third-party pricing pages. One query can hold up to 100 passages.

---

## Decision

**Every backend gets reranking. Only OpenSearch Serverless gets keyword search. Both are done in `inbound-rag`, so every runtime gets them without changes.**

1. **Reranking is a deployment setting: a rerank model and the Region to call it in.** With no model set, nothing is reranked. The Region can differ from the deployment's. A European deployment calls eu-central-1, so passages stay in EU Regions, as the default models' do ([ADR-017](ADR-017-eu-inference-profiles.md)). IAM grants `bedrock:InvokeModel` on that one model in that Region. `bedrock:Rerank` itself is granted on all resources, as AWS's examples do, with a cdk-nag acknowledgement saying why.
2. **A use case can choose its own rerank model, or turn reranking off,** with registry settings. Turning it off suits a use case whose documents are short answers that vector search already ranks well. Choosing a model follows the rules for answer models: the deployment can list the rerank models use cases may choose, and IAM grants only those; with no list, any rerank model offered in the rerank Region can be chosen. The registry refuses a model the deployment doesn't allow, and a use case whose model is later taken off the list is reranked with the deployment's model instead. Every use case uses the deployment's rerank Region.
3. **Reranking works the same on every backend.** `inbound-rag` asks the backend for more passages than the use case's `topK` (no more than 100, so each rerank is billed as one query). It reranks them against the question and keeps the best `topK`. Each passage's `score` becomes its rerank score. The Knowledge Base's own reranking option isn't used, so every backend behaves the same and the Region can be chosen.
4. **If the rerank call fails, the passages keep their search order.** The question is still answered, the failure is logged, and a metric counts it.
5. **On OpenSearch Serverless, a keyword search runs alongside the vector search.** `inbound-rag` runs a `match` query on `text` beside the kNN query, with the same embedding model filter, and merges the two lists with reciprocal rank fusion in code. Reranking, when on, runs on the merged list. It's always on for this backend, so there's no setting.
6. **S3 Vectors and the Knowledge Base the platform creates search by meaning only.** The docs say so, and point use cases that depend on exact codes or names to the OpenSearch Serverless backend. Reranking over a wider set of passages still helps them, but it can't find a passage the vector search didn't return.
7. **The example config and the docs suggest Amazon Rerank 1.0.** It costs about half as much as Cohere Rerank 3.5, and both are offered in eu-central-1. A deployer can choose Cohere Rerank 3.5 instead, for example in us-east-1, where Amazon Rerank 1.0 isn't offered. The code has no default model: with none set, nothing is reranked (point 1).
8. **The judge's own Knowledge Base search isn't reranked.** With `judgeGroundingSource: "bedrock-kb"`, the judge searches its Knowledge Base itself, not through `inbound-rag`. Its passages are only used to check an answer, so reranking them would add cost without changing what users get.

---

## Consequences

### Positive

- Every runtime and the nightly evaluation get better-ordered passages, from one change in one Lambda
- Use cases on OpenSearch Serverless find exact names, codes and IDs
- No index is rebuilt, and no new resource is created: OpenSearch indexes already have a searchable text field, and reranking is an API call
- A failed rerank never fails a question

### Negative

- **The default backend gets no keyword search.** Deployments on S3 Vectors, and on the Knowledge Base the platform creates, get reranking only
- **Each question makes a call to another Region** in deployments whose own Region has no rerank model, which adds some latency
- Reranking costs about $1.00 for every 1,000 questions with Amazon Rerank 1.0, or $2.00 with Cohere Rerank 3.5, on top of the model's tokens
- Testing keyword search on a deployment needs an OpenSearch Serverless collection, which costs about $350 a month whether it's used or not. dev runs on S3 Vectors, so a test needs a collection for a few hours, then deleting
- More models to keep track of: Bedrock can retire a rerank model like any other, and use cases can name their own. The daily model lifecycle check covers the deployment's rerank model and every use case's, in the rerank Region

### Not decided here

- **How many passages to rerank.** About four times `topK` is a starting point, to be checked against cost and latency on dev
- **The setting names.** They follow the usual config and registry rules when the work is built
- **Keyword search on a Knowledge Base passed in with `bedrockKnowledgeBaseId`.** If it stores its vectors in OpenSearch Serverless, `Retrieve` could ask for `HYBRID` search, but the platform can't tell which store a Knowledge Base uses without looking it up
- **How much latency the cross-Region call adds.** To be measured on dev

---

## Update (12 Dec 2026): reranking is built

Points 1, 3, 4, 7 and 8 are built, and point 2 in part: a use case can turn reranking off, but can't yet choose its own rerank model. Point 5, keyword search on OpenSearch Serverless, isn't built yet. FR-49 tracks both.

Two of the questions left open above are settled:

- **The setting names.** The deployment sets `rerankModelId` and `rerankRegion`, and a use case turns reranking off with `enableReranking: false`, named like its other switches (`enableSemanticCache`, `enableLlmJudge`)
- **How many passages to rerank.** Four times `ragTopK`, at most 100, as a constant in `inbound-rag`. `inbound-rag` publishes `RerankLatency` so the cross-Region call's cost in time can be measured

---

## Update (12 Dec 2026): a use case can choose its rerank model

Point 2 is now built in full. A use case chooses its own model with `rerankModelId` in the registry, and the deployment can list the ones it may choose with `allowedRerankModelIds`. The registry refuses any other, IAM grants only those in `rerankRegion`, and a use case whose model is later taken off the list is reranked with the deployment's model. The daily model lifecycle check covers every use case's rerank model and the listed ones, in `rerankRegion`.

**With no list, "any rerank model offered in the rerank Region" means the two the platform knows,** Amazon Rerank 1.0 and Cohere Rerank 3.5, plus the deployment's own. Granting `bedrock:InvokeModel` on every foundation model in `rerankRegion` would let `inbound-rag` call any model there, not only rerank models, and the registry couldn't tell a rerank model from any other ID. A new rerank model is chosen by listing it in `allowedRerankModelIds`. The platform can't tell which of the two are offered in `rerankRegion` (Amazon Rerank 1.0 isn't in us-east-1): a use case on one that isn't fails to rerank and keeps its search order, the rerank failures alarm fires, and the daily check reports it. A deployer who wants to rule that out lists only the models offered there.

---

## Update (13 Dec 2026): keyword search is built, with a switch

Point 5 is built, with one change: **a use case can turn keyword search off,** with `enableKeywordSearch: false` in the registry, named like `enableReranking`. Point 5 said it would always be on, with no setting. It's still on by default for every use case on OpenSearch Serverless, but:

- A use case whose questions come in everyday words, over documents that use the same words for different things, can get passages that match the words but not the question. It needs a way out that doesn't mean moving to another store
- The nightly evaluation can then compare a use case with keyword search on and off, which is the only way to tell whether it helps that use case's documents

The setting has no effect on the other stores, and the admin console shows its checkbox only for a use case on OpenSearch Serverless.

How it's built:

- **The two searches are separate requests,** one after the other. OpenSearch Serverless doesn't offer `_msearch`, and running them in parallel threads would lose the X-Ray tracing of each
- **The merge is in the vector store code** (`hybrid_query` on the OpenSearch store), which `inbound-rag` calls, so the store's request signing and hit IDs stay in one place. Each passage's `score` becomes its reciprocal rank fusion score (k = 60), unless reranking replaces it
- **Both searches fetch as many passages as are wanted:** `topK`, or four times `topK` when reranking, so reranking sees both lists merged
- `inbound-rag` logs whether a search used keywords (`keyword_search` on `rag_retrieval_complete`), and the store logs how many passages only the keyword search found (`opensearch_hybrid_search`)

---

## Alternatives considered

- **OpenSearch's own hybrid query, with a search pipeline that normalises and combines the scores.** OpenSearch Serverless has supported this since August 2025. But it needs a search pipeline created and kept in step on each collection, with more permissions. Its normalisation also depends on how the two kinds of score are spread. Reciprocal rank fusion in code uses only the order of each list, so it needs neither
- **A keyword index of the platform's own beside S3 Vectors** (for example, terms in DynamoDB). That's building and running a search engine, for a backend chosen because it's cheap and simple
- **Making OpenSearch Serverless the default backend.** About $350 a month before any use. S3 Vectors stays the default so that a deployment costs little when idle
- **Cohere Rerank 3.5 in the example config.** It's offered in more Regions, but costs twice as much, and the two models haven't been compared on the platform's own documents. dev's test documents are too few to show a difference
- **One rerank model for the whole deployment.** Simpler, with only two models to choose from. But use cases differ in cost and language needs, and the answer model can already be chosen per use case, so the rerank model follows the same rules
- **A rerank Region per use case.** Both models are offered in the same Regions in Europe, so it would add a setting without a use
- **Reranking with an LLM, such as the judge model.** It costs more per question, takes longer and is less consistent than a model built for ranking
- **The Knowledge Base's built-in reranking for the `bedrock-kb` backend.** It would make that backend behave differently from the others, and one rerank step for every backend is less to test
