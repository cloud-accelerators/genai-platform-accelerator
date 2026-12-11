import * as crypto from "crypto";
import * as cdk from "aws-cdk-lib";
import * as bedrock from "aws-cdk-lib/aws-bedrock";
import * as iam from "aws-cdk-lib/aws-iam";
import * as ssm from "aws-cdk-lib/aws-ssm";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import { AcceleratorConfig, PromptRouterConfig, promptRouterWarnings } from "./config";
import { cdkHelperLogGroup } from "./log-groups";
import { ResourceNames } from "./names";
import { partitionOf } from "./partition";

const GEO_PREFIX = /^(us|us-gov|eu|apac|jp|au|ca|global)\./;

/**
 * The SSM parameter holding the deployment's prompt routers by name. It's read
 * at runtime rather than passed between stacks, because a router is replaced
 * (and gets a new ARN) whenever its settings change, and a CloudFormation export
 * can't change while another stack uses it.
 */
export function promptRoutersParameterName(names: ResourceNames): string {
  return `/${names.name("prompt-routers")}`;
}

/** Whether the deployment defines any prompt routers. */
export function hasPromptRouters(config: Pick<AcceleratorConfig, "promptRouters">): boolean {
  return Object.keys(config.promptRouters ?? {}).length > 0;
}

/** `PROMPT_ROUTERS_PARAMETER` for a Lambda that resolves router names, or nothing without routers. */
export function promptRoutersEnv(
  config: Pick<AcceleratorConfig, "promptRouters">, names: ResourceNames,
): Record<string, string> {
  return hasPromptRouters(config) ? { PROMPT_ROUTERS_PARAMETER: promptRoutersParameterName(names) } : {};
}

/** Lets a Lambda read the prompt routers parameter; grant it with `promptRoutersEnv`. */
export function promptRoutersReadStatement(stack: cdk.Stack, names: ResourceNames): iam.PolicyStatement {
  return new iam.PolicyStatement({
    sid: "ReadPromptRouters",
    actions: ["ssm:GetParameter"],
    resources: [`arn:${partitionOf(stack)}:ssm:${stack.region}:${stack.account}:parameter${promptRoutersParameterName(names)}`],
  });
}

/** The ARN Bedrock expects for a model in a resource's settings: an inference profile in this account, or a foundation model. */
export function modelArn(stack: cdk.Stack, modelId: string): string {
  const partition = partitionOf(stack);
  return GEO_PREFIX.test(modelId)
    ? `arn:${partition}:bedrock:${stack.region}:${stack.account}:inference-profile/${modelId}`
    : `arn:${partition}:bedrock:${stack.region}::foundation-model/${modelId}`;
}

/**
 * A short hash of the settings that create a router. Every setting of a router
 * is create-only, so a change replaces it; CloudFormation creates the new router
 * before deleting the old, so the two need different names.
 */
export function routerSettingsHash(router: PromptRouterConfig): string {
  const settings = [router.defaultModelId, router.alternateModelId, router.responseQualityDifference];
  return crypto.createHash("sha256").update(JSON.stringify(settings)).digest("hex").slice(0, 8);
}

/** Props for {@link PromptRouters}. */
export interface PromptRoutersProps {
  /** The deployment's config; only `promptRouters` and `region` are read. */
  config: AcceleratorConfig;
  /** The deployment's resource names. */
  names: ResourceNames;
}

/**
 * The deployment's prompt routers (ADR-016): creates a router from each model
 * pair, reads the models of each router given by `arn` (so a missing router
 * fails the deploy), and writes them all by name to the prompt routers parameter.
 */
export class PromptRouters extends Construct {
  /** The routers' ARNs by name. */
  public readonly arns: Record<string, string> = {};

  constructor(scope: Construct, id: string, props: PromptRoutersProps) {
    super(scope, id);
    const stack = cdk.Stack.of(this);
    const { config, names } = props;
    for (const warning of promptRouterWarnings(config)) {
      cdk.Annotations.of(this).addWarningV2("accelerator:promptRouters", warning);
    }

    const entries: Record<string, { arn: string; models: string[]; fallbackModelId?: string }> = {};
    for (const [name, router] of Object.entries(config.promptRouters ?? {})) {
      let arn: string;
      let models: string[];
      if (router.arn) {
        const account = router.arn.split(":")[4];
        if (!cdk.Token.isUnresolved(stack.account) && account !== stack.account) {
          throw new Error(`promptRouters.${name}.arn is in account ${account}, not the deployment's ${stack.account}`);
        }
        const fields = ["models.0.modelArn", "models.1.modelArn"];
        const lookup = new cr.AwsCustomResource(this, `Lookup-${name}`, {
          onUpdate: {
            service: "Bedrock",
            action: "GetPromptRouter",
            parameters: { promptRouterArn: router.arn },
            physicalResourceId: cr.PhysicalResourceId.of(router.arn),
            outputPaths: fields,
          },
          policy: cr.AwsCustomResourcePolicy.fromStatements([new iam.PolicyStatement({
            actions: ["bedrock:GetPromptRouter"],
            resources: [router.arn],
          })]),
          installLatestAwsSdk: false,
          logGroup: cdkHelperLogGroup(this),
        });
        arn = router.arn;
        models = fields.map((field) => lookup.getResponseField(field));
      } else {
        const resource = new bedrock.CfnIntelligentPromptRouter(this, `Router-${name}`, {
          promptRouterName: names.name(`router-${name}-${routerSettingsHash(router)}`),
          description: `Prompt router ${name}: ${router.defaultModelId} or ${router.alternateModelId}`,
          models: [
            { modelArn: modelArn(stack, router.defaultModelId!) },
            { modelArn: modelArn(stack, router.alternateModelId!) },
          ],
          // AWS's fallbackModel is the router's default; Bedrock refuses it unless it's in models too
          fallbackModel: { modelArn: modelArn(stack, router.defaultModelId!) },
          routingCriteria: { responseQualityDifference: router.responseQualityDifference! },
        });
        arn = resource.attrPromptRouterArn;
        models = [router.defaultModelId!, router.alternateModelId!];
      }
      this.arns[name] = arn;
      entries[name] = { arn, models, ...(router.fallbackModelId ? { fallbackModelId: router.fallbackModelId } : {}) };
    }

    new ssm.StringParameter(this, "Parameter", {
      parameterName: promptRoutersParameterName(names),
      description: "The deployment's prompt routers by name: ARN, models and fallback model (ADR-016)",
      stringValue: stack.toJsonString(entries),
    });
  }
}
