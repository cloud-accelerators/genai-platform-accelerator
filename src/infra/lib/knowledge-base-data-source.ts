import * as crypto from "crypto";
import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import { ResourceNames } from "./names";
import { partitionOf } from "./partition";

/**
 * The SSM parameter holding the ID of the Knowledge Base's data source on the
 * knowledge bucket. It's read at runtime rather than passed between stacks,
 * because changing the data source's parser replaces it (with a new ID), and a
 * CloudFormation export can't change while another stack uses it.
 */
export function knowledgeBaseDataSourceParameterName(names: ResourceNames): string {
  return `/${names.name("knowledge-base-data-source")}`;
}

/** Lets a Lambda read the data source parameter, named in its `BEDROCK_KB_DATA_SOURCE_PARAMETER`. */
export function knowledgeBaseDataSourceReadStatement(stack: cdk.Stack, names: ResourceNames): iam.PolicyStatement {
  return new iam.PolicyStatement({
    sid: "ReadKnowledgeBaseDataSource",
    actions: ["ssm:GetParameter"],
    resources: [
      `arn:${partitionOf(stack)}:ssm:${stack.region}:${stack.account}:parameter${knowledgeBaseDataSourceParameterName(names)}`,
    ],
  });
}

/**
 * The name of the data source the Foundation stack creates. A parsing model adds
 * a suffix from its ID, because changing the parser replaces the data source and
 * the new one is created while the old one, whose name it can't share, still exists.
 * Without one, the name stays as it always was, so the data source isn't replaced.
 */
export function knowledgeBaseDataSourceName(parsingModelId: string | undefined): string {
  if (!parsingModelId) {
    return "accelerator-knowledge";
  }
  return `accelerator-knowledge-${crypto.createHash("sha256").update(parsingModelId).digest("hex").slice(0, 8)}`;
}
