# Choosing an Encryption Key

Every store the platform writes to is encrypted at rest. By default, each AWS service encrypts with keys it manages for you. Some organisations must control the key themselves, to rotate it, audit every use of it or revoke access, and `kmsEncryptionKey` in `env.<env>.json` lets them. This guide helps you choose a setting, set up a key of your own, and says what happens to the key when a deployment is removed. The setting's row is in the [configuration reference](../configuration.md#infrastructure).

---

## Which to choose

| Your situation | Set `kmsEncryptionKey` to | What happens |
|---|---|---|
| No rule says who must hold the key, or you're trying the platform out | `aws-managed` (the default) | Each service uses keys AWS manages. Nothing to set up, and no key to look after or pay for |
| You must control the key, and your organisation doesn't provide one | `create` | The Foundation stack creates one customer managed key in the deployment's account, with yearly rotation on. You can audit, disable or tighten it like any key of yours |
| Your Landing Zone or security team provides keys, perhaps from a central security account | The key's ARN | The deployment uses that key. Its owner keeps control of it and of its policy, and the platform never deletes it |

Synth warns when a production deployment (`deploymentType` `prod`) keeps `aws-managed`, since production data is usually held to a stricter rule.

`create` makes the key in the deployment's own account and Region. To hold the key in a separate account, create it there and give its ARN. AgentCore Memory only accepts a key in its own account, so with a key from another account, Memory keeps the AWS-managed key, and synth warns about it.

**Choose before the first deploy.** The S3 Vectors bucket, the OpenSearch Serverless collection and AgentCore Memory can only be given a key when they're created, and their names are fixed, so the deploy fails rather than replacing them. To change the setting on a running deployment, [remove the deployment](deployment.md#removing-a-deployment) and deploy it again, then upload its documents again; memories of users are lost. The buckets, tables, queues, log groups, topics and state machines change in place: what they already hold stays readable, and only what's written after uses the new key.

## What the key encrypts

With `create` or a key's ARN, the key encrypts:

- the knowledge and feedback S3 buckets, with S3 Bucket Keys to keep the number of KMS requests down
- every DynamoDB table: conversations, the registry, the audit log, the cache, the review queue and the rest
- the ingestion and feedback SQS queues, and their dead-letter queues
- the vector store: the S3 Vectors bucket and every index in it, or the OpenSearch Serverless collection
- the Bedrock Knowledge Base's data, which is kept in the S3 Vectors bucket, and the documents its ingestion holds while it reads them
- AgentCore Memory, the long-term memory of each user, unless the key is in another account
- every CloudWatch log group in the stacks, and the ones API Gateway and AgentCore Runtime create for their own logs, which can hold questions and answers
- the SNS topics for alerts, review requests and review outcomes
- the state of the review and agent workflows in Step Functions, which carries questions and answers from one step to the next

## Using a key of your own

The key must be a symmetric encryption key in the deployment's Region; synth refuses one in another Region, or an alias instead of the key's ARN. The deployment's roles get permission to use it through their own IAM policies, which the stacks write, so the key's policy only has to let the deployment's account use it, and let S3 send bucket events to the queues.

**A key in the deployment's account.** A key with the default key policy, which lets the account's IAM policies grant its use, needs more statements, because some AWS services use the key as themselves rather than as the deployment's roles:

| Service principal | Why it uses the key |
|---|---|
| `cloudwatch.amazonaws.com` | Alarms publish to the encrypted alert topic |
| `delivery.logs.amazonaws.com` | Writes the Step Functions workflows' execution logs |
| `events.amazonaws.com` | The rule for AWS Health events about Bedrock publishes to the alert topic |
| `indexing.s3vectors.amazonaws.com` | Indexes the vectors in the S3 Vectors bucket |
| `logs.<region>.amazonaws.com` | Encrypts and reads the log groups |
| `s3.amazonaws.com` | Sends bucket events to the queues |

Synth prints each statement, with its conditions, as a warning. With `create`, the stacks add them to the key's policy themselves.

**A key in another account.** Its policy also needs a statement letting the deployment's account use it. Replace `111122223333` with the deployment's account:

```json
{
  "Sid": "AllowGenAIAcceleratorAccount",
  "Effect": "Allow",
  "Principal": { "AWS": "arn:aws:iam::111122223333:root" },
  "Action": ["kms:Decrypt", "kms:Encrypt", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:DescribeKey", "kms:CreateGrant"],
  "Resource": "*"
}
```

DynamoDB uses `kms:CreateGrant` to give itself access to the key for its own background work.

**Keep the key enabled.** A key that's disabled, scheduled for deletion or no longer allowed in its policy stops the deployment reading its own data: questions fail, uploads stop being indexed, logs stop being written and alarms stop sending email. DynamoDB archives a table it can't use for seven days, and a new table then has to be [restored from the backup it makes](../runbooks/restoring-data.md#a-whole-table).

## When a deployment is removed

A key the platform created is kept when its stack is deleted, like the buckets and tables it encrypts: deleting it with the stack would leave that data unreadable. [`teardown_environment.py`](deployment.md#removing-a-deployment) removes it last, once the data it encrypted is gone. It deletes the key's alias and schedules the key's deletion, and KMS waits 30 days before deleting it. The script prints the two commands that cancel the deletion and enable the key again, in case you still need it, for example for a copy of the data you made yourself.

The script only deletes a key when `kmsEncryptionKey` is `create` and the key carries the platform's `accelerator:created-by` tag for this `appName`. A key given by its ARN is never deleted.

## Costs

`aws-managed` costs nothing extra. A customer managed key costs about $1 a month, plus $0.03 for each 10,000 requests. S3 Bucket Keys and DynamoDB's own caching keep the number of requests low, so for most deployments the key costs little more than its monthly charge.
