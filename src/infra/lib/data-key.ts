import * as cdk from "aws-cdk-lib";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";
import * as kms from "aws-cdk-lib/aws-kms";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as sqs from "aws-cdk-lib/aws-sqs";
import { Construct } from "constructs";
import { AcceleratorConfig, appName, kmsEncryptionKey } from "./config";
import { resourceNames } from "./names";
import { partitionOf } from "./partition";

/**
 * The tag on a key the platform created, whose value is the deployment's
 * `appName`. The teardown script deletes a key only when it carries this tag.
 */
export const DATA_KEY_TAG = "accelerator:created-by";

/** The alias of the key the platform creates, without `alias/`. */
export function dataKeyAliasName(config: Pick<AcceleratorConfig, "appName">): string {
  return resourceNames(config).name("data");
}

/**
 * The customer managed key the deployment's stores are encrypted with, from
 * `kmsEncryptionKey`: a new key, an existing one, or `undefined` for the keys AWS
 * manages. Call it once, in the Foundation stack, and pass the key on.
 *
 * A key it creates rotates every year and, like the buckets and tables it
 * encrypts, is kept when the stack is deleted, with its alias: deleting it with
 * the stack would leave the kept data unreadable. The teardown script deletes
 * both. It keeps the default key policy, which lets the account's IAM policies
 * grant its use, so the grant helpers of buckets, tables and queues add what
 * each role needs.
 */
export function dataKey(scope: Construct, config: AcceleratorConfig): kms.IKey | undefined {
  const choice = kmsEncryptionKey(config);
  if (choice.kind === "aws-managed") return undefined;
  if (choice.kind === "existing") return kms.Key.fromKeyArn(scope, "DataKey", choice.keyArn);

  const key = new kms.Key(scope, "DataKey", {
    description: `Encrypts the ${appName(config)} deployment's data (kmsEncryptionKey: create)`,
    enableKeyRotation: true,
    removalPolicy: cdk.RemovalPolicy.RETAIN,
  });
  cdk.Tags.of(key).add(DATA_KEY_TAG, appName(config));
  new kms.Alias(scope, "DataKeyAlias", {
    aliasName: `alias/${dataKeyAliasName(config)}`,
    targetKey: key,
    removalPolicy: cdk.RemovalPolicy.RETAIN,
  });
  return key;
}

/** A bucket's encryption settings: the deployment's key with S3 Bucket Keys, or S3-managed keys. */
export function bucketEncryption(key: kms.IKey | undefined): Pick<s3.BucketProps, "encryption" | "encryptionKey" | "bucketKeyEnabled"> {
  return key
    ? { encryption: s3.BucketEncryption.KMS, encryptionKey: key, bucketKeyEnabled: true }
    : { encryption: s3.BucketEncryption.S3_MANAGED };
}

/** A table's encryption settings: the deployment's key, or the AWS managed key. */
export function tableEncryption(key: kms.IKey | undefined): Pick<dynamodb.TableProps, "encryption" | "encryptionKey"> {
  return key
    ? { encryption: dynamodb.TableEncryption.CUSTOMER_MANAGED, encryptionKey: key }
    : { encryption: dynamodb.TableEncryption.AWS_MANAGED };
}

/** A queue's encryption settings: the deployment's key, or SQS-managed keys. */
export function queueEncryption(key: kms.IKey | undefined): Pick<sqs.QueueProps, "encryption" | "encryptionMasterKey"> {
  return key
    ? { encryption: sqs.QueueEncryption.KMS, encryptionMasterKey: key }
    : { encryption: sqs.QueueEncryption.SQS_MANAGED };
}

/**
 * Sends a bucket's events to a queue, like CDK's `SqsDestination`, for a bucket
 * encrypted with the same key as the queue.
 *
 * `SqsDestination` lets S3 use the queue's key only for the bucket's ARN, read
 * from the bucket, while the bucket reads the key's ARN: each depends on the
 * other and CloudFormation can't deploy them. This one names the bucket's ARN
 * from its fixed name, and allows only this account's bucket. An existing key's
 * policy can't be changed here, so synth warns with the statement its owner adds.
 */
export class QueueDestination implements s3.IBucketNotificationDestination {
  /**
   * @param queue the queue the events go to
   * @param bucketName the bucket's name, as a plain string, not read from the bucket
   */
  constructor(private readonly queue: sqs.IQueue, private readonly bucketName: string) {}

