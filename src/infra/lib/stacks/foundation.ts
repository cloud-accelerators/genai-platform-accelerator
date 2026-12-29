import * as cdk from "aws-cdk-lib";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as sqs from "aws-cdk-lib/aws-sqs";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as opensearch from "aws-cdk-lib/aws-opensearchserverless";
import * as s3vectors from "aws-cdk-lib/aws-s3vectors";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as bedrock from "aws-cdk-lib/aws-bedrock";
import * as iam from "aws-cdk-lib/aws-iam";
import * as kms from "aws-cdk-lib/aws-kms";
import * as ssm from "aws-cdk-lib/aws-ssm";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import { AcceleratorConfig, EMBEDDING_DIMENSIONS, serviceNetwork } from "../config";
import { bedrockModelResources } from "../bedrock-iam";
import { knowledgeBaseDataSourceName, knowledgeBaseDataSourceParameterName } from "../knowledge-base-data-source";
import { partitionOf } from "../partition";
import { ResourceNames, resourceNames } from "../names";
import { MEMORY_EXPIRY_DAYS, PREFERENCES, USE_CASE_KEY, memoryNamespace } from "../agentcore-memory";
import { cdkHelperLogGroup } from "../log-groups";
import { hasPromptRouters, modelArn, PromptRouters } from "../prompt-routers";
import { acknowledge } from "../nag";
import {
  QueueDestination, allowServiceUse, allowVectorIndexing, bucketEncryption, dataKey as createDataKey, keyUseStatement, memoryKey,
  queueEncryption, tableEncryption,
} from "../data-key";
import { openSearchCollectionName } from "../opensearch-access";

/**
 * Deletes replaced and deleted files' old versions after 90 days, then the
 * delete markers left on their own, whose names can include a file's name.
 */
const OLD_VERSIONS_RULE: s3.LifecycleRule = {
  id: "archive-old-versions",
  noncurrentVersionExpiration: cdk.Duration.days(90),
  expiredObjectDeleteMarker: true,
};

/** Resources the Foundation stack shares with the stacks deployed after it. */
export interface FoundationOutputs {
  /** The key `kmsEncryptionKey` chose, created or existing; unset for the keys AWS manages. */
  dataKey?: kms.IKey;
  knowledgeBucket: s3.Bucket;
  feedbackBucket: s3.Bucket;
  cacheTable: dynamodb.Table;
  metricsTable: dynamodb.Table;
  hitlTable: dynamodb.Table;
  // OpenSearch Serverless (only set when vectorStoreBackend === "opensearch")
  openSearchCollectionArn?: string;
  openSearchCollectionEndpoint?: string;
  /** The Lambdas' shared security group; unset with `serviceNetwork: "public"`. */
  lambdaSg?: ec2.SecurityGroup;
  /**
   * The AgentCore Runtime's security group, kept when the stack is deleted;
   * unset with `serviceNetwork: "public"`.
   */
  agentcoreSg?: ec2.SecurityGroup;
  /** Set only in the private network modes, which are the only ones that create the endpoint. */
  executeApiVpcEndpointId?: string;
  /** The Landing Zone VPC the Lambdas run in; unset with `serviceNetwork: "public"`. */
  vpc?: ec2.IVpc;
  /** Has a stream of every change, which Orchestration's use case history Lambda reads. */
  useCaseRegistryTable: dynamodb.Table;
  useCaseHistoryTable: dynamodb.Table;
  conversationTable: dynamodb.Table;
  wsConnectionsTable: dynamodb.Table;
  costBudgetTable: dynamodb.Table;
  ingestionTable: dynamodb.Table;
  ingestionQueue: sqs.Queue;
  feedbackQueue: sqs.Queue;
  // AgentCore
  agentcoreMemoryId: string;
  agentcoreMemoryArn: string;
  /** The key AgentCore Memory is encrypted with; unset for the AWS-managed key. */
  agentcoreMemoryKey?: kms.IKey;
  // S3 Vectors (set for s3vectors, and for bedrock-kb when this stack creates the KB)
  s3VectorBucketName: string;
  s3VectorBucketArn?: string;
  // Bedrock Knowledge Base (set for bedrock-kb or enableBedrockKnowledgeBase):
  // the one this stack created, or the existing one named in config
  bedrockKnowledgeBaseId?: string;
  // The SSM parameter holding its data source's ID, which Lambdas read at runtime:
  // the ID changes when the parser does, so it's never exported
  bedrockKnowledgeBaseDataSourceParameter?: string;
}


interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
}

