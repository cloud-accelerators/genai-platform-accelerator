import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as opensearch from "aws-cdk-lib/aws-opensearchserverless";
import { Construct } from "constructs";
import { ResourceNames } from "./names";

/** The name of the OpenSearch Serverless collection Foundation creates for the `opensearch` backend. */
export function openSearchCollectionName(names: ResourceNames): string {
  return names.name("kb");
}

/**
 * Lets these roles use the knowledge collection: `aoss:APIAccessAll` in IAM, and
 * a data access policy that names them, as OpenSearch Serverless needs both.
 *
 * Each stack makes its own policy (`<appName>-data-<suffix>`, at most 32
 * characters), so Foundation never needs another stack's roles.
 *
 * @param suffix the stack's part of the policy name, at most 6 characters
 */
export function grantOpenSearchAccess(scope: Construct, names: ResourceNames, collectionArn: string,
  suffix: string, roles: iam.IRole[]): void {
  for (const role of roles) {
    role.addToPrincipalPolicy(new iam.PolicyStatement({
      sid: "OpenSearch",
      actions: ["aoss:APIAccessAll"],
      resources: [collectionArn],
    }));
  }
  const collection = openSearchCollectionName(names);
  new opensearch.CfnAccessPolicy(scope, "OpenSearchDataAccessPolicy", {
    name: names.name(`data-${suffix}`),
    type: "data",
    description: "The platform's Lambdas: create, search, write to and delete the knowledge indexes",
    policy: cdk.Stack.of(scope).toJsonString([{
      Rules: [{
        ResourceType: "index",
        Resource: [`index/${collection}/*`],
        Permission: [
          "aoss:CreateIndex",
          "aoss:DeleteIndex",
          "aoss:UpdateIndex",
          "aoss:DescribeIndex",
          "aoss:ReadDocument",
          "aoss:WriteDocument",
        ],
      }],
      Principal: roles.map(role => role.roleArn),
    }]),
  });
}
