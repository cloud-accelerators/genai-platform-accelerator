import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import ReviewList from '../components/ReviewList';
import type { Review } from '../types';

vi.mock('../api', () => ({
  listReviews: vi.fn(),
  getReview: vi.fn(),
}));

import { listReviews, getReview } from '../api';

const PENDING_REVIEW: Review = {
  reviewId: 'rev-001',
  useCaseId: 'hr-assistant',
  query: 'What is the parental leave policy?',
  draftAnswer: 'Employees are entitled to 52 weeks.',
  judgeScore: 2,
  judgeReasoning: 'Answer lacks specifics.',
  sources: ['hr-policy-v2.pdf'],
  createdAt: '2026-01-15T10:00:00.000Z',
  status: 'PENDING',
};

describe('ReviewList', () => {
  const onOpenReview = vi.fn();
  const showToast = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows loading state initially', () => {
    vi.mocked(listReviews).mockReturnValue(new Promise(() => {}));
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    expect(screen.getByText(/loading reviews/i)).toBeInTheDocument();
  });

  it('shows empty state when no reviews are returned', async () => {
    vi.mocked(listReviews).mockResolvedValue([]);
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    await waitFor(() => {
      expect(screen.getByText(/all caught up/i)).toBeInTheDocument();
    });
  });

  it('renders a review row with query and score', async () => {
    vi.mocked(listReviews).mockResolvedValue([PENDING_REVIEW]);
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    await waitFor(() => {
      expect(screen.getByText(/parental leave policy/i)).toBeInTheDocument();
      expect(screen.getByText(/hr-assistant/i)).toBeInTheDocument();
      expect(screen.getByText(/2\/5/i)).toBeInTheDocument();
    });
  });

  it('shows error toast when listReviews fails', async () => {
    vi.mocked(listReviews).mockRejectedValue(new Error('Network error'));
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    await waitFor(() => {
      expect(showToast).toHaveBeenCalledWith(
        expect.stringContaining('Network error'),
        'error',
      );
    });
  });

  it('calls onOpenReview with full review when Review → is clicked', async () => {
    vi.mocked(listReviews).mockResolvedValue([PENDING_REVIEW]);
    vi.mocked(getReview).mockResolvedValue(PENDING_REVIEW);
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    await waitFor(() => screen.getByText(/Review →/));
    fireEvent.click(screen.getByText(/Review →/));
    await waitFor(() => {
      expect(onOpenReview).toHaveBeenCalledWith(PENDING_REVIEW);
    });
  });

  it('skips getReview fetch when draftAnswer is already present', async () => {
    vi.mocked(listReviews).mockResolvedValue([PENDING_REVIEW]);
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    await waitFor(() => screen.getByText(/Review →/));
    fireEvent.click(screen.getByText(/Review →/));
    await waitFor(() => expect(onOpenReview).toHaveBeenCalled());
    expect(getReview).not.toHaveBeenCalled();
  });

  it('shows pending count in header when reviews are loaded', async () => {
    vi.mocked(listReviews).mockResolvedValue([PENDING_REVIEW]);
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    await waitFor(() => {
      expect(screen.getByText('1')).toBeInTheDocument();
    });
  });

  it('says when only the newest 50 reviews are shown', async () => {
    const many = Array.from({ length: 50 }, (_, i) => ({ ...PENDING_REVIEW, reviewId: `rev-${i}` }));
    vi.mocked(listReviews).mockResolvedValue(many);
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    expect(await screen.findByText(/showing the newest 50/i)).toBeInTheDocument();
  });

  it('says nothing about a limit for a shorter queue', async () => {
    vi.mocked(listReviews).mockResolvedValue([PENDING_REVIEW]);
    render(<ReviewList onOpenReview={onOpenReview} showToast={showToast} />);
    await screen.findByText(/parental leave policy/i);
    expect(screen.queryByText(/showing the newest/i)).not.toBeInTheDocument();
  });
});
