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
  /** Models only: an inference profile, a foundation model, or one of the deployment's prompt routers. */
  kind?: 'profile' | 'model' | 'router';
}

/** One tool a tool source offers. */
export interface Tool {
  name: string;
  description: string;
}

/** A Gateway target or MCP server an agent can be given, and what it offers. */
export interface ToolSource extends Omit<Choice, 'kind'> {
  /** What it is, such as "MCP server" or "Lambda function" for a Gateway target. */
  kind?: string;
  /** A Gateway target's status, such as READY or FAILED. */
  status?: string;
  /** Its tools, when the registry could read them: a Gateway target's, never a directly connected MCP server's. */
  tools?: Tool[];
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
  toolSources?: ToolSource[];
  /**
   * The deployment's prompt routers a simple-rag use case can choose as its model now, as
   * prompt-router:<name>; missing when the deployment has none. Never a fallback model.
   */
  promptRouters?: Choice[];
  /** The rerank models a use case may choose; missing when the deployment reranks nothing. */
  rerankModels?: Choice[];
  /**
   * The lists that hold every value the registry accepts, such as models when the
   * deployment sets allowedModelIds: no other ID can be typed for them.
   */
  closed?: string[];
}

/** The runtimes a use case can run on. */
export const RUNTIMES = ['simple-rag', 'strands', 'pipeline', 'managed-agent'] as const;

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
  /** Set while the use case is being deleted for good, or after a deletion failed: that deletion's ID */
  deletionId?: string;
  /**
   * In the administrators' list only, for a use case on a prompt router it can't use (removed from
   * the configuration, switched off, or on a runtime that doesn't route): why. It still answers, with
   * its fallback model or the deployment's model.
   */
  promptRouterProblem?: string;
  /**
   * Administrators only: the other use cases searching the same knowledge index, which answer
   * from this use case's documents too (and it from theirs). Left out when there are none.
   */
  indexSharedWith?: string[];
  /**
   * Administrators only: the settings above their maximum, each with that maximum. They still
   * work, but can't be given a new value above it. Left out when there are none.
   */
  overMaximum?: Record<string, number>;
  /** Every other setting, such as pipeline, modelId or enableLlmJudge */
  [setting: string]: unknown;
}

/** Where a document is in ingestion. QUEUED: uploaded, and ingestion hasn't started on it yet. */
export type DocumentStatus =
  | 'QUEUED' | 'PROCESSING' | 'COMPLETE' | 'FAILED' | 'SYNCING' | 'WAITING_FOR_SYNC' | 'DELETING';

/** A document in a use case's folder, with its ingestion status. */
export interface UseCaseDocument {
  /** File name in the use case's folder, such as leave-policy.pdf. */
  name: string;
  size: number;
  uploadedAt: string;
  /** Who uploaded it through the console or API, or null for a file copied into the bucket directly. */
  uploadedBy?: string | null;
  status: DocumentStatus;
  chunksIndexed: number | null;
  completedAt?: string | null;
  errorMessage?: string | null;
}

/** One page of a use case's documents, and what an upload can be. */
export interface DocumentPage {
  documents: UseCaseDocument[];
  nextToken: string | null;
  /** File extensions the use case's vector store reads, without the dot. */
  fileTypes: string[];
  maxUploadBytes: number;
}

/** One question of a golden dataset, with the correct answer. */
export interface GoldenQuestion {
  question: string;
  ground_truth?: string;
  contexts?: string[];
}

/** A use case's last nightly evaluation, or a run started by hand. */
export interface Evaluation {
  status: 'completed' | 'failed';
  evaluatedAt?: string;
  error?: string;
  datasetSize?: number;
  model?: string;
  judgeModel?: string;
  /** Each metric's score, 0–1; a metric no question could be scored on is missing */
  ragasScores?: Record<string, number>;
  /** The thresholds below which a score alarms, when it was scored */
  thresholds?: Record<string, number>;
  questionsFailed?: number;
  unscored?: string[];
}

/** A use case's golden dataset and its last evaluation (administrators). */
export interface GoldenDatasetView {
  useCaseId: string;
  /** Whether the evaluation can score this use case's runtime */
  evaluable: boolean;
  notEvaluableReason: string | null;
  dataset: { questions: GoldenQuestion[]; count: number; uploadedAt: string; uploadedBy: string | null } | null;
  lastEvaluation: Evaluation | null;
  maxQuestions: number;
  maxUploadBytes: number;
}

/** Where and how to upload one file, from the documents API. */
export interface UploadTicket {
  name: string;
  uploadUrl: string;
  method: 'PUT';
  headers: Record<string, string>;
  expiresIn: number;
  /** A document of that name is already there, and the upload replaces it. */
  replaces: boolean;
}

/** An answer a reviewer approved, which the use case's index returns to later questions. */
export interface ReviewedAnswer {
  reviewId: string;
  question: string;
  answer: string;
  reviewedAt?: string | null;
  reviewedBy?: string | null;
}

/** One page of a use case's reviewed answers. */
export interface ReviewedAnswerPage {
  corrections: ReviewedAnswer[];
  nextToken: string | null;
}

/** The steps of deleting a use case for good, in order. */
export const DELETION_STEPS = ['index', 'documents', 'correctionFiles', 'evaluation', 'cache', 'conversations',
  'ingestion', 'registry'] as const;

/** A use case deleted for good, or being deleted: who did it, when, and how far it's got. */
export interface Deletion {
  deletionId: string;
  deletedUseCaseId: string;
  startedAt: string;
  completedAt?: string;
  requestedBy?: string;
  requestedByName?: string;
  status: 'RUNNING' | 'COMPLETE' | 'FAILED';
  /** The steps finished so far */
  done?: string[];
  /** How many of each kind of data went, by step */
  counts?: Record<string, number>;
  error?: string;
  /** The index is used by another use case too, so only this one's chunks were removed */
  indexShared?: boolean;
}
