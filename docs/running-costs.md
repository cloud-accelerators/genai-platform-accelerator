# Running costs

These are rough, illustrative estimates to help you plan, not a quote. Your bill depends on your Region, traffic and configuration; use the [AWS Pricing Calculator](https://calculator.aws/) for your own figures.

**Assumptions:** AWS on-demand list prices in US dollars, excluding VAT and other taxes. AWS service charges only, for the resources this Accelerator creates. Not included: data transfer, and storage of retained CloudWatch logs. Questions go to `simple-rag` use cases answered by Claude Sonnet 4.6 and judged by Claude Haiku 4.5, through EU inference profiles. The platform has no default models: you choose them, and your costs follow their prices.

**Service network.** The biggest fixed cost depends on [`serviceNetwork`](configuration.md#service-network):

- **`public`** (the default): the Lambdas run outside any VPC. No VPC endpoints, and no NAT needed. The cheapest choice for dev.
- **`vpc`**: VPC interface endpoints are created for the features in use, about $15/month each. With `regional-waf` and pre-validation on that's three (~$45/month): add ~$15 for `execute-api` in the private network modes, or take off ~$15 with pre-validation and PII scrubbing both off. The private subnets also need a NAT or other egress from your Landing Zone, which isn't counted here: a NAT gateway is about $35/month plus data.

## Cost per question

Most of the bill is per question, and most of that is the AI models. With the defaults, which call Claude through EU cross-Region inference profiles (about 10% dearer than global ones):

| Step | Cost per question | Runs |
|---|---|---|
| Answer (Claude Sonnet 4.6) | ~$0.01–0.02 | When the answer doesn't come from the cache. Assumes ~2,000 input tokens (instructions, retrieved passages, question) and ~250–600 output tokens |
| Bedrock Guardrails | ~$0.001–0.002 | With each answer: content, topic and personal data checks on what the user typed and on the answer, at $0.15, $0.15 and $0.10 per 1,000 text units of up to 1,000 characters. The competitor word filter is free. Assumes a question of one text unit and an answer of one to three; earlier turns of a conversation add to the question |
| Comprehend pre-validation | ~$0.0006 | Every question, cached or not |
| Content check | Up to ~$0.003 | Each search and tool result, for a use case with `enableContentCheck` on: a guardrail with one content filter reads the text, at $0.15 per 1,000 text units of up to 1,000 characters. The figure is for five passages of about 3,000 characters |
| Judge (Claude Haiku 4.5) | ~$0.002–0.005 | With each answer: it reads the question, answer and sources |
| Judge's prompt-attack check | ~$0.0003–0.0006 | With each judged answer: a guardrail with one content filter reads the question and answer, at $0.15 per 1,000 text units |
| Reranking (Amazon Rerank 1.0) | ~$0.001 | Each search, with `rerankModelId` set and the use case not turning it off: once per `simple-rag` question, and once per search an agent makes. About $1.00 per 1,000 searches from third-party pricing pages, or $2.00 with Cohere Rerank 3.5; check the Bedrock pricing page for `rerankRegion` |
| Semantic cache lookup | Up to ~$0.0006 | Every question that doesn't continue a conversation. The lookup reads the vector of each unexpired answer cached for the use case, up to 5,000, and DynamoDB charges for the data read. So the cost grows with the number of answers cached for that use case (24-hour lifetime), not with the whole cache. An estimate from before vectors were stored as binary, which takes less space |

A `managed-agent` use case also pays for its AgentCore Harness session: measured on dev at 0.0022 vCPU-hours and 0.054 GB-hours a request, which is about $0.0007 at AgentCore Runtime's first rates ($0.0895 per vCPU-hour and $0.00945 per GB-hour) and about $0.0012 at the higher Runtime v2 rates ($0.1276 and $0.0169); check the AgentCore pricing page for your Region and version. Its agent used about 750 tokens a request in the system tests. The harness costs nothing while no requests run, and adds no custom metrics in CloudWatch: its OpenTelemetry metrics are turned off, because they created new ones for every request.

A `strands` use case on the AgentCore Runtime pays for its container the same way, by the vCPU-hours and GB-hours of each active session, plus the model's tokens for every step the agent takes; this hasn't been measured yet. The container sends no OpenTelemetry metrics, so it adds no custom metrics beyond the platform's own. Its AgentCore Memory adds about $1.00 per GB of conversation events ingested, $0.75 per 1,000 long-term memory records a month and $0.50 per 1,000 retrievals, which is cents a month at dev scale.

A `simple-rag` use case on a prompt router pays the tokens of whichever of the router's models answered, plus **$1.00 per 1,000 routed requests** for the routing (Bedrock pricing page, checked 23 Nov 2026). The pair available in the EU today is Amazon Nova Lite and Nova Pro, both far cheaper per token than Claude Sonnet, so the routing charge (~$0.001 a question) can be a large part of such an answer's cost. See [Intelligent Prompt Routing](guides/intelligent-prompt-routing.md#what-it-costs).

An answer from the semantic cache skips the model, the judge and Guardrails, so each cache hit saves about $0.015–0.03. The production examples below assume 40% of questions are answered from the cache.

## Dev / learning (S3 Vectors, low traffic, `public` or `vpc`)

| Service | Est. monthly cost | Notes |
|---|---|---|
| Amazon Bedrock (Claude Haiku — judge) | $1–15 | One judge call per answer |
| Amazon Bedrock (Claude Sonnet) | $5–60 | ~500–3,000 questions/month |
| Amazon Bedrock (Titan Embeddings) | <$1 | Ingestion + cache lookups |
| API Gateway + Lambda | <$1 | Per-request pricing at low volume |
| AWS WAF | ~$7 | $5 WebACL + $2 rules. Add $1 each (checked 01 Dec 2026) for the known bad inputs and IP reputation rule groups (`enableWafThreatRules`, always on unless `deploymentType` is `"dev"`), and ~$10 if you turn on Bot Control (`enableBotControl`). From 01 Feb 2027, [AWS's new WAF pricing](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-waf-introduces-simplified-pricing/) includes both groups but changes other WAF charges too, so check the price again |
| Bedrock Guardrails + Comprehend pre-validation | $1–10 | |
| CloudWatch | $2–5 | Log ingestion at ~$0.50/GB |
| DynamoDB (on-demand) | <$1 | Cache, audit log, conversations, budgets |
| KMS (caller assertion key) | ~$1 | One key. Signing for each agent run, and checking in each tool that acts for the user, cost $0.15 per 10,000, as the key is an asymmetric (ECC) one, and these requests aren't in the KMS free tier |
| KMS (data key) | $0 or ~$1 | Only with `kmsEncryptionKey` `create`: one key, rotated yearly, plus $0.03 per 10,000 requests, which S3 Bucket Keys and the services' caching keep low |
| S3 Vectors | <$1 | Per-request + per-GB; negligible at dev scale |
| VPC interface endpoints | $0 or ~$45 | None with `public`. With `vpc`, 3 endpoints (Bedrock, Comprehend, Textract) × 2 AZs, fixed whatever the traffic |
| **Total** | **~$15–100/month with `public`, about $45 more with `vpc`** | `vpc` also needs a NAT or other egress, not counted |

## Small production (S3 Vectors, ~5,000 questions/day, `vpc`)

About 150,000 questions a month, 90,000 of them answered by the model and 60,000 from the cache.

| Service | Est. monthly cost | Notes |
|---|---|---|
| Amazon Bedrock (Claude Haiku — judge) | $200–500 | |
| Amazon Bedrock (Claude Sonnet) | $800–2,000 | Highly dependent on how much is retrieved and how long answers are |
| Amazon Bedrock (Titan Embeddings) | $2–5 | |
| Bedrock Guardrails + Comprehend pre-validation | $200–300 | |
| CloudWatch | $40–100 | Mostly custom metrics, at $0.30 a month for each metric and set of dimensions that receives data: the platform publishes about 100 metrics, many of them for each use case, so this grows with the number of use cases. Also about 30 alarms at $0.10 each, and log ingestion |
| DynamoDB (other) + WAF + API Gateway + Lambda | ~$30 | |
| DynamoDB semantic cache lookups | $50–60 | At most: about 3,000 cached answers at this volume, all for one use case. It's less when they're spread over several |
| KMS (caller assertion key) | ~$1–2 | The key, and a signature for each agent run |
| KMS (data key) | $0 or ~$1–5 | Only with `kmsEncryptionKey` `create`: the key, and the requests of every store at this volume |
| S3 Vectors | $2–10 | |
| VPC interface endpoints | ~$45 | Fixed. None with `public` |
| **Total** | **~$1,000–3,000/month** | Most of it is the answering model: a cheaper model, a higher cache hit rate or shorter answers lower it most |

Add a **~$350/month minimum** if you switch to OpenSearch Serverless (2 OCUs at ~$0.24/OCU-hour) — the collection is only created when `vectorStoreBackend` is `opensearch`. Its VPC endpoint adds about $15/month, and the Route 53 private hosted zone OpenSearch Serverless creates for it about $0.50/month. Right for sub-50ms retrieval at high throughput — significant fixed cost for dev or low-volume use cases.

## Knowledge Base parsing

The Knowledge Base the Foundation stack creates uses Bedrock's default parser unless you set [`knowledgeBaseParsingModelId`](configuration.md#vector-store-retrieval-backend), and that parser costs nothing. With a parsing model, Bedrock sends every page of every PDF to that model when the document is ingested: roughly **$0.005 a page** with Claude Haiku 4.5 through an EU inference profile, from about 2,000 input tokens (the page's image and Bedrock's instructions) and 500 output tokens, so about $5 for a thousand pages. That's paid once per document version: again when a document is uploaded again, and for every document when the parsing model changes, because the new data source reads them all. Questions cost no more.

With S3 Vectors or OpenSearch Serverless, scanned PDF pages are read with Amazon Textract instead, at about $0.0015 a page (US price for the first million pages a month), also once per document version.

## Nightly evaluation

Each night, every simple-rag use case with a golden dataset is asked its questions through its own model, and the judge model scores each answer on four measures. With the default `"ragas"` mode, a question costs about $0.04–0.07: one full answer (~$0.015–0.03, as above) plus about five judge calls and a few embeddings. So a use case costs roughly:

| Golden dataset | Per night | Per month |
|---|---|---|
| The 6-question sample | ~$0.25–0.40 | ~$10–15 |
| The 50-question maximum | ~$2–3.50 | ~$60–100 |

These calls don't count against the token budgets. Use cases without a golden dataset cost nothing. To spend less, keep datasets to the questions that matter, run it less often (`evaluationSchedule`, such as weekly), or turn it off (`evaluationMode: "disabled"`).

## Cost controls built in

Token budgets (`globalDailyTokenBudget`, `perUserDailyTokenBudget`, `dailyTokenBudget` per use case) are checked before any model is called. A question is refused with a `429` if a budget is used up, or a `503` if one can't be checked. They limit spending but aren't a hard cap ([what a refusal covers](guides/cost-budgets.md#what-a-refusal-covers)). See the [configuration reference](configuration.md#cost-controls) for all budget fields.
