import { describe, it, expect, vi, beforeEach } from 'vitest';
import { cleanup, render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import UseCaseList, { DEFAULT_VIEW } from '../components/UseCaseList';
import UseCaseForm from '../components/UseCaseForm';
import { DELETION_STEPS, type UseCase } from '../types';

vi.mock('../api', () => ({
  listUseCases: vi.fn(),
  listAllUseCases: vi.fn(),
  reregisterUseCase: vi.fn(),
  startDeletion: vi.fn(),
  listDeletions: vi.fn(),
  listUseCasesAndDefaults: vi.fn(),
  getUseCase: vi.fn(),
  createUseCase: vi.fn(),
  updateUseCase: vi.fn(),
  deregisterUseCase: vi.fn(),
  // What moves with an index change: none of its own documents, and no golden dataset, unless a test says so
  listDocuments: vi.fn().mockResolvedValue({ documents: [], nextToken: null, fileTypes: [], maxUploadBytes: 0 }),
  getGoldenDataset: vi.fn().mockResolvedValue({ dataset: null }),
}));

import {
  listUseCases, listAllUseCases, reregisterUseCase, listUseCasesAndDefaults, getUseCase, startDeletion, listDeletions, createUseCase, updateUseCase, deregisterUseCase,
  listDocuments, getGoldenDataset,
} from '../api';

// The deployment's defaults, as the registry sends them to administrators
const DEFAULTS = {
  modelId: 'eu.anthropic.claude-sonnet-4-6', maxTokens: 2048, judgeConfidenceThreshold: 3,
  judgeGroundingMode: 'grounded', vectorStoreBackend: 's3vectors',
  enableConversationMemory: true, guardrailId: 'gr-123', dailyTokenBudget: 0,
  enableLlmJudge: true, enableSemanticCache: false, enableHitlEscalation: true,
};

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
  allowedGroups: ['*'],
};

const PIPELINE: UseCase = {
  useCaseId: 'hr-pipeline', displayName: 'HR pipeline', runtime: 'pipeline', allowedGroups: ['*'],
};
const AGENT: UseCase = {
  useCaseId: 'general-assistant', displayName: 'General Assistant', runtime: 'strands', allowedGroups: ['hr-staff'],
  allowedTools: [],
};

