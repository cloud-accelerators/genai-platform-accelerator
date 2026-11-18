import config from './config';
import { getToken } from './auth';
import type {
  Choices, Deletion, DocumentPage, Review, ReviewedAnswerPage, SubmitReviewResult, UploadTicket, UseCase,
} from './types';

interface FetchOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
}

async function request<T>(path: string, options: FetchOptions = {}): Promise<T> {
  const { body, ...init } = options;
  const resp = await fetch(`${config.apiBase}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${getToken() ?? ''}`,
      'Content-Type': 'application/json',
      ...(init.headers as Record<string, string> | undefined),
    },
    ...(body !== undefined && { body: JSON.stringify(body) }),
  });

  if (resp.status === 401) {
    localStorage.removeItem('accelerator_id_token');
    window.location.reload();
    throw new Error('Session expired');
  }
  if (!resp.ok) {
    const text = await resp.text().catch(() => resp.statusText);
    let message = text;
    try {
      message = (JSON.parse(text) as { error?: string }).error ?? text;
    } catch {
      // not JSON — use the text as it is
    }
    if (resp.status === 403 && message === 'Forbidden') {
      // The API's generic refusal: the user isn't in a group that allows this
      throw new Error(
        "You don't have permission to do this. Ask an administrator to add you to the right group, then sign in again.",
      );
    }
    // Other 403s explain themselves, such as a review of the user's own question
    throw new Error(resp.status === 403 ? message : `${resp.status}: ${message}`);
  }
  return resp.json() as Promise<T>;
}

/** List reviews waiting in the HITL queue. */
export async function listReviews(): Promise<Review[]> {
  const data = await request<Review[] | { items: Review[] }>('/hitl');
  return Array.isArray(data) ? data : data.items;
}

/** Fetch one review by ID. */
export function getReview(reviewId: string): Promise<Review> {
  return request<Review>(`/hitl/${encodeURIComponent(reviewId)}`);
}

/** Approve or reject a review, with an optional corrected answer and reviewer notes. */
export function submitReview(
  reviewId: string,
  action: 'approve' | 'reject',
  correctedAnswer?: string,
  reviewerNotes?: string,
): Promise<SubmitReviewResult> {
  return request<SubmitReviewResult>(`/hitl/${encodeURIComponent(reviewId)}`, {
    method: 'PUT',
    body: {
      action,
      ...(correctedAnswer ? { correctedAnswer } : {}),
      ...(reviewerNotes ? { reviewerNotes } : {}),
    },
  });
}

/** List registered use cases; administrators get every setting. */
export async function listUseCases(): Promise<UseCase[]> {
  return (await listUseCasesAndDefaults()).useCases;
}

/**
 * List registered use cases, with the deployment's defaults (what a use case gets
 * for a setting it leaves out) and the choices for settings that name an AWS
 * resource. Only administrators get the defaults and choices.
 */
export function listUseCasesAndDefaults(includeDeregistered = false): Promise<{
  useCases: UseCase[]; defaults?: Record<string, unknown>; choices?: Choices;
}> {
  return request(includeDeregistered ? '/registry?includeDeregistered=true' : '/registry');
}

/** Fetch one use case with every setting (administrators). */
export function getUseCase(useCaseId: string): Promise<UseCase> {
  return request<UseCase>(`/registry/${encodeURIComponent(useCaseId)}`);
}

/** Register a use case (administrators). */
export function createUseCase(useCase: UseCase): Promise<UseCase> {
  return request<UseCase>('/registry', { method: 'POST', body: useCase });
}

/** Change a use case's settings (administrators). */
export function updateUseCase(useCaseId: string, changes: Partial<UseCase>): Promise<unknown> {
  return request(`/registry/${encodeURIComponent(useCaseId)}`, { method: 'PUT', body: changes });
}

/**
 * Every use case, deregistered ones included, and the use cases deleted for good
 * (administrators).
 */
export function listAllUseCases(): Promise<{ useCases: UseCase[]; deletions?: Deletion[] }> {
  return request('/registry?includeDeregistered=true');
}

const deletionPath = (useCaseId: string) => `/registry/${encodeURIComponent(useCaseId)}/deletion`;

/** Start deleting a deregistered use case and its data for good (administrators). */
export function startDeletion(useCaseId: string): Promise<Deletion> {
  return request<Deletion>(deletionPath(useCaseId), { method: 'POST' });
}

/** A use case's deletions, newest first, with their progress (administrators). */
export async function listDeletions(useCaseId: string): Promise<Deletion[]> {
  return (await request<{ deletions: Deletion[] }>(deletionPath(useCaseId))).deletions;
}

/**
 * Switch a deregistered use case back on, with the settings, documents and
 * conversations it had (administrators).
 */
export function reregisterUseCase(useCaseId: string): Promise<unknown> {
  return updateUseCase(useCaseId, { active: true });
}

/** Deregister a use case (administrators); reregisterUseCase restores it. */
export function deregisterUseCase(useCaseId: string): Promise<unknown> {
  return request(`/registry/${encodeURIComponent(useCaseId)}`, { method: 'DELETE' });
}

const documentsPath = (useCaseId: string) => `/registry/${encodeURIComponent(useCaseId)}/documents`;
const correctionsPath = (useCaseId: string) => `/registry/${encodeURIComponent(useCaseId)}/corrections`;
const page = (nextToken?: string | null) => (nextToken ? `?nextToken=${encodeURIComponent(nextToken)}` : '');

/** One page of a use case's documents, with their ingestion status (administrators). */
export function listDocuments(useCaseId: string, nextToken?: string | null): Promise<DocumentPage> {
  return request<DocumentPage>(`${documentsPath(useCaseId)}${page(nextToken)}`);
}

/** Upload a file into a use case's folder: get a signed URL, then send the file straight to S3. */
export async function uploadDocument(useCaseId: string, file: File): Promise<UploadTicket> {
  const ticket = await request<UploadTicket>(documentsPath(useCaseId), {
    method: 'POST',
    body: { fileName: file.name, size: file.size, contentType: file.type || 'application/octet-stream' },
  });
  // No Authorization header: the signed URL is the permission, and S3 refuses both
  const resp = await fetch(ticket.uploadUrl, { method: ticket.method, headers: ticket.headers, body: file });
  if (!resp.ok) throw new Error(`The upload of ${file.name} failed (${resp.status}). Try again.`);
  return ticket;
}

/** Delete a document from a use case's folder; ingestion then removes it from the index (administrators). */
export function deleteDocument(useCaseId: string, name: string): Promise<unknown> {
  return request(`${documentsPath(useCaseId)}?name=${encodeURIComponent(name)}`, { method: 'DELETE' });
}

/** One page of a use case's reviewed answers, newest first (administrators). */
export function listReviewedAnswers(useCaseId: string, nextToken?: string | null): Promise<ReviewedAnswerPage> {
  return request<ReviewedAnswerPage>(`${correctionsPath(useCaseId)}${page(nextToken)}`);
}

/** Stop a reviewed answer being retrieved for a use case's questions (administrators). */
export function deleteReviewedAnswer(useCaseId: string, reviewId: string): Promise<unknown> {
  return request(`${correctionsPath(useCaseId)}/${encodeURIComponent(reviewId)}`, { method: 'DELETE' });
}
