import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";

/**
 * How strictly the judge checks a use case's answers.
 *
 * - `grounded` (default): every claim must be in the documents retrieval found,
 *   and the answer must address the question. An answer with no documents
 *   behind it scores 1 and goes to human review.
 * - `coherence`: the answer must be relevant and make sense; claims aren't
 *   checked against documents. For use cases meant to draw on the model's own
 *   knowledge.
 */
export type JudgeGroundingMode = "grounded" | "coherence";

/**
 * Registers a use case in the Accelerator registry for as long as its stack exists.
 *
 * On create it writes the record only if none exists, so changes made through
 * the API since aren't overwritten. On update it writes the record again. On
 * delete it removes the record, so deleting the stack leaves no use case that
 * points at resources the stack has removed, and redeploying registers it afresh.
 *
 * The custom resource is created as `RegistryEntry` under `scope`, the ID the use
 * case constructs have always used, so existing stacks keep their resources.
 */
export function registerUseCase(
  scope: Construct,
  registryTable: dynamodb.ITable,
  useCaseId: string,
  item: Record<string, object>,
): cr.AwsCustomResource {
  // The same rule as the registry API: the ID goes in URLs, S3 folder names and,
  // by default, the knowledge index name
  if (!/^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$/.test(useCaseId)) {
    throw new Error(`useCaseId "${useCaseId}" must be 3-63 lowercase letters, numbers or hyphens, ` +
      "starting and ending with a letter or number, such as hr-assistant");
  }
  const physicalResourceId = cr.PhysicalResourceId.of(`${useCaseId}-registry`);
  return new cr.AwsCustomResource(scope, "RegistryEntry", {
    resourceType: "Custom::AcceleratorUseCaseRegistry",
    // putItem and deleteItem are in the SDK built into Lambda, so skip
    // downloading the latest SDK from npm on every run.
    installLatestAwsSdk: false,
    onCreate: {
      service: "DynamoDB",
      action: "putItem",
      parameters: {
        TableName: registryTable.tableName,
        Item: item,
        // Only create if the item doesn't exist — keeps changes made through the API.
        // Remove this expression if you want CDK to own the config fully.
        ConditionExpression: "attribute_not_exists(useCaseId)",
      },
      physicalResourceId,
      ignoreErrorCodesMatching: "ConditionalCheckFailedException",
    },
    onUpdate: {
      service: "DynamoDB",
      action: "putItem",
      parameters: {
        TableName: registryTable.tableName,
        Item: item,
      },
      physicalResourceId,
    },
    onDelete: {
      service: "DynamoDB",
      action: "deleteItem",
      parameters: {
        TableName: registryTable.tableName,
        Key: { useCaseId: { S: useCaseId } },
      },
    },
    policy: cr.AwsCustomResourcePolicy.fromStatements([
      new iam.PolicyStatement({
        actions: ["dynamodb:PutItem", "dynamodb:DeleteItem"],
        resources: [registryTable.tableArn],
      }),
    ]),
  });
}
