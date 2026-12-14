# Choosing a Vector Store

Every use case answers from the documents uploaded for it, and the vector store is where their passages are kept and searched. The platform supports three, chosen with `vectorStoreBackend` in `env.<env>.json`. This guide helps you choose one, set it up, and change it later. Every setting is listed in the [configuration reference](../configuration.md#vector-store-retrieval-backend); what an index is in each store, and the document types each reads, are in [Documents and knowledge indexes](documents-and-knowledge-indexes.md#knowledge-indexes).

---

## Which to choose

| Your situation | Choose | Why |
|---|---|---|
| A Knowledge Base you already run, or AWS parsing and chunking the documents for you | `bedrock-kb` | Bedrock reads, splits, embeds and indexes each document; with a parsing model it also reads scanned pages and images. The platform creates the Knowledge Base, or uses yours |
| Large indexes or a high, steady query volume, with a VPC | `opensearch` | An always-on OpenSearch Serverless collection. It costs about $350/month even when idle, and needs `serviceNetwork: "vpc"` |
| Most deployments, and any you're trying out | `s3vectors` (the default) | Nothing to run and no minimum cost: you pay for what's stored and searched. The platform controls how documents are split |
| Most use cases on one store, and a few on a Knowledge Base | `s3vectors` or `opensearch`, with `enableBedrockKnowledgeBase: true` | Each use case chooses ([letting use cases choose](#letting-use-cases-choose)) |
| Questions about exact names, codes or IDs, such as product codes or policy numbers | `opensearch` | The only store that also searches by keyword, so it finds the passage that holds the exact term (8) |

If you're not sure, start with `s3vectors`. It works in every network setup, and a use case can move to a Knowledge Base later without a deploy once `enableBedrockKnowledgeBase` is on.

## What each gives you

| | Bedrock Knowledge Base (`bedrock-kb`) | OpenSearch Serverless (`opensearch`) | S3 Vectors (`s3vectors`) |
|---|---|---|---|
| **Can a single use case choose it?** | Yes (1) | No: whole deployment only | Yes (1) |
| **Document types** | PDF, Word, Excel, HTML, CSV, text, Markdown (3) | PDF, Word, HTML, CSV, text, Markdown | PDF, Word, HTML, CSV, text, Markdown |
| **Embedding model** | The deployment's, or your own Knowledge Base's | The deployment's | The deployment's |
| **Minimum monthly cost** | None (2) | About $365 (2) | None: you pay for what's stored and searched |
| **Network** | Public or VPC | VPC only | Public or VPC |
| **Reranking** | With `rerankModelId` (6) | With `rerankModelId` (6) | With `rerankModelId` (6) |
| **Search** | By meaning only (7) | By meaning and by keyword (8) | By meaning only (7) |
| **Splitting documents into passages** | Done by Bedrock | Chosen per use case (5) | Chosen per use case (5) |
| **Text in scanned pages** | Found only with a parsing model (4) | Found, with Amazon Textract | Found, with Amazon Textract |

1. A use case can set its own `vectorStoreBackend` to a store the deployment has. A Knowledge Base is there when `vectorStoreBackend` is `bedrock-kb` or `enableBedrockKnowledgeBase` is `true`; S3 Vectors when `vectorStoreBackend` is `s3vectors` or the platform creates a Knowledge Base, which keeps its vectors in S3 Vectors ([letting use cases choose](#letting-use-cases-choose)).
2. The Knowledge Base the platform creates stores its vectors in S3 Vectors, so you pay only for what's stored and searched, as with `s3vectors`. With a parsing model, each page of a PDF also costs about $0.005, once, when the document is ingested ([running costs](../running-costs.md#knowledge-base-parsing)). OpenSearch Serverless bills at least 2 OCUs (about $350 a month) plus its VPC endpoint (about $15 a month), whether it's used or not.
3. Word means `.docx` in every store, and also the older `.doc` in a Knowledge Base; Excel (`.xlsx`, `.xls`) is read only by a Knowledge Base. HTML means `.html` and `.htm`, except that a Knowledge Base doesn't read `.htm` ([document types](documents-and-knowledge-indexes.md#document-types)).
4. Bedrock's default parser reads only the text layer of a document, so a scanned page is lost. Set `knowledgeBaseParsingModelId` for the Knowledge Base the platform creates, or choose a foundation-model parser on your own one. OpenSearch Serverless and S3 Vectors read scanned pages with Amazon Textract.
5. The platform splits documents itself, by each use case's `chunkStrategy`: `semantic` (the default), `hierarchical` or `fixed`. A Knowledge Base uses Bedrock's default chunking and ignores `chunkStrategy`.
6. A Bedrock rerank model reorders each search's passages, the same way on every store, and a use case can turn it off ([reranking search results](documents-and-knowledge-indexes.md#reranking-search-results)). It sends each question and its passages to `rerankRegion`, which for a European deployment is eu-central-1, as no rerank model is offered in eu-west-1 or eu-west-2. Leave `rerankModelId` unset if data must stay in the deployment's Region. With `serviceNetwork: "vpc"`, that call leaves through the NAT or other egress, because VPC endpoints only serve their own Region.
7. A search by meaning can miss a passage that holds an exact product code, policy number or name, and reranking can't bring back a passage the search didn't find. S3 Vectors only stores vectors, and the Knowledge Base the platform creates keeps its vectors in S3 Vectors, so neither can search by keyword. Use cases whose questions depend on exact terms belong on OpenSearch Serverless.
8. Each search also looks for the question's words in the passages (BM25), and the two lists are merged, so a passage that holds an exact code or name is found even when its meaning is like many others. A use case can turn it off ([keyword search](documents-and-knowledge-indexes.md#keyword-search)). [How keyword search and reranking work together](documents-and-knowledge-indexes.md#how-keyword-search-and-reranking-work-together) shows what each store's searches do with each setting.

In every store, each use case searches only its own documents, a reviewer's approved answers are added for later questions, and deleting a document removes its passages.

---

## Setting it up

Set `vectorStoreBackend` before the first deploy, as below, then deploy as in the [deployment guide](deployment.md). To change it on a deployment that already has documents, see [Changing it later](#changing-it-later).

### S3 Vectors

The default: leave `vectorStoreBackend` out, or set `"s3vectors"`. The Foundation stack creates the S3 Vectors bucket, and ingestion creates an index in it for each use case's `knowledgeIndexName` when its first document arrives.

### A Knowledge Base the platform creates

```json
{
  "vectorStoreBackend": "bedrock-kb"
}
```

The Foundation stack creates `<appName>-knowledge-base`. It keeps its vectors in an `<appName>-bedrock-kb` index in the S3 Vectors bucket, embeds with `embeddingModelId`, and reads the knowledge bucket's `documents/` folder with Bedrock's default chunking. The index's vector size comes from the embedding model: the models supported are listed in `EMBEDDING_DIMENSIONS` in `config.ts`. Deploy Foundation first, then Knowledge and Orchestration, which pick up its ID.

**Reading scanned pages.** Bedrock's default parser reads only a document's text, so a scanned page, or a page that's an image inside a digital PDF, is lost. Set `knowledgeBaseParsingModelId` to a vision model, such as `eu.anthropic.claude-haiku-4-5-20251001-v1:0`, and Bedrock has it read each page as an image. Bedrock can't change the parser of a data source, so changing the setting replaces the data source: the new one reads every document again as soon as Foundation deploys, and the old one goes with its passages. The data source's ID is kept in the `/<appName>-knowledge-base-data-source` SSM parameter, which ingestion reads when it syncs, so Knowledge and Orchestration don't need deploying again.

To keep `s3vectors` or `opensearch` for the deployment and add a Knowledge Base for the use cases that choose it, set `"enableBedrockKnowledgeBase": true` instead.

### A Knowledge Base of your own

Bring your own Knowledge Base when you want to manage it yourself: its vector store, chunking or parser. The platform still owns the documents. Your Knowledge Base reads them from the platform's knowledge bucket, and ingestion writes each document's metadata file and starts the sync, as it does for the Knowledge Base the stack creates. What yours needs:

| Part | What it needs |
|---|---|
| Data source | An S3 data source on `<appName>-knowledge-<account>-<region>` with the inclusion prefix `documents/`, so the review and feedback files elsewhere in the bucket aren't indexed. A data deletion policy of `DELETE`, so a deleted document's passages go with it |
| Embedding model | Any the Knowledge Base supports. It needn't be `embeddingModelId`, which the platform still uses for the semantic cache |
| Metadata | `indexName` must stay filterable, since retrieval filters on it to keep use cases apart. With S3 Vectors, make Bedrock's own `AMAZON_BEDROCK_TEXT` and `AMAZON_BEDROCK_METADATA` keys non-filterable when you create the index, or a long passage goes over the index's limit on filterable metadata |
| Parser | Chosen on the data source. Bedrock's default reads only text; to read scanned pages, choose a foundation model, as `knowledgeBaseParsingModelId` does for the Knowledge Base the stack creates |
| Service role | Read access to `documents/` in the knowledge bucket, `bedrock:InvokeModel` on the embedding and parsing models (and `bedrock:GetInferenceProfile` when the parser is an inference profile), and access to the vector store |

The commands below create one that stores its vectors in a new S3 Vectors bucket, embeds with Titan Text Embeddings v2 and parses with Claude Haiku 4.5 through its `eu` inference profile. Change the models to suit your Region. First set the variables, from the repository root with the virtual environment active:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
export VB="${APP}-own-kb-${ACCOUNT}-${REGION}"
export EMBED="amazon.titan-embed-text-v2:0"
export PARSER="eu.anthropic.claude-haiku-4-5-20251001-v1:0"
export PARSER_MODEL="anthropic.claude-haiku-4-5-20251001-v1:0"
```

Create the vector bucket and its index, with a vector size to match the embedding model (1024 for Titan v2):

```bash
aws s3vectors create-vector-bucket --vector-bucket-name "${VB}"
aws s3vectors create-index --vector-bucket-name "${VB}" --index-name knowledge --data-type float32 --dimension 1024 --distance-metric cosine --metadata-configuration '{"nonFilterableMetadataKeys":["AMAZON_BEDROCK_TEXT","AMAZON_BEDROCK_METADATA"]}'
```

Create the Knowledge Base's service role:

```bash
cat > kb-trust.json <<EOF
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"bedrock.amazonaws.com"},"Action":"sts:AssumeRole",
 "Condition":{"StringEquals":{"aws:SourceAccount":"${ACCOUNT}"},"ArnLike":{"aws:SourceArn":"arn:aws:bedrock:${REGION}:${ACCOUNT}:knowledge-base/*"}}}]}
EOF
cat > kb-policy.json <<EOF
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":"s3:GetObject","Resource":"arn:aws:s3:::${APP}-knowledge-${ACCOUNT}-${REGION}/documents/*"},
 {"Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::${APP}-knowledge-${ACCOUNT}-${REGION}","Condition":{"StringLike":{"s3:prefix":["documents/*"]}}},
 {"Effect":"Allow","Action":"bedrock:InvokeModel","Resource":"arn:aws:bedrock:${REGION}::foundation-model/${EMBED}"},
 {"Effect":"Allow","Action":["bedrock:InvokeModel","bedrock:GetInferenceProfile"],"Resource":["arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/${PARSER}","arn:aws:bedrock:*::foundation-model/${PARSER_MODEL}"]},
 {"Effect":"Allow","Action":["s3vectors:PutVectors","s3vectors:GetVectors","s3vectors:DeleteVectors","s3vectors:QueryVectors","s3vectors:GetIndex"],"Resource":"arn:aws:s3vectors:${REGION}:${ACCOUNT}:bucket/${VB}/index/knowledge"}]}
EOF
aws iam create-role --role-name "${APP}-own-kb-${REGION}" --assume-role-policy-document file://kb-trust.json
aws iam put-role-policy --role-name "${APP}-own-kb-${REGION}" --policy-name knowledge-base --policy-document file://kb-policy.json
```

Create the Knowledge Base. A new role takes a few seconds to reach Bedrock: if this fails with "unable to assume the given role", wait ten seconds and run it again. Note the ID it prints:

```bash
aws bedrock-agent create-knowledge-base --name "${APP}-own-kb" --role-arn "arn:aws:iam::${ACCOUNT}:role/${APP}-own-kb-${REGION}" --knowledge-base-configuration "{\"type\":\"VECTOR\",\"vectorKnowledgeBaseConfiguration\":{\"embeddingModelArn\":\"arn:aws:bedrock:${REGION}::foundation-model/${EMBED}\"}}" --storage-configuration "{\"type\":\"S3_VECTORS\",\"s3VectorsConfiguration\":{\"indexArn\":\"arn:aws:s3vectors:${REGION}:${ACCOUNT}:bucket/${VB}/index/knowledge\"}}" --query knowledgeBase.knowledgeBaseId --output text
```

Then its data source, with the Knowledge Base's ID in place of `KB0000000`. Note the ID this prints too:

```bash
export KB_ID=KB0000000
aws bedrock-agent create-data-source --knowledge-base-id "${KB_ID}" --name knowledge --data-deletion-policy DELETE --data-source-configuration "{\"type\":\"S3\",\"s3Configuration\":{\"bucketArn\":\"arn:aws:s3:::${APP}-knowledge-${ACCOUNT}-${REGION}\",\"inclusionPrefixes\":[\"documents/\"]}}" --vector-ingestion-configuration "{\"parsingConfiguration\":{\"parsingStrategy\":\"BEDROCK_FOUNDATION_MODEL\",\"bedrockFoundationModelConfiguration\":{\"modelArn\":\"arn:aws:bedrock:${REGION}:${ACCOUNT}:inference-profile/${PARSER}\"}}}" --query dataSource.dataSourceId --output text
```

Leave out `--vector-ingestion-configuration` to keep Bedrock's default parser, and the `GetInferenceProfile` statement with it.

Set both IDs in `env.<env>.json`, alongside `"vectorStoreBackend": "bedrock-kb"` or `"enableBedrockKnowledgeBase": true`:

```json
{
  "bedrockKnowledgeBaseId": "KB0000000",
  "bedrockKnowledgeBaseDataSourceId": "DS0000000"
}
```

**On a new deployment**, deploy as usual. **On a deployment whose Foundation stack created a Knowledge Base**, switching to yours deletes that one and its index, and with `bedrock-kb` as the deployment's backend, the S3 Vectors bucket too. A use case that chose `s3vectors` must move to `bedrock-kb` first ([letting use cases choose](#letting-use-cases-choose)), because CloudFormation can't delete a bucket with indexes in it. Then deploy the stacks that import the bucket before Foundation, so its export can go:

```bash
cd src/infra
npx cdk deploy ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} --exclusively --context env=${ENV} --require-approval never
npx cdk deploy ${STACK}UseCases-${ENV} --exclusively --context env=${ENV} --require-approval never
npx cdk deploy ${STACK}Foundation-${ENV} --context env=${ENV} --require-approval never
cd ../..
```

Leave out the UseCases line if you don't deploy the example stacks. Once Foundation has deployed, sync the data source once, so your Knowledge Base reads the documents already in the bucket, with the metadata files ingestion wrote for them:

```bash
aws bedrock-agent start-ingestion-job --knowledge-base-id "${KB_ID}" --data-source-id DS0000000 --query ingestionJob.ingestionJobId --output text
```

From then on, ingestion syncs it whenever a document is uploaded or deleted. The data source's ID is kept in the `/<appName>-knowledge-base-data-source` SSM parameter, so a later change of data source needs only a Foundation deploy.

### OpenSearch Serverless

```json
{
  "serviceNetwork": "vpc",
  "vectorStoreBackend": "opensearch"
}
```

Set both **before the first deploy**. The Foundation stack creates the collection and its VPC endpoint, and the collection accepts requests only through that endpoint. The Knowledge and Orchestration stacks each add a data access policy (`<appName>-data-know`, `<appName>-data-orch`) that names the roles of their Lambdas that use it. Synth refuses `opensearch` with `serviceNetwork: "public"` ([Choosing a network setup](choosing-a-network.md)). The collection bills at least 2 OCUs, about $350/month, even when idle, so choose it for the query volume or index size it handles, not for a dev deployment.

Once it's deployed, [Running on OpenSearch Serverless](opensearch-serverless.md) covers checking it works, looking after it, and switching to it or back on a running deployment.

One difference from S3 Vectors: the collection shows a new passage in searches only after it next refreshes its index, usually a few seconds after it's written. Ingestion waits up to a minute for that, so a document is usually searchable once its ingestion is `COMPLETE`. The first passages in a newly created index can take a couple of minutes, longer than the wait, so after creating or rebuilding an index, give questions a few minutes ([details](opensearch-serverless.md#when-something-goes-wrong)).

---

## How the Knowledge Base backend works

The other two stores are searched by the platform's own Lambdas. With a Knowledge Base, Bedrock does the work, and the platform tells it what changed:

- **Keeping use cases apart.** One Knowledge Base serves every use case. When a document is uploaded to `documents/<useCaseId>/`, ingestion writes `<document>.metadata.json` beside it with the use case's `knowledgeIndexName`, and retrieval filters on that value, so a use case only sees the documents ingested for its index. A document added to the bucket some other way, without its metadata file, isn't returned to any use case: upload it again under `documents/<useCaseId>/`.
- **Ingestion.** Ingestion starts a sync of the data source and waits for it. The document's status in `<appName>-ingestion` is `SYNCING` while it runs (`bkbJobId` holds the job), then `COMPLETE` or `FAILED`. Bedrock runs one sync per data source at a time, so ingestion waits for one that's already running; if that doesn't finish within the Lambda's time, the document shows `WAITING_FOR_SYNC` and SQS retries it. A sync that outlasts the Lambda leaves `SYNCING`: check the job in the Bedrock console.
- **Deleting a document** deletes its metadata file and syncs again, which removes it from the Knowledge Base: `DELETING`, then `DELETED`.
- **Reviewers' corrections.** When a reviewer adds an approved answer to the knowledge base, the feedback loop saves it as `documents/<useCaseId>/corrections/correction-<reviewId>.txt`, and ingestion syncs it like any other document.

If a document doesn't show up in answers, see [Document Ingestion Failures](../runbooks/document-ingestion-failures.md).

---

## Letting use cases choose

A use case can keep its documents in a different store from the deployment's, by setting `vectorStoreBackend` in its registry entry (`POST /registry`, the admin console, or the `SimpleRagUseCase` construct's prop). Ingestion, retrieval and the feedback loop then use that store for its documents. It must be one the deployment created, and the registry refuses any other:

| The deployment's store | Use cases can choose |
|---|---|
| `bedrock-kb`, with a Knowledge Base of your own | `bedrock-kb` |
| `bedrock-kb`, with the Knowledge Base the platform creates | `bedrock-kb` or `s3vectors` (the Knowledge Base's bucket) |
| `opensearch` | `opensearch`; also `bedrock-kb` and `s3vectors` with `enableBedrockKnowledgeBase: true` |
| `s3vectors` | `s3vectors`; also `bedrock-kb` with `enableBedrockKnowledgeBase: true` |

OpenSearch Serverless can only be the deployment's store, because the collection costs the same whether one use case uses it or all of them. Changing a use case's store moves its documents to the new one in the background ([changing a use case's index](documents-and-knowledge-indexes.md#knowledge-indexes)). Agent runtimes that call `inbound-rag` directly (Strands tools) don't send the use case's store, so they search the deployment's. The design, and the alternatives considered, are in [ADR-019](../architecture/adr/ADR-019-bedrock-knowledge-bases-backend.md).

---

## Changing it later

Changing the deployment's store leaves the new one empty: every document has to be ingested again. Once the deploy has finished, the re-ingestion script does it for every use case that follows the deployment's store, those with no `vectorStoreBackend` of their own ([after the switch](#after-the-switch)). Set these once per terminal, from the repository root in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

**Between `s3vectors` and a Knowledge Base the platform creates.** The S3 Vectors bucket exists in both, so it isn't deleted. Switching back to `s3vectors` removes the Knowledge Base outputs that Knowledge and Orchestration use, so deploy those two on their own before Foundation:

```bash
cd src/infra
npx cdk deploy ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} --exclusively --context env=${ENV} --require-approval never
npx cdk deploy ${STACK}Foundation-${ENV} --context env=${ENV} --require-approval never
cd ../..
```

If you deploy the example stacks, add `${STACK}UseCases-${ENV}` to the first command: it imports the same outputs. [CDK deploy failures](../runbooks/cdk-deploy-failures.md) explains the error you'd get otherwise.

**To or from OpenSearch Serverless.** This is disruptive, so the simplest route is a new deployment. On an existing one:

- **Cross-stack references can block a plain redeploy.** With `enableBedrockKnowledgeBase`, the S3 Vectors bucket stays either way, and [Running on OpenSearch Serverless](opensearch-serverless.md#switching-a-running-deployment-to-it) has the deploy order in both directions. Without it, the Knowledge, Orchestration and UseCases stacks import the vector bucket or collection ARN from Foundation, and CloudFormation won't remove an export that's still in use. Destroy those stacks first (`cdk destroy`), then deploy everything again from Foundation.
- **The old store isn't cleaned up for you.** CloudFormation can only delete the S3 Vectors bucket once it's empty, and the platform's own indexes are created at runtime, not by CloudFormation. Delete them (`aws s3vectors list-indexes`, `delete-index`) before switching away from `s3vectors`.
- **Everything has to be ingested again,** with the script below.

**To a Knowledge Base of your own** from one the platform created: see [the deploy order above](#a-knowledge-base-of-your-own).

### After the switch

Run the re-ingestion script with the store the deployment used before, as `--from`. For each use case that follows the deployment's store, it takes the use case's passages out of the old store, if it's still there, then ingests its documents and reviewed answers into the new one. Without `--queue`, it only lists the use cases and how many documents each has:

```bash
python src/scripts/reingest_knowledge.py ${ENV} backend --from s3vectors
python src/scripts/reingest_knowledge.py ${ENV} backend --from s3vectors --queue
```

Ingestion runs in the background; follow it as in [re-ingesting after a deployment change](../runbooks/knowledge-indexes.md#re-ingesting-after-a-deployment-change).

---

**Next:** upload documents for a use case and check they're found ([Documents and knowledge indexes](documents-and-knowledge-indexes.md#knowledge-indexes)). If ingestion fails, see [Document Ingestion Failures](../runbooks/document-ingestion-failures.md).
