import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ChatScreen, { REVIEW_POLL_MS } from '../components/ChatScreen';

vi.mock('../api', () => ({
  listUseCases: vi.fn(),
  sendQuery: vi.fn(),
  listSessions: vi.fn(),
  getSession: vi.fn(),
  deleteSession: vi.fn(),
}));

vi.mock('../config', () => ({
  default: {
    apiBase: 'https://api.example.com',
    cognitoDomain: 'https://auth.example.com',
    cognitoClientId: 'test-client',
    redirectUri: 'http://localhost:3000',
    defaultUseCaseId: 'hr-assistant',
  },
}));

import { listUseCases, sendQuery, listSessions, getSession, deleteSession } from '../api';
import type { UseCase, SessionSummary } from '../types';

const HR: UseCase = {
  useCaseId: 'hr-assistant', displayName: 'HR Policy Assistant', runtime: 'simple-rag', active: true,
  description: 'Answers questions about HR policies',
  suggestedQuestions: ['How many days of annual leave do I get?'],
};
const GENERAL: UseCase = {
  useCaseId: 'general-assistant', displayName: 'General Assistant', runtime: 'strands', active: true,
};

describe('ChatScreen', () => {
  const email = 'reviewer@example.com';
  const showToast = vi.fn();
  const onSignOut = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCases).mockResolvedValue([]);
    vi.mocked(listSessions).mockResolvedValue([]);
  });

  it("welcomes with the use case's description and suggested questions", async () => {
    vi.mocked(listUseCases).mockResolvedValue([HR, GENERAL]);
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    expect(screen.getByText(/How can I help/i)).toBeInTheDocument();
    expect(await screen.findByText('Answers questions about HR policies')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'How many days of annual leave do I get?' })).toBeInTheDocument();
  });

  it('changes the welcome when another use case is chosen', async () => {
    vi.mocked(listUseCases).mockResolvedValue([HR, GENERAL]);
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    await screen.findByText('Answers questions about HR policies');
    fireEvent.change(screen.getByTitle(/select an ai use case/i), { target: { value: 'general-assistant' } });
    // No description or suggestions of its own: a plain prompt and no question buttons
    expect(await screen.findByText('Ask a question to get started.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /annual leave/i })).not.toBeInTheDocument();
  });

  it('shows user email and sign-out button in sidebar', () => {
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    expect(screen.getByTitle(email)).toBeInTheDocument();
  });

  it('calls onSignOut when sign-out button is clicked', () => {
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    fireEvent.click(screen.getByTitle(/sign out/i));
    expect(onSignOut).toHaveBeenCalled();
  });

  it('disables send button when input is empty', () => {
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    expect(screen.getByLabelText(/send/i)).toBeDisabled();
  });

  it('enables send button when input has text', async () => {
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    const input = screen.getByLabelText(/query input/i);
    await userEvent.type(input, 'What is the Q3 margin?');
    expect(screen.getByLabelText(/send/i)).not.toBeDisabled();
  });

  it('appends user and assistant messages after a successful query', async () => {
    vi.mocked(sendQuery).mockResolvedValue({
      requestId: 'req-001',
      useCaseId: 'hr-assistant',
      runtime: 'simple-rag',
      sessionId: 'sess-abc',
      answer: 'Gross margin was 65.1%.',
      sources: ['q3-financials.pdf'],
      judgeScore: 4,
      cached: false,
      escalated: false,
    });

    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    const input = screen.getByLabelText(/query input/i);
    await userEvent.type(input, 'What is the Q3 gross margin?');
    fireEvent.click(screen.getByLabelText(/send/i));

    await waitFor(() => {
      expect(screen.getByText(/What is the Q3 gross margin/i)).toBeInTheDocument();
      expect(screen.getByText(/Gross margin was 65.1%/i)).toBeInTheDocument();
    });
  });

  it('shows an escalated toast when response is escalated', async () => {
    vi.mocked(sendQuery).mockResolvedValue({
      requestId: 'req-002',
      useCaseId: 'hr-assistant',
      runtime: 'simple-rag',
      sessionId: 'sess-xyz',
      answer: 'Low confidence answer.',
      sources: [],
      judgeScore: 2,
      cached: false,
      escalated: true,
    });

    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    const input = screen.getByLabelText(/query input/i);
    await userEvent.type(input, 'Escalated question');
    fireEvent.click(screen.getByLabelText(/send/i));

    await waitFor(() => {
      expect(showToast).toHaveBeenCalledWith(
        expect.stringContaining('escalated for human review'),
        'info',
      );
    });
  });

  it('shows error toast and error message when sendQuery fails', async () => {
    vi.mocked(sendQuery).mockRejectedValue(new Error('Timeout'));
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    const input = screen.getByLabelText(/query input/i);
    await userEvent.type(input, 'Failing question');
    fireEvent.click(screen.getByLabelText(/send/i));

    await waitFor(() => {
      expect(showToast).toHaveBeenCalledWith(
        expect.stringContaining('Timeout'),
        'error',
      );
      expect(screen.getByText(/Something went wrong/i)).toBeInTheDocument();
    });
  });

  it('clears messages and session ID on new conversation', async () => {
    vi.mocked(sendQuery).mockResolvedValue({
      requestId: 'req-003',
      useCaseId: 'hr-assistant',
      runtime: 'simple-rag',
      sessionId: 'sess-old',
      answer: 'An answer.',
      sources: [],
      judgeScore: 4,
      cached: false,
      escalated: false,
    });

    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    const input = screen.getByLabelText(/query input/i);
    await userEvent.type(input, 'First question');
    fireEvent.click(screen.getByLabelText(/send/i));
    await waitFor(() => screen.getByText(/An answer/i));

    fireEvent.click(screen.getByText(/\+ New conversation/i));
    expect(screen.getByText(/How can I help/i)).toBeInTheDocument();
  });

  it('opens on the first use case when the configured one is not registered', async () => {
    vi.mocked(listUseCases).mockResolvedValue([
      { useCaseId: 'hr-assistant', displayName: 'HR Assistant', runtime: 'simple-rag', active: true },
      { useCaseId: 'research', displayName: 'Research', runtime: 'strands', active: true },
    ]);

    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);

    await waitFor(() => expect(screen.getByRole('combobox')).toHaveValue('hr-assistant'));
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('HR Assistant');
  });

  it('populates input from a suggestion click', async () => {
    vi.mocked(sendQuery).mockReturnValue(new Promise(() => {}));
    vi.mocked(listUseCases).mockResolvedValue([HR]);
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    fireEvent.click(await screen.findByRole('button', { name: 'How many days of annual leave do I get?' }));
    await waitFor(() => {
      expect(sendQuery).toHaveBeenCalledWith('hr-assistant', 'How many days of annual leave do I get?', null);
    });
  });

  it("says when the use cases can't be loaded, rather than that there are none", async () => {
    vi.mocked(listUseCases).mockRejectedValue(new Error("You don't have access to this assistant."));
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    expect(await screen.findByRole('option', { name: "Couldn't load use cases" })).toBeInTheDocument();
    expect(showToast).toHaveBeenCalledWith(
      "Couldn't load the use cases: You don't have access to this assistant.", 'error');
  });

  it('drops an answer that arrives after a new conversation was started', async () => {
    let answer: (value: unknown) => void = () => {};
    vi.mocked(sendQuery).mockReturnValue(new Promise(resolve => { answer = resolve; }) as never);
    render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
    await userEvent.type(screen.getByLabelText(/query input/i), 'First question');
    fireEvent.click(screen.getByLabelText(/send/i));
    fireEvent.click(screen.getByText(/new conversation/i));
    answer({ requestId: 'r1', useCaseId: 'hr-assistant', sessionId: 's1', runtime: 'strands',
             answer: 'The late answer', sources: [], judgeScore: null, cached: false, escalated: false });
    await waitFor(() => expect(screen.getByText(/How can I help/i)).toBeInTheDocument());
    expect(screen.queryByText('The late answer')).not.toBeInTheDocument();
  });

  describe('conversations', () => {
    const LEAVE: SessionSummary = {
      sessionId: 's-leave', useCaseId: 'hr-assistant', title: 'How many days leave?',
      createdAt: '2026-11-15T09:00:00+00:00', updatedAt: '2026-11-15T09:05:00+00:00',
    };
    const RETIRED: SessionSummary = { ...LEAVE, sessionId: 's-old', useCaseId: 'retired', title: 'Old question' };

    it("lists the caller's conversations with their assistant", async () => {
      vi.mocked(listUseCases).mockResolvedValue([HR, GENERAL]);
      vi.mocked(listSessions).mockResolvedValue([LEAVE]);
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      expect(await screen.findByText('How many days leave?')).toBeInTheDocument();
      expect(await screen.findByText(/HR Policy Assistant ·/)).toBeInTheDocument();
    });

    it('opens a conversation in its own use case and continues it', async () => {
      vi.mocked(listUseCases).mockResolvedValue([GENERAL, HR]);
      vi.mocked(listSessions).mockResolvedValue([LEAVE]);
      vi.mocked(getSession).mockResolvedValue({
        ...LEAVE,
        turns: [
          { role: 'user', content: 'How many days leave?', createdAt: '' },
          { role: 'assistant', content: 'You get 25 days.', createdAt: '' },
        ],
      });
      vi.mocked(sendQuery).mockReturnValue(new Promise(() => {}));
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      await screen.findByText(/HR Policy Assistant ·/);
      fireEvent.click(screen.getByText('How many days leave?'));

      expect(await screen.findByText('You get 25 days.')).toBeInTheDocument();
      expect(screen.getByRole('combobox')).toHaveValue('hr-assistant');
      await userEvent.type(screen.getByLabelText(/query input/i), 'And part-time?');
      fireEvent.click(screen.getByLabelText(/send/i));
      await waitFor(() => expect(sendQuery).toHaveBeenCalledWith('hr-assistant', 'And part-time?', 's-leave'));
    });

    it("won't open a conversation whose assistant is no longer offered", async () => {
      vi.mocked(listUseCases).mockResolvedValue([HR]);
      vi.mocked(listSessions).mockResolvedValue([RETIRED]);
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      fireEvent.click(await screen.findByText('Old question'));
      expect(showToast).toHaveBeenCalledWith(expect.stringContaining('no longer available'), 'info');
      expect(getSession).not.toHaveBeenCalled();
    });

    it('says when a conversation has expired', async () => {
      vi.mocked(listUseCases).mockResolvedValue([HR]);
      vi.mocked(listSessions).mockResolvedValue([LEAVE]);
      vi.mocked(getSession).mockRejectedValue(new Error('404: Conversation not found'));
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      await screen.findByText(/HR Policy Assistant ·/);
      fireEvent.click(screen.getByText('How many days leave?'));
      await waitFor(() => expect(showToast).toHaveBeenCalledWith(
        'That conversation has expired or been deleted.', 'error'));
    });

    it('deletes a conversation after asking', async () => {
      vi.mocked(listUseCases).mockResolvedValue([HR]);
      vi.mocked(listSessions).mockResolvedValue([LEAVE]);
      vi.mocked(deleteSession).mockResolvedValue();
      const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      fireEvent.click(await screen.findByLabelText('Delete conversation: How many days leave?'));
      expect(confirm).toHaveBeenCalled();
      await waitFor(() => expect(screen.queryByText('How many days leave?')).not.toBeInTheDocument());
      expect(deleteSession).toHaveBeenCalledWith('s-leave');
      confirm.mockRestore();
    });

    it('keeps a conversation when deleting is cancelled', async () => {
      vi.mocked(listSessions).mockResolvedValue([LEAVE]);
      const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      fireEvent.click(await screen.findByLabelText('Delete conversation: How many days leave?'));
      expect(deleteSession).not.toHaveBeenCalled();
      confirm.mockRestore();
    });

    it('lists a new conversation once it has an answer', async () => {
      vi.mocked(sendQuery).mockResolvedValue({
        requestId: 'r1', useCaseId: 'hr-assistant', runtime: 'simple-rag', sessionId: 's-new',
        answer: 'An answer.', sources: [], judgeScore: 4, cached: false, escalated: false,
      });
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      await waitFor(() => expect(listSessions).toHaveBeenCalledTimes(1));
      await userEvent.type(screen.getByLabelText(/query input/i), 'First question');
      fireEvent.click(screen.getByLabelText(/send/i));
      await waitFor(() => expect(listSessions).toHaveBeenCalledTimes(2));
    });

    it("says when the conversations can't be loaded", async () => {
      vi.mocked(listSessions).mockRejectedValue(new Error('500: boom'));
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      expect(await screen.findByText("Couldn't load your conversations")).toBeInTheDocument();
    });
  });

  describe('human review', () => {
    const ESCALATED = 'Your question has been escalated for expert review. You will receive a verified answer shortly.';

    it('shows the review status of answers in a reopened conversation', async () => {
      vi.mocked(listUseCases).mockResolvedValue([HR]);
      vi.mocked(listSessions).mockResolvedValue([{
        sessionId: 's1', useCaseId: 'hr-assistant', title: 'Q', createdAt: '', updatedAt: '',
      }]);
      vi.mocked(getSession).mockResolvedValue({
        sessionId: 's1', useCaseId: 'hr-assistant', title: 'Q', createdAt: '', updatedAt: '',
        turns: [
          { role: 'user', content: 'How many days leave?', createdAt: '' },
          { role: 'assistant', content: '25 days.', createdAt: '', requestId: 'r1', review: 'APPROVED' },
          { role: 'user', content: 'And sick pay?', createdAt: '' },
          { role: 'assistant', content: "An expert reviewed this question and couldn't confirm an answer.",
            createdAt: '', requestId: 'r2', review: 'REJECTED', reviewerNotes: 'Ask HR directly' },
          { role: 'user', content: 'And parental leave?', createdAt: '' },
          { role: 'assistant', content: ESCALATED, createdAt: '', requestId: 'r3', review: 'PENDING' },
        ],
      });
      render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
      fireEvent.click(await screen.findByText('Q'));

      expect(await screen.findByText('25 days.')).toBeInTheDocument();
      expect(screen.getByText(/expert-reviewed/)).toBeInTheDocument();
      expect(screen.getByText(/not confirmed/)).toBeInTheDocument();
      expect(screen.getByText("Reviewer's note: Ask HR directly")).toBeInTheDocument();
      expect(screen.getByText(/in review/)).toBeInTheDocument();
    });

    it("shows the reviewer's decision when it arrives while the conversation is open", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        vi.mocked(sendQuery).mockResolvedValue({
          requestId: 'r1', useCaseId: 'hr-assistant', runtime: 'simple-rag', sessionId: 's1',
          answer: ESCALATED, sources: [], judgeScore: 2, cached: false, escalated: true,
        });
        vi.mocked(getSession).mockResolvedValue({
          sessionId: 's1', useCaseId: 'hr-assistant', title: 'Q', createdAt: '', updatedAt: '',
          turns: [
            { role: 'user', content: 'How many days leave?', createdAt: '' },
            { role: 'assistant', content: 'You get 25 days.', createdAt: '', requestId: 'r1', review: 'APPROVED' },
          ],
        });
        render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
        await userEvent.type(screen.getByLabelText(/query input/i), 'How many days leave?');
        fireEvent.click(screen.getByLabelText(/send/i));
        expect(await screen.findByText(/in review/)).toBeInTheDocument();
        expect(getSession).not.toHaveBeenCalled();

        await vi.advanceTimersByTimeAsync(REVIEW_POLL_MS);

        expect(await screen.findByText('You get 25 days.')).toBeInTheDocument();
        expect(screen.getByText(/expert-reviewed/)).toBeInTheDocument();
        expect(screen.queryByText(/in review/)).not.toBeInTheDocument();
        expect(showToast).toHaveBeenCalledWith('An expert has reviewed your question.', 'info');
      } finally {
        vi.useRealTimers();
      }
    });

    it("doesn't check for decisions when nothing is in review", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        vi.mocked(sendQuery).mockResolvedValue({
          requestId: 'r1', useCaseId: 'hr-assistant', runtime: 'simple-rag', sessionId: 's1',
          answer: 'You get 25 days.', sources: [], judgeScore: 5, cached: false, escalated: false,
        });
        render(<ChatScreen email={email} showToast={showToast} onSignOut={onSignOut} />);
        await userEvent.type(screen.getByLabelText(/query input/i), 'How many days leave?');
        fireEvent.click(screen.getByLabelText(/send/i));
        await screen.findByText('You get 25 days.');
        await vi.advanceTimersByTimeAsync(REVIEW_POLL_MS * 2);
        expect(getSession).not.toHaveBeenCalled();
      } finally {
        vi.useRealTimers();
      }
    });
  });
});
