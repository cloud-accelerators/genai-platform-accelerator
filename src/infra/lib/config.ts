import * as fs from "fs";
import * as path from "path";

/** Runtime that serves a use case. */
export type RuntimeType = "simple-rag" | "strands" | "pipeline";
/** How ingestion splits documents into chunks. */
export type ChunkStrategy = "fixed" | "semantic" | "hierarchical";

/** An MCP server the Strands AgentCore Runtime connects to at container startup. */
export interface McpServerConfig {
  /**
   * The server's name, unique in `mcpServers`: shown in logs, and how a use case's
   * `allowedTools` gives an agent its tools (`"mcp:<name>"`).
   */
  name: string;
  /** SSE endpoint URL, e.g. "https://mcp.internal/sse". */
  url: string;
  /**
   * HTTP headers sent on every request.  Values of the form "${ENV_VAR}" are
   * expanded from the container environment at startup — use this pattern to
   * keep secrets out of config files.
   */
  headers?: Record<string, string>;
}

/**
 * A use case defined in config. Legacy: only used by the deprecated
 * {@link AcceleratorConfig.useCases} field. Use cases are now registered at
 * runtime via `POST /registry` or defined with CDK constructs.
 */
export interface UseCaseDefinition {
  /** URL-safe use case ID, e.g. "hr-assistant". */
  id: string;
  /** Human-readable name. */
  name: string;
  /** What the use case is for. */
  description: string;
  /** Runtime that serves the use case. */
  runtime: RuntimeType;
  /** Vector index the use case retrieves from. */
  knowledgeIndexName?: string;
  /** Overrides the global ragTopK. */
  ragTopK?: number;
  /** System prompt for the model. */
  systemPrompt?: string;
  /** Overrides the global defaultChunkStrategy. */
  chunkStrategy?: ChunkStrategy;
  /** Name of the Strands agent Lambda (strands runtime). */
  strandsAgentFunctionName?: string;
  /** Overrides the global bedrockModelId. */
  modelId?: string;
  /**
   * Overrides the global fallbackModelId for this use case.
   * High-stakes use cases (legal, medical) can specify a stronger fallback.
   */
  fallbackModelId?: string;
  /** Overrides the global judgeConfidenceThreshold. */
  judgeConfidenceThreshold?: number;
  /**
   * Overrides the global maxTokens for this use case.
   * Set higher for summarisation (8192), lower for Q&A (512) to reduce cost.
   */
  maxTokens?: number;
  /**
   * Overrides the global similarityThreshold for semantic cache lookups.
   * Legal/contract use cases should use a higher value (0.97+) to avoid
   * serving subtly-different cached answers.
   */
  similarityThreshold?: number;
  /** Turns the semantic cache off for this use case; can't turn it on when the deployment has it off. */
  enableSemanticCache?: boolean;
  /** Turns the judge off for this use case; can't turn it on when the deployment has it off. */
  enableLlmJudge?: boolean;
  /** Turns human review off for this use case; can't turn it on when the deployment has it off. */
  enableHitlEscalation?: boolean;
  /** Overrides the global enableStreaming. */
  enableStreaming?: boolean;
  /** Overrides the global enableConversationMemory. */
  enableConversationMemory?: boolean;
  /** Overrides the global maxConversationTurns. */
  maxConversationTurns?: number;
  /** Bedrock Guardrail to apply instead of the platform guardrail. */
  guardrailId?: string;
  /**
   * Daily token budget for this use case across all users.
   * Enforced independently of perUserDailyTokenBudget.
   */
  dailyTokenBudget?: number;
}

/** Settings for the platform Bedrock Guardrail. */
export interface GuardrailConfig {
  /** Topics the model will refuse to discuss. */
  deniedTopics: string[];
  /** Competitor names the model will not promote. */
  competitorNames: string[];
  /** Enable grounding and relevance checks (threshold 0.75). */
  enableGrounding: boolean;
  /** PII types that block the request entirely, e.g. "CREDIT_DEBIT_CARD_NUMBER". */
  piiTypesToBlock: string[];
  /** PII types anonymised in user questions, e.g. "EMAIL". Answers aren't changed: they come from your documents. */
  piiTypesToAnonymize: string[];
}

/**
 * Infrastructure config, loaded from `config/env.{env}.json`.
 * Every field is described in docs/configuration.md — keep the two in step.
 */
