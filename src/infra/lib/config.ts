import { RetentionDays } from "aws-cdk-lib/aws-logs";
import * as fs from "fs";
import * as path from "path";

/** Runtime that serves a use case. */
export type RuntimeType = "simple-rag" | "strands" | "pipeline" | "managed-agent";
/** How ingestion splits documents into chunks. */
export type ChunkStrategy = "fixed" | "semantic" | "hierarchical";

/** A Secrets Manager secret whose value is sent as an MCP server header. */
export interface McpHeaderSecret {
  /** The secret's name or ARN. Its whole value (`SecretString`) is the header's value. */
  secret: string;
}

/** An MCP server the Strands AgentCore Runtime connects to. */
export interface McpServerConfig {
  /**
   * The server's name, unique in `mcpServers`: shown in logs, and how a use case's
   * `allowedTools` gives an agent its tools (`"mcp:<name>"`).
   */
  name: string;
  /** The server's MCP endpoint, e.g. "https://mcp.example.com/mcp" (or its SSE endpoint with `transport: "sse"`). */
  url: string;
  /** How to connect: "streamable-http" (the default, MCP's current transport) or "sse" (the older one). */
  transport?: McpTransport;
  /**
   * HTTP headers sent on every request. A value is either the text to send or
   * `{ "secret": "<name or ARN>" }`, read from Secrets Manager each time the
   * container connects, which keeps keys out of config files.
   */
  headers?: Record<string, string | McpHeaderSecret>;
}

/** The MCP transports the Strands AgentCore Runtime can connect over. */
export const MCP_TRANSPORTS = ["streamable-http", "sse"] as const;
/** One of {@link MCP_TRANSPORTS}. */
export type McpTransport = (typeof MCP_TRANSPORTS)[number];

/** Settings for the platform Bedrock Guardrail. */
export interface GuardrailConfig {
  /** Topics the model will refuse to discuss. */
  deniedTopics: string[];
  /** Competitor names the model will not promote. */
  competitorNames: string[];
  /** PII types that block the request entirely, e.g. "CREDIT_DEBIT_CARD_NUMBER". */
  piiTypesToBlock: string[];
  /** PII types anonymised in user questions, e.g. "EMAIL". Answers aren't changed: they come from your documents. */
  piiTypesToAnonymize: string[];
}

/**
 * One Intelligent Prompt Routing router: either a model pair the Foundation stack
 * creates a router from, or the `arn` of a router that already exists.
 */
export interface PromptRouterConfig {
  /** The model the router uses unless the other is expected to answer clearly better (AWS's `fallbackModel`). */
  defaultModelId?: string;
  /** The other model, of the same provider, the router sends a question to when it expects a better answer. */
  alternateModelId?: string;
  /**
   * How much better, in percent, the alternate model's answer must be expected to be
   * before the router chooses it: 0–100 in steps of 5. Higher keeps more questions
   * on the default model.
   */
  responseQualityDifference?: number;
  /** ARN of a router that already exists in the deployment's account and Region, instead of a model pair. */
  arn?: string;
  /** The plain model tried when the router fails, for the use cases on this router without their own. */
  fallbackModelId?: string;
}

/**
 * Infrastructure config, loaded from `config/env.{env}.json`.
 * Every field is described in docs/configuration.md — keep the two in step.
 */
export interface AcceleratorConfig {
  /**
   * AWS Region to deploy into. Optional in the file: left out, it's the Region
   * from your AWS setup (see {@link resolveRegion}), which `loadConfig` fills in.
   */
  region: string;
  /**
   * Which rules the deployment gets: `dev`, or the stricter `prod`. Any other
   * value is refused. Default `prod`. The environment name (`--context env=`)
   * never decides this, so a test environment that mirrors production sets `prod`.
   */
  deploymentType?: "dev" | "prod";
  /** Resource tags applied to all stacks. `Environment` is added automatically, and `Project` defaults to `appName`. */
  tags: Record<string, string>;
  /**
   * Where the platform's Lambdas run (ADR-021). `public` (default): outside any
   * VPC, reaching AWS services over their public endpoints, with no VPC, security
   * group or endpoints; refused with the private network modes and the `opensearch`
   * backend, which need `vpc`. `vpc`: in the private subnets of `vpcId`, reaching
   * AWS services through VPC endpoints and the VPC's NAT. Doesn't change how
   * clients reach the API.
   */
  serviceNetwork?: "vpc" | "public";
  /**
   * Run the Strands agent's AgentCore Runtime in the VPC too, with `serviceNetwork`
   * `vpc`. Default `true`. Set `false` to run it on AgentCore's public
   * network while the Lambdas stay in the VPC: for subnets in Availability Zones
   * AgentCore doesn't support, to avoid AgentCore holding the security group for up
   * to 8 hours after a teardown, or for an agent whose tools are on the internet.
   * Ignored with `public`, where setting it `true` is refused.
   */
  agentcoreInVpc?: boolean;
  /** VPC ID from your Landing Zone. Required when `serviceNetwork` is `vpc`. */
  vpcId?: string;
  /**
   * The VPC's IPv4 CIDR block, e.g. "10.0.0.0/16". The VPC endpoints, and the ALB in
   * `private-alb-waf`, accept HTTPS from it. Required when `serviceNetwork` is `vpc`.
   */
  vpcCidrBlock?: string;
  /**
   * At least two private subnets, in different Availability Zones, for the Lambdas, the
   * AgentCore Runtime, the VPC endpoints and the ALB. Each needs a route to the internet
   * through a NAT or a transit gateway. Required when `serviceNetwork` is `vpc`.
   */
  privateSubnetIds?: string[];
  /** The Availability Zone of each subnet, in the same order, e.g. ["eu-west-1a", "eu-west-1b"]. Required when `serviceNetwork` is `vpc`. */
  availabilityZones?: string[];
  /**
   * The route table of each subnet, in the same order. The S3 and DynamoDB gateway
   * endpoints are added to them. Required when `serviceNetwork` is `vpc`.
   */
  privateSubnetRouteTableIds?: string[];
  /**
   * Keep CloudWatch log groups when their stack is deleted. Default `false`: log
   * groups are deleted with their stack, so a failed first deploy or a destroy
   * and redeploy doesn't fail on a log group that already exists. Set `true` in
   * production to keep logs after a stack is deleted.
   */
  retainLogsOnDelete?: boolean;
  /**
   * How many days CloudWatch keeps the logs of every log group the deployment
   * makes. Default `90`. CloudWatch allows only certain periods, listed in the
   * error for any other value, and never expiring isn't one of them. Shortening
   * it permanently deletes logs older than the new period.
   */
  logRetentionDays?: number;
  /**
   * The KMS key the deployment's stores are encrypted with. `aws-managed`, the
   * default, keeps the keys AWS manages for each service. `create` has the
   * Foundation stack create one customer managed key in the deployment's account,
   * rotated every year and kept when the stack is deleted; the teardown script
   * deletes it. A key ARN, in the deployment's Region, uses an existing key, which
   * is never deleted. Choose it before the first deploy.
   */
  kmsEncryptionKey?: string;
  /**
   * The name of this deployment. Default `genai-accelerator`. Every resource name
   * starts with it (see lib/names.ts), it is the default `Project` tag (a `Project`
   * in `tags` wins), and it names the AppConfig application that holds the
   * circuit-breaker flags. 2–20 characters: lowercase letters, numbers and hyphens,
   * starting with a letter and not ending in a hyphen. Choose it before the first
   * deploy: changing it replaces every named resource.
   */
  appName?: string;

  // Models
  /**
   * Primary LLM for inference: a model ID or cross-Region inference profile ID, never
   * a prompt router (routing is chosen per `simple-rag` use case).
   * Current Claude models need an inference profile (`eu.*` keeps inference in EU Regions).
   * Required: the platform has no default model.
   */
  bedrockModelId: string;
  /** Model used by LLM-as-Judge. Required: the platform has no default model. */
  judgeModelId: string;
  /** Embedding model. Must be the same across all indexes; changing it invalidates the vector store. */
  embeddingModelId: string;
  /**
   * Fallback model used when bedrockModelId is throttled or unavailable. Required:
   * the platform has no default model. Must be a model already enabled in your account.
   */
  fallbackModelId: string;
  /**
   * Model the judge falls back to when judgeModelId is throttled or unavailable.
   * Required: the platform has no default model.
   */
  judgeFallbackModelId: string;
  /**
   * Failed calls of a model in the last 15 minutes before its fallback is called
   * first instead. Default: 5.
   */
  modelFailoverThreshold?: number;
  /**
   * The models a use case may name as its `modelId` or `fallbackModelId`: model IDs,
   * inference profile IDs or custom model ARNs. Must include the deployment's own
   * models. Each router in `promptRouters` is added with its models. Unset: any model.
   */
  allowedModelIds?: string[];
  /**
   * Up to three Intelligent Prompt Routing routers, keyed by name (lowercase letters,
   * numbers and hyphens). An administrator chooses one as a `simple-rag` use case's
   * model, as `prompt-router:<name>`; none is used by default. Unset: no routers.
   */
  promptRouters?: Record<string, PromptRouterConfig>;

