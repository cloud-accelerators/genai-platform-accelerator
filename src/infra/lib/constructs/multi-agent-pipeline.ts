import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as cr from "aws-cdk-lib/custom-resources";
import * as iam from "aws-cdk-lib/aws-iam";
import { Construct } from "constructs";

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
export interface MultiAgentPipelineProps {
  /** URL-safe slug — DynamoDB key. Immutable after creation. */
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
   * "rag"       — every claim must trace back to retrieved chunks (default).
   * "coherence" — quality/relevance check only; no chunk verification.
   */
  judgeGroundingMode?: "rag" | "coherence";
  /** Score threshold 1–5. Below this value escalates to HITL. Defaults to 3. */
  judgeConfidenceThreshold?: number;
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
      judgeGroundingMode:       { S: props.judgeGroundingMode ?? "rag" },
      judgeConfidenceThreshold: { N: String(props.judgeConfidenceThreshold ?? 3) },
      enableLlmJudge:           { BOOL: true },
      enableHitlEscalation:     { BOOL: true },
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

    new cr.AwsCustomResource(this, "RegistryEntry", {
      resourceType: "Custom::AcceleratorUseCaseRegistry",
      onCreate: {
        service: "DynamoDB",
        action: "putItem",
        parameters: {
          TableName: props.registryTable.tableName,
          Item: item,
          // Only create if the item doesn't exist — prevents overwriting manual config changes.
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
