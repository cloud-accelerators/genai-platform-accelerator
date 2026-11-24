import * as cdk from "aws-cdk-lib";
import { AcceleratorConfig, stackTags } from "./config";
import { LogGroupRemovalPolicy } from "./log-group-removal";
import { resourceNames } from "./names";
import { AcceleratorExampleToolsStack } from "./stacks/example-tools";
import { AcceleratorFoundationStack } from "./stacks/foundation";
import { AcceleratorKnowledgeStack } from "./stacks/knowledge";
import { AcceleratorObservabilityStack } from "./stacks/observability";
import { AcceleratorOrchestrationStack } from "./stacks/orchestration";
import { AcceleratorSecurityStack } from "./stacks/security";
import { AcceleratorUseCasesStack } from "./stacks/use-cases";

/** The seven stacks of one deployment, in deploy order. ExampleTools and UseCases are examples, for dev and test. */
export interface AcceleratorStacks {
  /** Tables, buckets, queues, vector store, ECR and AgentCore Memory. */
  foundation: AcceleratorFoundationStack;
  /** An example AgentCore Gateway and mock MCP server, for `agentcoreGatewayId` and `mcpServers` in dev and test. */
  exampleTools: AcceleratorExampleToolsStack;
  /** Cognito, WAF, Guardrails and AgentCore Identity. */
  security: AcceleratorSecurityStack;
  /** Retrieval, LLM-as-Judge, the HITL queue and the feedback loop. */
  knowledge: AcceleratorKnowledgeStack;
  /** The API, router, runtimes, registry, ingestion and Step Functions. */
  orchestration: AcceleratorOrchestrationStack;
  /** Dashboards, alarms and the nightly evaluation. */
  observability: AcceleratorObservabilityStack;
  /** The example use cases, one per runtime. */
  useCases: AcceleratorUseCasesStack;
}

/**
 * Adds a deployment's seven stacks to the app, wired together and tagged.
 *
 * `env` is the deployment environment (`--context env=`); `awsEnv` the account and Region.
 */
export function addAcceleratorStacks(
  app: cdk.App, config: AcceleratorConfig, env: string, awsEnv: cdk.Environment,
): AcceleratorStacks {
  // Every log group in every stack is kept or deleted with its stack per config
  cdk.Aspects.of(app).add(new LogGroupRemovalPolicy(config.retainLogsOnDelete ?? false));

  const names = resourceNames(config);

  // Project defaults to appName; Environment always comes from --context env=dev/prod
  const tags = stackTags(config, env);

  // ── Stack 1: Foundation ──────────────────────────────────────────────────────
  const foundation = new AcceleratorFoundationStack(app, names.stack("Foundation", env), {
    env: awsEnv,
    config,
    tags,
  });

  // ── Example tools (dev and test) ─────────────────────────────────────────────
  // An example AgentCore Gateway and mock MCP server. Nothing references them:
  // deploy it before Orchestration and set agentcoreGatewayId and mcpServers from
  // its outputs, as production sets them to its own. Skip it for production.
  const exampleTools = new AcceleratorExampleToolsStack(app, names.stack("ExampleTools", env), {
    env: awsEnv,
    config,
    tags,
    foundationOutputs: foundation.outputs,
  });
  exampleTools.addStackDependency(foundation);

  // ── Stack 2: Security ────────────────────────────────────────────────────────
  const security = new AcceleratorSecurityStack(app, names.stack("Security", env), {
    env: awsEnv,
    config,
    tags,
    foundationOutputs: foundation.outputs,
  });
  security.addStackDependency(foundation);

  // ── Stack 3: Knowledge (RAG pipeline) ───────────────────────────────────────
  const knowledge = new AcceleratorKnowledgeStack(app, names.stack("Knowledge", env), {
    env: awsEnv,
    config,
    tags,
    foundationOutputs: foundation.outputs,
    securityOutputs: security.outputs,
  });
  knowledge.addStackDependency(security);

  // ── Stack 4: Orchestration ───────────────────────────────────────────────────
  const orchestration = new AcceleratorOrchestrationStack(app, names.stack("Orchestration", env), {
    env: awsEnv,
    config,
    tags,
    foundationOutputs: foundation.outputs,
    securityOutputs: security.outputs,
    knowledgeOutputs: knowledge.outputs,
  });
  orchestration.addStackDependency(knowledge);

  // ── Stack 5: Observability ───────────────────────────────────────────────────
  const observability = new AcceleratorObservabilityStack(app, names.stack("Observability", env), {
    env: awsEnv,
    config,
    tags,
    foundationOutputs: foundation.outputs,
    securityOutputs: security.outputs,
    orchestrationOutputs: orchestration.outputs,
  });
  observability.addStackDependency(orchestration);

  // ── Stack 6: Use Cases ───────────────────────────────────────────────────────
  // Example use cases — at least one per runtime (simple-rag, strands, managed-agent, pipeline).
  // Deploys the agent Lambdas and registers all use cases in DynamoDB via CDK constructs.
  // Skip this stack for production deployments; register your own use cases via the
  // REST API (POST /registry) or add your own constructs alongside these examples.
  const useCases = new AcceleratorUseCasesStack(app, names.stack("UseCases", env), {
    env: awsEnv,
    config,
    tags,
    foundationOutputs: foundation.outputs,
    orchestrationOutputs: orchestration.outputs,
  });
  useCases.addStackDependency(orchestration);

  return { foundation, exampleTools, security, knowledge, orchestration, observability, useCases };
}
