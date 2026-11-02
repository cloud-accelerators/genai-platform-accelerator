import * as cdk from "aws-cdk-lib";
import { partitionOf } from "../partition";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as iam from "aws-cdk-lib/aws-iam";
import * as bedrock from "aws-cdk-lib/aws-bedrock";
import * as s3vectors from "aws-cdk-lib/aws-s3vectors";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import { bedrockModelResources } from "../bedrock-iam";

/** Props for {@link BedrockAgentUseCase}. */
export interface BedrockAgentUseCaseProps {
  /** URL-safe slug — DynamoDB key and API query parameter. Immutable after creation. */
  useCaseId: string;
  /** Human-readable name shown in dashboards and the HITL review UI. */
  displayName: string;
  /** Short description of what this use case does. */
  description: string;
  /** Grouping category, e.g. "IT", "Legal", "Finance". */
  category?: string;

  /**
   * Instructions given to the Bedrock Agent — its persona, workflow, and constraints.
   *
   * For RAG-only enforcement (judgeGroundingMode: "rag"), include an explicit instruction:
   *   "You MUST answer only using the knowledge base. Do not use general knowledge."
   *
   * For multi-step workflows, describe the action groups and their sequence here.
   */
  agentInstruction: string;

  /**
   * Foundation model (or cross-Region inference profile ID) the agent uses for
   * reasoning. Independent of bedrockModelId — bedrock-agent manages its own model.
   * Defaults to Claude Sonnet 4.6 via the EU inference profile.
   */
  foundationModelId?: string;

  /**
   * Embedding model for the agent's knowledge base. Pass config.embeddingModelId
   * so it matches the rest of the platform. Changing it on an existing knowledge
   * base requires a new vector index — a model with different dimensions can't
   * reuse the old one. Defaults to Titan Text Embeddings V2.
   */
  embeddingModelId?: string;

  /**
   * Vector dimension of the S3 Vectors index. Must match the embedding model's
   * output — 1024 for Titan Text Embeddings V2 (the default), 1536 for Titan G1.
   * Only used with s3VectorBucketArn.
   */
  embeddingDimensions?: number;

  /**
   * Pass an existing Bedrock Knowledge Base ID to reuse it rather than creating a new one.
   * Use this when the KB is managed outside CDK or shared across use cases.
   * When set, knowledgeBaseDescription, s3VectorBucketArn and openSearchCollectionArn are ignored.
   */
  existingKnowledgeBaseId?: string;

  /** Description for the new knowledge base (used when existingKnowledgeBaseId is not set). */
  knowledgeBaseDescription?: string;

  /**
   * "rag"       — judge verifies every claim against retrieved KB chunks (default).
   *               Responses where the agent answers from memory (no chunks) score 1 → HITL.
   * "coherence" — judge checks quality/relevance only; no chunk verification.
   *               Use when the agent may legitimately draw on general knowledge.
   */
  judgeGroundingMode?: "rag" | "coherence";

  /** Score threshold 1–5. Below this value escalates to HITL. Defaults to 3. */
  judgeConfidenceThreshold?: number;

  /** Custom judge prompt ID from Bedrock Prompt Management. */
  judgePromptId?: string;
  /** Judge prompt version. Defaults to "1". */
  judgePromptVersion?: string;

  /**
   * Enable semantic caching. Defaults to false for Bedrock Agents.
   * Disable for agents that perform write operations (ticket creation, approvals)
   * — replaying a cached action-triggering response would re-execute the action.
   */
  enableSemanticCache?: boolean;

  /** Bedrock Guardrail ID to apply on every inference call. */
  guardrailId?: string;

  /** Daily token budget for this use case across all users. */
  dailyTokenBudget?: number;