  // Cognito
  /** Import an existing Cognito user pool instead of creating one. */
  cognitoUserPoolId?: string;
  /**
   * Domain prefix of the Cognito hosted sign-in page, which browser UIs use in the
   * cognito auth mode and the ALB in private-alb-waf, e.g. "accelerator-123456789012".
   * Omit when creating a new pool (`<appName>-<account>`). With an existing pool, its
   * own domain's prefix: required for private-alb-waf, and for browser UIs.
   */
  cognitoUserPoolDomainPrefix?: string;

  // Global defaults
  /** Minimum cosine similarity for a semantic cache hit, 0–1 (e.g. 0.92). */
  similarityThreshold: number;
  /** Minimum judge score (1–6) before HITL escalation is triggered; 6 escalates every answer. */
  judgeConfidenceThreshold: number;
  /** Number of chunks retrieved from the vector store per query, 1–50. */
  ragTopK: number;
  /**
   * The Bedrock rerank model that reorders each search's passages before the model reads
   * them, such as amazon.rerank-v1:0. A model ID, not an inference profile: rerank models
   * have none. A use case can turn reranking off, or choose another model from
   * allowedRerankModelIds. Default: none, and nothing is reranked.
   */
  rerankModelId?: string;
  /**
   * The rerank models a use case may choose as its own `rerankModelId`, all called in
   * rerankRegion. Must include rerankModelId; only with it. Unset: either rerank model
   * the platform knows (amazon.rerank-v1:0, cohere.rerank-v3-5:0).
   */
  allowedRerankModelIds?: string[];
  /**
   * The Region to call rerankModelId in, such as eu-central-1: neither rerank model is
   * offered in eu-west-1 or eu-west-2. Each question and its passages are sent there.
   * Only with rerankModelId. Default: the deployment's Region.
   */
  rerankRegion?: string;
  /** Maximum output tokens per model call, 1–8192. */
  maxTokens: number;
  /** Target words per chunk during ingestion. */
  chunkSize: number;
  /** Word overlap between adjacent chunks. */
  chunkOverlap: number;
  /** Chunking strategy at ingestion time. Not used with the bedrock-kb backend. */
  defaultChunkStrategy: ChunkStrategy;

  // Feature flags
  /**
   * Cache validated answers by embedding similarity, scoped per use case. A master switch:
   * off turns it off for every use case. Can be changed in AppConfig without a deploy.
   */
  enableSemanticCache: boolean;
  /**
   * Have the judge score each answer. Meant for use cases that answer from documents;
   * usually off for agents. A master switch: off turns it off for every use case. Can be
   * changed in AppConfig without a deploy.
   */
  enableLlmJudge: boolean;
  /**
   * Send answers scored below the confidence threshold to human review. A master switch:
   * off turns it off for every use case. Can be changed in AppConfig without a deploy.
   */
  enableHitlEscalation: boolean;
  /** Keep multi-turn session history in DynamoDB. */
  enableConversationMemory: boolean;
  /** Maximum turns kept per session before the oldest are pruned, 1–50. */
  maxConversationTurns: number;
  /**
   * Run Rekognition + Comprehend content gates on every request.
   * Set false for internal-only deployments where users are authenticated employees —
   * saves 200–500 ms and pre-validation API cost per request.
   */
  enablePreValidation?: boolean;
  /**
   * Have pre-validation refuse a question with a card, passport or US Social Security
   * number. Default `true`, even when the guardrail handles PII: this check runs before
   * the question is stored, but the guardrail runs later and doesn't cover what the
   * platform stores. Has no effect with `enablePreValidation` off.
   */
  enableHighRiskPiiCheck?: boolean;

  /**
   * The most documents ingested at once, 2–1000. Default 5. Leaves more Lambda
   * concurrency for questions, but doesn't reserve any.
   */
  ingestionMaxConcurrency?: number;
  /**
   * Lambda concurrency kept for the runtime router, 1–10000. Also the most it can use.
   * Off by default. AWS needs 100 left unreserved in the account and Region.
   */
  routerReservedConcurrency?: number;

  /**
   * Semantic cache TTL in seconds (default: 86400 = 24 h).
   * Lower for fast-changing use cases (news, market data).
   * Higher for stable use cases (policy docs, product catalogues).
   */
  semanticCacheTtlSeconds?: number;

  /**
   * How long the HITL Step Functions state machine waits for a reviewer decision
   * before timing out (default: 24 h). Aligns with your support SLA.
   */
  hitlTimeoutHours?: number;

  /**
   * URL of your reviewer UI (e.g. a hosted copy of src/frontend/hitl-review).
   * Expert notification emails link to `${hitlReviewUrl}?reviewId=<id>`. When unset,
   * emails include the review ID only — the platform does not host a reviewer UI.
   */
  hitlReviewUrl?: string;

  // Cost controls
  /** Maximum tokens across all users and use cases per calendar day. */
  globalDailyTokenBudget: number;
  /** Maximum tokens per individual user per calendar day. */
  perUserDailyTokenBudget: number;
  /** CloudWatch alarm threshold for estimated daily spend, in USD. */
  costAlertThresholdUsd: number;

  // Guardrails
  /** Platform Bedrock Guardrail settings. */
  guardrail: GuardrailConfig;


  // Evaluation
  /** Schedule expression for the nightly evaluation, e.g. "cron(0 2 * * ? *)". */
  evaluationSchedule: string;
  /**
   * Which evaluation strategy to run nightly:
   *   ragas    — custom RAGAS-style metrics inline (faithfulness, relevancy, precision, recall)
   *   disabled — skip evaluation entirely
   */
  evaluationMode?: "ragas" | "disabled";
  /**
   * Scores (0–1) below which the nightly RAGAS evaluation alarms and emails.
   * Any left out keep their defaults (`DEFAULT_EVALUATION_THRESHOLDS`).
   */
  evaluationThresholds?: Partial<EvaluationThresholds>;

  // Observability
  /**
   * Log every Bedrock request and response body to CloudWatch Logs.
   * Creates /aws/bedrock/model-invocations log group + Bedrock logging role.
   * Useful for compliance audit trails and prompt debugging. Adds ~$0.75/GB CWL cost.
   */
  enableInvocationLogging?: boolean;

  /**
   * PII scrubbing — runs Comprehend DetectPiiEntities on every query and answer
   * before writing to the audit log (METRICS_TABLE). Adds ~100–300 ms per audit
   * write. Recommended for regulated industries (GDPR, HIPAA) where audit logs
   * must not contain identifiable personal data. A question or answer that
   * can't be scrubbed is stored as `[SCRUB_FAILED]`, never as it was written.
   */
  enablePiiScrubbing?: boolean;

  /**
   * Vector store backend:
   *   opensearch  — Amazon OpenSearch Serverless (managed kNN, highest query throughput)
   *   s3vectors   — Amazon S3 Vectors (lowest cost, no minimum; default)
   *   bedrock-kb  — Amazon Bedrock Knowledge Bases (fully managed ingestion + retrieval;
   *                 BKB handles chunking, embedding, and indexing from a configured S3
   *                 data source. The Foundation stack creates the KB unless
   *                 bedrockKnowledgeBaseId names an existing one.)
   * The deployment default; a use case can choose another backend the deployment
   * created with its own vectorStoreBackend registry field.
   */
  vectorStoreBackend: "opensearch" | "s3vectors" | "bedrock-kb";
  /**
   * Also provide a Bedrock Knowledge Base when vectorStoreBackend is another backend,
   * so individual use cases can set vectorStoreBackend: "bedrock-kb". Default false.
   */
  enableBedrockKnowledgeBase?: boolean;
  /**
   * An existing Knowledge Base to use for the bedrock-kb backend. Leave unset to
   * have the Foundation stack create one in the S3 Vectors bucket.
   */
  bedrockKnowledgeBaseId?: string;
  /**
   * The data source in bedrockKnowledgeBaseId that points at the accelerator-knowledge
   * S3 bucket. Required with bedrockKnowledgeBaseId.
   */
  bedrockKnowledgeBaseDataSourceId?: string;
  /**
   * The model or inference profile that parses documents for the Knowledge Base the
   * Foundation stack creates, so text in images, such as scanned pages, is read. It parses
   * every PDF, at the model's price per token. Must be in allowedModelIds when that's set.
   * Not with bedrockKnowledgeBaseId: set your own Knowledge Base's parser on its data source.
   * Default: Bedrock's default parser, which reads only a document's text, at no charge.
   */
  knowledgeBaseParsingModelId?: string;