/** Shared data layer: S3 buckets and SQS queues, DynamoDB tables, the vector store and the shared Lambda role. */
export class AcceleratorFoundationStack extends cdk.Stack {
  public readonly outputs: FoundationOutputs;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);

    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));
    const names = resourceNames(props.config);

    // ── Service network (ADR-021) ───────────────────────────────────────────
    // With "public" the Lambdas run outside any VPC: no lookup, security group
    // or endpoints. serviceNetwork() refuses settings that need a VPC.
    const network = serviceNetwork(props.config) === "vpc" ? this.vpcNetwork(props.config, names) : undefined;

    // ── Encryption key (kmsEncryptionKey) ───────────────────────────────────
    // undefined keeps the keys AWS manages; otherwise every store below uses it
    const dataKey = createDataKey(this, props.config);
    if (dataKey) allowServiceUse(this, dataKey, props.config);

    // ── S3 Buckets ──────────────────────────────────────────────────────────
    // Plain strings, so the queues' key policies can name the buckets without depending on them
    const knowledgeBucketName = names.global("knowledge", this.account, this.region);
    const feedbackBucketName = names.global("feedback", this.account, this.region);
    const knowledgeBucket = new s3.Bucket(this, "KnowledgeBucket", {
      bucketName: knowledgeBucketName,
      versioned: true,
      ...bucketEncryption(dataKey),
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      // Refuses any request not made over HTTPS (aws:SecureTransport)
      enforceSSL: true,
      lifecycleRules: [OLD_VERSIONS_RULE],
      // The admin console uploads documents from the browser with presigned PUT URLs
      // from the documents API. CORS only lets a page read S3's response; the signed
      // URL is what allows the upload, so any origin is allowed, as on the REST API.
      cors: [{
        allowedMethods: [s3.HttpMethods.PUT],
        allowedOrigins: ["*"],
        allowedHeaders: ["*"],
        maxAge: 3000,
      }],
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    acknowledge(knowledgeBucket, {
      "AwsSolutions-S1": "No server access log bucket: object access is audited through CloudTrail data events, " +
        "which the account's trail (usually the Landing Zone's organisation trail) can record",
    });

    const feedbackBucket = new s3.Bucket(this, "FeedbackBucket", {
      bucketName: feedbackBucketName,
      versioned: true,
      ...bucketEncryption(dataKey),
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      // Refuses any request not made over HTTPS (aws:SecureTransport)
      enforceSSL: true,
      lifecycleRules: [OLD_VERSIONS_RULE],
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });
    acknowledge(feedbackBucket, {
      "AwsSolutions-S1": "No server access log bucket: object access is audited through CloudTrail data events, " +
        "which the account's trail (usually the Landing Zone's organisation trail) can record",
    });

    // ── DynamoDB Tables ─────────────────────────────────────────────────────
    // Semantic cache: stores embedding vectors + validated responses
    const cacheTable = new dynamodb.Table(this, "SemanticCacheTable", {
      tableName: names.name("semantic-cache"),
      partitionKey: { name: "cacheKey", type: dynamodb.AttributeType.STRING },
      timeToLiveAttribute: "ttl",
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      ...tableEncryption(dataKey),
    });

    // Each use case's entries by expiry, so a lookup reads only its own that haven't
    // expired. It holds only what a lookup compares, so questions and answers aren't
    // copied into it. The cache Lambda reads a match's answer from the table.
    cacheTable.addGlobalSecondaryIndex({
      indexName: "byNamespace",
      partitionKey: { name: "namespace", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "ttl", type: dynamodb.AttributeType.NUMBER },
      projectionType: dynamodb.ProjectionType.INCLUDE,
      nonKeyAttributes: ["vector", "embeddingModel"],
    });

    // Metrics table: per-request cost + quality tracking
    // TTL of 90 days — prevents unbounded accumulation at DynamoDB Standard pricing.
    // Longer retention, such as an export to S3, isn't built yet.
    const metricsTable = new dynamodb.Table(this, "MetricsTable", {
      tableName: names.name("metrics"),
      partitionKey: { name: "pk", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "sk", type: dynamodb.AttributeType.STRING },
      timeToLiveAttribute: "ttl",
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      ...tableEncryption(dataKey),
    });
    metricsTable.addGlobalSecondaryIndex({
      indexName: "byDate",
      partitionKey: { name: "date", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "timestamp", type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.ALL,
    });

    // HITL table: human reviews, pending and decided. Nothing can recreate a reviewer's decision
    const hitlTable = new dynamodb.Table(this, "HitlTable", {
      tableName: names.name("hitl-queue"),
      partitionKey: { name: "reviewId", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      ...tableEncryption(dataKey),
    });
    hitlTable.addGlobalSecondaryIndex({
      indexName: "byStatus",
      partitionKey: { name: "status", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "createdAt", type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.ALL,
    });

    // ── OpenSearch Serverless (optional vector store for RAG) ───────────────
    // Created only when vectorStoreBackend === "opensearch". A collection bills a
    // minimum of 2 OCUs (~$350/month) from the moment it exists, even when empty,
    // so the default s3vectors deployment doesn't create one.
    let openSearchCollectionArn: string | undefined;
    let openSearchCollectionEndpoint: string | undefined;
    if (props.config.vectorStoreBackend === "opensearch") {
      // The collection's data plane is reached only through this endpoint (the
      // network policy below). It's OpenSearch Serverless's own kind: an EC2
      // endpoint for com.amazonaws.<region>.aoss is the control plane's, and
      // the collection refuses requests through it.
      if (!network) throw new Error("vectorStoreBackend opensearch needs serviceNetwork vpc");
      const collection = openSearchCollectionName(names);
      const aossEndpoint = new opensearch.CfnVpcEndpoint(this, "AossVpcEndpoint", {
        name: names.name("kb-vpce"),
        vpcId: network.vpc.vpcId,
        subnetIds: network.vpc.selectSubnets({ subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS }).subnetIds,
        securityGroupIds: [network.lambdaSg.securityGroupId],
      });

      const encPolicy = new opensearch.CfnSecurityPolicy(this, "OsEncryptionPolicy", {
        name: names.name("enc-policy"),
        type: "encryption",
        policy: JSON.stringify({
          Rules: [{ ResourceType: "collection", Resource: [`collection/${collection}`] }],
          // Fixed when the collection is created: a different key needs a new collection
          ...(dataKey ? { AWSOwnedKey: false, KmsARN: dataKey.keyArn } : { AWSOwnedKey: true }),
        }),
      });

      // Fn.sub injects the VPC endpoint ID at CloudFormation deploy time.
      // AllowFromPublic:false + SourceVPCEs restricts access to Lambda-in-VPC only.
      const netPolicy = new opensearch.CfnSecurityPolicy(this, "OsNetworkPolicy", {
        name: names.name("net-policy"),
        type: "network",
        policy: cdk.Fn.sub(
          `[{"Rules":[{"ResourceType":"collection","Resource":["collection/${collection}"]},{"ResourceType":"dashboard","Resource":["collection/${collection}"]}],"AllowFromPublic":false,"SourceVPCEs":["\${AossVpceId}"]}]`,
          { AossVpceId: aossEndpoint.attrId }
        ),
      });

      const knowledgeCollection = new opensearch.CfnCollection(this, "KnowledgeCollection", {
        name: collection,
        type: "VECTORSEARCH",
        description: "GenAI Accelerator knowledge base vector index",
      });
      knowledgeCollection.addResourceDependency(encPolicy);
      knowledgeCollection.addResourceDependency(netPolicy);

      openSearchCollectionArn      = knowledgeCollection.attrArn;
      openSearchCollectionEndpoint = knowledgeCollection.attrCollectionEndpoint;
      new cdk.CfnOutput(this, "OpenSearchEndpoint", { value: knowledgeCollection.attrCollectionEndpoint, exportName: names.name("opensearch-endpoint") });
    }

    // ── AgentCore Memory: long-term memory of each user ──────────────────────
    // Extracts each user's preferences (role, how they like answers) from their
    // conversations, for later sessions. Only preferences: summaries and facts
    // restate earlier answers, which would compete with the use case's documents
    // and go stale when they change, and personal data nothing uses isn't kept.
    // Complements ConversationStore (DynamoDB), which holds the raw turns of a
    // session for the Converse API. Memories are filed per user, use case and
    // session (lib/agentcore-memory.ts), so a use case only gets its own
    // memories of a user, and a session can be erased.
    const agentcoreMemory = new agentcore.Memory(this, "ConversationMemory", {
      memoryName: names.underscored("conversation_memory"),
      description: "Long-term memory - each user's preferences, from their conversations",
      expirationDuration: cdk.Duration.days(MEMORY_EXPIRY_DAYS),
      // Fixed when the memory is created. Memory only accepts a key in its own
      // account, so with one from another account it keeps the AWS-managed key
      kmsKey: memoryKey(this, dataKey),
      memoryStrategies: [
        new agentcore.ManagedMemoryStrategy(agentcore.MemoryStrategyType.USER_PREFERENCE, {
          strategyName: names.underscored("user_preference"),
          namespaces: [memoryNamespace(PREFERENCES)],
        }),
      ],
    });
    acknowledge(agentcoreMemory, {
      "AwsSolutions-IAM5[Action::kms:ReEncrypt*]": "With kmsEncryptionKey set, CDK grants Memory's own role the " +
        "KMS actions AgentCore Memory needs on that one key, kms:ReEncrypt* among them (AgentCore's storage encryption docs)",
    });
    // The construct has no setting for either of these
    const cfnMemory = agentcoreMemory.node.children.find(
      (child): child is agentcore.CfnMemory => child instanceof agentcore.CfnMemory);
    if (!cfnMemory) {
      throw new Error("CDK's AgentCore Memory resource wasn't found, so its memories would be kept forever");
    }
    cfnMemory.namespaceKeys = [{ key: USE_CASE_KEY }];
    cfnMemory.addPropertyOverride(
      "MemoryStrategies.0.UserPreferenceMemoryStrategy.RecordExpirySpecification",
      { RecordExpiryDurationDays: MEMORY_EXPIRY_DAYS });
    cdk.Validations.of(cfnMemory).acknowledge({
      id: "CloudFormation-Validate::F3002",
      reason: "CDK's copy of the schema doesn't have RecordExpirySpecification yet; CloudFormation's does",
    });

    // Use-case registry: stores runtime config for each registered use case
    const useCaseRegistryTable = new dynamodb.Table(this, "UseCaseRegistryTable", {
      tableName: names.name("use-case-registry"),
      partitionKey: { name: "useCaseId", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      // Every change, whatever made it, with the use case before and after (ADR-030)
      stream: dynamodb.StreamViewType.NEW_AND_OLD_IMAGES,
      ...tableEncryption(dataKey),
    });

    // Every change to a use case's settings, kept for good
    const useCaseHistoryTable = new dynamodb.Table(this, "UseCaseHistoryTable", {
      tableName: names.name("use-case-history"),
      partitionKey: { name: "useCaseId", type: dynamodb.AttributeType.STRING },
      sortKey:      { name: "changeId",  type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      ...tableEncryption(dataKey),
    });

    // Conversation history: one session per conversation, each owned by one caller
    const conversationTable = new dynamodb.Table(this, "ConversationTable", {
      tableName: names.name("conversations"),
      partitionKey: { name: "sessionId", type: dynamodb.AttributeType.STRING },
      sortKey:      { name: "turnIndex", type: dynamodb.AttributeType.NUMBER },
      timeToLiveAttribute: "ttl",
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      ...tableEncryption(dataKey),
    });
    // Each caller's conversations, most recently used first. Only a session's
    // record (turnIndex -1) has userId, so the turns aren't in the index
    conversationTable.addGlobalSecondaryIndex({
      indexName:    "byUser",
      partitionKey: { name: "userId",    type: dynamodb.AttributeType.STRING },
      sortKey:      { name: "updatedAt", type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.ALL,
    });

    // Cost budget: daily token usage per user and global
    const costBudgetTable = new dynamodb.Table(this, "CostBudgetTable", {
      tableName: names.name("cost-budgets"),
      partitionKey: { name: "budgetKey", type: dynamodb.AttributeType.STRING },
      timeToLiveAttribute: "ttl",
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      ...tableEncryption(dataKey),
    });
    acknowledge(costBudgetTable, {
      "AwsSolutions-DDB3": "Holds today's token counters and recent model failures, which expire; " +
        "losing them only resets today's budgets",
    });

    // Ingestion tracking: document processing status and chunk counts
    const ingestionTable = new dynamodb.Table(this, "IngestionTable", {
      tableName: names.name("ingestion"),
      partitionKey: { name: "documentId", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      ...tableEncryption(dataKey),
    });
    acknowledge(ingestionTable, {
      "AwsSolutions-DDB3": "Ingestion status only: uploading a document again rebuilds its record, " +
        "and finds its old passages by searching the index. A restored record could list passages that have since changed",
    });
    ingestionTable.addGlobalSecondaryIndex({
      indexName: "byStatus",
      partitionKey: { name: "status", type: dynamodb.AttributeType.STRING },
      sortKey:      { name: "ingestedAt", type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.ALL,
    });

    // ── SQS: Ingestion queue + DLQ ───────────────────────────────────────────
    // Decouples S3 PutObject events from the ingestion Lambda. Without this,
    // a Lambda failure permanently loses the event (no retry). SQS retries up to
    // maxReceiveCount times before routing to the DLQ — documents are never silently lost.
    // Lives here (not in Orchestration) so the S3 → SQS notification stays inside one
    // stack; wiring it from Orchestration makes Foundation depend on Orchestration,
    // which is a cycle. Orchestration attaches the ingestion Lambda as the consumer.
    const ingestionDlq = new sqs.Queue(this, "IngestionDlq", {
      queueName: names.name("ingestion-dlq"),
      retentionPeriod: cdk.Duration.days(14),
      ...queueEncryption(dataKey),
      enforceSSL: true,
    });
    const ingestionQueue = new sqs.Queue(this, "IngestionQueue", {
      queueName: names.name("ingestion-queue"),
      // Visibility timeout must exceed the ingestion Lambda timeout (10 min) so the
      // message stays hidden while being processed and isn't re-queued mid-flight.
      visibilityTimeout: cdk.Duration.minutes(11),
      deadLetterQueue: { queue: ingestionDlq, maxReceiveCount: 3 },
      ...queueEncryption(dataKey),
      enforceSSL: true,
    });
    // Created: chunk and index the document. Removed (a delete, or a delete
    // marker in this versioned bucket): delete its chunks, so a deleted
    // document stops being retrieved.
    for (const event of [s3.EventType.OBJECT_CREATED, s3.EventType.OBJECT_REMOVED]) {
      knowledgeBucket.addEventNotification(
        event,
        new QueueDestination(ingestionQueue, knowledgeBucketName),
        { prefix: "documents/" }
      );
    }
    new cdk.CfnOutput(this, "IngestionDlqUrl", {
      value: ingestionDlq.queueUrl,
      exportName: names.name("ingestion-dlq-url"),
      description: "Check this queue for permanently failed document ingestion events",
    });

    // ── SQS: Feedback (HITL corrections) queue + DLQ ─────────────────────────
    // Same pattern as ingestion: corrections/ writes on the feedback bucket go to SQS
    // here, and the feedback-loop Lambda in the Knowledge stack consumes them.
    const feedbackDlq = new sqs.Queue(this, "FeedbackDlq", {
      queueName: names.name("feedback-dlq"),
      retentionPeriod: cdk.Duration.days(14),
      ...queueEncryption(dataKey),
      enforceSSL: true,
    });
    const feedbackQueue = new sqs.Queue(this, "FeedbackQueue", {
      queueName: names.name("feedback-queue"),
      // At least the feedback loop's 2-minute timeout, or a message is handed out twice
      visibilityTimeout: cdk.Duration.minutes(3),
      deadLetterQueue: { queue: feedbackDlq, maxReceiveCount: 3 },
      ...queueEncryption(dataKey),
      enforceSSL: true,
    });
    feedbackBucket.addEventNotification(
      s3.EventType.OBJECT_CREATED,
      new QueueDestination(feedbackQueue, feedbackBucketName),
      { prefix: "corrections/" }
    );
    // CDK's Lambda that sets up both buckets' notifications takes no log group
    const notificationsHandler = this.node.children.find(child => child.node.id.startsWith("BucketNotificationsHandler"));
    const notificationsFn = notificationsHandler?.node.findChild("Resource");
    if (!(notificationsFn instanceof cdk.CfnResource)) {
      throw new Error("CDK's bucket notifications Lambda wasn't found, so its logs would be kept forever");
    }
    notificationsFn.addPropertyOverride("LoggingConfig", { LogGroup: cdkHelperLogGroup(this).logGroupName });
    new cdk.CfnOutput(this, "FeedbackDlqUrl", {
      value: feedbackDlq.queueUrl,
      exportName: names.name("feedback-dlq-url"),
      description: "Check this queue for HITL corrections that failed to index",
    });

    // WebSocket connections: tracks active connectionIds with 24-hour TTL
    const wsConnectionsTable = new dynamodb.Table(this, "WsConnectionsTable", {
      tableName: names.name("ws-connections"),
      partitionKey: { name: "connectionId", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      timeToLiveAttribute: "ttl",
      ...tableEncryption(dataKey),
    });
    acknowledge(wsConnectionsTable, {
      "AwsSolutions-DDB3": "Open WebSocket connections, kept for at most 24 hours; clients reconnect",
    });
    // ── S3 Vectors (optional backend for RAG) ───────────────────────────────
    // Provisioned for s3vectors, and whenever this stack creates the Knowledge
    // Base, which stores its vectors here. Keeping the bucket in both modes also
    // means switching between them doesn't delete it.
    // The KB is used for the bedrock-kb backend, or alongside another backend
    // with enableBedrockKnowledgeBase so individual use cases can choose it.
    const useKnowledgeBase = props.config.vectorStoreBackend === "bedrock-kb"
      || props.config.enableBedrockKnowledgeBase === true;
    const createKnowledgeBase = useKnowledgeBase && !props.config.bedrockKnowledgeBaseId;
    let s3VectorBucketName = "";
    let s3VectorBucketArn: string | undefined;
    if (props.config.vectorStoreBackend === "s3vectors" || createKnowledgeBase) {
      const vectorBucketLogicalName = names.global("vectors", this.account, this.region);
      // Fixed when the bucket is created: a different key needs a new bucket
      const vectorBucket = new s3vectors.CfnVectorBucket(this, "S3VectorBucket", {
        vectorBucketName: vectorBucketLogicalName,
        ...(dataKey && { encryptionConfiguration: { sseType: "aws:kms", kmsKeyArn: dataKey.keyArn } }),
      });
      if (dataKey) allowVectorIndexing(this, dataKey, vectorBucketLogicalName);
      s3VectorBucketName = vectorBucketLogicalName;
      s3VectorBucketArn  = vectorBucket.attrVectorBucketArn;

      new cdk.CfnOutput(this, "S3VectorBucketName", {
        value: vectorBucketLogicalName,
        exportName: names.name("s3-vector-bucket"),
      });
    }

    // ── Bedrock Knowledge Base (bedrock-kb backend) ──────────────────────────
    // Created here unless config names an existing one. One KB serves every use
    // case on it: ingestion tags each document with its use case's index name
    // and inbound-rag filters on it.
    let bedrockKnowledgeBaseId: string | undefined;
    let bedrockKnowledgeBaseDataSourceId: string | undefined;
    if (useKnowledgeBase) {
      bedrockKnowledgeBaseId           = props.config.bedrockKnowledgeBaseId;
      bedrockKnowledgeBaseDataSourceId = props.config.bedrockKnowledgeBaseDataSourceId;
    }
    if (bedrockKnowledgeBaseId && !bedrockKnowledgeBaseDataSourceId) {
      throw new Error("bedrockKnowledgeBaseId needs bedrockKnowledgeBaseDataSourceId: " +
        "the data source that points at the knowledge bucket");
    }
    if (createKnowledgeBase) {
      const kb = this.createKnowledgeBase(knowledgeBucket, s3VectorBucketArn!, props.config, names, dataKey);
      bedrockKnowledgeBaseId           = kb.knowledgeBaseId;
      bedrockKnowledgeBaseDataSourceId = kb.dataSourceId;
    }
    let bedrockKnowledgeBaseDataSourceParameter: string | undefined;
    if (bedrockKnowledgeBaseDataSourceId) {
      bedrockKnowledgeBaseDataSourceParameter = knowledgeBaseDataSourceParameterName(names);
      new ssm.StringParameter(this, "KnowledgeBaseDataSourceParameter", {
        parameterName: bedrockKnowledgeBaseDataSourceParameter,
        description: "The ID of the Knowledge Base's data source on the knowledge bucket, which ingestion syncs",
        stringValue: bedrockKnowledgeBaseDataSourceId,
      });
    }

    // ── Prompt routers (ADR-016) ─────────────────────────────────────────────
    // Read by name at runtime from an SSM parameter, never exported: a router
    // is replaced, with a new ARN, whenever its settings change
    if (hasPromptRouters(props.config)) {
      new PromptRouters(this, "PromptRouters", { config: props.config, names });
    }

    // ── Outputs ─────────────────────────────────────────────────────────────
    this.outputs = {
      dataKey,
      knowledgeBucket,
      feedbackBucket,
      cacheTable,
      metricsTable,
      hitlTable,
      openSearchCollectionArn,
      openSearchCollectionEndpoint,
      lambdaSg: network?.lambdaSg,
      agentcoreSg: network?.agentcoreSg,
      executeApiVpcEndpointId: network?.executeApiVpcEndpointId,
      vpc: network?.vpc,
      useCaseRegistryTable,
      useCaseHistoryTable,
      conversationTable,
      costBudgetTable,
      ingestionTable,
      ingestionQueue,
      feedbackQueue,
      wsConnectionsTable,
      agentcoreMemoryId: agentcoreMemory.memoryId,
      agentcoreMemoryArn: agentcoreMemory.memoryArn,
      agentcoreMemoryKey: agentcoreMemory.kmsKey,
      s3VectorBucketName,
      s3VectorBucketArn,
      bedrockKnowledgeBaseId,
      bedrockKnowledgeBaseDataSourceParameter,
    };

    // CloudFormation exports
    new cdk.CfnOutput(this, "KnowledgeBucketName", { value: knowledgeBucket.bucketName, exportName: names.name("knowledge-bucket") });
    new cdk.CfnOutput(this, "FeedbackBucketName", { value: feedbackBucket.bucketName, exportName: names.name("feedback-bucket") });
    new cdk.CfnOutput(this, "AgentCoreMemoryId", { value: agentcoreMemory.memoryId, exportName: names.name("agentcore-memory-id") });
  }

  /**
   * The accelerator's Knowledge Base: an S3 Vectors index, a service role, the
   * Knowledge Base and an S3 data source on the knowledge bucket's documents/ prefix,
   * parsed by `knowledgeBaseParsingModelId` when it's set.
   */
  private createKnowledgeBase(knowledgeBucket: s3.IBucket, vectorBucketArn: string,
                              config: AcceleratorConfig,
                              names: ResourceNames, dataKey: kms.IKey | undefined,
  ): { knowledgeBaseId: string; dataSourceId: string } {
    const { embeddingModelId, knowledgeBaseParsingModelId: parsingModelId } = config;
    const dimension = EMBEDDING_DIMENSIONS[embeddingModelId];
    if (!dimension) {
      throw new Error(`No vector size known for embeddingModelId "${embeddingModelId}". ` +
        `Add it to EMBEDDING_DIMENSIONS in config.ts, or set bedrockKnowledgeBaseId to an existing KB.`);
    }
    const embeddingModelArn = `arn:${partitionOf(this)}:bedrock:${this.region}::foundation-model/${embeddingModelId}`;

    // S3 Vectors needs the index before the Knowledge Base. A separate index
    // from the ones ingestion creates for the s3vectors backend.
    const index = new s3vectors.CfnIndex(this, "KnowledgeBaseIndex", {
      vectorBucketArn,
      indexName:      names.name("bedrock-kb"),
      dataType:       "float32",
      dimension,
      distanceMetric: "cosine",
      metadataConfiguration: {
        // Bedrock stores chunk text and its own metadata under these keys.
        // S3 Vectors caps filterable metadata per vector, so they must be
        // non-filterable or ingestion fails. indexName stays filterable.
        nonFilterableMetadataKeys: ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"],
      },
    });

    const role = new iam.Role(this, "KnowledgeBaseRole", {
      roleName: `${names.name("knowledge-base")}-${this.region}`,
      assumedBy: new iam.ServicePrincipal("bedrock.amazonaws.com", {
        conditions: {
          StringEquals: { "aws:SourceAccount": this.account },
          ArnLike: {
            "aws:SourceArn": `arn:${partitionOf(this)}:bedrock:${this.region}:${this.account}:knowledge-base/*`,
          },
        },
      }),
    });
    acknowledge(role, {
      "AwsSolutions-IAM5": "Reads only the knowledge bucket's documents/ prefix, with CDK's read actions " +
        "(s3:GetObject*, s3:GetBucket*, s3:List*)",
    });
    knowledgeBucket.grantRead(role, "documents/*");
    if (dataKey) {
      // Its index, in the encrypted vector bucket, and the documents it holds while it ingests them
      role.addToPolicy(keyUseStatement(this, dataKey, "s3vectors"));
      dataKey.grant(role, "kms:GenerateDataKey", "kms:Decrypt");
    }
    role.addToPolicy(new iam.PolicyStatement({
      actions:   ["bedrock:InvokeModel"],
      // The parsing model, through its inference profile, as the other roles call models
      resources: parsingModelId
        ? bedrockModelResources(this, { allowedModelIds: [parsingModelId], embeddingModelId })
        : [embeddingModelArn],
    }));
    // Bedrock looks up a parsing model's inference profile with the role before it uses it
    const parsingProfiles = parsingModelId
      ? bedrockModelResources(this, { allowedModelIds: [parsingModelId], embeddingModelId })
        .filter((arn) => arn.includes(":inference-profile/"))
      : [];
    if (parsingProfiles.length) {
      role.addToPolicy(new iam.PolicyStatement({
        actions:   ["bedrock:GetInferenceProfile"],
        resources: parsingProfiles,
      }));
    }
    role.addToPolicy(new iam.PolicyStatement({
      actions: [
        "s3vectors:PutVectors", "s3vectors:GetVectors", "s3vectors:DeleteVectors",
        "s3vectors:QueryVectors", "s3vectors:GetIndex",
      ],
      resources: [index.attrIndexArn],
    }));

    const kb = new bedrock.CfnKnowledgeBase(this, "KnowledgeBase", {
      name: names.name("knowledge-base"),
      description: "AWS GenAI Accelerator knowledge base (vectorStoreBackend: bedrock-kb)",
      roleArn: role.roleArn,
      knowledgeBaseConfiguration: {
        type: "VECTOR",
        vectorKnowledgeBaseConfiguration: { embeddingModelArn },
      },
      storageConfiguration: {
        type: "S3_VECTORS",
        s3VectorsConfiguration: { vectorBucketArn, indexArn: index.attrIndexArn },
      },
    });
    // Bedrock checks the role can reach the index when it creates the KB,
    // so the role's policy must be attached first.
    kb.node.addDependency(role);

    // Bedrock's default chunking. Review and feedback files live outside documents/.
    // A parsing model replaces the data source when it changes (see knowledgeBaseDataSourceName).
    const dataSource = new bedrock.CfnDataSource(this, "KnowledgeBaseDataSource", {
      knowledgeBaseId: kb.attrKnowledgeBaseId,
      name: knowledgeBaseDataSourceName(parsingModelId),
      dataSourceConfiguration: {
        type: "S3",
        s3Configuration: {
          bucketArn: knowledgeBucket.bucketArn,
          inclusionPrefixes: ["documents/"],
        },
      },
      ...(parsingModelId && {
        vectorIngestionConfiguration: {
          parsingConfiguration: {
            parsingStrategy: "BEDROCK_FOUNDATION_MODEL",
            // The model reads each page as an image and writes out its text. No
            // MULTIMODAL modality: that also stores the images for image search,
            // and needs supplemental storage the Knowledge Base can't add without
            // being replaced
            bedrockFoundationModelConfiguration: {
              modelArn: modelArn(this, parsingModelId),
            },
          },
        },
      }),
      // A replaced data source takes its passages with it, so documents aren't
      // found twice, or after they're deleted through the new one. On a stack
      // delete it goes before the index it removes them from.
      dataDeletionPolicy: "DELETE",
      // Bedrock keeps each document's text here while it ingests it
      ...(dataKey && { serverSideEncryptionConfiguration: { kmsKeyArn: dataKey.keyArn } }),
    });
    // Syncs each new data source, so a replaced one reads every document again
    // straight away rather than at the next upload
    const sync = new cr.AwsCustomResource(this, "KnowledgeBaseDataSourceSync", {
      // Also run on create. A new data source changes the parameters, so it runs again
      onUpdate: {
        service: "bedrock-agent",
        action: "StartIngestionJob",
        parameters: { knowledgeBaseId: kb.attrKnowledgeBaseId, dataSourceId: dataSource.attrDataSourceId },
        physicalResourceId: cr.PhysicalResourceId.of(dataSource.attrDataSourceId),
      },
      policy: cr.AwsCustomResourcePolicy.fromStatements([new iam.PolicyStatement({
        actions: ["bedrock:StartIngestionJob"],
        resources: [kb.attrKnowledgeBaseArn],
      })]),
      installLatestAwsSdk: false,
      logGroup: cdkHelperLogGroup(this),
    });
    sync.node.addDependency(dataSource);

    new cdk.CfnOutput(this, "KnowledgeBaseId", { value: kb.attrKnowledgeBaseId });
    return { knowledgeBaseId: kb.attrKnowledgeBaseId, dataSourceId: dataSource.attrDataSourceId };
  }

  /**
   * Imports the Landing Zone VPC from the config and creates the Lambdas' and the AgentCore
   * Runtime's security groups and the VPC endpoints the settings use. Only with `serviceNetwork: "vpc"`.
   */
  private vpcNetwork(config: AcceleratorConfig, names: ResourceNames) {
    // Built from the config rather than looked up, so synth needs no AWS calls
    // and only the subnets named in the config are used. serviceNetwork() has
    // checked these are all set and match.
    const vpc = ec2.Vpc.fromVpcAttributes(this, "Vpc", {
      vpcId: config.vpcId!,
      vpcCidrBlock: config.vpcCidrBlock!,
      availabilityZones: config.availabilityZones!,
      privateSubnetIds: config.privateSubnetIds!,
      privateSubnetRouteTableIds: config.privateSubnetRouteTableIds!,
    });

    // ── Lambda security group ────────────────────────────────────────────────
    // All Lambda functions share this SG. Unrestricted egress — private subnets
    // restrict the blast radius; fine-grained egress rules can be added later.
    const lambdaSg = new ec2.SecurityGroup(this, "LambdaSecurityGroup", {
      vpc,
      securityGroupName: names.name("lambda-sg"),
      description: "Accelerator Lambda functions - private subnet, unrestricted egress",
      allowAllOutbound: true,
    });

    // ── AgentCore Runtime security group ─────────────────────────────────────
    // The AgentCore Runtime gets its own group because AgentCore keeps its
    // network interfaces for up to 8 hours after the runtime is deleted. The
    // group is kept when the stack is deleted, so a teardown doesn't wait for
    // them, and its name is generated, so one left behind never blocks the next
    // deploy. The Name tag lets the teardown script and the network tests find
    // left-behind groups. It's created even with agentcoreInVpc false, so
    // switching that setting only changes the Orchestration stack.
    const agentcoreSg = new ec2.SecurityGroup(this, "AgentCoreSecurityGroup", {
      vpc,
      description: "Accelerator AgentCore Runtime - private subnet, unrestricted egress",
      allowAllOutbound: true,
    });
    agentcoreSg.applyRemovalPolicy(cdk.RemovalPolicy.RETAIN);
    cdk.Tags.of(agentcoreSg).add("Name", names.name("agentcore-sg"));
    // The interface endpoints use the Lambdas' group. They already accept HTTPS
    // from the whole VPC; this rule keeps the agent's access if that's narrowed.
    lambdaSg.addIngressRule(agentcoreSg, ec2.Port.tcp(443), "AgentCore Runtime to the VPC endpoints");

    // ── VPC endpoints ────────────────────────────────────────────────────────
    // Gateway endpoints (no hourly cost)
    new ec2.GatewayVpcEndpoint(this, "S3VpcEndpoint", {
      vpc,
      service: ec2.GatewayVpcEndpointAwsService.S3,
    });
    new ec2.GatewayVpcEndpoint(this, "DynamoDbVpcEndpoint", {
      vpc,
      service: ec2.GatewayVpcEndpointAwsService.DYNAMODB,
    });

    // Interface endpoints cost about $15/month each in two AZs, so each is
    // created only when a setting uses it (ADR-021). Without one, calls to that
    // service leave through the NAT instead.
    const interfaceEndpoint = (id: string, service: string) =>
      new ec2.InterfaceVpcEndpoint(this, id, {
        vpc,
        service: new ec2.InterfaceVpcEndpointService(`com.amazonaws.${this.region}.${service}`, 443),
        subnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
        securityGroups: [lambdaSg],
        privateDnsEnabled: true,
      });

    // Bedrock (inference and embeddings) and Textract (ingestion's PDF text
    // extraction) are used by every deployment.
    interfaceEndpoint("BedrockRuntimeVpcEndpoint", "bedrock-runtime");
    interfaceEndpoint("TextractVpcEndpoint", "textract");

    // execute-api is needed only by a private API, which is reachable only
    // through it. regional-waf gets no endpoint: its private DNS would also send
    // the Lambdas' calls to the public WebSocket API's @connections endpoint to
    // it, which serves only private APIs (403), so pushed results never arrive.
    const executeApiEndpoint = config.networkMode === "regional-waf"
      ? undefined
      : interfaceEndpoint("ExecuteApiVpcEndpoint", "execute-api");

    // Comprehend is called by pre-validation (language and PII checks) and PII
    // scrubbing of the audit log. Keeping it in the VPC keeps query text off the
    // NAT path when either is on.
    if ((config.enablePreValidation ?? true) || (config.enablePiiScrubbing ?? false)) {
      interfaceEndpoint("ComprehendVpcEndpoint", "comprehend");
    }

    // No Rekognition endpoint: pre-validation's image check can't be reached
    // until requests can carry an image; add it back then.

    return {
      vpc,
      lambdaSg,
      agentcoreSg,
      executeApiVpcEndpointId: executeApiEndpoint?.vpcEndpointId,
    };
  }
}
