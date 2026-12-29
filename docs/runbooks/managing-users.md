# Managing Users

How to add, change and remove the people who use a deployment with `authMode: "cognito"`. With `oidc` or `iam`, users live in your identity provider or IAM, and with `api-key` there are no individual users, so this runbook doesn't apply.

The user pool has no self sign-up and requires MFA with an authenticator app. Every user is created by an administrator.

**A new user can ask questions, and nothing more.** Changing use cases needs the administrator group and deciding reviews the reviewer group ([Roles](#roles-administrators-and-reviewers)). Each use case says who may ask it: everyone signed in, or only certain groups ([groups for use case access](#groups-for-use-case-access)). A new user can ask any that's open to everyone.

---

## Setup

Run from the repository root, in the virtual environment, once per terminal:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
out() { aws cloudformation describe-stacks --region ${REGION} --stack-name $1 \
          --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
POOL=$(out ${STACK}Security-${ENV} UserPoolId)
USER_TOPIC=$(out ${STACK}Orchestration-${ENV} UserTopicArn)
EXPERT_TOPIC=$(out ${STACK}Orchestration-${ENV} ExpertTopicArn)
```

Then set the address of the user you're working on:

```bash
USER_EMAIL=someone@example.com
```

## List users

```bash
aws cognito-idp list-users --region ${REGION} --user-pool-id ${POOL} \
  --query "Users[].[Attributes[?Name=='email'].Value | [0], UserStatus, Enabled]" --output table
```

`FORCE_CHANGE_PASSWORD` means the user hasn't signed in yet. `CONFIRMED` users have set their own password.

## Add a user

```bash
aws cognito-idp admin-create-user --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL} \
  --user-attributes Name=email,Value=${USER_EMAIL} Name=email_verified,Value=true
```

Cognito emails the user a temporary password, valid for 7 days. On their first sign-in, through your UI, they choose a new password (at least 12 characters, with upper and lower case, a number and a symbol) and scan a QR code to set up MFA in an authenticator app.

For a scripted test user without an inbox, see [A test user for scripts](#a-test-user-for-scripts) instead.

### Send them their review outcomes

When an answer is escalated, the outcome goes to the user topic with the asker's Cognito user ID attached. Subscribe each user with a filter policy on their ID, so they get only their own outcomes:

```bash
SUB=$(aws cognito-idp admin-get-user --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL} \
  --query "UserAttributes[?Name=='sub'].Value | [0]" --output text)
aws sns subscribe --region ${REGION} --topic-arn ${USER_TOPIC} --protocol email \
  --notification-endpoint ${USER_EMAIL} --attributes "{\"FilterPolicy\":\"{\\\"userId\\\":[\\\"${SUB}\\\"]}\"}"
```

SNS emails them a confirmation link; nothing arrives until they click it. A subscription without a filter policy gets every user's outcomes, which is only useful for testing.

## Roles: administrators and reviewers

Only members of an administrator group can register or change use cases, and only members of a reviewer group (or administrators) can decide human reviews ([Roles and access](../guides/sign-in-and-access.md#roles-and-access)). The Security stack creates the groups named in `adminGroups` and `reviewerGroups`, by default `admins` and `reviewers`, in the user pool it creates; with your own pool (`cognitoUserPoolId`), create them first with `aws cognito-idp create-group`.

```bash
aws cognito-idp admin-add-user-to-group --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL} --group-name admins
aws cognito-idp admin-add-user-to-group --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL} --group-name reviewers
aws cognito-idp admin-list-groups-for-user --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL}
```

A token carries the groups the user had when they signed in, so the user signs out and in again to pick up a change. To take a role away, use `admin-remove-user-from-group`; tokens they already hold keep the role until they expire, within an hour.

Reviewers can't decide reviews of their own questions, so someone who asks questions and reviews needs at least one other reviewer to decide theirs.

### Send them review requests

Review requests go to the expert topic, which `hitlNotificationEmail` is subscribed to at deploy time. To send them to another reviewer too:

```bash
aws sns subscribe --region ${REGION} --topic-arn ${EXPERT_TOPIC} --protocol email --notification-endpoint ${USER_EMAIL}
```

## Groups for use case access

Each use case says who may ask it in its `allowedGroups`: `["*"]` for everyone signed in, or groups such as `["hr-staff"]` ([Roles and access](../guides/sign-in-and-access.md#roles-and-access)). Use cases are registered at runtime, so their groups aren't created by a deploy: create each one once, then add its members.

```bash
aws cognito-idp create-group --region ${REGION} --user-pool-id ${POOL} --group-name hr-staff --description "May ask the HR use cases"
aws cognito-idp admin-add-user-to-group --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL} --group-name hr-staff
```

Administrators aren't let into a use case by their role: an administrator who needs to ask one limited to `hr-staff` adds themselves to `hr-staff`. As with roles, the user signs out and in again to pick up a new group, and a removed one lasts until their token expires, within an hour.

With `oidc`, the groups come from your identity provider's groups or app roles instead (`oidcGroupsClaim`); with `iam` or `api-key`, from `principalGroups`.

## A test user for scripts

To call the API from the command line, for example to try the README's commands or [the examples](../examples/README.md), use a test user with no inbox: `system-test@example.com`, the user the [system tests](../guides/testing.md#system-tests) sign in as. A system test run creates it in the first administrator group, so it can register use cases, with its password and MFA secret in `~/.accelerator`; if you've run them, skip to getting a token.

To create it by hand instead, with an address that isn't a real person's account. The `!` in the password is in single quotes because inside double quotes zsh reads it as a history reference:

```bash
SECRETS=~/.accelerator; mkdir -p ${SECRETS} && chmod 700 ${SECRETS}
TEST_USER=system-test@example.com
printf '%s' "T$(openssl rand -hex 12)"'!a9' > ${SECRETS}/system-test-password && chmod 600 ${SECRETS}/system-test-password
aws cognito-idp admin-create-user --region ${REGION} --user-pool-id ${POOL} \
  --username ${TEST_USER} --message-action SUPPRESS \
  --user-attributes Name=email,Value=${TEST_USER} Name=email_verified,Value=true