  // ── Infrastructure references (pass from stack outputs) ────────────────────
  registryTable: dynamodb.ITable;
  knowledgeBucket: s3.IBucket;
  /**
   * Where the new knowledge base stores its vectors — pass one of these when
   * existingKnowledgeBaseId is not set. Pass fo.s3VectorBucketArn and
   * fo.openSearchCollectionArn and whichever the deployment's vectorStoreBackend
   * created is used (S3 Vectors if both are set).
   */
  s3VectorBucketArn?: string;
  /** OpenSearch Serverless collection ARN — see s3VectorBucketArn. */
  openSearchCollectionArn?: string;
}

/**
 * Creates a Bedrock Agent with an optional knowledge base and registers
 * it in the Accelerator use-case registry.
 *
 * The agent runs asynchronously via Step Functions. Clients receive HTTP 202
 * immediately and poll GET /query/{requestId} for the result.
 *
 * Usage:
 *   const itDesk = new BedrockAgentUseCase(this, "ItServiceDesk", {
 *     useCaseId: "it-service-desk",
 *     displayName: "IT Service Desk",
 *     description: "Raises tickets and answers IT questions using the IT knowledge base",
 *     category: "IT",
 *     agentInstruction: `You are an IT service desk assistant.
 * You MUST answer using only the IT knowledge base. Do not use general knowledge.
 * If the answer is not in the knowledge base, tell the user you will raise a ticket.`,
 *     judgeGroundingMode: "rag",
 *     registryTable: fo.useCaseRegistryTable,
 *     knowledgeBucket: fo.knowledgeBucket,
 *     s3VectorBucketArn: fo.s3VectorBucketArn,
 *     openSearchCollectionArn: fo.openSearchCollectionArn,
 *   });
 *
 *   // Access the created agent IDs for cross-stack references:
 *   console.log(itDesk.agentId, itDesk.agentAliasId);
 */
export class BedrockAgentUseCase extends Construct {
  /** The Bedrock Agent ID — AWS-assigned GUID, separate from useCaseId. */
  public readonly agentId: string;
  /** The PROD alias ID — point this at a specific version when promoting. */
  public readonly agentAliasId: string;

