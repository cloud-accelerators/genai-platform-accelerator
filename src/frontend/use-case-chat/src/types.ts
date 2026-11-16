/** A use case from the registry. */
export interface UseCase {
  useCaseId: string;
  displayName?: string;
  description?: string;
  runtime: 'simple-rag' | 'strands' | 'pipeline';
  active: boolean;
  /** Up to 4 example questions to offer when a conversation starts. */
  suggestedQuestions?: string[];
  /** false: people don't ask it directly, such as a pipeline-only step, so it isn't offered. */
  userFacing?: boolean;
}

/** Response from POST /query. */
export interface QueryResult {
  requestId: string;
  useCaseId: string;
  sessionId: string;
  runtime: string;
  answer: string;
  sources: string[];
  judgeScore: number | null;
  cached: boolean;
  escalated: boolean;
}

/** Response from GET /query/{requestId}: 202 with RUNNING until an async answer is ready. */
export interface QueryStatus {
  requestId: string;
  status: 'RUNNING' | 'COMPLETED' | 'ESCALATED' | 'FAILED';
  answer?: string;
  sources?: string[];
  judgeScore?: number | null;
  error?: string;
}

/** Where an answer sent for human review stands: waiting, or the reviewer's decision. */
export type ReviewStatus = 'PENDING' | 'APPROVED' | 'REJECTED';

/** Answer details shown under an assistant message. */
export interface MessageMeta {
  judgeScore?: number | null;
  cached?: boolean;
  escalated?: boolean;
  sources?: string[];
  requestId?: string;
  /** Set when the answer was sent for human review. */
  review?: ReviewStatus;
  /** What the reviewer noted with their decision. */
  reviewerNotes?: string;
}

/** One chat message. */
export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  meta?: MessageMeta;
}

/** One of the caller's conversations, from GET /sessions. */
export interface SessionSummary {
  sessionId: string;
  useCaseId: string;
  /** The start of the conversation's first question. */
  title: string;
  createdAt: string;
  /** When it was last asked a question. */
  updatedAt: string;
}

/** One turn of a conversation. */
export interface Turn {
  role: 'user' | 'assistant';
  content: string;
  createdAt: string;
  /** An answer's request. */
  requestId?: string;
  /** Set when the answer was sent for human review; an approved answer is the content. */
  review?: ReviewStatus;
  reviewerNotes?: string;
  reviewedAt?: string;
}

/** A conversation with its turns, from GET /sessions/{sessionId}. */
export interface Session extends SessionSummary {
  turns: Turn[];
}
