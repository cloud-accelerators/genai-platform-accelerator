import * as iam from "aws-cdk-lib/aws-iam";

/**
 * Data-plane access to the S3 Vectors bucket and every index in it, for Lambdas
 * that use the shared S3VectorStore: ingestion and feedback-loop write vectors,
 * inbound-rag queries them. CreateIndex is included because S3VectorStore creates
 * a use case's index the first time something is written to it.
 */
export function s3VectorsAccessStatement(vectorBucketArn: string): iam.PolicyStatement {
  return new iam.PolicyStatement({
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
}
