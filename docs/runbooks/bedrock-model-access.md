# Runbook: Bedrock Model Access

## What this is

The Accelerator calls Amazon Bedrock models for inference, LLM-as-Judge scoring, and embeddings. This runbook covers four things that stop those calls working: first-time model access, cross-Region inference profiles, Region availability, and **model retirement**. Bedrock retires models over time, so a model that works today will eventually stop working.

A failed model call surfaces as a 500 error to the user with no helpful explanation. The Lambda logs show the underlying `AccessDeniedException`, `ValidationException` or `ResourceNotFoundException`.

---

## The deployment's models

| Config field | Purpose |
|---|---|
| `bedrockModelId` | Primary inference. Required |
| `embeddingModelId` | Embeddings (cache + ingestion). Required |
| `fallbackModelId` | Answers when `bedrockModelId` is throttled or keeps failing. Required |
| `judgeFallbackModelId` | Judges when `judgeModelId` is throttled or keeps failing. Required |
| `judgeModelId` | LLM-as-Judge. Required |
| `knowledgeBaseParsingModelId` | Parses documents for the Knowledge Base the Foundation stack creates, scanned pages included. Optional: unset, Bedrock's default parser |

They're set in `src/infra/config/env.<env>.json`. The platform has no default models: `env.example.json` has a placeholder for each answer and judge model, and synth fails until you choose them ([models](../configuration.md#models)). Whichever you choose, Bedrock will retire them one day. See [Model lifecycle](#model-lifecycle--models-are-retired-over-time) below.

---

## First-time model access

Access to Bedrock serverless models is enabled by default in commercial Regions — there is no longer a "Model access" page to request access from. The first time a third-party model (such as Claude) is invoked in an account, Bedrock subscribes the account to it through AWS Marketplace automatically. That only succeeds if:

- **The caller has AWS Marketplace permissions:** `aws-marketplace:Subscribe`, `aws-marketplace:Unsubscribe` and `aws-marketplace:ViewSubscriptions`. The accelerator's Lambda roles deliberately don't have these, so **enable each model once as an admin before the first deploy**: open it in the Bedrock console playground and send a prompt, or use the CLI steps in the AWS guide linked below.
- **Anthropic's first-time use form has been submitted:** Anthropic needs a short use-case description, once per account or once at the AWS Organization's management account. Submit it by selecting any Anthropic model in the Bedrock console model catalog (or with `aws bedrock put-use-case-for-model-access`).
- **The account has a valid payment method for AWS Marketplace.**

Amazon models such as Titan Embeddings and Amazon Rerank 1.0 aren't sold through Marketplace and need none of these steps.

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

**A rerank model** such as Cohere Rerank 3.5 has no playground. Call it once as an admin in `rerankRegion` instead (this costs a fraction of a cent):

```bash
export RERANK_REGION="$(jq -r '.rerankRegion // empty' src/infra/config/env.${ENV}.json)"
```

```bash
aws bedrock-agent-runtime rerank --region "${RERANK_REGION}" --queries '[{"type":"TEXT","textQuery":{"text":"test"}}]' --sources '[{"type":"INLINE","inlineDocumentSource":{"type":"TEXT","textDocument":{"text":"a test passage"}}}]' --reranking-configuration '{"type":"BEDROCK_RERANKING_MODEL","bedrockRerankingConfiguration":{"numberOfResults":1,"modelConfiguration":{"modelArn":"arn:aws:bedrock:'"${RERANK_REGION}"'::foundation-model/cohere.rerank-v3-5:0"}}}'
```

Check that the account has access to a model (use the base model ID, not the `eu.` profile ID):

```bash
aws bedrock get-foundation-model-availability --model-id anthropic.claude-sonnet-4-6
```

`agreementAvailability.status` should be `AVAILABLE` and `authorizationStatus` should be `AUTHORIZED`.

**Restricting which models can be used:** denying `aws-marketplace:Subscribe` does not block a first invocation, because Bedrock auto-subscribes in the background. Within the platform, set `allowedModelIds`: the registry refuses other models and the stacks' IAM grants only those ([configuration](../configuration.md#models)). Across the account, deny `bedrock:InvokeModel*` on a model's ARN with an SCP; an SCP wins over `allowedModelIds`, so keep the two in step.