  /** Lets S3 send this bucket's events to the queue and use its key; called by `addEventNotification`. */
  bind(scope: Construct, _bucket: s3.IBucket): s3.BucketNotificationDestinationConfig {
    const stack = cdk.Stack.of(scope);
    const sourceArn = `arn:${partitionOf(stack)}:s3:::${this.bucketName}`;
    const s3Service = new iam.ServicePrincipal("s3.amazonaws.com", {
      conditions: { ArnLike: { "aws:SourceArn": sourceArn }, StringEquals: { "aws:SourceAccount": stack.account } },
    });
    this.queue.addToResourcePolicy(new iam.PolicyStatement({
      principals: [s3Service],
      actions: ["sqs:SendMessage", "sqs:GetQueueAttributes", "sqs:GetQueueUrl"],
      resources: [this.queue.queueArn],
    }));
    const key = this.queue.encryptionMasterKey;
    if (key) {
      const added = key.addToResourcePolicy(new iam.PolicyStatement({
        principals: [s3Service],
        actions: ["kms:GenerateDataKey*", "kms:Decrypt"],
        resources: ["*"],
      }), true).statementAdded;
      if (!added) {
        cdk.Annotations.of(scope).addWarningV2("accelerator:kmsEncryptionKey",
          `The key's policy must let S3 send ${this.bucketName}'s events to its queue: allow the service ` +
          `principal s3.amazonaws.com kms:GenerateDataKey* and kms:Decrypt, with the conditions ` +
          `aws:SourceArn ${sourceArn} and aws:SourceAccount ${stack.account}`);
      }
    }
    return { arn: this.queue.queueArn, type: s3.BucketNotificationDestinationType.QUEUE, dependencies: [this.queue] };
  }
}

/**
 * Lets a role use the deployment's key only through one service, such as
 * `s3vectors` or `bedrock-agentcore`, for a store that service keeps for it.
 */
export function keyUseStatement(scope: Construct, key: kms.IKey, service: string): iam.PolicyStatement {
  return new iam.PolicyStatement({
    actions: ["kms:Decrypt", "kms:GenerateDataKey"],
    resources: [key.keyArn],
    conditions: { StringEquals: { "kms:ViaService": `${service}.${cdk.Stack.of(scope).region}.amazonaws.com` } },
  });
}

/**
 * Lets S3 Vectors index vectors in the named bucket with the key. Its indexing
 * service reads the key as itself, not as the caller, so the key's policy must
 * name it; an existing key's policy can't be changed here, so synth warns with
 * the statement its owner adds.
 */
export function allowVectorIndexing(scope: Construct, key: kms.IKey, vectorBucketName: string): void {
  const stack = cdk.Stack.of(scope);
  const bucketArn = `arn:${partitionOf(stack)}:s3vectors:${stack.region}:${stack.account}:bucket/${vectorBucketName}`;
  const added = key.addToResourcePolicy(new iam.PolicyStatement({
    principals: [new iam.ServicePrincipal("indexing.s3vectors.amazonaws.com")],
    actions: ["kms:Decrypt"],
    resources: ["*"],
    conditions: {
      ArnLike: { "aws:SourceArn": [bucketArn, `${bucketArn}/*`] },
      StringEquals: { "aws:SourceAccount": stack.account },
      "ForAnyValue:StringEquals": { "kms:EncryptionContextKeys": ["aws:s3vectors:arn", "aws:s3vectors:resource-id"] },
    },
  }), true).statementAdded;
  if (!added) {
    cdk.Annotations.of(scope).addWarningV2("accelerator:kmsEncryptionKey:s3vectors",
      `The key's policy must let S3 Vectors index ${vectorBucketName}: allow the service principal ` +
      `indexing.s3vectors.amazonaws.com kms:Decrypt, with the conditions aws:SourceArn ${bucketArn} and ` +
      `${bucketArn}/*, and aws:SourceAccount ${stack.account}`);
  }
}

/**
 * The key for AgentCore Memory, which only accepts a key in its own account: the
 * deployment's key, or `undefined` for the AWS-managed key when the key is in
 * another account, which synth warns about.
 */
export function memoryKey(scope: Construct, key: kms.IKey | undefined): kms.IKey | undefined {
  if (!key) return undefined;
  const stack = cdk.Stack.of(scope);
  const keyAccount = cdk.Arn.split(key.keyArn, cdk.ArnFormat.SLASH_RESOURCE_NAME).account;
  if (keyAccount && !cdk.Token.isUnresolved(keyAccount) && !cdk.Token.isUnresolved(stack.account)
      && keyAccount !== stack.account) {
    cdk.Annotations.of(scope).addWarningV2("accelerator:kmsEncryptionKey:memory",
      `AgentCore Memory only accepts a key in its own account, and kmsEncryptionKey is in ${keyAccount}, ` +
      `so Memory keeps the AWS-managed key. Use a key in ${stack.account} to encrypt it too`);
    return undefined;
  }
  return key;
}
