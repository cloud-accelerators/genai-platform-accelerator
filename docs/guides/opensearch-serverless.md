# Running on OpenSearch Serverless

This guide picks up once you've chosen OpenSearch Serverless as the deployment's vector store (`vectorStoreBackend: "opensearch"`) in [Choosing a Vector Store](choosing-a-vector-store.md). It covers what the platform creates, switching a running deployment to it, checking it works, looking after it day to day, and switching back.

OpenSearch Serverless works differently from the other two stores in one way that shapes everything below: **the collection accepts requests only from inside the VPC.** You can't list its indexes, count a document's passages or delete an index from your own machine. The platform's Lambdas do those for you, and the commands below call them.

---

## What the platform creates

The Foundation stack creates the collection and the way into it; the Knowledge and Orchestration stacks each say which of their Lambdas may use it.

| Resource | Name | Stack | What it's for |
|---|---|---|---|
| Collection | `<appName>-kb` | Foundation | Holds one index per `knowledgeIndexName`. A `VECTORSEARCH` collection, so it chooses each passage's ID |
| Data access policies | `<appName>-data-know`, `<appName>-data-orch` | Knowledge, Orchestration | Name the roles of the Lambdas that store or search documents. OpenSearch Serverless refuses any role these don't name, whatever IAM allows |
| Encryption policy | `<appName>-enc-policy` | Foundation | Encrypts the collection with an AWS-owned key |
| Network policy | `<appName>-net-policy` | Foundation | Lets requests in only through the VPC endpoint |
| VPC endpoint | `<appName>-kb-vpce` | Foundation | OpenSearch Serverless's own kind of endpoint, in the VPC's private subnets. It also creates a Route 53 private hosted zone so the Lambdas find the collection through it |

The collection bills at least 2 OCUs, about $350 a month (about $0.50 an hour), from the moment it exists, whether it's used or not. The endpoint adds about $15 a month and its hosted zone about $0.50 ([running costs](../running-costs.md)). To try it out, create it for as long as you need it, then [switch back](#switching-back).