  constructor(scope: Construct, id: string, props: BedrockAgentUseCaseProps) {
    super(scope, id);

    const stack = cdk.Stack.of(this);
    const fmId  = props.foundationModelId ?? "eu.anthropic.claude-sonnet-4-6";
    const embeddingModelId  = props.embeddingModelId ?? "amazon.titan-embed-text-v2:0";
    const embeddingModelArn = `arn:${partitionOf(stack)}:bedrock:${stack.region}::foundation-model/${embeddingModelId}`;

    // ── IAM role for the Bedrock Agent service ──────────────────────────────
    // Bedrock requires a role with a trust policy scoped to this account and agent ARN.
    const agentRole = new iam.Role(this, "AgentRole", {
      roleName: `AmazonBedrockExecutionRoleForAgents-${props.useCaseId}`,
      assumedBy: new iam.ServicePrincipal("bedrock.amazonaws.com", {
        conditions: {
          StringEquals: { "aws:SourceAccount": stack.account },
          ArnLike: {
            "aws:SourceArn": `arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:agent/*`,
          },
        },
      }),
    });

    // fmId may be an inference profile ID, so the agent needs the profile and
    // the model in each destination Region (see bedrock-iam.ts).
    agentRole.addToPolicy(new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: ["bedrock:InvokeModel", "bedrock:GetInferenceProfile"],
      resources: bedrockModelResources(stack),
    }));

    // ── Knowledge base ───────────────────────────────────────────────────────
    let knowledgeBaseId: string;

    if (props.existingKnowledgeBaseId) {
      knowledgeBaseId = props.existingKnowledgeBaseId;
      agentRole.addToPolicy(new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ["bedrock:Retrieve"],
        resources: [
          `arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:knowledge-base/${knowledgeBaseId}`,
        ],
      }));
    } else {
      if (!props.s3VectorBucketArn && !props.openSearchCollectionArn) {
        throw new Error(
          `BedrockAgentUseCase "${props.useCaseId}": pass s3VectorBucketArn or ` +
          `openSearchCollectionArn when existingKnowledgeBaseId is not set.`
        );
      }

      // IAM role for the knowledge base to access S3 and embed documents
      const kbRole = new iam.Role(this, "KbRole", {
        roleName: `AmazonBedrockExecutionRoleForKB-${props.useCaseId}`,
        assumedBy: new iam.ServicePrincipal("bedrock.amazonaws.com", {
          conditions: {
            StringEquals: { "aws:SourceAccount": stack.account },
          },
        }),
      });

      props.knowledgeBucket.grantRead(kbRole);

      // Each agent gets its own index within the shared vector store, separate
      // from the Accelerator's own indexes, so use cases don't cross-contaminate.
      const vectorIndexName = `${props.useCaseId}-bedrock-kb`;
      let storageConfiguration: bedrock.CfnKnowledgeBase.StorageConfigurationProperty;

      if (props.s3VectorBucketArn) {
        // S3 Vectors (the default backend). Unlike OpenSearch, the index must
        // exist before the knowledge base, so CDK creates it here.
        const vectorIndex = new s3vectors.CfnIndex(this, "VectorIndex", {
          vectorBucketArn: props.s3VectorBucketArn,
          indexName:       vectorIndexName,
          dataType:        "float32",
          dimension:       props.embeddingDimensions ?? 1024,
          distanceMetric:  "cosine",
          metadataConfiguration: {
            // Bedrock stores chunk text and its own metadata under these keys.
            // S3 Vectors caps filterable metadata per vector, so they must be
            // non-filterable or ingestion fails.
            nonFilterableMetadataKeys: ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"],
          },
        });
        kbRole.addToPolicy(new iam.PolicyStatement({
          effect: iam.Effect.ALLOW,
          actions: ["bedrock:InvokeModel"],
          resources: [embeddingModelArn],
        }));
        kbRole.addToPolicy(new iam.PolicyStatement({
          effect: iam.Effect.ALLOW,
          actions: [
            "s3vectors:PutVectors",
            "s3vectors:GetVectors",
            "s3vectors:DeleteVectors",
            "s3vectors:QueryVectors",
            "s3vectors:GetIndex",
          ],
          resources: [vectorIndex.attrIndexArn],
        }));
        storageConfiguration = {
          type: "S3_VECTORS",
          s3VectorsConfiguration: {
            vectorBucketArn: props.s3VectorBucketArn,
            indexArn:        vectorIndex.attrIndexArn,
          },
        };
      } else {
        kbRole.addToPolicy(new iam.PolicyStatement({
          effect: iam.Effect.ALLOW,
          actions: [
            "bedrock:InvokeModel",
            "aoss:APIAccessAll",
          ],
          resources: [
            embeddingModelArn,
            props.openSearchCollectionArn!,
          ],
        }));
        storageConfiguration = {
          type: "OPENSEARCH_SERVERLESS",
          opensearchServerlessConfiguration: {
            collectionArn: props.openSearchCollectionArn!,
            vectorIndexName,
            fieldMapping: {
              vectorField: "bedrock-knowledge-base-default-vector",
              textField:   "AMAZON_BEDROCK_TEXT_CHUNK",
              metadataField: "AMAZON_BEDROCK_METADATA",
            },
          },
        };
      }

      const kb = new bedrock.CfnKnowledgeBase(this, "KnowledgeBase", {
        name: `accelerator-${props.useCaseId}-kb`,
        description: props.knowledgeBaseDescription ?? props.description,
        roleArn: kbRole.roleArn,
        knowledgeBaseConfiguration: {
          type: "VECTOR",
          vectorKnowledgeBaseConfiguration: {
            embeddingModelArn,
          },
        },
        storageConfiguration,
      });
      // Bedrock checks the role can reach the vector store when it creates the
      // knowledge base, so the role's policy must be attached first.
      kb.node.addDependency(kbRole);

      // S3 data source — ingests documents under documents/{useCaseId}/
      new bedrock.CfnDataSource(this, "DataSource", {
        knowledgeBaseId: kb.attrKnowledgeBaseId,
        name: `accelerator-${props.useCaseId}-docs`,
        dataSourceConfiguration: {
          type: "S3",
          s3Configuration: {
            bucketArn: props.knowledgeBucket.bucketArn,
            inclusionPrefixes: [`documents/${props.useCaseId}/`],
          },
        },
        vectorIngestionConfiguration: {
          chunkingConfiguration: {
            chunkingStrategy: "SEMANTIC",
            semanticChunkingConfiguration: {
              maxTokens: 300,
              bufferSize: 0,
              breakpointPercentileThreshold: 95,
            },
          },
        },
      });

      agentRole.addToPolicy(new iam.PolicyStatement({
        effect: iam.Effect.ALLOW,
        actions: ["bedrock:Retrieve"],
        resources: [kb.attrKnowledgeBaseArn],
      }));

      knowledgeBaseId = kb.attrKnowledgeBaseId;
    }

    // ── Bedrock Agent ────────────────────────────────────────────────────────
    const guardrailConfig = props.guardrailId
      ? { guardrailIdentifier: props.guardrailId, guardrailVersion: "DRAFT" }
      : undefined;

    const agent = new bedrock.CfnAgent(this, "Agent", {
      agentName:              `accelerator-${props.useCaseId}`,
      description:            props.description,
      agentResourceRoleArn:   agentRole.roleArn,
      foundationModel:        fmId,
      instruction:            props.agentInstruction,
      idleSessionTtlInSeconds: 1800,
      autoPrepare:            true,
      guardrailConfiguration: guardrailConfig,
      knowledgeBases: [{
        knowledgeBaseId,
        description: props.knowledgeBaseDescription ?? `Knowledge base for ${props.displayName}`,
        knowledgeBaseState: "ENABLED",
      }],
    });

    // ── PROD alias ───────────────────────────────────────────────────────────
    // Initially points to DRAFT. Promote to a specific published version by
    // updating routingConfiguration to reference a version number.
    // See the README "Updating and versioning agents" section.
    const agentAlias = new bedrock.CfnAgentAlias(this, "ProdAlias", {
      agentId:          agent.attrAgentId,
      agentAliasName:   "PROD",
      description:      `Production alias for ${props.displayName}`,
    });
    agentAlias.addResourceDependency(agent);

    this.agentId      = agent.attrAgentId;
    this.agentAliasId = agentAlias.attrAgentAliasId;

    // ── Register in Accelerator use-case registry ──────────────────────────────
    const item: Record<string, object> = {
      useCaseId:                { S: props.useCaseId },
      displayName:              { S: props.displayName },
      description:              { S: props.description },
      category:                 { S: props.category ?? "" },
      runtime:                  { S: "bedrock-agent" },
      bedrockAgentId:           { S: agent.attrAgentId },
      bedrockAgentAliasId:      { S: agentAlias.attrAgentAliasId },
      judgeGroundingMode:       { S: props.judgeGroundingMode ?? "rag" },
      judgeConfidenceThreshold: { N: String(props.judgeConfidenceThreshold ?? 3) },
      enableSemanticCache:      { BOOL: props.enableSemanticCache ?? false },
      enableLlmJudge:           { BOOL: true },
      enableHitlEscalation:     { BOOL: true },
      active:                   { BOOL: true },
    };

    if (props.judgePromptId)      item["judgePromptId"]      = { S: props.judgePromptId };
    if (props.judgePromptVersion) item["judgePromptVersion"] = { S: props.judgePromptVersion };
    if (props.guardrailId)        item["guardrailId"]        = { S: props.guardrailId };
    if (props.dailyTokenBudget)   item["dailyTokenBudget"]   = { N: String(props.dailyTokenBudget) };

    new cr.AwsCustomResource(this, "RegistryEntry", {
      resourceType: "Custom::AcceleratorUseCaseRegistry",
      onCreate: {
        service: "DynamoDB",
        action: "putItem",
        parameters: {
          TableName: props.registryTable.tableName,
          Item: item,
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
  }
}
