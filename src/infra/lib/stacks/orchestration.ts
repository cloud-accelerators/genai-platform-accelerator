import * as cdk from "aws-cdk-lib";
import { partitionOf } from "../partition";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as apigateway from "aws-cdk-lib/aws-apigateway";
import * as appconfig from "aws-cdk-lib/aws-appconfig";
import * as logs from "aws-cdk-lib/aws-logs";
import * as iam from "aws-cdk-lib/aws-iam";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import * as sfnTasks from "aws-cdk-lib/aws-stepfunctions-tasks";
import * as elbv2 from "aws-cdk-lib/aws-elasticloadbalancingv2";
import * as elbv2Targets from "aws-cdk-lib/aws-elasticloadbalancingv2-targets";
import * as elbv2Actions from "aws-cdk-lib/aws-elasticloadbalancingv2-actions";
import * as acm from "aws-cdk-lib/aws-certificatemanager";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as wafv2 from "aws-cdk-lib/aws-wafv2";
import * as sns from "aws-cdk-lib/aws-sns";
import * as sqs from "aws-cdk-lib/aws-sqs";
import * as events from "aws-cdk-lib/aws-events";
import * as eventsTargets from "aws-cdk-lib/aws-events-targets";
import * as snsSubscriptions from "aws-cdk-lib/aws-sns-subscriptions";
import { DynamoEventSource, SqsDlq, SqsEventSource } from "aws-cdk-lib/aws-lambda-event-sources";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as ecrAssets from "aws-cdk-lib/aws-ecr-assets";
import * as apigwv2 from "aws-cdk-lib/aws-apigatewayv2";
import * as apigwv2Integrations from "aws-cdk-lib/aws-apigatewayv2-integrations";
import * as apigwv2Authorizers from "aws-cdk-lib/aws-apigatewayv2-authorizers";
import { Construct } from "constructs";
import { AcceleratorFunction } from "../constructs/accelerator-function";
import { AcceleratorConfig, accessSettings, appName, capacitySettings, logRetentionDays, managedAgentSettings, mcpHeaderSecrets, rerankSettings, strandsMaxTurns } from "../config";
import { POWERTOOLS_LAYER_ARN } from "../powertools-layer";
import { SERVICE_ASSET_EXCLUDE, serviceCode } from "../service-code";
import { sharedUtilsLayer } from "../shared-utils-layer";
import { bedrockModelResources, guardrailsAccessStatement } from "../bedrock-iam";
import { invokeAgentLambdasStatement, invokeLambdasStatement } from "../invoke-iam";
import { s3VectorsAccessStatements } from "../s3vectors-iam";
import { grantOpenSearchAccess } from "../opensearch-access";
import { FoundationOutputs } from "./foundation";
import { SecurityOutputs } from "./security";
import { KnowledgeOutputs } from "./knowledge";
import { AcceleratorApi } from "../constructs/accelerator-api";
import { jwtAuthorizerFunction } from "../jwt-authorizer";
import { resourceNames } from "../names";
import { lambdaNetwork } from "../lambda-network";
import { hasPromptRouters, promptRoutersEnv, promptRoutersReadStatement } from "../prompt-routers";
import { knowledgeBaseDataSourceReadStatement } from "../knowledge-base-data-source";
import { METRICS_NAMESPACE, METRICS_SERVICE } from "../metrics";
import { MEMORY_NAMESPACE_ROOT } from "../agentcore-memory";
import {
  AGENT_DISPATCHER_SIGNER, callerAssertionKeyAlias, nameSignerRole, PIPELINE_EXECUTOR_SIGNER,
} from "../caller-assertion";
import { acknowledge } from "../nag";
import { encryptServiceLogGroup } from "../log-groups";
import {
  keyUseStatement, queueEncryption, stateMachineEncryption, tableEncryption, warnStepFunctionsLogDelivery,
} from "../data-key";

/** Resources the Orchestration stack shares with the stacks deployed after it. */
export interface OrchestrationOutputs {
  runtimeRouterFn: lambda.Function;
  semanticCacheFn: lambda.Function;
  preValidationFn: lambda.Function;
  circuitBreakerFn: lambda.Function;
  hitlReviewApiFn: lambda.Function;
  useCaseRegistryFn: lambda.Function;
  appConfigAppId: string;
  appConfigEnvId: string;
  albDnsName?: string;
  /** The WebSocket API URL; not set where the deployment has no WebSocket API (private network modes, api-key auth). */
  wsApiUrl?: string;
  /** The async agent execution Step Functions state machine — used for failure alarms. */
  agentExecutionSfn: sfn.StateMachine;
  /** Shared environment variables — pass to StrandsUseCase constructs. */
  sharedEnv: Record<string, string>;
}

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  foundationOutputs: FoundationOutputs;
  securityOutputs: SecurityOutputs;
  knowledgeOutputs: KnowledgeOutputs;
}

/**
 * The incident-switches AppConfig profile as deployed: every switch off. Fixed, so the
 * stack deploys it once and never replaces what an operator sets there. A newer switch,
 * such as `allowUncheckedBudgets`, is left out: it's off until an operator adds it.
 */
export const INCIDENT_SWITCHES_CONTENT = { enableAI: true, modelOverrides: {} } as const;

/** Lambda service errors raised before a task's function runs, so always safe to retry. */
const LAMBDA_ERRORS_BEFORE_RUN = ["Lambda.ServiceException", "Lambda.AWSLambdaException"];
/** Lambda errors that can come after the function has started running. */
const LAMBDA_ERRORS_MAYBE_AFTER_RUN = ["Lambda.ClientExecutionTimeoutException", "Lambda.SdkClientException"];

/**
 * Retries for a Step Functions Lambda task, in place of CDK's default, with full
 * jitter so tasks that failed together don't retry together:
 * - throttles: a random wait of up to 1, 2, 4, 8 and 16 s. A throttled task never
 *   started, so this is always safe.
 * - Lambda service errors: a random wait of up to 2, 4, 8, 16, 32 and 64 s, the
 *   same timings as CDK's default. Errors that can follow a started run are only
 *   retried when `safeToRepeat`, so an agent run is never started twice.
 * The task must set `retryOnServiceExceptions: false`.
 */
function retryLambdaTask<T extends sfn.TaskStateBase>(task: T, { safeToRepeat }: { safeToRepeat: boolean }): T {
  task.addRetry({
    errors: ["Lambda.TooManyRequestsException"],
    interval: cdk.Duration.seconds(1),
    backoffRate: 2,
    maxAttempts: 5,
    jitterStrategy: sfn.JitterType.FULL,
  });
  task.addRetry({
    errors: safeToRepeat ? [...LAMBDA_ERRORS_BEFORE_RUN, ...LAMBDA_ERRORS_MAYBE_AFTER_RUN] : LAMBDA_ERRORS_BEFORE_RUN,
    interval: cdk.Duration.seconds(2),
    backoffRate: 2,
    maxAttempts: 6,
    jitterStrategy: sfn.JitterType.FULL,
  });
  return task;
}

const LAMBDA_DEFAULTS = {
  runtime: lambda.Runtime.PYTHON_3_12,
  timeout: cdk.Duration.seconds(30),
  memorySize: 512,
  architecture: lambda.Architecture.ARM_64,
};

