import * as cdk from "aws-cdk-lib";
import { AcceleratorConfig, logRetentionDays, stackTags, wafThreatRulesEnabled } from "./config";
import { LogGroupEncryption, LogGroupSettings } from "./log-groups";
import { acknowledgeCdkHelpers } from "./nag";
import { resourceNames } from "./names";
import { AcceleratorExampleFrontendsStack } from "./stacks/example-frontends";
import { AcceleratorExampleToolsStack } from "./stacks/example-tools";
import { AcceleratorFoundationStack } from "./stacks/foundation";
import { AcceleratorKnowledgeStack } from "./stacks/knowledge";
import { AcceleratorObservabilityStack } from "./stacks/observability";
import { AcceleratorOrchestrationStack } from "./stacks/orchestration";
import { AcceleratorSecurityStack } from "./stacks/security";
import { AcceleratorUseCasesStack } from "./stacks/use-cases";

/**
 * The stacks of one deployment, in deploy order: five platform stacks and up to
 * three examples for dev and test (ExampleTools, ExampleFrontends and UseCases).
 */
export interface AcceleratorStacks {
  /** Tables, buckets, queues, vector store, ECR and AgentCore Memory. */
  foundation: AcceleratorFoundationStack;
  /** An example AgentCore Gateway and mock MCP server, for `agentcoreGatewayId` and `mcpServers` in dev and test. */
  exampleTools: AcceleratorExampleToolsStack;
  /** Cognito, WAF, Guardrails and AgentCore Identity. */
  security: AcceleratorSecurityStack;
  /** The example UIs' Cognito app client; only in the cognito auth mode, whose user pool it's on. */
  exampleFrontends?: AcceleratorExampleFrontendsStack;
  /** Retrieval, LLM-as-Judge, quality exceptions and the feedback loop. */
  knowledge: AcceleratorKnowledgeStack;
  /** The API, router, runtimes, registry, ingestion and Step Functions. */
  orchestration: AcceleratorOrchestrationStack;
  /** Dashboards, alarms and the nightly evaluation. */
  observability: AcceleratorObservabilityStack;
  /** The example use cases, one per runtime. */
  useCases: AcceleratorUseCasesStack;
}

/**
 * Adds a deployment's stacks to the app, wired together and tagged.
 *
 * `env` is the deployment environment (`--context env=`); `awsEnv` the account and Region.
 */
export function addAcceleratorStacks(
  app: cdk.App, config: AcceleratorConfig, env: string, awsEnv: cdk.Environment,
): AcceleratorStacks {
  // How long every log group in every stack keeps its logs, and whether it outlives its stack
  cdk.Aspects.of(app).add(new LogGroupSettings(logRetentionDays(config), config.retainLogsOnDelete ?? false));

  const names = resourceNames(config);

  // Project defaults to appName; Environment always comes from --context env=dev/prod
  const tags = stackTags(config, env);

  // ── Stack 1: Foundation ──────────────────────────────────────────────────────
  const foundation = new AcceleratorFoundationStack(app, names.stack("Foundation", env), {
    env: awsEnv,
    config,
    tags,
  });
  // Every log group in every stack uses the deployment's key, when it has one
  if (foundation.outputs.dataKey) cdk.Aspects.of(app).add(new LogGroupEncryption(foundation.outputs.dataKey));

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
    wafThreatRules: wafThreatRulesEnabled(config),
  });
  security.addStackDependency(foundation);

  // ── Example frontends (dev and test) ──────────────────────────────────────────
  // The example UIs' app client on the platform's user pool. Nothing references
  // it: the platform accepts any of the pool's app clients, as it does your own
  // UIs'. Skip it for production.
  const exampleFrontends = config.authMode === "cognito"
    ? new AcceleratorExampleFrontendsStack(app, names.stack("ExampleFrontends", env), {
        env: awsEnv,
        config,
        tags,
        securityOutputs: security.outputs,
      })
    : undefined;
  exampleFrontends?.addStackDependency(security);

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

  for (const stack of [foundation, exampleTools, security, exampleFrontends, knowledge, orchestration, observability, useCases]) {
    if (stack) acknowledgeCdkHelpers(stack);
  }

  return {
    foundation, exampleTools, security, ...(exampleFrontends ? { exampleFrontends } : {}),
    knowledge, orchestration, observability, useCases,
  };
}