export interface AcceleratorConfig {
  /** AWS Region to deploy into, e.g. "eu-west-1". */
  region: string;
  /** Resource tags applied to all stacks. `Environment` is added automatically, and `Project` defaults to `appName`. */
  tags: Record<string, string>;
  /**
   * Where the platform's Lambdas run (ADR-021). `vpc` (default): in the private
   * subnets of `vpcId`, reaching AWS services through VPC endpoints and the VPC's
   * NAT. `public`: outside any VPC, reaching AWS services over their public
   * endpoints, with no VPC, security group or endpoints; refused with the private
   * network modes and the `opensearch` backend. Doesn't change how clients reach the API.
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
   * through a NAT. Required when `serviceNetwork` is `vpc`.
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
   * Primary LLM for inference: a model ID or cross-Region inference profile ID.
   * Current Claude models need an inference profile (`eu.*` keeps inference in EU Regions).
   */
  bedrockModelId: string;
  /** Model used by LLM-as-Judge. */
  judgeModelId: string;
  /** Embedding model. Must be the same across all indexes; changing it invalidates the vector store. */
  embeddingModelId: string;
  /**
   * Fallback model used when bedrockModelId is throttled or unavailable.
   * Defaults to judgeModelId if omitted.  Must be a model already enabled in your account.
   */
  fallbackModelId?: string;
  /**
   * Model the judge falls back to when judgeModelId is throttled or unavailable.
   * Defaults to bedrockModelId.
   */
  judgeFallbackModelId?: string;
  /**
   * Failed calls of a model in the last 15 minutes before its fallback is called
   * first instead. Default: 5.
   */
  modelFailoverThreshold?: number;
  /**
   * The models a use case may name as its `modelId` or `fallbackModelId`: model IDs,
   * inference profile IDs, prompt router ARNs or custom model ARNs. Must include the
   * deployment's own models. Unset: any model.
   */
  allowedModelIds?: string[];

  // Cognito
  /** Import an existing Cognito user pool instead of creating one. */
  cognitoUserPoolId?: string;
  /**
   * Domain prefix for Cognito hosted UI — required for private-alb-waf with an existing user pool
   * e.g. "accelerator-123456789012". Omit when creating a new pool (auto-generated).
   */
  cognitoUserPoolDomainPrefix?: string;

  /**
   * URLs of browser UIs that sign in through the Cognito hosted login page, such as
   * the example UIs in src/frontend run locally (`http://localhost:5173/`). When set,
   * the Security stack creates a Cognito domain and adds these as the app client's
   * callback and sign-out URLs. Needs `authMode: "cognito"`.
   */
  frontendUrls?: string[];

  // Global defaults
  /** Minimum cosine similarity for a semantic cache hit, 0–1 (e.g. 0.92). */
  similarityThreshold: number;
  /** Minimum judge score (1–6) before HITL escalation is triggered; 6 escalates every answer. */
  judgeConfidenceThreshold: number;
  /** Number of chunks retrieved from the vector store per query. */
  ragTopK: number;
  /** Maximum output tokens per response. */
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
  /** Stream Bedrock tokens over WebSocket as they are generated (simple-rag only). */
  enableStreaming: boolean;
  /** Keep multi-turn session history in DynamoDB. */
  enableConversationMemory: boolean;
  /** Maximum turns kept per session before the oldest are pruned. */
  maxConversationTurns: number;
  /**
   * Run Rekognition + Comprehend content gates on every request.
   * Set false for internal-only deployments where users are authenticated employees —
   * saves 200–500 ms and pre-validation API cost per request.
   */
  enablePreValidation?: boolean;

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

  /**
   * Use cases — legacy field, no longer used by orchestration.
   * Use AcceleratorUseCasesStack (src/infra/lib/stacks/use-cases.ts) to define use cases via CDK constructs.
   */
  useCases?: UseCaseDefinition[];

  // Evaluation
  /** Schedule expression for the nightly evaluation, e.g. "cron(0 2 * * ? *)". */
  evaluationSchedule: string;
  /**
   * Which evaluation strategy to run nightly:
   *   ragas    — custom RAGAS-style metrics inline (faithfulness, relevancy, precision, recall)
   *   bedrock  — submit an async Bedrock Model Evaluation job (managed, lower ops overhead)
   *   both     — run RAGAS inline + submit Bedrock job
   *   disabled — skip evaluation entirely
   */
  evaluationMode?: "ragas" | "bedrock" | "both" | "disabled";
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
   * must not contain identifiable personal data.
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
   * Each entry is connected once at container startup. An agent gets a server's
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
   */
  agentcoreGatewayId?: string;

  /**
   * Create an example AgentCore Gateway, with IAM inbound authorization and one Lambda
   * tool (get_office_hours), and give it to the shared Strands container. For dev and
   * test deployments: it shows an agent using a Gateway tool, and the system tests use
   * it. Default false. Can't be combined with agentcoreGatewayId.
   */
  exampleGateway?: boolean;

  /**
   * Send the Strands AgentCore Runtime's traces to X-Ray. Default `false`.
   * Needs CloudWatch Transaction Search enabled in the account and Region
   * first (X-Ray trace segment destination set to CloudWatch Logs); without
   * it the Orchestration stack fails to create the trace delivery.
   */
  agentcoreTracingEnabled?: boolean;

  // Alerting
  /** Email address for CloudWatch alarm notifications. */
  alarmEmailAddress: string;
  /** Email address subscribed to HITL review requests (the expert topic). Confirm the subscription email after deploying. */
  hitlNotificationEmail: string;
}

