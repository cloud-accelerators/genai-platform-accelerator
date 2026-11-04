import * as cdk from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as logs from "aws-cdk-lib/aws-logs";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import { bedrockModelResources } from "../bedrock-iam";
import { partitionOf } from "../partition";
import { serviceCode } from "../service-code";
import { AcceleratorFunction } from "./accelerator-function";

/** Props for {@link StrandsUseCase}. */
export interface StrandsUseCaseProps {
  /** URL-safe slug — DynamoDB key and API query parameter. Immutable after creation. */
  useCaseId: string;
  /** Human-readable name shown in dashboards and the HITL review UI. */
  displayName: string;
  /** Short description of what this use case does. */
  description: string;
  /** Grouping category, e.g. "Research", "Finance", "Engineering". */
  category?: string;

  /**
   * Path to the agent Lambda source directory, relative to infra/.
   * Must contain src/handler.py and (if extra deps needed) requirements.txt.
   * Example: "../services/use-cases/research-assistant"
   */
  handlerPath: string;

  /**
   * Lambda handler entrypoint. Defaults to "src/handler.handler".
   * Only change if your handler file or function name differs.
   */
  handler?: string;

  /**
   * Extra environment variables injected into the Lambda alongside sharedEnv.
   * Use for agent-specific config: tool endpoints, topic constraints, etc.
   */
  environment?: Record<string, string>;

  /**
   * Additional IAM policy statements for this agent's Lambda role.
   * Use when the agent needs to call external services not covered by the
   * shared Lambda role (e.g. a specific DynamoDB table, an SNS topic).
   */
  additionalPolicies?: iam.PolicyStatement[];

  /**
   * "rag"       — judge verifies every claim against chunks the agent returned (default).
   *               The agent handler MUST populate RuntimeResult.chunks for this to work.
   *               If chunks is empty, the judge scores 1 → HITL.
   * "coherence" — judge checks quality/relevance only; no chunk verification.
   *               Use when the agent draws on general model knowledge intentionally.
   */
  judgeGroundingMode?: "rag" | "coherence";

  /** Score threshold 1–5. Below this value escalates to HITL. Defaults to 3. */
  judgeConfidenceThreshold?: number;

  /**
   * Bedrock Prompt Management prompt ID for the agent system prompt.
   * The Lambda reads this from useCaseConfig and calls resolve_prompt() to
   * fetch the versioned, variable-substituted prompt at runtime.
   * Takes precedence over any hardcoded system prompt in the Lambda code.
   */
  promptId?: string;
  /** Prompt version to use. Defaults to "1". */
  promptVersion?: string;

  /** Custom judge prompt ID from Bedrock Prompt Management. */
  judgePromptId?: string;
  /** Judge prompt version. Defaults to "1". */
  judgePromptVersion?: string;

  /** Enable semantic caching. Defaults to false for Strands agents. */
  enableSemanticCache?: boolean;

  /** Bedrock Guardrail ID to apply on every inference call. */
  guardrailId?: string;

  /** Daily token budget for this use case across all users. */
  dailyTokenBudget?: number;

  // ── Infrastructure references (pass from stack outputs) ────────────────────
  registryTable: dynamodb.ITable;
  powertoolsLayer: lambda.ILayerVersion;
  sharedUtilsLayer: lambda.ILayerVersion;
  vpc: ec2.IVpc;
  securityGroup: ec2.ISecurityGroup;
  /** Shared environment variables — pass orchestrationOutputs.sharedEnv. */
  sharedEnv: Record<string, string>;
}

/**
 * Creates a Strands agent Lambda and registers it in the Accelerator use-case registry.
 *
 * The Lambda handler must return the standard RuntimeResult shape:
 *   { answer: str, sources: list[str], chunks: list[dict], inputTokens: int, outputTokens: int }
 *
 * For RAG-grounded use cases, populate `chunks` with the retrieved texts.
 * The LLM-as-Judge uses these to verify grounding. If chunks is empty and
 * judgeGroundingMode is "rag", the judge scores 1 and escalates to HITL.
 *
 * The agent runs asynchronously via Step Functions. Clients receive HTTP 202
 * immediately and poll GET /query/{requestId} for the result.
 *
 * Usage:
 *   const research = new StrandsUseCase(this, "ResearchAssistant", {
 *     useCaseId: "research-assistant",
 *     displayName: "Research Assistant",
 *     description: "Synthesises answers from multiple knowledge base sources",
 *     category: "Research",
 *     handlerPath: "../services/use-cases/research-assistant",
 *     judgeGroundingMode: "rag",
 *     registryTable: fo.useCaseRegistryTable,
 *     powertoolsLayer, sharedUtilsLayer: sharedUtilsLayer(this),
 *     vpc: fo.vpc, securityGroup: fo.lambdaSg,
 *     sharedEnv: orchestrationOutputs.sharedEnv,
 *   });
 */
