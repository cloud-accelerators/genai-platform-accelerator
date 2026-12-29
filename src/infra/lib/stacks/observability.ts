import * as cdk from "aws-cdk-lib";
import * as cloudwatch from "aws-cdk-lib/aws-cloudwatch";
import * as cloudwatch_actions from "aws-cdk-lib/aws-cloudwatch-actions";
import * as sns from "aws-cdk-lib/aws-sns";
import * as sns_subscriptions from "aws-cdk-lib/aws-sns-subscriptions";
import * as events from "aws-cdk-lib/aws-events";
import * as targets from "aws-cdk-lib/aws-events-targets";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as iam from "aws-cdk-lib/aws-iam";
import { Construct } from "constructs";
import { AcceleratorFunction } from "../constructs/accelerator-function";
import { AcceleratorConfig, evaluationThresholds, rerankSettings } from "../config";
import { POWERTOOLS_LAYER_ARN } from "../powertools-layer";
import { serviceCode } from "../service-code";
import { sharedUtilsLayer } from "../shared-utils-layer";
import { bedrockModelResources } from "../bedrock-iam";
import { FoundationOutputs } from "./foundation";
import { OrchestrationOutputs } from "./orchestration";
import { SecurityOutputs } from "./security";
import { resourceNames } from "../names";
import { partitionOf } from "../partition";
import { lambdaNetwork } from "../lambda-network";
import { hasPromptRouters, promptRoutersEnv, promptRoutersReadStatement } from "../prompt-routers";
import { EVAL_METRICS_NAMESPACE, METRICS_NAMESPACE, METRICS_SERVICE, platformDimensions } from "../metrics";
import { acknowledge } from "../nag";

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  foundationOutputs: FoundationOutputs;
  /** The deployment's guardrail, which the evaluation gives use cases without their own, as the router does. */
  securityOutputs: Pick<SecurityOutputs, "bedrockGuardrailId">;
  orchestrationOutputs: OrchestrationOutputs;
}

/** How far (0–1) a score can fall since a use case's last run of the same golden dataset before it alarms and emails. */
export const EVAL_SCORE_DROP_LIMIT = 0.1;

/** The share (0–1) of a run's golden questions that can go unanswered before it alarms. */
export const EVAL_FAILED_QUESTION_LIMIT = 0.2;

/** How many guardrail interventions in 15 minutes, across the platform, it takes to alarm. */
export const GUARDRAIL_INTERVENTION_LIMIT = 10;

/**
 * The period of the alarms on once-a-day checks and nightly scores.
 *
 * An hour, not a day: with a 1-day period CloudWatch kept re-evaluating the
 * last datapoint after the metric stopped, so an alarm stayed in ALARM for days
 * and hid the next problem. An hour lets it go back to OK a few hours later, and
 * a check that still finds the problem the next day emails again.
 */
export const DAILY_CHECK_PERIOD = cdk.Duration.hours(1);

/** Ends every alarm's description, so each alarm email says where to start. */
export const ALARM_TRIAGE_POINTER = "Likely causes and fixes: docs/runbooks/alarm-triage.md";

