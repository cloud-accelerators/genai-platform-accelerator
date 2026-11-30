import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import { PROMPT_ROUTER_PREFIX, PromptRouterConfig } from "./config";
import { partitionOf } from "./partition";

/**
 * The models a role may call: `allowedModelIds` when the deployment sets it, and
 * the embedding model, which is always needed. Both are config fields, so
 * `AcceleratorConfig` can be passed as it is.
 */
export interface ModelAccess {
  /** The deployment's allowed models; unset or empty allows any model. */
  allowedModelIds?: string[];
  /** The embedding model, granted whatever the list says. */
  embeddingModelId: string;
  /** The deployment's prompt routers, so a `prompt-router:<name>` in the list grants that router. */
  promptRouters?: Record<string, PromptRouterConfig>;
}

// Prefixes of system-defined cross-Region inference profile IDs, such as eu.anthropic.claude-…
const PROFILE_PREFIX = /^(us|us-gov|eu|apac|jp|au|ca|global)\./;

/**
 * IAM resources for bedrock:InvokeModel* on foundation models, whether invoked
 * directly by model ID, through a cross-Region inference profile, or through an
 * Intelligent Prompt Routing router.
 *
 * Current Anthropic models on Bedrock must be called through an inference
 * profile (e.g. eu.anthropic.claude-sonnet-4-6). A profile call is authorised
 * against the profile ARN in this Region *and* the foundation model in whichever
 * destination Region serves it, so the model ARN cannot be scoped to one Region.
 *
 * Without an allowed list, any model:
 *   - arn:aws:bedrock:*::foundation-model/*   direct calls + geo (eu./us.) profiles
 *   - arn:aws:bedrock:::foundation-model/*    global. profiles (Region-less ARN)
 *   - inference-profile/* in this account     the profile itself
 *   - prompt-router/*, default-prompt-router/* the deployment's prompt routers
 *     (see docs/guides/intelligent-prompt-routing.md)
 *
 * With `allowedModelIds` set, only those models and the embedding model, so IAM
 * enforces the list as well as the registry and router, including for agent
 * Lambdas whose own code picks the model. A profile ID is the model ID with a
 * geography prefix, so `eu.anthropic.claude-sonnet-4-6` grants that profile and
 * `anthropic.claude-sonnet-4-6` in any Region. An ARN in the list (an
 * application inference profile, a custom model) is granted as it is; the models
 * behind an application profile must be listed too. A `prompt-router:<name>`
 * (added for each router in `promptRouters`) grants that router: its `arn`, or
 * any router in the account for one the Foundation stack creates, whose ARN
 * isn't known until it deploys. Calling a router is also authorised against its
 * models, which `withRouterModels` adds to the list for a created router.
 */
export function bedrockModelResources(stack: cdk.Stack, models?: ModelAccess): string[] {
  const partition = partitionOf(stack);
  const allowed = models?.allowedModelIds;
  if (!allowed || allowed.length === 0) {
    return [
      `arn:${partition}:bedrock:*::foundation-model/*`,
      `arn:${partition}:bedrock:::foundation-model/*`,
      `arn:${partition}:bedrock:${stack.region}:${stack.account}:inference-profile/*`,
      `arn:${partition}:bedrock:${stack.region}:${stack.account}:prompt-router/*`,
      `arn:${partition}:bedrock:${stack.region}:${stack.account}:default-prompt-router/*`,
    ];
  }
  const resources = new Set<string>();
  for (const id of [...allowed, models.embeddingModelId].filter(Boolean)) {
    if (id.startsWith(PROMPT_ROUTER_PREFIX)) {
      const router = models.promptRouters?.[id.slice(PROMPT_ROUTER_PREFIX.length)];
      if (router?.arn) {
        resources.add(router.arn);
      } else if (router) {
        resources.add(`arn:${partition}:bedrock:${stack.region}:${stack.account}:prompt-router/*`);
      }
    } else if (id.startsWith("arn:")) {
      resources.add(id);
    } else if (PROFILE_PREFIX.test(id)) {
      const model = id.replace(PROFILE_PREFIX, "");
      resources.add(`arn:${partition}:bedrock:${stack.region}:${stack.account}:inference-profile/${id}`);
      resources.add(`arn:${partition}:bedrock:*::foundation-model/${model}`);
      resources.add(`arn:${partition}:bedrock:::foundation-model/${model}`);
    } else {
      resources.add(`arn:${partition}:bedrock:${stack.region}::foundation-model/${id}`);
    }
  }
  return [...resources];
}

/**
 * Lets a role apply any of the account's Bedrock guardrails in the stack's
 * Region. A Converse call with `guardrailConfig` is authorised for
 * `bedrock:ApplyGuardrail` on the guardrail as well as the model (and
 * agent-dispatcher calls ApplyGuardrail itself for managed agents), and the
 * guardrail is the deployment's (`GUARDRAIL_ID`) unless the use case names its
 * own (`guardrailId`, which the registry accepts for every runtime), so any role
 * that answers questions needs every guardrail a use case could name.
 */
export function guardrailsAccessStatement(stack: cdk.Stack): iam.PolicyStatement {
  return new iam.PolicyStatement({
    sid: "BedrockApplyGuardrails",
    actions: ["bedrock:ApplyGuardrail"],
    resources: [`arn:${partitionOf(stack)}:bedrock:${stack.region}:${stack.account}:guardrail/*`],
  });
}