Set these once per terminal, from the repository root in the virtual environment (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

---

## Switching a running deployment to it

On a new deployment, set `vectorStoreBackend` before the first deploy, as in [Choosing a Vector Store](choosing-a-vector-store.md#opensearch-serverless), and skip to [checking it works](#checking-it-works).

On a running one, the steps depend on whether the S3 Vectors bucket stays. It stays when `enableBedrockKnowledgeBase` is `true`, because the Knowledge Base keeps its vectors there. Then:

1. In `env.<env>.json`, set `"vectorStoreBackend": "opensearch"` (`serviceNetwork` must already be `"vpc"`).
2. Deploy every stack. Foundation creates the collection first, which takes a few minutes:
   ```bash
   cd src/infra && npx cdk deploy --all --context env=${ENV} --require-approval never && cd ../..
   ```
3. Move the documents and reviewed answers of every use case that follows the deployment's store. The first command lists what it will do; the second starts it:
   ```bash
   python src/scripts/reingest_knowledge.py ${ENV} backend --from s3vectors
   python src/scripts/reingest_knowledge.py ${ENV} backend --from s3vectors --queue
   ```
   Each move deletes the use case's old S3 Vectors index once no other use case uses it.
4. [Check it works](#checking-it-works).

Without `enableBedrockKnowledgeBase`, the switch deletes the S3 Vectors bucket, and the Knowledge, Orchestration and UseCases stacks still import it, so a plain deploy fails. Follow [To or from OpenSearch Serverless](choosing-a-vector-store.md#changing-it-later) instead.

---

## Checking it works

Run these after the first deploy or a switch, in this order. Each starts where the one before left off.

**1. Every document is ingested.** Each record should be `COMPLETE`, with `chunks` above 0. Ingestion marks a document `COMPLETE` only once searches find all its passages, so from then on questions can find it:

```bash
aws dynamodb scan --table-name ${APP}-ingestion --query "Items[].{key: s3Key.S, status: status.S, chunks: chunksIndexed.N, error: errorMessage.S}" --output table
```

A document that's `FAILED` shows OpenSearch Serverless's reply in `error`; see [when something goes wrong](#when-something-goes-wrong). To ingest one again, copy it onto itself, with its key from the table in place of the one shown:

```bash
BUCKET=${APP}-knowledge-${ACCOUNT}-${REGION}
KEY=documents/my-use-case/my-document.pdf
aws s3 cp "s3://${BUCKET}/${KEY}" "s3://${BUCKET}/${KEY}" --metadata-directive REPLACE
```

**2. The collection holds the indexes you expect, and no others.** The daily orphaned index check lists every index it finds in each store:

```bash
aws lambda invoke --function-name ${APP}-knowledge-index --cli-binary-format raw-in-base64-out --payload '{"checkOrphans": true, "notify": false}' orphans.json
jq '.indexes, .orphans' orphans.json
```

`indexes.opensearch` should name one index for each use case with documents of its own (a use case that shares another's index uses that one), and `orphans` should be empty. After a switch to OpenSearch Serverless, `indexes.s3vectors` should hold only the Knowledge Base's own index (`<appName>-bedrock-kb`): the moves deleted the rest. An orphan is an index no registered use case uses; [Orphaned indexes](../runbooks/knowledge-indexes.md#orphaned-indexes) says what to do about one.

**3. Use cases answer from their documents.** Sign in as the test user, as in [step 6 of Getting started](../../README.md#6-register-your-first-use-case), which sets `API` and `TOKEN`, and ask a use case something only its documents answer, with its ID in place of `my-use-case`:

```bash
curl -s -X POST "${API}/query?useCaseId=my-use-case" -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" -d '{"query": "A question only its documents answer"}' | jq '{answer, sources}'
```

The answer should come from the documents, and `sources` should list them. An answer that says the documents don't cover it, with no sources, means its index is empty or missing: go back to step 1. If the command prints nothing at all, `API` or `TOKEN` isn't set in this terminal: sign in again.

**4. The collection isn't struggling.** A request it answers with a 429 or a 5xx is tried again up to three times, and each retry is logged. A few are normal; many more mean it's short of capacity:

```bash
aws logs filter-log-events --log-group-name /aws/lambda/${APP}-ingestion --start-time $(( ($(date +%s) - 7200) * 1000 )) --filter-pattern opensearch_request_retried --query 'length(events)'
```

**5. The system tests pass.** The `knowledge/` folder covers ingestion, search, keyword search, moves, rebuilds and the orphan check, and runs on OpenSearch Serverless as on S3 Vectors, except that its keyword search test runs only here. Start with it, then run the rest as in the [testing guide](testing.md#running-them):

```bash
pytest src/tests/system/knowledge --env ${ENV} -v -rs --color=yes 2>&1 | tee system-knowledge.log
```

---

## Day to day

Everything you'd do in the collection goes through the platform:

| What you want | How |
|---|---|
| Check a document's passages are stored | Its ingestion record's `chunksIndexed` ([checking it works](#checking-it-works), step 1) |
| Check a reviewed answer was added | The feedback loop's log for the review ([Verifying a correction was indexed](../runbooks/feedback-loop-failures.md#verifying-a-correction-was-indexed)) |
| Delete an orphaned index | The `knowledge-index` Lambda's `deleteIndex`, which refuses an index in use ([Delete it](../runbooks/knowledge-indexes.md#3-delete-it)) |
| Ingest every document again, after an embedding model change | `reingest_knowledge.py ${ENV} embedding-model` ([Re-ingesting after a deployment change](../runbooks/knowledge-indexes.md#re-ingesting-after-a-deployment-change)) |
| See which indexes exist | The orphan check's `indexes` ([checking it works](#checking-it-works), step 2) |

The daily orphan check runs at 07:30 UTC and emails the alert topic when it finds one, naming the command that deletes it.

---

## When something goes wrong

| What you see | Why | What to do |
|---|---|---|
| `HTTP Error 403` in an ingestion or feedback loop error | The Lambda's role isn't in its stack's data access policy, or lacks `aoss:APIAccessAll` | Redeploy that stack: Orchestration for ingestion, documents, use case deletion and `knowledge-index`; Knowledge for `inbound-rag` and the feedback loop |
| `HTTP Error 500` or `503`, with OpenSearch Serverless's reply | It kept refusing after three retries. Brief refusals right after an index is created are normal and retried | Ingest the document again ([step 1](#checking-it-works)). If it keeps happening, check step 4 for how often requests are retried |
| `opensearch_not_yet_searchable` in the ingestion or feedback loop log | Ingestion waits up to a minute for searches to see a document's passages (or, after a delete, to stop seeing them) before it marks the record. This time they hadn't yet | Nothing, usually: the change is stored and searches see it shortly. It's expected for the first documents in a newly created or rebuilt index, which can take a couple of minutes to show in searches. If it's frequent otherwise, the collection is short of capacity; check step 4's retries too |
| `URLError` or a timeout | The Lambda can't reach the collection: it isn't in the VPC's private subnets, or the endpoint's security group doesn't accept HTTPS from it | Check the Lambda's VPC settings and the `<appName>-kb-vpce` endpoint in the OpenSearch Service console (Serverless, VPC endpoints) |
| Use cases find nothing after a switch | Their documents weren't moved | Run the re-ingestion script ([switching](#switching-a-running-deployment-to-it), step 3), then check again |

The runbooks have more: [Document Ingestion Failures](../runbooks/document-ingestion-failures.md), [Feedback Loop Failures](../runbooks/feedback-loop-failures.md#vector-store-write-failure) and [Knowledge Indexes](../runbooks/knowledge-indexes.md).

---

## Switching back

These steps are for a deployment with `enableBedrockKnowledgeBase: true`, whose S3 Vectors bucket stayed while it ran on OpenSearch Serverless. Without it, Foundation has to create the bucket again before the other stacks can use it, so this deploy order fails: follow [To or from OpenSearch Serverless](choosing-a-vector-store.md#changing-it-later) instead.

Removing the collection removes the outputs the Knowledge, Orchestration and UseCases stacks import, so deploy those first, on their own, then Foundation:

1. In `env.<env>.json`, set `"vectorStoreBackend": "s3vectors"`.
2. Deploy the three stacks that import the collection, then Foundation, which deletes it:
   ```bash
   cd src/infra
   npx cdk deploy ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}UseCases-${ENV} --exclusively --context env=${ENV} --require-approval never
   npx cdk deploy ${STACK}Foundation-${ENV} --context env=${ENV} --require-approval never
   cd ../..
   ```
   Leave out `${STACK}UseCases-${ENV}` if you don't deploy the example stacks.
3. Move the documents back. The first command lists each use case's move and how many documents of its own it has; the second starts them:
   ```bash
   python src/scripts/reingest_knowledge.py ${ENV} backend --from opensearch
   python src/scripts/reingest_knowledge.py ${ENV} backend --from opensearch --queue
   ```
   The old indexes went with the collection, so each move only ingests. The `<appName>-knowledge-index` log shows it: each move's `move_queued` entry has `oldIndex` set to `store removed`.
4. [Check it works](#checking-it-works), with these differences:
   - **Step 1:** the same. A `FAILED` document shows S3 Vectors' error in `error`, not OpenSearch Serverless's reply.
   - **Step 2:** `indexes.s3vectors` should name one index for each use case with documents of its own, plus the Knowledge Base's own (`<appName>-bedrock-kb`). `indexes.opensearch` shouldn't be there at all, and `orphans` should be empty.
   - **Step 3:** the same.
   - **Step 4:** skip it. It watches the collection, which has gone.
   - **Step 5:** the same. The keyword search test is skipped, as only OpenSearch Serverless searches by keyword.
5. Check the collection has gone, so it no longer bills. This should list nothing:
   ```bash
   aws opensearchserverless list-collections --query "collectionSummaries[?name=='${APP}-kb'].name" --output text
   ```

**Next:** for how the store works under the hood and why it's built this way, see [ADR-007](../architecture/adr/ADR-007-s3-vectors-pluggable-store.md); to add documents to a use case, [Documents and knowledge indexes](documents-and-knowledge-indexes.md#knowledge-indexes).
