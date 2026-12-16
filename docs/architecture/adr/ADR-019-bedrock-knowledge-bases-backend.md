# ADR-019: Bedrock Knowledge Bases as a Managed, Per-Use-Case Retrieval Backend

**Date:** 03 Nov 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirements:** FR-11 and FR-12 in the [requirements](../../requirements.md)

---

## Context

`vectorStoreBackend: "bedrock-kb"` let a deployment hand chunking, embedding and indexing to Amazon Bedrock Knowledge Bases instead of the Accelerator's own ingestion into S3 Vectors or OpenSearch Serverless ([ADR-007](ADR-007-s3-vectors-pluggable-store.md)). Smoke testing it in dev found that it only worked for a single use case with a hand-made Knowledge Base:

- The deployer had to create the Knowledge Base and its data source in the console, with settings that are easy to get wrong: the data source prefix, which metadata keys are filterable, and the index's vector size.
- Retrieval searched the whole Knowledge Base, so every use case saw every other use case's documents.
- Uploading several files at once failed, because Bedrock runs one sync per data source at a time.
- Ingestion never learned whether a sync finished, and reviewer corrections had nowhere to go.
- The backend was deployment-wide, so using a Knowledge Base for one use case meant using it for all of them. Switching backends also removed the S3 Vectors bucket, which failed while the bucket held indexes.

---

## Decision

**Bedrock Knowledge Bases is a managed backend that the Foundation stack provides, that individual use cases can choose, and that keeps use cases apart with a metadata filter.**

1. **The Foundation stack creates the Knowledge Base**, unless `bedrockKnowledgeBaseId` names an existing one. It stores its vectors in an `accelerator-bedrock-kb` index in the Accelerator's S3 Vectors bucket, sized from `embeddingModelId`, with Bedrock's text and metadata keys non-filterable. The data source syncs the knowledge bucket's `documents/` prefix. Foundation passes the IDs to the Knowledge and Orchestration stacks as outputs, and their permissions follow whether a Knowledge Base exists.
2. **One Knowledge Base serves every use case on it.** Ingestion writes `<document>.metadata.json` beside each upload with the use case's `knowledgeIndexName`, and `inbound-rag` filters `Retrieve` on it. This gives the same scoping an index gives the other backends.
3. **Ingestion owns the sync.** For each upload it writes the metadata file, starts a data source sync (waiting while another runs), waits for the result and records `SYNCING`, then `COMPLETE` or `FAILED`. If the Lambda runs out of time before it can start, SQS retries the document. Reviewer corrections are saved as documents under the use case's prefix, so they're synced like any other upload.
4. **Each use case can choose its backend.** A use case's `vectorStoreBackend` registry field picks any backend the deployment created; ingestion, retrieval and the feedback loop use it, and fall back to the deployment's. `enableBedrockKnowledgeBase` adds the Knowledge Base alongside another default backend. The registry rejects a backend the deployment didn't create.
5. **The S3 Vectors bucket exists whenever the stack creates a Knowledge Base**, so switching between `s3vectors` and `bedrock-kb` doesn't delete it.
6. **OpenSearch Serverless stays deployment-wide.** A collection costs about $350 a month whether one use case uses it or all of them, so it isn't offered per use case.

---

## Alternatives Considered

### A: One Knowledge Base, or one data source, per use case

Rejected. It scopes documents without metadata, but each new use case would need a CDK deploy, while use cases are registered at runtime through `POST /registry`. Bedrock also limits Knowledge Bases and data sources per account, and each Knowledge Base has its own role and index to manage.

### B: Filter retrieval on the S3 key prefix

Rejected. `Retrieve` filters on metadata. Filtering on the document's S3 location (`startsWith`) isn't supported for every vector store, and a prefix ties scoping to the use case ID instead of `knowledgeIndexName`, which use cases can share.

### C: Keep the Knowledge Base a console prerequisite

Rejected. It worked, but left the deployer to get the filterable metadata keys and the index size right by hand, with nothing in the stack to check them. An existing Knowledge Base is still supported through `bedrockKnowledgeBaseId`.

### D: Create the Knowledge Base on OpenSearch Serverless

Not done. It needs a vector index inside the collection, a network policy that lets Bedrock reach the VPC-only collection, and a data access policy. S3 Vectors gives the same managed pipeline without the collection's fixed cost. Recorded as FR-54 in the [requirements](../../requirements.md).

---

## Consequences

- A use case's documents need their metadata file to be returned. Documents added to the bucket another way, or ingested before this change, must be uploaded again under `documents/<useCaseId>/`.
- Every upload starts a sync of the whole `documents/` prefix. Syncs are incremental, so this is cheap, but uploads to Knowledge Base use cases are processed one sync at a time.
- Custom chunk strategies (`fixed`, `semantic`, `hierarchical`) don't apply to Knowledge Base use cases; Bedrock's default chunking is used.
- Strands tools that call `inbound-rag` directly don't send a use case's backend, so they search the deployment's.
- Judge grounding against the shared Knowledge Base (`judgeGroundingSource: "bedrock-kb"` with `judgeKnowledgeBaseId` set to it) must be scoped the same way. The judge filters on the use case's `knowledgeIndexName`, and for use cases it can't scope (not on the Knowledge Base, or nothing found) it falls back to the chunks retrieval found, logging and counting the fallback. Searching unfiltered would check answers against other use cases' documents; filtering with no fallback would send every answer of a use case on another backend to human review. Added after this decision as FR-16; see [Judge grounding source](../../configuration.md#judge-grounding-source).
- Teardown leaves the stack's own index to CloudFormation and deletes only the indexes ingestion created.

Built in #49, #52, #53 and #54, and tested side by side with an S3 Vectors use case in dev on 03 Nov 2026.