See [Access Amazon Bedrock foundation models](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html) for the full AWS guidance.

---

## Cross-Region inference profiles

Current Claude models can't be called by their bare model ID from most Regions. They must be called through an inference profile, which is what the prefix on the model IDs is, for example `eu.`:

| Profile prefix | Where requests are processed | Example |
|---|---|---|
| `eu.` | EU Regions only — keeps data in the EU | `eu.anthropic.claude-sonnet-4-6` |
| `global.` | Any Region worldwide — no data residency | `global.anthropic.claude-sonnet-5-5` |
| `us.`, `au.`, `jp.` | Within that geography | `us.anthropic.claude-sonnet-4-6` |

Newer models sometimes launch with a `global.` profile only, and get a geography's profile later. Choosing a `global.` profile means accepting that prompts may be processed outside your geography.

The CDK stacks already grant the IAM permissions profiles need: the profile ARN plus the foundation model in every destination Region. See `src/infra/lib/bedrock-iam.ts`. If you add a new Lambda that calls Bedrock, use `bedrockModelResources(this, config)` rather than a Region-scoped `foundation-model/*` ARN, or calls through a profile fail with `AccessDeniedException`; with `allowedModelIds` set, it grants only the allowed models.

Each model's card lists its profile IDs and the Regions it runs in: [Models at a glance](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html).

---

## Model lifecycle — models are retired over time

Every Bedrock model moves through three states:

| State | What it means for you |
|---|---|
| **Active** | Supported. |
| **Legacy** | Scheduled for retirement, with an EOL date announced. Keeps working, but new accounts can't adopt it, and accounts that stop using it for 15 days may lose access. Part-way through, the model can enter *public extended access*, where **the provider may raise its price**. |
| **End-of-life (EOL)** | Removed from all Regions. **Every request fails.** Nothing migrates automatically. |