  /**
   * Judge grounding source — where the LLM-as-Judge obtains context to fact-check against:
   *   retrieved-chunks — use the same chunks returned by the retrieval pipeline (default)
   *   bedrock-kb       — independently retrieve from a Bedrock Knowledge Base for grounding,
   *                      breaking the circular dependency between retrieval and verification.
   *                      Set judgeKnowledgeBaseId to the authoritative fact-checking KB.
   */
  judgeGroundingSource?: "retrieved-chunks" | "bedrock-kb";
  /**
   * KB ID the judge uses for independent grounding (bedrock-kb mode only).
   * Can be the same as bedrockKnowledgeBaseId or a separate authoritative KB.
   */
  judgeKnowledgeBaseId?: string;

  /**
   * Network / WAF mode:
   *   regional-waf    — REGIONAL API GW + WAF on API GW, reachable from outside the VPC
   *   private         — PRIVATE API GW + no WAF (WAF handled at LZ network layer)
   *   private-alb-waf — PRIVATE API GW + internal ALB with WAF + Cognito OIDC at ALB
   */
  networkMode: "regional-waf" | "private" | "private-alb-waf";
  /**
   * Add AWS WAF Bot Control (common level) to the WAF ACL. Default `false`. It's
   * a paid add-on (about $10/month plus per-request charges) aimed at browser
   * traffic; when on, its HTTP-library rule is set to count so programmatic
   * clients aren't blocked.
   */
  enableBotControl?: boolean;
  /**
   * Add AWS's known bad inputs and IP reputation rule groups to the WAF ACL.
   * Default: on with `deploymentType` `prod`, where it can't be turned off, and off with `dev`.
   */
  enableWafThreatRules?: boolean;
  /** ACM certificate ARN for the internal ALB HTTPS listener (required when networkMode=private-alb-waf). */
  albCertificateArn?: string;

  /**
   * Auth mode — controls the API Gateway authorizer:
   *   cognito  — Cognito JWT (default)
   *   oidc     — Any OIDC-compliant JWT: Okta, Entra ID, Auth0, Ping, Keycloak
   *   iam      — AWS SigV4-signed requests (Lambda, ECS, CI pipelines)
   *   api-key  — API Gateway usage plans + API keys (partner/M2M integrations)
   */
  authMode: "cognito" | "oidc" | "iam" | "api-key";
  /**
   * OIDC issuer URL exactly as the provider states it (the `issuer` in its discovery document),
   * e.g. "https://login.microsoftonline.com/{tenant}/v2.0" with a tenant ID, not "common". Required when authMode=oidc.
   */
  oidcIssuerUrl?: string;
  /** Expected `aud` claim — usually the API's app registration client ID. Required when authMode=oidc. */
  oidcAudience?: string;
  /** Seconds to cache JWKS keys and the API GW authorizer result (default 300). */
  oidcJwksCacheTtlSeconds?: number;

  // Roles and access (ADR-023)
  /**
   * Groups whose members are administrators: they register, change and deregister use
   * cases and see their full settings, and can do everything a reviewer can. Default
   * `["admins"]`. Created as Cognito groups when the stacks create the user pool.
   */
  adminGroups?: string[];
  /**
   * Groups whose members are reviewers: they list, read and decide human reviews, but
   * never a review of their own question. Default `["reviewers"]`. Created as Cognito
   * groups when the stacks create the user pool.
   */
  reviewerGroups?: string[];
  /**
   * When set, only callers in one of these groups, or in an administrator or reviewer
   * group, may use the platform; everyone else gets 403. Default `[]`: every signed-in
   * caller. Recommended with `authMode: "iam"`, where any principal allowed to invoke the
   * API counts as signed in.
   */
  userGroups?: string[];
  /**
   * The token claim holding the caller's groups when `authMode` is `oidc`, such as
   * `groups` (Okta, Entra ID security groups) or `roles` (Entra ID app roles). Default `groups`.
   */
  oidcGroupsClaim?: string;
  /**
   * Groups for `iam` and `api-key` callers, which carry none: a map from caller to groups.
   * Keys are an IAM role ARN without its path (matching any session of the role), an IAM
   * user ARN, or `api-key:<api key ID>`. Default `{}`.
   */
  principalGroups?: Record<string, string[]>;

  /**
   * MCP servers available to the Strands AgentCore Runtime.
   * The container connects to each at startup and re-reads its tools every 5 minutes
   * (every 30 seconds while it has none). An agent gets a server's
   * tools when its use case's `allowedTools` names it (`"mcp:<name>"`) or is `["*"]`.
   * Omit or set to [] to run with no external MCP servers.
   * Used alongside an AgentCore Gateway when agentcoreGatewayId is set.
   */
  mcpServers?: McpServerConfig[];

  /**
   * AgentCore Gateway ID — if set, the shared Strands container connects to the
   * Gateway's MCP endpoint, signing in with its runtime role, and gives an agent the tools
   * of each target its use case's `allowedTools` names (`"gateway:<target name>"`), alongside
   * any mcpServers[]. The Gateway must use IAM inbound authorization.
   * The container re-reads the tool list every 5 minutes (every 30 seconds while it
   * has none), so tools added to the Gateway reach agents with no CDK change or
   * restart. Create the Gateway in the console or with the API, then paste its ID here.
   * In dev and test, the ExampleTools stack creates one with an example tool: set this
   * to its `ExampleGatewayId` output.
   */
  agentcoreGatewayId?: string;

  /**
   * Send the Strands AgentCore Runtime's traces to X-Ray. Default `false`.
   * Needs CloudWatch Transaction Search enabled in the account and Region
   * first (X-Ray trace segment destination set to CloudWatch Logs); without
   * it the Orchestration stack fails to create the trace delivery.
   */
  agentcoreTracingEnabled?: boolean;

  /**
   * The most turns an agent run in the shared Strands container may take before it
   * fails, 1–100. A turn is one model call and any tools it asks for. Default 20.
   * Agent Lambdas set their own limit.
   */
  strandsMaxTurns?: number;

  /**
   * Deploy the managed-agent runtime: one AgentCore Harness that runs the agents of
   * use cases registered with `runtime: "managed-agent"`. Default `true`. Set `false`
   * in a Region without AgentCore Harness; the registry then refuses the runtime.
   */
  managedAgentRuntime?: boolean;
  /**
   * The most tool rounds a managed-agent request may take before it fails, 1–50.
   * Default 10.
   */
  managedAgentMaxIterations?: number;
  /**
   * The longest a managed-agent request may run, in seconds, 30–330. Default 300.
   */
  managedAgentTimeoutSeconds?: number;

  // Alerting
  /** Email address for CloudWatch alarm notifications. */
  alarmEmailAddress: string;
  /** Email address subscribed to HITL review requests (the expert topic). Confirm the subscription email after deploying. */
  hitlNotificationEmail: string;
}

/**
 * The Region to deploy into: the config file's `region` if set, otherwise the
 * one from your AWS setup. The CDK CLI passes that in as `CDK_DEFAULT_REGION`,
 * taken from `AWS_REGION`, `AWS_DEFAULT_REGION` or the profile's `region` in
 * `~/.aws/config`, in that order; `src/scripts/accelerator_config.py` follows
 * the same order. Throws if neither gives one.
 */
export function resolveRegion(configured: string | undefined, fromAwsSetup: string | undefined): string {
  const region = configured || fromAwsSetup;
  if (!region) {
    throw new Error('No Region set: add "region" to env.<env>.json, set AWS_REGION, ' +
      "or set one for your profile with aws configure set region <region>");
  }
  return region;
}

/** Load and parse `config/env.{env}.json` and fill in the Region; throws if the file doesn't exist. */
export function loadConfig(env: string, fromAwsSetup = process.env.CDK_DEFAULT_REGION): AcceleratorConfig {
  const configPath = path.join(__dirname, `../config/env.${env}.json`);
  if (!fs.existsSync(configPath)) {
    throw new Error(`Config file not found: ${configPath}\nCopy env.example.json to env.${env}.json`);
  }
  return checkConfig(JSON.parse(fs.readFileSync(configPath, "utf-8")), fromAwsSetup);
}

