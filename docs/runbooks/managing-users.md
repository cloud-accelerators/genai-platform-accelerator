# Managing Users

How to add, change and remove the people who use a deployment with `authMode: "cognito"`. With `oidc` or `iam`, users live in your identity provider or IAM, and with `api-key` there are no individual users, so this runbook doesn't apply.

The user pool has no self sign-up and requires MFA with an authenticator app. Every user is created by an administrator.

**Every signed-in user can do everything.** The API checks only that a caller is signed in, so any user can ask questions, approve or reject reviews, and change use cases. Reviewer and admin roles are roadmap item 41 in the [requirements](../requirements.md); until then, only add people you'd trust with all three.

---

## Setup

Run from the repository root, once per terminal:

```bash
export AWS_PAGER=""
ENV=dev
REGION=$(node -p "require('./src/infra/config/env.${ENV}.json').region")
out() { aws cloudformation describe-stacks --region ${REGION} --stack-name $1 \
          --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
POOL=$(out GenaiAcceleratorSecurity-${ENV} UserPoolId)
USER_TOPIC=$(out GenaiAcceleratorOrchestration-${ENV} UserTopicArn)
EXPERT_TOPIC=$(out GenaiAcceleratorOrchestration-${ENV} ExpertTopicArn)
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

Cognito emails the user a temporary password, valid for 7 days. On their first sign-in, through your UI or the [example frontends](../guides/example-frontends.md), they choose a new password (at least 12 characters, with upper and lower case, a number and a symbol) and scan a QR code to set up MFA in an authenticator app.

For a scripted test user without an inbox, follow steps 1–2 of the [smoke test](../guides/smoke-test.md) instead.

### Send them their review outcomes

When an answer is escalated, the outcome goes to the user topic with the asker's Cognito user ID attached. Subscribe each user with a filter policy on their ID, so they get only their own outcomes:

```bash
SUB=$(aws cognito-idp admin-get-user --region ${REGION} --user-pool-id ${POOL} --username ${USER_EMAIL} \
  --query "UserAttributes[?Name=='sub'].Value | [0]" --output text)
aws sns subscribe --region ${REGION} --topic-arn ${USER_TOPIC} --protocol email \
  --notification-endpoint ${USER_EMAIL} --attributes "{\"FilterPolicy\":\"{\\\"userId\\\":[\\\"${SUB}\\\"]}\"}"
```

SNS emails them a confirmation link; nothing arrives until they click it. A subscription without a filter policy gets every user's outcomes, which is only useful for testing.

### Make them a reviewer

Review requests go to the expert topic, which `hitlNotificationEmail` is subscribed to at deploy time. To send them to another reviewer too:

```bash
aws sns subscribe --region ${REGION} --topic-arn ${EXPERT_TOPIC} --protocol email --notification-endpoint ${USER_EMAIL}
```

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

Deleting the user doesn't delete what they did. Their conversation turns expire after 7 days and their audit records after 90. To erase a conversation sooner, for example for a GDPR request, call `DELETE /sessions/{sessionId}` (README, API reference).
