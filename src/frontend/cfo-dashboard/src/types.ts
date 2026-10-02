/** A use case from the registry. */
export interface UseCase {
  useCaseId: string;
  name: string;
  description?: string;
  runtime: 'simple-rag' | 'bedrock-agent' | 'strands';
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
