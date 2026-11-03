import * as cdk from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import { Construct } from "constructs";
import { serviceCode } from "./service-code";

/**
 * The shared utilities layer (`utils.py` at `/opt/python`) for the stack that
 * `scope` belongs to, created on first use and reused after that.
 *
 * Each stack builds its own copy from `src/services/shared` rather than
 * importing one from another stack. A cross-stack reference is a CloudFormation
 * export, and an export can't change while another stack imports it, so every
 * change to `utils.py` would fail to deploy. With a copy per stack, a change to
 * `utils.py` changes each consumer's template, and `cdk deploy --all` rolls it
 * out everywhere.
 */
export function sharedUtilsLayer(scope: Construct): lambda.ILayerVersion {
  const stack = cdk.Stack.of(scope);
  const existing = stack.node.tryFindChild("SharedUtilsLayer");
  if (existing) {
    return existing as lambda.LayerVersion;
  }
  return new lambda.LayerVersion(stack, "SharedUtilsLayer", {
    layerVersionName: `${stack.stackName}-shared-utils`,
    // Lambda extracts /python/ to /opt/python; every handler adds that to sys.path
    code: serviceCode("../services/shared", {
      bundling: {
        image: lambda.Runtime.PYTHON_3_12.bundlingImage,
        command: ["bash", "-c",
          "mkdir -p /asset-output/python && cp src/*.py /asset-output/python/",
        ],
      },
    }),
    compatibleRuntimes: [lambda.Runtime.PYTHON_3_12],
    compatibleArchitectures: [lambda.Architecture.ARM_64],
    description: "Accelerator shared utilities — Logger, Tracer, invoke_model, ConversationStore, CostEnforcer",
  });
}