/** Request path: the REST API and its routes, the runtime router, the four runtimes, the registry and ingestion. */
export class AcceleratorOrchestrationStack extends cdk.Stack {
  public readonly outputs: OrchestrationOutputs;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));

    const { foundationOutputs: fo, securityOutputs: so, knowledgeOutputs: ko, config } = props;
    const names = resourceNames(config);

    const powertoolsLayer = lambda.LayerVersion.fromLayerVersionArn(
      this, "PowertoolsLayer", POWERTOOLS_LAYER_ARN(this)
    );

    // With serviceNetwork "vpc" (default) the Lambdas run in the Landing Zone
    // VPC's private subnets, reaching AWS services through Foundation's VPC
    // endpoints and the NAT; with "public" they run outside any VPC (ADR-021).
    const vpcLambdaDefaults = {
      ...LAMBDA_DEFAULTS,
      ...lambdaNetwork(fo.vpc, fo.lambdaSg),
    };

    // ── REST API ─────────────────────────────────────────────────────────────
    // Created here (not in Security) because its routes integrate with this stack's
    // Lambdas — see AcceleratorApi for why. Routes are added further down.
    const acceleratorApi = new AcceleratorApi(this, "Api", {
      config,
      userPool:                so.userPool,
      wafAclArn:               so.wafAclArn,
      executeApiVpcEndpointId: fo.executeApiVpcEndpointId,
      dataKey:                 fo.dataKey,
    });
    const api = acceleratorApi.api;

    // ── DynamoDB: Async Results (async agent execution polling) ──────────────
    // Stores in-progress and completed results for strands and pipeline
    // executions that bypass the 29-second API GW integration timeout.
    const asyncResultsTable = new dynamodb.Table(this, "AsyncResultsTable", {
      tableName: names.name("async-results"),
      partitionKey: { name: "requestId", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      timeToLiveAttribute: "ttl",
      ...tableEncryption(fo.dataKey),
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    acknowledge(asyncResultsTable, {
      "AwsSolutions-DDB3": "Agent results, kept for 24 hours until the client collects them; a lost one can be asked again",
    });

    // ── Shared env vars ──────────────────────────────────────────────────────
    const access = accessSettings(config);
    const sharedEnv: Record<string, string> = {
      POWERTOOLS_SERVICE_NAME:            METRICS_SERVICE,
      POWERTOOLS_LOG_LEVEL:               "INFO",
      LOG_LEVEL:                          "INFO",
      POWERTOOLS_LOGGER_LOG_EVENT:        "false",
      POWERTOOLS_TRACER_CAPTURE_RESPONSE: "false",
      POWERTOOLS_METRICS_NAMESPACE:       METRICS_NAMESPACE,
      // Start of every resource name; the Lambdas name anything they create with it
      RESOURCE_PREFIX:                    names.prefix,
      INBOUND_RAG_FN:                     names.name("inbound-rag"),

      BEDROCK_MODEL_ID:           config.bedrockModelId,
      FALLBACK_MODEL_ID:          config.fallbackModelId,
      JUDGE_MODEL_ID:             config.judgeModelId,
      JUDGE_FALLBACK_MODEL_ID:    config.judgeFallbackModelId,
      EMBEDDING_MODEL_ID:         config.embeddingModelId,
      MODEL_FAILOVER_THRESHOLD:   String(config.modelFailoverThreshold ?? 5),
      // Used when the AppConfig flags can't be read; [] allows any model
      ALLOWED_MODEL_IDS:          JSON.stringify(config.allowedModelIds ?? []),
      KNOWLEDGE_BUCKET:           fo.knowledgeBucket.bucketName,
      FEEDBACK_BUCKET:            fo.feedbackBucket.bucketName,
      OPENSEARCH_ENDPOINT:        fo.openSearchCollectionEndpoint ?? "",
      CACHE_TABLE:                fo.cacheTable.tableName,
      METRICS_TABLE:              fo.metricsTable.tableName,
      HITL_TABLE:                 fo.hitlTable.tableName,
      USE_CASE_REGISTRY_TABLE:    fo.useCaseRegistryTable.tableName,
      SIMILARITY_THRESHOLD:       String(config.similarityThreshold),
      JUDGE_CONFIDENCE_THRESHOLD: String(config.judgeConfidenceThreshold),
      RAG_TOP_K:                  String(config.ragTopK),
      // Whether the deployment reranks, for the use case defaults; inbound-rag calls the model
      RERANK_MODEL_ID:            rerankSettings(config)?.modelId ?? "",
      // The rerank models use cases may choose, for the registry's check and the console
      ALLOWED_RERANK_MODEL_IDS:   JSON.stringify(rerankSettings(config)?.allowedModelIds ?? []),
      MAX_TOKENS:                 String(config.maxTokens),
      GUARDRAIL_ID:               so.bedrockGuardrailId,
      CONVERSATION_TABLE:         fo.conversationTable.tableName,
      COST_BUDGET_TABLE:          fo.costBudgetTable.tableName,
      INGESTION_TABLE:            fo.ingestionTable.tableName,
      GLOBAL_DAILY_TOKEN_BUDGET:  String(config.globalDailyTokenBudget),
      PER_USER_DAILY_TOKEN_BUDGET: String(config.perUserDailyTokenBudget),
      MAX_CONVERSATION_TURNS:     String(config.maxConversationTurns),
      CHUNK_SIZE:                 String(config.chunkSize),
      CHUNK_OVERLAP:              String(config.chunkOverlap),
      DEFAULT_CHUNK_STRATEGY:     config.defaultChunkStrategy,
      ENVIRONMENT:                props.tags.Environment ?? "dev",
      VECTOR_STORE_BACKEND:       config.vectorStoreBackend ?? "s3vectors",
      // Roles and the platform gate (ADR-023): every API handler checks them
      ADMIN_GROUPS:               JSON.stringify(access.adminGroups),
      REVIEWER_GROUPS:            JSON.stringify(access.reviewerGroups),
      USER_GROUPS:                JSON.stringify(access.userGroups),
      PRINCIPAL_GROUPS:           JSON.stringify(access.principalGroups),
      ENABLE_PRE_VALIDATION:      String(config.enablePreValidation ?? true),
      BEDROCK_KB_ID:              fo.bedrockKnowledgeBaseId ?? "",
      // Read at runtime: the data source's ID changes when its parser does
      BEDROCK_KB_DATA_SOURCE_PARAMETER: fo.bedrockKnowledgeBaseDataSourceParameter ?? "",
      JUDGE_GROUNDING_SOURCE:     config.judgeGroundingSource ?? "retrieved-chunks",
      JUDGE_KB_ID:                config.judgeKnowledgeBaseId ?? "",
      S3_VECTOR_BUCKET_NAME:      fo.s3VectorBucketName,
      ASYNC_RESULTS_TABLE:        asyncResultsTable.tableName,
      WS_CONNECTIONS_TABLE:       fo.wsConnectionsTable.tableName,
      ENABLE_PII_SCRUBBING:       String(config.enablePiiScrubbing ?? false),
      // The prompt routers use cases may name, read at runtime (ADR-016)
      ...promptRoutersEnv(config, names),
    };

    // ── AppConfig — Circuit Breakers ─────────────────────────────────────────
    const appConfigApp = new appconfig.CfnApplication(this, "AppConfigApp", {
      name: appName(config),
      description: "GenAI Platform Accelerator runtime configuration and circuit breakers",
    });

    const appConfigEnv = new appconfig.CfnEnvironment(this, "AppConfigEnv", {
      applicationId: appConfigApp.ref,
      name: props.tags.Environment ?? "dev",
      // AppConfig deletion protection (on by default, 60 minutes) refuses to delete
      // an environment or profile read in the last hour, so a teardown or replacement
      // soon after use fails. The stack's own deletes bypass it; deletes made in the
      // console or API are still protected.
      deletionProtectionCheck: "BYPASS",
    });

    const circuitBreakerProfile = new appconfig.CfnConfigurationProfile(this, "CircuitBreakerProfile", {
      applicationId: appConfigApp.ref,
      name: "circuit-breakers",
      locationUri: "hosted",
      type: "AWS.Freeform",
      // See the environment above
      deletionProtectionCheck: "BYPASS",
    });

    const circuitBreakerConfig = new appconfig.CfnHostedConfigurationVersion(this, "CircuitBreakerConfig", {
      applicationId: appConfigApp.ref,
      configurationProfileId: circuitBreakerProfile.ref,
      contentType: "application/json",
      content: JSON.stringify({
        enableSemanticCache:  config.enableSemanticCache,
        enableLlmJudge:       config.enableLlmJudge,
        enableHitlEscalation: config.enableHitlEscalation,
        enablePreValidation:  config.enablePreValidation ?? true,
        // The deployment's default models; a use case with its own uses those
        activeModel:          config.bedrockModelId,
        fallbackModel:        config.fallbackModelId,
        judgeModel:           config.judgeModelId,
        judgeFallbackModel:   config.judgeFallbackModelId,
        // The models use cases may choose; left out when any model is allowed
        allowedModelIds:      config.allowedModelIds,
        // The router checks these, so they can be raised here without a deploy
        globalDailyTokenBudget:  config.globalDailyTokenBudget,
        perUserDailyTokenBudget: config.perUserDailyTokenBudget,
      }),
    });

    // A configuration version is only served once it's deployed to the environment;
    // without a deployment the circuit breaker gets "Deployment not found" and falls
    // back to its built-in defaults. All at once with no bake time, so a stack deploy
    // doesn't wait on it. A change to the flags creates a new version and deployment.
    const allAtOnce = new appconfig.CfnDeploymentStrategy(this, "AppConfigAllAtOnce", {
      name: names.name("all-at-once"),
      deploymentDurationInMinutes: 0,
      finalBakeTimeInMinutes: 0,
      growthFactor: 100,
      replicateTo: "NONE",
    });

    const circuitBreakerDeployment = new appconfig.CfnDeployment(this, "CircuitBreakerDeployment", {
      applicationId: appConfigApp.ref,
      environmentId: appConfigEnv.ref,
      configurationProfileId: circuitBreakerProfile.ref,
      configurationVersion: circuitBreakerConfig.ref,
      deploymentStrategyId: allAtOnce.ref,
      description: "Circuit-breaker flags from the stack config",
    });

    // The switches an operator sets during an incident: the kill switch and model
    // overrides. Kept apart from the flags above, which a deploy that changes any of
    // them deploys again in full. This content never changes, so the stack deploys
    // it once and never again, and a switch set here by hand survives every deploy.
    // Never put a config value in it: a change would redeploy it and undo the switches.
    const incidentSwitchesProfile = new appconfig.CfnConfigurationProfile(this, "IncidentSwitchesProfile", {
      applicationId: appConfigApp.ref,
      name: "incident-switches",
      locationUri: "hosted",
      type: "AWS.Freeform",
      // See the environment above
      deletionProtectionCheck: "BYPASS",
    });

    const incidentSwitchesConfig = new appconfig.CfnHostedConfigurationVersion(this, "IncidentSwitchesConfig", {
      applicationId: appConfigApp.ref,
      configurationProfileId: incidentSwitchesProfile.ref,
      contentType: "application/json",
      content: JSON.stringify(INCIDENT_SWITCHES_CONTENT),
    });

    const incidentSwitchesDeployment = new appconfig.CfnDeployment(this, "IncidentSwitchesDeployment", {
      applicationId: appConfigApp.ref,
      environmentId: appConfigEnv.ref,
      configurationProfileId: incidentSwitchesProfile.ref,
      configurationVersion: incidentSwitchesConfig.ref,
      deploymentStrategyId: allAtOnce.ref,
      description: "Incident switches, all off",
    });
    // AppConfig runs one deployment at a time in an environment
    incidentSwitchesDeployment.addResourceDependency(circuitBreakerDeployment);

    // ── Lambda: Circuit Breaker ──────────────────────────────────────────────
    const circuitBreakerFn = new AcceleratorFunction(this, "CircuitBreakerFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("circuit-breaker"),
      timeout: cdk.Duration.seconds(5),
      code: serviceCode("../services/circuit-breaker"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        APPCONFIG_APP_ID:     appConfigApp.ref,
        APPCONFIG_ENV_ID:     appConfigEnv.ref,
        APPCONFIG_PROFILE_ID: circuitBreakerProfile.ref,
        APPCONFIG_INCIDENT_PROFILE_ID: incidentSwitchesProfile.ref,
      },
      description: "Reads AppConfig flags - default models, feature toggles, kill switch",
    });
    fo.metricsTable.grantReadWriteData(circuitBreakerFn);
    circuitBreakerFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AppConfigAccess",
      actions: [
        "appconfig:GetConfiguration",
        "appconfig:GetLatestConfiguration",
        "appconfig:StartConfigurationSession",
      ],
      // This deployment's AppConfig application and everything in it
      resources: [
        `arn:${partitionOf(this)}:appconfig:${this.region}:${this.account}:application/${appConfigApp.ref}`,
        `arn:${partitionOf(this)}:appconfig:${this.region}:${this.account}:application/${appConfigApp.ref}/*`,
      ],
    }));

    // ── Lambda: Pre-Validation ───────────────────────────────────────────────
    const highRiskPiiCheck = config.enableHighRiskPiiCheck ?? true;
    const preValidationFn = new AcceleratorFunction(this, "PreValidationFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("pre-validation"),
      code: serviceCode("../services/pre-validation"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: { ...sharedEnv, ENABLE_HIGH_RISK_PII_CHECK: String(highRiskPiiCheck) },
      description: "Comprehend language and PII checks before any LLM spend",
    });
    fo.metricsTable.grantReadWriteData(preValidationFn);
    // Only the calls it makes. Its image check needs an image moderation call
    // too, granted once requests can carry an image (none can yet)
    preValidationFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "PreValidation",
      actions: [
        "comprehend:DetectDominantLanguage",
        ...(highRiskPiiCheck ? ["comprehend:DetectPiiEntities"] : []),
      ],
      resources: ["*"],
    }));

    // ── Lambda: Semantic Cache ───────────────────────────────────────────────
    const semanticCacheFn = new AcceleratorFunction(this, "SemanticCacheFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("semantic-cache"),
      code: serviceCode("../services/semantic-cache"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: { ...sharedEnv, CACHE_TTL_SECONDS: String(config.semanticCacheTtlSeconds ?? 86400) },
      description: "Namespace-aware embedding cache - scoped per use case",
    });
    fo.cacheTable.grantReadWriteData(semanticCacheFn);
    fo.metricsTable.grantReadWriteData(semanticCacheFn);
    semanticCacheFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockEmbed",
      actions: ["bedrock:InvokeModel"],
      resources: bedrockModelResources(this, config),
    }));

    // ── Lambda: Use-Case Registry ────────────────────────────────────────────
    const useCaseRegistryFn = new AcceleratorFunction(this, "UseCaseRegistryFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("use-case-registry"),
      code: serviceCode("../services/use-case-registry"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        // Read for the deployment's current defaults, which administrators see
        CIRCUIT_BREAKER_FN: circuitBreakerFn.functionName,
      },
      description: "CRUD API for registered use cases and their runtime config",
    });
    fo.useCaseRegistryTable.grantReadWriteData(useCaseRegistryFn);
    fo.metricsTable.grantReadWriteData(useCaseRegistryFn);
    circuitBreakerFn.grantInvoke(useCaseRegistryFn);
    // Read-only lists, so administrators choose guardrails, models, prompts and
    // agent Lambdas by name. These calls can't be scoped to a resource.
    useCaseRegistryFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "ListChoices",
      actions: [
        "bedrock:ListGuardrails",
        "bedrock:ListInferenceProfiles",
        "bedrock:ListFoundationModels",
        "bedrock:ListPrompts",
        "tag:GetResources",
      ],
      resources: ["*"],
    }));

    // ── Lambda: Runtime — Simple RAG ─────────────────────────────────────────
    const runtimeSimpleRagFn = new AcceleratorFunction(this, "RuntimeSimpleRagFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("runtime-simple-rag"),
      timeout: cdk.Duration.seconds(60),
      memorySize: 1024,
      code: serviceCode("../services/runtimes/simple-rag"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: sharedEnv,
      description: "Simple RAG runtime - retrieve, ground, generate",
    });
    fo.metricsTable.grantReadWriteData(runtimeSimpleRagFn);
    fo.conversationTable.grantReadWriteData(runtimeSimpleRagFn);
    fo.costBudgetTable.grantReadWriteData(runtimeSimpleRagFn);
    fo.useCaseRegistryTable.grantReadData(runtimeSimpleRagFn);
    runtimeSimpleRagFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockInvoke",
      actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:GetPrompt"],
      resources: [
        ...bedrockModelResources(this, config),
        `arn:${partitionOf(this)}:bedrock:${this.region}:${this.account}:prompt/*`,
      ],
    }));
    runtimeSimpleRagFn.addToRolePolicy(guardrailsAccessStatement(this));
    runtimeSimpleRagFn.addToRolePolicy(invokeLambdasStatement(this, names, ["inbound-rag"]));

    // ── Lambda: Runtime — Strands (Lambda fallback) ───────────────────────────
    // Used when no AgentCore Runtime image has been pushed yet, or for use cases
    // that set strandsAgentFunctionName to a specific Lambda ARN.
    const runtimeStrandsFn = new AcceleratorFunction(this, "RuntimeStrandsFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("runtime-strands"),
      timeout: cdk.Duration.minutes(10),
      memorySize: 1024,
      // handler.py only needs the runtime, Powertools and the shared utils layer.
      // requirements.txt (Strands, MCP, FastAPI) is for the AgentCore container
      // and would take this function past Lambda's 250 MB unzipped limit.
      code: serviceCode("../services/runtimes/strands", {
        exclude: ["Dockerfile", "requirements.txt", "src/agentcore_handler.py"],
      }),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: sharedEnv,
      description: "Strands Lambda adapter - fallback when AgentCore Runtime image not yet deployed",
    });
    fo.metricsTable.grantReadWriteData(runtimeStrandsFn);
    asyncResultsTable.grantReadWriteData(runtimeStrandsFn);
    runtimeStrandsFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockInvoke",
      actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      resources: bedrockModelResources(this, config),
    }));
    runtimeStrandsFn.addToRolePolicy(guardrailsAccessStatement(this));
    runtimeStrandsFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AgentCoreMemory",
      actions: [
        "bedrock-agentcore:CreateEvent",
        "bedrock-agentcore:RetrieveMemoryRecords",
        "bedrock-agentcore:ListMemoryRecords",
        "bedrock-agentcore:GetMemoryRecord",
      ],
      resources: [fo.agentcoreMemoryArn],
    }));
    if (fo.agentcoreMemoryKey) runtimeStrandsFn.addToRolePolicy(keyUseStatement(this, fo.agentcoreMemoryKey, "bedrock-agentcore"));
    runtimeStrandsFn.addToRolePolicy(invokeAgentLambdasStatement(this, names));

    // ── AgentCore Execution Role ─────────────────────────────────────────────
    // Dedicated role assumed by the AgentCore Runtime container (not a Lambda role).
    const agentcoreExecutionRole = new iam.Role(this, "AgentCoreExecutionRole", {
      roleName: names.name("agentcore-execution"),
      assumedBy: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
    });
    acknowledge(agentcoreExecutionRole, {
      "AwsSolutions-IAM5": "The Strands container's grants: Bedrock models in every Region an inference profile " +
        "routes to, and this account's prompt routers, guardrails and prompts; its own log groups and workload " +
        "identities; the configured Gateway's targets; and ECR sign-in, X-Ray and CloudWatch metrics (limited to " +
        "a namespace), which AWS grants only on *",
    });
    agentcoreExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: "BedrockInvoke",
      actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      resources: bedrockModelResources(this, config),
    }));
    agentcoreExecutionRole.addToPolicy(guardrailsAccessStatement(this));
    // A use case's instructions can come from Bedrock Prompt Management (promptId)
    agentcoreExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: "BedrockPrompts",
      actions: ["bedrock:GetPrompt"],
      resources: [`arn:${partitionOf(this)}:bedrock:${this.region}:${this.account}:prompt/*`],
    }));
    agentcoreExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: "AgentCoreMemory",
      actions: [
        "bedrock-agentcore:CreateEvent",
        "bedrock-agentcore:RetrieveMemoryRecords",
        "bedrock-agentcore:ListMemoryRecords",
        "bedrock-agentcore:GetMemoryRecord",
      ],
      resources: [fo.agentcoreMemoryArn],
    }));
    if (fo.agentcoreMemoryKey) agentcoreExecutionRole.addToPolicy(keyUseStatement(this, fo.agentcoreMemoryKey, "bedrock-agentcore"));
    // The agent counts its model's failures there, for the circuit check
    fo.costBudgetTable.grantWriteData(agentcoreExecutionRole);
    // Document search is the only Lambda the container calls: its other tools
    // are behind the Gateway or an MCP server
    agentcoreExecutionRole.addToPolicy(invokeLambdasStatement(this, names, ["inbound-rag"]));

    // ── AgentCore Gateway (agentcoreGatewayId) ───────────────────────────────
    // Every deployment uses a Gateway made outside this stack: your own, or in
    // dev and test the ExampleTools stack's (src/infra/lib/stacks/example-tools.ts)
    const gatewayId = config.agentcoreGatewayId ?? "";
    const gatewayArn = gatewayId
      ? `arn:${partitionOf(this)}:bedrock-agentcore:${this.region}:${this.account}:gateway/${gatewayId}`
      : "";
    // Agents call the Gateway signed in with their own role (IAM inbound authorization)
    const grantGatewayInvoke = (role: iam.IRole) => {
      if (gatewayId) {
        role.addToPrincipalPolicy(new iam.PolicyStatement({
          sid: "AgentCoreGatewayInvoke",
          effect: iam.Effect.ALLOW,
          actions: [
            "bedrock-agentcore:InvokeGateway",
            "bedrock-agentcore:InvokeGatewayTool",
          ],
          resources: [gatewayArn, `${gatewayArn}/*`],
        }));
      }
    };

    // The registry offers the Gateway's targets and the MCP servers as allowedTools
    // choices, and refuses names that aren't among them
    useCaseRegistryFn.addEnvironment("AGENTCORE_GATEWAY_ID", gatewayId);
    useCaseRegistryFn.addEnvironment("MCP_SERVER_NAMES",
      JSON.stringify((config.mcpServers ?? []).map((s) => s.name)));
    if (gatewayId) {
      useCaseRegistryFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "ListGatewayTargets",
        actions: ["bedrock-agentcore:ListGatewayTargets"],
        resources: [`arn:${partitionOf(this)}:bedrock-agentcore:${this.region}:${this.account}:gateway/${gatewayId}`],
      }));
      // To show each target's tools in the admin console, from the Gateway's own tool list
      useCaseRegistryFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "ListGatewayTools",
        actions: ["bedrock-agentcore:InvokeGateway"],
        resources: [gatewayArn],
      }));
    }

    // ── AgentCore Runtime: Strands agent (preferred path) ────────────────────
    // Strands use cases without their own agent Lambda (strandsAgentFunctionName)
    // run here. cdk deploy builds the container from src/services/runtimes/strands
    // and pushes it to the CDK bootstrap repository, tagged by a hash of its
    // contents, so a code change rolls out a new image. AgentCore runs ARM64.
    const strandsAgentcoreRuntime = new agentcore.Runtime(this, "StrandsAgentCoreRuntime", {
      runtimeName: names.underscored("strands_agent"),
      agentRuntimeArtifact: agentcore.AgentRuntimeArtifact.fromAsset("../services/runtimes/strands", {
        platform: ecrAssets.Platform.LINUX_ARM64,
        exclude: SERVICE_ASSET_EXCLUDE,
      }),
      executionRole: agentcoreExecutionRole,
      // Only what the container reads: AgentCore allows 50 environment variables,
      // fewer than sharedEnv will hold as it grows
      environmentVariables: {
        BEDROCK_MODEL_ID: sharedEnv.BEDROCK_MODEL_ID,
        // Checks tool results, for use cases with enableContentCheck
        CONTENT_GUARDRAIL_ID: so.contentGuardrail.id,
        // Model failures are counted here, so the circuit can switch an agent's model
        COST_BUDGET_TABLE: sharedEnv.COST_BUDGET_TABLE,
        INBOUND_RAG_FN:   sharedEnv.INBOUND_RAG_FN,
        LOG_LEVEL:        sharedEnv.LOG_LEVEL,
        STRANDS_MAX_TURNS: String(strandsMaxTurns(config)),
        // The service dimension on its metrics, which the alarms select on
        POWERTOOLS_SERVICE_NAME: METRICS_SERVICE,
        // Tool sources, used together: an AgentCore Gateway, signed in with this
        // runtime's role, and MCP servers connected directly
        AGENTCORE_GATEWAY_ID: gatewayId,
        // JSON-encoded list of MCP server configs; empty array disables direct MCP.
        MCP_SERVERS: JSON.stringify(config.mcpServers ?? []),
      },
      // AWS's default, set here so a change to it can't change costs or cold starts.
      // An idle session keeps its container, and the image it started with, until then
      lifecycleConfiguration: { idleRuntimeSessionTimeout: cdk.Duration.minutes(15) },
      // Off by default: the trace delivery fails unless the account has
      // CloudWatch Transaction Search enabled (see docs/configuration.md)
      tracingEnabled: config.agentcoreTracingEnabled ?? false,
      // Same subnets as the Lambdas with serviceNetwork "vpc", unless
      // agentcoreInVpc is false, but its own security group (see Foundation)
      networkConfiguration: fo.vpc && fo.agentcoreSg && (config.agentcoreInVpc ?? true)
        ? agentcore.RuntimeNetworkConfiguration.usingVpc(this, {
          vpc: fo.vpc,
          vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
          securityGroups: [fo.agentcoreSg],
        })
        : agentcore.RuntimeNetworkConfiguration.usingPublicNetwork(),
      description: "Strands agent on AgentCore Runtime - multi-step reasoning, tool-heavy workflows",
    });

    // AgentCore creates its runtimes' log groups, and keeps their logs forever.
    // This sets how long they're kept, on a log group that already exists too,
    // and encrypts it with the deployment's key, when it has one
    const agentcoreLogRetention = (id: string, runtimeId: string) => {
      const logGroupName = `/aws/bedrock-agentcore/runtimes/${runtimeId}-DEFAULT`;
      const retention = new logs.LogRetention(this, id, { logGroupName, retention: logRetentionDays(config) });
      encryptServiceLogGroup(this, `${id}Key`, logGroupName, fo.dataKey, retention);
    };
    agentcoreLogRetention("StrandsRuntimeLogRetention", strandsAgentcoreRuntime.agentRuntimeId);

    // So the Runtime container can call the tools registered in the Gateway
    grantGatewayInvoke(agentcoreExecutionRole);

    // So the container can read the secrets MCP server headers name ({ "secret": … }).
    // A name matches the random suffix Secrets Manager adds to every secret's ARN
    const headerSecrets = mcpHeaderSecrets(config);
    if (headerSecrets.length > 0) {
      agentcoreExecutionRole.addToPrincipalPolicy(new iam.PolicyStatement({
        sid: "McpServerHeaderSecrets",
        effect: iam.Effect.ALLOW,
        actions: ["secretsmanager:GetSecretValue"],
        resources: headerSecrets.map((secret) => secret.startsWith("arn:")
          ? `${secret}*`
          : `arn:${partitionOf(this)}:secretsmanager:${this.region}:${this.account}:secret:${secret}-??????`),
      }));
    }

    // ── AgentCore Harness: the managed-agent runtime (ADR-024) ───────────────
    // One harness for the whole deployment. agent-dispatcher sets the use case's
    // model, instructions and tools on every call, so the values here are only
    // placeholders, and no tool is allowed unless a call names it. It applies the
    // guardrail itself, so the harness needs no access to one.
    const managedAgent = managedAgentSettings(config);
    let managedAgentHarness: agentcore.CfnHarness | undefined;
    if (managedAgent.enabled) {
      const harnessRole = new iam.Role(this, "ManagedAgentHarnessRole", {
        roleName: names.name("managed-agent-harness"),
        assumedBy: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
      });
      acknowledge(harnessRole, {
        "AwsSolutions-IAM5": "The managed agent harness's grants: Bedrock models in every Region an inference " +
          "profile routes to and this account's prompt routers, the configured Gateway's targets, its own log " +
          "groups, AgentCore's harness images in AWS's ECR repositories, and ECR sign-in and CloudWatch metrics " +
          "(limited to a namespace), which AWS grants only on *",
      });
      harnessRole.addToPolicy(new iam.PolicyStatement({
        sid: "BedrockInvoke",
        actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
        resources: bedrockModelResources(this, config),
      }));
      // Its hidden AgentCore Runtime's logs, traces and metrics
      harnessRole.addToPolicy(new iam.PolicyStatement({
        sid: "RuntimeLogs",
        actions: ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
        resources: [`arn:${partitionOf(this)}:logs:${this.region}:${this.account}:log-group:/aws/bedrock-agentcore/runtimes/*`],
      }));
      harnessRole.addToPolicy(new iam.PolicyStatement({
        sid: "RuntimeTraces",
        actions: ["xray:PutTraceSegments", "xray:PutTelemetryRecords"],
        resources: ["*"],
      }));
      harnessRole.addToPolicy(new iam.PolicyStatement({
        sid: "RuntimeMetrics",
        actions: ["cloudwatch:PutMetricData"],
        resources: ["*"],
        conditions: { StringEquals: { "cloudwatch:namespace": "bedrock-agentcore" } },
      }));
      // A use case's gateway:<target> tools, which the harness calls itself
      grantGatewayInvoke(harnessRole);
      const inVpc = fo.vpc && fo.agentcoreSg && (config.agentcoreInVpc ?? true);
      if (inVpc) {
        // In the VPC the harness pulls its AWS managed image from a private ECR
        // repository in the Region, owned by an AWS service account, with this
        // role (on the public network it uses ECR Public and needs none of this)
        harnessRole.addToPolicy(new iam.PolicyStatement({
          sid: "ManagedImagePull",
          actions: ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
          resources: [`arn:${partitionOf(this)}:ecr:${this.region}:*:repository/harness-*`],
        }));
        harnessRole.addToPolicy(new iam.PolicyStatement({
          sid: "EcrToken",
          actions: ["ecr:GetAuthorizationToken"],
          resources: ["*"],
        }));
      }
      managedAgentHarness = new agentcore.CfnHarness(this, "ManagedAgentHarness", {
        harnessName: names.underscored("managed_agent"),
        executionRoleArn: harnessRole.roleArn,
        model: { bedrockModelConfig: { modelId: config.bedrockModelId } },
        systemPrompt: [{ text: "You are an assistant. Follow the instructions given with each request." }],
        allowedTools: [],
        maxIterations: managedAgent.maxIterations,
        timeoutSeconds: managedAgent.timeoutSeconds,
        // The platform keeps conversations and long-term memory itself (ADR-024)
        memory: { disabled: {} },
        // Its OpenTelemetry logs held every message, with answers the guardrail
        // then blocked. These keep the telemetry and leave message text out: the
        // first for the Bedrock instrumentation, the second (an empty list of
        // attributes not to redact) for Strands' own
        // The third turns off its OpenTelemetry metrics, and keeps its traces and
        // logs. Their dimensions held a request's IDs (event_loop_cycle_id,
        // tool_use_id, a session's host name), so every request created custom
        // metrics in the bedrock-agentcore namespace that no one could chart.
        // AgentCore's own metrics for the harness don't come from it
        environmentVariables: {
          OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT: "false",
          OTEL_SEMCONV_STABILITY_OPT_IN: "gen_ai_unredacted_attributes=",
          OTEL_METRICS_EXPORTER: "none",
        },
        environment: { agentCoreRuntimeEnvironment: {
          // Sessions end with each request; this only catches one left open
          lifecycleConfiguration: { idleRuntimeSessionTimeout: 60 },
          // The Strands runtime's network, and its security group
          networkConfiguration: inVpc
            ? { networkMode: "VPC", networkModeConfig: {
              subnets: fo.vpc!.selectSubnets({ subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS }).subnetIds,
              securityGroups: [fo.agentcoreSg!.securityGroupId],
            } }
            : { networkMode: "PUBLIC" },
        } },
      });
      managedAgentHarness.node.addDependency(harnessRole);
      agentcoreLogRetention("ManagedAgentHarnessLogRetention",
        managedAgentHarness.attrEnvironmentAgentCoreRuntimeEnvironmentAgentRuntimeId);
    }
    useCaseRegistryFn.addEnvironment("MANAGED_AGENT_RUNTIME", String(managedAgent.enabled));

    const capacity = capacitySettings(config);

    // ── Lambda: Runtime Router (replaces old orchestrator) ───────────────────
    const runtimeRouterFn = new AcceleratorFunction(this, "RuntimeRouterFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("runtime-router"),
      timeout: cdk.Duration.seconds(60),
      memorySize: 1024,
      // Kept for the router, but also the most it can use
      reservedConcurrentExecutions: capacity.routerReservedConcurrency,
      // Its own boto3: the Lambda runtime's is too old for CreateEvent's
      // extractionConfig, which says which use case a memory is for
      code: serviceCode("../services/runtime-router", {
        bundling: {
          image: lambda.Runtime.PYTHON_3_12.bundlingImage,
          command: ["bash", "-c",
            "pip install -r requirements.txt -t /asset-output --quiet && cp -au . /asset-output",
          ],
        },
      }),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        CIRCUIT_BREAKER_FN:        circuitBreakerFn.functionName,
        PRE_VALIDATION_FN:         preValidationFn.functionName,
        SEMANTIC_CACHE_FN:         semanticCacheFn.functionName,
        RUNTIME_SIMPLE_RAG_FN:        runtimeSimpleRagFn.functionName,
        RUNTIME_STRANDS_FN:           runtimeStrandsFn.functionName,
        RUNTIME_STRANDS_RUNTIME_ARN:  strandsAgentcoreRuntime.agentRuntimeArn,
        AGENTCORE_MEMORY_ID:          fo.agentcoreMemoryId,
        AGENTCORE_MEMORY_NAMESPACE_ROOT: MEMORY_NAMESPACE_ROOT,
        LLM_JUDGE_FN:                 names.name("llm-judge"),
        QUALITY_EXCEPTION_FN:         names.name("quality-exception"),
      },
      description: "Runtime router - resolves use case and dispatches to correct runtime",
    });
    fo.metricsTable.grantReadWriteData(runtimeRouterFn);
    fo.useCaseRegistryTable.grantReadData(runtimeRouterFn);
    fo.conversationTable.grantReadWriteData(runtimeRouterFn);
    fo.costBudgetTable.grantReadWriteData(runtimeRouterFn);
    fo.cacheTable.grantReadWriteData(runtimeRouterFn);
    asyncResultsTable.grantReadWriteData(runtimeRouterFn);
    // The router reads long-term memories at session start and stores each turn
    // (AgentCoreMemoryStore in utils.py)
    runtimeRouterFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AgentCoreMemory",
      actions: ["bedrock-agentcore:CreateEvent", "bedrock-agentcore:RetrieveMemoryRecords"],
      resources: [fo.agentcoreMemoryArn],
    }));
    if (fo.agentcoreMemoryKey) runtimeRouterFn.addToRolePolicy(keyUseStatement(this, fo.agentcoreMemoryKey, "bedrock-agentcore"));
    runtimeRouterFn.addToRolePolicy(invokeLambdasStatement(this, names, [
      "circuit-breaker", "pre-validation", "semantic-cache", "runtime-simple-rag", "runtime-strands",
      "llm-judge", "quality-exception",
    ]));
    runtimeRouterFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AgentCoreRuntimeInvoke",
      actions: [
        "bedrock-agentcore:InvokeAgentRuntime",
        "bedrock-agentcore:InvokeAgentRuntimeForUser",
      ],
      resources: [`arn:${partitionOf(this)}:bedrock-agentcore:${this.region}:${this.account}:runtime/*`],
    }));
    strandsAgentcoreRuntime.grantInvoke(runtimeRouterFn);

    // ── Lambda: HITL Review API ───────────────────────────────────────────────
    const hitlReviewApiFn = new AcceleratorFunction(this, "HitlReviewApiFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("hitl-review-api"),
      code: serviceCode("../services/hitl-review-api"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: sharedEnv,
      description: "REST API for human reviewers - list, approve, reject",
    });
    fo.hitlTable.grantReadWriteData(hitlReviewApiFn);
    fo.metricsTable.grantReadWriteData(hitlReviewApiFn);
    fo.feedbackBucket.grantPut(hitlReviewApiFn, "corrections/*");   // approved corrections for the feedback loop
    // Shows each decision in the asker's conversation
    fo.conversationTable.grantReadWriteData(hitlReviewApiFn);
    // Checks an answer and its question for personal data before they're added to the knowledge base
    hitlReviewApiFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "ComprehendDetectPii",
      actions: ["comprehend:DetectPiiEntities"],
      resources: ["*"],
    }));
    hitlReviewApiFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "SfnTaskToken",
      actions: ["states:SendTaskSuccess", "states:SendTaskFailure"],
      resources: ["*"],  // task tokens don't carry a resource ARN
    }));

    // ── Lambda: Document Ingestion ────────────────────────────────────────────
    const ingestionFn = new AcceleratorFunction(this, "IngestionFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("ingestion"),
      timeout: cdk.Duration.minutes(10),
      memorySize: 2048,
      code: serviceCode("../services/ingestion", {
        bundling: {
          image: lambda.Runtime.PYTHON_3_12.bundlingImage,
          command: ["bash", "-c",
            "pip install -r requirements.txt -t /asset-output --quiet && cp -au . /asset-output",
          ],
        },
      }),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: sharedEnv,
      description: "S3-triggered document ingestion - chunking, embedding, indexing, and removing deleted documents",
    });
    fo.knowledgeBucket.grantRead(ingestionFn);
    fo.ingestionTable.grantReadWriteData(ingestionFn);
    fo.metricsTable.grantReadWriteData(ingestionFn);
    fo.useCaseRegistryTable.grantReadData(ingestionFn);   // per-use-case index + chunk strategy
    if (fo.s3VectorBucketArn) {
      s3VectorsAccessStatements(this, fo.s3VectorBucketArn, fo.dataKey).forEach((s) => ingestionFn.addToRolePolicy(s));
    }
    // Scanned PDFs, which have no text layer, are read with Textract's asynchronous
    // text detection, which reads any number of pages (and reads the PDF from S3
    // with this role's permissions)
    ingestionFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "TextractOcr",
      actions: ["textract:StartDocumentTextDetection", "textract:GetDocumentTextDetection"],
      resources: ["*"],
    }));
    ingestionFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockEmbed",
      actions: ["bedrock:InvokeModel"],
      resources: bedrockModelResources(this, config),
    }));
    // S3 → SQS → Lambda (replaces direct S3→Lambda trigger). The queue and the
    // bucket notification live in Foundation; this stack only attaches the consumer.
    // SQS provides automatic retry (up to 3x) and a DLQ for permanently failed events,
    // so ingestion failures are recoverable rather than silent.
    // batchSize: 1 — ingestion Lambda runs up to 10 minutes per document; batching
    // multiple documents into one invocation would routinely hit the Lambda timeout.
    // maxBatchingWindow: 0 — no buffering delay so processing starts immediately.
    // maxConcurrency — a burst of uploads waits in the queue, rather than taking the
    // Lambda concurrency that questions need.
    ingestionFn.addEventSource(new SqsEventSource(fo.ingestionQueue, {
      batchSize: 1,
      maxBatchingWindow: cdk.Duration.seconds(0),
      maxConcurrency: capacity.ingestionMaxConcurrency,
    }));

    // ── SNS: HITL notification topics ────────────────────────────────────────
    // Review requests go to hitlNotificationEmail. Outcomes go to the user who
    // asked: each message carries a userId attribute, so subscribe requesters
    // post-deploy with a filter policy (UserTopicArn output, see README).
    const expertTopic = new sns.Topic(this, "ExpertNotificationTopic", {
      topicName: names.name("hitl-expert"),
      displayName: "Accelerator HITL Expert Review Requests",
      enforceSSL: true,
      masterKey: fo.dataKey,
    });
    expertTopic.addSubscription(new snsSubscriptions.EmailSubscription(config.hitlNotificationEmail));
    const userTopic = new sns.Topic(this, "UserNotificationTopic", {
      topicName: names.name("hitl-user"),
      displayName: "Accelerator HITL User Notifications",
      enforceSSL: true,
      masterKey: fo.dataKey,
    });

    // ── Lambda: HITL Notifier ─────────────────────────────────────────────────
    const hitlNotifierFn = new AcceleratorFunction(this, "HitlNotifierFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("hitl-notifier"),
      code: serviceCode("../services/hitl-notifier"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        HITL_REVIEW_URL:      config.hitlReviewUrl ?? "",
        HITL_TIMEOUT_HOURS:   String(config.hitlTimeoutHours ?? 24),
        EXPERT_TOPIC_ARN:     expertTopic.topicArn,
        USER_TOPIC_ARN:       userTopic.topicArn,
      },
      description: "Notifies experts of pending reviews; notifies users of resolved answers",
    });
    fo.hitlTable.grantReadWriteData(hitlNotifierFn);
    fo.metricsTable.grantReadWriteData(hitlNotifierFn);
    expertTopic.grantPublish(hitlNotifierFn);
    userTopic.grantPublish(hitlNotifierFn);
    // SQS trigger removed — hitlNotifierFn is now invoked directly by the
    // HITL Step Functions state machine (WAIT_FOR_TASK_TOKEN pattern).

    // ── Lambda: Agent Dispatcher (SFN task — dispatches to runtime Lambda/AgentCore) ──
    const agentDispatcherFn = new AcceleratorFunction(this, "AgentDispatcherFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("agent-dispatcher"),
      timeout: cdk.Duration.minutes(12),
      memorySize: 1024,
      // Its own boto3: the Lambda runtime's is too old for InvokeHarness's runtimeUserId (ADR-024)
      code: serviceCode("../services/agent-dispatcher", {
        bundling: {
          image: lambda.Runtime.PYTHON_3_12.bundlingImage,
          command: ["bash", "-c",
            "pip install -r requirements.txt -t /asset-output --quiet && cp -au . /asset-output",
          ],
        },
      }),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        RUNTIME_STRANDS_FN:         runtimeStrandsFn.functionName,
        RUNTIME_STRANDS_RUNTIME_ARN: strandsAgentcoreRuntime.agentRuntimeArn,
        CALLER_ASSERTION_KEY:       callerAssertionKeyAlias(names),
      },
      description: "SFN task: dispatches async agent executions to strands, managed-agent and pipeline runtimes",
    });
    // Signs the caller assertion for each strands and managed-agent run (ADR-025)
    nameSignerRole(agentDispatcherFn, names, AGENT_DISPATCHER_SIGNER);
    so.callerAssertionKey.grant(agentDispatcherFn, "kms:Sign");
    if (managedAgentHarness) {
      agentDispatcherFn.addEnvironment("MANAGED_AGENT_HARNESS_ARN", managedAgentHarness.attrArn);
      agentDispatcherFn.addEnvironment("MANAGED_AGENT_MAX_ITERATIONS", String(managedAgent.maxIterations));
      agentDispatcherFn.addEnvironment("MANAGED_AGENT_TIMEOUT_SECONDS", String(managedAgent.timeoutSeconds));
      agentDispatcherFn.addEnvironment("MANAGED_AGENT_GATEWAY_ARN", gatewayArn);
      agentDispatcherFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "ManagedAgentHarness",
        // InvokeHarness is authorised as InvokeAgentRuntime on the harness
        actions: ["bedrock-agentcore:InvokeHarness", "bedrock-agentcore:InvokeAgentRuntime"],
        resources: [managedAgentHarness.attrArn],
      }));
      agentDispatcherFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "ManagedAgentStopSession",
        actions: ["bedrock-agentcore:StopRuntimeSession"],
        // A harness's sessions are stopped through the harness (its runtime
        // refuses a stop sent to it directly), checked against the harness's
        // endpoint (.../runtime-endpoint/DEFAULT)
        resources: [managedAgentHarness.attrArn, `${managedAgentHarness.attrArn}/runtime-endpoint/*`],
      }));
      // The adapter checks questions and answers with the use case's guardrail,
      // which can be any of the account's
      agentDispatcherFn.addToRolePolicy(guardrailsAccessStatement(this));
      // The adapter counts a model's failures there, for the circuit check
      fo.costBudgetTable.grantWriteData(agentDispatcherFn);
    }
    fo.metricsTable.grantReadWriteData(agentDispatcherFn);
    asyncResultsTable.grantReadWriteData(agentDispatcherFn);
    agentDispatcherFn.addToRolePolicy(invokeLambdasStatement(this, names, [
      "runtime-strands", "pipeline-executor",
      // A managed agent's document search
      ...(managedAgentHarness ? ["inbound-rag"] : []),
    ]));
    agentDispatcherFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AgentCoreRuntimeInvoke",
      actions: [
        "bedrock-agentcore:InvokeAgentRuntime",
        "bedrock-agentcore:InvokeAgentRuntimeForUser",
      ],
      resources: [`arn:${partitionOf(this)}:bedrock-agentcore:${this.region}:${this.account}:runtime/*`],
    }));
    strandsAgentcoreRuntime.grantInvoke(agentDispatcherFn);

    // ── Lambda: Async Postprocessor (SFN task — judge, cache, audit, result) ─
    const asyncPostprocessorFn = new AcceleratorFunction(this, "AsyncPostprocessorFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("async-postprocessor"),
      timeout: cdk.Duration.minutes(3),
      memorySize: 512,
      // Its own boto3: the Lambda runtime's is too old for CreateEvent's
      // extractionConfig, which says which use case a memory is for
      code: serviceCode("../services/async-postprocessor", {
        bundling: {
          image: lambda.Runtime.PYTHON_3_12.bundlingImage,
          command: ["bash", "-c",
            "pip install -r requirements.txt -t /asset-output --quiet && cp -au . /asset-output",
          ],
        },
      }),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        LLM_JUDGE_FN:          names.name("llm-judge"),
        SEMANTIC_CACHE_FN:     names.name("semantic-cache"),
        AGENTCORE_MEMORY_ID:   fo.agentcoreMemoryId,
        AGENTCORE_MEMORY_NAMESPACE_ROOT: MEMORY_NAMESPACE_ROOT,
      },
      description: "SFN task: LLM-judge, HITL escalation, cache write, audit after async agent run",
    });
    fo.metricsTable.grantReadWriteData(asyncPostprocessorFn);
    // Saves each async turn to the conversation history and AgentCore Memory,
    // as the router does for sync turns
    fo.conversationTable.grantReadWriteData(asyncPostprocessorFn);
    asyncPostprocessorFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AgentCoreMemory",
      actions: ["bedrock-agentcore:CreateEvent"],
      resources: [fo.agentcoreMemoryArn],
    }));
    if (fo.agentcoreMemoryKey) asyncPostprocessorFn.addToRolePolicy(keyUseStatement(this, fo.agentcoreMemoryKey, "bedrock-agentcore"));
    // Counts the agent's tokens against the user, use case and global daily budgets,
    // as the router does for sync turns
    fo.costBudgetTable.grantWriteData(asyncPostprocessorFn);
    fo.cacheTable.grantReadWriteData(asyncPostprocessorFn);
    asyncResultsTable.grantReadWriteData(asyncPostprocessorFn);
    asyncPostprocessorFn.addToRolePolicy(invokeLambdasStatement(this, names, ["llm-judge", "semantic-cache"]));

    // ── Lambda: Pipeline Executor ─────────────────────────────────────────────
    const pipelineExecutorFn = new AcceleratorFunction(this, "PipelineExecutorFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("pipeline-executor"),
      handler: "src/handler.handler",
      timeout: cdk.Duration.minutes(14),
      memorySize: 512,
      code: serviceCode("../services/pipeline-executor"),
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        // The runtimes a pipeline step can call
        SIMPLE_RAG_FN: runtimeSimpleRagFn.functionName,
        STRANDS_FN:    runtimeStrandsFn.functionName,
        // strands steps without their own agent Lambda run in the shared container
        RUNTIME_STRANDS_RUNTIME_ARN: strandsAgentcoreRuntime.agentRuntimeArn,
        CALLER_ASSERTION_KEY:        callerAssertionKeyAlias(names),
      },
      description: "Executes multi-agent pipelines - sequential use case chaining",
    });
    // Signs the caller assertion for each strands step (ADR-025)
    nameSignerRole(pipelineExecutorFn, names, PIPELINE_EXECUTOR_SIGNER);
    so.callerAssertionKey.grant(pipelineExecutorFn, "kms:Sign");
    fo.metricsTable.grantReadWriteData(pipelineExecutorFn);
    // Each step's model failures are read to check its circuit
    fo.costBudgetTable.grantReadData(pipelineExecutorFn);
    // Each step's use case is read from the registry
    fo.useCaseRegistryTable.grantReadData(pipelineExecutorFn);
    fo.conversationTable.grantReadWriteData(pipelineExecutorFn);
    // The Lambdas that turn a use case's prompt-router:<name> into the router's ARN
    if (hasPromptRouters(config)) {
      for (const fn of [useCaseRegistryFn, runtimeSimpleRagFn, runtimeRouterFn, pipelineExecutorFn]) {
        fn.addToRolePolicy(promptRoutersReadStatement(this, names));
      }
    }
    pipelineExecutorFn.addToRolePolicy(invokeLambdasStatement(this, names, [
      "runtime-simple-rag", "runtime-strands", "agent-dispatcher",
    ]));
    pipelineExecutorFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AgentCoreRuntimeInvoke",
      actions: [
        "bedrock-agentcore:InvokeAgentRuntime",
        "bedrock-agentcore:InvokeAgentRuntimeForUser",
      ],
      resources: [`arn:${partitionOf(this)}:bedrock-agentcore:${this.region}:${this.account}:runtime/*`],
    }));
    strandsAgentcoreRuntime.grantInvoke(pipelineExecutorFn);

    // ── Lambda: Query Status (GET /query/{requestId} polling) ─────────────────
    const queryStatusFn = new AcceleratorFunction(this, "QueryStatusFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("query-status"),
      code: serviceCode("../services/query-status"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: sharedEnv,
      description: "Polls DynamoDB for async agent execution result",
    });
    asyncResultsTable.grantReadData(queryStatusFn);
    fo.metricsTable.grantReadWriteData(queryStatusFn);

    // ── Lambda: Sessions (the caller's conversations; GDPR Article 17 erasure) ─
    const sessionsFn = new AcceleratorFunction(this, "SessionsFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("sessions"),
      code: serviceCode("../services/sessions"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        AGENTCORE_MEMORY_ID:             fo.agentcoreMemoryId,
        AGENTCORE_MEMORY_NAMESPACE_ROOT: MEMORY_NAMESPACE_ROOT,
      },
      description: "Lists, reads and erases the caller's own conversations (GDPR Article 17 erasure)",
    });
    fo.conversationTable.grantReadWriteData(sessionsFn);
    fo.metricsTable.grantReadWriteData(sessionsFn);
    // Erases the caller's events in the session and the memories extracted from them
    sessionsFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AgentCoreMemoryErase",
      actions: [
        "bedrock-agentcore:ListEvents",
        "bedrock-agentcore:DeleteEvent",
        "bedrock-agentcore:ListMemoryRecords",
        "bedrock-agentcore:BatchDeleteMemoryRecords",
      ],
      resources: [fo.agentcoreMemoryArn],
    }));
    if (fo.agentcoreMemoryKey) sessionsFn.addToRolePolicy(keyUseStatement(this, fo.agentcoreMemoryKey, "bedrock-agentcore"));

    // ── Lambda: Documents ────────────────────────────────────────────────────
    // Administrators list, upload and delete a use case's documents and delete
    // its reviewed answers. Uploads go straight to S3 with a presigned PUT signed
    // by this role; ingestion indexes or removes what changes in the bucket.
    // They also manage its golden dataset, under eval/, and start its evaluation.
    const documentsFn = new AcceleratorFunction(this, "DocumentsFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("documents"),
      code: serviceCode("../services/documents"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        // Started by name for "run now", so Orchestration doesn't depend on Observability
        EVALUATION_FN: names.name("model-eval"),
      },
      description: "Manages a use case's documents, reviewed answers and golden dataset, for administrators",
    });
    fo.feedbackBucket.grantDelete(documentsFn, "corrections/*");   // a removed reviewed answer's saved copy
    for (const folder of ["documents/*", "eval/*"]) {
      fo.knowledgeBucket.grantRead(documentsFn, folder);
      fo.knowledgeBucket.grantPut(documentsFn, folder);
      fo.knowledgeBucket.grantDelete(documentsFn, folder);
    }
    documentsFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "StartEvaluation",
      actions: ["lambda:InvokeFunction"],
      resources: [`arn:${partitionOf(this)}:lambda:${this.region}:${this.account}:function:${names.name("model-eval")}`],
    }));
    documentsFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "ListDocuments",
      actions: ["s3:ListBucket"],
      resources: [fo.knowledgeBucket.bucketArn],
      conditions: { StringLike: { "s3:prefix": ["documents/*"] } },
    }));
    fo.ingestionTable.grantReadData(documentsFn);
    fo.useCaseRegistryTable.grantReadData(documentsFn);
    fo.hitlTable.grantReadWriteData(documentsFn);
    fo.metricsTable.grantReadWriteData(documentsFn);
    // Deleting a reviewed answer removes it from the use case's vector store
    if (fo.s3VectorBucketArn) {
      s3VectorsAccessStatements(this, fo.s3VectorBucketArn, fo.dataKey).forEach((s) => documentsFn.addToRolePolicy(s));
    }

    // ── Lambda: Use Case Deletion ────────────────────────────────────────────
    // Administrators permanently delete a deregistered use case and its data.
    // The POST records the deletion and invokes this Lambda again, asynchronously,
    // to do the work; it invokes itself once more if it runs out of time while
    // ingestion is still removing the use case's documents.
    const useCaseDeletionFn = new AcceleratorFunction(this, "UseCaseDeletionFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("use-case-deletion"),
      code: serviceCode("../services/use-case-deletion"),
      handler: "src/handler.handler",
      timeout: cdk.Duration.minutes(15),
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        AGENTCORE_MEMORY_ID:             fo.agentcoreMemoryId,
        AGENTCORE_MEMORY_NAMESPACE_ROOT: MEMORY_NAMESPACE_ROOT,
      },
      description: "Permanently deletes a deregistered use case and its data, for administrators",
    });
    fo.useCaseRegistryTable.grantReadWriteData(useCaseDeletionFn);
    fo.hitlTable.grantReadData(useCaseDeletionFn);
    fo.ingestionTable.grantReadWriteData(useCaseDeletionFn);
    fo.cacheTable.grantReadWriteData(useCaseDeletionFn);
    fo.conversationTable.grantReadWriteData(useCaseDeletionFn);
    fo.metricsTable.grantReadData(useCaseDeletionFn);
    // Its documents, and its golden dataset and Bedrock Model Evaluation files
    const useCaseFolders = ["documents/*", "eval/*", "bedrock-eval-input/*", "bedrock-eval-results/*"];
    useCaseFolders.forEach(folder => fo.knowledgeBucket.grantDelete(useCaseDeletionFn, folder));
    useCaseDeletionFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "ListDocuments",
      actions: ["s3:ListBucket"],
      resources: [fo.knowledgeBucket.bucketArn],
      conditions: { StringLike: { "s3:prefix": useCaseFolders } },
    }));
    fo.feedbackBucket.grantRead(useCaseDeletionFn, "corrections/*");
    fo.feedbackBucket.grantDelete(useCaseDeletionFn, "corrections/*");
    if (fo.s3VectorBucketArn) {
      s3VectorsAccessStatements(this, fo.s3VectorBucketArn, fo.dataKey).forEach((s) => useCaseDeletionFn.addToRolePolicy(s));
      // Only this Lambda deletes whole indexes
      useCaseDeletionFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "S3VectorsDeleteIndex",
        actions: ["s3vectors:DeleteIndex"],
        resources: [`${fo.s3VectorBucketArn}/index/*`],
      }));
    }
    // Erases the AgentCore Memory of the use case's sessions
    useCaseDeletionFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "AgentCoreMemoryErase",
      actions: [
        "bedrock-agentcore:ListEvents",
        "bedrock-agentcore:DeleteEvent",
        "bedrock-agentcore:ListMemoryRecords",
        "bedrock-agentcore:BatchDeleteMemoryRecords",
      ],
      resources: [fo.agentcoreMemoryArn],
    }));
    if (fo.agentcoreMemoryKey) useCaseDeletionFn.addToRolePolicy(keyUseStatement(this, fo.agentcoreMemoryKey, "bedrock-agentcore"));
    // Invokes itself, by name, to run the deletion in the background
    useCaseDeletionFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "RunInTheBackground",
      actions: ["lambda:InvokeFunction"],
      resources: [`arn:${partitionOf(this)}:lambda:${this.region}:${this.account}:function:${names.name("use-case-deletion")}`],
    }));

    // ── Lambda: Use Case History ─────────────────────────────────────────────
    // Records every change to a use case from the registry table's stream, so it
    // covers the CDK use case constructs, which write to the table themselves, as
    // well as the API (ADR-030). Administrators list them through the API.
    const useCaseHistoryDlq = new sqs.Queue(this, "UseCaseHistoryDlq", {
      queueName: names.name("use-case-history-dlq"),
      retentionPeriod: cdk.Duration.days(14),
      ...queueEncryption(fo.dataKey),
      enforceSSL: true,
    });
    acknowledge(useCaseHistoryDlq, {
      "AwsSolutions-SQS3": "It is a dead-letter queue: the registry stream's event source mapping sends it the changes " +
        "that couldn't be recorded, and an alarm watches it",
    });
    const useCaseHistoryFn = new AcceleratorFunction(this, "UseCaseHistoryFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("use-case-history"),
      code: serviceCode("../services/use-case-history"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: { ...sharedEnv, USE_CASE_HISTORY_TABLE: fo.useCaseHistoryTable.tableName },
      description: "Keeps every change to a use case's settings, and lists them for administrators",
    });
    fo.useCaseHistoryTable.grant(useCaseHistoryFn, "dynamodb:PutItem", "dynamodb:Query");
    fo.useCaseHistoryTable.encryptionKey?.grantEncryptDecrypt(useCaseHistoryFn);
    fo.useCaseRegistryTable.grantReadData(useCaseHistoryFn);
    useCaseHistoryFn.addEventSource(new DynamoEventSource(fo.useCaseRegistryTable, {
      // From the oldest change in the stream, so none is missed between the two stacks' deploys
      startingPosition: lambda.StartingPosition.TRIM_HORIZON,
      batchSize: 10,
      reportBatchItemFailures: true,
      bisectBatchOnError: true,
      // Later changes wait behind one that fails, and the stream keeps each for only 24 hours
      retryAttempts: 10,
      onFailure: new SqsDlq(useCaseHistoryDlq),
    }));

    // ── Lambda: Knowledge Index (moves a use case's documents; finds orphaned indexes) ─
    // Started by the registry when a use case's index or backend changes, by
    // src/scripts/reingest_knowledge.py after the deployment's backend or embedding
    // model changes, and daily to report indexes no use case uses. The alert topic is Observability's,
    // named rather than referenced, since Observability deploys after this stack.
    const alertTopicArn = `arn:${partitionOf(this)}:sns:${this.region}:${this.account}:${names.name("alerts")}`;
    const knowledgeIndexFn = new AcceleratorFunction(this, "KnowledgeIndexFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("knowledge-index"),
      code: serviceCode("../services/knowledge-index"),
      handler: "src/handler.handler",
      timeout: cdk.Duration.minutes(15),
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: {
        ...sharedEnv,
        INGESTION_QUEUE_URL: fo.ingestionQueue.queueUrl,
        FEEDBACK_QUEUE_URL:  fo.feedbackQueue.queueUrl,
        ALERT_TOPIC_ARN:     alertTopicArn,
      },
      description: "Moves or re-ingests use cases' documents when their index, store or embedding model changes; " +
        "reports indexes no use case uses",
    });
    fo.useCaseRegistryTable.grantReadData(knowledgeIndexFn);
    fo.ingestionTable.grantReadData(knowledgeIndexFn);
    fo.hitlTable.grantReadData(knowledgeIndexFn);
    fo.ingestionQueue.grantSendMessages(knowledgeIndexFn);
    fo.feedbackQueue.grantSendMessages(knowledgeIndexFn);
    fo.feedbackBucket.grantRead(knowledgeIndexFn, "corrections/*");
    // Lists a use case's documents; deletes its Knowledge Base metadata files and saved answers on a move out
    fo.knowledgeBucket.grantDelete(knowledgeIndexFn, "documents/*");
    knowledgeIndexFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "ListDocuments",
      actions: ["s3:ListBucket"],
      resources: [fo.knowledgeBucket.bucketArn],
      conditions: { StringLike: { "s3:prefix": ["documents/*"] } },
    }));
    if (fo.s3VectorBucketArn) {
      s3VectorsAccessStatements(this, fo.s3VectorBucketArn, fo.dataKey).forEach((s) => knowledgeIndexFn.addToRolePolicy(s));
      knowledgeIndexFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "S3VectorsListAndDeleteIndexes",
        actions: ["s3vectors:ListIndexes", "s3vectors:DeleteIndex"],
        resources: [fo.s3VectorBucketArn, `${fo.s3VectorBucketArn}/index/*`],
      }));
    }
    if (fo.bedrockKnowledgeBaseId) {
      knowledgeIndexFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "SyncKnowledgeBase",
        actions: ["bedrock:StartIngestionJob"],
        resources: [`arn:${partitionOf(this)}:bedrock:${this.region}:${this.account}:knowledge-base/${fo.bedrockKnowledgeBaseId}`],
      }));
      if (fo.bedrockKnowledgeBaseDataSourceParameter) {
        knowledgeIndexFn.addToRolePolicy(knowledgeBaseDataSourceReadStatement(this, names));
      }
    }
    knowledgeIndexFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "EmailAlertTopic",
      actions: ["sns:Publish"],
      resources: [alertTopicArn],
    }));
    if (fo.dataKey) knowledgeIndexFn.addToRolePolicy(keyUseStatement(this, fo.dataKey, "sns"));
    new events.Rule(this, "OrphanedIndexCheckRule", {
      ruleName: names.name("orphaned-index-check"),
      description: "Daily check for knowledge indexes no use case uses",
      schedule: events.Schedule.cron({ minute: "30", hour: "7" }),
      targets: [new eventsTargets.LambdaFunction(knowledgeIndexFn, {
        event: events.RuleTargetInput.fromObject({ checkOrphans: true }),
      })],
    });
    if (fo.openSearchCollectionArn) {   // only when vectorStoreBackend === "opensearch"
      grantOpenSearchAccess(this, names, fo.openSearchCollectionArn, "orch",
        [ingestionFn.role!, documentsFn.role!, useCaseDeletionFn.role!, knowledgeIndexFn.role!]);
    }
    // The registry starts a move when a use case's index or backend changes
    useCaseRegistryFn.addEnvironment("KNOWLEDGE_INDEX_FN", knowledgeIndexFn.functionName);
    knowledgeIndexFn.grantInvoke(useCaseRegistryFn);

    // ── Lambda: Agent Failure Handler (SFN catch — writes FAILED to asyncResultsTable) ─
    // Invoked by SFN catch blocks in the agent execution workflow. Ensures polling
    // clients receive a FAILED status instead of hanging indefinitely on PENDING.
    const agentFailureHandlerFn = new AcceleratorFunction(this, "AgentFailureHandlerFn", {
      ...vpcLambdaDefaults,
      functionName: names.name("agent-failure-handler"),
      code: serviceCode("../services/agent-failure-handler"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: sharedEnv,
      description: "SFN catch: writes FAILED to asyncResultsTable and pushes WebSocket error",
    });
    asyncResultsTable.grantReadWriteData(agentFailureHandlerFn);
    fo.metricsTable.grantReadWriteData(agentFailureHandlerFn);

    // ── Step Functions: HITL Workflow ─────────────────────────────────────────
    // Replaces the hand-rolled DynamoDB state machine (PENDING→APPROVED→RESOLVED).
    // Standard Workflow — executions may pause 24 h waiting for expert review.
    //
    //   WriteHitlRecord  (quality-exception Lambda — writes DDB, returns reviewId)
    //     → NotifyExpertAndWait  (hitl-notifier Lambda — stores taskToken in DDB,
    //                             sends expert SNS, then PAUSES until send_task_success)
    //     → ReviewOutcome  (Choice — approved? → [SaveCorrection] → NotifyUser → Done | rejected → NotifyUser)
    //
    // SaveCorrection runs only when the reviewer added the answer to the knowledge
    // base: the approval has gone through by then, so a decision that failed and
    // was put back never saves one (hitl-review-api's docstring).
    //
    if (fo.dataKey) warnStepFunctionsLogDelivery(this, fo.dataKey);
    const sfnHitlLogGroup = new logs.LogGroup(this, "HitlSfnLogGroup", {
      logGroupName: `/aws/states/${names.name("hitl-workflow")}`,
    });

    // Not safe to repeat once started: each run creates a new review record
    const writeHitlRecord = retryLambdaTask(new sfnTasks.LambdaInvoke(this, "WriteHitlRecord", {
      lambdaFunction: ko.qualityExceptionFn,
      retryOnServiceExceptions: false,
      payloadResponseOnly: true,
      resultPath: "$.hitlRecord",
      comment: "Write HITL review item to DynamoDB and return reviewId",
    }), { safeToRepeat: false });

    const notifyExpertAndWait = retryLambdaTask(new sfnTasks.LambdaInvoke(this, "NotifyExpertAndWait", {
      lambdaFunction: hitlNotifierFn,
      retryOnServiceExceptions: false,
      integrationPattern: sfn.IntegrationPattern.WAIT_FOR_TASK_TOKEN,
      payload: sfn.TaskInput.fromObject({
        "action":          "notify_expert",
        "taskToken":       sfn.JsonPath.taskToken,
        "reviewId.$":      "$.hitlRecord.reviewId",
        "query.$":         "$.query",
        "draftAnswer.$":   "$.draftAnswer",
        "judgeScore.$":    "$.judgeScore",
        "judgeReasoning.$":"$.judgeReasoning",
        "useCaseId.$":     "$.useCaseId",
        "userId.$":        "$.userId",
      }),
      // No heartbeat timeout: nothing sends heartbeats while a reviewer decides, so
      // one would end every review at the heartbeat interval instead of this window
      taskTimeout: sfn.Timeout.duration(cdk.Duration.hours(config.hitlTimeoutHours ?? 24)),
      resultPath: "$.reviewDecision",
      comment: "Store task token in DDB, email expert, then pause until send_task_success",
    }), { safeToRepeat: true });

    // Separate notify-user states — CDK states can only have one Next target
    const notifyUser = (id: string, comment: string) => retryLambdaTask(new sfnTasks.LambdaInvoke(this, id, {
      lambdaFunction: hitlNotifierFn,
      retryOnServiceExceptions: false,
      payload: sfn.TaskInput.fromObject({
        "action":     "notify_user",
        "reviewId.$": "$.hitlRecord.reviewId",
        "userId.$":   "$.userId",
        "useCaseId.$":"$.useCaseId",
        "decision.$": "$.reviewDecision",
      }),
      resultPath: sfn.JsonPath.DISCARD,
      comment,
    }), { safeToRepeat: true });
    const notifyUserApproved = notifyUser("NotifyUserApproved", "Email user with approved/corrected answer");

    // The same file every time, so retrying is safe
    const saveCorrection = new sfnTasks.CallAwsService(this, "SaveCorrection", {
      service: "s3",
      action: "putObject",
      parameters: {
        Bucket: fo.feedbackBucket.bucketName,
        Key: sfn.JsonPath.format("corrections/{}.json", sfn.JsonPath.stringAt("$.hitlRecord.reviewId")),
        // The object itself: Step Functions writes it as JSON. A string (States.JsonToString)
        // would be written JSON-encoded again, in quotes, and the feedback loop couldn't read it
        Body: sfn.JsonPath.objectAt("$.reviewDecision.correction"),
        ContentType: "application/json",
      },
      iamResources: [fo.feedbackBucket.arnForObjects("corrections/*")],
      resultPath: sfn.JsonPath.DISCARD,
      comment: "Save the approved answer for the feedback loop to add to the knowledge base",
    });
    saveCorrection.addRetry({
      errors: ["States.ALL"],
      interval: cdk.Duration.seconds(2),
      backoffRate: 2,
      maxAttempts: 6,
      jitterStrategy: sfn.JitterType.FULL,
    });
    // Still tell the user, then fail so the alarm says the answer wasn't added
    const correctionNotSaved = new sfn.Fail(this, "CorrectionNotSaved", {
      error: "CorrectionNotSaved",
      cause: "The review was approved and its user told, but the answer couldn't be saved for the knowledge base",
    });
    saveCorrection.addCatch(
      notifyUser("NotifyUserApprovedCorrectionNotSaved", "Email user with approved/corrected answer")
        .next(correctionNotSaved),
      { errors: ["States.ALL"], resultPath: "$.saveCorrectionError" },
    );

    const notifyUserRejected = notifyUser("NotifyUserRejected", "Email user that their question could not be answered");

    const hitlApproved = new sfn.Succeed(this, "HitlReviewApproved");
    const hitlRejected = new sfn.Succeed(this, "HitlReviewRejected");
    const hitlTimeout  = new sfn.Fail(this, "HitlReviewTimeout", {
      error: "ReviewTimeout",
      cause: `No expert responded within the ${config.hitlTimeoutHours ?? 24}-hour review window`,
    });
    // Apart from a timeout, so the execution says which happened; the
    // notifier's log has the error
    const hitlFailed = new sfn.Fail(this, "HitlReviewFailed", {
      error: "ReviewFailed",
      cause: "The expert couldn't be notified, or the review's task token couldn't be saved",
    });

    notifyUserApproved.next(hitlApproved);
    const reviewOutcome = new sfn.Choice(this, "ReviewOutcome")
      .when(
        sfn.Condition.and(
          sfn.Condition.stringEquals("$.reviewDecision.action", "approved"),
          sfn.Condition.isPresent("$.reviewDecision.correction"),
        ),
        saveCorrection.next(notifyUserApproved),
      )
      .when(sfn.Condition.stringEquals("$.reviewDecision.action", "approved"), notifyUserApproved)
      .otherwise(notifyUserRejected.next(hitlRejected));

    notifyExpertAndWait.addCatch(hitlTimeout, {
      errors: ["States.Timeout", "States.HeartbeatTimeout"],
      resultPath: "$.errorInfo",
    });
    notifyExpertAndWait.addCatch(hitlFailed, {
      errors: ["States.TaskFailed"],
      resultPath: "$.errorInfo",
    });

    const hitlStateMachine = new sfn.StateMachine(this, "HitlStateMachine", {
      definitionBody: sfn.DefinitionBody.fromChainable(
        writeHitlRecord
          .next(notifyExpertAndWait)
          .next(reviewOutcome),
      ),
      stateMachineName: names.name("hitl-workflow"),
      stateMachineType: sfn.StateMachineType.STANDARD,
      logs: { destination: sfnHitlLogGroup, level: sfn.LogLevel.ERROR },
      tracingEnabled: true,
      ...stateMachineEncryption(fo.dataKey),
    });
    // SaveCorrection writes to the feedback bucket, which with kmsEncryptionKey set needs its key
    fo.feedbackBucket.encryptionKey?.grantEncrypt(hitlStateMachine);
    acknowledge(hitlStateMachine, {
      "AwsSolutions-SF1": "Logs errors only: logging every event would write users' questions and answers, " +
        "which pass through the state, to CloudWatch Logs",
      "AwsSolutions-IAM5": "Invokes its own Lambdas, any version (ARN:*), and Step Functions' log delivery and " +
        "X-Ray actions, which AWS grants only on *",
    });

    // ── Step Functions: Agent Execution Workflow ──────────────────────────────
    // Runs strands and pipeline executions asynchronously, bypassing the
    // 29-second API Gateway integration timeout. Router returns 202 + requestId;
    // clients poll GET /query/{requestId} for the result.
    //
    //   DispatchAgent  (agent-dispatcher Lambda — calls runtime Lambda / AgentCore)
    //     → PostProcess  (async-postprocessor Lambda — judge, HITL, cache, audit, store)
    //
    const sfnAgentLogGroup = new logs.LogGroup(this, "AgentExecSfnLogGroup", {
      logGroupName: `/aws/states/${names.name("agent-execution")}`,
    });

    // Not safe to repeat once started: it would run the agent twice
    const dispatchAgent = retryLambdaTask(new sfnTasks.LambdaInvoke(this, "DispatchAgent", {
      lambdaFunction: agentDispatcherFn,
      retryOnServiceExceptions: false,
      payloadResponseOnly: true,
      resultPath: "$.runtimeResult",
      taskTimeout: sfn.Timeout.duration(cdk.Duration.minutes(12)),
      comment: "Call the agent runtime (strands or pipeline) and wait for the result",
    }), { safeToRepeat: false });

    // Not safe to repeat once started: it could open a second human review
    const postProcess = retryLambdaTask(new sfnTasks.LambdaInvoke(this, "PostProcess", {
      lambdaFunction: asyncPostprocessorFn,
      retryOnServiceExceptions: false,
      payloadResponseOnly: true,
      resultPath: sfn.JsonPath.DISCARD,
      comment: "Run LLM judge, escalate to HITL if needed, write cache + audit, store result",
    }), { safeToRepeat: false });

    const agentExecComplete = new sfn.Succeed(this, "AgentExecComplete");
    const agentExecFailed   = new sfn.Fail(this, "AgentExecFailed", {
      error: "RuntimeError",
      cause: "Agent dispatcher or postprocessor threw an unhandled error",
    });

    // WriteAgentFailure records the terminal FAILED status to asyncResultsTable
    // and pushes a WebSocket notification before the SFN execution is marked failed.
    // Without this, polling clients hang indefinitely on the initial PENDING status.
    const writeAgentFailure = retryLambdaTask(new sfnTasks.LambdaInvoke(this, "WriteAgentFailure", {
      lambdaFunction: agentFailureHandlerFn,
      retryOnServiceExceptions: false,
      resultPath: sfn.JsonPath.DISCARD,
      comment: "Write FAILED to asyncResultsTable and push WebSocket error notification",
    }), { safeToRepeat: true });
    writeAgentFailure.next(agentExecFailed);

    dispatchAgent.addCatch(writeAgentFailure, {
      errors: ["States.ALL"],
      resultPath: "$.dispatchError",
    });
    postProcess.addCatch(writeAgentFailure, {
      errors: ["States.ALL"],
      resultPath: "$.postProcessError",
    });

    const agentExecutionStateMachine = new sfn.StateMachine(this, "AgentExecutionStateMachine", {
      definitionBody: sfn.DefinitionBody.fromChainable(
        dispatchAgent
          .next(postProcess)
          .next(agentExecComplete),
      ),
      stateMachineName: names.name("agent-execution"),
      stateMachineType: sfn.StateMachineType.STANDARD,
      logs: { destination: sfnAgentLogGroup, level: sfn.LogLevel.ERROR },
      tracingEnabled: true,
      ...stateMachineEncryption(fo.dataKey),
    });
    acknowledge(agentExecutionStateMachine, {
      "AwsSolutions-SF1": "Logs errors only: logging every event would write users' questions and answers, " +
        "which pass through the state, to CloudWatch Logs",
      "AwsSolutions-IAM5": "Invokes its own Lambdas, any version (ARN:*), and Step Functions' log delivery and " +
        "X-Ray actions, which AWS grants only on *",
    });

    // ── IAM: Step Functions start permissions (scoped per Lambda) ────────────
    const sfnStartPolicy = new iam.PolicyStatement({
      sid: "SfnStartExecution",
      actions: ["states:StartExecution"],
      resources: [
        hitlStateMachine.stateMachineArn,
        agentExecutionStateMachine.stateMachineArn,
      ],
    });
    runtimeRouterFn.addToRolePolicy(sfnStartPolicy);
    asyncPostprocessorFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "SfnStartHitl",
      actions: ["states:StartExecution"],
      resources: [hitlStateMachine.stateMachineArn],
    }));
    asyncPostprocessorFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "SfnTaskToken",
      actions: ["states:SendTaskSuccess", "states:SendTaskFailure"],
      resources: ["*"],
    }));

    // ── IAM: Bedrock Knowledge Bases ingestion (conditional) ─────────────────
    // Retrieval permissions are in the Knowledge stack, with inbound-rag and llm-judge
    if (fo.bedrockKnowledgeBaseId && fo.bedrockKnowledgeBaseDataSourceParameter) {
      ingestionFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "BedrockKBStartIngestion",
        actions: ["bedrock:StartIngestionJob", "bedrock:GetIngestionJob"],
        resources: [
          `arn:${partitionOf(this)}:bedrock:${this.region}:${this.account}:knowledge-base/${fo.bedrockKnowledgeBaseId}`,
        ],
      }));
      // Writes <key>.metadata.json beside each document for per-use-case filtering,
      // and deletes it when the document is deleted
      fo.knowledgeBucket.grantPut(ingestionFn);
      fo.knowledgeBucket.grantDelete(ingestionFn, "documents/*.metadata.json");
      ingestionFn.addToRolePolicy(knowledgeBaseDataSourceReadStatement(this, names));
    }

    // ── IAM: Comprehend PII detection (conditional on enablePiiScrubbing) ─────
    // scrub_pii() in utils.py calls Comprehend on every write_audit_record call
    // when ENABLE_PII_SCRUBBING=true. Grant only the Lambdas that write audit records.
    if (config.enablePiiScrubbing) {
      const comprehendPiiPolicy = new iam.PolicyStatement({
        sid: "ComprehendDetectPii",
        actions: ["comprehend:DetectPiiEntities"],
        resources: ["*"],
      });
      runtimeRouterFn.addToRolePolicy(comprehendPiiPolicy);
      asyncPostprocessorFn.addToRolePolicy(comprehendPiiPolicy);
    }

    // ── WebSocket API (API Gateway v2) ────────────────────────────────────────
    // Pushes results to signed-in clients. Created only where it can be secured:
    // API Gateway can't make a WebSocket API private and WAF can't be attached to
    // one, so the private network modes don't get it, and api-key mode has no
    // per-user identity to tie a connection to. Clients there poll GET /query/{id}.
    let wsApiUrl: string | undefined;
    if (config.networkMode === "regional-waf" && config.authMode !== "api-key") {
      const wsHandlerFn = new AcceleratorFunction(this, "WsHandlerFn", {
        ...vpcLambdaDefaults,
        functionName: names.name("ws-handler"),
        handler: "src/handler.handler",
        code: serviceCode("../services/ws-handler"),
        layers: [powertoolsLayer, sharedUtilsLayer(this)],
        environment: {
          ...sharedEnv,
          WS_CONNECTIONS_TABLE: fo.wsConnectionsTable.tableName,
        },
        description: "WebSocket lifecycle handler - connect, disconnect, default routes",
      });
      fo.wsConnectionsTable.grantReadWriteData(wsHandlerFn);
      fo.metricsTable.grantReadWriteData(wsHandlerFn);

      // $connect needs the same sign-in as the REST API: IAM signing in iam mode,
      // otherwise the caller's JWT in the "token" query parameter (browsers can't
      // set headers on a WebSocket connection), checked against the same issuer
      const connectAuthorizer = config.authMode === "iam"
        ? new apigwv2Authorizers.WebSocketIamAuthorizer()
        : new apigwv2Authorizers.WebSocketLambdaAuthorizer("WsConnectAuthorizer",
            jwtAuthorizerFunction(this, "WsAuthorizerFn", {
              functionName: names.name("ws-authorizer"),
              issuerUrl: config.authMode === "oidc"
                ? config.oidcIssuerUrl!
                : `https://cognito-idp.${this.region}.${this.urlSuffix}/${so.userPool.userPoolId}`,
              // In cognito mode, an ID token from any of the pool's app clients
              audience: config.authMode === "oidc" ? config.oidcAudience! : undefined,
              cacheTtlSeconds: config.oidcJwksCacheTtlSeconds ?? 300,
              groupsClaim: config.authMode === "oidc" ? access.oidcGroupsClaim : "cognito:groups",
            }),
            { identitySource: ["route.request.querystring.token"] });

      const wsApi = new apigwv2.WebSocketApi(this, "WebSocketApi", {
        apiName: names.name("ws"),
        connectRouteOptions: {
          integration: new apigwv2Integrations.WebSocketLambdaIntegration("WsConnect", wsHandlerFn),
          authorizer: connectAuthorizer,
        },
        disconnectRouteOptions: {
          integration: new apigwv2Integrations.WebSocketLambdaIntegration("WsDisconnect", wsHandlerFn),
        },
        defaultRouteOptions: {
          integration: new apigwv2Integrations.WebSocketLambdaIntegration("WsDefault", wsHandlerFn),
          // Two-way: the handler's reply (the connection's ID) goes back to the client
          returnResponse: true,
        },
      });
      acknowledge(wsApi, {
        "AwsSolutions-APIG4": "The authorizer runs on $connect, so only signed-in callers open a connection; " +
          "$default and $disconnect belong to a connection that's already authorised",
      });

      // Access logs only, with these fields: the $connect query string holds the
      // caller's token, which must never be logged. Execution logging stays off
      // for the same reason. Needs the account's API Gateway CloudWatch Logs
      // role, as the REST API does.
      const wsAccessLogs = new logs.LogGroup(this, "WebSocketAccessLogs", {
        logGroupName: `/${names.prefix}/ws-access`,
      });
      const field = apigateway.AccessLogField;

      const wsStage = new apigwv2.WebSocketStage(this, "WebSocketStage", {
        webSocketApi: wsApi,
        stageName: "live",
        autoDeploy: true,
        accessLogSettings: {
          destination: new apigwv2.LogGroupLogDestination(wsAccessLogs),
          format: apigateway.AccessLogFormat.custom(JSON.stringify({
            requestId:         field.contextRequestId(),
            // The x-amz-apigw-id header on a refused connection
            extendedRequestId: field.contextExtendedRequestId(),
            ip:                field.contextIdentitySourceIp(),
            requestTime:       field.contextRequestTime(),
            eventType:         field.contextEventType(),
            routeKey:          field.contextRouteKey(),
            status:            field.contextStatus(),
            connectionId:      field.contextConnectionId(),
            error:             field.contextErrorMessage(),
          })),
        },
      });

      const wsManagePolicy = new iam.PolicyStatement({
        sid: "WebSocketManagement",
        actions: ["execute-api:ManageConnections"],
        resources: [`arn:${partitionOf(this)}:execute-api:${this.region}:${this.account}:${wsApi.apiId}/live/POST/@connections/*`],
      });
      wsHandlerFn.addToRolePolicy(wsManagePolicy);
      runtimeRouterFn.addToRolePolicy(wsManagePolicy);
      asyncPostprocessorFn.addToRolePolicy(wsManagePolicy);
      agentFailureHandlerFn.addToRolePolicy(wsManagePolicy);
      // Streams answers. The router only lets it stream one that can't be sent for review
      runtimeSimpleRagFn.addToRolePolicy(wsManagePolicy);
      // The router only pushes to a connection the requesting user opened
      fo.wsConnectionsTable.grantReadData(runtimeRouterFn);

      // Wire WebSocket callback URL into Lambdas that push results
      runtimeRouterFn.addEnvironment("WS_CALLBACK_URL", wsStage.callbackUrl);
      asyncPostprocessorFn.addEnvironment("WS_CALLBACK_URL", wsStage.callbackUrl);
      agentFailureHandlerFn.addEnvironment("WS_CALLBACK_URL", wsStage.callbackUrl);
      runtimeSimpleRagFn.addEnvironment("WS_CALLBACK_URL", wsStage.callbackUrl);

      new cdk.CfnOutput(this, "WsApiUrl", { value: wsStage.url, exportName: names.name("ws-url") });
      wsApiUrl = wsStage.url;
    }

    // Wire pipeline-executor into agent-dispatcher
    agentDispatcherFn.addEnvironment("PIPELINE_EXECUTOR_FN", pipelineExecutorFn.functionName);
    // A managed-agent step runs through agent-dispatcher, which holds the harness adapter
    // By name, not a reference: agent-dispatcher already refers to pipeline-executor
    pipelineExecutorFn.addEnvironment("AGENT_DISPATCHER_FN", names.name("agent-dispatcher"));

    // ── Wire SFN ARNs into Lambda environments ────────────────────────────────
    // Done post-construction to break CDK circular-reference cycles.
    runtimeRouterFn.addEnvironment("HITL_SFN_ARN", hitlStateMachine.stateMachineArn);
    runtimeRouterFn.addEnvironment("AGENT_EXECUTION_SFN_ARN", agentExecutionStateMachine.stateMachineArn);
    hitlReviewApiFn.addEnvironment("HITL_SFN_ARN", hitlStateMachine.stateMachineArn);
    asyncPostprocessorFn.addEnvironment("HITL_SFN_ARN", hitlStateMachine.stateMachineArn);

    // ── API Gateway routes ────────────────────────────────────────────────────
    const li = (fn: lambda.Function) => new apigateway.LambdaIntegration(fn, { proxy: true });
    const authOpts = acceleratorApi.methodOptions;

    // POST /query?useCaseId=hr-assistant  — main inference endpoint
    // GET  /query/{requestId}             — poll async agent execution result
    const queryResource = api.root.addResource("query");
    queryResource.addMethod("POST", li(runtimeRouterFn), authOpts);
    const queryItemResource = queryResource.addResource("{requestId}");
    queryItemResource.addMethod("GET", li(queryStatusFn), authOpts);

    // /registry — use case management
    const registryResource = api.root.addResource("registry");
    registryResource.addMethod("GET",  li(useCaseRegistryFn), authOpts);
    registryResource.addMethod("POST", li(useCaseRegistryFn), authOpts);
    const registryItemResource = registryResource.addResource("{useCaseId}");
    registryItemResource.addMethod("GET",    li(useCaseRegistryFn), authOpts);
    registryItemResource.addMethod("PUT",    li(useCaseRegistryFn), authOpts);
    registryItemResource.addMethod("DELETE", li(useCaseRegistryFn), authOpts);

    // /hitl — human review
    const hitlResource = api.root.addResource("hitl");
    hitlResource.addMethod("GET", li(hitlReviewApiFn), authOpts);
    const hitlItemResource = hitlResource.addResource("{reviewId}");
    hitlItemResource.addMethod("GET", li(hitlReviewApiFn), authOpts);
    hitlItemResource.addMethod("PUT", li(hitlReviewApiFn), authOpts);

    // /sessions — the caller's own conversations; DELETE is GDPR Article 17 erasure
    const sessionsResource = api.root.addResource("sessions");
    sessionsResource.addMethod("GET", li(sessionsFn), authOpts);
    const sessionItemResource = sessionsResource.addResource("{sessionId}");
    sessionItemResource.addMethod("GET", li(sessionsFn), authOpts);
    sessionItemResource.addMethod("DELETE", li(sessionsFn), authOpts);

    // /registry/{useCaseId}/documents and /corrections — administrators manage a use
    // case's documents and reviewed answers
    const documentsResource = registryItemResource.addResource("documents");
    documentsResource.addMethod("GET",    li(documentsFn), authOpts);
    documentsResource.addMethod("POST",   li(documentsFn), authOpts);
    documentsResource.addMethod("DELETE", li(documentsFn), authOpts);
    const correctionsResource = registryItemResource.addResource("corrections");
    correctionsResource.addMethod("GET", li(documentsFn), authOpts);
    correctionsResource.addResource("{reviewId}").addMethod("DELETE", li(documentsFn), authOpts);
    // /registry/{useCaseId}/golden-dataset — administrators manage its golden dataset and evaluation
    const goldenDatasetResource = registryItemResource.addResource("golden-dataset");
    for (const method of ["GET", "POST", "PUT", "DELETE"]) {
      goldenDatasetResource.addMethod(method, li(documentsFn), authOpts);
    }
    goldenDatasetResource.addResource("run").addMethod("POST", li(documentsFn), authOpts);

    // /registry/{useCaseId}/deletion — administrators delete a deregistered use case for good
    const deletionResource = registryItemResource.addResource("deletion");
    deletionResource.addMethod("GET",  li(useCaseDeletionFn), authOpts);
    deletionResource.addMethod("POST", li(useCaseDeletionFn), authOpts);

    // /registry/{useCaseId}/changes — administrators list what was changed, when and by whom
    registryItemResource.addResource("changes").addMethod("GET", li(useCaseHistoryFn), authOpts);

    // ── Internal ALB + WAF (private-alb-waf mode only) ───────────────────────
    // An internal Application Load Balancer sits in front of the private API GW.
    // WAF attaches to the ALB (WAF cannot attach to private API GW endpoints).
    // Cognito OIDC auth is enforced at the ALB listener — tokens never reach Lambda.
    let albDnsName: string | undefined;
    if (config.networkMode === "private-alb-waf") {
      if (!config.albCertificateArn) {
        throw new Error(
          "albCertificateArn must be set in config when networkMode is 'private-alb-waf'"
        );
      }
      if (!so.cognitoDomain) {
        throw new Error(
          "Cognito domain is unavailable. Set cognitoUserPoolDomainPrefix in config " +
          "when using an existing user pool with networkMode 'private-alb-waf'."
        );
      }

      // serviceNetwork() refuses "public" with this mode, so the VPC is always set
      const vpc = fo.vpc;
      if (!vpc) throw new Error("networkMode private-alb-waf needs serviceNetwork vpc");

      const albSg = new ec2.SecurityGroup(this, "AlbSg", {
        vpc,
        securityGroupName: names.name("alb-sg"),
        description: "Accelerator internal ALB - WAF entry point",
        allowAllOutbound: false,
      });
      albSg.addIngressRule(ec2.Peer.ipv4(vpc.vpcCidrBlock), ec2.Port.tcp(443), "HTTPS from VPC");
      albSg.addIngressRule(ec2.Peer.ipv4(vpc.vpcCidrBlock), ec2.Port.tcp(80),  "HTTP redirect from VPC");
      // Needs outbound 443 to reach Cognito OIDC endpoints (and API GW) via NAT/VPC endpoints
      albSg.addEgressRule(ec2.Peer.anyIpv4(), ec2.Port.tcp(443), "HTTPS outbound");
      acknowledge(albSg, {
        "AwsSolutions-EC23": "Inbound only from the VPC's CIDR block, on 443 and on 80 to redirect to HTTPS",
      });

      const alb = new elbv2.ApplicationLoadBalancer(this, "InternalAlb", {
        vpc,
        internetFacing: false,
        vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
        securityGroup: albSg,
        // A load balancer name allows 32 characters, so the suffix is short
        loadBalancerName: names.name("alb"),
      });

      acknowledge(alb, {
        "AwsSolutions-ELB2": "No access log bucket: API Gateway behind it keeps an access log of every request, " +
          "and WAF keeps metrics and sampled requests for what it blocks",
      });

      // Attach WAF to the ALB
      new wafv2.CfnWebACLAssociation(this, "WafAlbAssociation", {
        resourceArn: alb.loadBalancerArn,
        webAclArn: so.wafAclArn,
      });

      // Cognito app client for ALB OIDC — callback URL uses the ALB DNS name
      const albCognitoClient = new cognito.UserPoolClient(this, "AlbCognitoClient", {
        userPool: so.userPool,
        oAuth: {
          flows: { authorizationCodeGrant: true },
          scopes: [cognito.OAuthScope.OPENID, cognito.OAuthScope.PROFILE, cognito.OAuthScope.EMAIL],
          callbackUrls: [`https://${alb.loadBalancerDnsName}/oauth2/idpresponse`],
        },
        generateSecret: true,
        supportedIdentityProviders: [cognito.UserPoolClientIdentityProvider.COGNITO],
        accessTokenValidity: cdk.Duration.hours(1),
        refreshTokenValidity: cdk.Duration.days(7),
        preventUserExistenceErrors: true,
      });

      // Lambda target groups
      const routerTg   = new elbv2.ApplicationTargetGroup(this, "RouterTg",   {
        vpc, targetType: elbv2.TargetType.LAMBDA,
        targets: [new elbv2Targets.LambdaTarget(runtimeRouterFn)],
      });
      const registryTg = new elbv2.ApplicationTargetGroup(this, "RegistryTg", {
        vpc, targetType: elbv2.TargetType.LAMBDA,
        targets: [new elbv2Targets.LambdaTarget(useCaseRegistryFn)],
      });
      const hitlTg     = new elbv2.ApplicationTargetGroup(this, "HitlTg",     {
        vpc, targetType: elbv2.TargetType.LAMBDA,
        targets: [new elbv2Targets.LambdaTarget(hitlReviewApiFn)],
      });

      // HTTP → HTTPS redirect
      alb.addListener("HttpRedirect", {
        port: 80,
        defaultAction: elbv2.ListenerAction.redirect({
          port: "443",
          protocol: "HTTPS",
          permanent: true,
        }),
      });

      // HTTPS listener with Cognito OIDC auth per route
      const cert = acm.Certificate.fromCertificateArn(this, "AlbCert", config.albCertificateArn);
      const listener = alb.addListener("HttpsListener", {
        port: 443,
        certificates: [cert],
        defaultAction: elbv2.ListenerAction.fixedResponse(404, {
          contentType: "application/json",
          messageBody: '{"error":"not found"}',
        }),
      });

      const cognitoAuthBase = {
        userPool: so.userPool,
        userPoolClient: albCognitoClient,
        userPoolDomain: so.cognitoDomain,
        onUnauthenticatedRequest: elbv2.UnauthenticatedAction.AUTHENTICATE,
      };

      listener.addAction("QueryRoute", {
        priority: 10,
        conditions: [elbv2.ListenerCondition.pathPatterns(["/query", "/query/*"])],
        action: new elbv2Actions.AuthenticateCognitoAction({
          ...cognitoAuthBase,
          next: elbv2.ListenerAction.forward([routerTg]),
        }),
      });
      listener.addAction("RegistryRoute", {
        priority: 20,
        conditions: [elbv2.ListenerCondition.pathPatterns(["/registry", "/registry/*"])],
        action: new elbv2Actions.AuthenticateCognitoAction({
          ...cognitoAuthBase,
          next: elbv2.ListenerAction.forward([registryTg]),
        }),
      });
      listener.addAction("HitlRoute", {
        priority: 30,
        conditions: [elbv2.ListenerCondition.pathPatterns(["/hitl", "/hitl/*"])],
        action: new elbv2Actions.AuthenticateCognitoAction({
          ...cognitoAuthBase,
          next: elbv2.ListenerAction.forward([hitlTg]),
        }),
      });

      albDnsName = alb.loadBalancerDnsName;
      new cdk.CfnOutput(this, "AlbDnsName", {
        value: alb.loadBalancerDnsName,
        exportName: names.name("alb-dns"),
        description: "Internal ALB DNS - client entry point when networkMode=private-alb-waf",
      });
    }

    this.outputs = {
      runtimeRouterFn,
      semanticCacheFn,
      preValidationFn,
      circuitBreakerFn,
      hitlReviewApiFn,
      useCaseRegistryFn,
      appConfigAppId: appConfigApp.ref,
      appConfigEnvId: appConfigEnv.ref,
      albDnsName,
      wsApiUrl,
      agentExecutionSfn: agentExecutionStateMachine,
      sharedEnv,
    };

    new cdk.CfnOutput(this, "RouterFnArn",  { value: runtimeRouterFn.functionArn });
    new cdk.CfnOutput(this, "ApiEndpoint",  { value: api.url, exportName: names.name("api-url") });
    new cdk.CfnOutput(this, "ExpertTopicArn", {
      value: expertTopic.topicArn,
      exportName: names.name("hitl-expert-topic"),
      description: "Subscribe reviewer emails: aws sns subscribe --topic-arn <arn> --protocol email --notification-endpoint reviewer@yourorg.com",
    });
    new cdk.CfnOutput(this, "UserTopicArn", {
      value: userTopic.topicArn,
      exportName: names.name("hitl-user-topic"),
      description: "Subscribe user notification email addresses to this topic post-deploy",
    });
  }
}