/** Check a parsed env.<env>.json, fill in the Region and add the routers' models; throws on any setting that's wrong. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function checkConfig(config: any, fromAwsSetup = process.env.CDK_DEFAULT_REGION): AcceleratorConfig {
  config.region = resolveRegion(config.region, fromAwsSetup);
  checkNoQuotedBooleans(config);
  isProduction(config);
  logRetentionDays(config);
  kmsEncryptionKey(config);
  checkGatewaySettings(config);
  managedAgentSettings(config);
  strandsMaxTurns(config);
  checkSettingMaximums(config);
  capacitySettings(config);
  checkAccessSettings(config);
  checkModelsSet(config);
  checkAllowedModels(config);
  checkPromptRouters(config);
  checkEmbeddingModel(config);
  checkKnowledgeBaseParsing(config);
  checkModelGeography(config);
  rerankSettings(config);
  checkRemovedSettings(config);
  checkEvaluationMode(config);
  return withRouterModels(config as AcceleratorConfig);
}

/** Settings that were removed, and what replaced each. A dot goes into a section, such as `guardrail`. */
const REMOVED_SETTINGS: Record<string, string> = {
  enableStreaming: "it had no effect, and streaming is now each use case's own choice, off unless it's turned on. " +
    "Delete the setting. To stream a simple-rag use case's answers, set enableStreaming on the use case " +
    "(docs/configuration.md#streaming)",
  "guardrail.enableGrounding": "the guardrail's grounding check never ran, and a trial of it didn't pass " +
    "(docs/architecture/adr/ADR-026-no-guardrail-grounding-check.md). Delete the setting: the LLM judge " +
    "checks answers against their sources, in its default grounded mode",
  goldenDatasetS3Key: "each use case now has its own golden dataset at eval/<useCaseId>/golden-dataset.jsonl " +
    "in the knowledge bucket. Move your dataset there (see docs/runbooks/ragas-evaluation.md) and delete the setting",
  useCases: "use cases are registered at runtime with POST /registry or the admin console, or defined with the " +
    "UseCases stack's constructs (src/infra/lib/stacks/use-cases.ts). Register yours and delete the setting",
  exampleGateway: "the example Gateway is now the ExampleTools stack. Delete the setting, deploy " +
    "<Stack>ExampleTools-<env>, set agentcoreGatewayId to its ExampleGatewayId output, then deploy the rest " +
    "(docs/configuration.md#mcp-servers)",
  frontendUrls: "the platform no longer lists browser UIs: each UI has an app client of its own on the user pool, " +
    "and the example UIs' is in the ExampleFrontends stack. Delete the setting, deploy <Stack>Orchestration-<env> " +
    "with --exclusively, then <Stack>Security-<env> and <Stack>ExampleFrontends-<env>, and run " +
    "src/scripts/frontend_config.py again (docs/guides/example-frontends.md)",
};

/** Throws if the config still has a removed setting, which would otherwise be silently ignored. */
export function checkRemovedSettings(config: object): void {
  for (const [name, replacement] of Object.entries(REMOVED_SETTINGS)) {
    const value = name.split(".").reduce<unknown>((section, key) =>
      (section !== null && typeof section === "object" ? (section as Record<string, unknown>)[key] : undefined), config);
    if (value !== undefined) {
      throw new Error(`${name} was removed from env.<env>.json: ${replacement}`);
    }
  }
}

/** Throws if `evaluationMode` isn't one the evaluation Lambda runs, saying what replaces a removed one. */
export function checkEvaluationMode(config: { evaluationMode?: unknown }): void {
  const mode = config.evaluationMode;
  if (mode === undefined || mode === "ragas" || mode === "disabled") return;
  if (mode === "bedrock" || mode === "both") {
    throw new Error(`evaluationMode "${mode}" was removed: its Bedrock job called the model without the use case's ` +
      "documents or prompt, so it didn't test the use case. Set it to \"ragas\", or \"disabled\" to turn evaluation off " +
      "(docs/configuration.md#evaluation)");
  }
  throw new Error(`evaluationMode must be "ragas" or "disabled". Got ${JSON.stringify(mode)}`);
}

/** The managed-agent runtime's settings, with their defaults. */
export interface ManagedAgentSettings {
  /** Whether the deployment has the runtime. */
  enabled: boolean;
  /** The most tool rounds a request may take. */
  maxIterations: number;
  /** The longest a request may run, in seconds. */
  timeoutSeconds: number;
}

/** A setting's whole number, or its default. Throws if it isn't a whole number in its range. */
function wholeNumber(name: string, value: unknown, fallback: number, min: number, max: number): number {
  if (value === undefined) return fallback;
  if (typeof value !== "number" || !Number.isInteger(value) || value < min || value > max) {
    throw new Error(`${name} must be a whole number from ${min} to ${max}. Got ${JSON.stringify(value)}`);
  }
  return value;
}

/**
 * The most each of these settings can be, for the deployment and for a use case, so
 * one question can't use far more tokens than expected. The same as `MAXIMUMS` in the
 * registry Lambda, which a test there checks.
 */
export const SETTING_MAXIMUMS = { ragTopK: 50, maxTokens: 8192, maxConversationTurns: 50 } as const;

/** Throws if a setting that's given isn't a whole number from 1 to its maximum. */
export function checkSettingMaximums(settings: { [name in keyof typeof SETTING_MAXIMUMS]?: unknown }): void {
  for (const [name, maximum] of Object.entries(SETTING_MAXIMUMS)) {
    wholeNumber(name, settings[name as keyof typeof SETTING_MAXIMUMS], 1, 1, maximum);
  }
}

/** How much Lambda concurrency ingestion and the runtime router get. */
export interface CapacitySettings {
  /** The most documents ingested at once. */
  ingestionMaxConcurrency: number;
  /** The concurrency kept for the router, which is also its limit; undefined reserves none. */
  routerReservedConcurrency?: number;
}

/**
 * The capacity settings, with their defaults. Throws if one is not a whole number in
 * its range. The router's can't be 0, which would stop every question.
 */
export function capacitySettings(
  config: Pick<AcceleratorConfig, "ingestionMaxConcurrency" | "routerReservedConcurrency">,
): CapacitySettings {
  return {
    ingestionMaxConcurrency: wholeNumber("ingestionMaxConcurrency", config.ingestionMaxConcurrency, 5, 2, 1000),
    routerReservedConcurrency: config.routerReservedConcurrency === undefined ? undefined
      : wholeNumber("routerReservedConcurrency", config.routerReservedConcurrency, 1, 1, 10000),
  };
}

/** The most turns an agent run in the shared Strands container may take. Throws if it's out of range. */
export function strandsMaxTurns(config: Pick<AcceleratorConfig, "strandsMaxTurns">): number {
  return wholeNumber("strandsMaxTurns", config.strandsMaxTurns, 20, 1, 100);
}

/**
 * The managed-agent runtime's settings, with their defaults. Throws if a limit is
 * not a whole number in its range. The timeout is at most 330 seconds so that a
 * request and its retry on the fallback model fit in agent-dispatcher's 12 minutes.
 */
export function managedAgentSettings(
  config: Pick<AcceleratorConfig, "managedAgentRuntime" | "managedAgentMaxIterations" | "managedAgentTimeoutSeconds">,
): ManagedAgentSettings {
  return {
    enabled: config.managedAgentRuntime ?? true,
    maxIterations: wholeNumber("managedAgentMaxIterations", config.managedAgentMaxIterations, 10, 1, 50),
    timeoutSeconds: wholeNumber("managedAgentTimeoutSeconds", config.managedAgentTimeoutSeconds, 300, 30, 330),
  };
}

/**
 * Throws if an MCP server has no name or URL, shares a name with another (which use
 * cases' `allowedTools` couldn't tell apart), names an unknown transport, or has a
 * header the container can't send.
 */
export function checkGatewaySettings(config: Pick<AcceleratorConfig, "mcpServers">): void {
  const servers = config.mcpServers ?? [];
  const names = servers.map((s) => s.name);
  const repeated = names.find((name, i) => names.indexOf(name) !== i);
  if (names.some((name) => !name || !name.trim())) {
    throw new Error("Every mcpServers entry needs a name: use cases give agents its tools as \"mcp:<name>\"");
  }
  if (repeated) {
    throw new Error(`Two mcpServers entries are named "${repeated}"; use cases name a server in allowedTools ` +
      "(\"mcp:<name>\"), so each needs its own name");
  }
  for (const server of servers) {
    if (!server.url || !/^https?:\/\//.test(server.url)) {
      throw new Error(`mcpServers "${server.name}" needs a url starting with https:// (or http://)`);
    }
    if (server.transport !== undefined && !(MCP_TRANSPORTS as readonly string[]).includes(server.transport)) {
      throw new Error(`mcpServers "${server.name}" has transport ${JSON.stringify(server.transport)}; ` +
        `use one of ${MCP_TRANSPORTS.join(", ")}`);
    }
    for (const [header, value] of Object.entries(server.headers ?? {})) {
      if (typeof value === "string") {
        if (/^\$\{\w+\}$/.test(value)) {
          throw new Error(`mcpServers "${server.name}" header ${header} is ${value}, but the container's ` +
            "environment can't be set from config. Put the value in a Secrets Manager secret and use " +
            "{ \"secret\": \"<name or ARN>\" } (docs/configuration.md#mcp-servers)");
        }
      } else if (!value || typeof value.secret !== "string" || !value.secret.trim()) {
        throw new Error(`mcpServers "${server.name}" header ${header} must be text or { "secret": "<name or ARN>" }`);
      }
    }
  }
}

/** The Secrets Manager secrets named in MCP server headers, which the container must be able to read. */
export function mcpHeaderSecrets(config: Pick<AcceleratorConfig, "mcpServers">): string[] {
  const secrets = (config.mcpServers ?? []).flatMap((server) => Object.values(server.headers ?? {})
    .flatMap((value) => (typeof value === "string" ? [] : [value.secret])));
  return [...new Set(secrets)];
}

/**
 * Throws if any setting, at any depth, is the text "true" or "false" instead of
 * a JSON true or false. JavaScript treats the text "false" as true, so a quoted
 * "false" would silently turn a setting on.
 */