aws cognito-idp admin-set-user-password --region ${REGION} --user-pool-id ${POOL} \
  --username ${TEST_USER} --password "$(cat ${SECRETS}/system-test-password)" --permanent
aws cognito-idp admin-add-user-to-group --region ${REGION} --user-pool-id ${POOL} \
  --username ${TEST_USER} --group-name admins
```

The pool requires MFA with an authenticator app and SRP sign-in, which the AWS CLI can't do on its own; `src/scripts/get_test_token.py` does both. On the first run it sets up MFA and saves the secret, and afterwards uses it. Run it in the project's virtual environment, which has its `pycognito` and `pyotp` packages:

```bash
CLIENT=$(out ${STACK}Security-${ENV} UserPoolClientId)
python src/scripts/get_test_token.py --region ${REGION} --user-pool-id ${POOL} --client-id ${CLIENT} \
  --username system-test@example.com --password-file ~/.accelerator/system-test-password \
  --totp-secret-file ~/.accelerator/system-test-totp > ~/.accelerator/id-token
TOKEN=$(cat ~/.accelerator/id-token)
```

The token is about 1,100 characters and lasts an hour; run the command again for a new one. Send it as `Authorization: Bearer ${TOKEN}`. To remove the test user, see [Test data and clean-up](../guides/testing.md#test-data-and-clean-up).

## Forgotten password

The user can reset it themselves with "Forgot your password?" on the sign-in page; Cognito emails them a code. Or give them a new temporary password, which they replace at their next sign-in:

```bash
aws cognito-idp admin-reset-user-password --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL}
```

## Lost authenticator app

Turn off the user's authenticator so they set up a new one at their next sign-in. MFA is still required, so the sign-in page shows a new QR code after their password:

```bash
aws cognito-idp admin-set-user-mfa-preference --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL} \
  --software-token-mfa-settings Enabled=false,PreferredMfa=false
```

Check it's really them first: whoever signs in next with their password gets to set up the new authenticator.

## Remove a user

To block someone straight away, disable them and end their sessions. A token they already hold keeps working until it expires, within an hour:

```bash
aws cognito-idp admin-disable-user --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL}
aws cognito-idp admin-user-global-sign-out --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL}
```

A disabled user can be turned back on with `admin-enable-user`. To remove them for good:

```bash
aws cognito-idp admin-delete-user --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL}
```

Then remove their SNS subscriptions:

```bash
aws sns list-subscriptions-by-topic --region ${REGION} --topic-arn ${USER_TOPIC} \
  --query "Subscriptions[?Endpoint=='${USER_EMAIL}'].SubscriptionArn" --output text
aws sns list-subscriptions-by-topic --region ${REGION} --topic-arn ${EXPERT_TOPIC} \
  --query "Subscriptions[?Endpoint=='${USER_EMAIL}'].SubscriptionArn" --output text
