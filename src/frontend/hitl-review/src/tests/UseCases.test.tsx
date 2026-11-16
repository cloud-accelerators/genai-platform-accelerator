import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import UseCaseList from '../components/UseCaseList';
import UseCaseForm from '../components/UseCaseForm';
import type { UseCase } from '../types';

vi.mock('../api', () => ({
  listUseCases: vi.fn(),
  getUseCase: vi.fn(),
  createUseCase: vi.fn(),
  updateUseCase: vi.fn(),
  deregisterUseCase: vi.fn(),
}));

import { listUseCases, getUseCase, createUseCase, updateUseCase, deregisterUseCase } from '../api';

const HR: UseCase = {
  useCaseId: 'hr-assistant',
  displayName: 'HR Policy Assistant',
  description: 'HR policies',
  runtime: 'simple-rag',
  systemPrompt: 'You are an HR assistant.',
  enableLlmJudge: true,
  active: true,
  createdBy: 'alice',
  updatedBy: 'bob',
};

describe('UseCaseList', () => {
  const showToast = vi.fn();

  beforeEach(() => vi.clearAllMocks());

  it('lists use cases with who last changed them', async () => {
    vi.mocked(listUseCases).mockResolvedValue([HR]);
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    expect(await screen.findByText('HR Policy Assistant')).toBeInTheDocument();
    expect(screen.getByText('bob')).toBeInTheDocument();
  });

  it('shows the name of who last changed a use case, not their ID', async () => {
    vi.mocked(listUseCases).mockResolvedValue([{ ...HR, updatedByName: 'bob@example.com' }]);
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    expect(await screen.findByText('bob@example.com')).toBeInTheDocument();
  });

  it('deregisters after confirming', async () => {
    vi.mocked(listUseCases).mockResolvedValue([HR]);
    vi.mocked(deregisterUseCase).mockResolvedValue({});
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Deregister' }));
    await waitFor(() => expect(deregisterUseCase).toHaveBeenCalledWith('hr-assistant'));
    expect(showToast).toHaveBeenCalledWith('HR Policy Assistant deregistered.', 'success');
  });

  it('shows the API refusal when the user is not an administrator', async () => {
    vi.mocked(listUseCases).mockResolvedValue([HR]);
    vi.mocked(deregisterUseCase).mockRejectedValue(new Error("You don't have permission to do this."));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Deregister' }));
    await waitFor(() => expect(showToast).toHaveBeenCalledWith(
      "Failed to deregister: You don't have permission to do this.", 'error'));
  });
});

describe('UseCaseForm', () => {
  const showToast = vi.fn();
  const onDone = vi.fn();

  beforeEach(() => vi.clearAllMocks());

  it('registers a use case with the form fields and the JSON settings', async () => {
    vi.mocked(createUseCase).mockResolvedValue(HR);
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/use case id/i), { target: { value: 'legal' } });
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'Legal' } });
    fireEvent.change(screen.getByLabelText(/other settings/i), { target: { value: '{"enableLlmJudge": false}' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith({
      useCaseId: 'legal', displayName: 'Legal', runtime: 'simple-rag', enableLlmJudge: false,
    }));
    expect(onDone).toHaveBeenCalled();
  });

  it('refuses settings that are not a JSON object', async () => {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/use case id/i), { target: { value: 'legal' } });
    fireEvent.change(screen.getByLabelText(/other settings/i), { target: { value: '[1, 2]' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(showToast).toHaveBeenCalledWith(expect.stringMatching(/JSON object/), 'error');
    expect(createUseCase).not.toHaveBeenCalled();
  });

  it('loads a use case and saves changes without its ID or who changed it', async () => {
    vi.mocked(getUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
    render(<UseCaseForm useCaseId="hr-assistant" onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    const name = await screen.findByLabelText(/display name/i);
    expect(screen.getByLabelText(/use case id/i)).toBeDisabled();
    // Settings without their own input are in the JSON box; registry-set fields aren't
    const settings = (screen.getByLabelText(/other settings/i) as HTMLTextAreaElement).value;
    expect(JSON.parse(settings)).toEqual({ enableLlmJudge: true });
    fireEvent.change(name, { target: { value: 'HR Assistant' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    // Only what changed goes in a form field; the JSON settings are always sent
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', {
      displayName: 'HR Assistant', enableLlmJudge: true,
    }));
  });

  it('clears a field the administrator empties, and puts a cleared name back to the ID', async () => {
    vi.mocked(getUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
    render(<UseCaseForm useCaseId="hr-assistant" onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(await screen.findByLabelText(/system prompt/i), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', {
      systemPrompt: '', displayName: 'hr-assistant', enableLlmJudge: true,
    }));
  });
});

describe('API refusals', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.doUnmock('../api');
  });

  async function refusal(error: string): Promise<string> {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(
      new Response(JSON.stringify({ error }), { status: 403 }))));
    const api = await import('../api');
    try {
      await api.listReviews();
      return 'no error';
    } catch (err) {
      return (err as Error).message;
    } finally {
      vi.unstubAllGlobals();
    }
  }

  it('explains a plain 403 as a missing group', async () => {
    expect(await refusal('Forbidden')).toMatch(/ask an administrator to add you/i);
  });

  it('shows a 403 that explains itself as it is', async () => {
    const message = "You can't decide a review of your own question. Another reviewer must decide it.";
    expect(await refusal(message)).toBe(message);
  });
});