export function checkNoQuotedBooleans(value: unknown, path = ""): void {
  if (typeof value === "string" && /^(true|false)$/i.test(value.trim())) {
    throw new Error(
      `${path} is the text "${value}", not ${value.trim().toLowerCase()}. ` +
      `Remove the quotes in env.<env>.json: ${path.split(".").pop()?.replace(/\[\d+\]$/, "")}: ${value.trim().toLowerCase()}`);
  }
  if (Array.isArray(value)) {
    value.forEach((item, i) => checkNoQuotedBooleans(item, `${path}[${i}]`));
  } else if (value && typeof value === "object") {
    for (const [key, child] of Object.entries(value)) {
      if (key.startsWith("_")) continue;   // _comment fields are free text
      checkNoQuotedBooleans(child, path ? `${path}.${key}` : key);
    }
  }
}

/** The roles and access settings (ADR-023), with defaults filled in. */
export interface AccessSettings {
  /** Groups granting the administrator role. */
  adminGroups: string[];
  /** Groups granting the reviewer role. */
  reviewerGroups: string[];
  /** Groups allowed to use the platform; empty means every signed-in caller. */
  userGroups: string[];
  /** The OIDC token claim holding the caller's groups. */
  oidcGroupsClaim: string;
  /** Groups for `iam` and `api-key` callers, by caller. */
  principalGroups: Record<string, string[]>;
}

/** The deployment's roles and access settings, with defaults for any left out. */
export function accessSettings(
  config: Pick<AcceleratorConfig, "adminGroups" | "reviewerGroups" | "userGroups" | "oidcGroupsClaim" | "principalGroups">,
): AccessSettings {
  return {
    adminGroups:     config.adminGroups ?? ["admins"],
    reviewerGroups:  config.reviewerGroups ?? ["reviewers"],
    userGroups:      config.userGroups ?? [],
    oidcGroupsClaim: config.oidcGroupsClaim ?? "groups",
    principalGroups: config.principalGroups ?? {},
  };
}

// A role ARN with a path never matches: an assumed-role session ARN doesn't carry the path
const ROLE_ARN_WITH_PATH = /^arn:[^:]+:iam::\d{12}:role\/.+\/.+$/;

/**
 * Throws if the roles and access settings can't work: no administrator group, a
 * group named `*` (reserved for use cases open to everyone), a group name that
 * isn't a non-empty string, or a `principalGroups` role ARN with a path.
 */
export function checkAccessSettings(
  config: Pick<AcceleratorConfig, "adminGroups" | "reviewerGroups" | "userGroups" | "oidcGroupsClaim" | "principalGroups">,
): void {
  const settings = accessSettings(config);
  if (settings.adminGroups.length === 0) {
    throw new Error("adminGroups must name at least one group, or no one could change use cases");
  }
  if (settings.reviewerGroups.length === 0) {
    throw new Error("reviewerGroups must name at least one group, or no one could decide reviews");
  }
  const lists: [string, unknown][] = [
    ["adminGroups", settings.adminGroups],
    ["reviewerGroups", settings.reviewerGroups],
    ["userGroups", settings.userGroups],
    ...Object.entries(settings.principalGroups).map(([k, v]): [string, unknown] => [`principalGroups["${k}"]`, v]),
  ];
  for (const [name, groups] of lists) {
    if (!Array.isArray(groups) || groups.some((g) => typeof g !== "string" || g.trim() === "")) {
      throw new Error(`${name} must be a list of group names`);
    }
    if (groups.includes("*")) {
      throw new Error(`${name} can't contain "*": it's reserved for use cases open to every signed-in caller`);
    }
  }
  if (typeof settings.oidcGroupsClaim !== "string" || settings.oidcGroupsClaim.trim() === "") {
    throw new Error("oidcGroupsClaim must name a token claim, such as groups or roles");
  }
  for (const key of Object.keys(settings.principalGroups)) {
    if (ROLE_ARN_WITH_PATH.test(key)) {
      throw new Error(
        `principalGroups key ${key} has a role path, so it would never match: callers are matched on ` +
        `arn:<partition>:iam::<account>:role/<RoleName>, without the path`);
    }
  }
}

/** Scores (0–1) below which the nightly RAGAS evaluation alarms and emails, one per metric. */
export interface EvaluationThresholds {
  /** Share of the answer's claims the passages support. */
  faithfulness: number;
  /** How closely questions generated from the answer match the real question. */
  answerRelevancy: number;
  /** How relevant the passages are to the question. */
  contextPrecision: number;
  /** How much of the correct answer the passages contain. */
  contextRecall: number;
}

/**
 * `evaluationThresholds` when a metric isn't set. Answer relevancy compares
 * embeddings, and Titan Text Embeddings v2 scores questions that mean the same
 * thing around 0.5–0.7, so its default is lower than the RAGAS usual of 0.70.
 */
export const DEFAULT_EVALUATION_THRESHOLDS: EvaluationThresholds = {
  faithfulness: 0.75, answerRelevancy: 0.45, contextPrecision: 0.65, contextRecall: 0.65,
};

/** The deployment's evaluation thresholds with defaults filled in; throws for an unknown metric or a value outside 0–1. */
export function evaluationThresholds(config: Pick<AcceleratorConfig, "evaluationThresholds">): EvaluationThresholds {
  const given = config.evaluationThresholds ?? {};
  for (const [metric, value] of Object.entries(given)) {
    if (!(metric in DEFAULT_EVALUATION_THRESHOLDS)) {
      throw new Error(`evaluationThresholds has an unknown metric "${metric}". ` +
        `Use ${Object.keys(DEFAULT_EVALUATION_THRESHOLDS).join(", ")}`);
    }
    if (typeof value !== "number" || value < 0 || value > 1) {
      throw new Error(`evaluationThresholds.${metric} must be a number from 0 to 1. Got ${JSON.stringify(value)}`);
    }
  }
  return { ...DEFAULT_EVALUATION_THRESHOLDS, ...given };
}

/**
 * The embedding models the platform can call, with the size of their vectors.
 * `get_embedding()` in the shared utils speaks each one's request format, and a
 * Knowledge Base the stacks create sizes its index from this.
 */
export const EMBEDDING_DIMENSIONS: Record<string, number> = {
  "amazon.titan-embed-text-v2:0": 1024,
  "amazon.titan-embed-text-v1":   1536,
  "cohere.embed-english-v3":      1024,
  "cohere.embed-multilingual-v3": 1024,
};

/** Throws if `embeddingModelId` isn't one the platform can call (EMBEDDING_DIMENSIONS). */
export function checkEmbeddingModel(config: Pick<AcceleratorConfig, "embeddingModelId">): void {
  if (!(config.embeddingModelId in EMBEDDING_DIMENSIONS)) {
    throw new Error(
      `embeddingModelId ${config.embeddingModelId} isn't supported; use one of ` +
      Object.keys(EMBEDDING_DIMENSIONS).join(", "));
  }
}

/** The deployment's models, which every env.<env>.json must set: the platform chooses none for you. */
export const REQUIRED_MODEL_SETTINGS = ["bedrockModelId", "fallbackModelId", "judgeModelId", "judgeFallbackModelId"] as const;

/**
 * Throws if any of the deployment's four models is missing, empty or not a model ID, such
 * as the placeholder env.example.json has, naming each one. There's no default model:
 * models cost money, are retired on Bedrock's schedule and may not be allowed by your
 * Landing Zone, so the deployer chooses them.
 */
export function checkModelsSet(config: Partial<Record<(typeof REQUIRED_MODEL_SETTINGS)[number], unknown>>): void {
  const problems = REQUIRED_MODEL_SETTINGS.flatMap((name) => {
    const value = config[name];
    if (value === undefined || value === null || (typeof value === "string" && value.trim() === "")) {
      return [`${name} is missing`];
    }
    if (typeof value !== "string" || /[\s<>]/.test(value)) {
      return [`${name} isn't a model ID (got ${JSON.stringify(value)})`];
    }
    return [];
  });
  if (problems.length) {
    throw new Error(`Choose the deployment's models in env.<env>.json: ${problems.join("; ")}. Each is a model ` +
      "or inference profile ID, such as eu.anthropic.claude-sonnet-4-6, and none has a default " +
      "(docs/configuration.md#models)");
  }
}

/**
 * Throws if `allowedModelIds` is set but isn't a non-empty list of model IDs, or
 * leaves out one of the deployment's own models, which every use case without
 * its own falls back to.
 */
export function checkAllowedModels(
  config: Pick<AcceleratorConfig, "allowedModelIds" | "bedrockModelId" | "fallbackModelId" | "judgeModelId"
    | "judgeFallbackModelId">,
): void {
  const allowed = config.allowedModelIds;
  if (allowed === undefined) {
    return;
  }
  if (!Array.isArray(allowed) || allowed.length === 0
      || allowed.some((m) => typeof m !== "string" || m.trim() === "" || /[\s<>]/.test(m))) {
    throw new Error("allowedModelIds must be a non-empty list of model IDs, or left out to allow any model");
  }
  const own: [string, string][] = [
    ["bedrockModelId", config.bedrockModelId],
    ["fallbackModelId", config.fallbackModelId],
    ["judgeModelId", config.judgeModelId],
    ["judgeFallbackModelId", config.judgeFallbackModelId],
  ];
  const missing = own.filter(([, id]) => !allowed.includes(id));
  if (missing.length) {
    throw new Error(
      `allowedModelIds must include the deployment's own models; missing ` +
      missing.map(([name, id]) => `${id} (${name})`).join(", "));
  }
}

