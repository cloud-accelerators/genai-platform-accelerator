import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import { Construct } from "constructs";
import {
  UseCaseAccessProps,
  UseCaseListingProps,
  accessAttributes,
  listingAttributes,
  registerUseCase,
  toolAttributes,
} from "./use-case-registry-entry";

/** Props for a use case whose agent runs on the deployment's AgentCore Harness. */
export interface ManagedAgentUseCaseProps extends UseCaseListingProps, UseCaseAccessProps {
  /** The use case's ID, such as `policy-agent`. */
  useCaseId: string;
  /** The name UIs show. */
  displayName: string;
  /** What it's for, shown in UIs. */
  description: string;
  /** A category to group it by in UIs. */
  category?: string;
  /** The agent's instructions. Use this or `promptId`. */
  systemPrompt?: string;
  /** A Bedrock Prompt Management prompt with the agent's instructions, instead of `systemPrompt`. */
  promptId?: string;
  /** The prompt version to use with `promptId`. Defaults to "1". */
  promptVersion?: string;
  /** The index its agent searches. Defaults to the use case's ID. */
  knowledgeIndexName?: string;
  /**
   * The AgentCore Gateway targets whose tools its agent may use, as `gateway:<target name>`
   * entries, `["*"]` for every Gateway tool, or `[]` for none (the default). MCP servers
   * aren't supported on this runtime yet. Document search is always given.
   */
  allowedTools?: string[];
  /** A guardrail of its own, instead of the deployment's. */
  guardrailId?: string;
  /**
   * Check its documents' passages (not its Gateway tools' results) for prompt attacks, and leave
   * out any that fail. Defaults to false.
   */
  enableContentCheck?: boolean;
  /** Its daily token budget, instead of the deployment's default. */
  dailyTokenBudget?: number;
  /** Whether answers are cached for other people who ask the same question. Defaults to false. */
  enableSemanticCache?: boolean;
  /** The use case registry table (`foundationOutputs.useCaseRegistryTable`). */
  registryTable: dynamodb.ITable;
}

/**
 * Registers a `managed-agent` use case: an agent defined only by settings, run on
 * the deployment's AgentCore Harness (ADR-024). It creates no AWS resources of its
 * own. Its agent searches the use case's documents and can use the deployment's
 * AgentCore Gateway tools in `allowedTools`, and the LLM judge is off, as for every agent.
 */
export class ManagedAgentUseCase extends Construct {
  constructor(scope: Construct, id: string, props: ManagedAgentUseCaseProps) {
    super(scope, id);
    const item: Record<string, object> = {
      useCaseId:            { S: props.useCaseId },
      displayName:          { S: props.displayName },
      description:          { S: props.description },
      category:             { S: props.category ?? "" },
      runtime:              { S: "managed-agent" },
      knowledgeIndexName:   { S: props.knowledgeIndexName ?? props.useCaseId },
      enableSemanticCache:  { BOOL: props.enableSemanticCache ?? false },
      enableLlmJudge:       { BOOL: false },
      enableHitlEscalation: { BOOL: false },
      active:               { BOOL: true },
    };
    if (props.systemPrompt)     item["systemPrompt"]     = { S: props.systemPrompt };
    if (props.promptId)         item["promptId"]         = { S: props.promptId };
    if (props.promptId)         item["promptVersion"]    = { S: props.promptVersion ?? "1" };
    if (props.guardrailId)      item["guardrailId"]      = { S: props.guardrailId };
    if (props.enableContentCheck !== undefined) item["enableContentCheck"] = { BOOL: props.enableContentCheck };
    if (props.dailyTokenBudget) item["dailyTokenBudget"] = { N: String(props.dailyTokenBudget) };
    Object.assign(item, listingAttributes(props.useCaseId, props));
    Object.assign(item, accessAttributes(props.useCaseId, props));
    const allowedTools = props.allowedTools ?? [];
    if (allowedTools.some((t) => t.startsWith("mcp:"))) {
      throw new Error(`${props.useCaseId}: a managed-agent use case can't name MCP servers (mcp:) directly: ` +
        "add the server to the Gateway as an MCP server target and name it as gateway:<target name>");
    }
    Object.assign(item, toolAttributes(props.useCaseId, allowedTools));
    registerUseCase(this, props.registryTable, props.useCaseId, item);
  }
}
