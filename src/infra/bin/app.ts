#!/usr/bin/env node
import "source-map-support/register";
import * as cdk from "aws-cdk-lib";
import { AcceleratorFoundationStack } from "../lib/stacks/foundation";
import { AcceleratorSecurityStack } from "../lib/stacks/security";
import { AcceleratorKnowledgeStack } from "../lib/stacks/knowledge";
import { AcceleratorOrchestrationStack } from "../lib/stacks/orchestration";
import { AcceleratorObservabilityStack } from "../lib/stacks/observability";
import { AcceleratorUseCasesStack } from "../lib/stacks/use-cases";
import { loadConfig, stackTags } from "../lib/config";
import { LogGroupRemovalPolicy } from "../lib/log-group-removal";

const app = new cdk.App();

const env = app.node.tryGetContext("env") ?? "dev";
const config = loadConfig(env);

// Every log group in every stack is kept or deleted with its stack per config
cdk.Aspects.of(app).add(new LogGroupRemovalPolicy(config.retainLogsOnDelete ?? false));

const awsEnv: cdk.Environment = {
  account: process.env.CDK_DEFAULT_ACCOUNT,
  region: config.region ?? process.env.CDK_DEFAULT_REGION ?? "eu-west-1",
};

// Project defaults to appName; Environment always comes from --context env=dev/prod
const tags = stackTags(config, env);

// ── Stack 1: Foundation ──────────────────────────────────────────────────────
const foundation = new AcceleratorFoundationStack(app, `AcceleratorFoundation-${env}`, {
  env: awsEnv,
  config,
  tags,
});

// ── Stack 2: Security ────────────────────────────────────────────────────────
const security = new AcceleratorSecurityStack(app, `AcceleratorSecurity-${env}`, {
  env: awsEnv,
  config,
  tags,
  foundationOutputs: foundation.outputs,
});
security.addStackDependency(foundation);

// ── Stack 3: Knowledge (RAG pipeline) ───────────────────────────────────────
const knowledge = new AcceleratorKnowledgeStack(app, `AcceleratorKnowledge-${env}`, {
  env: awsEnv,
  config,
  tags,
  foundationOutputs: foundation.outputs,
  securityOutputs: security.outputs,
});
knowledge.addStackDependency(security);

// ── Stack 4: Orchestration ───────────────────────────────────────────────────
const orchestration = new AcceleratorOrchestrationStack(app, `AcceleratorOrchestration-${env}`, {
  env: awsEnv,
  config,
  tags,
  foundationOutputs: foundation.outputs,
  securityOutputs: security.outputs,
  knowledgeOutputs: knowledge.outputs,
});
orchestration.addStackDependency(knowledge);

// ── Stack 5: Observability ───────────────────────────────────────────────────
const observability = new AcceleratorObservabilityStack(app, `AcceleratorObservability-${env}`, {
  env: awsEnv,
  config,
  tags,
  foundationOutputs: foundation.outputs,
  orchestrationOutputs: orchestration.outputs,
});
observability.addStackDependency(orchestration);

// ── Stack 6: Use Cases ───────────────────────────────────────────────────────
// Example use cases — one per runtime (simple-rag, strands, pipeline).
// Deploys the agent Lambdas and registers all use cases in DynamoDB via CDK constructs.
// Skip this stack for production deployments; register your own use cases via the
// REST API (POST /registry) or add your own constructs alongside these examples.
const useCases = new AcceleratorUseCasesStack(app, `AcceleratorUseCases-${env}`, {
  env: awsEnv,
  config,
  tags,
  foundationOutputs: foundation.outputs,
  orchestrationOutputs: orchestration.outputs,
});
useCases.addStackDependency(orchestration);

app.synth();
