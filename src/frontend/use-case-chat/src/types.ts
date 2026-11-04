/** A use case from the registry. */
export interface UseCase {
  useCaseId: string;
  displayName?: string;
  description?: string;
  runtime: 'simple-rag' | 'bedrock-agent' | 'strands' | 'pipeline';
  active: boolean;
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

/** Answer details shown under an assistant message. */
export interface MessageMeta {
  judgeScore?: number | null;
  cached?: boolean;
  escalated?: boolean;
  sources?: string[];
  requestId?: string;
}

/** One chat message. */
export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  meta?: MessageMeta;
}