describe('UseCaseList', () => {
  const showToast = vi.fn();

  beforeEach(() => vi.clearAllMocks());

  it('opens a use case\'s documents', async () => {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [HR] });
    const onDocuments = vi.fn();
    const onEdit = vi.fn();
    render(<UseCaseList onNew={vi.fn()} onEdit={onEdit} onDocuments={onDocuments} showToast={showToast} />);
    fireEvent.click(await screen.findByLabelText('Documents of hr-assistant'));
    expect(onDocuments).toHaveBeenCalledWith('hr-assistant');
    expect(onEdit).not.toHaveBeenCalled();
  });

  it('lists use cases with who last changed them', async () => {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [HR] });
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    expect(await screen.findByText('HR Policy Assistant')).toBeInTheDocument();
    expect(screen.getByText('bob')).toBeInTheDocument();
  });

  it('shows the name of who last changed a use case, not their ID', async () => {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [{ ...HR, updatedByName: 'bob@example.com' }] });
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    expect(await screen.findByText('bob@example.com')).toBeInTheDocument();
  });

  it('deregisters after confirming', async () => {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [HR] });
    vi.mocked(deregisterUseCase).mockResolvedValue({});
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Deregister' }));
    await waitFor(() => expect(deregisterUseCase).toHaveBeenCalledWith('hr-assistant'));
    expect(showToast).toHaveBeenCalledWith('HR Policy Assistant deregistered.', 'success');
  });

  it('shows the API refusal when the user is not an administrator', async () => {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [HR] });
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
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR, PIPELINE, AGENT], defaults: DEFAULTS });
  });

  it('registers a use case with what was filled in', async () => {
    vi.mocked(createUseCase).mockResolvedValue(HR);
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'legal' } });
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'Legal' } });
    fireEvent.click(screen.getByLabelText(/all signed-in users/i));
    fireEvent.click(screen.getByLabelText(/^llm judge/i));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith({
      useCaseId: 'legal', allowedGroups: ['*'], displayName: 'Legal', runtime: 'simple-rag', enableLlmJudge: false,
    }));
    expect(onDone).toHaveBeenCalled();
  });

  it('has no free-form JSON: every setting has its own input', () => {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    expect(screen.queryByLabelText(/other settings/i)).not.toBeInTheDocument();
  });

  it('loads a use case and saves changes without its ID or who changed it', async () => {
    vi.mocked(getUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
    render(<UseCaseForm useCaseId="hr-assistant" onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    const name = await screen.findByLabelText(/display name/i);
    expect(screen.getByLabelText(/^use case id/i)).toBeDisabled();
    expect(screen.getByLabelText(/^llm judge/i)).toBeChecked();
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
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR, PIPELINE, AGENT], defaults: DEFAULTS });
    vi.mocked(createUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
  });

  function newForm() {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'new-one' } });
    fireEvent.click(screen.getByLabelText(/all signed-in users/i));
  }

  it('registers a strands agent in its own Lambda, or in the shared container by default', async () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'strands' } });
    expect(screen.getByLabelText(/shared strands container/i)).toBeChecked();
    fireEvent.click(screen.getByLabelText(/dedicated agent lambda/i));
    fireEvent.change(screen.getByLabelText(/agent lambda function name/i), { target: { value: 'my-agent' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(
      { useCaseId: 'new-one', allowedGroups: ['*'], runtime: 'strands', strandsAgentFunctionName: 'my-agent' }));
  });

  it('registers a managed agent with no tools and a note on how it uses documents', async () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'managed-agent' } });
    expect(screen.queryByLabelText(/shared strands container/i)).toBeNull();
    expect(screen.getByLabelText(/^selected tools$/i)).toBeChecked();
    expect(screen.getByText(/searches these documents with the platform's search tool/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(
      { useCaseId: 'new-one', allowedGroups: ['*'], runtime: 'managed-agent', allowedTools: [] }));
  });

  it('moves an agent from its own Lambda to the shared container', async () => {
    vi.mocked(getUseCase).mockResolvedValue({ ...AGENT, strandsAgentFunctionName: 'old-agent' });
    render(<UseCaseForm useCaseId="general-assistant" onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.click(await screen.findByLabelText(/shared strands container/i));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith(
      'general-assistant', { strandsAgentFunctionName: '', allowedTools: [] }));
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
      useCaseId: 'new-one', allowedGroups: ['*'], runtime: 'pipeline',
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
    expect(screen.getAllByText('A pipeline needs at least one step.').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Add a step' }));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(screen.getAllByText('Every step needs a step ID and a use case.').length).toBeGreaterThan(0);
    expect(createUseCase).not.toHaveBeenCalled();
  });

  it('saves suggested questions, one per line, and marks a use case people don\'t ask directly', async () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/suggested questions/i),
      { target: { value: 'How much leave?\n\n  Can I carry it over?  ' } });
    fireEvent.click(screen.getByLabelText(/show in chat apps/i));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith({
      useCaseId: 'new-one', allowedGroups: ['*'], runtime: 'simple-rag',
      suggestedQuestions: ['How much leave?', 'Can I carry it over?'], userFacing: false,
    }));
  });

  it('refuses more than 4 suggested questions', () => {
    newForm();
    fireEvent.change(screen.getByLabelText(/suggested questions/i), { target: { value: 'a\nb\nc\nd\ne' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(screen.getAllByText('Give at most 4 suggested questions.').length).toBeGreaterThan(0);
  });
});


describe('UseCaseForm: every setting as an input', () => {
  const showToast = vi.fn();
  const onDone = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], defaults: DEFAULTS });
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

  it('shows a stored grounding mode equal to the default as the default, and switches to coherence', async () => {
    await edit({ ...HR, judgeGroundingMode: 'grounded' });
    const mode = screen.getByLabelText(/judge mode/i) as HTMLSelectElement;
    await waitFor(() => expect(mode.value).toBe(''));
    expect(mode.selectedOptions[0].textContent).toBe('Grounded: claims must be in the documents');
    fireEvent.change(mode, { target: { value: 'coherence' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { judgeGroundingMode: 'coherence' }));
  });

  it('removes a setting put back to the deployment default', async () => {
    await edit({ ...HR, judgeGroundingMode: 'coherence', judgeConfidenceThreshold: 4 });
    fireEvent.change(screen.getByLabelText(/judge mode/i), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText(/review threshold/i), { target: { value: '' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', {
      judgeGroundingMode: null, judgeConfidenceThreshold: null,
    }));
  });

  it.each([
    ['on', undefined, true],
    ['off', true, false],
  ])('turns streaming %s, with nothing to take from the deployment', async (_, before, after) => {
    await edit(before === undefined ? HR : { ...HR, enableStreaming: before });
    const streaming = screen.getByLabelText(/^streaming/i) as HTMLInputElement;
    await waitFor(() => expect(streaming.checked).toBe(before === true));
    expect(streaming.type).toBe('checkbox');
    fireEvent.click(streaming);
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { enableStreaming: after }));
  });

  it('turns the content check on, off until then', async () => {
    await edit(HR);
    const check = screen.getByLabelText(/^content check/i) as HTMLInputElement;
    expect(check.checked).toBe(false);
    fireEvent.click(check);
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { enableContentCheck: true }));
  });

  it('offers Reranking only when the deployment reranks, and saves it turned off', async () => {
    await edit(HR);
    expect(screen.queryByLabelText(/^reranking/i)).not.toBeInTheDocument();
    cleanup();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], defaults: { ...DEFAULTS, enableReranking: true } });
    await edit(HR);
    const reranking = await screen.findByLabelText(/^reranking/i) as HTMLInputElement;
    expect(reranking.checked).toBe(true);
    fireEvent.click(reranking);
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { enableReranking: false }));
  });

  it('offers Keyword search only for a use case on OpenSearch Serverless, and saves it turned off', async () => {
    await edit(HR);
    expect(screen.queryByLabelText(/^keyword search/i)).not.toBeInTheDocument();
    cleanup();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR],
      defaults: { ...DEFAULTS, vectorStoreBackend: 'opensearch', enableKeywordSearch: true } });
    await edit(HR);
    const keyword = await screen.findByLabelText(/^keyword search/i) as HTMLInputElement;
    expect(keyword.checked).toBe(true);
    fireEvent.click(keyword);
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { enableKeywordSearch: false }));
  });

  it('offers the allowed rerank models only while reranking is on, and saves the one chosen', async () => {
    const rerankModels = [{ id: 'amazon.rerank-v1:0', name: 'Amazon Rerank 1.0' },
      { id: 'cohere.rerank-v3-5:0', name: 'Cohere Rerank 3.5' }];
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR],
      defaults: { ...DEFAULTS, enableReranking: true, rerankModelId: 'amazon.rerank-v1:0' },
      choices: { rerankModels, closed: ['rerankModels'] } });
    await edit(HR);
    const options = Array.from((screen.getByLabelText(/^rerank model/i) as HTMLSelectElement).options)
      .map(o => o.textContent);
    expect(options).toEqual(expect.arrayContaining(['Amazon Rerank 1.0 (default)', 'Cohere Rerank 3.5']));
    expect(options).not.toContain('Other…');
    fireEvent.change(screen.getByLabelText(/^rerank model/i), { target: { value: 'cohere.rerank-v3-5:0' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant',
      { rerankModelId: 'cohere.rerank-v3-5:0' }));
    fireEvent.click(screen.getByLabelText(/^reranking/i));
    expect(screen.queryByLabelText(/^rerank model/i)).not.toBeInTheDocument();
  });

  it('sends numbers as numbers and refuses ones out of range', async () => {
    await edit(HR);
    fireEvent.change(screen.getByLabelText(/review threshold/i), { target: { value: '7' } });
    save();
    expect(screen.getAllByText('Review threshold (1–6) must be from 1 to 6.').length).toBeGreaterThan(0);
    expect(updateUseCase).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/review threshold/i), { target: { value: '3' } });
    fireEvent.change(screen.getByLabelText(/cache match threshold/i), { target: { value: '0.95' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', {
      judgeConfidenceThreshold: 3, similarityThreshold: 0.95,
    }));
  });

  it('keeps a saved number above its maximum, with a warning, but refuses a new one', async () => {
    await edit({ ...HR, maxTokens: 20000 });
    const tokens = screen.getByLabelText(/max answer length/i);
    expect(screen.getByText(/Above the maximum of 8192/)).toBeInTheDocument();
    // Another setting can be changed, and the value over its maximum isn't sent
    fireEvent.change(screen.getByLabelText(/passages per search/i), { target: { value: '7' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { ragTopK: 7 }));
    vi.mocked(updateUseCase).mockClear();
    fireEvent.change(tokens, { target: { value: '10000' } });
    expect(screen.queryByText(/Above the maximum of 8192/)).not.toBeInTheDocument();
    save();
    expect(screen.getByRole('alert')).toHaveTextContent('Max answer length (tokens) must be from 1 to 8192.');
    expect(updateUseCase).not.toHaveBeenCalled();
  });

  it('registers only the switches turned away from their defaults', async () => {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'quiet-one' } });
    fireEvent.click(screen.getByLabelText(/all signed-in users/i));
    expect(screen.getByLabelText(/^llm judge/i)).toBeChecked();
    fireEvent.click(screen.getByLabelText(/^semantic cache/i));
    fireEvent.change(screen.getByLabelText(/conversation memory/i), { target: { value: 'off' } });
    fireEvent.change(screen.getByLabelText(/^tags/i), { target: { value: 'hr, demo' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith({
      useCaseId: 'quiet-one', allowedGroups: ['*'], runtime: 'simple-rag', tags: ['hr', 'demo'],
      enableSemanticCache: false, enableConversationMemory: false,
    }));
  });

  it('shows only the settings that apply to the runtime', async () => {
    await edit({ ...HR, runtime: 'pipeline', pipeline: [{ stepId: 's', useCaseId: 'hr-assistant', description: '' }] });
    expect(screen.queryByLabelText(/index name/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^system prompt/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/judge mode/i)).toBeInTheDocument();
  });

  it("never sends back a field it doesn't know, which the registry would refuse", async () => {
    await edit({ ...HR, someOldSetting: 'x' });
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'HR' } });
    save();
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { displayName: 'HR' }));
  });
});

