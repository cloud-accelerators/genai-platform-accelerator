import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as sqs from "aws-cdk-lib/aws-sqs";
import { SqsEventSource } from "aws-cdk-lib/aws-lambda-event-sources";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";
import { AcceleratorFunction } from "../constructs/accelerator-function";
import { AcceleratorConfig, judgeFallbackModelId } from "../config";
import { POWERTOOLS_LAYER_ARN } from "../powertools-layer";
import { serviceCode } from "../service-code";
import { sharedUtilsLayer } from "../shared-utils-layer";
import { bedrockModelResources } from "../bedrock-iam";
import { s3VectorsAccessStatement } from "../s3vectors-iam";
import { partitionOf } from "../partition";
import { FoundationOutputs } from "./foundation";
import { SecurityOutputs } from "./security";
import { resourceNames } from "../names";
import { lambdaNetwork } from "../lambda-network";
import { METRICS_NAMESPACE, METRICS_SERVICE } from "../metrics";

/** Resources the Knowledge stack shares with the stacks deployed after it. */
export interface KnowledgeOutputs {
  inboundRagFn: lambda.Function;
  llmJudgeFn: lambda.Function;
  qualityExceptionFn: lambda.Function;
  feedbackLoopFn: lambda.Function;
  hitlQueue: sqs.Queue;
  deadLetterQueue: sqs.Queue;
}

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  foundationOutputs: FoundationOutputs;
  securityOutputs: SecurityOutputs;
}

const LAMBDA_DEFAULTS = {
  runtime: lambda.Runtime.PYTHON_3_12,
  timeout: cdk.Duration.seconds(30),
  memorySize: 512,
  architecture: lambda.Architecture.ARM_64,
  logGroupRetention: logs.RetentionDays.ONE_YEAR,
};

function sharedEnv(config: AcceleratorConfig, outputs: FoundationOutputs): Record<string, string> {
  return {
    BEDROCK_MODEL_ID: config.bedrockModelId,
    JUDGE_MODEL_ID: config.judgeModelId,
    // The judge's models come from AppConfig through the router; these are used
    // when a request doesn't carry them
    JUDGE_FALLBACK_MODEL_ID: judgeFallbackModelId(config),
    MODEL_FAILOVER_THRESHOLD: String(config.modelFailoverThreshold ?? 5),
    EMBEDDING_MODEL_ID: config.embeddingModelId,
    KNOWLEDGE_BUCKET: outputs.knowledgeBucket.bucketName,
    FEEDBACK_BUCKET: outputs.feedbackBucket.bucketName,
    AUDIT_BUCKET: outputs.auditBucket.bucketName,
    OPENSEARCH_ENDPOINT: outputs.openSearchCollectionEndpoint ?? "",
    CACHE_TABLE: outputs.cacheTable.tableName,
    METRICS_TABLE: outputs.metricsTable.tableName,
    COST_BUDGET_TABLE: outputs.costBudgetTable.tableName,
    HITL_TABLE: outputs.hitlTable.tableName,
    USE_CASE_REGISTRY_TABLE: outputs.useCaseRegistryTable.tableName,
    VECTOR_STORE_BACKEND: config.vectorStoreBackend ?? "s3vectors",
    // inbound-rag retrieves from this KB when vectorStoreBackend is bedrock-kb
    BEDROCK_KB_ID: outputs.bedrockKnowledgeBaseId ?? "",
    // llm-judge grounds against this KB when judgeGroundingSource is bedrock-kb
    JUDGE_GROUNDING_SOURCE: config.judgeGroundingSource ?? "retrieved-chunks",
    JUDGE_KB_ID: config.judgeKnowledgeBaseId ?? "",
    S3_VECTOR_BUCKET_NAME: outputs.s3VectorBucketName,
    DEFAULT_INDEX: "accelerator-knowledge",
    SIMILARITY_THRESHOLD: String(config.similarityThreshold),
    JUDGE_CONFIDENCE_THRESHOLD: String(config.judgeConfidenceThreshold),
    RAG_TOP_K: String(config.ragTopK),
    MAX_TOKENS: String(config.maxTokens),
    LOG_LEVEL: "INFO",
    POWERTOOLS_SERVICE_NAME: METRICS_SERVICE,
  };
}

