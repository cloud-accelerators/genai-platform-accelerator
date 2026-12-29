# Alarms and Metrics

What the platform alarms on, which metric and dimensions each alarm watches, what else emails the alert topic, and the CloudWatch dashboard. Everything here is created by the Observability stack.

Names below start with `<appName>`, the `appName` setting (`genai-accelerator` by default), so `<appName>-high-hitl-rate` is `genai-accelerator-high-hitl-rate` in a default deployment.

---

## Where alerts go

Every alarm, and every email the platform sends operators, goes to one SNS topic, `<appName>-alerts`. Its only subscription is the `alarmEmailAddress` setting. AWS asks that address to confirm the subscription after each deploy that creates it, the first deploy and every one after a teardown; nothing arrives until it's confirmed ([notification emails](deployment.md#notification-emails)).

The topic's policy lets this deployment's CloudWatch alarms publish to it, by name (`<appName>-*`), and EventBridge, for AWS Health events about Bedrock. The platform's Lambdas publish with their own IAM permissions. An alarm of your own that should use this topic needs a name starting with `<appName>-`, or its own statement in the policy.

An alarm emails when it goes into `ALARM`, not every period it stays there. To send alerts to more people or to a chat or ticketing tool today, add a subscription to the topic yourself, in the SNS console or with `aws sns subscribe`.

---

## Dimensions

An alarm only sees a datapoint whose namespace, metric name and dimensions match its own exactly, so the dimensions decide what each alarm counts.

| Namespace | Published by | Dimensions |
|---|---|---|
| `AWS/Lambda` | Lambda | `FunctionName` |
| `AWS/States` | Step Functions | `StateMachineArn` |
| `GenAIAccelerator` | Every Lambda and the Strands container, with Powertools | `service` is always `accelerator`, for every publisher, so a metric from any Lambda lands in the same series. Metrics about a single use case also carry `UseCaseId`, which makes them a separate series |
| `GenAIAccelerator/Evaluation` | The nightly evaluation Lambda | `Environment` (the deploy environment, such as `dev`), once with `UseCaseId` and once without |

**The platform-wide series** of a `GenAIAccelerator` metric is the one with `service` alone, and that's the series the alarms watch. Each metric an alarm counts there is published once per event, so nothing is counted twice. Other copies, such as the runtime router's, carry `UseCaseId`.

| Metric | Published in the platform-wide series by |
|---|---|
| `AsyncAgentFailed` | The async post-processor |
| `BudgetTableErrors` | Whichever Lambda checks or records a budget |
| `CacheHitCount` | `semantic-cache` |
| `CallerAssertionNotSigned` | The agent dispatcher and pipeline executor |
| `GuardrailIntervened` | The runtime router for `simple-rag`, and the async post-processor for every other runtime |
| `HitlEscalationCount` | `quality-exception` |
| `JudgeFailCount` | `llm-judge` |
| `ModelsRetiring` | `model-lifecycle` |
| `OrphanedIndexes` | `knowledge-index` |
| `PiiScrubFailed` | The runtime router and async post-processor |
| `RerankFailures` | `inbound-rag` |
| `UseCaseModelNotAllowed` | Wherever an answer's model is chosen, once per answer: the runtime router, the pipeline executor for each step, and the nightly evaluation |

The metrics counted by more than one Lambda never carry `UseCaseId`; their log entries name the use case.

**Per-use-case series** carry `UseCaseId` as well as `service`. The runtime router adds it once it knows the use case, the async post-processor for every result, and the judge and ingestion for `JudgeScore`, `JudgeNoChunks`, `DocumentsIngested`, `DocumentsDeleted` and `ChunksIndexed`. The dashboard graphs them with `SEARCH`, which matches only when its schema lists every dimension: `{GenAIAccelerator,UseCaseId,service}`.

