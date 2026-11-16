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

const PIPELINE: UseCase = { useCaseId: 'hr-pipeline', displayName: 'HR pipeline', runtime: 'pipeline' };
const AGENT: UseCase = { useCaseId: 'general-assistant', displayName: 'General Assistant', runtime: 'strands' };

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

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCases).mockResolvedValue([HR, PIPELINE, AGENT]);
  });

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
    // Every known setting has its own input, so the advanced JSON is empty
    expect(screen.getByLabelText(/judge each answer/i)).toBeChecked();
    const advanced = (screen.getByLabelText(/other settings/i) as HTMLTextAreaElement).value;
    expect(JSON.parse(advanced)).toEqual({});
    fireEvent.change(name, { target: { value: 'HR Assistant' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    // Only what changed
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', {
      displayName: 'HR Assistant',
    }));
  });

  it('clears a field the administrator empties, and puts a cleared name back to the ID', async () => {
    vi.mocked(getUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
    render(<UseCaseForm useCaseId="hr-assistant" onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(await screen.findByLabelText(/^system prompt/i), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    // An emptied setting is removed (null), so the deployment's default applies again
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', {
      systemPrompt: null, displayName: 'hr-assistant',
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

describe('UseCaseForm: runtimes, steps and chat listing', () => {
  const showToast = vi.fn();
  const onDone = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCases).mockResolvedValue([HR, PIPELINE, AGENT]);
    vi.mocked(createUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
  });

  function newForm() {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/use case id/i), { target: { value: 'new-one' } });
  }

  it('registers a strands agent in its own Lambda, or in the shared container by default', async () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'strands' } });
    expect(screen.getByLabelText(/shared strands container/i)).toBeChecked();
    fireEvent.click(screen.getByLabelText(/its own agent lambda/i));
    fireEvent.change(screen.getByLabelText(/agent lambda function name/i), { target: { value: 'my-agent' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(
      { useCaseId: 'new-one', runtime: 'strands', strandsAgentFunctionName: 'my-agent' }));
  });

  it('moves an agent from its own Lambda to the shared container', async () => {
    vi.mocked(getUseCase).mockResolvedValue({ ...AGENT, strandsAgentFunctionName: 'old-agent' });
    render(<UseCaseForm useCaseId="general-assistant" onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.click(await screen.findByLabelText(/shared strands container/i));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith(
      'general-assistant', { strandsAgentFunctionName: '' }));
  });

  it('builds a pipeline from registered use cases, leaving pipelines out of the choices', async () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'pipeline' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add a step' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add a step' }));
    const first = screen.getByLabelText('Step 1 use case');
    await waitFor(() => expect(screen.getAllByRole('option', { name: 'HR Policy Assistant' }).length).toBe(2));
    expect(screen.queryByRole('option', { name: 'HR pipeline' })).not.toBeInTheDocument();
    fireEvent.change(first, { target: { value: 'hr-assistant' } });
    fireEvent.change(screen.getByLabelText('Step 1 task'), { target: { value: 'Answer' } });
    fireEvent.change(screen.getByLabelText('Step 2 use case'), { target: { value: 'general-assistant' } });
    fireEvent.click(screen.getByLabelText('Move step 2 up'));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith({
      useCaseId: 'new-one', runtime: 'pipeline',
      pipeline: [
        { stepId: 'step-2', useCaseId: 'general-assistant', description: '' },
        { stepId: 'step-1', useCaseId: 'hr-assistant', description: 'Answer' },
      ],
    }));
  });

  it('refuses a pipeline without steps, or with a step missing its use case', () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'pipeline' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(showToast).toHaveBeenCalledWith('A pipeline needs at least one step.', 'error');
    fireEvent.click(screen.getByRole('button', { name: 'Add a step' }));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(showToast).toHaveBeenCalledWith('Every step needs a step ID and a use case.', 'error');
    expect(createUseCase).not.toHaveBeenCalled();
  });

  it('saves suggested questions, one per line, and marks a use case people don\'t ask directly', async () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/suggested questions/i),
      { target: { value: 'How much leave?\n\n  Can I carry it over?  ' } });
    fireEvent.click(screen.getByLabelText(/people ask this directly/i));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith({
      useCaseId: 'new-one', runtime: 'simple-rag',
      suggestedQuestions: ['How much leave?', 'Can I carry it over?'], userFacing: false,
    }));
  });

  it('refuses more than 4 suggested questions', () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/suggested questions/i), { target: { value: 'a\nb\nc\nd\ne' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(showToast).toHaveBeenCalledWith('Give at most 4 suggested questions.', 'error');
  });
});


