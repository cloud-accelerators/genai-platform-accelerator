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
