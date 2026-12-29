import * as cdk from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import { Construct } from "constructs";
import {
  accessAttributes, JudgeGroundingMode, listingAttributes, registerUseCase, toolAttributes, UseCaseAccessProps,
  UseCaseListingProps,
} from "./use-case-registry-entry";
import { bedrockModelResources } from "../bedrock-iam";
import { AGENT_FUNCTION_INFIX } from "../invoke-iam";
import { partitionOf } from "../partition";
import { serviceCode } from "../service-code";
import { AcceleratorFunction } from "./accelerator-function";
import { METRICS_SERVICE } from "../metrics";
import { lambdaNetwork } from "../lambda-network";

/**
 * The tag that marks an agent Lambda, so the registry offers it in the admin
 * console. StrandsUseCase sets it; tag your own agent Lambdas the same.
 */
export const AGENT_TAG_KEY = "AcceleratorRole";
/** The value of {@link AGENT_TAG_KEY} on an agent Lambda. */
export const AGENT_TAG_VALUE = "agent";

/** Props for {@link StrandsUseCase}. */
export interface StrandsUseCaseProps extends UseCaseListingProps, UseCaseAccessProps {
  /**
   * The use case's ID: 3-63 lowercase letters, numbers or hyphens, such as `hr-assistant`.
   * Used in requests, as its documents' folder and as its default knowledge index. Can't change.
   */
  useCaseId: string;
  /** Human-readable name shown in dashboards and the HITL review UI. */
  displayName: string;
  /** Short description of what this use case does. */
  description: string;
  /** Grouping category, e.g. "Research", "Finance", "Engineering". */
  category?: string;

  /**
   * Path to the agent Lambda source directory, relative to infra/, for an agent with
   * its own Lambda. Must contain src/handler.py and (if extra deps needed) requirements.txt.
   * Example: "../services/use-cases/research-assistant". Leave out to run the agent in the
   * platform's shared AgentCore Runtime container, with `systemPrompt` as its instructions.
   */
  handlerPath?: string;

  /**
   * The agent's instructions when it runs in the shared AgentCore Runtime container (no
   * `handlerPath`). An agent with its own Lambda sets its instructions in its code.
   */
  systemPrompt?: string;

  /**
   * The tools the agent may use when it runs in the shared AgentCore Runtime container:
   * `"gateway:<target name>"` for an AgentCore Gateway target's tools and
   * `"mcp:<server name>"` for a server in `mcpServers`, `["*"]` for every tool, or `[]`
   * for none. Required without `handlerPath`; an agent with its own Lambda has the tools
   * in its code. `search_knowledge_base` is always given.
   */
  allowedTools?: string[];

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
   * How strictly the judge checks answers. Defaults to "grounded", which needs
   * the agent handler to return the chunks it retrieved in RuntimeResult.chunks.
   */
  judgeGroundingMode?: JudgeGroundingMode;

  /**
   * Index the agent's documents go to and its search reads, passed to the agent in
   * useCaseConfig. Documents uploaded under documents/{useCaseId}/ are ingested into it.
   * Defaults to the useCaseId, so the use case has an index of its own.
   */
  knowledgeIndexName?: string;

  /** Score threshold 1–6. Below this value escalates to HITL; 6 escalates every answer. Defaults to 3. */
  judgeConfidenceThreshold?: number;

  /**
   * Run the LLM-as-Judge on the agent's answers. Defaults to true. Turn it off for an
   * agent whose answers don't come from the knowledge base: the judge only sees what its
   * knowledge base search returned, so it would score them as unsupported.
   */
  enableLlmJudge?: boolean;
  /**
   * Send answers the judge scores below the confidence threshold to human review.
   * Defaults to true. When off, they're delivered anyway, with their score. Turning it
   * off for the deployment turns it off for every use case, whatever this says.
   */
  enableHitlEscalation?: boolean;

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
  /**
   * Check its documents' passages and its tools' results for prompt attacks, and leave
   * out any that fail. Defaults to false.
   * An agent Lambda's own code must pass the setting to its searches and check its tools itself.
   */
  enableContentCheck?: boolean;

