import * as iam from "aws-cdk-lib/aws-iam";
import * as kms from "aws-cdk-lib/aws-kms";
import { Construct } from "constructs";
import { keyUseStatement } from "./data-key";

/**
 * Data-plane access to the S3 Vectors bucket and every index in it, for Lambdas
 * that use the shared S3VectorStore: ingestion and feedback-loop write vectors,
 * inbound-rag queries them. CreateIndex is included because S3VectorStore creates
 * a use case's index the first time something is written to it. With
 * `kmsEncryptionKey` set, also the use of its key through S3 Vectors.
 */
export function s3VectorsAccessStatements(
  scope: Construct, vectorBucketArn: string, dataKey: kms.IKey | undefined,
): iam.PolicyStatement[] {
  const access = new iam.PolicyStatement({
    sid: "S3Vectors",
    actions: [
      "s3vectors:GetIndex",
      "s3vectors:CreateIndex",
      "s3vectors:PutVectors",
      "s3vectors:GetVectors",
      "s3vectors:DeleteVectors",
      "s3vectors:QueryVectors",
    ],
    resources: [vectorBucketArn, `${vectorBucketArn}/index/*`],
  });
  // With kmsEncryptionKey set, the bucket's vectors are encrypted with its key
  return dataKey ? [access, keyUseStatement(scope, dataKey, "s3vectors")] : [access];
}
