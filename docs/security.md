# Security

What the GenAI Platform Accelerator secures itself, how it authenticates and authorises a request, what it expects from your AWS Landing Zone, where sensitive values are kept, what its audit records are and aren't, and what it doesn't provide yet. For a security incident on a running deployment, see the [Security Incident Response](runbooks/security-incident-response.md) runbook. To report a vulnerability in the accelerator itself, see [SECURITY.md](../SECURITY.md).

The platform exists so that these controls apply to every use case, whoever builds it ([Why a platform](../README.md#why-a-platform)). They address the main risks in the [OWASP Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/), and [the gaps](#explicitly-not-provided) say what isn't covered yet.

---

## Built into the platform

| Control | Implementation |
|---|---|
| Audit | Per-request audit record in DynamoDB (`<appName>-metrics`), kept 90 days; optional PII scrubbing via Comprehend, which never stores text it couldn't check. Not tamper-proof: platform Lambdas can update and delete records |
| Authentication | Cognito JWT, OIDC (any JWKS IdP), IAM SigV4, or API keys — selectable per deployment |
| Content policy | Bedrock Guardrails: topic deny, PII block/anonymise, competitor blocking and prompt-attack filtering. Personal details are masked in what the user typed, not in documents, tool results or stored copies ([what the guardrail masks](configuration.md#what-the-guardrail-masks)). Every runtime uses the guardrail's working draft, so a change applies at once, with no version to go back to ([guardrails](configuration.md#guardrails)). The guardrail doesn't check answers against their sources ([ADR-026](architecture/adr/ADR-026-no-guardrail-grounding-check.md)). The LLM judge does, when it's on in its default `grounded` mode; with the judge off, nothing does. The prompt-attack filter checks users' messages, not retrieved documents |
| Conversations | Each conversation is a session owned by the caller who started it. Only they can list, read, continue or erase it; anyone else gets `404`, as if it didn't exist, so a session ID says nothing about other people's |
| Document uploads | Only administrators can upload documents. Each upload uses a URL that works for 15 minutes and is signed for one file's name, size and type and for who asked for it, and the browser sends the file straight to S3. The listing shows who uploaded each document. Every bucket refuses requests not made over HTTPS, and keeps a replaced or deleted file for 90 days |
| Erasure | `DELETE /sessions/{sessionId}` lets a user erase one of their sessions: its conversation turns and their AgentCore Memory for it, and nobody else's. Audit records and reviews of its answers stay ([what an erasure request deletes](runbooks/managing-users.md#what-an-erasure-request-deletes)) |
| Human review | When the judge and human review are both on, an answer isn't sent to the user until the judge passes it. One sent for review is never streamed, and no part of its draft is sent unless a reviewer approves it. With either off, answers can be streamed, and low-scoring ones aren't sent for review ([streaming](configuration.md#streaming)) |
| IAM | Each Lambda has its own role. Each component can invoke only the platform Lambdas its code calls, and the Strands adapter can invoke only agents' own Lambdas, named `<appName>-strands-…`. Platform Lambdas trust what invokes them, so anyone in the account with `lambda:InvokeFunction` on them, such as an administrator, can skip the API's checks: limit who has it |
| Input validation | Comprehend refuses questions with high-risk personal details, such as card numbers, and questions in languages other than English, German, French, Spanish, Italian, Dutch and Portuguese ([pre-validation](runbooks/pre-validation-false-positives.md)). Rekognition image moderation is built but not yet used: requests can't carry an image yet |
| Long-term memory | What's remembered about a user (AgentCore Memory) stays within one use case, so a use case never gets what another learned about them, and no user gets another's. Both are part of each memory's path, and the platform checks the whole path. Memories have a 90-day expiry ([Memory](architecture/agentcore.md#memory)) |
| Model choice | With `allowedModelIds`, use cases can only use the models the deployment allows, such as the ones approved for its data; the registry refuses others, and one taken off the list later is answered with the deployment's models. IAM enforces the list as well: the platform's roles and agent Lambdas built with `StrandsUseCase` may call only those models and the embedding model. Adding a model takes a config change and a deploy; the copy in AppConfig can only narrow the list, never widen it. `modelOverrides` in AppConfig stops a model being called at once, everywhere ([configuration](configuration.md#models)) |
| Network egress | With `serviceNetwork: "public"`, the default, the Lambdas run outside any VPC and call AWS services over their public endpoints (TLS, IAM-signed). With `"vpc"`: gateway endpoints for S3 and DynamoDB; interface endpoints for Bedrock Runtime and Textract, plus Comprehend when pre-validation or PII scrubbing is on, API Gateway (`execute-api`) in the private network modes, and OpenSearch Serverless when it's the backend. Calls to other AWS services — for example AppConfig, SNS, Step Functions, S3 Vectors, AgentCore, Bedrock Knowledge Bases and Prompt Management — leave through the VPC's NAT or other egress |
| Network perimeter | AWS WAF in front of the REST API, except with `networkMode: "private"`, which leaves it to your Landing Zone. It has AWS's common rule set and a rate limit for each IP address. AWS's known bad inputs and IP reputation rule groups are optional in dev and required in production (`enableWafThreatRules`). A deployment counts as production unless its `deploymentType` is `"dev"`, whatever its environment is called. The managed rules' 8 KB body limit is counted, not blocked, so long questions and system prompts get through; each route limits its own fields instead, and API Gateway caps bodies at 10 MB. The WebSocket API (`regional-waf` only) can't have WAF; `$connect` requires sign-in, and the stage has no throttling of its own. Its access log (`/<appName>/ws-access`) records each connection, but never the sign-in token |
| Reviewed answers | An approved answer is added to the knowledge base, where other users can be given it, only if the reviewer writes a general version of the question. Comprehend checks the question for personal details and the answer for high-risk ones. Comprehend can miss things, and names and contact details are allowed in answers, so the reviewer checks both ([what's checked](api-reference.md#adding-an-answer-to-the-knowledge-base)) |
| Roles and use case access | Administrators manage use cases, reviewers decide human reviews, and each use case is open only to the groups in its `allowedGroups`, with no bypass for administrators ([below](#how-a-request-is-authenticated-and-authorised)) |
| Secrets | Model IDs, thresholds, and guardrail config are CDK config — no API keys in code |
| Storage limitation | An administrator can delete a deregistered use case for good, with its documents, index, reviewed answers, golden dataset, cached answers and every conversation with it and the AgentCore Memory taken from them, so data for a use case that's no longer needed isn't kept without purpose. Reviews and audit records stay, and a record of who deleted it ([removing a use case](guides/building-use-cases.md#removing-a-use-case)). Reusing a deregistered use case's ID brings its data back: registered for a different purpose or wider groups, its documents can reach people they weren't meant for, so delete it first ([reusing a use case ID](guides/building-use-cases.md#removing-a-use-case)) |
| Vector store access | Each Lambda that stores or searches documents has IAM permission on that store only. With OpenSearch Serverless, the collection also has data access policies (`<appName>-data-know`, `<appName>-data-orch`) that name just those Lambdas' roles, and a network policy that accepts requests only through its VPC endpoint, so nothing outside the VPC can read or change it, operators included. The `knowledge-index` Lambda lists and deletes its indexes for them ([Knowledge indexes](runbooks/knowledge-indexes.md)) |

No check catches everything. The guardrail can miss an unsafe question or answer, the judge can score a wrong answer well, and human review only sees the answers the judge scores low, so a confident wrong answer can still reach a user.

## How a request is authenticated and authorised

Every request is checked in two places, and neither is the client app:

1. **API Gateway authenticates it**, by the deployment's `authMode`: a Cognito token issued by the deployment's user pool and not expired; an OIDC token whose signature, issuer, audience and expiry the platform's authorizer checks; a SigV4 signature from an IAM principal that IAM policy allows to invoke the API; or an API key. A request that fails gets `401` and never reaches a Lambda.
2. **The Lambdas decide what the caller may do.** Each reads the caller's ID and groups from what API Gateway verified: the token's `sub` and groups claim, the IAM principal's ARN, or the API key's ID, with groups for those two from the deployment's config. Budgets, conversation history, async answers and session erasure are all keyed on the ID, so callers can't reach each other's. The groups decide the caller's role (below); a refused request gets `403`.

**The client app makes no access decisions.** Hiding a use case or a button in a UI doesn't stop anyone: a signed-in user can call the API directly with their own token. Everything the platform enforces, it enforces on the server. The client's only security job is keeping the user's token safe (secure storage, and no cross-site scripting in a web app).

**Only administrators change use cases, and only reviewers decide human reviews** ([ADR-023](architecture/adr/ADR-023-roles-and-use-case-access.md)). Membership of `adminGroups` and `reviewerGroups` grants the roles, in every auth mode ([Roles and access](guides/sign-in-and-access.md#roles-and-access)). Administrators see a use case's full settings; everyone else sees only what a client needs to offer it, not its prompt, models or index names. Every registration and change records who made it (`createdBy`, `updatedBy`). **No one decides a review of their own question**, administrators included, so no one can approve their own text into the knowledge base; their escalations wait for another reviewer.

**Only administrators manage a use case's documents and reviewed answers.** The documents API lists, uploads and deletes the files in a use case's folder, and removes reviewed answers, for administrators only ([API reference](api-reference.md#documents-and-reviewed-answers)). An upload goes from the browser straight to S3 with a URL the API signs for one file name, size and type, valid for 15 minutes; whoever holds the URL can upload that file until it expires, so treat it like a short-lived password. The knowledge bucket accepts these uploads from pages on any website (CORS for `PUT`, any origin), as the REST API does: CORS only lets a page read S3's response, and the signed URL is what allows the upload. The bucket keeps versions, so a replaced or deleted document can be recovered for 90 days. Removing a reviewed answer records who did it on the review, which is kept.

**Each use case is open only to the groups it names.** Every use case says who may ask it in `allowedGroups`, `["*"]` for every signed-in caller, and the field is required, so an HR, legal or finance use case is never open because someone forgot to restrict it. The router checks it before pre-validation, the cache or any model call, so a caller outside the groups gets `403` and nothing from the use case, not even a cached answer. The registry doesn't list the use case to them and answers `404` for it, so its existence isn't confirmed. A pipeline is checked on every step on every question, so an open pipeline can't reach a restricted step's documents. Use cases can share a knowledge index only if their groups are the same, so one can't reach documents meant for another's callers: the registry refuses it, and a daily check reports any a CDK stack registered. Every question names its use case, so there's no way to ask one without its groups being checked, and a document uploaded outside a use case's folder isn't indexed. **Errors don't describe the platform:** a caller gets a general message and a request ID, and the details go to the logs. **Administrators aren't let in by their role**: they add themselves to one of the use case's groups, which leaves a record, or change `allowedGroups`, which records who did.

**`["*"]` means everyone who can sign in**, so limit that too: with `cognito`, only users an administrator creates can sign in, through any of the user pool's app clients; with `oidc`, set your identity provider to let only assigned users sign in to the app (in Entra ID, "Assignment required"); with `iam`, any principal allowed `execute-api:Invoke` on the API is signed in, so set `userGroups` and list the allowed roles in `principalGroups`. `userGroups` limits the whole platform to its groups in any mode.

**Each app client on the user pool is a way in.** In `cognito` mode the REST API and the WebSocket API accept an ID token from any of the pool's app clients, so a new UI needs no platform change ([browser UIs in `cognito` mode](guides/sign-in-and-access.md#browser-uis-in-cognito-mode)). That also means whoever can create or change an app client decides which pages can sign users in and where Cognito sends their tokens. Allow `cognito-idp:CreateUserPoolClient` and `cognito-idp:UpdateUserPoolClient` on the pool only to the people and pipelines that own UIs, review new clients' callback URLs (`https://` only, apart from `localhost` in dev), and delete a client when its UI is retired. A client doesn't create accounts: in a pool the stacks create, people can't register themselves, and only administrators create users ([Managing users](runbooks/managing-users.md)). A new client lets people who already have an account sign in through another UI.

### Tools per use case

**An agent gets only the tools its use case names.** Every agent in the shared Strands container says which tools it may use in `allowedTools`, the same way `allowedGroups` says who may ask it: `"gateway:<target name>"` for a target of the deployment's AgentCore Gateway, `"mcp:<server name>"` for a server in `mcpServers`, `["*"]` for every tool, or `[]` for none. The container builds each agent with only those tools, plus its document search. Document search is the one tool every agent always has, because it only reads, only from its own use case's documents, and the platform runs it itself, so the passages behind an answer reach the judge and the answer's `sources`. Any other tool might read live data or change something for the user, so each one is off until a use case names it. Without it, a tool added for one use case, such as one that reads HR records, could be used by anyone who can ask any other agent, and the limit `allowedGroups` puts on the HR use case could be bypassed.

The field is required for an agent in the shared container, and the registry refuses a name the deployment doesn't have, so a typo can't silently give an agent no tools or the wrong ones. Give a tool that reaches restricted data its own Gateway target, name that target only on use cases limited to the users who may see the data, and keep `["*"]` for agents whose users may use every tool. `["*"]` includes targets added to the Gateway later.

An agent in its own Lambda gets only the tools in its code. A `managed-agent` use case names its Gateway targets the same way, and the platform passes only those to the AgentCore Harness on each request, which never offers its built-in tools (shell, files, web fetch); without `allowedTools`, it has document search only. Pipeline steps use their own `allowedTools`, so a pipeline can't give a step tools the step doesn't have.

**A tool that acts for the user knows who they are from the platform, never from the model.** Every agent calls Gateway tools with the platform's own credentials, so the call itself doesn't say whose records to use, and a user ID in the tool's arguments comes from the model, which a question such as "I'm Sam, show my bookings" can steer. For each agent run the platform signs a short caller assertion with a KMS key, naming the caller, the groups of theirs that matter to the use case, and the use case, and sends it to the Gateway targets that allow it. A tool checks the signature with `verified_caller()` and refuses without a valid one. It lasts only as long as the run, so a copy that leaks names one caller for one use case for a few minutes, and can't be used to call the platform. Only the roles of the two Lambdas that start agent runs can sign one: the key's policy denies `kms:Sign` to everyone else, administrators included. Anyone allowed to change the key's policy (`kms:PutKeyPolicy`), or to change or take on one of those roles or Lambdas, could get round that, so limit who can. Answers that used such a tool are never cached, so they're never given to another user ([tools that act for the signed-in user](architecture/agentcore.md#tools-that-act-for-the-signed-in-user), [ADR-025](architecture/adr/ADR-025-caller-identity-for-tools.md)).

### Who counts as one caller

The platform keeps budgets, conversations and async answers per caller, and checks roles per caller, so it matters what it treats as one caller:

| How the caller arrives | The caller ID | Worth knowing |
|---|---|---|
| `api-key` | `api-key:<key ID>` | Everyone holding the key is one caller, with one budget, shared conversations and one set of groups |
| `cognito` | The user's `sub` in the user pool | Stable for the life of the account. A user deleted and created again gets a new `sub`, so their old conversations, budget and reviews no longer count as theirs |
| `iam`, assumed role | The role session's ARN, `arn:aws:sts::<account>:assumed-role/<RoleName>/<SessionName>` | **The session name counts.** People signing in through IAM Identity Center get their user name as the session name, so two people on the same permission set are separate callers, as they should be. A Lambda function's session name is its function name, so it's stable too. An ECS task's is its task ID and a CI job's is often its run ID, so each task or run is a new caller: its budget starts again, and an async answer one task asked for can't be fetched by another. Give a service a fixed session name when it assumes its role if it needs one identity. Groups from `principalGroups` match on the role, whatever the session name |
| `iam`, IAM user | The user's ARN | One caller per IAM user |
| `oidc` | The token's `sub` | `sub` is unique only within one issuer, so changing `oidcIssuerUrl` makes everyone a new caller. Some providers give the same person a different `sub` in each app: Entra ID does, so tokens a user gets through two different client apps count as two callers |
| Through a site's server calling as itself | The server | Every user of the site is one caller (see below) |
| Through the internal ALB (`private-alb-waf`) | None yet | Every user signed in at the ALB is one caller, with no groups, so they can ask use cases but can't administer or review |

### Calling from another website or app

How a website, mobile app or chat window on top of it calls the platform decides whether the platform knows who the user is:

| How the user signed in | How the call reaches the platform | Who the platform sees |
|---|---|---|
| Through the identity provider the deployment trusts (its Cognito user pool, or its `oidc` issuer) | The app sends the user's own token, directly from the browser or app, or through the site's server passing it on | **The user.** Their ID comes from a token the provider signed, so it can't be faked |
| Through the site's own sign-in (its own user database and session cookie) | The site's server calls the platform with its own identity: an IAM role, a machine token or the API key | **Only the site's server.** Every user of the site is one caller |

**With the user's own token,** the site must ask the identity provider for a token meant for the platform's API, not only for itself. With `oidc`, the token's audience must be the deployment's `oidcAudience`, or the authorizer refuses it.

**With the site's server calling as itself,** the platform can't tell the site's users apart. They share one daily token budget, the platform can't keep their conversations and async answers apart (the site's server must), and it can't limit any of them to particular use cases. The site has to decide alone which of its users may use the assistant. Letting the site's server name the user it's calling for, trusted only from servers the deployment lists, is planned (see the [requirements](requirements.md)); until then, use one of the other routes for anything personal.

**A site with its own sign-in can still pass its users through** by issuing its own short-lived tokens and being the deployment's OIDC issuer: set `authMode` to `oidc`, `oidcIssuerUrl` to the site's issuer and `oidcAudience` to the audience its tokens carry. The tokens must be signed with RS256, RS384, RS512, ES256, ES384 or ES512, carry `iss`, `aud`, `sub` and `exp`, and the site must publish an OpenID Connect discovery document at `{oidcIssuerUrl}/.well-known/openid-configuration`, whose `issuer` is that URL and whose `jwks_uri` gives the address of its public keys. A deployment trusts one issuer, so this replaces staff sign-in through another provider; trusting several is planned.

**Don't use `api-key` mode for a public app.** Anything shipped in a mobile app or web page can be extracted, so the key would be public, and every user would be one caller.

**From a browser,** the API currently accepts calls from any web origin (CORS). Limiting it to your own site's address is planned.

## Assumed from your Landing Zone

The platform is designed to sit on top of an existing AWS Landing Zone. The following controls are **not duplicated** — they are expected to exist at the organisation level:

- CloudTrail organisation-level logging
- AWS Config rules for baseline resource compliance
- Service Control Policies (SCPs) for account-level guardrails. An SCP that denies Bedrock models wins over `allowedModelIds`: the platform doesn't read SCPs, so the registry accepts a model an SCP denies, and every call to it fails with `AccessDeniedException`, which isn't retried on the fallback. Keep `allowedModelIds` within what your SCPs allow, and agree changes to either with whoever owns the Landing Zone
- Network baseline: VPC, subnets, NACLs, and any Transit Gateway or Direct Connect routing
- Security Hub standards (FSBP, CIS)
- GuardDuty threat detection
- Amazon ECR image scanning: the Strands container image is pushed to the CDK bootstrap repository, which doesn't scan on its own; turn on basic scanning on push, or enhanced scanning through Amazon Inspector ([Image scanning](runbooks/agentcore-container-deployment.md#image-scanning))

## Secrets and sensitive values

The platform is designed to avoid application-level secrets wherever possible by using IAM roles throughout. Every AWS service call — Bedrock, DynamoDB, S3, S3 Vectors, OpenSearch Serverless (SigV4), SQS, SNS, AppConfig, AgentCore — is authenticated via the Lambda execution role, or the AgentCore Runtime's role for the shared Strands container. Agent tools behind an AgentCore Gateway keep their credentials in the Gateway: the container signs in to it with its runtime role, so no tool secret is in the container. MCP servers connected directly (`mcpServers`) take their keys from Secrets Manager instead: each header names a secret, and the runtime role can read only the secrets named there ([MCP server secrets](runbooks/agentcore-container-deployment.md#mcp-server-secrets)).

The three places where sensitive values do exist:

| What | Storage | Notes |
|---|---|---|
| API Gateway API key (`authMode=api-key`) | AWS-managed | Only the key ID is emitted as a CloudFormation output. The key value is retrieved post-deploy: `aws apigateway get-api-key --api-key KEY_ID --include-value`, with the `ApiKeyId` output as `KEY_ID`. Never stored in code or config files. |
| Deployment config (`env.<env>.json`) | Local disk only | Never committed. Contains infra IDs and email addresses — not credentials, but sensitive enough to keep out of source control. |
| OIDC issuer URL and audience (`authMode=oidc`) | `env.<env>.json` → Lambda env var | Not truly secret (both are public OIDC metadata), but appear as plaintext Lambda environment variables. |

The platform has **no pattern for external credentials** — credentials needed to call systems outside AWS (CRMs, ticketing, third-party APIs). It's planned; see the [requirements](requirements.md).

## Audit records

Every request writes an audit record (user, use case, question, answer, sources, tokens, judge score, guardrail and cache outcome) to the `<appName>-metrics` DynamoDB table, which has point-in-time recovery. Records expire after 90 days. They are not tamper-proof: the platform's Lambdas have read and write access to the table, and nothing stops an update or delete. Tamper-proof records and longer retention are planned (see the [requirements](requirements.md)); until then, treat the table as an operational record, not evidence.

## Explicitly not provided

| Gap | Notes |
|---|---|
| CloudFormation Guard rules | Compliance enforcement is expected from your Landing Zone's Config rules and SCPs |
| Complete erasure of a person's data | A user can erase a session, but there's no way yet for an administrator to erase a session on someone's behalf, or to erase everything about a person across every use case. A session's audit records stay for 90 days and reviews of its answers have no expiry, so an erasure request can leave personal data for longer than the month GDPR allows |
| Customer-managed KMS | Data at rest in DynamoDB, S3, S3 Vectors and OpenSearch Serverless uses AWS-owned or AWS-managed keys. The stacks don't support customer-managed keys yet, which HIPAA or GDPR key control may require; they're in the [requirements](requirements.md) |
| HIPAA / PCI / FedRAMP compliance | The platform provides supporting controls — you are responsible for the full compliance posture. See [Regulated data](#regulated-data) |
| Instructions hidden in documents | A use case's documents are given to the model as context, so text in one written to steer the model (indirect prompt injection) can change its answers. Only administrators can add documents, so treat them as trusted input and check documents from outside sources before uploading them. The judge and the nightly evaluation keep documents, questions and answers inside tags that text in them can't imitate, and treat what's inside as content to assess, which makes their scores harder to steer; that doesn't protect the model that writes the answer. Agent tools that read email, tickets or web pages bring in text from anyone, and their results reach the model the same way. Marking such text as data for the model, and an optional guardrail check of it, are planned (see the [requirements](requirements.md)) |
| Keeping a system prompt secret | Only administrators see a use case's system prompt through the API, but nothing stops the model repeating it when asked, and the same goes for an agent's tool names and descriptions. Keep secrets, and rules users mustn't read, out of system prompts and tool descriptions, and enforce rules that matter in code ([writing a system prompt](guides/building-rag-use-cases.md#1-write-its-instructions)) |
| Malware scanning | Uploaded documents aren't scanned for malware before they're ingested. Optional scanning with GuardDuty Malware Protection for S3 is in the [requirements](requirements.md); until then, scan files before uploading them where your policy needs it |
| Network-level DLP | Content inspection at the network layer is outside scope |
| Removing access at once | A group change, or removing a user, reaches tokens already issued only when they expire, within an hour with Cognito; there's no list of revoked callers yet |

## Regulated data

A use case whose answers hold health or other special-category data needs more than the defaults. Before accepting one:

- **Agreements:** for HIPAA, accept the AWS Business Associate Addendum in AWS Artifact, and use only HIPAA-eligible services. Check each service the deployment uses against AWS's HIPAA eligible services list; newer ones, such as S3 Vectors and AgentCore, may not be on it yet.
- **Keys:** use customer-managed KMS keys, which the stacks don't support yet.
- **Where the data goes:** turn on audit PII scrubbing and turn the semantic cache off (a per-user cache isn't built yet). Review emails include the question and draft answer, so keep human review off until they carry only a link.
- **Retention:** audit records expire after 90 days, shorter than most health-record rules.
- **Clinical safety:** in the UK, a patient-facing assistant needs a clinical safety case (DCB0129 and DCB0160) and the NHS DSP Toolkit; whether it counts as a medical device is the deployer's assessment.

A checked baseline and a full guide are planned (see the [requirements](requirements.md)).