/** Load and parse `config/env.{env}.json`; throws if the file doesn't exist. */
export function loadConfig(env: string): AcceleratorConfig {
  const configPath = path.join(__dirname, `../config/env.${env}.json`);
  if (!fs.existsSync(configPath)) {
    throw new Error(`Config file not found: ${configPath}\nCopy env.example.json to env.${env}.json`);
  }
  const config = JSON.parse(fs.readFileSync(configPath, "utf-8"));
  checkNoQuotedBooleans(config);
  checkGatewaySettings(config);
  checkAccessSettings(config);
  checkAllowedModels(config);
  checkEmbeddingModel(config);
  checkRemovedSettings(config);
  return config as AcceleratorConfig;
}

/** Settings that were removed, and what replaced each. */
const REMOVED_SETTINGS: Record<string, string> = {
  goldenDatasetS3Key: "each use case now has its own golden dataset at eval/<useCaseId>/golden-dataset.jsonl " +
    "in the knowledge bucket. Move your dataset there (see docs/runbooks/ragas-evaluation.md) and delete the setting",
};

/** Throws if the config still has a removed setting, which would otherwise be silently ignored. */
export function checkRemovedSettings(config: object): void {
  for (const [name, replacement] of Object.entries(REMOVED_SETTINGS)) {
    if (name in config) {
      throw new Error(`${name} was removed from env.<env>.json: ${replacement}`);
    }
  }
}

/**
 * Throws if the deployment asks for both its own Gateway and the example one, or if
 * two MCP servers share a name, which use cases' `allowedTools` couldn't tell apart.
 */
export function checkGatewaySettings(
  config: Pick<AcceleratorConfig, "agentcoreGatewayId" | "exampleGateway" | "mcpServers">,
): void {
  if (config.exampleGateway && config.agentcoreGatewayId) {
    throw new Error("Set either agentcoreGatewayId (your own Gateway) or exampleGateway: true, not both");
  }
  const names = (config.mcpServers ?? []).map((s) => s.name);
  const repeated = names.find((name, i) => names.indexOf(name) !== i);
  if (names.some((name) => !name || !name.trim())) {
    throw new Error("Every mcpServers entry needs a name: use cases give agents its tools as \"mcp:<name>\"");
  }
  if (repeated) {
    throw new Error(`Two mcpServers entries are named "${repeated}"; use cases name a server in allowedTools ` +
      "(\"mcp:<name>\"), so each needs its own name");
  }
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
      || allowed.some((m) => typeof m !== "string" || m.trim() === "")) {
    throw new Error("allowedModelIds must be a non-empty list of model IDs, or left out to allow any model");
  }
  const own: [string, string][] = [
    ["bedrockModelId", config.bedrockModelId],
    ["fallbackModelId", fallbackModelId(config)],
    ["judgeModelId", config.judgeModelId],
    ["judgeFallbackModelId", judgeFallbackModelId(config)],
  ];
  const missing = own.filter(([, id]) => !allowed.includes(id));
  if (missing.length) {
    throw new Error(
      `allowedModelIds must include the deployment's own models; missing ` +
      missing.map(([name, id]) => `${id} (${name})`).join(", "));
  }
}

/** The model each answer falls back to: `fallbackModelId`, or `judgeModelId` when it isn't set. */
export function fallbackModelId(config: Pick<AcceleratorConfig, "fallbackModelId" | "judgeModelId">): string {
  return config.fallbackModelId ?? config.judgeModelId;
}

/** The model the judge falls back to: `judgeFallbackModelId`, or `bedrockModelId` when it isn't set. */
export function judgeFallbackModelId(
  config: Pick<AcceleratorConfig, "judgeFallbackModelId" | "bedrockModelId">,
): string {
  return config.judgeFallbackModelId ?? config.bedrockModelId;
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
 * The deployment's `serviceNetwork`, or the default `vpc`; throws for a
 * combination that needs a VPC it won't have, or a `vpc` deployment whose
 * VPC settings are missing or don't match.
 */
export function serviceNetwork(
  config: Pick<AcceleratorConfig, "serviceNetwork" | "networkMode" | "vectorStoreBackend" | "agentcoreInVpc"
    | "vpcId" | "vpcCidrBlock" | "privateSubnetIds" | "availabilityZones" | "privateSubnetRouteTableIds">,
): "vpc" | "public" {
  const network = config.serviceNetwork ?? "vpc";
  if (network !== "vpc" && network !== "public") {
    throw new Error(`serviceNetwork must be "vpc" or "public". Got "${network}"`);
  }
  if (network === "vpc") checkVpcSettings(config);
  if (network === "public" && config.networkMode !== "regional-waf") {
    throw new Error(
      `serviceNetwork "public" needs networkMode "regional-waf": a ${config.networkMode} ` +
      `API is reachable only inside a VPC`);
  }
  if (network === "public" && config.vectorStoreBackend === "opensearch") {
    throw new Error(
      'serviceNetwork "public" can\'t use vectorStoreBackend "opensearch": the collection ' +
      "is reachable only through its VPC endpoint");
  }
  if (network === "public" && config.agentcoreInVpc === true) {
    throw new Error('agentcoreInVpc can\'t be true with serviceNetwork "public": there\'s no VPC to run it in');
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