  /** Daily token budget for this use case across all users. */
  dailyTokenBudget?: number;

  // ── Infrastructure references (pass from stack outputs) ────────────────────
  registryTable: dynamodb.ITable;
  /** Powertools layer for the agent's own Lambda; required with `handlerPath`. */
  powertoolsLayer?: lambda.ILayerVersion;
  /** Shared utils layer for the agent's own Lambda; required with `handlerPath`. */
  sharedUtilsLayer?: lambda.ILayerVersion;
  /** The VPC to run the agent in (`fo.vpc`); leave out, with `securityGroup`, for `serviceNetwork: "public"`. */
  vpc?: ec2.IVpc;
  /** The Lambdas' shared security group (`fo.lambdaSg`); set exactly when `vpc` is. */
  securityGroup?: ec2.ISecurityGroup;
  /**
   * Shared environment variables — pass orchestrationOutputs.sharedEnv. The agent's
   * function name starts with its RESOURCE_PREFIX, and it searches through INBOUND_RAG_FN.
   */
  sharedEnv: Record<string, string>;
}

/**
 * Registers a Strands agent in the Accelerator use-case registry: with `handlerPath`,
 * as its own agent Lambda, which this creates; without it, in the platform's shared
 * AgentCore Runtime container, which runs `systemPrompt` with knowledge base search.
 *
 * The Lambda handler must return the standard RuntimeResult shape:
 *   { answer: str, sources: list[str], chunks: list[dict], inputTokens: int, outputTokens: int }
 *
 * For RAG-grounded use cases, populate `chunks` with the retrieved texts.
 * The LLM-as-Judge uses these to verify grounding. If chunks is empty and
 * judgeGroundingMode is "grounded", the judge scores 1 and the answer goes to human review.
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
 *     judgeGroundingMode: "grounded",
 *     registryTable: fo.useCaseRegistryTable,
 *     powertoolsLayer, sharedUtilsLayer: sharedUtilsLayer(this),
 *     vpc: fo.vpc, securityGroup: fo.lambdaSg,
 *     sharedEnv: orchestrationOutputs.sharedEnv,
 *   });
 */
export class StrandsUseCase extends Construct {
  /** The agent's own Lambda, when it has one (`handlerPath`) — use for cross-stack references. */
  public readonly lambdaFunction?: lambda.Function;

  constructor(scope: Construct, id: string, props: StrandsUseCaseProps) {
    super(scope, id);

    for (const name of ["RESOURCE_PREFIX", "INBOUND_RAG_FN"]) {
      if (!props.sharedEnv[name]) {
        throw new Error(`StrandsUseCase needs ${name} in sharedEnv; pass orchestrationOutputs.sharedEnv`);
      }
    }
    const fnName = props.handlerPath ? `${props.sharedEnv.RESOURCE_PREFIX}-${AGENT_FUNCTION_INFIX}${props.useCaseId}` : undefined;
    if (props.handlerPath && !(props.powertoolsLayer && props.sharedUtilsLayer)) {
      throw new Error("StrandsUseCase with handlerPath needs powertoolsLayer and sharedUtilsLayer");
    }
    if (!props.handlerPath && props.allowedTools === undefined) {
      throw new Error(`${props.useCaseId}: allowedTools is required for an agent in the shared AgentCore ` +
        `Runtime container (no handlerPath): the tools it may use, ["*"] for every tool, or [] for none`);
    }
    if (props.handlerPath) {
      this.lambdaFunction = this.createAgentFunction(props, fnName!);
    }

    // ── Register in Accelerator use-case registry ──────────────────────────────
    const item: Record<string, object> = {
      useCaseId:                  { S: props.useCaseId },
      displayName:                { S: props.displayName },
      description:                { S: props.description },
      category:                   { S: props.category ?? "" },
      runtime:                    { S: "strands" },
      // Without a function, the router sends the agent to the shared AgentCore Runtime container
      ...(fnName ? { strandsAgentFunctionName: { S: fnName } } : {}),
      knowledgeIndexName:         { S: props.knowledgeIndexName ?? props.useCaseId },
      judgeGroundingMode:         { S: props.judgeGroundingMode ?? "grounded" },
      judgeConfidenceThreshold:   { N: String(props.judgeConfidenceThreshold ?? 3) },
      enableSemanticCache:        { BOOL: props.enableSemanticCache ?? false },
      enableLlmJudge:             { BOOL: props.enableLlmJudge ?? true },
      enableHitlEscalation:       { BOOL: props.enableHitlEscalation ?? true },
      active:                     { BOOL: true },
    };

    if (props.systemPrompt)       item["systemPrompt"]       = { S: props.systemPrompt };
    if (props.promptId)           item["promptId"]           = { S: props.promptId };
    if (props.promptVersion)      item["promptVersion"]      = { S: props.promptVersion ?? "1" };
    if (props.judgePromptId)      item["judgePromptId"]      = { S: props.judgePromptId };
    if (props.judgePromptVersion) item["judgePromptVersion"] = { S: props.judgePromptVersion };
    if (props.guardrailId)        item["guardrailId"]        = { S: props.guardrailId };
    if (props.enableContentCheck !== undefined) item["enableContentCheck"] = { BOOL: props.enableContentCheck };
    if (props.dailyTokenBudget)   item["dailyTokenBudget"]   = { N: String(props.dailyTokenBudget) };

    Object.assign(item, listingAttributes(props.useCaseId, props));
    Object.assign(item, accessAttributes(props.useCaseId, props));
    if (props.allowedTools !== undefined) Object.assign(item, toolAttributes(props.useCaseId, props.allowedTools));
    registerUseCase(this, props.registryTable, props.useCaseId, item);
  }

