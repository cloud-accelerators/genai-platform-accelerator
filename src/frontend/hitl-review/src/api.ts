import config from './config';
import { getToken } from './auth';
import type { Review, SubmitReviewResult } from './types';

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
    throw new Error(`${resp.status}: ${message}`);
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