describe("UseCaseForm: the deployment's defaults", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getUseCase).mockResolvedValue({ ...HR, judgeGroundingMode: undefined });
  });

  async function open(defaults?: Record<string, unknown>) {
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], defaults });
    render(<UseCaseForm useCaseId="hr-assistant" onDone={vi.fn()} onCancel={vi.fn()} showToast={vi.fn()} />);
    await screen.findByLabelText(/display name/i);
  }

  it('shows the actual default in empty inputs and default options', async () => {
    await open(DEFAULTS);
    fireEvent.click(screen.getByLabelText('Use the default models'));
    await waitFor(() => expect(screen.getByLabelText(/^model/i)).toHaveAttribute(
      'placeholder', 'eu.anthropic.claude-sonnet-4-6'));
    expect(screen.getByLabelText(/max answer length/i)).toHaveAttribute('placeholder', '2048');
    expect(screen.getByLabelText(/review threshold/i)).toHaveAttribute('placeholder', '3');
    expect(screen.getByLabelText(/^guardrail/i)).toHaveAttribute('placeholder', 'gr-123');
    expect(screen.getByLabelText(/daily token budget/i)).toHaveAttribute('placeholder', '0 (no cap)');
    // A drop-down left at the default says it's the deployment's, and lists each value once
    const optionTexts = (label: RegExp) =>
      Array.from((screen.getByLabelText(label) as HTMLSelectElement).options).map(o => o.textContent);
    expect(optionTexts(/judge mode/i)).toEqual([
      'Grounded: claims must be in the documents', 'Coherence: relevant and sensible, not fact-checked']);
    expect(optionTexts(/vector store/i)).toEqual(['S3 Vectors', 'OpenSearch Serverless', 'Bedrock Knowledge Base']);
    expect(optionTexts(/conversation memory/i)).toEqual(['On', 'Off']);
  });

  it('warns when a switch is off for the whole deployment', async () => {
    await open(DEFAULTS);
    await waitFor(() => expect(screen.getByText(/off for the whole deployment/i)).toBeInTheDocument());
    // Only the cache is off in DEFAULTS
    expect(screen.getAllByText(/off for the whole deployment/i)).toHaveLength(1);
  });

  it('says "Not set" when the registry sends no deployment values', async () => {
    await open(undefined);
    fireEvent.click(screen.getByLabelText('Use the default models'));
    expect(screen.getByLabelText(/^model/i)).toHaveAttribute('placeholder', 'Not set');
    // Sections with nothing set start folded, so their options are hidden
    expect(screen.getAllByRole('option', { name: 'Not set', hidden: true }).length).toBeGreaterThan(0);
  });
});


describe('UseCaseForm: notes for how settings apply by runtime', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], defaults: DEFAULTS });
  });

  async function edit(useCase: UseCase) {
    vi.mocked(getUseCase).mockResolvedValue(useCase);
    render(<UseCaseForm useCaseId={useCase.useCaseId} onDone={vi.fn()} onCancel={vi.fn()} showToast={vi.fn()} />);
    await screen.findByLabelText(/display name/i);
  }

  it("hides model settings for a pipeline, whose steps use their own", async () => {
    await edit({ ...HR, runtime: 'pipeline', pipeline: [{ stepId: 's', useCaseId: 'hr-assistant', description: '' }] });
    expect(screen.queryByLabelText(/^model/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^guardrail/i)).not.toBeInTheDocument();
    expect(screen.getByText(/each step uses its own model/i)).toBeInTheDocument();
  });

  it('says an agent in its own Lambda uses these settings only if its code does', async () => {
    await edit({ ...HR, runtime: 'strands', strandsAgentFunctionName: 'my-agent' });
    // Instructions, How it answers and Knowledge
    expect(screen.getAllByText(/take effect only if that code uses them/i)).toHaveLength(3);
  });

  it('has no such note for an agent in the shared container', async () => {
    await edit({ ...HR, runtime: 'strands' });
    expect(screen.queryByText(/take effect only if that code uses them/i)).not.toBeInTheDocument();
  });
});

