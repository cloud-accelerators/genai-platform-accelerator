# Running costs

These are rough, illustrative estimates to help you plan, not a quote. Your bill depends on your Region, traffic and configuration; use the [AWS Pricing Calculator](https://calculator.aws/) for your own figures.

**Assumptions:** AWS on-demand list prices in US dollars, excluding VAT and other taxes. AWS service charges only, for the resources this Accelerator creates. Not included: data transfer, and storage of retained CloudWatch logs.

**Service network.** The biggest fixed cost depends on [`serviceNetwork`](configuration.md#service-network):

- **`public`**: the Lambdas run outside any VPC. No VPC endpoints, and no NAT needed. The cheapest choice for dev and sandboxes.
- **`vpc`** (the default): VPC interface endpoints are created for the features in use, about $15/month each. With `regional-waf` and pre-validation on that's three (~$44/month): add ~$15 for `execute-api` in the private network modes, or take off ~$15 with pre-validation and PII scrubbing both off. The private subnets also need a NAT or other egress from your Landing Zone, which isn't counted here: a NAT gateway is about $36/month plus data.

## Dev / learning (S3 Vectors, low traffic, `public` or `vpc`)

| Service | Est. monthly cost | Notes |
|---|---|---|
| Amazon Bedrock (Claude Sonnet) | $5–30 | ~500–3,000 queries/month at ~2K tokens each |
| Amazon Bedrock (Titan Embeddings) | <$1 | Ingestion + cache lookups |
| Amazon Bedrock (Claude Haiku — judge) | $1–5 | One judge call per query |
| S3 Vectors | <$1 | Per-request + per-GB; negligible at dev scale |
| DynamoDB (on-demand) | <$1 | Cache, audit log, conversations, budgets |
| AWS WAF | ~$7 | $5 WebACL + $2 rules. Add ~$10 if you turn on Bot Control (`enableBotControl`) |
| VPC interface endpoints | $0 or ~$44 | None with `public`. With `vpc`, 3 endpoints (Bedrock, Comprehend, Textract) × 2 AZs, fixed whatever the traffic |
| Bedrock Guardrails + Comprehend pre-validation | $2–10 | Per query — a few tenths of a cent each |
| API Gateway + Lambda | <$1 | Per-request pricing at low volume |
| CloudWatch | $2–5 | Log ingestion at ~$0.50/GB |
| **Total** | **~$22–67/month with `public`, ~$66–111 with `vpc`** | `vpc` also needs a NAT or other egress, not counted |

## Small production (S3 Vectors, ~5,000 queries/day, `vpc`)

| Service | Est. monthly cost | Notes |
|---|---|---|
| Amazon Bedrock (Claude Sonnet) | $100–400 | Highly dependent on query length and max tokens |
| Amazon Bedrock (Titan Embeddings) | $2–5 | |
| Amazon Bedrock (Claude Haiku — judge) | $10–30 | |
| S3 Vectors | $2–10 | |
| DynamoDB + WAF + API Gateway + Lambda | ~$30 | |
| VPC interface endpoints | ~$44 | Fixed. None with `public` |
| Bedrock Guardrails + Comprehend pre-validation | $300–550 | Guardrails ~$0.002–0.003 per query (content, topic, PII and grounding checks on input and output) + Comprehend ~$0.0006 per query |
| CloudWatch | $5–15 | |
| **Total** | **~$510–1,070/month** | |

Add a **~$350/month minimum** if you switch to OpenSearch Serverless (2 OCUs at ~$0.24/OCU-hour) — the collection is only created when `vectorStoreBackend` is `opensearch`. Right for sub-50ms retrieval at high throughput — significant fixed cost for dev or low-volume use cases.

## Cost controls built in

Token budgets (`globalDailyTokenBudget`, `perUserDailyTokenBudget`, `dailyTokenBudget` per use case) are enforced before any Bedrock call — a 429 is returned when the budget is exhausted. See the [configuration reference](configuration.md#cost-controls) for all budget fields.
