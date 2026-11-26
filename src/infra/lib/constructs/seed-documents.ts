import * as cdk from "aws-cdk-lib";
import * as logs from "aws-cdk-lib/aws-logs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import { Construct } from "constructs";

/** Props for {@link SeedDocuments}. */
export interface SeedDocumentsProps {
  /** The knowledge bucket (`fo.knowledgeBucket`). */
  knowledgeBucket: s3.IBucket;
  /** The use case whose folder, `documents/<useCaseId>/`, the documents go into. */
  useCaseId: string;
  /** Local folder holding the documents, relative to `src/infra`, such as `"../../docs/examples/sample-documents"`. */
  path: string;
  /** File names in `path` to upload. Defaults to every file in it. */
  files?: string[];
}

/** The id of the one log group a stack's document uploads share. */
const LOG_GROUP_ID = "SeedDocumentsLogGroup";

/**
 * Uploads documents to a use case's folder in the knowledge bucket when the
 * stack is deployed, so ingestion indexes them as if they'd been uploaded by hand.
 *
 * It only ever adds and replaces its own files. Other files in the folder,
 * such as ones uploaded later through the admin console, are never deleted
 * (`prune: false`), and deleting the stack leaves every document in place
 * (`retainOnDelete: true`). The upload runs again only when the files change;
 * a changed file replaces the copy in the bucket, which ingestion re-indexes.
 *
 * Usage:
 *   new SeedDocuments(this, "HrPolicy", {
 *     knowledgeBucket: fo.knowledgeBucket,
 *     useCaseId: "hr-assistant",
 *     path: "../../docs/examples/sample-documents",
 *     files: ["hr-policy.txt"],
 *   });
 */
export class SeedDocuments extends Construct {
  constructor(scope: Construct, id: string, props: SeedDocumentsProps) {
    super(scope, id);

    // Every upload in a stack runs on one CDK-provided Lambda, so they share
    // one log group, kept for a year like the platform's own Lambdas
    const stack = cdk.Stack.of(this);
    const logGroup = (stack.node.tryFindChild(LOG_GROUP_ID) as logs.ILogGroup | undefined)
      ?? new logs.LogGroup(stack, LOG_GROUP_ID, { retention: logs.RetentionDays.ONE_YEAR });

    // Leave out every file but the ones named
    const exclude = props.files ? ["*", ...props.files.map((file) => `!${file}`)] : undefined;

    new s3deploy.BucketDeployment(this, "Upload", {
      sources: [s3deploy.Source.asset(props.path, { exclude })],
      destinationBucket: props.knowledgeBucket,
      destinationKeyPrefix: `documents/${props.useCaseId}/`,
      prune: false,
      retainOnDelete: true,
      logGroup,
    });
  }
}