describe('UseCaseForm: AWS resources chosen by name', () => {
  const CHOICES = {
    guardrails: [{ id: 'gr-123', name: 'accelerator-guardrail' }, { id: 'gr-hr', name: 'hr-strict' }],
    models: [
      { id: 'eu.anthropic.claude-sonnet-4-6', name: 'EU Claude Sonnet 4.6', kind: 'profile' as const },
      { id: 'eu.anthropic.claude-haiku-4-5', name: 'EU Claude Haiku 4.5', kind: 'profile' as const },
      { id: 'amazon.nova-pro-v1:0', name: 'Amazon Nova Pro', kind: 'model' as const },
    ],
    agentFunctions: [{ id: 'accelerator-research-assistant', name: 'accelerator-research-assistant' }],
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(updateUseCase).mockResolvedValue({});
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], choices: CHOICES,
      defaults: { ...DEFAULTS, fallbackModelId: 'eu.anthropic.claude-haiku-4-5' } });
  });

  async function edit(useCase: UseCase) {
    vi.mocked(getUseCase).mockResolvedValue(useCase);
    render(<UseCaseForm useCaseId={useCase.useCaseId} onDone={vi.fn()} onCancel={vi.fn()} showToast={vi.fn()} />);
    await screen.findByLabelText(/display name/i);
    await waitFor(() => expect(screen.getByLabelText(/^guardrail/i).tagName).toBe('SELECT'));
  }

  const optionTexts = (label: RegExp) =>
    Array.from((screen.getByLabelText(label) as HTMLSelectElement).options).map(o => o.textContent);

  it('uses the default models for a use case without its own, naming them', async () => {
    await edit(HR);
    expect(screen.getByLabelText('Use the default models')).toBeChecked();
    expect(screen.queryByLabelText(/^model/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^fallback model/i)).not.toBeInTheDocument();
    expect(screen.getByText('EU Claude Sonnet 4.6, falling back to EU Claude Haiku 4.5')).toBeInTheDocument();
  });

  it("shows a use case's own models with the box unticked", async () => {
    await edit({ ...HR, modelId: 'amazon.nova-pro-v1:0' });
    expect(screen.getByLabelText('Use the default models')).not.toBeChecked();
    expect((screen.getByLabelText(/^model/i) as HTMLSelectElement).value).toBe('amazon.nova-pro-v1:0');
  });

  it('ticking the box removes the use case\'s own models', async () => {
    await edit({ ...HR, modelId: 'amazon.nova-pro-v1:0', fallbackModelId: 'eu.anthropic.claude-haiku-4-5' });
    fireEvent.click(screen.getByLabelText('Use the default models'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant',
      { modelId: null, fallbackModelId: null }));
  });

  it('needs a model chosen when the box is unticked', async () => {
    await edit(HR);
    fireEvent.click(screen.getByLabelText('Use the default models'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findAllByText('Choose a model, or tick Use the default models.')).not.toHaveLength(0);
    expect(updateUseCase).not.toHaveBeenCalled();
  });

  it('offers no Other… for models when the list is every allowed model', async () => {
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], choices: { ...CHOICES, closed: ['models'] },
      defaults: { ...DEFAULTS, fallbackModelId: 'eu.anthropic.claude-haiku-4-5' } });
    await edit({ ...HR, modelId: 'us.meta.llama4-v1' });
    expect(optionTexts(/^model/i)).not.toContain('Other…');
    // A stored model that's since been taken off the list says so
    expect(optionTexts(/^model/i)).toContain('us.meta.llama4-v1 (not allowed)');
    // Other lists still offer it
    expect(optionTexts(/^guardrail/i)).toContain('Other…');
  });

  it('never sends the box itself', async () => {
    await edit(HR);
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'HR' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { displayName: 'HR' }));
  });

  it('offers guardrails by name, with the default first and not listed twice', async () => {
    await edit(HR);
    expect(optionTexts(/^guardrail/i)).toEqual(['accelerator-guardrail', 'hr-strict', 'Other…']);
    fireEvent.change(screen.getByLabelText(/^guardrail/i), { target: { value: 'gr-hr' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { guardrailId: 'gr-hr' }));
  });

  it('groups models into inference profiles and foundation models', async () => {
    await edit(HR);
    fireEvent.click(screen.getByLabelText('Use the default models'));
    const select = screen.getByLabelText(/^model/i) as HTMLSelectElement;
    const groups = Array.from(select.querySelectorAll('optgroup')).map(g => g.label);
    expect(groups).toEqual(['Inference profiles', 'Foundation models']);
    // The default is the first choice, by name, marked as the default
    expect(select.options[0].textContent).toBe('EU Claude Sonnet 4.6 (default)');
  });

  it("keeps a stored ID that's no longer found, and doesn't change it on save", async () => {
    await edit({ ...HR, guardrailId: 'gr-deleted' });
    expect(optionTexts(/^guardrail/i)).toContain('gr-deleted (not found)');
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'HR' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { displayName: 'HR' }));
  });

  it('lets an administrator type an ID the list does not have', async () => {
    await edit(HR);
    fireEvent.click(screen.getByLabelText('Use the default models'));
    fireEvent.change(screen.getByLabelText(/^model/i), { target: { value: '__other__' } });
    fireEvent.change(screen.getByLabelText('Model ID'), { target: { value: 'us.meta.llama4-v1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { modelId: 'us.meta.llama4-v1' }));
  });

  it("falls back to a text input for a list the registry couldn't read", async () => {
    await edit(HR);   // CHOICES has no prompts
    expect(screen.getByLabelText(/^managed prompt/i).tagName).toBe('INPUT');
  });

  it("offers the deployment's agent Lambdas for an agent in its own Lambda", async () => {
    await edit({ ...HR, runtime: 'strands', strandsAgentFunctionName: 'accelerator-research-assistant' });
    const agent = document.getElementById('uc-agent-function') as HTMLSelectElement;
    expect(agent.tagName).toBe('SELECT');
    expect(agent.value).toBe('accelerator-research-assistant');
    expect(Array.from(agent.options).map(o => o.textContent))
      .toEqual(['Choose an agent Lambda…', 'accelerator-research-assistant', 'Other…']);
  });
});

describe('Who can ask a use case', () => {
  const showToast = vi.fn();
  const onDone = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR, PIPELINE, AGENT], defaults: DEFAULTS });
    vi.mocked(createUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
  });

  async function edit(useCase: UseCase) {
    vi.mocked(getUseCase).mockResolvedValue(useCase);
    render(<UseCaseForm useCaseId={useCase.useCaseId} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    await screen.findByLabelText(/display name/i);
  }

  it('lists who can ask each use case', async () => {
    const { allowedGroups: _, ...registeredBefore } = { ...HR, useCaseId: 'old-faq', displayName: 'Old FAQ' };
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [HR, AGENT, registeredBefore] });
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    await screen.findByText('HR Policy Assistant');
    expect(screen.getAllByRole('cell', { name: 'All signed-in users' })).toHaveLength(2);
    expect(screen.getByText('hr-staff')).toBeInTheDocument();
  });

  it('makes a new use case name its groups unless everyone signed in is chosen', async () => {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'legal' } });
    expect(screen.getByLabelText(/specific groups/i)).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(screen.getAllByText('Name at least one allowed group, or choose All signed-in users.').length).toBeGreaterThan(0);
    expect(createUseCase).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/allowed groups/i), { target: { value: 'legal-team, partners' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(
      { useCaseId: 'legal', allowedGroups: ['legal-team', 'partners'], runtime: 'simple-rag' }));
  });

  it('refuses * as a group name', () => {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'legal' } });
    fireEvent.change(screen.getByLabelText(/allowed groups/i), { target: { value: '*' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(screen.getAllByText('"*" isn\'t a group name: choose All signed-in users instead.').length).toBeGreaterThan(0);
  });

  it('opens a restricted use case to everyone signed in', async () => {
    await edit(AGENT);
    expect(screen.getByLabelText(/allowed groups/i)).toHaveValue('hr-staff');
    fireEvent.click(screen.getByLabelText(/all signed-in users/i));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('general-assistant', { allowedGroups: ['*'] }));
  });

  it('records the choice when a use case registered before it is saved', async () => {
    const { allowedGroups: _, ...registeredBefore } = HR;
    await edit(registeredBefore);
    expect(screen.getByText(/registered before access was recorded/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/all signed-in users/i)).toBeChecked();
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'HR' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant',
      { displayName: 'HR', allowedGroups: ['*'] }));
  });
});

describe('What each tool source offers', () => {
  const CHOICES = {
    toolSources: [
      { id: 'gateway:expenses-rates', name: 'Gateway: expenses-rates', description: 'Travel and expenses rates',
        kind: 'MCP server', status: 'READY',
        tools: [{ name: 'convert_currency', description: 'Convert an amount' },
                { name: 'get_mileage_rate', description: 'Pence per mile' }] },
      { id: 'gateway:hr-records', name: 'Gateway: hr-records', description: '', kind: 'Lambda function',
        status: 'FAILED' },
      { id: 'mcp:jira', name: 'MCP: jira', description: '', kind: 'MCP server, connected directly' },
    ],
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue(
      { useCases: [HR, PIPELINE, AGENT], defaults: DEFAULTS, choices: CHOICES });
  });

  async function newUseCase(runtime: string) {
    render(<UseCaseForm useCaseId={null} onDone={vi.fn()} onCancel={vi.fn()} showToast={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'new-agent' } });
    fireEvent.click(screen.getByLabelText(/all signed-in users/i));
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: runtime } });
    return screen.findByLabelText(/Gateway: expenses-rates/);
  }

  it('shows each source\'s description, kind and tools, with each tool\'s description on hover', async () => {
    const rates = await newUseCase('strands');
    const label = rates.closest('label')!;
    expect(label).toHaveTextContent('Travel and expenses rates');
    expect(label).toHaveTextContent('MCP server · convert_currency, get_mileage_rate');
    expect(screen.getByText('get_mileage_rate')).toHaveAttribute('title', 'Pence per mile');
    expect(screen.getByLabelText(/MCP: jira/).closest('label')).toHaveTextContent('MCP server, connected directly');
  });

  it('says when a Gateway target isn\'t ready', async () => {
    await newUseCase('strands');
    expect(screen.getByLabelText(/Gateway: hr-records/).closest('label'))
      .toHaveTextContent('Lambda function · not ready (failed)');
  });

  it('offers a managed agent the Gateway\'s targets only, and says how it reaches MCP servers', async () => {
    await newUseCase('managed-agent');
    expect(screen.queryByLabelText(/MCP: jira/)).not.toBeInTheDocument();
    expect(screen.getByText(/Managed agents reach MCP servers through the Gateway/)).toBeInTheDocument();
    expect(screen.getByText(/Document search is always included\. Choose any other tools below\./)).toBeInTheDocument();
  });
});

