import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import ReviewDetail from '../components/ReviewDetail';
import type { Review } from '../types';

vi.mock('../auth', () => ({ getUserId: vi.fn(() => 'user-me') }));

vi.mock('../api', () => ({
  submitReview: vi.fn(),
}));

import { submitReview } from '../api';

const REVIEW: Review = {
  reviewId: 'rev-002',
  useCaseId: 'cfo-assistant',
  query: 'What is the Q3 gross margin?',
  draftAnswer: 'Gross margin for Q3 was approximately 65%.',
  judgeScore: 2,
  judgeReasoning: 'Missing specific figures from the source document.',
  sources: ['q3-financials.pdf'],
  createdAt: '2026-01-15T09:00:00.000Z',
  status: 'PENDING',
};

describe('ReviewDetail', () => {
  const onBack = vi.fn();
  const onSubmitted = vi.fn();
  const showToast = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders query and draft answer', () => {
    render(
      <ReviewDetail
        review={REVIEW}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    expect(screen.getByText(/Q3 gross margin/i)).toBeInTheDocument();
    expect(screen.getByText(/approximately 65%/i)).toBeInTheDocument();
  });

  it('renders judge score badge', () => {
    render(
      <ReviewDetail
        review={REVIEW}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    expect(screen.getByText(/Judge: 2\/5/i)).toBeInTheDocument();
  });

  it('calls onBack when ← Back to list is clicked', () => {
    render(
      <ReviewDetail
        review={REVIEW}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    fireEvent.click(screen.getByText(/← Back to list/i));
    expect(onBack).toHaveBeenCalled();
  });

  it('submits approve and calls onSubmitted', async () => {
    vi.mocked(submitReview).mockResolvedValue({ reviewId: 'rev-002', status: 'APPROVED' });
    render(
      <ReviewDetail
        review={REVIEW}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    fireEvent.click(screen.getByText('Approve'));
    await waitFor(() => {
      expect(submitReview).toHaveBeenCalledWith('rev-002', 'approve', '', '', undefined);
      expect(onSubmitted).toHaveBeenCalled();
      expect(showToast).toHaveBeenCalledWith('Review approved.', 'success');
    });
  });

  it('submits reject with corrected answer', async () => {
    vi.mocked(submitReview).mockResolvedValue({ reviewId: 'rev-002', status: 'REJECTED' });
    render(
      <ReviewDetail
        review={REVIEW}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    const [correctedTextarea] = screen.getAllByRole('textbox');
    fireEvent.change(correctedTextarea, { target: { value: 'Q3 gross margin was 65.1%.' } });
    fireEvent.click(screen.getByText('Reject'));
    await waitFor(() => {
      expect(submitReview).toHaveBeenCalledWith(
        'rev-002',
        'reject',
        'Q3 gross margin was 65.1%.',
        '',
        undefined,
      );
    });
  });

  function renderReview() {
    render(<ReviewDetail review={REVIEW} onBack={onBack} onSubmitted={onSubmitted} showToast={showToast} />);
  }

  it('adds nothing to the knowledge base unless the reviewer chooses to', () => {
    renderReview();
    expect(screen.getByLabelText('Add to the knowledge base')).not.toBeChecked();
    expect(screen.queryByLabelText(/General Question/)).toBeNull();
    expect(screen.getByText(/Saved as a source for this use case until removed/)).toBeInTheDocument();
  });

  it('needs a general question to add an answer, and never fills in the user’s', async () => {
    vi.mocked(submitReview).mockResolvedValue({ reviewId: 'rev-002', status: 'APPROVED' });
    renderReview();
    fireEvent.click(screen.getByLabelText('Add to the knowledge base'));
    const question = screen.getByLabelText(/General Question/);
    expect(question).toHaveValue('');
    expect(screen.getByRole('note')).toHaveTextContent(/Check the approved answer for names/);
    expect(screen.getByText('Approve')).toBeDisabled();
    expect(screen.getByText('Reject')).toBeEnabled();
    fireEvent.change(question, { target: { value: '   ' } });
    expect(screen.getByText('Approve')).toBeDisabled();
    fireEvent.change(question, { target: { value: ' How is gross margin worked out? ' } });
    fireEvent.click(screen.getByText('Approve'));
    await waitFor(() => {
      expect(submitReview).toHaveBeenCalledWith('rev-002', 'approve', '', '', 'How is gross margin worked out?');
    });
  });

  it.each(['Approve', 'Reject'])('sends no question on %s once it isn’t wanted', async (action) => {
    vi.mocked(submitReview).mockResolvedValue({ reviewId: 'rev-002', status: 'APPROVED' });
    renderReview();
    const add = screen.getByLabelText('Add to the knowledge base');
    fireEvent.click(add);
    fireEvent.change(screen.getByLabelText(/General Question/), { target: { value: 'A question' } });
    // Unticked again before approving; still ticked when rejecting
    if (action === 'Approve') fireEvent.click(add);
    fireEvent.click(screen.getByText(action));
    await waitFor(() => {
      expect(submitReview).toHaveBeenCalledWith('rev-002', action.toLowerCase(), '', '', undefined);
    });
  });

  it('keeps what was typed when the question is refused, so it can be corrected', async () => {
    vi.mocked(submitReview).mockRejectedValue(new Error('may contain personal details (NAME)'));
    renderReview();
    fireEvent.click(screen.getByLabelText('Add to the knowledge base'));
    const question = screen.getByLabelText(/General Question/);
    fireEvent.change(question, { target: { value: 'Can Anna take leave?' } });
    fireEvent.click(screen.getByText('Approve'));
    await waitFor(() => {
      expect(showToast).toHaveBeenCalledWith(expect.stringContaining('personal details (NAME)'), 'error');
    });
    expect(question).toHaveValue('Can Anna take leave?');
    expect(onSubmitted).not.toHaveBeenCalled();
  });

  it('disables buttons while submitting', async () => {
    vi.mocked(submitReview).mockReturnValue(new Promise(() => {}));
    render(
      <ReviewDetail
        review={REVIEW}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    fireEvent.click(screen.getByText('Approve'));
    await waitFor(() => {
      expect(screen.getByText('Approve')).toBeDisabled();
      expect(screen.getByText('Reject')).toBeDisabled();
    });
  });

  it('shows error toast when submitReview fails', async () => {
    vi.mocked(submitReview).mockRejectedValue(new Error('Conflict'));
    render(
      <ReviewDetail
        review={REVIEW}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    fireEvent.click(screen.getByText('Approve'));
    await waitFor(() => {
      expect(showToast).toHaveBeenCalledWith(
        expect.stringContaining('Conflict'),
        'error',
      );
    });
  });

  it('offers no decision on the user’s own question', () => {
    render(
      <ReviewDetail
        review={{ ...REVIEW, userId: 'user-me' }}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    expect(screen.getByText(/another reviewer must decide it/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument();
  });

  it('says when the review window has passed, and still offers the decision', () => {
    render(
      <ReviewDetail
        review={{ ...REVIEW, userId: 'user-other' }}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    expect(screen.getByText(/won.t be told the decision/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
  });

  it('says nothing about the window for a recent review', () => {
    render(
      <ReviewDetail
        review={{ ...REVIEW, createdAt: new Date().toISOString() }}
        onBack={onBack}
        onSubmitted={onSubmitted}
        showToast={showToast}
      />,
    );
    expect(screen.queryByText(/won.t be told the decision/i)).not.toBeInTheDocument();
  });
});
