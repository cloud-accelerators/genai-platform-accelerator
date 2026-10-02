import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import App from '../App';
import type { Review } from '../types';

vi.mock('../auth', () => ({
  startLogin: vi.fn(),
  handleCallback: vi.fn(),
  getToken: vi.fn(() => 'token'),
  getEmail: vi.fn(),
  signOut: vi.fn(),
}));

vi.mock('../api', () => ({
  getReview: vi.fn(),
  listReviews: vi.fn(() => Promise.resolve([])),
  submitReview: vi.fn(),
}));

import * as Auth from '../auth';
import { getReview } from '../api';

const REVIEW: Review = {
  reviewId: 'rev-042',
  useCaseId: 'hr-assistant',
  query: 'How many days of annual leave do I get?',
  draftAnswer: 'You get 25 days.',
  judgeScore: 2,
  judgeReasoning: 'No citation.',
  sources: [],
  createdAt: '2026-01-15T09:00:00.000Z',
  status: 'PENDING',
};

function visit(search: string) {
  window.history.replaceState(null, '', `/${search}`);
}

describe('App deep link (?reviewId=)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
  });

  it('opens the linked review directly when signed in', async () => {
    vi.mocked(Auth.getEmail).mockReturnValue('reviewer@example.com');
    vi.mocked(getReview).mockResolvedValue(REVIEW);
    visit('?reviewId=rev-042');

    render(<App />);

    await waitFor(() => expect(screen.getByText(REVIEW.query)).toBeInTheDocument());
    expect(getReview).toHaveBeenCalledWith('rev-042');
    expect(window.location.search).toBe('');
  });

  it('keeps the review id across the login redirect', async () => {
    vi.mocked(Auth.getEmail).mockReturnValue(null);
    visit('?reviewId=rev-042');
    const { unmount } = render(<App />);
    await waitFor(() => expect(screen.getByText('Sign in with SSO')).toBeInTheDocument());
    expect(getReview).not.toHaveBeenCalled();
    unmount();

    // Back from Cognito: ?code=… only, reviewId is gone from the URL.
    vi.mocked(Auth.getEmail).mockReturnValue('reviewer@example.com');
    vi.mocked(getReview).mockResolvedValue(REVIEW);
    visit('?code=abc');
    render(<App />);

    await waitFor(() => expect(getReview).toHaveBeenCalledWith('rev-042'));
    expect(sessionStorage.getItem('hitl.pendingReviewId')).toBeNull();
  });

  it('falls back to the list with an error toast when the review cannot be loaded', async () => {
    vi.mocked(Auth.getEmail).mockReturnValue('reviewer@example.com');
    vi.mocked(getReview).mockRejectedValue(new Error('Not found'));
    visit('?reviewId=missing');

    render(<App />);

    await waitFor(() => expect(screen.getByText(/Could not open review missing/)).toBeInTheDocument());
  });
});