describe('Tools an agent may use', () => {
  const showToast = vi.fn();
  const onDone = vi.fn();
  const CHOICES = {
    toolSources: [
      { id: 'gateway:office-hours', name: 'Gateway: office-hours', description: 'Opening hours' },
      { id: 'mcp:jira', name: 'MCP: jira', description: '' },
    ],
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue(
      { useCases: [HR, PIPELINE, AGENT], defaults: DEFAULTS, choices: CHOICES });
    vi.mocked(createUseCase).mockResolvedValue(HR);
    vi.mocked(updateUseCase).mockResolvedValue({});
  });

  async function newAgent() {
    render(<UseCaseForm useCaseId={null} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'new-agent' } });
    fireEvent.click(screen.getByLabelText(/all signed-in users/i));
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'strands' } });
    await screen.findByLabelText(/Gateway: office-hours/);
  }

  async function edit(useCase: UseCase) {
    vi.mocked(getUseCase).mockResolvedValue(useCase);
    render(<UseCaseForm useCaseId={useCase.useCaseId} onDone={onDone} onCancel={vi.fn()} showToast={showToast} />);
    await screen.findByLabelText(/display name/i);
  }

  it('gives a new agent no tools until some are chosen', async () => {
    await newAgent();
    expect(screen.getByLabelText(/^selected tools$/i)).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(
      { useCaseId: 'new-agent', allowedGroups: ['*'], runtime: 'strands', allowedTools: [] }));
  });

  it('registers an agent with the tools ticked', async () => {
    await newAgent();
    fireEvent.click(screen.getByLabelText(/Gateway: office-hours/));
    fireEvent.click(screen.getByLabelText(/MCP: jira/));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(expect.objectContaining(
      { allowedTools: ['gateway:office-hours', 'mcp:jira'] })));
  });

  it('registers an agent with every tool', async () => {
    await newAgent();
    fireEvent.click(screen.getByLabelText(/all tools \(including/i));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(expect.objectContaining({ allowedTools: ['*'] })));
  });

  it('asks nothing about tools for an agent in its own Lambda or another runtime', async () => {
    await newAgent();
    fireEvent.click(screen.getByLabelText(/dedicated agent lambda/i));
    expect(screen.queryByLabelText(/Gateway: office-hours/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'simple-rag' } });
    expect(screen.queryByRole('group', { name: 'Tools' })).not.toBeInTheDocument();
  });

  it('changes an agent\'s tools', async () => {
    await edit({ ...AGENT, allowedTools: ['mcp:jira'] });
    expect(screen.getByLabelText(/MCP: jira/)).toBeChecked();
    fireEvent.click(screen.getByLabelText(/MCP: jira/));
    fireEvent.click(screen.getByLabelText(/Gateway: office-hours/));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith(
      'general-assistant', { allowedTools: ['gateway:office-hours'] }));
  });

  it('shows a saved tool source the deployment no longer has, so it can be unticked', async () => {
    await edit({ ...AGENT, allowedTools: ['gateway:retired'] });
    expect(screen.getByLabelText(/gateway:retired \(not found in this deployment\)/)).toBeChecked();
  });

  it('records every tool when an agent registered before allowedTools is saved', async () => {
    const { allowedTools: _, ...registeredBefore } = AGENT;
    await edit(registeredBefore);
    expect(screen.getByText(/registered before tools were recorded/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/all tools \(including/i)).toBeChecked();
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'General' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('general-assistant',
      { displayName: 'General', allowedTools: ['*'] }));
  });

  it('offers a managed agent the Gateway targets only', async () => {
    await newAgent();
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'managed-agent' } });
    expect(screen.queryByLabelText(/MCP: jira/)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/all gateway tools \(including/i)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/Gateway: office-hours/));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(
      { useCaseId: 'new-agent', allowedGroups: ['*'], runtime: 'managed-agent',
        allowedTools: ['gateway:office-hours'] }));
  });

  it('shows a managed agent saved without allowedTools as having none, and leaves them alone', async () => {
    await edit({ useCaseId: 'it-desk', displayName: 'IT', runtime: 'managed-agent', allowedGroups: ['*'] } as UseCase);
    expect(screen.getByLabelText(/^selected tools$/i)).toBeChecked();
    expect(screen.queryByText(/registered before tools were recorded/i)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'IT desk' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('it-desk', { displayName: 'IT desk' }));
  });

  it('refuses an MCP server typed in for a managed agent', async () => {
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], defaults: DEFAULTS, choices: {} });
    await edit({ useCaseId: 'it-desk', displayName: 'IT', runtime: 'managed-agent', allowedGroups: ['*'],
      allowedTools: [] } as UseCase);
    fireEvent.change(screen.getByRole('textbox', { name: 'Tools' }), { target: { value: 'mcp:jira' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(screen.getAllByText(/"mcp:jira" isn't a Gateway target/).length).toBeGreaterThan(0);
    expect(updateUseCase).not.toHaveBeenCalled();
  });

  it('takes tool sources as text when the registry couldn\'t list them', async () => {
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], defaults: DEFAULTS, choices: {} });
    await edit(AGENT);
    fireEvent.change(screen.getByRole('textbox', { name: 'Tools' }), { target: { value: 'office-hours' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(screen.getAllByText('"office-hours" isn\'t a tool source: use gateway:<target name> or mcp:<server name>.').length).toBeGreaterThan(0);
    fireEvent.change(screen.getByRole('textbox', { name: 'Tools' }),
      { target: { value: 'gateway:office-hours' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith(
      'general-assistant', { allowedTools: ['gateway:office-hours'] }));
  });
});

describe('Finding use cases in the list', () => {
  const showToast = vi.fn();
  const LEGAL: UseCase = {
    useCaseId: 'legal-review', displayName: 'Contract Review', runtime: 'pipeline', category: 'Legal',
    allowedGroups: ['legal-team'], updatedAt: '2026-11-10T09:00:00Z', updatedByName: 'carol',
  };
  const HR_DATED: UseCase = { ...HR, category: 'HR', updatedAt: '2026-11-12T09:00:00Z' };
  const AGENT_DATED: UseCase = { ...AGENT, category: 'General', updatedAt: '2026-11-11T09:00:00Z' };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [LEGAL, HR_DATED, AGENT_DATED] });
  });

  const names = () => screen.getAllByRole('row').slice(1).map(r => r.querySelector('.use-case-chip')?.textContent);

  async function list(props: Partial<Parameters<typeof UseCaseList>[0]> = {}) {
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} {...props} />);
    await screen.findByText('Contract Review');
  }

  it('sorts by name, and by a column when its heading is clicked, either way', async () => {
    await list();
    expect(names()).toEqual(['legal-review', 'general-assistant', 'hr-assistant']);
    fireEvent.click(screen.getByRole('button', { name: /last changed/i }));
    // Newest first
    expect(names()).toEqual(['hr-assistant', 'general-assistant', 'legal-review']);
    fireEvent.click(screen.getByRole('button', { name: /last changed/i }));
    expect(names()).toEqual(['legal-review', 'general-assistant', 'hr-assistant']);
    expect(screen.getByRole('columnheader', { name: /last changed/i })).toHaveAttribute('aria-sort', 'ascending');
  });

  it('searches names, IDs, descriptions, categories, tags and groups', async () => {
    await list();
    fireEvent.change(screen.getByRole('searchbox', { name: /search use cases/i }), { target: { value: 'legal-team' } });
    expect(names()).toEqual(['legal-review']);
    expect(screen.getByText('1 of 3 use cases')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('searchbox', { name: /search use cases/i }), { target: { value: 'policies hr' } });
    expect(names()).toEqual(['hr-assistant']);
  });

  it('filters by runtime, who can ask it and category, and clears the filters', async () => {
    await list();
    fireEvent.change(screen.getByRole('combobox', { name: 'Runtime' }), { target: { value: 'strands' } });
    expect(names()).toEqual(['general-assistant']);
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Access' }), { target: { value: 'groups' } });
    expect(names()).toEqual(['legal-review', 'general-assistant']);
    fireEvent.change(screen.getByRole('combobox', { name: 'Category' }), { target: { value: 'Legal' } });
    expect(names()).toEqual(['legal-review']);
  });

  it('says when nothing matches', async () => {
    await list();
    fireEvent.change(screen.getByRole('searchbox', { name: /search use cases/i }), { target: { value: 'zzz' } });
    expect(screen.getByText('No use cases match')).toBeInTheDocument();
  });

  it('keeps the search and sort the app gives it', async () => {
    const onViewChange = vi.fn();
    await list({ view: { ...DEFAULT_VIEW, search: 'contract' }, onViewChange });
    expect(names()).toEqual(['legal-review']);
    fireEvent.click(screen.getByRole('button', { name: /^runtime/i }));
    expect(onViewChange).toHaveBeenCalledWith({ ...DEFAULT_VIEW, search: 'contract', sort: 'runtime' });
  });

  it('opens a use case by clicking its row, and copies one', async () => {
    const onEdit = vi.fn();
    const onCopy = vi.fn();
    await list({ onEdit, onCopy });
    fireEvent.click(screen.getByText('Contract Review'));
    expect(onEdit).toHaveBeenCalledWith('legal-review');
    fireEvent.click(screen.getByRole('button', { name: 'Copy legal-review' }));
    expect(onCopy).toHaveBeenCalledWith('legal-review');
    expect(onEdit).toHaveBeenCalledTimes(1);
  });

  it('highlights the use case just saved', async () => {
    await list({ highlight: 'hr-assistant' });
    expect(screen.getByText('HR Policy Assistant').closest('tr')).toHaveClass('row-highlight');
  });
});