/**
 * Throws if `knowledgeBaseParsingModelId` is set where it has no effect or can't be
 * called: without a Knowledge Base the Foundation stack creates, as a prompt router,
 * or missing from `allowedModelIds`.
 */
export function checkKnowledgeBaseParsing(
  config: Pick<AcceleratorConfig, "knowledgeBaseParsingModelId" | "vectorStoreBackend" | "enableBedrockKnowledgeBase"
    | "bedrockKnowledgeBaseId" | "allowedModelIds">,
): void {
  const model = config.knowledgeBaseParsingModelId;
  if (model === undefined) {
    return;
  }
  if (typeof model !== "string" || model.trim() === "" || isPromptRouter(model)) {
    throw new Error("knowledgeBaseParsingModelId must be a model or inference profile ID, such as " +
      "eu.anthropic.claude-haiku-4-5-20251001-v1:0, or left out for Bedrock's default parser");
  }
  if (config.bedrockKnowledgeBaseId) {
    throw new Error("knowledgeBaseParsingModelId only sets the parser of the Knowledge Base the Foundation " +
      "stack creates; with bedrockKnowledgeBaseId, set the parser on your Knowledge Base's data source instead");
  }
  if (config.vectorStoreBackend !== "bedrock-kb" && config.enableBedrockKnowledgeBase !== true) {
    throw new Error("knowledgeBaseParsingModelId needs a Knowledge Base: set vectorStoreBackend to bedrock-kb " +
      "or enableBedrockKnowledgeBase to true, or leave it out");
  }
  if (config.allowedModelIds && !config.allowedModelIds.includes(model)) {
    throw new Error(`allowedModelIds must include knowledgeBaseParsingModelId (${model})`);
  }
}

/**
 * The geography prefixes an inference profile called from a Region can have, by the
 * start of the Region's name. Regions not listed, such as ca-, sa- or me-, aren't
 * checked, so a profile Bedrock adds there later isn't refused.
 */
const PROFILE_GEOGRAPHIES: [RegExp, string[]][] = [
  [/^us-gov-/, ["us-gov"]],
  [/^us-/, ["us"]],
  [/^eu-/, ["eu"]],
  [/^ap-/, ["apac", "jp", "au"]],
];

/**
 * Throws if a model the deployment calls is a geographic inference profile, such as
 * `eu.anthropic.claude-sonnet-4-6`, for a different geography from the Region's:
 * Bedrock refuses every call to it, so each question would fail. `global.` profiles,
 * plain model IDs and ARNs aren't checked.
 */
export function checkModelGeography(
  config: Pick<AcceleratorConfig, "region" | "bedrockModelId" | "judgeModelId" | "allowedModelIds" | "promptRouters"
    | "knowledgeBaseParsingModelId"> & Partial<Pick<AcceleratorConfig, "fallbackModelId" | "judgeFallbackModelId">>,
): void {
  const allowed = PROFILE_GEOGRAPHIES.find(([region]) => region.test(config.region))?.[1];
  if (!allowed) {
    return;
  }
  const models: [string, string | undefined][] = [
    ["bedrockModelId", config.bedrockModelId],
    ["fallbackModelId", config.fallbackModelId],
    ["judgeModelId", config.judgeModelId],
    ["judgeFallbackModelId", config.judgeFallbackModelId],
    ["knowledgeBaseParsingModelId", config.knowledgeBaseParsingModelId],
    ...(config.allowedModelIds ?? []).map((id): [string, string] => ["allowedModelIds", id]),
    ...Object.entries(config.promptRouters ?? {}).flatMap(([name, router]) =>
      (["defaultModelId", "alternateModelId", "fallbackModelId"] as const)
        .map((field): [string, string | undefined] => [`promptRouters.${name}.${field}`, router[field]])),
  ];
  const wrong = models.filter(([, id]) => {
    const geography = typeof id === "string" ? GEO_PREFIX.exec(id)?.[1] : undefined;
    return geography !== undefined && geography !== "global" && !allowed.includes(geography);
  });
  if (wrong.length) {
    const prefixes = [...allowed, "global"].map((p) => `${p}.`).join(", ");
    throw new Error(`These models are inference profiles for another geography, which can't be called from ` +
      `${config.region}: ${wrong.map(([field, id]) => `${id} (${field})`).join(", ")}. Change each prefix to one ` +
      `of ${prefixes}, where Bedrock offers the model with it (docs/configuration.md#models-outside-the-eu)`);
  }
}

/** The deployment's reranking: the rerank model, the Region it's called in and the models use cases may choose. */
export interface RerankSettings {
  /** The rerank model's ID, such as amazon.rerank-v1:0. */
  modelId: string;
  /** The Region the model is called in. */
  region: string;
  /** `allowedRerankModelIds` as set; empty when unset. */
  allowedModelIds: string[];
  /**
   * The rerank models a use case may choose, which IAM grants: `allowedRerankModelIds`, or
   * with none, every model in `KNOWN_RERANK_MODELS` and the deployment's own.
   */
  choosableModelIds: string[];
}

/**
 * Rerank models Bedrock offers. AWS adds models faster than this list changes, so another only warns.
 * The same as KNOWN_RERANK_MODELS in src/services/shared/src/utils.py, which a test checks.
 */
export const KNOWN_RERANK_MODELS = new Set(["amazon.rerank-v1:0", "cohere.rerank-v3-5:0"]);

const REGION_NAME = /^[a-z]{2}(-[a-z]+)+-\d+$/;

const RERANK_MODEL_ID = /^[a-z0-9-]+\.[A-Za-z0-9.:-]+$/;

/** Whether `id` is a plain model ID a rerank call can name: not an inference profile, router or ARN. */
function isRerankModelId(id: unknown): id is string {
  return typeof id === "string" && RERANK_MODEL_ID.test(id) && !GEO_PREFIX.test(id) && !isPromptRouter(id);
}

/**
 * The deployment's reranking, or `undefined` when `rerankModelId` is unset and nothing
 * is reranked. `rerankRegion` defaults to the deployment's Region. Throws if
 * `rerankModelId` isn't a model ID, if `rerankRegion` isn't a Region name, if
 * `allowedRerankModelIds` isn't a non-empty list of model IDs that includes
 * `rerankModelId`, or if either is set without a model.
 */
export function rerankSettings(
  config: Pick<AcceleratorConfig, "rerankModelId" | "rerankRegion" | "allowedRerankModelIds" | "region">,
): RerankSettings | undefined {
  const { rerankModelId: modelId, rerankRegion, allowedRerankModelIds: allowed } = config;
  if (rerankRegion !== undefined && (typeof rerankRegion !== "string" || !REGION_NAME.test(rerankRegion))) {
    throw new Error(`rerankRegion must be a Region name, such as eu-central-1, or left out for the ` +
      `deployment's Region. Got ${JSON.stringify(rerankRegion)}`);
  }
  if (modelId === undefined) {
    for (const [name, value] of [["rerankRegion", rerankRegion], ["allowedRerankModelIds", allowed]] as const) {
      if (value !== undefined) {
        throw new Error(`${name} has no effect without rerankModelId: set the rerank model, ` +
          `such as amazon.rerank-v1:0, or leave ${name} out`);
      }
    }
    return undefined;
  }
  if (!isRerankModelId(modelId)) {
    throw new Error("rerankModelId must be a rerank model ID, such as amazon.rerank-v1:0 " +
      "(rerank models have no inference profiles), or left out to turn reranking off. " +
      `Got ${JSON.stringify(modelId)}`);
  }
  if (allowed !== undefined) {
    if (!Array.isArray(allowed) || allowed.length === 0 || !allowed.every(isRerankModelId)) {
      throw new Error("allowedRerankModelIds must be a non-empty list of rerank model IDs, such as " +
        `["amazon.rerank-v1:0"], or left out to allow either rerank model. Got ${JSON.stringify(allowed)}`);
    }
    if (!allowed.includes(modelId)) {
      throw new Error(`allowedRerankModelIds must include the deployment's own rerankModelId (${modelId})`);
    }
  }
  const listed = allowed ? [...new Set(allowed)] : [];
  return {
    modelId,
    region: rerankRegion ?? config.region,
    allowedModelIds: listed,
    choosableModelIds: listed.length ? listed : [...new Set([...KNOWN_RERANK_MODELS, modelId])],
  };
}