```

and run `aws sns unsubscribe --region ${REGION} --subscription-arn` with each ARN they print. An unconfirmed subscription prints `PendingConfirmation` instead of an ARN; it can't be removed, and expires after 3 days.

Deleting the user doesn't delete what they did. A user can erase one of their conversations, for example for a GDPR request, with `DELETE /sessions/{sessionId}` (see the [API reference](../api-reference.md#erasing-a-session)); the table below shows what it deletes and what stays.

## What an erasure request deletes

`DELETE /sessions/{sessionId}` erases one session of the user who calls it: it's signed in as that user, and only their own data is touched. There's no way yet for an administrator to erase a session on someone's behalf, or to erase everything about a person at once, across every use case. Deleting a use case for good does delete every conversation with it, and the AgentCore Memory taken from them, for all its users ([removing a use case](../guides/building-use-cases.md#removing-a-use-case)).

| Data | After `DELETE /sessions/{sessionId}` | Otherwise kept for |
|---|---|---|
| A memory AgentCore was still extracting when the request arrived, a few minutes after the last question | Missed; send the request again a few minutes later | 90 days |
| AgentCore logs: the Strands container's and the managed-agent harness's. They're set not to hold questions or answers | Kept | `logRetentionDays`, 90 days by default |
| AgentCore Memory events: the session's questions and answers | Deleted | 90 days |
| Async results of agent and pipeline answers | Kept | 24 hours |
| Audit records (`<appName>-metrics`): the question and answer of each request, unless `enablePiiScrubbing` removes the personal data it detects first, or stores `[SCRUB_FAILED]` if it can't check the text | Kept | 90 days |
| Bedrock invocation logs, only with `enableInvocationLogging`: **every prompt and answer in full** | Kept | `logRetentionDays`, 90 days by default |
| Cached answers (`<appName>-semantic-cache`), shared by everyone who asks the same thing | Kept | `semanticCacheTtlSeconds`, 24 hours by default |
| Conversation turns and the conversation's title, the start of its first question (`<appName>-conversations`) | Deleted | 7 days after it was last used |
| Human reviews of the session's answers (`<appName>-hitl-queue`), with the question and answer | Kept | Until deleted by hand |
| Lambda logs and Step Functions error logs. They can hold user IDs, and error messages can include part of a question or answer. The platform doesn't log whole questions or answers, and Step Functions leaves inputs and outputs out | Kept | `logRetentionDays`, 90 days by default |
| Memories AgentCore extracted from the session, used only by that use case | Deleted | 90-day expiry. It may start again if AgentCore updates the memory |
| Old versions of replaced or deleted files in the knowledge and feedback buckets | Kept | 90 days after the file is replaced or deleted. S3 can take a little longer to remove them |
| Point-in-time recovery copies of the conversations, audit record, cache and review queue tables. Deleted items can be restored from them, so [leave out what users erased](restoring-data.md#items-in-a-table) when restoring, or repeat the erasures afterwards | Kept | 35 days |
| REST and WebSocket API logs. The access logs hold IP addresses, and the REST API's execution logs are set not to record full requests and responses | Kept | `logRetentionDays`, 90 days by default |
| Reviewed answers added to the knowledge base, and their saved copies in the feedback bucket. They hold the reviewer's general question and the approved answer, not the user's question, but the reviewer could have missed a personal detail | Kept | Until removed ([removing every copy](feedback-loop-failures.md#removing-every-copy-of-a-correction)) |
| Step Functions history of agent requests and human reviews, with the question and answer | Kept | 90 days after the run ends |
| X-Ray traces. An error's message can include part of a question or answer | Kept | 30 days |

### Data a use case's tools hold

The table covers only what the platform stores. An agent's tools can keep personal data of their own: a Gateway tool, an MCP server or an agent Lambda that saves something against the user, such as their details, orders or preferences, in its own table or system. The platform doesn't know that data exists, so none of its deletions reach it: not `DELETE /sessions/{sessionId}`, not deleting the user in Cognito, and not deleting the use case for good.

Whoever builds a tool that keeps personal data is responsible for it:

- **Key it by the caller from the signed caller assertion**, never by a user ID the model passes, so it's always the right person's data and can be found again ([tools that act for the signed-in user](../architecture/agentcore.md#tools-that-act-for-the-signed-in-user)).
- **Keep only what the tool needs, for a stated time.** Give the data an expiry, such as a DynamoDB time to live, and don't log tool arguments that hold personal data.
- **Provide a way to erase it.** Either give users a tool that deletes everything the tool holds about them, acting only for the verified caller and confirming first, or give administrators a procedure that deletes a person's data by their user ID (the `sub` in their token).
- **Add it to your erasure procedure.** A request to erase everything about a person needs the platform's steps above and each tool's own.
- **Keep data that shouldn't be in a conversation out of it.** Anything a user types is stored as they typed it, in the conversation and the audit record. Collect high-risk data, such as passport or payment details, outside the assistant; pre-validation refuses a question with a passport, card or social security number before anything is stored, and a use case can have a guardrail of its own (`guardrailId`) that blocks more.

