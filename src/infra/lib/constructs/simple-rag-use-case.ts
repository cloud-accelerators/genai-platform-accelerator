import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as s3 from "aws-cdk-lib/aws-s3";
import { SeedDocuments } from "./seed-documents";
import { Construct } from "constructs";
import { checkSettingMaximums } from "../config";
import {
  accessAttributes, JudgeGroundingMode, listingAttributes, registerUseCase, UseCaseAccessProps, UseCaseListingProps,
} from "./use-case-registry-entry";

/** Props for {@link SimpleRagUseCase}. */
export interface SimpleRagUseCaseProps extends UseCaseListingProps, UseCaseAccessProps {
  /**
   * The use case's ID: 3-63 lowercase letters, numbers or hyphens, such as `hr-assistant`.
   * Used in requests, as its documents' folder and as its default knowledge index. Can't change.
   */
  useCaseId: string;
  /** Human-readable name shown in dashboards and the HITL review UI. */
  displayName: string;
  /** Short description of what this use case does. */
  description: string;
  /** Grouping category, e.g. "HR", "Legal", "Finance". */
  category?: string;
  /** Index the use case's documents are stored in and searched. Defaults to useCaseId. */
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
  /** Number of chunks retrieved per query, 1–50. If left out, 5 is saved, not the deployment's value. */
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
   * The use case's own model, instead of the deployment's: a model or inference
   * profile ID, or one of the deployment's prompt routers as `prompt-router:<name>`.
   * Written to the registry as it is, so it must be one the deployment allows.
   */
  modelId?: string;
  /** The plain model tried when the use case's model fails, instead of the deployment's (or its router's). */
  fallbackModelId?: string;
  /** How strictly the judge checks answers. Defaults to "grounded". */
  judgeGroundingMode?: JudgeGroundingMode;
  /** Score threshold 1–6. Below this value escalates to HITL; 6 escalates every answer. Defaults to 3. */
  judgeConfidenceThreshold?: number;
  /** Run the LLM-as-Judge on the answers. Defaults to true. */
  enableLlmJudge?: boolean;
  /**
   * Send answers the judge scores below the confidence threshold to human review.
   * Defaults to true. When off, they're delivered anyway, with their score. Turning it
   * off for the deployment turns it off for every use case, whatever this says.
   */
  enableHitlEscalation?: boolean;
  /** Custom judge prompt ID from Bedrock Prompt Management. */
  judgePromptId?: string;
  /** Judge prompt version. Defaults to "1". */
  judgePromptVersion?: string;
  /** Whether to serve semantically-similar cached answers. Defaults to true. */
  enableSemanticCache?: boolean;
  /**
   * Rerank each search's passages with the deployment's rerankModelId. Left out, the
   * use case follows the deployment: on when it has a rerank model. False turns it off
   * for this use case; true can't turn it on for a deployment without one.
   */
  enableReranking?: boolean;
  /**
   * Stream answers over the WebSocket as they're written. Defaults to false. Has no
   * effect while the judge and human review are both on, as they are by default, so
   * an answer that could be sent for review is never streamed.
   */
  enableStreaming?: boolean;
  /** Daily token budget for this use case across all users. */
  dailyTokenBudget?: number;
  /** Bedrock Guardrail ID to apply on every inference call. */
  guardrailId?: string;
  /**
   * Check its documents' passages for prompt attacks, and leave
   * out any that fail. Defaults to false.
   */
  enableContentCheck?: boolean;
  /**
   * Local directory of seed documents to upload to `documents/<useCaseId>/` on
   * deploy, relative to `src/infra` (e.g. "../seed-docs/hr-assistant"). Files
   * added to the folder some other way are never deleted ({@link SeedDocuments}).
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
 *     judgeGroundingMode: "grounded",
 *     registryTable: fo.useCaseRegistryTable,
 *     knowledgeBucket: fo.knowledgeBucket,
 *   });
 */
export class SimpleRagUseCase extends Construct {
  constructor(scope: Construct, id: string, props: SimpleRagUseCaseProps) {
    super(scope, id);
    checkSettingMaximums({ ragTopK: props.ragTopK });

    const item: Record<string, object> = {
      useCaseId:                { S: props.useCaseId },
      displayName:              { S: props.displayName },
      description:              { S: props.description },
      category:                 { S: props.category ?? "" },
      runtime:                  { S: "simple-rag" },
      knowledgeIndexName:       { S: props.knowledgeIndexName ?? props.useCaseId },
      chunkStrategy:            { S: props.chunkStrategy ?? "semantic" },
      ragTopK:                  { N: String(props.ragTopK ?? 5) },
      judgeGroundingMode:       { S: props.judgeGroundingMode ?? "grounded" },
      judgeConfidenceThreshold: { N: String(props.judgeConfidenceThreshold ?? 3) },
      enableSemanticCache:      { BOOL: props.enableSemanticCache ?? true },
      enableLlmJudge:           { BOOL: props.enableLlmJudge ?? true },
      enableHitlEscalation:     { BOOL: props.enableHitlEscalation ?? true },
      active:                   { BOOL: true },
    };

    if (props.vectorStoreBackend) item["vectorStoreBackend"] = { S: props.vectorStoreBackend };
    if (props.systemPrompt)      item["systemPrompt"]      = { S: props.systemPrompt };
    if (props.promptId)          item["promptId"]          = { S: props.promptId };
    if (props.promptVersion)     item["promptVersion"]     = { S: props.promptVersion ?? "1" };
    if (props.modelId)           item["modelId"]           = { S: props.modelId };
    if (props.fallbackModelId)   item["fallbackModelId"]   = { S: props.fallbackModelId };
    if (props.judgePromptId)      item["judgePromptId"]      = { S: props.judgePromptId };
    if (props.judgePromptVersion) item["judgePromptVersion"] = { S: props.judgePromptVersion };
    if (props.guardrailId)        item["guardrailId"]        = { S: props.guardrailId };
    if (props.enableContentCheck !== undefined) item["enableContentCheck"] = { BOOL: props.enableContentCheck };
    if (props.enableStreaming !== undefined) item["enableStreaming"] = { BOOL: props.enableStreaming };
    if (props.enableReranking !== undefined) item["enableReranking"] = { BOOL: props.enableReranking };
    if (props.dailyTokenBudget)  item["dailyTokenBudget"]  = { N: String(props.dailyTokenBudget) };

    Object.assign(item, listingAttributes(props.useCaseId, props));
    Object.assign(item, accessAttributes(props.useCaseId, props));
    registerUseCase(this, props.registryTable, props.useCaseId, item);

    // Upload seed documents to S3 on deploy so the ingestion Lambda processes them
    // automatically. Useful for getting a use case running immediately post-deploy.
    if (props.seedDocumentsPath) {
      new SeedDocuments(this, "SeedDocuments", {
        knowledgeBucket: props.knowledgeBucket,
        useCaseId:       props.useCaseId,
        path:            props.seedDocumentsPath,
      });
    }
  }
}