/** Quality pipeline: retrieval, LLM-as-Judge, the HITL workflow and the feedback loop. */
export class AcceleratorKnowledgeStack extends cdk.Stack {
  public readonly outputs: KnowledgeOutputs;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));

    const { foundationOutputs: fo, config } = props;
    // In the VPC with serviceNetwork "vpc", like Orchestration: these Lambdas
    // read document chunks, questions and answers (ADR-021)
    const lambdaDefaults = { ...LAMBDA_DEFAULTS, ...lambdaNetwork(fo.vpc, fo.lambdaSg) };
    const names = resourceNames(config);
    const env = {
      POWERTOOLS_SERVICE_NAME:            METRICS_SERVICE,
      POWERTOOLS_LOG_LEVEL:               "INFO",
      LOG_LEVEL:                          "INFO",
      POWERTOOLS_LOGGER_LOG_EVENT:        "false",
      POWERTOOLS_TRACER_CAPTURE_RESPONSE: "false",
      POWERTOOLS_METRICS_NAMESPACE:       METRICS_NAMESPACE,
      ...sharedEnv(config, fo),
    };

    const powertoolsLayer = lambda.LayerVersion.fromLayerVersionArn(
      this, "PowertoolsLayer",
      POWERTOOLS_LAYER_ARN(this)
    );

    // ── Dead-letter queue ───────────────────────────────────────────────────
    const deadLetterQueue = new sqs.Queue(this, "DeadLetterQueue", {
      queueName: names.name("dlq"),
      retentionPeriod: cdk.Duration.days(14),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
    });

    // ── HITL escalation queue ───────────────────────────────────────────────
    const hitlQueue = new sqs.Queue(this, "HitlQueue", {
      queueName: names.name("hitl"),
      visibilityTimeout: cdk.Duration.seconds(300),
      retentionPeriod: cdk.Duration.days(7),
      encryption: sqs.QueueEncryption.SQS_MANAGED,
      deadLetterQueue: { queue: deadLetterQueue, maxReceiveCount: 3 },
    });

    // ── Lambda: Inbound RAG ─────────────────────────────────────────────────
    const inboundRagFn = new AcceleratorFunction(this, "InboundRagFn", {
      ...lambdaDefaults,
      functionName: names.name("inbound-rag"),
      code: serviceCode("../services/inbound-rag"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: { ...env, INDEX_NAME: "accelerator-knowledge" },
      description: "Retrieves relevant document chunks from the vector store for RAG grounding",
    });
    fo.metricsTable.grantReadWriteData(inboundRagFn);
    inboundRagFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockEmbed",
      actions: ["bedrock:InvokeModel"],
      resources: bedrockModelResources(this, config),
    }));
    if (fo.s3VectorBucketArn) {         // s3vectors, or bedrock-kb with a stack-created KB
      inboundRagFn.addToRolePolicy(s3VectorsAccessStatement(fo.s3VectorBucketArn));
    }
    if (fo.openSearchCollectionArn) {   // only when vectorStoreBackend === "opensearch"
      inboundRagFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "OpenSearch",
        actions: ["aoss:APIAccessAll"],
        resources: [fo.openSearchCollectionArn],
      }));
    }

    // ── Lambda: LLM-as-Judge ────────────────────────────────────────────────
    const llmJudgeFn = new AcceleratorFunction(this, "LlmJudgeFn", {
      ...lambdaDefaults,
      functionName: names.name("llm-judge"),
      timeout: cdk.Duration.seconds(45),
      code: serviceCode("../services/llm-judge"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: { ...env, HITL_QUEUE_URL: hitlQueue.queueUrl },
      description: "Validates AI response against source documents using a second model",
    });
    fo.metricsTable.grantReadWriteData(llmJudgeFn);
    // invoke_model counts Bedrock failures in the cost-budgets table, and the
    // judge reads its model's count to check the circuit
    fo.costBudgetTable.grantReadWriteData(llmJudgeFn);
    hitlQueue.grantSendMessages(llmJudgeFn);
    llmJudgeFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockInvoke",
      actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      resources: bedrockModelResources(this, config),
    }));

    // ── Lambda: Quality Exception ───────────────────────────────────────────
    const qualityExceptionFn = new AcceleratorFunction(this, "QualityExceptionFn", {
      ...lambdaDefaults,
      functionName: names.name("quality-exception"),
      code: serviceCode("../services/quality-exception"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: env,
      description: "First state of the HITL SFN - writes review item to DynamoDB",
    });
    fo.hitlTable.grantReadWriteData(qualityExceptionFn);
    fo.metricsTable.grantReadWriteData(qualityExceptionFn);
    // Note: quality-exception is invoked directly by the HITL Step Functions
    // state machine as its WriteHitlRecord step, NOT triggered by SQS.

    // ── Lambda: Feedback Loop ───────────────────────────────────────────────
    const feedbackLoopFn = new AcceleratorFunction(this, "FeedbackLoopFn", {
      ...lambdaDefaults,
      functionName: names.name("feedback-loop"),
      code: serviceCode("../services/feedback-loop"),
      handler: "src/handler.handler",
      layers: [powertoolsLayer, sharedUtilsLayer(this)],
      environment: env,
      description: "Processes human corrections and updates the knowledge base",
    });
    fo.feedbackBucket.grantRead(feedbackLoopFn);
    fo.knowledgeBucket.grantReadWrite(feedbackLoopFn);
    fo.metricsTable.grantReadWriteData(feedbackLoopFn);
    fo.hitlTable.grantWriteData(feedbackLoopFn);              // marks the review RESOLVED
    fo.useCaseRegistryTable.grantReadData(feedbackLoopFn);    // resolves the use case's index
    if (fo.s3VectorBucketArn) {
      feedbackLoopFn.addToRolePolicy(s3VectorsAccessStatement(fo.s3VectorBucketArn));
    }
    feedbackLoopFn.addToRolePolicy(new iam.PolicyStatement({
      sid: "BedrockEmbed",
      actions: ["bedrock:InvokeModel"],
      resources: bedrockModelResources(this, config),
    }));
    if (fo.openSearchCollectionArn) {   // only when vectorStoreBackend === "opensearch"
      feedbackLoopFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "OpenSearch",
        actions: ["aoss:APIAccessAll"],
        resources: [fo.openSearchCollectionArn],
      }));
    }

    // Trigger feedback loop when a correction is written to S3. The bucket → SQS
    // notification lives in Foundation (a cross-stack S3 → Lambda notification would
    // make Foundation depend on this stack — a cycle); this stack consumes the queue.
    feedbackLoopFn.addEventSource(new SqsEventSource(fo.feedbackQueue, { batchSize: 1 }));

    // ── IAM: Bedrock Knowledge Bases (conditional) ───────────────────────────
    // The functions that call bedrock-agent-runtime:Retrieve live in this stack
    const kbArn = (kbId: string) =>
      `arn:${partitionOf(this)}:bedrock:${this.region}:${this.account}:knowledge-base/${kbId}`;
    if (fo.bedrockKnowledgeBaseId) {    // bedrock-kb, or enableBedrockKnowledgeBase
      inboundRagFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "BedrockKBRetrieve",
        actions: ["bedrock:Retrieve"],
        resources: [kbArn(fo.bedrockKnowledgeBaseId)],
      }));
    }
    if (config.judgeGroundingSource === "bedrock-kb" && config.judgeKnowledgeBaseId) {
      llmJudgeFn.addToRolePolicy(new iam.PolicyStatement({
        sid: "BedrockJudgeKBRetrieve",
        actions: ["bedrock:Retrieve"],
        resources: [kbArn(config.judgeKnowledgeBaseId)],
      }));
    }

    this.outputs = {
      inboundRagFn,
      llmJudgeFn,
      qualityExceptionFn,
      feedbackLoopFn,
      hitlQueue,
      deadLetterQueue,
    };

    new cdk.CfnOutput(this, "HitlQueueUrl", { value: hitlQueue.queueUrl, exportName: names.name("hitl-queue") });
  }
}