/** Warnings about the rerank models, for each Bedrock isn't known to offer for reranking. */
export function rerankWarnings(config: Pick<AcceleratorConfig, "rerankModelId" | "allowedRerankModelIds">): string[] {
  const named: [string, string][] = [
    ...(config.rerankModelId ? [["rerankModelId", config.rerankModelId] as [string, string]] : []),
    ...(config.allowedRerankModelIds ?? []).filter((m) => m !== config.rerankModelId)
      .map((m) => ["allowedRerankModelIds", m] as [string, string]),
  ];
  return named.filter(([, model]) => !KNOWN_RERANK_MODELS.has(model)).map(([field, model]) =>
    `${field}: ${model} isn't a rerank model the platform knows (${[...KNOWN_RERANK_MODELS].join(", ")}); ` +
    "check that Bedrock offers it for reranking in rerankRegion");
}

/** How a use case names a router from `promptRouters` as its model: `prompt-router:<name>`. */
export const PROMPT_ROUTER_PREFIX = "prompt-router:";

/** The most routers a deployment can define. Each adds alerts, IAM and console entries. */
export const MAX_PROMPT_ROUTERS = 3;

const ROUTER_NAME = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const ROUTER_NAME_MAX = 20;
const ROUTER_FIELDS = new Set(["defaultModelId", "alternateModelId", "responseQualityDifference", "arn", "fallbackModelId"]);
const GEO_PREFIX = /^(us|us-gov|eu|apac|jp|au|ca|global)\./;

/**
 * Foundation models Bedrock is known to route between: the ones in AWS's ready-made
 * routers. AWS's list changes faster than this one, so a model not on it only warns.
 */
export const KNOWN_ROUTING_MODELS = new Set([
  "amazon.nova-lite-v1:0",
  "amazon.nova-pro-v1:0",
  "anthropic.claude-3-haiku-20240307-v1:0",
  "anthropic.claude-3-5-sonnet-20240620-v1:0",
  "meta.llama3-1-8b-instruct-v1:0",
  "meta.llama3-1-70b-instruct-v1:0",
]);

/** Regions where prompt routing has been seen to work. Others only warn, since AWS adds Regions. */
export const KNOWN_ROUTING_REGIONS = new Set(["us-east-1", "eu-west-1", "eu-central-1", "eu-west-3"]);

