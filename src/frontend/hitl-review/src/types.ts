/** A low-confidence answer escalated for human review. */
export interface Review {
  reviewId: string;
  useCaseId: string;
  query: string;
  draftAnswer: string;
  judgeScore: number | null;
  judgeReasoning: string;
  sources: string[];
  createdAt: string;
  status: 'PENDING' | 'APPROVED' | 'REJECTED';
  requestId?: string;
  userId?: string;
}

/** Response from submitting a review decision. */
export interface SubmitReviewResult {
  reviewId: string;
  status: string;
}

/** One step of a pipeline use case. */
export interface PipelineStep {
  stepId: string;
  useCaseId: string;
  description: string;
}

/** An AWS resource a setting can name, such as a guardrail or model, with the name to show. */
export interface Choice {
  id: string;
  name: string;
  description?: string;
  /** Models only: an inference profile or a foundation model. */
  kind?: 'profile' | 'model';
}

/**
 * What the settings that name an AWS resource can be set to, from the registry.
 * A list is missing when the registry couldn't read it.
 */
export interface Choices {
  guardrails?: Choice[];
  models?: Choice[];
  prompts?: Choice[];
  agentFunctions?: Choice[];
  /** allowedTools entries: the Gateway's targets (gateway:<name>) and MCP servers (mcp:<name>) */
  toolSources?: Choice[];
}

/** The runtimes a use case can run on. */
export const RUNTIMES = ['simple-rag', 'strands', 'pipeline'] as const;

/**
 * A use case from the registry. Callers who aren't administrators get only
 * useCaseId, displayName, description, category, tags, runtime and active.
 */
export interface UseCase {
  useCaseId: string;
  runtime: (typeof RUNTIMES)[number];
  displayName?: string;
  description?: string;
  category?: string;
  tags?: string[];
  systemPrompt?: string;
  knowledgeIndexName?: string;
  /** strands: the agent Lambda to run; left out, the shared container */
  strandsAgentFunctionName?: string;
  /** pipeline: the steps, in order */
  pipeline?: PipelineStep[];
  /** Up to 4 example questions chat apps offer */
  suggestedQuestions?: string[];
  /** false: people don't ask it directly, such as a pipeline-only step */
  userFacing?: boolean;
  /**
   * Administrators only: the groups whose members may ask it, or ["*"] for every
   * signed-in user. Left out only by use cases registered before it existed, which are open.
   */
  allowedGroups?: string[];
  /**
   * Administrators only, for an agent in the shared Strands container: the tools it may use,
   * as gateway:<target> and mcp:<server> entries, ["*"] for every tool or [] for none. Left out
   * only by agents registered before it existed, which have every tool.
   */
  allowedTools?: string[];
  active?: boolean;
  createdAt?: string;
  createdBy?: string;
  createdByName?: string;
  updatedAt?: string;
  updatedBy?: string;
  updatedByName?: string;
  /** Every other setting, such as pipeline, modelId or enableLlmJudge */
  [setting: string]: unknown;
}
