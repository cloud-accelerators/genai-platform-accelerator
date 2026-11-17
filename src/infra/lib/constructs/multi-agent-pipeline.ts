import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import { Construct } from "constructs";
import {
  accessAttributes, JudgeGroundingMode, listingAttributes, registerUseCase, UseCaseAccessProps, UseCaseListingProps,
} from "./use-case-registry-entry";

/** One step of a {@link MultiAgentPipeline}. */
export interface PipelineStep {
  /** Unique identifier for this step within the pipeline. */
  stepId: string;
  /** Use case ID to invoke for this step — must exist in the registry. */
  useCaseId: string;
  /** Human-readable description of what this step does. */
  description: string;
}

/** Props for {@link MultiAgentPipeline}. */
export interface MultiAgentPipelineProps extends UseCaseListingProps, UseCaseAccessProps {
  /**
   * The use case's ID: 3-63 lowercase letters, numbers or hyphens, such as `hr-assistant`.
   * Used in requests, as its documents' folder and as its default knowledge index. Can't change.
   */
  useCaseId: string;
  /** Human-readable name shown in dashboards. */
  displayName: string;
  /** Short description of the overall pipeline purpose. */
  description: string;
  /** Grouping category, e.g. "Research", "Legal", "Finance". */
  category?: string;
  /** Ordered sequence of steps to execute. No nested pipelines allowed. */
  pipeline: PipelineStep[];
  /**
   * How strictly the judge checks the pipeline's final answer, against the
   * chunks every step retrieved. Defaults to "grounded".
   */
  judgeGroundingMode?: JudgeGroundingMode;
  /** Score threshold 1–6. Below this value escalates to HITL; 6 escalates every answer. Defaults to 3. */
  judgeConfidenceThreshold?: number;
  /**
   * Run the LLM-as-Judge on the pipeline's final answer. Defaults to true. The steps' own
   * judge settings don't apply inside the pipeline. Turn it off when a step is an agent
   * that uses more than its knowledge base: the judge only sees the chunks the steps
   * retrieved, so it would score that agent's facts as unsupported.
   */
  enableLlmJudge?: boolean;
  /**
   * Send answers the judge scores below the confidence threshold to human review.
   * Defaults to true. When off, they're delivered anyway, with their score. Turning it
   * off for the deployment turns it off for every use case, whatever this says.
   */
  enableHitlEscalation?: boolean;
  /**
   * Answer repeat questions from the semantic cache, skipping every step. Defaults to true.
   * Turn it off when a step's answers depend on tool calls, live data or memory.
   */
  enableSemanticCache?: boolean;
  /** Custom judge prompt ID from Bedrock Prompt Management. */
  judgePromptId?: string;
  /** Judge prompt version. Defaults to "1". */
  judgePromptVersion?: string;
  /** Bedrock Guardrail ID to apply on every inference call. */
  guardrailId?: string;
  /** Daily token budget for this pipeline across all users. */
  dailyTokenBudget?: number;

  // ── Infrastructure reference ───────────────────────────────────────────────
  registryTable: dynamodb.ITable;
}

/**
 * Registers a multi-agent pipeline use case in the Accelerator registry.
 *
 * Each pipeline step invokes a separate use case in sequence, passing the
 * previous step's answer as context for the next. The pipeline-executor
 * Lambda handles orchestration at runtime.
 *
 * Usage:
 *   new MultiAgentPipeline(this, "ResearchSummaryPipeline", {
 *     useCaseId:   "research-and-summarise",
 *     displayName: "Research and Summarise",
 *     description: "Researches a topic and produces an executive summary",
 *     pipeline: [
 *       { stepId: "research",  useCaseId: "research-assistant", description: "Find relevant information" },
 *       { stepId: "summarise", useCaseId: "hr-assistant",       description: "Write executive summary" },
 *     ],
 *     registryTable: fo.useCaseRegistryTable,
 *   });
 */
export class MultiAgentPipeline extends Construct {
  constructor(scope: Construct, id: string, props: MultiAgentPipelineProps) {
    super(scope, id);

    const item: Record<string, object> = {
      useCaseId:                { S: props.useCaseId },
      displayName:              { S: props.displayName },
      description:              { S: props.description },
      category:                 { S: props.category ?? "" },
      runtime:                  { S: "pipeline" },
      judgeGroundingMode:       { S: props.judgeGroundingMode ?? "grounded" },
      judgeConfidenceThreshold: { N: String(props.judgeConfidenceThreshold ?? 3) },
      enableLlmJudge:           { BOOL: props.enableLlmJudge ?? true },
      enableHitlEscalation:     { BOOL: props.enableHitlEscalation ?? true },
      enableSemanticCache:      { BOOL: props.enableSemanticCache ?? true },
      active:                   { BOOL: true },
      pipeline: {
        L: props.pipeline.map(step => ({
          M: {
            stepId:      { S: step.stepId },
            useCaseId:   { S: step.useCaseId },
            description: { S: step.description },
          },
        })),
      },
    };

    if (props.judgePromptId)      item["judgePromptId"]      = { S: props.judgePromptId };
    if (props.judgePromptVersion) item["judgePromptVersion"] = { S: props.judgePromptVersion };
    if (props.guardrailId)        item["guardrailId"]        = { S: props.guardrailId };
    if (props.dailyTokenBudget) item["dailyTokenBudget"] = { N: String(props.dailyTokenBudget) };

    Object.assign(item, listingAttributes(props.useCaseId, props));
    Object.assign(item, accessAttributes(props.useCaseId, props));
    registerUseCase(this, props.registryTable, props.useCaseId, item);
  }
}