describe('UseCaseForm: only what applies, and finding your way', () => {
  const showToast = vi.fn();
  // A section's fold button, not its jump link of the same name
  const fold = (name: RegExp) =>
    screen.getAllByRole('button', { name }).find(b => b.hasAttribute('aria-expanded'))!;

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], defaults: DEFAULTS });
    vi.mocked(updateUseCase).mockResolvedValue({});
    vi.mocked(createUseCase).mockResolvedValue(HR);
  });

  async function edit(useCase: UseCase, onCancel = vi.fn()) {
    vi.mocked(getUseCase).mockResolvedValue(useCase);
    render(<UseCaseForm useCaseId={useCase.useCaseId} onDone={vi.fn()} onCancel={onCancel} showToast={showToast} />);
    await screen.findByLabelText(/display name/i);
  }

  it('hides the judge settings while the judge is off', async () => {
    await edit(HR);
    expect(screen.getByLabelText(/judge mode/i)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/^llm judge/i));
    expect(screen.queryByLabelText(/judge mode/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/review threshold/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^human review/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^judge prompt$/i)).not.toBeInTheDocument();
  });

  it('hides the score threshold while review is off, and the cache match while the cache is off', async () => {
    await edit(HR);
    fireEvent.click(screen.getByLabelText(/^human review/i));
    expect(screen.queryByLabelText(/review threshold/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/^semantic cache/i));
    expect(screen.queryByLabelText(/cache match threshold/i)).not.toBeInTheDocument();
  });

  it('hides turns remembered when the conversation isn\'t remembered', async () => {
    await edit(HR);
    expect(screen.getByLabelText(/turns kept/i)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/conversation memory/i), { target: { value: 'off' } });
    expect(screen.queryByLabelText(/turns kept/i)).not.toBeInTheDocument();
  });

  it('shows the system prompt or the Prompt Management prompt\'s version, not both', async () => {
    await edit(HR);
    expect(screen.getByLabelText(/^system prompt/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/^prompt version/i)).not.toBeInTheDocument();
    await edit({ ...HR, useCaseId: 'managed', promptId: 'P1' });
    expect(screen.getAllByLabelText(/^prompt version/i)).toHaveLength(1);
  });

  it('hides how documents are split for a Knowledge Base, which splits them itself', async () => {
    await edit(HR);
    fireEvent.change(screen.getByLabelText(/vector store/i), { target: { value: 'bedrock-kb' } });
    expect(screen.queryByLabelText(/chunking strategy/i)).not.toBeInTheDocument();
  });

  it('puts a setting back to the deployment\'s value', async () => {
    await edit({ ...HR, maxTokens: 500 });
    fireEvent.click(screen.getByRole('button', { name: 'Reset to 2048' }));
    expect(screen.getByLabelText(/max answer length/i)).toHaveValue(null);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-assistant', { maxTokens: null }));
  });

  it('folds sections with nothing set, says what each sets, and opens one from its link', async () => {
    await edit({ ...HR, maxTokens: 500 });
    expect(fold(/^model$/i)).toHaveAttribute('aria-expanded', 'true');
    expect(within(fold(/^model$/i).closest('h2')!).getByText('1 customised')).toBeInTheDocument();
    expect(within(fold(/^budget/i).closest('h2')!).getByText('None customised')).toBeInTheDocument();
    const cost = fold(/^budget/i);
    expect(cost).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Sections' })).getByRole('button', { name: 'Budget' }));
    expect(cost).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Collapse all' }));
    expect(fold(/^general/i)).toHaveAttribute('aria-expanded', 'false');
  });

  it('shows a problem under its input, opening its section', async () => {
    await edit(HR);
    fireEvent.click(screen.getByRole('button', { name: 'Collapse all' }));
    fireEvent.change(screen.getByLabelText(/review threshold/i), { target: { value: '9' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Review threshold (1–6) must be from 1 to 6.');
    expect(fold(/^safety and review/i)).toHaveAttribute('aria-expanded', 'true');
    expect(updateUseCase).not.toHaveBeenCalled();
  });

  it('shows a refusal from the registry on the form, under the setting it names', async () => {
    vi.mocked(updateUseCase).mockRejectedValue(new Error('maxTokens must be a whole number, 1 or more'));
    await edit(HR);
    fireEvent.change(screen.getByLabelText(/max answer length/i), { target: { value: '5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Not saved: maxTokens must be a whole number');
  });

  it('asks before leaving with unsaved changes', async () => {
    const onCancel = vi.fn();
    await edit(HR, onCancel);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(confirm).not.toHaveBeenCalled();
    expect(onCancel).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText(/display name/i), { target: { value: 'Changed' } });
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /back to use cases/i }));
    expect(confirm).toHaveBeenCalled();
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('registers a copy of a use case under a new ID', async () => {
    vi.mocked(getUseCase).mockResolvedValue({ ...HR, maxTokens: 500, allowedGroups: ['hr-staff'] });
    const onDone = vi.fn();
    render(<UseCaseForm useCaseId={null} copyFrom="hr-assistant" onDone={onDone} onCancel={vi.fn()}
      showToast={showToast} />);
    expect(await screen.findByText('Register a copy of hr-assistant')).toBeInTheDocument();
    expect(screen.getByLabelText(/^use case id/i)).toHaveValue('');
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a use case ID.');
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'hr-copy' } });
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalledWith(expect.objectContaining({
      useCaseId: 'hr-copy', allowedGroups: ['hr-staff'], maxTokens: 500, systemPrompt: 'You are an HR assistant.',
    })));
    expect(onDone).toHaveBeenCalledWith('hr-copy');
  });
});