/** CloudWatch dashboards and alarms, the nightly evaluation, and the daily model lifecycle check. */
export class AcceleratorObservabilityStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));

    const { orchestrationOutputs: oo, foundationOutputs: fo, securityOutputs: so, config } = props;
    const names = resourceNames(config);

    // ── SNS alert topic ─────────────────────────────────────────────────────
    const alertTopic = new sns.Topic(this, "AlertTopic", {
      topicName: names.name("alerts"),
      displayName: "GenAI Platform Accelerator Platform Alerts",
      enforceSSL: true,
      // The key's policy lets this deployment's alarms and rules use it (allowServiceUse)
      masterKey: fo.dataKey,
    });
    alertTopic.addSubscription(new sns_subscriptions.EmailSubscription(config.alarmEmailAddress));
    // These statements give the topic a policy of its own, which replaces SNS's
    // default one. Each service may publish only for this deployment's own
    // alarms or rules, so no one else in the account can send fake alerts
    alertTopic.addToResourcePolicy(new iam.PolicyStatement({
      sid: "CloudWatchAlarms",
      principals: [new iam.ServicePrincipal("cloudwatch.amazonaws.com")],
      actions: ["sns:Publish"],
      resources: [alertTopic.topicArn],
      conditions: {
        StringEquals: { "aws:SourceAccount": this.account },
        ArnLike: {
          "aws:SourceArn": `arn:${partitionOf(this)}:cloudwatch:${this.region}:${this.account}:alarm:${names.name("*")}`,
        },
      },
    }));

    // ── CloudWatch metrics (custom namespace) ───────────────────────────────
    const ns = METRICS_NAMESPACE;

    // The platform-wide series: the service dimension only. Each count below
    // has one publisher there, so nothing is counted twice: HitlEscalationCount
    // from quality-exception (every escalation, sync or async), CacheHitCount
    // from semantic-cache, JudgeFailCount from llm-judge. The router's and the
    // async postprocessor's copies carry UseCaseId too, so they stay separate.
    const platformMetric = (metricName: string, period: cdk.Duration) =>
      new cloudwatch.Metric({
        namespace: ns, metricName, dimensionsMap: platformDimensions,
        statistic: "Sum", period,
      });

    const hitlEscalationRate = platformMetric("HitlEscalationCount", cdk.Duration.minutes(5));
    const cacheHitRate       = platformMetric("CacheHitCount", cdk.Duration.minutes(5));
    const judgeFailRate      = platformMetric("JudgeFailCount", cdk.Duration.minutes(5));
    const inputTokens        = platformMetric("InputTokens", cdk.Duration.hours(1));
    const outputTokens       = platformMetric("OutputTokens", cdk.Duration.hours(1));

    // ── Alarms ──────────────────────────────────────────────────────────────
    const hitlAlarm = new cloudwatch.Alarm(this, "HighHitlEscalation", {
      metric: hitlEscalationRate,
      threshold: 10,
      evaluationPeriods: 3,
      alarmName: names.name("high-hitl-rate"),
      alarmDescription: "HITL escalation rate is high - judge may be under-confident or KB needs updating",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    hitlAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // Judge fail rate alarm — triggers when judge scores drop below threshold.
    // JudgeFailCount has no UseCaseId, so this aggregates across all use cases.
    const judgeFailAlarm = new cloudwatch.Alarm(this, "HighJudgeFailRate", {
      metric: judgeFailRate,
      threshold: 5,
      evaluationPeriods: 2,
      alarmName: names.name("high-judge-fail-rate"),
      alarmDescription: "Judge failure rate is elevated - responses are failing grounding checks. Check KB freshness and prompt quality.",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    judgeFailAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // Prompt resolve failure alarm — Bedrock Prompt Management unavailable or throttled.
    // Falls back to hardcoded defaults silently; this alarm makes the degradation visible.
    const promptResolveFailAlarm = new cloudwatch.Alarm(this, "PromptResolveFailed", {
      metric: platformMetric("PromptResolveFailed", cdk.Duration.minutes(5)),
      threshold: 1,
      evaluationPeriods: 1,
      alarmName: names.name("prompt-resolve-failed"),
      alarmDescription: "Bedrock Prompt Management fetch failed - use cases have fallen back to hardcoded prompts",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    promptResolveFailAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // Reranking that fails leaves passages in search order, and answers still come
    // back, so only this shows it: a retired or unavailable rerank model fails every search
    if (rerankSettings(config)) {
      const rerankFailuresAlarm = new cloudwatch.Alarm(this, "RerankFailures", {
        metric: platformMetric("RerankFailures", cdk.Duration.minutes(15)),
        threshold: 3,
        comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        evaluationPeriods: 1,
        alarmName: names.name("rerank-failures"),
        alarmDescription: "Reranking search results failed, so passages reach the model in search order. " +
          `See the ${names.name("inbound-rag")} Lambda's log for rerank_failed`,
        treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
      });
      rerankFailuresAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));
    }

    // Agent execution Step Functions failure alarm.
    // Fires when an async strands / pipeline SFN execution fails
    // (not HITL escalation — that is a successful execution). With no dead-letter
    // queue yet, this is the only signal that requests are being lost.
    const sfnFailAlarm = new cloudwatch.Alarm(this, "AgentSfnFailed", {
      metric: oo.agentExecutionSfn.metricFailed({ period: cdk.Duration.minutes(5) }),
      threshold: 1,
      evaluationPeriods: 1,
      alarmName: names.name("agent-sfn-failed"),
      alarmDescription: "Async agent Step Functions execution failed - requests may be silently lost until a DLQ is in place",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    sfnFailAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    const routerErrors = new cloudwatch.Alarm(this, "RuntimeRouterErrors", {
      metric: oo.runtimeRouterFn.metricErrors({ period: cdk.Duration.minutes(5) }),
      threshold: 5,
      evaluationPeriods: 2,
      alarmName: names.name("runtime-router-errors"),
      alarmDescription: "Runtime router Lambda is throwing errors",
    });
    routerErrors.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    const p99Latency = new cloudwatch.Alarm(this, "HighLatency", {
      metric: oo.runtimeRouterFn.metricDuration({ statistic: "p99", period: cdk.Duration.minutes(5) }),
      threshold: 30000, // 30 seconds
      evaluationPeriods: 3,
      alarmName: names.name("high-p99-latency"),
      alarmDescription: "P99 end-to-end latency is above 30 seconds",
    });
    p99Latency.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // ── Failure alarms ───────────────────────────────────────────────────────
    // Each fires on the first failure in a period and emails the alert topic.
    // Resources in other stacks are named, not referenced, so Observability
    // doesn't lock their exports
    const alarmOnFailures = (id: string, alarmName: string, metric: cloudwatch.IMetric,
      threshold: number, alarmDescription: string) => {
      const alarm = new cloudwatch.Alarm(this, id, {
        metric, threshold, alarmDescription,
        comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        evaluationPeriods: 1,
        alarmName: names.name(alarmName),
        treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
      });
      alarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));
    };

    // The router catches its own errors and answers 500, so its Lambda errors
    // alarm only sees crashes. This counts every API Lambda, and API Gateway's
    // own 29-second timeouts
    alarmOnFailures("Api5xxErrors", "api-5xx", new cloudwatch.Metric({
      namespace: "AWS/ApiGateway", metricName: "5XXError",
      dimensionsMap: { ApiName: names.name("api") },
      statistic: "Sum", period: cdk.Duration.minutes(5),
    }), 5, "The REST API answered 5 or more requests with a server error (5XX) in 5 minutes. Its access log " +
      "and the Lambdas' logs give each request's error");

    // Runs that ended with an error the agent or pipeline reported; a run that
    // crashed fails its execution instead, which agent-sfn-failed counts
    alarmOnFailures("AgentRunsFailed", "agent-runs-failed",
      platformMetric("AsyncAgentFailed", cdk.Duration.minutes(5)), 1,
      "An async agent or pipeline run ended with an error, and its caller was told it failed. " +
      `The ${names.name("async-postprocessor")} Lambda's log has the runtime's error`);

    alarmOnFailures("HitlWorkflowFailed", "hitl-workflow-failed", new cloudwatch.Metric({
      namespace: "AWS/States", metricName: "ExecutionsFailed",
      dimensionsMap: {
        StateMachineArn: `arn:${partitionOf(this)}:states:${this.region}:${this.account}:stateMachine:` +
          names.name("hitl-workflow"),
      },
      statistic: "Sum", period: cdk.Duration.minutes(5),
    }), 1, "A human review's workflow failed: no reviewer decided in time (ReviewTimeout), the expert couldn't be " +
      "notified (ReviewFailed), an approved answer couldn't be saved for the knowledge base (CorrectionNotSaved), or the " +
      "review couldn't be saved or its user emailed. The execution's error says " +
      "which; see docs/runbooks/hitl-queue-management.md (A review workflow failed)");

    // A message stays in a dead-letter queue until someone redrives or deletes
    // it, so these stay in ALARM until then
    const dlqAlarm = (id: string, queue: string, runbook: string, holds = "messages that failed 3 times") =>
      alarmOnFailures(id, `${queue}-messages`, new cloudwatch.Metric({
        namespace: "AWS/SQS", metricName: "ApproximateNumberOfMessagesVisible",
        dimensionsMap: { QueueName: names.name(queue) },
        statistic: "Maximum", period: cdk.Duration.minutes(5),
      }), 1, `The ${names.name(queue)} dead-letter queue holds ${holds}. See ${runbook}`);
    dlqAlarm("IngestionDlqMessages", "ingestion-dlq", "docs/runbooks/document-ingestion-failures.md");
    dlqAlarm("FeedbackDlqMessages", "feedback-dlq", "docs/runbooks/feedback-loop-failures.md");
    dlqAlarm("UseCaseHistoryDlqMessages", "use-case-history-dlq",
      "docs/runbooks/alarm-triage.md (Use case changes not recorded): they can be recovered for only 24 hours",
      "use case changes that couldn't be added to their history");

    alarmOnFailures("CallerAssertionNotSigned", "caller-assertion-not-signed",
      platformMetric("CallerAssertionNotSigned", cdk.Duration.minutes(5)), 1,
      "KMS couldn't sign a caller assertion, so an agent ran without one and its tools that act for the user " +
      "refused. The agent-dispatcher or pipeline-executor log has the error");

    alarmOnFailures("PiiScrubFailed", "pii-scrub-failed",
      platformMetric("PiiScrubFailed", cdk.Duration.minutes(5)), 1,
      "A question or answer couldn't be scrubbed of personal details, so its audit record holds [SCRUB_FAILED] " +
      "instead. The Lambda's pii_scrub_failed log entry gives the type of error");

    alarmOnFailures("CacheEntriesSkipped", "cache-entries-skipped",
      platformMetric("CacheEntriesSkipped", cdk.Duration.hours(1)), 1,
      "A use case has more than 5,000 unexpired cached answers, so cache lookups skipped some. The " +
      "cache_entries_skipped log entry names it; see docs/runbooks/semantic-cache-invalidation.md");

    // Counts every guardrail policy, so a few an hour are normal: this is for a
    // run of them, such as someone trying one prompt attack after another
    const guardrailBlocks = platformMetric("GuardrailIntervened", cdk.Duration.minutes(15));
    alarmOnFailures("GuardrailInterventionsHigh", "guardrail-interventions-high", guardrailBlocks,
      GUARDRAIL_INTERVENTION_LIMIT,
      `The guardrail stepped in on ${GUARDRAIL_INTERVENTION_LIMIT} or more questions or answers in 15 minutes, so ` +
      `someone may be trying prompt attacks. The ${names.name("platform-health")} dashboard counts them per caller`);

    // ── Platform health dashboard ───────────────────────────────────────────
    const dashboard = new cloudwatch.Dashboard(this, "PlatformHealthDashboard", {
      dashboardName: names.name("platform-health"),
    });

    dashboard.addWidgets(
      new cloudwatch.TextWidget({
        markdown: "# GenAI Platform Accelerator - Platform Health",
        width: 24, height: 1,
      })
    );

    dashboard.addWidgets(
      new cloudwatch.SingleValueWidget({
        title: "Cache hit rate (5m)",
        metrics: [cacheHitRate],
        width: 6, height: 4,
      }),
      new cloudwatch.SingleValueWidget({
        title: "HITL escalations (5m)",
        metrics: [hitlEscalationRate],
        width: 6, height: 4,
      }),
      new cloudwatch.SingleValueWidget({
        title: "Judge failures (5m)",
        metrics: [judgeFailRate],
        width: 6, height: 4,
      }),
      new cloudwatch.SingleValueWidget({
        title: "Runtime router P99 latency",
        metrics: [oo.runtimeRouterFn.metricDuration({ statistic: "p99" })],
        width: 6, height: 4,
      }),
    );

    dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: "LLM Token Usage (hourly)",
        left: [inputTokens, outputTokens],
        width: 12, height: 6,
      }),
      new cloudwatch.GraphWidget({
        title: "Runtime router invocations vs errors",
        left: [oo.runtimeRouterFn.metricInvocations()],
        right: [oo.runtimeRouterFn.metricErrors()],
        width: 12, height: 6,
      }),
    );

    // ── Scheduled evaluation (nightly) ──────────────────────────────────────
    const evalMode = config.evaluationMode ?? "ragas";
    const thresholds = evaluationThresholds(config);
    // The evaluation scores' Environment dimension, which the alarms below match
    const environment = props.tags.Environment ?? "dev";
    const powertoolsLayer = lambda.LayerVersion.fromLayerVersionArn(
      this, "EvalPowertoolsLayer", POWERTOOLS_LAYER_ARN(this)
    );

    const modelEvalFn = new AcceleratorFunction(this, "ModelEvalFn", {
      functionName: names.name("model-eval"),
      runtime: lambda.Runtime.PYTHON_3_12,
      handler: "src/handler.handler",
      code: serviceCode("../services/evaluation"),
      timeout: cdk.Duration.minutes(15),
      memorySize: 512,
      // In the VPC with serviceNetwork "vpc", like the runtime it asks
      ...lambdaNetwork(fo.vpc, fo.lambdaSg),
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      // A failed use case run isn't repeated: it would score the same questions
      // twice. The errors alarm below reports it instead
      retryAttempts: 0,
      environment: {
        // The deployment's settings, which use cases without their own get, as
        // the router gives them; the AppConfig flags override the models
        BEDROCK_MODEL_ID:    config.bedrockModelId,
        FALLBACK_MODEL_ID:   config.fallbackModelId,
        JUDGE_MODEL_ID:      config.judgeModelId,
        JUDGE_FALLBACK_MODEL_ID: config.judgeFallbackModelId,
        ALLOWED_MODEL_IDS:   JSON.stringify(config.allowedModelIds ?? []),
        MODEL_FAILOVER_THRESHOLD: String(config.modelFailoverThreshold ?? 5),
        // Not GUARDRAIL_ID, which invoke_model would apply to the judge's calls too
        USE_CASE_GUARDRAIL_ID: so.bedrockGuardrailId,
        RAG_TOP_K:           String(config.ragTopK),
        MAX_TOKENS:          String(config.maxTokens),
        // Reads the AppConfig flags through it, as the router does
        CIRCUIT_BREAKER_FN:  names.name("circuit-breaker"),
        // Asks each use case its golden questions through it, directly
        RUNTIME_SIMPLE_RAG_FN: names.name("runtime-simple-rag"),
        USE_CASE_REGISTRY_TABLE: fo.useCaseRegistryTable.tableName,
        // Answer relevancy compares the question with ones generated from the answer
        EMBEDDING_MODEL_ID:  config.embeddingModelId,
        // The scores below which it emails; the alarms below use the same
        EVAL_THRESHOLDS:     JSON.stringify({
          faithfulness: thresholds.faithfulness, answer_relevancy: thresholds.answerRelevancy,
          context_precision: thresholds.contextPrecision, context_recall: thresholds.contextRecall,
        }),
        // The fall since the last run that emails, and the share of failed questions
        // the alarm watches for; the alarms below use the same
        EVAL_SCORE_DROP_LIMIT:      String(EVAL_SCORE_DROP_LIMIT),
        EVAL_FAILED_QUESTION_LIMIT: String(EVAL_FAILED_QUESTION_LIMIT),
        // invoke_model counts Bedrock failures there, and choose_models reads them
        COST_BUDGET_TABLE:   fo.costBudgetTable.tableName,
        KNOWLEDGE_BUCKET:    fo.knowledgeBucket.bucketName,
        METRICS_TABLE:       fo.metricsTable.tableName,
        ALERT_TOPIC_ARN:     alertTopic.topicArn,
        EVALUATION_MODE:     evalMode,
        // A use case's prompt-router:<name> is resolved as the router does
        ...promptRoutersEnv(config, names),
        ENVIRONMENT:         environment,
        POWERTOOLS_SERVICE_NAME:       METRICS_SERVICE,
        POWERTOOLS_METRICS_NAMESPACE:  METRICS_NAMESPACE,
        POWERTOOLS_LOG_LEVEL:          "INFO",
      },
      description: `Nightly evaluation of each use case with RAGAS-style metrics (mode: ${evalMode})`,
    });
    fo.knowledgeBucket.grantRead(modelEvalFn);
    // Each run's result, beside the dataset, for the documents API to show
    fo.knowledgeBucket.grantPut(modelEvalFn, "eval/*/last-result.json");
    fo.metricsTable.grantReadWriteData(modelEvalFn);
    fo.costBudgetTable.grantReadWriteData(modelEvalFn);
    fo.useCaseRegistryTable.grantReadData(modelEvalFn);
    // By name, not references, so Observability doesn't lock exports of
    // Orchestration's functions; and its own, which the nightly run starts once
    // per use case (a reference to itself would be a circular dependency)
    const functionArn = (name: string) =>
      `arn:${partitionOf(this)}:lambda:${this.region}:${this.account}:function:${names.name(name)}`;
    modelEvalFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AskUseCasesAndReadFlags",
      actions: ["lambda:InvokeFunction"],
      resources: [functionArn("circuit-breaker"), functionArn("runtime-simple-rag"),
        functionArn("model-eval"), `${functionArn("model-eval")}:*`],
    }));
    alertTopic.grantPublish(modelEvalFn);
    // The scores go to CloudWatch with PutMetricData, not Powertools' log
    // format, so the alarms below get them as 0-1 values
    modelEvalFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "PublishEvaluationScores",
      actions: ["cloudwatch:PutMetricData"],
      resources: ["*"],
      conditions: { StringEquals: { "cloudwatch:namespace": EVAL_METRICS_NAMESPACE } },
    }));
    modelEvalFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockInvoke",
      actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      resources: bedrockModelResources(this, config),
    }));

    new events.Rule(this, "NightlyEvalRule", {
      schedule: events.Schedule.expression(config.evaluationSchedule),
      targets: [new targets.LambdaFunction(modelEvalFn)],
      ruleName: names.name("nightly-model-eval"),
      description: `Starts the nightly evaluation of each use case (mode: ${evalMode})`,
    });

    // Each use case's run is started asynchronously, so a run that fails (the
    // use case answered none of its questions, or the Lambda timed out) would
    // otherwise go unnoticed: its scores are just missing, which the score
    // alarms treat as OK
    const evalErrorsAlarm = new cloudwatch.Alarm(this, "EvalErrorsAlarm", {
      metric: modelEvalFn.metricErrors({ period: DAILY_CHECK_PERIOD, statistic: "Sum" }),
      threshold: 1,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      evaluationPeriods: 1,
      alarmName: names.name("eval-errors"),
      alarmDescription: `A run of the ${names.name("model-eval")} Lambda failed, so a use case has no ` +
        "evaluation scores today. Its log names the use case; see docs/runbooks/ragas-evaluation.md",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    evalErrorsAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // ── Model lifecycle alerts ───────────────────────────────────────────────
    // A daily check of every model the platform calls, from the settings, the
    // AppConfig flags and the use cases' overrides, against Bedrock's lifecycle.
    // It also names use cases whose own model isn't in allowedModelIds. It emails the
    // details itself on set days; the alarm below emails the first day a model
    // has a problem, including right after a deploy.
    // The judge searches its own Knowledge Base only in bedrock-kb mode
    const judgeKnowledgeBaseId = config.judgeGroundingSource === "bedrock-kb" ? config.judgeKnowledgeBaseId : undefined;
    const modelLifecycleFn = new AcceleratorFunction(this, "ModelLifecycleFn", {
      functionName: names.name("model-lifecycle"),
      runtime: lambda.Runtime.PYTHON_3_12,
      handler: "src/handler.handler",
      code: serviceCode("../services/model-lifecycle"),
      timeout: cdk.Duration.minutes(2),
      memorySize: 256,
      ...lambdaNetwork(fo.vpc, fo.lambdaSg),
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        BEDROCK_MODEL_ID:        config.bedrockModelId,
        JUDGE_MODEL_ID:          config.judgeModelId,
        FALLBACK_MODEL_ID:       config.fallbackModelId,
        JUDGE_FALLBACK_MODEL_ID: config.judgeFallbackModelId,
        EMBEDDING_MODEL_ID:      config.embeddingModelId,
        // Unset with Bedrock's default parser, which needs no model
        KNOWLEDGE_BASE_PARSING_MODEL_ID: config.knowledgeBaseParsingModelId ?? "",
        // Each Knowledge Base's embedding model is looked up from its ID
        BEDROCK_KB_ID:           fo.bedrockKnowledgeBaseId ?? "",
        JUDGE_KB_ID:             judgeKnowledgeBaseId ?? "",
        // Checked in the Region inbound-rag calls it in; unset when nothing is reranked
        RERANK_MODEL_ID:         rerankSettings(config)?.modelId ?? "",
        RERANK_REGION:           rerankSettings(config)?.region ?? "",
        ALLOWED_RERANK_MODEL_IDS: JSON.stringify(rerankSettings(config)?.allowedModelIds ?? []),
        // Used when the AppConfig flags can't be read; [] allows any model
        ALLOWED_MODEL_IDS:       JSON.stringify(config.allowedModelIds ?? []),
        // Reads the AppConfig flags through it, as the router does
        CIRCUIT_BREAKER_FN:      names.name("circuit-breaker"),
        USE_CASE_REGISTRY_TABLE: fo.useCaseRegistryTable.tableName,
        ALERT_TOPIC_ARN:         alertTopic.topicArn,
        RESOURCE_PREFIX:         names.prefix,
        // Each router is checked by name, and so are the use cases on it
        ...promptRoutersEnv(config, names),
        POWERTOOLS_SERVICE_NAME:       METRICS_SERVICE,
        POWERTOOLS_METRICS_NAMESPACE:  METRICS_NAMESPACE,
        POWERTOOLS_LOG_LEVEL:          "INFO",
      },
      description: "Daily check that no Bedrock model the platform uses is being retired",
    });
    fo.useCaseRegistryTable.grantReadData(modelLifecycleFn);
    alertTopic.grantPublish(modelLifecycleFn);
    if (hasPromptRouters(config)) {
      modelLifecycleFn.addToRolePolicy(promptRoutersReadStatement(this, names));
      modelEvalFn.addToRolePolicy(promptRoutersReadStatement(this, names));
    }
    // By name, not a reference, so Observability doesn't lock an export of Orchestration's
    modelLifecycleFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "ReadAppConfigFlags",
      actions: ["lambda:InvokeFunction"],
      resources: [`arn:${partitionOf(this)}:lambda:${this.region}:${this.account}:function:${names.name("circuit-breaker")}`],
    }));
    // Read-only lifecycle lookups, in every Region an inference profile uses
    modelLifecycleFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockModelLifecycle",
      actions: ["bedrock:GetFoundationModel", "bedrock:GetInferenceProfile", "bedrock:GetPromptRouter"],
      resources: ["*"],
    }));
    const knowledgeBaseIds = [...new Set([fo.bedrockKnowledgeBaseId, judgeKnowledgeBaseId])].filter(id => id !== undefined);
    if (knowledgeBaseIds.length > 0) {
      modelLifecycleFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "ReadKnowledgeBaseEmbeddingModel",
        actions: ["bedrock:GetKnowledgeBase"],
        resources: knowledgeBaseIds.map(id =>
          `arn:${partitionOf(this)}:bedrock:${this.region}:${this.account}:knowledge-base/${id}`),
      }));
    }

    new events.Rule(this, "ModelLifecycleRule", {
      schedule: events.Schedule.cron({ minute: "0", hour: "7" }),
      targets: [new targets.LambdaFunction(modelLifecycleFn)],
      ruleName: names.name("model-lifecycle"),
      description: "Daily check of the Bedrock models the platform uses for retirement",
    });

    const modelsRetiringAlarm = new cloudwatch.Alarm(this, "ModelsRetiringAlarm", {
      metric: new cloudwatch.Metric({
        namespace: ns, metricName: "ModelsRetiring", dimensionsMap: platformDimensions,
        statistic: "Maximum", period: DAILY_CHECK_PERIOD,
      }),
      threshold: 1,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      evaluationPeriods: 1,
      alarmName: names.name("models-retiring"),
      alarmDescription: "A Bedrock model the platform uses is Legacy, has an end-of-life date, or can't be found. " +
        `The ${names.name("model-lifecycle")} Lambda's email or log names it; see docs/runbooks/bedrock-model-access.md`,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    modelsRetiringAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // Without this, a check that keeps failing would never warn anyone
    const modelLifecycleErrorsAlarm = new cloudwatch.Alarm(this, "ModelLifecycleErrorsAlarm", {
      metric: modelLifecycleFn.metricErrors({ period: DAILY_CHECK_PERIOD, statistic: "Sum" }),
      threshold: 1,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      evaluationPeriods: 1,
      alarmName: names.name("model-lifecycle-errors"),
      alarmDescription: "The daily model lifecycle check failed, so retiring models aren't being checked",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    modelLifecycleErrorsAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // Knowledge indexes no use case uses, found daily by Orchestration's knowledge-index
    // Lambda, which also emails their names; the metric and function are named, not referenced
    const orphanedIndexesAlarm = new cloudwatch.Alarm(this, "OrphanedIndexesAlarm", {
      metric: new cloudwatch.Metric({
        namespace: ns, metricName: "OrphanedIndexes", dimensionsMap: platformDimensions,
        statistic: "Maximum", period: DAILY_CHECK_PERIOD,
      }),
      threshold: 1,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      evaluationPeriods: 1,
      alarmName: names.name("orphaned-indexes"),
      alarmDescription: "A knowledge index no registered use case uses still holds passages. The " +
        `${names.name("knowledge-index")} Lambda's email names it; see docs/runbooks/knowledge-indexes.md`,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    orphanedIndexesAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // A move or orphan check that fails would otherwise go unnoticed
    const knowledgeIndexErrorsAlarm = new cloudwatch.Alarm(this, "KnowledgeIndexErrorsAlarm", {
      metric: new cloudwatch.Metric({
        namespace: "AWS/Lambda", metricName: "Errors",
        dimensionsMap: { FunctionName: names.name("knowledge-index") },
        statistic: "Sum", period: DAILY_CHECK_PERIOD,
      }),
      threshold: 1,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      evaluationPeriods: 1,
      alarmName: names.name("knowledge-index-errors"),
      alarmDescription: "Moving a use case's documents to its new index, rebuilding an index after an embedding " +
        "model change, or the daily orphaned index check, failed. " +
        `See the ${names.name("knowledge-index")} Lambda's log group`,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    knowledgeIndexErrorsAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // A use case answered with another model than it was set up with: its own
    // model taken off the allowed list, or its prompt router removed or switched
    // off. It keeps answering, so without this only the logs would show it
    const useCaseModelNotAllowedAlarm = new cloudwatch.Alarm(this, "UseCaseModelNotAllowedAlarm", {
      metric: new cloudwatch.Metric({
        namespace: ns, metricName: "UseCaseModelNotAllowed", dimensionsMap: platformDimensions,
        statistic: "Sum", period: DAILY_CHECK_PERIOD,
      }),
      threshold: 1,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      evaluationPeriods: 1,
      alarmName: names.name("use-case-model-not-allowed"),
      alarmDescription: "A use case was answered with another model than its own: its model isn't allowed, or its " +
        `prompt router was removed or switched off. The ${names.name("model-lifecycle")} Lambda's daily email names ` +
        "the use cases; see docs/guides/intelligent-prompt-routing.md",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    useCaseModelNotAllowedAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // AWS Health events about Bedrock, such as retirement notices, when Health
    // publishes them; they reach EventBridge without a support plan
    const bedrockHealthRule = new events.Rule(this, "BedrockHealthRule", {
      eventPattern: { source: ["aws.health"], detail: { service: ["BEDROCK"] } },
      // Not targets.SnsTopic, which lets every EventBridge rule in the account
      // publish to the topic; the statement below lets only this one
      targets: [{ bind: () => ({ arn: alertTopic.topicArn }) }],
      ruleName: names.name("bedrock-health"),
      description: "Sends AWS Health events about Amazon Bedrock to the alert topic",
    });
    alertTopic.addToResourcePolicy(new iam.PolicyStatement({
      sid: "EventBridgeRules",
      principals: [new iam.ServicePrincipal("events.amazonaws.com")],
      actions: ["sns:Publish"],
      resources: [alertTopic.topicArn],
      conditions: {
        StringEquals: { "aws:SourceAccount": this.account },
        ArnEquals: { "aws:SourceArn": bedrockHealthRule.ruleArn },
      },
    }));

    // ── Bedrock Model Invocation Logging ─────────────────────────────────────
    // Logs every Bedrock request and response body to CloudWatch Logs.
    // Account-level resource — applies to all Bedrock calls in this region.
    // Set enableInvocationLogging: true in config to enable.
    if (config.enableInvocationLogging) {
      const invocationLogGroup = new logs.LogGroup(this, "BedrockInvocationLogs", {
        logGroupName: "/aws/bedrock/model-invocations",
      });

      const invocationLoggingRole = new iam.Role(this, "BedrockInvocationLoggingRole", {
        roleName: names.name("bedrock-invocation-logging"),
        assumedBy: new iam.ServicePrincipal("bedrock.amazonaws.com"),
        inlinePolicies: {
          CloudWatchLogs: new iam.PolicyDocument({
            statements: [new iam.PolicyStatement({
              actions: ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
              resources: [`${invocationLogGroup.logGroupArn}:*`],
            })],
          }),
        },
      });
      acknowledge(invocationLoggingRole, {
        "AwsSolutions-IAM5": "Writes log streams in its own log group (log-group ARN:*)",
      });

      const invocationLogging = new cdk.CfnResource(this, "BedrockInvocationLogging", {
        type: "AWS::Bedrock::LoggingConfiguration",
        properties: {
          LoggingConfig: {
            CloudWatchConfig: {
              LogGroupName: invocationLogGroup.logGroupName,
              RoleArn:      invocationLoggingRole.roleArn,
            },
            TextDataDeliveryEnabled:      true,
            ImageDataDeliveryEnabled:     false,
            EmbeddingDataDeliveryEnabled: false,
          },
        },
      });
      // CDK's template check doesn't know this type yet; CloudFormation does
      cdk.Validations.of(invocationLogging).acknowledge({
        id: "CloudFormation-Validate::F3006",
        reason: "AWS::Bedrock::LoggingConfiguration is a valid type missing from the validator's schema",
      });

      new cdk.CfnOutput(this, "BedrockInvocationLogGroupName", {
        value: invocationLogGroup.logGroupName,
        exportName: names.name("bedrock-invocation-logs"),
        description: "CloudWatch log group - every Bedrock request and response body",
      });
    }


    // ── Evaluation quality alarms ────────────────────────────────────────────
    // The evaluation Lambda publishes each score twice: per use case (UseCaseId
    // and Environment) and for the whole environment (Environment only). The
    // alarms watch the second with Minimum, so the lowest score of any use case
    // evaluated that day counts. Scores and thresholds are 0–1, matching
    // THRESHOLDS in the evaluation Lambda.
    const evalNs = EVAL_METRICS_NAMESPACE;
    const evalMetrics = ["Faithfulness","AnswerRelevancy","ContextPrecision","ContextRecall"];
    const evalThresholds: Record<string, number> = {
      Faithfulness: thresholds.faithfulness, AnswerRelevancy: thresholds.answerRelevancy,
      ContextPrecision: thresholds.contextPrecision, ContextRecall: thresholds.contextRecall,
    };

    evalMetrics.forEach(metricName => {
      const alarm = new cloudwatch.Alarm(this, `EvalAlarm${metricName}`, {
        metric: new cloudwatch.Metric({
          namespace: evalNs,
          metricName,
          dimensionsMap: { Environment: environment },
          statistic: "Minimum",
          period: DAILY_CHECK_PERIOD,
        }),
        threshold: evalThresholds[metricName],
        comparisonOperator: cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
        evaluationPeriods: 1,
        alarmName: `${names.name("eval")}-${metricName.toLowerCase()}-degraded`,
        alarmDescription: `RAG evaluation metric ${metricName} dropped below threshold`,
        treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
      });
      alarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));
    });

    // A score can fall a long way and stay above its threshold. ScoreDrop is the
    // biggest fall of any score since the use case's last run of the same
    // dataset; FailedQuestionRatio the share of golden questions left unanswered.
    // Maximum, so the worst use case that night counts
    const evalLimitAlarm = (id: string, metricName: string, threshold: number, alarmName: string, description: string) => {
      const alarm = new cloudwatch.Alarm(this, id, {
        metric: new cloudwatch.Metric({
          namespace: evalNs,
          metricName,
          dimensionsMap: { Environment: environment },
          statistic: "Maximum",
          period: DAILY_CHECK_PERIOD,
        }),
        threshold,
        comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        evaluationPeriods: 1,
        alarmName: `${names.name("eval")}-${alarmName}`,
        alarmDescription: description,
        treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
      });
      alarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));
    };
    evalLimitAlarm("EvalAlarmScoreDrop", "ScoreDrop", EVAL_SCORE_DROP_LIMIT, "score-drop",
      `A use case's RAG evaluation score fell by ${EVAL_SCORE_DROP_LIMIT} or more since its last run ` +
      "of the same golden dataset. The email names the use case; see docs/runbooks/ragas-evaluation.md");
    evalLimitAlarm("EvalAlarmFailedQuestions", "FailedQuestionRatio", EVAL_FAILED_QUESTION_LIMIT, "failed-questions",
      `A use case left ${EVAL_FAILED_QUESTION_LIMIT * 100}% or more of its golden questions unanswered ` +
      "in its nightly evaluation. The email names the use case; see docs/runbooks/ragas-evaluation.md");

    // ── Budget blocked alarm ─────────────────────────────────────────────────
    const budgetBlocked = platformMetric("BudgetBlocked", cdk.Duration.hours(1));

    const budgetBlockedAlarm = new cloudwatch.Alarm(this, "BudgetBlockedHigh", {
      metric: budgetBlocked,
      threshold: 10,
      evaluationPeriods: 1,
      alarmName: names.name("budget-blocked-high"),
      alarmDescription: "Many requests being blocked by token budget - consider raising per-user or global daily limits",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    budgetBlockedAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // ── Budget table errors alarm ────────────────────────────────────────────
    const budgetTableErrorsAlarm = new cloudwatch.Alarm(this, "BudgetTableErrors", {
      metric: platformMetric("BudgetTableErrors", cdk.Duration.minutes(5)),
      threshold: 1,
      evaluationPeriods: 1,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      alarmName: names.name("budget-table-errors"),
      alarmDescription: "Token budgets can't be checked, so questions are refused unless the override is on, or use can't be recorded",
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });
    budgetTableErrorsAlarm.addAlarmAction(new cloudwatch_actions.SnsAction(alertTopic));

    // ── Dashboard row 3: cost + budget ──────────────────────────────────────
    dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: "Token Budget - Blocked Requests (hourly)",
        left: [budgetBlocked],
        leftAnnotations: [{ value: 10, label: "Alarm threshold", color: "#ff0000" }],
        width: 12, height: 6,
      }),
      new cloudwatch.GraphWidget({
        title: "Agent SFN Executions - Started vs Failed",
        left: [
          oo.agentExecutionSfn.metricStarted({ period: cdk.Duration.minutes(5) }),
        ],
        right: [
          oo.agentExecutionSfn.metricFailed({ period: cdk.Duration.minutes(5) }),
        ],
        width: 12, height: 6,
      }),
    );

    // ── Dashboard row 3b: guardrail interventions ────────────────────────────
    // Counted per caller from the logs, not with a metric dimension, which would
    // make a metric for every user. The log groups are named, not referenced, so
    // Observability doesn't lock their stack's exports
    dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: "Guardrail Interventions (15m)",
        left: [guardrailBlocks],
        leftAnnotations: [{ value: GUARDRAIL_INTERVENTION_LIMIT, label: "Alarm threshold", color: "#ff0000" }],
        width: 12, height: 6,
      }),
      new cloudwatch.LogQueryWidget({
        title: "Guardrail Interventions by Caller (top 20)",
        logGroupNames: ["runtime-router", "async-postprocessor"].map(fn => `/aws/lambda/${names.name(fn)}`),
        view: cloudwatch.LogQueryVisualizationType.TABLE,
        queryLines: [
          'filter message = "guardrail_intervened"',
          "stats count(*) as interventions, count_distinct(use_case_id) as use_cases, max(@timestamp) as latest by user_id",
          "sort interventions desc",
          "limit 20",
        ],
        width: 12, height: 6,
      }),
    );

    // ── Dashboard row 4: per-use-case quality ────────────────────────────────
    // JudgeScore is emitted with a UseCaseId dimension — use SEARCH to aggregate
    // all use cases into a single graph for quality trend monitoring. The schema
    // must list every dimension, service included, or SEARCH matches nothing.
    dashboard.addWidgets(
      new cloudwatch.TextWidget({
        markdown: "## Per-Use-Case Quality (JudgeScore avg - higher is better)",
        width: 24, height: 1,
      }),
    );
    dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: "Judge Score by Use Case (avg, 1h)",
        left: [
          new cloudwatch.MathExpression({
            expression: `SEARCH('{${ns},UseCaseId,service} MetricName="JudgeScore"', 'Average', 3600)`,
            label: "JudgeScore",
            period: cdk.Duration.hours(1),
          }),
        ],
        leftYAxis: { min: 1, max: 5 },
        leftAnnotations: [{ value: 3, label: "Default HITL threshold", color: "#ff9900" }],
        width: 12, height: 6,
      }),
      new cloudwatch.GraphWidget({
        title: "Document Ingestion by Use Case (chunks indexed, 1h)",
        left: [
          new cloudwatch.MathExpression({
            expression: `SEARCH('{${ns},UseCaseId,service} MetricName="ChunksIndexed"', 'Sum', 3600)`,
            label: "ChunksIndexed",
            period: cdk.Duration.hours(1),
          }),
        ],
        width: 12, height: 6,
      }),
    );

    // ── Dashboard row 4b: prompt routers (ADR-016) ───────────────────────────
    // Which of each router's two models answered; SEARCH must list every
    // dimension PromptRouterCalls has, service included
    if (hasPromptRouters(config)) {
      dashboard.addWidgets(
        new cloudwatch.GraphWidget({
          title: "Prompt Router Calls by Model (1h)",
          left: [
            new cloudwatch.MathExpression({
              expression: `SEARCH('{${ns},InvokedModel,PromptRouter,service} MetricName="PromptRouterCalls"', 'Sum', 3600)`,
              label: "PromptRouterCalls",
              period: cdk.Duration.hours(1),
            }),
          ],
          width: 24, height: 6,
        }),
      );
    }

    // ── Dashboard row 5: nightly evaluation ──────────────────────────────────
    // Coverage first: a use case without a golden dataset isn't evaluated, and
    // its missing scores look the same as good ones to the score alarms
    dashboard.addWidgets(
      new cloudwatch.TextWidget({
        markdown: "## Nightly Evaluation (RAGAS-style, 0-1 - higher is better)",
        width: 24, height: 1,
      }),
    );
    dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: "Use cases evaluated vs without a golden dataset (nightly)",
        left: [
          platformMetric("EvaluationRunsStarted", cdk.Duration.days(1)).with({ label: "Evaluated" }),
          platformMetric("UseCasesWithoutGoldenDataset", cdk.Duration.days(1)).with({ label: "No golden dataset" }),
        ],
        leftYAxis: { min: 0 },
        width: 12, height: 6,
      }),
      new cloudwatch.GraphWidget({
        title: "Faithfulness by Use Case (nightly)",
        left: [
          new cloudwatch.MathExpression({
            expression: `SEARCH('{${EVAL_METRICS_NAMESPACE},Environment,UseCaseId} MetricName="Faithfulness"', 'Minimum', 86400)`,
            label: "Faithfulness",
            period: cdk.Duration.days(1),
          }),
        ],
        leftYAxis: { min: 0, max: 1 },
        leftAnnotations: [{ value: thresholds.faithfulness, label: "Alarm threshold", color: "#ff0000" }],
        width: 12, height: 6,
      }),
    );
    dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: "Biggest score drop since the last run, by Use Case (nightly)",
        left: [
          new cloudwatch.MathExpression({
            expression: `SEARCH('{${EVAL_METRICS_NAMESPACE},Environment,UseCaseId} MetricName="ScoreDrop"', 'Maximum', 86400)`,
            label: "ScoreDrop",
            period: cdk.Duration.days(1),
          }),
        ],
        leftYAxis: { min: 0, max: 1 },
        leftAnnotations: [{ value: EVAL_SCORE_DROP_LIMIT, label: "Alarm threshold", color: "#ff0000" }],
        width: 12, height: 6,
      }),
      new cloudwatch.GraphWidget({
        title: "Share of golden questions failed, by Use Case (nightly)",
        left: [
          new cloudwatch.MathExpression({
            expression: `SEARCH('{${EVAL_METRICS_NAMESPACE},Environment,UseCaseId} MetricName="FailedQuestionRatio"', 'Maximum', 86400)`,
            label: "FailedQuestionRatio",
            period: cdk.Duration.days(1),
          }),
        ],
        leftYAxis: { min: 0, max: 1 },
        leftAnnotations: [{ value: EVAL_FAILED_QUESTION_LIMIT, label: "Alarm threshold", color: "#ff0000" }],
        width: 12, height: 6,
      }),
    );

    new cdk.CfnOutput(this, "DashboardUrl", {
      value: `https://${this.region}.console.aws.amazon.com/cloudwatch/home#dashboards:name=${names.name("platform-health")}`,
      exportName: names.name("platform-health-dashboard-url"),
      description: "The CloudWatch dashboard of the platform's health",
    });

    // Last, so it reaches every alarm above and any added later
    for (const construct of this.node.findAll()) {
      if (construct instanceof cloudwatch.Alarm) {
        const alarm = construct.node.defaultChild as cloudwatch.CfnAlarm;
        alarm.alarmDescription = `${(alarm.alarmDescription ?? "").replace(/\.?$/, ".")} ${ALARM_TRIAGE_POINTER}`;
      }
    }
  }
}
