# Runbook: Alarm Triage

## What this is

Start here when an alarm emails the alert topic. The email gives the alarm's name and a one-line description; this page gives its likely causes, what to check first and the quick fix, with a link to the runbook that covers it in full. [Alarms and Metrics](../guides/alarms-and-metrics.md#alarms) says what each alarm watches and when it fires.

1. **[Check whether other alarms fired too](#several-alarms-at-once).** Several alarms at about the same time usually share one cause, and fixing it clears them all.
2. **[Find the alarm in the table](#each-alarm)** and work through its likely causes.

Alarms on the daily checks and the nightly evaluation go back to `OK` by themselves a few hours later, so an alarm that's `OK` by the time you look still needs checking. The dead-letter queue alarms stay in `ALARM` until their queue is empty.

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

---

## Several alarms at once

List the alarms in `ALARM` now, then every change of state, newest first:

```bash
aws cloudwatch describe-alarms --alarm-name-prefix ${APP}- --state-value ALARM \
  --query "MetricAlarms[].[AlarmName, StateUpdatedTimestamp]" --output text
aws cloudwatch describe-alarm-history --history-item-type StateUpdate --max-items 50 \
  --query "AlarmHistoryItems[?starts_with(AlarmName, '${APP}-')].[Timestamp, AlarmName, HistorySummary]" --output text
```

When two or more went into `ALARM` within an hour or so, check these causes before the alarms' own entries:

| Shared cause | Signs | Check and fix |
|---|---|---|
| A deploy or permissions change | The alarms started soon after a `cdk deploy`, or after a change to IAM, a key policy or a service control policy. `AccessDeniedException` or `AccessDenied` in the logs | Look at the stacks' recent events in CloudFormation. Fix or roll back the change ([CDK Deploy Failures](cdk-deploy-failures.md)) |
| An AWS service problem in the Region | `ServiceUnavailableException`, `InternalServerError` or `InternalFailure` from several services, or an AWS Health email about Bedrock | Check the [AWS Health Dashboard](https://health.aws.amazon.com/health/home). Wait for AWS to fix it. A failing model's fallback answers meanwhile ([Circuit Breaker and Failover](circuit-breaker-failover.md)) |
| Bedrock model access or a retired model | `AccessDeniedException`, `ValidationException` or `ResourceNotFoundException` naming a model, often with `<appName>-models-retiring` | [Diagnosing a model access error](bedrock-model-access.md#diagnosing-a-model-access-error) |
| No route out of the VPC's private subnets | Only with `serviceNetwork: "vpc"`. `ConnectTimeoutError` or `Connect timeout on endpoint URL` naming an AWS endpoint, or a Lambda's `REPORT` line ending `Status: timeout` with no error before it | [No route out of the private subnets](#no-route-out-of-the-private-subnets) |
| Throttling or a quota | `ThrottlingException`, `TooManyRequestsException` or `ProvisionedThroughputExceededException` in several logs, often during the nightly evaluation or a busy period | The quota named in the error, in Service Quotas. For Lambda concurrency, see [Questions got no answer](ragas-evaluation.md#questions-got-no-answer) |

To find these errors in every Lambda at once, open CloudWatch Logs Insights, select the log groups that start with `/aws/lambda/<appName>-` and run this over the hours the alarms cover:

```
fields @timestamp, @log, @message
| filter @message like /ConnectTimeoutError|Status: timeout|AccessDenied|ThrottlingException|TooManyRequestsException|ServiceUnavailable/
| sort @timestamp desc
| limit 100
```

`@log` names the Lambda each line is from.

### No route out of the private subnets

With `serviceNetwork: "vpc"`, the Lambdas run in the VPC's private subnets. Foundation creates VPC endpoints only for S3, DynamoDB, Bedrock inference (`bedrock-runtime`), Textract, and Comprehend when pre-validation or PII scrubbing is on, plus OpenSearch Serverless with that backend and `execute-api` with a private API ([Where the Lambdas run](../guides/choosing-a-network.md#where-the-lambdas-run-servicenetwork)). Every other AWS call leaves through the VPC's NAT or other egress, including Bedrock's control plane (model lookups, Prompt Management, Knowledge Bases), reranking in another Region, S3 Vectors, Lambda, KMS, Step Functions, SNS, SES and AppConfig. When the NAT is stopped or missing, those calls time out, so users' questions can fail too, not only the scheduled jobs.

The scheduled jobs usually show it first:

| Alarm | Job | When it runs (UTC) |
|---|---|---|
| `<appName>-eval-errors` | The nightly evaluation calls Lambda | `evaluationSchedule`, 02:00 by default |
| `<appName>-knowledge-index-errors` | The orphaned index check calls S3 Vectors | 07:30 |
| `<appName>-model-lifecycle-errors` | The model lifecycle check calls Bedrock's control plane; it times out with nothing in its log | 07:00 |

**1. Check the private subnets' default route.** A `blackhole` state means its target, such as a NAT instance or NAT gateway, is stopped or gone:

```bash
aws ec2 describe-route-tables --route-table-ids $(jq -r '.privateSubnetRouteTableIds[]' src/infra/config/env.${ENV}.json) \
  --query "RouteTables[].Routes[?DestinationCidrBlock=='0.0.0.0/0'][].[State, NatGatewayId || InstanceId || NetworkInterfaceId]" --output text
```

**2. Fix it.** Start the NAT instance, recreate the NAT gateway, or restore the route. The VPC is yours, so the platform doesn't change it. The jobs succeed at their next run and their alarms go back to `OK`. To run one straight away, invoke it as its runbook shows.

To stop the alarms without a NAT, the deployment needs a VPC endpoint for each service it calls, at about $15 a month each, or `serviceNetwork: "public"` ([Switching an existing deployment](../guides/choosing-a-network.md#switching-an-existing-deployment)).

---

## Each alarm

| Alarm | Likely causes | Check and fix | More detail |
|---|---|---|---|
| `<appName>-agent-runs-failed` | An agent or pipeline's model call failed or was throttled, a tool failed, or a guardrail or the run's time limit stopped it. The caller was told it failed | The `<appName>-async-postprocessor` log's error for the run, then the agent's own log | [Agent runs and executions](#agent-runs-and-executions) |
| `<appName>-agent-sfn-failed` | The agent dispatcher or post-processor crashed or timed out: an AgentCore Runtime that won't start, an agent that took longer than 12 minutes, or a permissions or network error | The failed execution of the `<appName>-agent-execution` state machine | [Agent runs and executions](#agent-runs-and-executions) |
| `<appName>-api-5xx` | A Lambda behind the API failed, a request took longer than API Gateway's 29 seconds, or the runtime router answered 500 after an error of its own | The `/<appName>/api-access` log for the failing paths, then those Lambdas' logs | [API errors and router errors](#api-errors-and-router-errors) |
| `<appName>-budget-blocked-high` | A daily token budget (global, per user or per use case) ran out: real demand, one heavy user, or a budget set too low | Which budget, and who's using it | [Cost Budget Exhaustion](cost-budget-exhaustion.md#how-to-tell-which-budget-was-exhausted) |
| `<appName>-budget-table-errors` | DynamoDB throttling, a permission or key policy change on the `<appName>-cost-budgets` table, or a DynamoDB problem in the Region | `cost_enforcer` errors in the router and post-processor logs. Turn on `allowUncheckedBudgets` if answering matters more until it's fixed | [Budgets can't be checked](cost-budget-exhaustion.md#budgets-cant-be-checked) |
| `<appName>-cache-entries-skipped` | A use case has more than 5,000 unexpired cached answers: a busy use case, or a long `semanticCacheTtlSeconds` | Lower `semanticCacheTtlSeconds`, or clear the use case's old entries | [Cache not being used](semantic-cache-invalidation.md#cache-not-being-used-zero-hit-rate) |
| `<appName>-caller-assertion-not-signed` | The dispatcher or pipeline executor can't use the signing key: a permission or key policy change, a key that's disabled or scheduled for deletion, KMS throttling or, with `serviceNetwork: "vpc"`, no route out | The `caller_assertion_not_signed` error in the log | [Caller assertions not signed](#caller-assertions-not-signed) |
| `<appName>-eval-errors` | A use case answered none of its golden questions, the judge couldn't score any, the run timed out, or (with `serviceNetwork: "vpc"`) it couldn't reach AWS | `ERROR` in the `<appName>-model-eval` log, which names the use case | [A run failed](ragas-evaluation.md#a-run-failed) |
| `<appName>-eval-failed-questions` | The causes of a failed run on a smaller scale, most often Lambda concurrency throttling while every use case is evaluated at once | `evaluation_question_failed` in the `<appName>-model-eval` log | [Questions got no answer](ragas-evaluation.md#questions-got-no-answer) |
| `<appName>-eval-<metric>-degraded` | Documents, the index, the golden dataset, the model or the prompt changed, or the judge couldn't score some questions | Which use case and questions, then what changed | [Diagnosing a drop](ragas-evaluation.md#diagnosing-a-drop) |
| `<appName>-eval-score-drop` | Something changed since the use case's last run: documents, the index, the model, the prompt or the judge model | What changed between the two runs | [A score fell since the last run](ragas-evaluation.md#a-score-fell-since-the-last-run) |
| `<appName>-feedback-dlq-messages` | A reviewed answer couldn't be added to the knowledge base 3 times: the vector store or embedding model failed, or a permission or network error | The messages in `<appName>-feedback-dlq` and the feedback Lambda's log. Redrive them once fixed | [Corrections stuck in the dead-letter queue](feedback-loop-failures.md#corrections-stuck-in-the-dead-letter-queue) |
| `<appName>-guardrail-interventions-high` | Someone trying one prompt attack after another, or a guardrail policy blocking harmless questions, often after a change to the guardrail or a new use case | Who and which use cases: the **Guardrail Interventions by Caller** table on the `<appName>-platform-health` dashboard | [Many guardrail interventions](#many-guardrail-interventions) |
| `<appName>-high-hitl-rate` | The knowledge base is missing what users ask about, documents are out of date, or the use case's judge threshold is too strict | The escalated questions in the review queue | [High HITL rate](hitl-queue-management.md#high-hitl-rate) |
| `<appName>-high-judge-fail-rate` | Answers aren't grounded in the passages found: missing or stale documents, a prompt change, or a model change | The judge's verdicts in the `llm-judge` log | [High HITL rate](hitl-queue-management.md#high-hitl-rate) |
| `<appName>-high-p99-latency` | A slow or throttled model, a model failing over to its fallback, long answers, or a slow vector store | The router's log for slow requests, and whether a model's circuit is open | [Circuit Breaker and Failover](circuit-breaker-failover.md#how-to-tell-if-a-models-circuit-is-open) |
| `<appName>-hitl-workflow-failed` | No reviewer decided in time, the expert couldn't be notified, an approved answer couldn't be saved, or a Lambda failed | The execution's error in the `<appName>-hitl-workflow` state machine | [A review workflow failed](hitl-queue-management.md#a-review-workflow-failed) |
| `<appName>-ingestion-dlq-messages` | A document couldn't be ingested 3 times: a file that can't be read, Textract or embedding errors, the vector store, or a permission or network error | The messages in `<appName>-ingestion-dlq` and the ingestion log. Redrive them once fixed | [Documents in the dead-letter queue](document-ingestion-failures.md#documents-in-the-dead-letter-queue) |
| `<appName>-knowledge-index-errors` | A move of a use case's documents or a rebuild of an index failed, or the daily orphaned index check couldn't reach the vector store, for example with no route out of the private subnets | `ERROR` in the `<appName>-knowledge-index` log. A failed move can be run again | [A move failed or didn't finish](knowledge-indexes.md#a-move-failed-or-didnt-finish) |
| `<appName>-model-lifecycle-errors` | The check couldn't reach Bedrock's control plane (with `serviceNetwork: "vpc"`, a timeout with nothing in the log usually means no route out), lost a permission, or was throttled | The `<appName>-model-lifecycle` log, then run the check by hand | [Model lifecycle check failed](#model-lifecycle-check-failed) |
| `<appName>-models-retiring` | A model the platform uses is Legacy, has an end-of-life date, or its ID can't be found | The model lifecycle email, which names the model and the settings and use cases using it | [Retirement alerts](bedrock-model-access.md#retirement-alerts) |
| `<appName>-orphaned-indexes` | A use case was deleted or moved to another index, and its old index still holds passages | The daily email, which names each index and the command to delete it | [Orphaned indexes](knowledge-indexes.md#orphaned-indexes) |
| `<appName>-pii-scrub-failed` | Comprehend refused or failed the call: throttling, a permission change, or a Comprehend problem in the Region | The `pii_scrub_failed` entry's `error_type` | [Personal details not scrubbed](#personal-details-not-scrubbed) |
| `<appName>-prompt-resolve-failed` | A use case's prompt ID or version doesn't exist or was deleted, a permission change, throttling or, with `serviceNetwork: "vpc"`, no route out | The `bedrock_prompt_resolve_error` entry, which names the prompt and version | [Prompts can't be fetched](#prompts-cant-be-fetched) |
| `<appName>-rerank-failures` | The rerank model is retired, not offered in `rerankRegion`, or not enabled in the account there, a permission change, throttling or, with `serviceNetwork: "vpc"`, no route out | The `rerank_failed` entry in the `<appName>-inbound-rag` log | [Reranking failed](#reranking-failed) |
| `<appName>-runtime-router-errors` | The router crashed or timed out: a bad deploy, a permission or network error, or a slow model taking it past its timeout | The router's log for `Task timed out` and errors | [API errors and router errors](#api-errors-and-router-errors) |
| `<appName>-use-case-history-dlq-messages` | The history Lambda couldn't write to its table: a permission or key policy change, throttling, a bad deploy, or a change too big for one record | `use_case_change_not_recorded` in the `<appName>-use-case-history` log. Recover the change within 24 hours | [Use case changes not recorded](#use-case-changes-not-recorded) |
| `<appName>-use-case-model-not-allowed` | A use case's model was taken out of `allowedModelIds`, or its prompt router was removed from `promptRouters`, switched off in AppConfig, or is on a runtime that doesn't route | The model lifecycle check's daily email names each use case and why | [A use case's model can't be used](#a-use-cases-model-cant-be-used) |

---

## Agent runs and executions

Agent and pipeline requests run in the `<appName>-agent-execution` state machine: the agent dispatcher runs the agent, then the post-processor checks and stores its answer.

- **`<appName>-agent-runs-failed`:** the run finished but reported an error, so the post-processor stored `FAILED` and the caller was told. The `<appName>-async-postprocessor` log has the runtime's error. Then look in the agent's own log: the shared AgentCore Runtime's is under `/aws/bedrock-agentcore/runtimes/`, and isn't JSON, so search it for `request_id=` and the request's ID.
- **`<appName>-agent-sfn-failed`:** the dispatcher or post-processor crashed, timed out or couldn't be invoked. The caller is told it failed, but the request isn't retried. Open the state machine in the Step Functions console, filter its executions by **Failed**, and open one: the failed step and its error show which Lambda failed and why. Its errors are also logged in `/aws/states/<appName>-agent-execution`.

Common errors:

| Error | Likely cause | Fix |
|---|---|---|
| `AccessDeniedException` | A permission change, or a model or tool the role can't call | The role's policy, or the model's access ([Bedrock Model Access](bedrock-model-access.md#diagnosing-a-model-access-error)) |
| An error from the AgentCore Runtime | The container won't start or crashed | [AgentCore Container Deployment](agentcore-container-deployment.md) |
| `ConnectTimeoutError` | No route out of the private subnets | [No route out of the private subnets](#no-route-out-of-the-private-subnets) |
| `States.Timeout` on the dispatch step | The agent took longer than 12 minutes | Look at the agent's log for a slow tool or model, or loops |
| `ThrottlingException` | Bedrock quota | Service Quotas, or a fallback model |

To follow one request through every Lambda, see [Tracing a request](#tracing-a-request).

---

## API errors and router errors

`<appName>-api-5xx` counts every server error the REST API returns. `<appName>-runtime-router-errors` counts only the router's crashes and timeouts, because the router catches its other errors and answers 500, which the first alarm counts.

**1. Find the failing requests.** Search the API's access log for 5XX statuses:

```
fields @timestamp, httpMethod, resourcePath, status, requestId
| filter status like /^5/
| sort @timestamp desc
| limit 50
```

Run it in Logs Insights on the `/<appName>/api-access` log group. `resourcePath` shows which Lambda answered. A `504` means the request ran past API Gateway's 29 seconds.

**2. Find the error.** Search that Lambda's log over the same time for `ERROR` or `Task timed out`. For the router, run this on `/aws/lambda/<appName>-runtime-router`:

```
fields @timestamp, level, message, request_id, use_case_id
| filter level = "ERROR" or @message like /Task timed out/
| sort @timestamp desc
| limit 50
```

**3. Fix the cause.** Errors that started with a deploy point to the change; roll it back or fix it. Timeouts usually mean a slow or throttled model: check whether a model's circuit is open ([Circuit Breaker and Failover](circuit-breaker-failover.md)), and the shared causes in [Several alarms at once](#several-alarms-at-once).

---

## Caller assertions not signed

Before an agent runs, the agent dispatcher or pipeline executor asks KMS to sign a caller assertion: a short-lived token saying who's asking, which tools that act for the user check. When KMS can't sign, the agent still runs, but those tools refuse, and every other tool works.

1. **Find the error.** Search the `<appName>-agent-dispatcher` and `<appName>-pipeline-executor` logs for `caller_assertion_not_signed`. Its traceback has KMS's error.
2. **Fix the cause:**
   - `AccessDeniedException`: the Lambda's role or the key's policy no longer allows `kms:Sign`. The key's policy, in the Security stack, lets only the two signer roles sign, by name. A permissions change outside the stacks is the usual cause; deploying Security and Orchestration again restores the key policy and the roles.
   - `DisabledException` or `KMSInvalidStateException`: the key is disabled or scheduled for deletion. Enable it, or cancel the deletion, in the KMS console.
   - `ThrottlingException`: too many agent runs at once for the account's KMS request quota. Ask for more in Service Quotas.
   - `ConnectTimeoutError`: there's no KMS endpoint in the VPC, so see [No route out of the private subnets](#no-route-out-of-the-private-subnets).

The alarm goes back to `OK` once runs are signed again. Runs that went without an assertion aren't retried: their users can ask again.

---

## Many guardrail interventions

The guardrail stepped in on 10 or more requests in 15 minutes, counting every use case and every policy: prompt attacks, denied topics, blocked words and personal details.

1. **See who it was.** Open the `<appName>-platform-health` dashboard, set its time range to cover the alarm, and look at **Guardrail Interventions by Caller**. It gives each caller's user ID, how many there were, across how many use cases, and the latest.
2. **Read what they asked.** The log entries don't say which policy stepped in. [Suspected prompt injection](security-incident-response.md#suspected-prompt-injection) shows how to find the requests and look them up in the audit log.
3. **Act on what you find:**
   - One caller with many attack-like questions: treat it as an incident, and disable the account if it continues ([Suspected prompt injection](security-incident-response.md#suspected-prompt-injection)).
   - Many callers with ordinary questions: a policy is too strict, or was changed recently ([Guardrails False Positives](guardrails-false-positives.md)).
   - A test account: someone was testing the guardrail, or running the system tests.

Someone who spreads attempts out stays under the alarm's threshold, so look at the table now and then over a longer time range too.

---

## Model lifecycle check failed

The `<appName>-model-lifecycle` Lambda checks every model the deployment uses at 07:00 UTC each day. While it fails, a model could turn Legacy without an email.

1. **Find the error.** Search its log for `ERROR` and `Status: timeout`. A run that ends `Status: timeout` with nothing else logged couldn't connect to Bedrock: with `serviceNetwork: "vpc"`, see [No route out of the private subnets](#no-route-out-of-the-private-subnets).
2. **Fix the cause.** `AccessDeniedException` means a permission change; deploying Observability again restores the stack's grants. `ThrottlingException` usually clears by itself on the next run.
3. **Run the check by hand**, without emailing, to confirm it works ([Retirement alerts](bedrock-model-access.md#retirement-alerts)).

---

## Personal details not scrubbed

With `enablePiiScrubbing` on, questions and answers are checked with Comprehend before they're written to the audit table. When a check fails, the record is still written, holding `[SCRUB_FAILED]` instead of the text, so no personal details are stored without being checked.

1. **Find the error.** Search the Lambdas' logs for `pii_scrub_failed`. It gives only the error's type (`error_type`), never the text.
2. **Fix the cause:**
   - `ThrottlingException`: more questions than Comprehend's quota for `DetectPiiEntities`. Ask for more in Service Quotas.
   - `AccessDeniedException`: the role lost `comprehend:DetectPiiEntities`. Deploy the stack that owns the Lambda again.
   - Other errors: check the [AWS Health Dashboard](https://health.aws.amazon.com/health/home) for Comprehend in the Region.

The text of the records written as `[SCRUB_FAILED]` can't be recovered. That's on purpose.

---

## Prompts can't be fetched

A use case with a `promptId` fetches its prompt from Bedrock Prompt Management. When it can't, it answers with its built-in fallback prompt, so users still get answers, but not the prompt you chose.

1. **Find the prompt.** Search the Lambdas' logs for `bedrock_prompt_resolve_error`. It names `prompt_id` and `version`, with the error.
2. **Fix the cause:**
   - `ResourceNotFoundException` or `ValidationException`: the prompt or that version doesn't exist, often after it was deleted or the use case was saved with a mistyped ID. Correct the use case's `promptId` and `promptVersion` in the admin console, or recreate the prompt ([Prompt management](../guides/prompt-management.md)).
   - `AccessDeniedException`: the role lost `bedrock:GetPrompt`. Deploy the stack that owns the Lambda again.
   - `ThrottlingException`: Prompt Management's quota. Prompts are cached, so this is usually short.
   - `ConnectTimeoutError`: there's no Prompt Management endpoint in the VPC, so see [No route out of the private subnets](#no-route-out-of-the-private-subnets).

Testing a new prompt version through a staging use case before it goes live avoids most of these; Claude Code users can run the `test-prompt` skill for it ([Claude Code skills](../guides/claude-code-skills.md)).

---

## Reranking failed

With `rerankModelId` set, every search's passages are reranked by that model in `rerankRegion`, or by the use case's own `rerankModelId`. When the call fails, the passages keep their search order, so users still get answers, but from passages in the order the vector search found them.

1. **Find the error.** Search the `<appName>-inbound-rag` log for `rerank_failed`. It names `model_id` and `region`, with the error. A `model_id` that isn't `rerankModelId` is a use case's own: choose another **Rerank model** for that use case in the admin console, or take it off `allowedRerankModelIds`.
2. **Fix the cause:**
   - `ValidationException` saying the role isn't authorised for AWS Marketplace actions: the model, such as Cohere Rerank 3.5, hasn't been enabled for the account yet. Enable it once as an admin ([first-time model access](bedrock-model-access.md#first-time-model-access)); it works for the platform a few minutes later, with no deploy.
   - Any other `ValidationException`, or `ResourceNotFoundException`: the model isn't offered in `rerankRegion`, or has been retired. Check the [Regions each rerank model is offered in](https://docs.aws.amazon.com/bedrock/latest/userguide/rerank-supported.html), and the model lifecycle email if one came. Change `rerankModelId` or `rerankRegion` and deploy ([Model lifecycle](bedrock-model-access.md#model-lifecycle--models-are-retired-over-time)).
   - `AccessDeniedException`: the model isn't enabled for the account in `rerankRegion`, or the role lost `bedrock:Rerank`. Deploy the Knowledge stack again.
   - `ThrottlingException`: the rerank model's quota in `rerankRegion`, in Service Quotas.
   - `ConnectTimeoutError` or `ReadTimeoutError`: the call gives up after 2 seconds to connect or 5 to read, twice, so a stalled search still answers. The call to `rerankRegion` leaves through the NAT or other egress, because VPC endpoints only serve their own Region, so see [No route out of the private subnets](#no-route-out-of-the-private-subnets).

To stop reranking while you fix it, remove `rerankModelId` and deploy Knowledge, Orchestration and Observability, or turn it off for one use case with **Reranking** in the admin console.

---

## A use case's model can't be used

A use case whose model isn't allowed, or whose prompt router can't be used, keeps answering with its own fallback model, else the deployment's. The model lifecycle check's daily email names each use case, its model or router, and why. The admin console's use case list flags them too.

- **Its model was taken out of `allowedModelIds`:** choose an allowed model in the admin console, or add the model back to `allowedModelIds` and deploy.
- **Its prompt router can't be used:** see [When a router can't be used](../guides/intelligent-prompt-routing.md#when-a-router-cant-be-used).

The alarm counts each question answered with another model, so it goes back to `OK` once an hour passes with none.

---

## Use case changes not recorded

The `<appName>-use-case-history` Lambda adds each change to a use case to its history, from the registry table's stream. A change it couldn't record after 10 retries leaves a message in `<appName>-use-case-history-dlq`. The use case itself was changed and works as set; only its history is missing the change. The message says where the change is in the stream, not what it was, and **the stream keeps it for only 24 hours**, so do this the same day.

1. **Find the error.** Search the Lambda's log for `use_case_change_not_recorded`.
2. **Fix the cause:**
   - `AccessDeniedException`: the role lost access to the table or, with `kmsEncryptionKey`, the key. Deploy Orchestration again.
   - `ProvisionedThroughputExceededException` or `ThrottlingException`: usually clears by itself.
   - `ValidationException` saying the item is too big: the use case's settings, held twice, are over DynamoDB's 400 KB limit. This change can't be recorded; make its settings smaller.
3. **Record the missed changes.** This reads the stream from the first missed change and sends what it finds to the Lambda. Changes already recorded aren't added twice:

   ```bash
   DLQ_URL=$(aws sqs get-queue-url --queue-name ${APP}-use-case-history-dlq --query QueueUrl --output text)
   aws sqs receive-message --queue-url "$DLQ_URL" --query "Messages[0].Body" --output text > missed.json
   ITERATOR=$(aws dynamodbstreams get-shard-iterator --shard-iterator-type AT_SEQUENCE_NUMBER \
     --stream-arn "$(jq -r .DDBStreamBatchInfo.streamArn missed.json)" \
     --shard-id "$(jq -r .DDBStreamBatchInfo.shardId missed.json)" \
     --sequence-number "$(jq -r .DDBStreamBatchInfo.startSequenceNumber missed.json)" \
     --query ShardIterator --output text)
   aws dynamodbstreams get-records --shard-iterator "$ITERATOR" --output json | jq '{Records}' > records.json
   aws lambda invoke --function-name ${APP}-use-case-history --cli-binary-format raw-in-base64-out \
     --payload file://records.json result.json
   cat result.json
   ```

   `{"batchItemFailures": []}` means they're recorded. Anything else means the cause isn't fixed yet. `TrimmedDataAccessException` means the 24 hours have passed.
4. **Clear the queue**, once every message in it is dealt with, and the alarm goes back to `OK`. Then delete the three files, which hold the use case's settings:

   ```bash
   aws sqs purge-queue --queue-url "$DLQ_URL"
   ```

A change that can't be recovered leaves a gap: the next change's `before` still shows the settings it left, but not who made it or when.

---

## Tracing a request

Every Lambda a request passes through logs its `request_id`. To follow one request from start to finish, open CloudWatch Logs Insights, select the log groups that start with `/aws/lambda/<appName>-`, and run this with the request's ID in place of `REQUEST_ID`:

```
fields @timestamp, @log, @message
| filter @message like /REQUEST_ID/
| sort @timestamp asc
| limit 100
```

- **Its trace:** every line has an `xray_trace_id`. Open it in the CloudWatch console's trace view to see each call and how long it took.
- **Its audit record**, with its tokens and outcome:

```bash
REQUEST_ID=the-request-id
aws dynamodb query --table-name ${APP}-metrics --key-condition-expression "pk = :pk" \
  --expression-attribute-values "{\":pk\":{\"S\":\"REQUEST#${REQUEST_ID}\"}}"
```

- **An agent or pipeline request's result**, kept for 24 hours:

```bash
aws dynamodb get-item --table-name ${APP}-async-results --key "{\"requestId\":{\"S\":\"${REQUEST_ID}\"}}"
```

Claude Code users can run the `debug-request` skill, which builds these queries and reads the results ([Claude Code skills](../guides/claude-code-skills.md)).