**Guardrail interventions:** `GuardrailIntervened` counts each request whose question or answer the guardrail stepped in on, whichever policy did it. It's published once with only `service`, which `<appName>-guardrail-interventions-high` alarms on, and once with `UseCaseId`. The caller is in the `guardrail_intervened` log entry's `user_id`, not in a dimension, which would make a metric for every user; the [dashboard](#cloudwatch-dashboard) counts them from the logs. Attacks found by the judge (`JudgePromptAttack`) or in passages and tool results aren't included.

**Failed PII scrubbing:** `PiiScrubFailed` counts each question or answer that `enablePiiScrubbing` couldn't scrub, so its audit record holds `[SCRUB_FAILED]` instead. `<appName>-pii-scrub-failed` alarms on it. The Lambda's `pii_scrub_failed` log entry gives the type of error, never the text.

**Reviewed answers:** `KnowledgeRefused` counts answers refused for personal details when a reviewer tried to add them to the knowledge base. `KnowledgeCheckFailed` counts checks Comprehend couldn't make. `CorrectionsSkipped` counts saved corrections that weren't indexed because they have no general question, or their review doesn't approve them (the `correction_skipped_review_not_approved` log entry gives the reason). `CorrectionReviewChanged` counts answers taken out again because their review changed while they were added. `HITLReleaseFailed` counts decisions that failed and whose review couldn't be put back to `PENDING` ([what to do](../runbooks/hitl-queue-management.md#a-decision-couldnt-be-put-back)). None has `UseCaseId` or an alarm.

**Skipped cache entries:** `CacheEntriesSkipped` counts semantic cache lookups that skipped entries, because the use case has more than 5,000 unexpired cached answers. It's published with only `service`; the `cache_entries_skipped` log entry names the use case. `<appName>-cache-entries-skipped` alarms on it ([what to do](../runbooks/semantic-cache-invalidation.md#cache-not-being-used-zero-hit-rate)).

**Streamed parts that couldn't be sent:** `StreamSendFailed` counts streamed answers whose WebSocket connection refused a part or the `done` message, usually because the user closed the page. `simple-rag` stops sending, finishes the answer and returns it as usual ([streaming tokens](real-time-results.md#streaming-tokens-simple-rag)). It's published with only `service`, and has no alarm, as a user closing a page isn't a fault. The `stream_send_failed` log entry gives the type of error, never the text.

**Passages left out:** `PassagesLeftOut` counts passages the [content check](documents-and-knowledge-indexes.md#checking-for-hidden-instructions) took for prompt attacks. `inbound-rag` publishes it with only `service`, and it has no alarm; the `passage_left_out` log entry names the use case and the document. Tool results left out aren't counted, only logged by the Strands container as `tool_result_left_out`.

**Failed memory saves:** `MemorySaveFailed` counts each turn that couldn't be saved to AgentCore Memory, so nothing is learned from it. The runtime router and async post-processor publish it with `UseCaseId`, so add up its series for the total. There's no alarm on it. The Lambda's `agentcore_store_event_error` log entry gives the error.

**Reranking:** with `rerankModelId` set, `inbound-rag` publishes `RerankLatency`, the milliseconds each rerank call took, including the call to `rerankRegion` when that's another Region, and `RerankFailures`, each search whose rerank call failed, so its passages kept their search order. Both are published with only `service`; the `rerank_complete` and `rerank_failed` log entries name the use case. `<appName>-rerank-failures` alarms on the failures ([what to do](../runbooks/alarm-triage.md#reranking-failed)).

**Per-router series:** `PromptRouterCalls` counts each call a prompt router answered, with `PromptRouter` (the router's name in `promptRouters`) and `InvokedModel` (the model it chose) as well as `service`: `{GenAIAccelerator,InvokedModel,PromptRouter,service}`. See [Intelligent Prompt Routing](intelligent-prompt-routing.md#step-4-check-its-working).

To see which series exist in a deployment:

```bash
aws cloudwatch list-metrics --namespace GenAIAccelerator --metric-name JudgeScore \
  --query 'Metrics[].Dimensions' --output json
```

---

## Alarms

Each alarm goes into `ALARM` when the statistic over one period crosses the threshold for the number of periods shown in a row. Unless noted, missing data counts as not breaching, so an alarm with no traffic stays `OK`.

**When one fires,** start with [Alarm Triage](../runbooks/alarm-triage.md): likely causes and quick fixes for each alarm, and what to check first when several fire together. Each alarm's description, in its email, points there too. *Where to look* below links to the runbook section with the full detail.

**Alarms on daily checks and nightly scores** use a 1-hour period, not a day. They email within the hour, go back to `OK` by themselves a few hours later, and email again the next day if the check still finds the problem. With a 1-day period an alarm could stay in `ALARM` for days after a single datapoint, and hide the next problem.

| Alarm | Watches | Fires when | What it means | Where to look |
|---|---|---|---|---|
| `<appName>-agent-runs-failed` | `GenAIAccelerator` `AsyncAgentFailed`, `service` | Sum ≥ 1 per 5 minutes | An async agent or pipeline run ended with an error it reported, such as a failed model call. The caller was told it failed | [Agent runs and executions](../runbooks/alarm-triage.md#agent-runs-and-executions) |
| `<appName>-agent-sfn-failed` | `AWS/States` `ExecutionsFailed`, the agent execution state machine | Sum ≥ 1 per 5 minutes | An async agent or pipeline request failed. There's no dead-letter queue yet, so the request itself is lost | [Agent runs and executions](../runbooks/alarm-triage.md#agent-runs-and-executions) |
| `<appName>-api-5xx` | `AWS/ApiGateway` `5XXError`, `ApiName` `<appName>-api` | Sum ≥ 5 per 5 minutes | The REST API is answering with server errors: any of its Lambdas failed, or a request ran past API Gateway's 29 seconds. The runtime router catches its own errors and answers 500, so `<appName>-runtime-router-errors` doesn't see them, but this does | [API errors and router errors](../runbooks/alarm-triage.md#api-errors-and-router-errors) |
| `<appName>-budget-blocked-high` | `GenAIAccelerator` `BudgetBlocked`, `service` | Sum ≥ 10 per hour | Many questions are being refused because a daily token budget ran out | [Cost Budget Exhaustion](../runbooks/cost-budget-exhaustion.md) |
| `<appName>-budget-table-errors` | `GenAIAccelerator` `BudgetTableErrors`, `service` | Sum ≥ 1 per 5 minutes | A token budget couldn't be checked, so the question was refused (unless `allowUncheckedBudgets` is on), or tokens couldn't be recorded, so the counters are too low | [Cost Budget Exhaustion](../runbooks/cost-budget-exhaustion.md#budgets-cant-be-checked) |
| `<appName>-cache-entries-skipped` | `GenAIAccelerator` `CacheEntriesSkipped`, `service` | Sum ≥ 1 per hour | A use case has more than 5,000 unexpired cached answers, so cache lookups skipped some | [Cache not being used](../runbooks/semantic-cache-invalidation.md#cache-not-being-used-zero-hit-rate) |
| `<appName>-caller-assertion-not-signed` | `GenAIAccelerator` `CallerAssertionNotSigned`, `service` | Sum ≥ 1 per 5 minutes | KMS couldn't sign a caller assertion, so an agent ran without one: its tools that act for the user refused, and every other tool worked | [Caller assertions not signed](../runbooks/alarm-triage.md#caller-assertions-not-signed) |
| `<appName>-eval-errors` | `AWS/Lambda` `Errors`, `<appName>-model-eval` | Sum ≥ 1 per hour | A use case's nightly evaluation failed: it answered none of its golden questions, the judge couldn't score any of them, or the run timed out. That use case has no scores today, which the score alarms treat as OK | [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md#a-run-failed) |
| `<appName>-eval-failed-questions` | `GenAIAccelerator/Evaluation` `FailedQuestionRatio`, `Environment` | Maximum ≥ 0.2 per hour | A use case left 20% or more of its golden questions unanswered, after one more try each. The highest share of any use case evaluated in that hour counts | [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md#questions-got-no-answer) |
| `<appName>-eval-faithfulness-degraded`, `<appName>-eval-answerrelevancy-degraded`, `<appName>-eval-contextprecision-degraded`, `<appName>-eval-contextrecall-degraded` | `GenAIAccelerator/Evaluation` `Faithfulness`, `AnswerRelevancy`, `ContextPrecision`, `ContextRecall`, `Environment` | Minimum < the metric's `evaluationThresholds` value per hour | The nightly evaluation scored below its threshold. The lowest score of any use case evaluated in that hour counts | [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md) |
| `<appName>-eval-score-drop` | `GenAIAccelerator/Evaluation` `ScoreDrop`, `Environment` | Maximum ≥ 0.1 per hour | A score fell by 0.1 or more since the use case's last run of the same golden dataset, even if it's still above its threshold. Not published for a use case's first run, or when its dataset has changed since the last one. The biggest fall of any use case evaluated in that hour counts | [RAGAS Evaluation Alerts](../runbooks/ragas-evaluation.md#a-score-fell-since-the-last-run) |
| `<appName>-feedback-dlq-messages` | `AWS/SQS` `ApproximateNumberOfMessagesVisible`, `<appName>-feedback-dlq` | Maximum ≥ 1 per 5 minutes. Stays in `ALARM` until the queue is empty | A reviewed answer failed to be added to the knowledge base 3 times | [Feedback Loop Failures](../runbooks/feedback-loop-failures.md) |
| `<appName>-guardrail-interventions-high` | `GenAIAccelerator` `GuardrailIntervened`, `service` | Sum ≥ 10 per 15 minutes | The guardrail is stepping in often: someone may be trying prompt attacks, or it's blocking harmless questions | [Many guardrail interventions](../runbooks/alarm-triage.md#many-guardrail-interventions) |
| `<appName>-high-hitl-rate` | `GenAIAccelerator` `HitlEscalationCount`, `service` | Sum ≥ 10 per 5 minutes, 3 periods in a row | Many answers are being escalated to human review: the judge may be too strict, or the knowledge base is missing what users ask about | [HITL Queue Management](../runbooks/hitl-queue-management.md) |
| `<appName>-high-judge-fail-rate` | `GenAIAccelerator` `JudgeFailCount`, `service` | Sum ≥ 5 per 5 minutes, 2 periods in a row | Answers are failing the judge's grounding check. Check the knowledge base is current and the prompts are right | [HITL Queue Management](../runbooks/hitl-queue-management.md) |
| `<appName>-high-p99-latency` | `AWS/Lambda` `Duration`, the runtime router | p99 ≥ 30,000 ms per 5 minutes, 3 periods in a row. Missing data is treated as missing | Slow answers: API Gateway cuts sync requests off at 29 seconds | [Circuit Breaker and Failover](../runbooks/circuit-breaker-failover.md) |
| `<appName>-hitl-workflow-failed` | `AWS/States` `ExecutionsFailed`, the `<appName>-hitl-workflow` state machine | Sum ≥ 1 per 5 minutes | A human review's workflow failed. The execution's error says why: `ReviewTimeout` (no reviewer decided within `hitlTimeoutHours`), `ReviewFailed` (the expert couldn't be notified), `CorrectionNotSaved` (the review was approved and its user told, but the answer couldn't be saved for the knowledge base), or a Lambda's error (the review couldn't be saved, or its user emailed) | [A review workflow failed](../runbooks/hitl-queue-management.md#a-review-workflow-failed) |
| `<appName>-ingestion-dlq-messages` | `AWS/SQS` `ApproximateNumberOfMessagesVisible`, `<appName>-ingestion-dlq` | Maximum ≥ 1 per 5 minutes. Stays in `ALARM` until the queue is empty | A document failed to ingest 3 times | [Document Ingestion Failures](../runbooks/document-ingestion-failures.md) |
| `<appName>-knowledge-index-errors` | `AWS/Lambda` `Errors`, `<appName>-knowledge-index` | Sum ≥ 1 per hour | Moving a use case's documents to its new index, rebuilding an index after an embedding model change, or the daily orphaned index check, failed | [Knowledge Indexes](../runbooks/knowledge-indexes.md#a-move-failed-or-didnt-finish) |
| `<appName>-model-lifecycle-errors` | `AWS/Lambda` `Errors`, `<appName>-model-lifecycle` | Sum ≥ 1 per hour | The daily model lifecycle check failed, so retiring models aren't being checked | [Model lifecycle check failed](../runbooks/alarm-triage.md#model-lifecycle-check-failed) |
| `<appName>-models-retiring` | `GenAIAccelerator` `ModelsRetiring`, `service` | Maximum ≥ 1 per hour | A Bedrock model the platform uses is Legacy, has an end-of-life date, or can't be found | [Retirement alerts](../runbooks/bedrock-model-access.md#retirement-alerts) |
| `<appName>-orphaned-indexes` | `GenAIAccelerator` `OrphanedIndexes`, `service` | Maximum ≥ 1 per hour | A knowledge index in S3 Vectors or OpenSearch Serverless that no registered use case uses still holds passages | [Knowledge Indexes](../runbooks/knowledge-indexes.md#orphaned-indexes) |
| `<appName>-pii-scrub-failed` | `GenAIAccelerator` `PiiScrubFailed`, `service` | Sum ≥ 1 per 5 minutes | A question or answer couldn't be scrubbed of personal details, so its audit record holds `[SCRUB_FAILED]` | [Personal details not scrubbed](../runbooks/alarm-triage.md#personal-details-not-scrubbed) |
| `<appName>-prompt-resolve-failed` | `GenAIAccelerator` `PromptResolveFailed`, `service` | Sum ≥ 1 per 5 minutes | Bedrock Prompt Management couldn't be reached, so use cases are answering with their built-in fallback prompts | [Prompts can't be fetched](../runbooks/alarm-triage.md#prompts-cant-be-fetched) |
| `<appName>-rerank-failures` | `GenAIAccelerator` `RerankFailures`, `service` | Sum ≥ 3 per 15 minutes | Searches couldn't be reranked, so their passages reached the model in search order. Answers still come back. Created only with `rerankModelId` set | [Reranking failed](../runbooks/alarm-triage.md#reranking-failed) |
| `<appName>-runtime-router-errors` | `AWS/Lambda` `Errors`, the runtime router | Sum ≥ 5 per 5 minutes, 2 periods in a row. Missing data is treated as missing, not as OK | The router, which every question goes through, crashed or timed out. It catches its other errors and answers 500, which `<appName>-api-5xx` counts | [API errors and router errors](../runbooks/alarm-triage.md#api-errors-and-router-errors), [Circuit Breaker and Failover](../runbooks/circuit-breaker-failover.md) |
| `<appName>-use-case-history-dlq-messages` | `AWS/SQS` `ApproximateNumberOfMessagesVisible`, `<appName>-use-case-history-dlq` | Maximum ≥ 1 per 5 minutes. Stays in `ALARM` until the queue is empty | A change to a use case couldn't be added to its history. The change itself was made. It can be recovered for only 24 hours | [Use case changes not recorded](../runbooks/alarm-triage.md#use-case-changes-not-recorded) |
| `<appName>-use-case-model-not-allowed` | `GenAIAccelerator` `UseCaseModelNotAllowed`, `service` | Sum ≥ 1 per hour | A use case was answered with another model than its own: its model isn't in `allowedModelIds`, or its prompt router was removed from `promptRouters`, switched off in AppConfig, or is on a runtime that doesn't route. It still answers, with its fallback model or the deployment's | [A use case's model can't be used](../runbooks/alarm-triage.md#a-use-cases-model-cant-be-used) |

**Not alarmed yet:** estimated spend in dollars. The `costAlertThresholdUsd` setting is reserved for that alarm, which isn't built ([configuration](../configuration.md)).

---

## Other emails to the alert topic

| Email | Sent by | When |
|---|---|---|
| A Bedrock model or prompt router in use is retiring or can't be found, naming the model, its dates and the settings and use cases that use it | The daily model lifecycle Lambda (`<appName>-model-lifecycle`) | The day a model turns Legacy, on set days before its end of life (for a router also 270 days before), every day of the last week, and every day a model or router can't be found ([Retirement alerts](../runbooks/bedrock-model-access.md#retirement-alerts)) |
| AWS Health events about Amazon Bedrock | EventBridge rule `<appName>-bedrock-health` | Whenever AWS Health publishes one for the account |
| Evaluation alert for one use case, with its scores and any questions it failed to answer | The nightly evaluation Lambda (`<appName>-model-eval`) | After a use case's nightly run in which a score is below its `evaluationThresholds` value, a score fell by 0.1 or more since its last run, or a question got no answer, as well as the alarms above |
| Knowledge indexes no registered use case uses, each with the command to delete it | The knowledge index Lambda (`<appName>-knowledge-index`) | Every day at 07:30 UTC while there are any |
| Use cases that name a model `allowedModelIds` doesn't allow, a rerank model `allowedRerankModelIds` doesn't allow, or a prompt router they can't use, with the setting, the model or router, and why | The daily model lifecycle Lambda (`<appName>-model-lifecycle`) | Every day while there are any; their questions are answered with their fallback model, or the deployment's, meanwhile |

Review requests and outcomes aren't operator alerts: they go to `hitlNotificationEmail` on a separate topic.

---

## CloudWatch dashboard

The Observability stack also creates a CloudWatch dashboard, `<appName>-platform-health`: graphs of the platform's health, such as cache hits, human review escalations, judge failures, latency, token use and errors, with the judge score and chunks indexed per use case, and the nightly evaluation: how many use cases it evaluated and how many simple-rag use cases have no golden dataset (`EvaluationRunsStarted` and `UseCasesWithoutGoldenDataset`), and per use case its faithfulness, its biggest score drop since the last run and its share of failed questions. It also graphs guardrail interventions, with a table of the 20 callers with the most over the dashboard's time range. The table is a CloudWatch Logs Insights query over the router's and post-processor's logs, charged for the data it scans each time it runs, so a long time range on a busy deployment costs more. With prompt routers defined, it also graphs each router's calls by the model that answered (`PromptRouterCalls`). Open it from **Dashboards** in the CloudWatch console, or from the Observability stack's `DashboardUrl` output. The alarms above don't depend on it.
