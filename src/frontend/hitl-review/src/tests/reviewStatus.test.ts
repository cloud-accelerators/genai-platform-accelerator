import { describe, it, expect, vi } from 'vitest';
import type { Review } from '../types';

vi.mock('../auth', () => ({ getUserId: vi.fn(() => 'user-me') }));

import { isOwnReview, windowPassed } from '../reviewStatus';

const REVIEW: Review = {
  reviewId: 'rev-1',
  useCaseId: 'hr-assistant',
  query: 'q',
  draftAnswer: 'a',
  judgeScore: 2,
  judgeReasoning: '',
  sources: [],
  createdAt: '2026-11-20T10:00:00.000Z',
  status: 'PENDING',
  userId: 'user-me',
};
const HOUR = 3_600_000;
const CREATED = Date.parse(REVIEW.createdAt);

describe('isOwnReview', () => {
  it('is true for the signed-in user’s question', () => {
    expect(isOwnReview(REVIEW)).toBe(true);
  });

  it('is false for someone else’s question', () => {
    expect(isOwnReview({ ...REVIEW, userId: 'user-other' })).toBe(false);
  });

  it('is false when the asker or the signed-in user is unknown', () => {
    expect(isOwnReview({ ...REVIEW, userId: undefined })).toBe(false);
    expect(isOwnReview(REVIEW, null)).toBe(false);
  });
});

describe('windowPassed', () => {
  it('is false within the window and true after it', () => {
    expect(windowPassed(REVIEW, CREATED + 23 * HOUR, 24)).toBe(false);
    expect(windowPassed(REVIEW, CREATED + 25 * HOUR, 24)).toBe(true);
  });

  it('uses the deployment’s window', () => {
    expect(windowPassed(REVIEW, CREATED + 25 * HOUR, 48)).toBe(false);
  });

  it('is false when the creation time is missing or unreadable', () => {
    expect(windowPassed({ ...REVIEW, createdAt: '' }, CREATED + 99 * HOUR, 24)).toBe(false);
  });
});