/** Whether a model ID names a prompt router: `prompt-router:<name>`, or a router ARN. */
export function isPromptRouter(modelId: string | undefined): boolean {
  return typeof modelId === "string"
    && (modelId.startsWith(PROMPT_ROUTER_PREFIX) || /:(default-)?prompt-router\//.test(modelId));
}

/** The provider part of a model or profile ID, such as `amazon` for `eu.amazon.nova-lite-v1:0`. */
function provider(modelId: string): string {
  return modelId.replace(GEO_PREFIX, "").split(".")[0];
}

/**
 * Throws on a `promptRouters` setting that can't work, and on a router where one
 * isn't allowed: as `bedrockModelId`, a fallback or a judge model, or in
 * `allowedModelIds` (each router is added there automatically).
 */
export function checkPromptRouters(
  config: Pick<AcceleratorConfig, "promptRouters" | "region" | "bedrockModelId" | "fallbackModelId"
    | "judgeModelId" | "judgeFallbackModelId" | "allowedModelIds">,
): void {
  const deploymentModels: [string, string | undefined][] = [
    ["bedrockModelId", config.bedrockModelId],
    ["fallbackModelId", config.fallbackModelId],
    ["judgeModelId", config.judgeModelId],
    ["judgeFallbackModelId", config.judgeFallbackModelId],
  ];
  for (const [field, id] of deploymentModels) {
    if (isPromptRouter(id)) {
      throw new Error(`${field} can't be a prompt router: a router is only ever chosen as a simple-rag ` +
        `use case's model. Define it in promptRouters and choose it per use case`);
    }
  }
  const listedRouter = (config.allowedModelIds ?? []).find((id) => isPromptRouter(id));
  if (listedRouter) {
    throw new Error(`allowedModelIds can't list ${listedRouter}: define the router in promptRouters, ` +
      `which adds it and its models to allowedModelIds`);
  }

  const routers = config.promptRouters;
  if (routers === undefined) {
    return;
  }
  if (typeof routers !== "object" || routers === null || Array.isArray(routers)) {
    throw new Error("promptRouters must be a map of router name to settings");
  }
  const names = Object.keys(routers);
  if (names.length > MAX_PROMPT_ROUTERS) {
    throw new Error(`promptRouters can define at most ${MAX_PROMPT_ROUTERS} routers. Got ${names.length}`);
  }
  for (const name of names) {
    const where = `promptRouters.${name}`;
    if (!ROUTER_NAME.test(name) || name.length > ROUTER_NAME_MAX) {
      throw new Error(`${where}: a router name is 1–${ROUTER_NAME_MAX} lowercase letters, numbers and ` +
        `hyphens, not starting or ending with a hyphen`);
    }
    const router = routers[name] as Record<string, unknown>;
    if (typeof router !== "object" || router === null || Array.isArray(router)) {
      throw new Error(`${where} must be an object`);
    }
    const unknown = Object.keys(router).filter((key) => !ROUTER_FIELDS.has(key));
    if (unknown.length) {
      throw new Error(`${where} has an unknown setting "${unknown[0]}"; a router takes ` +
        [...ROUTER_FIELDS].join(", "));
    }
    const hasPair = ["defaultModelId", "alternateModelId", "responseQualityDifference"].some((k) => k in router);
    const hasArn = "arn" in router;
    if (hasPair === hasArn) {
      throw new Error(`${where} needs either defaultModelId, alternateModelId and responseQualityDifference ` +
        `(the platform creates the router) or arn (a router that already exists), not ${hasPair ? "both" : "neither"}`);
    }
    if (hasPair) {
      checkModelPair(where, router);
    } else if (typeof router.arn !== "string"
        || !new RegExp(`^arn:aws[a-z-]*:bedrock:${config.region}:\\d{12}:(prompt-router/[a-z0-9]+|default-prompt-router/[A-Za-z0-9.:-]+)$`)
          .test(router.arn)) {
      throw new Error(`${where}.arn must be the ARN of a prompt router in ${config.region}, such as ` +
        `arn:aws:bedrock:${config.region}:123456789012:prompt-router/abc123. Got ${JSON.stringify(router.arn)}`);
    }
    const fallback = router.fallbackModelId;
    if (fallback !== undefined && (typeof fallback !== "string" || fallback.trim() === "" || isPromptRouter(fallback))) {
      throw new Error(`${where}.fallbackModelId must be a plain model ID: the fallback is there for when ` +
        `the router fails, so it can't be a router`);
    }
  }
}

function checkModelPair(where: string, router: Record<string, unknown>): void {
  for (const field of ["defaultModelId", "alternateModelId"]) {
    const id = router[field];
    if (typeof id !== "string" || id.trim() === "") {
      throw new Error(`${where}.${field} is required: the router chooses between two models`);
    }
    if (/[\s<>]/.test(id)) {
      throw new Error(`${where}.${field} isn't a model ID: replace the <choose ...> placeholder from ` +
        `env.example.json with a model or inference profile ID. Got ${JSON.stringify(id)}`);
    }
    if (id.startsWith("arn:") || isPromptRouter(id)) {
      throw new Error(`${where}.${field} must be a model or inference profile ID, not an ARN. Got ${id}`);
    }
  }
  const [first, second] = [router.defaultModelId as string, router.alternateModelId as string];
  if (first === second) {
    throw new Error(`${where}: defaultModelId and alternateModelId must be different models`);
  }
  if (provider(first) !== provider(second)) {
    throw new Error(`${where}: defaultModelId and alternateModelId must come from the same provider ` +
      `(Bedrock refuses a router across providers). Got ${provider(first)} and ${provider(second)}`);
  }
  const difference = router.responseQualityDifference;
  if (typeof difference !== "number" || !Number.isInteger(difference) || difference < 0 || difference > 100
      || difference % 5 !== 0) {
    throw new Error(`${where}.responseQualityDifference must be a percentage from 0 to 100 in steps of 5, ` +
      `such as 50. Got ${JSON.stringify(difference)}`);
  }
}

/**
 * What synth warns about in `promptRouters`: settings that may work but often don't.
 * A model or Region not known to support routing fails when Foundation creates the
 * router, if at all.
 */
export function promptRouterWarnings(
  config: Pick<AcceleratorConfig, "promptRouters" | "region" | "allowedModelIds">,
): string[] {
  const routers = config.promptRouters ?? {};
  const warnings: string[] = [];
  if (Object.keys(routers).length && !KNOWN_ROUTING_REGIONS.has(config.region)) {
    warnings.push(`promptRouters: prompt routing isn't known to be offered in ${config.region} ` +
      `(known: ${[...KNOWN_ROUTING_REGIONS].join(", ")}); creating or calling a router may fail`);
  }
  for (const [name, router] of Object.entries(routers)) {
    for (const id of [router.defaultModelId, router.alternateModelId]) {
      if (id && !KNOWN_ROUTING_MODELS.has(id.replace(GEO_PREFIX, ""))) {
        warnings.push(`promptRouters.${name}: ${id} isn't known to support prompt routing; ` +
          `Bedrock refuses the router when Foundation deploys if it doesn't`);
      }
    }
    if (router.arn && config.allowedModelIds) {
      warnings.push(`promptRouters.${name}: list the models behind ${router.arn} in allowedModelIds too. ` +
        `They aren't known until Foundation deploys, so they can't be added for you, and IAM only grants listed models`);
    }
  }
  return warnings;
}

/**
 * The config with each router in `promptRouters` added to `allowedModelIds`, as
 * `prompt-router:<name>`, with its models and its fallback model, when the list is set.
 */
export function withRouterModels<T extends Pick<AcceleratorConfig, "allowedModelIds" | "promptRouters">>(config: T): T {
  if (!config.allowedModelIds || !config.promptRouters) {
    return config;
  }
  const added = Object.entries(config.promptRouters).flatMap(([name, router]) =>
    [`${PROMPT_ROUTER_PREFIX}${name}`, router.defaultModelId, router.alternateModelId, router.fallbackModelId]);
  const allowed = [...new Set([...config.allowedModelIds, ...added.filter((id): id is string => !!id)])];
  return { ...config, allowedModelIds: allowed };
}

/**
 * Whether the deployment gets the production rules: unless `deploymentType` is
 * `dev`. Throws if it's set to anything but `dev` or `prod`. The environment
 * name plays no part, so one called `live` can't get dev's rules by mistake.
 */
export function isProduction(config: Pick<AcceleratorConfig, "deploymentType">): boolean {
  const type: unknown = config.deploymentType;
  if (type !== undefined && type !== "dev" && type !== "prod") {
    throw new Error(`deploymentType must be "dev" or "prod". Got ${JSON.stringify(type)}`);
  }
  return type !== "dev";
}

/**
 * Whether the WAF has the known bad inputs and IP reputation rule groups; throws
 * if the setting isn't true or false, or turns them off in production.
 */
export function wafThreatRulesEnabled(
  config: Pick<AcceleratorConfig, "enableWafThreatRules" | "deploymentType">,
): boolean {
  const production = isProduction(config);
  const setting: unknown = config.enableWafThreatRules;
  if (setting !== undefined && typeof setting !== "boolean") {
    throw new Error(`enableWafThreatRules must be true or false. Got ${JSON.stringify(setting)}`);
  }
  if (setting === false && production) {
    throw new Error(
      'enableWafThreatRules can\'t be false unless deploymentType is "dev": production needs these WAF rule groups');
  }
  return setting ?? production;
}

/** The periods CloudWatch can keep logs for, in days; never expiring is left out. */
const LOG_RETENTION_PERIODS = Object.values(RetentionDays)
  .filter((days): days is RetentionDays => typeof days === "number" && days !== RetentionDays.INFINITE)
  .sort((a, b) => a - b);

/** The deployment's `logRetentionDays`, or the default 90; throws for a period CloudWatch doesn't offer. */
export function logRetentionDays(config: Pick<AcceleratorConfig, "logRetentionDays">): RetentionDays {
  const days = config.logRetentionDays === undefined ? RetentionDays.THREE_MONTHS : config.logRetentionDays;
  if (!LOG_RETENTION_PERIODS.includes(days)) {
    throw new Error(`logRetentionDays must be one of ${LOG_RETENTION_PERIODS.join(", ")}. Got ${JSON.stringify(days)}`);
  }
  return days;
}

/** The deployment's choice of encryption key: the keys AWS manages, one the platform creates, or an existing key. */
export type KmsEncryptionKey =
  | { kind: "aws-managed" }
  | { kind: "create" }
  | { kind: "existing"; keyArn: string };

/**
 * The deployment's `kmsEncryptionKey`, or `aws-managed`; throws for anything but
 * `aws-managed`, `create` or the ARN of a key in the deployment's Region.
 */
export function kmsEncryptionKey(config: Pick<AcceleratorConfig, "kmsEncryptionKey" | "region">): KmsEncryptionKey {
  const setting: unknown = config.kmsEncryptionKey;
  if (setting === undefined || setting === "aws-managed") return { kind: "aws-managed" };
  if (setting === "create") return { kind: "create" };
  const usage = 'kmsEncryptionKey must be "aws-managed", "create" or the ARN of a KMS key';
  if (typeof setting !== "string") throw new Error(`${usage}. Got ${JSON.stringify(setting)}`);
  const arn = /^arn:aws[a-z-]*:kms:([a-z0-9-]+):\d{12}:(key|alias)\/.+$/.exec(setting);
  if (!arn) throw new Error(`${usage}, such as arn:aws:kms:eu-west-1:111122223333:key/<key ID>. Got "${setting}"`);
  if (arn[2] === "alias") {
    throw new Error(`kmsEncryptionKey must be a key's ARN, not an alias's: some services accept only a key ARN. Got "${setting}"`);
  }
  if (arn[1] !== config.region) {
    throw new Error(`kmsEncryptionKey must be a key in the deployment's Region, ${config.region}: ` +
      `services can only use a key in their own Region. Got a key in ${arn[1]}`);
  }
  return { kind: "existing", keyArn: setting };
}

/** `appName` when it isn't set. */
export const DEFAULT_APP_NAME = "genai-accelerator";

/** The deployment's `appName`, or the default; throws if it isn't a valid name. */
export function appName(config: Pick<AcceleratorConfig, "appName">): string {
  const name = config.appName ?? DEFAULT_APP_NAME;
  if (!/^[a-z][a-z0-9-]{0,18}[a-z0-9]$/.test(name)) {
    throw new Error(
      `appName must be 2–20 characters: lowercase letters, numbers and hyphens, ` +
      `starting with a letter and not ending in a hyphen. Got "${name}"`);
  }
  return name;
}

/**
 * The deployment's `serviceNetwork`, or the default `public`; throws for a
 * combination that needs a VPC it won't have, or a `vpc` deployment whose
 * VPC settings are missing or don't match.
 */
export function serviceNetwork(
  config: Pick<AcceleratorConfig, "serviceNetwork" | "networkMode" | "vectorStoreBackend" | "agentcoreInVpc"
    | "vpcId" | "vpcCidrBlock" | "privateSubnetIds" | "availabilityZones" | "privateSubnetRouteTableIds">,
): "vpc" | "public" {
  const network = config.serviceNetwork ?? "public";
  if (network !== "vpc" && network !== "public") {
    throw new Error(`serviceNetwork must be "vpc" or "public". Got "${network}"`);
  }
  if (network === "vpc") checkVpcSettings(config);
  if (network === "public" && config.networkMode !== "regional-waf") {
    throw new Error(
      `serviceNetwork "public", the default, needs networkMode "regional-waf": a ` +
      `${config.networkMode} API is reachable only inside a VPC. Set serviceNetwork to "vpc"`);
  }
  if (network === "public" && config.vectorStoreBackend === "opensearch") {
    throw new Error(
      'serviceNetwork "public", the default, can\'t use vectorStoreBackend "opensearch": the ' +
      'collection is reachable only through its VPC endpoint. Set serviceNetwork to "vpc"');
  }
  if (network === "public" && config.agentcoreInVpc === true) {
    throw new Error('agentcoreInVpc can\'t be true with serviceNetwork "public", the default: there\'s no VPC to run it in');
  }
  return network;
}

/** Throws unless the VPC settings describe the VPC completely and consistently. */
function checkVpcSettings(
  config: Pick<AcceleratorConfig,
    "vpcId" | "vpcCidrBlock" | "privateSubnetIds" | "availabilityZones" | "privateSubnetRouteTableIds">,
): void {
  if (!config.vpcId) {
    throw new Error('vpcId is required when serviceNetwork is "vpc"');
  }
  if (!config.vpcCidrBlock || !/^\d{1,3}(\.\d{1,3}){3}\/\d{1,2}$/.test(config.vpcCidrBlock)) {
    throw new Error(
      'vpcCidrBlock is required when serviceNetwork is "vpc": the VPC\'s IPv4 CIDR block, such as "10.0.0.0/16"');
  }
  const subnets = config.privateSubnetIds ?? [];
  if (subnets.length < 2) {
    throw new Error('serviceNetwork "vpc" needs at least two privateSubnetIds, in different Availability Zones');
  }
  for (const field of ["availabilityZones", "privateSubnetRouteTableIds"] as const) {
    if ((config[field] ?? []).length !== subnets.length) {
      throw new Error(`${field} needs one entry for each of the ${subnets.length} privateSubnetIds, in the same order`);
    }
  }
  if (new Set(config.availabilityZones).size < 2) {
    throw new Error("privateSubnetIds must be in at least two different Availability Zones");
  }
}

/** Tags for every stack: `Project` defaults to `appName`, and `Environment` is always the deploy environment. */
export function stackTags(config: Pick<AcceleratorConfig, "appName" | "tags">, env: string): Record<string, string> {
  return {
    Project: appName(config),
    ...config.tags,
    Environment: env,
  };
}