export class StrandsUseCase extends Construct {
  /** The deployed Lambda function — use for cross-stack references. */
  public readonly lambdaFunction: lambda.Function;

  constructor(scope: Construct, id: string, props: StrandsUseCaseProps) {
    super(scope, id);

    const fnName = `accelerator-strands-${props.useCaseId}`;

    this.lambdaFunction = new AcceleratorFunction(this, "AgentFn", {
      functionName: fnName,
      runtime:      lambda.Runtime.PYTHON_3_12,
      handler:      props.handler ?? "src/handler.handler",
      code: serviceCode(props.handlerPath, {
        bundling: {
          image: lambda.Runtime.PYTHON_3_12.bundlingImage,
          command: ["bash", "-c",
            // Install deps from requirements.txt if present; always copy source
            "[ -f requirements.txt ] && pip install -r requirements.txt -t /asset-output --quiet; cp -au . /asset-output",
          ],
        },
      }),
      timeout:      cdk.Duration.minutes(15),
      memorySize:   1024,
      architecture: lambda.Architecture.ARM_64,
      logGroupRetention: logs.RetentionDays.ONE_YEAR,
      vpc:          props.vpc,
      vpcSubnets:   { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
      securityGroups: [props.securityGroup],
      layers:       [props.powertoolsLayer, props.sharedUtilsLayer],
      environment:  {
        ...props.sharedEnv,
        POWERTOOLS_SERVICE_NAME: fnName,
        ...props.environment,
      },
    });

    // Every Strands agent calls the model (Strands streams, so it needs both
    // actions) and searches the knowledge base through inbound-rag
    const stack = cdk.Stack.of(this);
    this.lambdaFunction.addToRolePolicy(new iam.PolicyStatement({
      actions:   ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      resources: bedrockModelResources(stack),
    }));
    // The adapter passes the platform guardrail for the agent to apply
    this.lambdaFunction.addToRolePolicy(new iam.PolicyStatement({
      actions:   ["bedrock:ApplyGuardrail"],
      resources: [`arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:guardrail/*`],
    }));
    this.lambdaFunction.addToRolePolicy(new iam.PolicyStatement({
      actions:   ["lambda:InvokeFunction"],
      resources: [`arn:${partitionOf(stack)}:lambda:${stack.region}:${stack.account}:function:accelerator-inbound-rag`],
    }));

    // Apply agent-specific IAM policies to the auto-created role
    if (props.additionalPolicies) {
      for (const statement of props.additionalPolicies) {
        this.lambdaFunction.addToRolePolicy(statement);
      }
    }

    // ── Register in Accelerator use-case registry ──────────────────────────────
    const item: Record<string, object> = {
      useCaseId:                  { S: props.useCaseId },
      displayName:                { S: props.displayName },
      description:                { S: props.description },
      category:                   { S: props.category ?? "" },
      runtime:                    { S: "strands" },
      strandsAgentFunctionName:   { S: fnName },
      judgeGroundingMode:         { S: props.judgeGroundingMode ?? "rag" },
      judgeConfidenceThreshold:   { N: String(props.judgeConfidenceThreshold ?? 3) },
      enableSemanticCache:        { BOOL: props.enableSemanticCache ?? false },
      enableLlmJudge:             { BOOL: true },
      enableHitlEscalation:       { BOOL: true },
      active:                     { BOOL: true },
    };

    if (props.promptId)           item["promptId"]           = { S: props.promptId };
    if (props.promptVersion)      item["promptVersion"]      = { S: props.promptVersion ?? "1" };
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