describe('UseCaseList: deleting a use case for good', () => {
  const showToast = vi.fn();
  const GONE: UseCase = { ...HR, useCaseId: 'old-assistant', displayName: 'Old assistant', active: false };
  const RUNNING = {
    deletionId: 'deletion#old-assistant#t', deletedUseCaseId: 'old-assistant', startedAt: '2026-11-18T10:00:00Z',
    status: 'RUNNING' as const, done: ['index'], counts: { index: 1 },
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [HR, GONE], deletions: [
      { ...RUNNING, deletionId: 'deletion#older#t', deletedUseCaseId: 'older', status: 'COMPLETE',
        requestedByName: 'alice@example.com' }] });
  });

  async function list(status: string) {
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    await screen.findByLabelText('Status');
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: status } });
  }

  it('lists deregistered use cases apart from registered ones', async () => {
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    expect(await screen.findByText('HR Policy Assistant')).toBeInTheDocument();
    expect(screen.queryByText('Old assistant')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'deregistered' } });
    expect(screen.getByText('Old assistant')).toBeInTheDocument();
    expect(screen.queryByText('HR Policy Assistant')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Delete old-assistant permanently')).toBeInTheDocument();
  });

  it('lists the use cases deleted for good, with who deleted them', async () => {
    await list('deleted');
    expect(screen.getByText('older')).toBeInTheDocument();
    expect(screen.getByText('alice@example.com')).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Deleted' })).toBeInTheDocument();
  });

  it('deletes only once the ID is typed, then shows the progress', async () => {
    vi.mocked(startDeletion).mockResolvedValue(RUNNING);
    await list('deregistered');
    fireEvent.click(screen.getByLabelText('Delete old-assistant permanently'));
    const button = screen.getByRole('button', { name: 'Delete permanently' });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'old-assistan' } });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'old-assistant' } });
    fireEvent.click(button);
    await waitFor(() => expect(startDeletion).toHaveBeenCalledWith('old-assistant'));
    expect(await screen.findByText(/Deleting old-assistant/)).toBeInTheDocument();
    expect(screen.getByText(/✓ Index/)).toBeInTheDocument();
  });

  it('says the golden dataset goes and the evaluation scores stay, and shows that step', async () => {
    vi.mocked(startDeletion).mockResolvedValue({ ...RUNNING, done: ['index', 'documents', 'correctionFiles', 'evaluation'],
      counts: { evaluation: 2 } });
    await list('deregistered');
    fireEvent.click(screen.getByLabelText('Delete old-assistant permanently'));
    expect(screen.getByText('its golden dataset and evaluation files')).toBeInTheDocument();
    expect(screen.getByText(/evaluation\s+scores in CloudWatch for 15 months/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'old-assistant' } });
    fireEvent.click(screen.getByRole('button', { name: 'Delete permanently' }));
    expect(await screen.findByText(/✓ Golden dataset and evaluation files \(2\)/)).toBeInTheDocument();
  });

  it('carries on showing the progress until the deletion finishes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(startDeletion).mockResolvedValue(RUNNING);
      vi.mocked(listDeletions).mockResolvedValue([{ ...RUNNING, status: 'COMPLETE', done: [...DELETION_STEPS] }]);
      await list('deregistered');
      fireEvent.click(screen.getByLabelText('Delete old-assistant permanently'));
      fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'old-assistant' } });
      fireEvent.click(screen.getByRole('button', { name: 'Delete permanently' }));
      await vi.advanceTimersByTimeAsync(3500);
      expect(await screen.findByText('old-assistant has been deleted.')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('shows why a deletion was refused', async () => {
    vi.mocked(startDeletion).mockRejectedValue(new Error('1 of the use case\'s reviews is still waiting for a reviewer'));
    await list('deregistered');
    fireEvent.click(screen.getByLabelText('Delete old-assistant permanently'));
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'old-assistant' } });
    fireEvent.click(screen.getByRole('button', { name: 'Delete permanently' }));
    expect(await screen.findByText(/still waiting for a reviewer/)).toBeInTheDocument();
  });
});

describe('UseCaseList: re-registering a deregistered use case', () => {
  const showToast = vi.fn();
  const GONE: UseCase = { ...HR, useCaseId: 'old-assistant', displayName: 'Old assistant', active: false };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    vi.mocked(reregisterUseCase).mockResolvedValue({});
  });

  async function deregistered(useCases: UseCase[]) {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases });
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    await screen.findByLabelText('Status');
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'deregistered' } });
  }

  it('switches it back on with its settings', async () => {
    await deregistered([HR, GONE]);
    fireEvent.click(screen.getByLabelText('Re-register old-assistant'));
    await waitFor(() => expect(reregisterUseCase).toHaveBeenCalledWith('old-assistant'));
    expect(showToast).toHaveBeenCalledWith('Old assistant re-registered.', 'success');
  });

  it("isn't offered while the use case is being deleted", async () => {
    await deregistered([{ ...GONE, deletionId: 'deletion#old-assistant#t' }]);
    expect(screen.queryByLabelText('Re-register old-assistant')).not.toBeInTheDocument();
  });

  it('is only offered on deregistered use cases', async () => {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [HR] });
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={showToast} />);
    await screen.findByText('HR Policy Assistant');
    expect(screen.queryByLabelText('Re-register hr-assistant')).not.toBeInTheDocument();
  });
});

describe('UseCaseForm: registering an ID another use case has', () => {
  const GONE: UseCase = { ...HR, useCaseId: 'old-assistant', active: false };
  const DELETING: UseCase = { ...HR, useCaseId: 'going-assistant', active: false, deletionId: 'deletion#going-assistant#t' };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(createUseCase).mockResolvedValue(HR);
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR, GONE, DELETING], defaults: DEFAULTS });
  });

  async function register(id: string) {
    render(<UseCaseForm useCaseId={null} onDone={vi.fn()} onCancel={vi.fn()} showToast={vi.fn()} />);
    await waitFor(() => expect(listUseCasesAndDefaults).toHaveBeenCalledWith(true));
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: id } });
  }

  it("warns that a deregistered use case's data comes back, but lets it be registered", async () => {
    await register('old-assistant');
    expect(await screen.findByText(/old-assistant is deregistered/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/all signed-in users/i));
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    await waitFor(() => expect(createUseCase).toHaveBeenCalled());
  });

  it("refuses an ID that's registered", async () => {
    await register('hr-assistant');
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(await screen.findAllByText('hr-assistant is already registered: choose another ID.')).not.toHaveLength(0);
    expect(createUseCase).not.toHaveBeenCalled();
  });

  it("refuses an ID that's being deleted", async () => {
    await register('going-assistant');
    fireEvent.click(screen.getByRole('button', { name: 'Register' }));
    expect(await screen.findAllByText(/going-assistant is being deleted/)).not.toHaveLength(0);
    expect(createUseCase).not.toHaveBeenCalled();
  });

  it('offers only registered use cases as pipeline steps', async () => {
    await register('new-pipeline');
    fireEvent.change(screen.getByLabelText(/^runtime/i), { target: { value: 'pipeline' } });
    fireEvent.click(await screen.findByRole('button', { name: /add a step/i }));
    const options = Array.from(document.querySelectorAll('select option')).map(o => o.textContent ?? '');
    expect(options.some(o => o.includes('old-assistant'))).toBe(false);
  });
});

describe('UseCaseForm: prompt routers', () => {
  const ROUTER = { id: 'prompt-router:nova', name: 'Prompt router nova', kind: 'router' as const,
                   description: 'eu.amazon.nova-lite-v1:0 or eu.amazon.nova-pro-v1:0' };
  const CHOICES = {
    models: [{ id: 'eu.anthropic.claude-sonnet-4-6', name: 'EU Claude Sonnet 4.6', kind: 'profile' as const }],
    promptRouters: [ROUTER],
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], choices: CHOICES, defaults: DEFAULTS });
  });

  async function edit(useCase: UseCase) {
    vi.mocked(getUseCase).mockResolvedValue(useCase);
    render(<UseCaseForm useCaseId={useCase.useCaseId} onDone={vi.fn()} onCancel={vi.fn()} showToast={vi.fn()} />);
    await screen.findByLabelText(/display name/i);
    await waitFor(() => expect(screen.getByLabelText(/^model/i).tagName).toBe('SELECT'));
  }

  const groups = (label: RegExp) =>
    Array.from((screen.getByLabelText(label) as HTMLSelectElement).querySelectorAll('optgroup'))
      .map(g => [g.label, Array.from(g.querySelectorAll('option')).map(o => o.textContent)]);

  it('offers the routers as a simple-rag model, but never as the fallback', async () => {
    await edit({ ...HR, modelId: 'eu.anthropic.claude-sonnet-4-6' });
    expect(groups(/^model/i)).toContainEqual(['Prompt routers', ['Prompt router nova']]);
    expect(groups(/^fallback model/i).map(([label]) => label)).not.toContain('Prompt routers');
  });

  it('warns when the use case is on a router that can no longer be used, naming the model that answers', async () => {
    await edit({ ...HR, modelId: 'prompt-router:gone' });
    expect(screen.getByText(/This prompt router can't be used: it isn't configured in this deployment/))
      .toBeInTheDocument();
    expect(screen.getByText(/answered with EU Claude Sonnet 4.6 instead/)).toBeInTheDocument();
  });

  it('says nothing for a router that can be used', async () => {
    await edit({ ...HR, modelId: 'prompt-router:nova' });
    expect(screen.queryByText(/This prompt router can't be used/)).not.toBeInTheDocument();
  });
});

