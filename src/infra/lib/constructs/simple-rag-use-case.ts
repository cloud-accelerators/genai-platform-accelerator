import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import * as cr from "aws-cdk-lib/custom-resources";
import * as iam from "aws-cdk-lib/aws-iam";
import { Construct } from "constructs";

/** Props for {@link SimpleRagUseCase}. */
export interface SimpleRagUseCaseProps {
  /** URL-safe slug — DynamoDB key and S3 document prefix. Immutable after creation. */
  useCaseId: string;
  /** Human-readable name shown in dashboards and the HITL review UI. */
  displayName: string;
  /** Short description of what this use case does. */
  description: string;
  /** Grouping category, e.g. "HR", "Legal", "Finance". */
  category?: string;
  /** OpenSearch / S3 Vectors index name. Defaults to useCaseId. */
  knowledgeIndexName?: string;
  /**
   * Store this use case's documents in a different backend from the deployment's
   * vectorStoreBackend. It must be one the deployment created: "s3vectors" when
   * the S3 Vectors bucket exists, "bedrock-kb" with a Knowledge Base
   * (enableBedrockKnowledgeBase). Defaults to the deployment's.
   */
  vectorStoreBackend?: "s3vectors" | "bedrock-kb";
  /** Chunking strategy at ingestion time. Defaults to "semantic". */
  chunkStrategy?: "fixed" | "semantic" | "hierarchical";
  /** Number of chunks retrieved per query. Defaults to 5. */
  ragTopK?: number;
  /**
   * Inline system prompt — used only when promptId is not set.
   * For production use cases prefer Bedrock Prompt Management (promptId).
   */
  systemPrompt?: string;
  /** Bedrock Prompt Management prompt ID. Takes precedence over systemPrompt. */
  promptId?: string;
  /** Bedrock Prompt Management prompt version. Defaults to "1". */
  promptVersion?: string;
  /**
   * "rag"       — every claim must trace back to retrieved chunks (default).
   *               Responses with no chunks score 1 and escalate to HITL.
   * "coherence" — quality/relevance check only; no chunk verification.
   *               Use when the model may legitimately draw on general knowledge.
   */
  judgeGroundingMode?: "rag" | "coherence";
  /** Score threshold 1–5. Below this value escalates to HITL. Defaults to 3. */
  judgeConfidenceThreshold?: number;
  /** Custom judge prompt ID from Bedrock Prompt Management. */
  judgePromptId?: string;
  /** Judge prompt version. Defaults to "1". */
  judgePromptVersion?: string;
  /** Whether to serve semantically-similar cached answers. Defaults to true. */
  enableSemanticCache?: boolean;
  /** Daily token budget for this use case across all users. */
  dailyTokenBudget?: number;
  /** Bedrock Guardrail ID to apply on every inference call. */
  guardrailId?: string;
  /**
   * Local directory of seed documents to upload to S3 on deploy.
   * Path should be relative to infra/ (e.g. "../seed-docs/hr-assistant").
   */
  seedDocumentsPath?: string;

  // ── Infrastructure references (pass from stack outputs) ────────────────────
  registryTable: dynamodb.ITable;
  knowledgeBucket: s3.IBucket;
}

/**
 * Registers a simple-rag use case in the Accelerator registry and
 * optionally seeds initial documents to S3.
 *
 * Documents are retrieved from Accelerator's own vector store: the deployment's
 * vectorStoreBackend, or the use case's own vectorStoreBackend when set.
 *
 * Usage:
 *   new SimpleRagUseCase(this, "HrAssistant", {
 *     useCaseId: "hr-assistant",
 *     displayName: "HR Policy Assistant",
 *     description: "Answers questions about HR policies and benefits",
 *     category: "HR",
 *     systemPrompt: "You are an HR assistant. Answer only from the provided documents.",
 *     judgeGroundingMode: "rag",
 *     registryTable: fo.useCaseRegistryTable,
 *     knowledgeBucket: fo.knowledgeBucket,
 *   });
 */
export class SimpleRagUseCase extends Construct {
  constructor(scope: Construct, id: string, props: SimpleRagUseCaseProps) {
    super(scope, id);

    const item: Record<string, object> = {
      useCaseId:                { S: props.useCaseId },
      displayName:              { S: props.displayName },
      description:              { S: props.description },
      category:                 { S: props.category ?? "" },
      runtime:                  { S: "simple-rag" },
      knowledgeIndexName:       { S: props.knowledgeIndexName ?? props.useCaseId },
      chunkStrategy:            { S: props.chunkStrategy ?? "semantic" },
      ragTopK:                  { N: String(props.ragTopK ?? 5) },
      judgeGroundingMode:       { S: props.judgeGroundingMode ?? "rag" },
      judgeConfidenceThreshold: { N: String(props.judgeConfidenceThreshold ?? 3) },
      enableSemanticCache:      { BOOL: props.enableSemanticCache ?? true },
      enableLlmJudge:           { BOOL: true },
      enableHitlEscalation:     { BOOL: true },
      active:                   { BOOL: true },
    };

    if (props.vectorStoreBackend) item["vectorStoreBackend"] = { S: props.vectorStoreBackend };
    if (props.systemPrompt)      item["systemPrompt"]      = { S: props.systemPrompt };
    if (props.promptId)          item["promptId"]          = { S: props.promptId };
    if (props.promptVersion)     item["promptVersion"]     = { S: props.promptVersion ?? "1" };
    if (props.judgePromptId)      item["judgePromptId"]      = { S: props.judgePromptId };
    if (props.judgePromptVersion) item["judgePromptVersion"] = { S: props.judgePromptVersion };
    if (props.guardrailId)        item["guardrailId"]        = { S: props.guardrailId };
    if (props.dailyTokenBudget)  item["dailyTokenBudget"]  = { N: String(props.dailyTokenBudget) };

    new cr.AwsCustomResource(this, "RegistryEntry", {
      resourceType: "Custom::AcceleratorUseCaseRegistry",
      onCreate: {
        service: "DynamoDB",
        action: "putItem",
        parameters: {
          TableName: props.registryTable.tableName,
          Item: item,
          // Only create if the item doesn't exist — prevents overwriting manual config changes.
          // Remove this expression if you want CDK to own the config fully.
          ConditionExpression: "attribute_not_exists(useCaseId)",
        },
        physicalResourceId: cr.PhysicalResourceId.of(`${props.useCaseId}-registry`),
        ignoreErrorCodesMatching: "ConditionalCheckFailedException",
      },
      onUpdate: {
        service: "DynamoDB",
        action: "putItem",
        parameters: {
          TableName: props.registryTable.tableName,
          Item: item,
        },
        physicalResourceId: cr.PhysicalResourceId.of(`${props.useCaseId}-registry`),
      },
      policy: cr.AwsCustomResourcePolicy.fromStatements([
        new iam.PolicyStatement({
          actions: ["dynamodb:PutItem"],
          resources: [props.registryTable.tableArn],
        }),
      ]),
    });

    // Upload seed documents to S3 on deploy so the ingestion Lambda processes them
    // automatically. Useful for getting a use case running immediately post-deploy.
    if (props.seedDocumentsPath) {
      new s3deploy.BucketDeployment(this, "SeedDocuments", {
        sources: [s3deploy.Source.asset(props.seedDocumentsPath)],
        destinationBucket: props.knowledgeBucket,
        destinationKeyPrefix: `documents/${props.useCaseId}/`,
        retainOnDelete: true,
      });
    }
  }
}