The legacy period is usually at least 6 months, so there is time to act, and the platform emails you when it starts ([Retirement alerts](#retirement-alerts)). When one of the deployment's models is retired:

- if it's the judge's, answers can't be scored and HITL escalation can't be triggered;
- failover doesn't help if the fallback (`fallbackModelId` or `judgeFallbackModelId`) has also been retired.

### Retirement alerts

The platform checks this for you every day at 07:00 UTC. The `model-lifecycle` Lambda (Observability stack) looks up every model the deployment may call: `bedrockModelId`, `judgeModelId`, `fallbackModelId`, `judgeFallbackModelId`, `embeddingModelId`, `knowledgeBaseParsingModelId` and `rerankModelId`; any model changed in AppConfig, and the models in `allowedModelIds` and `modelOverrides`; any `modelId`, `fallbackModelId` or `rerankModelId` a use case sets in the registry; the models in `allowedRerankModelIds`; each router in `promptRouters`; and the embedding model of the deployment's Knowledge Base, created or your own, and of the judge's (`judgeKnowledgeBaseId`). Rerank models are checked in `rerankRegion`. It follows each inference profile or prompt router to the models behind it (for a router, both its models and its default, each through its inference profile) and checks each one in every Region it runs in.

A model counts as a problem when Bedrock has marked it Legacy or given it an end-of-life date, or when Bedrock can't find its ID. Custom, imported and provisioned models are skipped: Bedrock doesn't retire them on a schedule. Problems reach the alert topic, so the `alarmEmailAddress` subscription:

| Email | When |
|---|---|
| AWS Health events about Amazon Bedrock | Whenever AWS Health publishes one. AWS doesn't document a Health event for model retirements, so the daily check is what to rely on |
| From the Lambda, naming the model, its Legacy, extended-access and end-of-life dates, the Regions and the settings or use cases that use it | The day a model turns Legacy; 180, 120, 90, 60, 30 and 14 days before its end of life, and for a prompt router 270 days before as well, naming the use cases on it; every day of the last week and after it; every day a model or router can't be found |
| The `<appName>-model-lifecycle-errors` alarm | The check itself failed, so models aren't being checked |
| The `<appName>-models-retiring` alarm | The first day any model has a problem, including the first run after a deploy, so a model that's already Legacy is reported straight away. It returns to OK when no model has one |

**A prompt router** is warned about earlier because replacing it takes longer: change its models in `promptRouters` and deploy Foundation, and Bedrock may not yet offer a newer pair that can route. Its use cases keep its name, so they move to the new router without a change. If no pair is available, move its use cases to a plain model in the admin console first. At end of life, calls through the router fail and model failover answers with each use case's fallback model. See [Intelligent Prompt Routing](../guides/intelligent-prompt-routing.md#retirement).

A Region the account hasn't opted in to, such as `eu-south-1` in an `eu.` profile, can't be checked and is skipped; the log records it as `model_lifecycle_unchecked`. A Knowledge Base that can't be read is skipped too, without stopping the check, and logged as `model_lifecycle_without_knowledge_base` with its ID.

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

To see what the check finds now, without emailing:

```bash
aws lambda invoke --function-name ${APP}-model-lifecycle \
  --payload '{"notify": false}' --cli-binary-format raw-in-base64-out lifecycle.json
jq '.problems' lifecycle.json
```

An empty list means every model in use is Active with no end-of-life date.

### Check model status by hand

The daily check covers this. To look for yourself, for example at a replacement before you switch to it:

```bash
aws bedrock list-foundation-models --by-provider anthropic \
  --query 'modelSummaries[].[modelId, modelLifecycle.status]' --output table

aws bedrock get-inference-profile \
  --inference-profile-identifier eu.anthropic.claude-sonnet-4-6 \
  --query '{status: status, models: models[].modelArn}'
```

Then check the AWS lifecycle pages, which list Legacy models with their EOL and extended-access dates:

- [Model lifecycle](https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle.html) — models launched on or after 7 September 2026
- [Model lifecycle (legacy)](https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle-legacy.html) — models launched before that, including the current defaults

AWS also emails account contacts when a model you use enters Legacy. Make sure that email reaches someone.

### When a model is retiring

**Keep a tested spare on the list.** With `allowedModelIds` set, AppConfig can only switch to models that were deployed on the list, because IAM grants nothing else. Keep at least one tested replacement for the answer model and one for the judge in `allowedModelIds`, so that in an emergency you can switch to it in AppConfig within about 15 seconds instead of waiting for a deploy. Widening the list takes a config change and a deploy of the Knowledge, Orchestration, Observability and UseCases stacks, roughly 15–25 minutes with an IAM approval prompt. That's fine for a planned retirement, but too slow in an emergency. If your Landing Zone's SCPs only allow approved models, get the replacement approved before you need it.

**If a model has already retired:**

- **A use case that names it as its own `modelId` or `fallbackModelId`** fails every request: a retired model's errors (`ValidationException`, `ResourceNotFoundException`) aren't retried on the fallback, because they also mean a wrong setting. As the first step, remove the model from `allowedModelIds` in AppConfig. That takes effect within about 15 seconds, and the router then answers those use cases with the default models. Then fix the use cases in the admin console, and the list in `env.<env>.json`.
- **A default model** (`activeModel`, `fallbackModel`, `judgeModel` or `judgeFallbackModel`): switch it in AppConfig to a spare on the deployed list ([moving traffic off a model](circuit-breaker-failover.md#moving-traffic-off-a-model-by-hand)), then make the change in `env.<env>.json` and deploy.

**Planned replacement:**

1. Pick a replacement from [Models at a glance](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html). Check it has a profile for your geography (`eu.` for EU data residency) and supports the Converse API and Guardrails.
2. Update `bedrockModelId`, `judgeModelId`, `fallbackModelId` and `judgeFallbackModelId` in each `env.<env>.json`, and replace the model in `allowedModelIds` (synth fails if a model setting isn't on it). No code has a model of its own to update: every Lambda reads the models from these settings.
3. Update per-use-case overrides: any `modelId` or `fallbackModelId` set in the use-case registry.
4. Enable the new model once as an admin (see [First-time model access](#first-time-model-access)), deploy, and run the golden-dataset evaluation to compare quality before and after.

If you use Claude Code, the `/update-model` skill works through these steps, along with the docs and examples that name the model. It also adds, removes or replaces a model in `allowedModelIds`, moving the use cases on a model before it's removed, and replaces a prompt router's retiring models ([Claude Code skills](../guides/claude-code-skills.md)).

Changing `embeddingModelId` is different: it invalidates every stored vector. See [Embedding model](#embedding-model).

**The rerank model** (`rerankModelId`) is a model ID with no inference profile, called in `rerankRegion`. When it's retired, searches fail to rerank and keep their search order, so answers still come back, and `<appName>-rerank-failures` fires ([Reranking failed](alarm-triage.md#reranking-failed)). To replace it, pick another rerank model offered in `rerankRegion` ([Supported Regions and models for reranking](https://docs.aws.amazon.com/bedrock/latest/userguide/rerank-supported.html)), enable it once as an admin in that Region, set `rerankModelId` in each `env.<env>.json`, `env.example.json` and `env.ci.json`, and deploy Knowledge, Orchestration and Observability. It isn't in `allowedModelIds`: IAM grants the rerank models on their own, from `allowedRerankModelIds`. With that list set, add the new model to it and take the old one off; a use case that chose the old model as its own `rerankModelId` is then reranked with the deployment's model, and the daily check emails its name until you choose another for it.

---

## Diagnosing a model access error

If a Lambda is failing with `AccessDeniedException`:

```bash
aws logs filter-log-events \
  --log-group-name /aws/lambda/${APP}-runtime-router \
  --filter-pattern "AccessDeniedException" \
  --start-time $(( ($(date +%s) - 3600) * 1000 )) \
  | jq '.events[].message | fromjson | {modelId: .modelId, error: .message}'
```

The error log includes the `modelId` that was denied. Common causes, in order:

1. **The model hasn't been enabled for the account yet.** The first call came from a Lambda role without Marketplace permissions. Enable it once as an admin (see [First-time model access](#first-time-model-access)); allow a few minutes for the subscription to complete.
2. **Anthropic's first-time use form hasn't been submitted.**
3. **The model ID is a profile ID but the IAM policy is Region-scoped.** The policy needs the resources from `bedrockModelResources()`.
4. **The model isn't in `allowedModelIds`.** With the list set, IAM grants only those models and the embedding model. Add it to `allowedModelIds` in `env.<env>.json` and deploy; adding it in AppConfig alone doesn't work, because AppConfig can only narrow the list. For a prompt router or application inference profile, the models behind it must be listed too.
5. **A service control policy denies the model.** Your Landing Zone's SCPs apply before any IAM permission the stacks grant, and the platform can't see them: the registry accepts the model, but every call fails. Ask whoever owns the Landing Zone, or choose a model the SCPs allow.
6. **The model has reached end-of-life.** Check its status (see [Check model status](#check-model-status-by-hand)).

---

## Model not available in your Region

If you receive `ValidationException` ("on-demand throughput isn't supported") or `ResourceNotFoundException`, the model probably can't be called by that ID from your Region. Options:

1. **Use an inference profile ID** for your geography, e.g. `eu.anthropic.claude-sonnet-4-6` rather than `anthropic.claude-sonnet-4-6`. See [Cross-Region inference profiles](#cross-region-inference-profiles).
2. **Use a `global.` profile** if the model has no profile for your geography and you have no data residency constraint.
3. **Choose a different model** that is available in your Region and update `bedrockModelId` in config.

---

## Embedding model

The Accelerator uses `amazon.titan-embed-text-v2:0` for semantic cache and ingestion embeddings. Amazon models are enabled by default and need no Marketplace subscription or use-case form. `embeddingModelId` can also be Titan Text Embeddings v1, or Cohere Embed English or Multilingual v3; synth fails on any other, because the platform has to speak each model's request format. A Cohere model needs enabling once, like any third-party model ([First-time model access](#first-time-model-access)).

**Vectors from two models are never compared.** Every vector in S3 Vectors or OpenSearch Serverless, reviewed answers included, and every cached answer, records the model that made it, and searches only compare with the current model's. So a model change can't give meaningless matches, but a document isn't found again until it's been re-ingested with the new model. A Bedrock Knowledge Base embeds documents itself, with the model it was created with.

### Changing the embedding model

Plan a window: from the deploy until each document is re-ingested, retrieval doesn't find it.

1. Change `embeddingModelId` in `env.<env>.json` (it's granted in IAM whatever `allowedModelIds` says, so it needn't be listed there) and deploy the Knowledge, Orchestration and Observability stacks, and Foundation too if the stack created your Knowledge Base.
2. **Ingest everything again** with the re-ingestion script. It rebuilds each index in S3 Vectors or OpenSearch Serverless: it deletes the index, so the first new document creates it again at the new model's vector size, then ingests the documents and reviewed answers of every use case on it. Use cases on a Knowledge Base are left out, as it embeds its documents itself. Without `--queue`, it only lists the indexes and how many documents each has:

   ```bash
   python src/scripts/reingest_knowledge.py ${ENV} embedding-model
   python src/scripts/reingest_knowledge.py ${ENV} embedding-model --queue
   ```

   Ingestion runs in the background; follow it as in [re-ingesting after a deployment change](knowledge-indexes.md#re-ingesting-after-a-deployment-change).
3. **Cached answers** need nothing: those stored with the old model never match, and they expire within `semanticCacheTtlSeconds`.

For the Knowledge Base the stack creates, a model with a different vector size also needs a new index: add the model to `EMBEDDING_DIMENSIONS` in `src/infra/lib/config.ts` if it isn't there, and redeploy Foundation.

**A Knowledge Base of your own** (`bedrockKnowledgeBaseId` or `judgeKnowledgeBaseId`) keeps the embedding model it was created with. When the daily check warns that the model is retiring, create another Knowledge Base with a new model before the end-of-life date, because searches fail after it:

1. Create the Knowledge Base, its index and its data source ([a Knowledge Base of your own](../guides/choosing-a-vector-store.md#a-knowledge-base-of-your-own)), and sync the data source.
2. Put its ID in `env.<env>.json`, with its data source's in `bedrockKnowledgeBaseDataSourceId` if it's the deployment's.
3. Deploy the Foundation, Knowledge, Orchestration and Observability stacks.
4. Ask a question the documents answer, then delete the old Knowledge Base.

---

## Provisioned throughput

If the account uses Bedrock Provisioned Throughput (PTUs) rather than on-demand pricing, the model ID in config must reference the provisioned model ARN, not the base model ID:

```
arn:aws:bedrock:us-east-1:123456789012:provisioned-model/abc123def456
```

If a PTU commitment expires or is deleted while still referenced in config, all inference calls fail immediately. Check PTU status:

```bash
aws bedrock list-provisioned-model-throughputs \
  | jq '.provisionedModelSummaries[] | {name: .provisionedModelName, status: .status, model: .modelArn}'
```

Status `InService` is required for successful inference. If a PTU is `Failed` or deleted, update `bedrockModelId` in config to the on-demand model or profile ID and redeploy. New Provisioned Throughput can't be bought for a model once it is Legacy.

---

## Model failover

Each model has a fallback, which is called first while the model keeps failing ([Circuit Breaker and Failover](circuit-breaker-failover.md)). Failover only helps if the fallback is healthy, so check both the primary (`bedrockModelId`) and fallback (`fallbackModelId`) profiles, and the judge's (`judgeModelId`, `judgeFallbackModelId`):

```bash
for profile in eu.anthropic.claude-sonnet-4-6 eu.anthropic.claude-haiku-4-5-20251001-v1:0; do
  echo -n "${profile}: "
  aws bedrock get-inference-profile --inference-profile-identifier ${profile} \
    --query status --output text
done
```

Both should return `ACTIVE`. Also confirm neither underlying model is Legacy (see [Check model status](#check-model-status-by-hand)). Pick a fallback from a different model family or generation where you can, so one retirement doesn't take out both.