describe('UseCaseList: prompt routers', () => {
  it("flags a use case whose prompt router can't be used", async () => {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [
      { ...HR, modelId: 'prompt-router:gone', promptRouterProblem: "prompt router gone isn't configured" }] });
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={vi.fn()} />);
    expect(await screen.findByText("Prompt router can't be used: answering with another model")).toBeInTheDocument();
  });
});

describe('Settings above their maximum', () => {
  it('flags the use case in the list, with the settings as the form names them', async () => {
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [
      { ...HR, maxTokens: 20000, ragTopK: 90, overMaximum: { maxTokens: 8192, ragTopK: 50 } }] });
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={vi.fn()} />);
    expect(await screen.findByText(
      'Above the maximum: Max answer length (tokens), Passages per search')).toBeInTheDocument();
  });

  it('refuses one in a copy, which is a new use case', async () => {
    vi.mocked(createUseCase).mockClear();
    vi.mocked(getUseCase).mockResolvedValue({ ...HR, ragTopK: 90 });
    render(<UseCaseForm useCaseId={null} copyFrom="hr-assistant" onDone={vi.fn()} onCancel={vi.fn()}
      showToast={vi.fn()} />);
    await waitFor(() => expect(screen.getByLabelText(/passages per search/i)).toHaveValue(90));
    expect(screen.queryByText(/Above the maximum of 50/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^use case id/i), { target: { value: 'hr-copy' } });
    fireEvent.click(screen.getByRole('button', { name: /^register/i }));
    expect(screen.getByRole('alert')).toHaveTextContent('Passages per search must be from 1 to 50.');
    expect(createUseCase).not.toHaveBeenCalled();
  });
});

describe('Shared knowledge indexes', () => {
  beforeEach(() => vi.clearAllMocks());

  it('warns before deleting a use case whose documents other use cases search', async () => {
    const shared: UseCase = { ...HR, useCaseId: 'old-hr', displayName: 'Old HR', active: false,
                              indexSharedWith: ['hr-quick-answers'] };
    vi.mocked(listAllUseCases).mockResolvedValue({ useCases: [shared], deletions: [] });
    render(<UseCaseList onNew={vi.fn()} onEdit={vi.fn()} showToast={vi.fn()} />);
    await screen.findByLabelText('Status');
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'deregistered' } });
    fireEvent.click(screen.getByLabelText('Delete old-hr permanently'));
    expect(screen.getByRole('alert')).toHaveTextContent(
      "hr-quick-answers searches the same index, so it also answers from this use case's documents");
  });

  it('says a changed index name moves the documents when saved', async () => {
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({ useCases: [HR], defaults: DEFAULTS });
    vi.mocked(getUseCase).mockResolvedValue({ ...HR, knowledgeIndexName: 'hr-old' });
    render(<UseCaseForm useCaseId="hr-assistant" onDone={vi.fn()} onCancel={vi.fn()} showToast={vi.fn()} />);
    const field = await screen.findByLabelText(/^index name/i);
    expect(screen.queryByText(/Saving moves this use case's own documents/)).not.toBeInTheDocument();
    fireEvent.change(field, { target: { value: '' } });
    expect(screen.getByText(/Saving moves only this use case's own documents .* Documents other use cases uploaded stay/))
      .toBeInTheDocument();
  });
});


describe('UseCaseForm: choosing an index', () => {
  const QUICK: UseCase = { ...HR, useCaseId: 'hr-quick-answers', displayName: 'HR Quick Answers',
                           knowledgeIndexName: 'hr-assistant' };
  const AGENT_ON_HR: UseCase = { ...HR, useCaseId: 'hr-policy-agent', displayName: 'HR Policy Agent',
                                 runtime: 'managed-agent', knowledgeIndexName: 'hr-assistant' };
  const ON_KB: UseCase = { ...HR, useCaseId: 'legal', displayName: 'Legal', vectorStoreBackend: 'bedrock-kb' };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listUseCasesAndDefaults).mockResolvedValue({
      useCases: [HR, QUICK, AGENT_ON_HR, ON_KB], defaults: { ...DEFAULTS, vectorStoreBackend: 's3vectors' } });
    vi.mocked(updateUseCase).mockResolvedValue({});
  });

  async function indexOptions(useCase: UseCase) {
    vi.mocked(getUseCase).mockResolvedValue(useCase);
    render(<UseCaseForm useCaseId={useCase.useCaseId} onDone={vi.fn()} onCancel={vi.fn()} showToast={vi.fn()} />);
    const select = await screen.findByLabelText(/^index name/i) as HTMLSelectElement;
    await waitFor(() => expect(select.options.length).toBeGreaterThan(1));
    return select;
  }

  it("offers its own index, saying it's empty, and other use cases' indexes by name, but no typed one",
    async () => {
      const select = await indexOptions(QUICK);
      await waitFor(() => expect(select.options[0].textContent).toBe('Own index, no documents yet'));
      expect(Array.from(select.options).map(o => o.textContent)).toEqual([
        'Own index, no documents yet',
        'hr-assistant',
      ]);
      expect(select.value).toBe('hr-assistant');
    });

  it('says how many documents of its own move to Own index', async () => {
    vi.mocked(listDocuments).mockResolvedValueOnce({ documents: [{ name: 'a.pdf' }, { name: 'b.pdf' }] as never,
      nextToken: 'more', fileTypes: [], maxUploadBytes: 0 });
    const select = await indexOptions(QUICK);
    await waitFor(() => expect(select.options[0].textContent).toBe('Own index, 2+ documents'));
  });

  it('warns that the golden dataset asks about the documents searched until now', async () => {
    vi.mocked(getGoldenDataset).mockResolvedValueOnce({ dataset: { count: 6 } } as never);
    const select = await indexOptions(QUICK);
    fireEvent.change(select, { target: { value: '' } });
    expect(await screen.findByText(/The golden dataset still asks about the documents searched until now/))
      .toBeInTheDocument();
  });

  it('says nothing about a golden dataset the use case doesn\'t have', async () => {
    const select = await indexOptions(QUICK);
    fireEvent.change(select, { target: { value: '' } });
    expect(screen.getByText(/Own index starts empty when this use case has none of its own/)).toBeInTheDocument();
    expect(screen.queryByText(/golden dataset/)).not.toBeInTheDocument();
  });

  it('moves a use case from a shared index to its own', async () => {
    const select = await indexOptions(QUICK);
    fireEvent.change(select, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateUseCase).toHaveBeenCalledWith('hr-quick-answers',
      expect.objectContaining({ knowledgeIndexName: null })));
  });

});