  /** Creates the agent's own Lambda, with the permissions every Strands agent needs. */
  private createAgentFunction(props: StrandsUseCaseProps, functionName: string): lambda.Function {
    const agentFn = new AcceleratorFunction(this, "AgentFn", {
      functionName,
      runtime:      lambda.Runtime.PYTHON_3_12,
      handler:      props.handler ?? "src/handler.handler",
      code: serviceCode(props.handlerPath!, {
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
      ...lambdaNetwork(props.vpc, props.securityGroup),
      layers:       [props.powertoolsLayer!, props.sharedUtilsLayer!],
      environment:  {
        ...props.sharedEnv,
        POWERTOOLS_SERVICE_NAME: METRICS_SERVICE,
        // Answers can hold personal data, so they're kept out of X-Ray traces
        POWERTOOLS_TRACER_CAPTURE_RESPONSE: "false",
        ...props.environment,
      },
    });
    // The registry offers tagged agent Lambdas as choices in the admin console
    cdk.Tags.of(agentFn).add(AGENT_TAG_KEY, AGENT_TAG_VALUE);

    // Every Strands agent calls the model (Strands streams, so it needs both
    // actions) and searches the knowledge base through inbound-rag
    const stack = cdk.Stack.of(this);
    agentFn.addToRolePolicy(new iam.PolicyStatement({
      actions:   ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      // The deployment's allowed models, from sharedEnv, so the agent's own code can't call others
      resources: bedrockModelResources(stack, {
        allowedModelIds: JSON.parse(props.sharedEnv.ALLOWED_MODEL_IDS ?? "[]"),
        embeddingModelId: props.sharedEnv.EMBEDDING_MODEL_ID ?? "",
      }),
    }));
    // The adapter passes the platform guardrail for the agent to apply
    agentFn.addToRolePolicy(new iam.PolicyStatement({
      actions:   ["bedrock:ApplyGuardrail"],
      resources: [`arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:guardrail/*`],
    }));
    agentFn.addToRolePolicy(new iam.PolicyStatement({
      actions:   ["lambda:InvokeFunction"],
      resources: [`arn:${partitionOf(stack)}:lambda:${stack.region}:${stack.account}:function:${props.sharedEnv.INBOUND_RAG_FN}`],
    }));

    // Apply agent-specific IAM policies to the auto-created role
    if (props.additionalPolicies) {
      for (const statement of props.additionalPolicies) {
        agentFn.addToRolePolicy(statement);
      }
    }
    return agentFn;
  }
}