describe('UseCaseForm: every setting as an input', () => {
  const showToast = vi.fn();
  const onDone = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCases).mockResolvedValue([HR]);
    vi.mocked(createUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
  });

  async function edit(useCase: UseCase) {
    vi.mocked(getUseCase).mockResolvedValue(useCase);
    render(<UseCaseForm useCaseId={useCase.useCaseId} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    await screen.findByLabelText(/display name/i);
  }

  function save() {
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  }

  it('shows a stored "grounded" as the default, and switches to coherence', async () => {
    await edit({ ...HR, judgeGroundingMode: 'grounded' });
    const mode = screen.getByLabelText(/what the judge checks/i) as HTMLSelectElement;
    expect(mode.value).toBe('');
    fireEvent.change(mode, { target: { value: 'coherence' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { judgeGroundingMode: 'coherence' }));
  });

  it('removes a setting put back to the deployment default', async () => {
    await edit({ ...HR, judgeGroundingMode: 'coherence', judgeConfidenceThreshold: 4, enableStreaming: true });
    fireEvent.change(screen.getByLabelText(/what the judge checks/i), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText(/lowest score delivered/i), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText(/stream answers/i), { target: { value: '' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', {
      judgeGroundingMode: null, judgeConfidenceThreshold: null, enableStreaming: null,
    }));
  });

  it('sends numbers as numbers and refuses ones out of range', async () => {
    await edit(HR);
    fireEvent.change(screen.getByLabelText(/lowest score delivered/i), { target: { value: '7' } });
    save();
    expect(showToast).toHaveBeenCalledWith('Lowest score delivered without review must be from 1 to 6.', 'error');
    expect(updateUseCase).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/lowest score delivered/i), { target: { value: '3' } });
    fireEvent.change(screen.getByLabelText(/how alike a question/i), { target: { value: '0.95' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', {
      judgeConfidenceThreshold: 3, similarityThreshold: 0.95,
    }));
  });

  it('registers only the switches turned away from their defaults', async () => {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/use case id/i), { target: { value: 'quiet-one' } });
    expect(screen.getByLabelText(/judge each answer/i)).toBeChecked();
    fireEvent.click(screen.getByLabelText(/answer repeat questions from the cache/i));
    fireEvent.change(screen.getByLabelText(/remember the conversation/i), { target: { value: 'off' } });
    fireEvent.change(screen.getByLabelText(/^tags/i), { target: { value: 'hr, demo' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith({
      useCaseId: 'quiet-one', runtime: 'simple-rag', tags: ['hr', 'demo'],
      enableSemanticCache: false, enableConversationMemory: false,
    }));
  });

  it('shows only the settings that apply to the runtime', async () => {
    await edit({ ...HR, runtime: 'pipeline', pipeline: [{ stepId: 's', useCaseId: 'hr-assistant', description: '' }] });
    expect(screen.queryByLabelText(/knowledge index/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^system prompt/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/what the judge checks/i)).toBeInTheDocument();
  });

  it('keeps fields the form has no input for in the advanced JSON, and sends them back', async () => {
    await edit({ ...HR, someNewSetting: 'x' });
    const advanced = screen.getByLabelText(/other settings/i) as HTMLTextAreaElement;
    expect(JSON.parse(advanced.value)).toEqual({ someNewSetting: 'x' });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { someNewSetting: 'x' }));
  });
});
