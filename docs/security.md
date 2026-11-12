# Security

What the AWS GenAI Accelerator secures itself, what it expects from your AWS Landing Zone, where sensitive values are kept, what its audit records are and aren't, and what it doesn't provide yet. For a security incident on a running deployment, see the [Security Incident Response](runbooks/security-incident-response.md) runbook.

---

## Built into the platform

| Control | Implementation |
|---|---|
| Authentication | Cognito JWT, OIDC (any JWKS IdP), IAM SigV4, or API keys — selectable per deployment |
| Network perimeter | AWS WAF (OWASP managed rules + rate limiting) in front of the REST API in every network mode. The WebSocket API (`regional-waf` only) can't have WAF; `$connect` requires sign-in, and the stage has no throttling of its own |
| Input validation | Comprehend (PII detection + language check). Rekognition image moderation is built but not yet used: requests can't carry an image yet |
| Content policy | Bedrock Guardrails: topic deny, PII block/anonymise, competitor blocking, prompt injection, grounding checks |
| Audit | Per-request audit record in DynamoDB (`genai-accelerator-metrics`), kept 90 days; optional PII scrubbing via Comprehend. Not tamper-proof: platform Lambdas can update and delete records |
| Erasure | `DELETE /sessions/{sessionId}` lets a user erase one of their sessions: its conversation turns and their AgentCore Memory for it, and nobody else's. Audit records and reviews of its answers stay ([what an erasure request deletes](runbooks/managing-users.md#what-an-erasure-request-deletes)) |
| Network egress | With `serviceNetwork: "public"`, the Lambdas run outside any VPC and call AWS services over their public endpoints (TLS, IAM-signed). With the default `"vpc"`: gateway endpoints for S3 and DynamoDB; interface endpoints for Bedrock Runtime and Textract, plus Comprehend when pre-validation or PII scrubbing is on, API Gateway (`execute-api`) in the private network modes, and OpenSearch Serverless when it's the backend. Calls to other AWS services — for example Rekognition, AppConfig, SNS, Step Functions, S3 Vectors, AgentCore, Bedrock Knowledge Bases and Prompt Management — leave through the VPC's NAT or other egress |
| IAM | Per-trust-boundary Lambda execution roles; no wildcard resource policies |
| Secrets | Model IDs, thresholds, and guardrail config are CDK config — no API keys in code |

## Assumed from your Landing Zone

The platform is designed to sit on top of an existing AWS Landing Zone. The following controls are **not duplicated** — they are expected to exist at the organisation level:

- CloudTrail organisation-level logging
- AWS Config rules for baseline resource compliance
- Service Control Policies (SCPs) for account-level guardrails
- Network baseline: VPC, subnets, NACLs, and any Transit Gateway or Direct Connect routing
- Security Hub standards (FSBP, CIS)
- GuardDuty threat detection
- Amazon ECR image scanning: the Strands container image is pushed to the CDK bootstrap repository, which doesn't scan on its own; turn on basic scanning on push, or enhanced scanning through Amazon Inspector ([Image scanning](runbooks/agentcore-container-deployment.md#image-scanning))

## Secrets and sensitive values

The platform is designed to avoid application-level secrets wherever possible by using IAM roles throughout. Every AWS service call — Bedrock, DynamoDB, S3, S3 Vectors, OpenSearch Serverless (SigV4), SQS, SNS, AppConfig, AgentCore — is authenticated via the Lambda execution role, or the AgentCore Runtime's role for the shared Strands container. Agent tools behind an AgentCore Gateway keep their credentials in the Gateway: the container signs in to it with its runtime role, so no tool secret is in the container. MCP servers connected directly (`mcpServers`) take any secrets from the container's environment instead ([MCP server secrets](runbooks/agentcore-container-deployment.md#mcp-server-secrets)).

The three places where sensitive values do exist:

| What | Storage | Notes |
|---|---|---|
| Deployment config (`env.dev.json`) | Local disk only | Never committed. Contains infra IDs and email addresses — not credentials, but sensitive enough to keep out of source control. |
| API Gateway API key (`authMode=api-key`) | AWS-managed | Only the key ID is emitted as a CloudFormation output. The key value is retrieved post-deploy: `aws apigateway get-api-key --api-key-id {id} --include-value`. Never stored in code or config files. |
| OIDC issuer URL and audience (`authMode=oidc`) | `env.dev.json` → Lambda env var | Not truly secret (both are public OIDC metadata), but appear as plaintext Lambda environment variables. |

The platform has **no pattern for external credentials** — credentials needed to call systems outside AWS (CRMs, ticketing, third-party APIs). It's planned; see the [requirements](requirements.md).

## Audit records

Every request writes an audit record (user, use case, question, answer, sources, tokens, judge score, guardrail and cache outcome) to the `genai-accelerator-metrics` DynamoDB table, which has point-in-time recovery. Records expire after 90 days. They are not tamper-proof: the platform's Lambdas have read and write access to the table, and nothing stops an update or delete. Tamper-proof records and longer retention are planned (see the [requirements](requirements.md)); until then, treat the table as an operational record, not evidence.

## Explicitly not provided

| Gap | Notes |
|---|---|
| Customer-managed KMS | Data at rest in DynamoDB, S3, S3 Vectors and OpenSearch Serverless uses AWS-owned or AWS-managed keys. The stacks don't support customer-managed keys yet, which HIPAA or GDPR key control may require; they're in the [requirements](requirements.md) |
| HIPAA / PCI / FedRAMP compliance | The platform provides supporting controls — you are responsible for the full compliance posture. See [Regulated data](#regulated-data) |
| Complete erasure of a person's data | A user can erase a session, but there's no way yet for an administrator to erase a session on someone's behalf, or to erase everything about a person across every use case. A session's audit records stay for 90 days and reviews of its answers have no expiry, so an erasure request can leave personal data for longer than the month GDPR allows |
| Network-level DLP | Content inspection at the network layer is outside scope |
| CloudFormation Guard rules | Compliance enforcement is expected from your Landing Zone's Config rules and SCPs |

## Regulated data

A use case whose answers hold health or other special-category data needs more than the defaults. Before accepting one:

- **Agreements:** for HIPAA, accept the AWS Business Associate Addendum in AWS Artifact, and use only HIPAA-eligible services. Check each service the deployment uses against AWS's HIPAA eligible services list; newer ones, such as S3 Vectors and AgentCore, may not be on it yet.
- **Keys:** use customer-managed KMS keys, which the stacks don't support yet.
- **Where the data goes:** turn on audit PII scrubbing and turn the semantic cache off (a per-user cache isn't built yet). Review emails include the question and draft answer, so keep human review off until they carry only a link.
- **Retention:** audit records expire after 90 days, shorter than most health-record rules.
- **Clinical safety:** in the UK, a patient-facing assistant needs a clinical safety case (DCB0129 and DCB0160) and the NHS DSP Toolkit; whether it counts as a medical device is the deployer's assessment.

A checked baseline and a full guide are planned (see the [requirements](requirements.md)).
