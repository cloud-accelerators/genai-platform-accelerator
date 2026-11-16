import { useState, useEffect } from 'react';
import { getUseCase, createUseCase, updateUseCase, listUseCases } from '../api';
import { RUNTIMES, type PipelineStep, type UseCase } from '../types';

interface Props {
  /** The use case to change, or null to register a new one. */
  useCaseId: string | null;
  onDone: () => void;
  onCancel: () => void;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

// Text fields with their own inputs
const TEXT_FIELDS = ['useCaseId', 'displayName', 'description', 'category', 'runtime', 'systemPrompt'] as const;
// Settings with their own inputs, kept out of the JSON box
const STRUCTURED = ['suggestedQuestions', 'userFacing', 'strandsAgentFunctionName', 'pipeline'];
// Set by the registry, never sent back
const READ_ONLY = ['active', 'createdAt', 'createdBy', 'createdByName', 'updatedAt', 'updatedBy', 'updatedByName'];

type Text = Record<(typeof TEXT_FIELDS)[number], string>;

/** Everything the form edits, apart from the JSON box. */
interface FormState {
  text: Text;
  /** Suggested questions, one per line. */
  questions: string;
  userFacing: boolean;
  /** strands: where the agent runs. */
  agentPlace: 'container' | 'lambda';
  agentFunctionName: string;
  steps: PipelineStep[];
}

const EMPTY: FormState = {
  text: { useCaseId: '', displayName: '', description: '', category: '', runtime: 'simple-rag', systemPrompt: '' },
  questions: '',
  userFacing: true,
  agentPlace: 'container',
  agentFunctionName: '',
  steps: [],
};

function fromUseCase(uc: UseCase): FormState {
  return {
    text: {
      useCaseId: uc.useCaseId,
      displayName: uc.displayName ?? '',
      description: uc.description ?? '',
      category: uc.category ?? '',
      runtime: uc.runtime,
      systemPrompt: uc.systemPrompt ?? '',
    },
    questions: (uc.suggestedQuestions ?? []).join('\n'),
    userFacing: uc.userFacing !== false,
    agentPlace: uc.strandsAgentFunctionName ? 'lambda' : 'container',
    agentFunctionName: uc.strandsAgentFunctionName ?? '',
    steps: (uc.pipeline ?? []).map(s => ({ ...s })),
  };
}

function otherSettings(useCase: UseCase): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(useCase).filter(
      ([k]) => !(TEXT_FIELDS as readonly string[]).includes(k) && !STRUCTURED.includes(k) && !READ_ONLY.includes(k),
    ),
  );
}

/** The structured settings as the registry stores them, for the use case's runtime. */
function structured(form: FormState): Record<string, unknown> {
  const questions = form.questions.split('\n').map(q => q.trim()).filter(Boolean);
  return {
    suggestedQuestions: questions,
    userFacing: form.userFacing,
    ...(form.text.runtime === 'strands' && {
      strandsAgentFunctionName: form.agentPlace === 'lambda' ? form.agentFunctionName.trim() : '',
    }),
    ...(form.text.runtime === 'pipeline' && { pipeline: form.steps }),
  };
}

/** A problem with the form to fix before saving, or null. */
function problem(form: FormState): string | null {
  if (form.text.runtime === 'strands' && form.agentPlace === 'lambda' && !form.agentFunctionName.trim()) {
    return "Enter the agent Lambda's function name, or choose the shared container.";
  }
  if (form.text.runtime === 'pipeline') {
    if (form.steps.length === 0) return 'A pipeline needs at least one step.';
    if (form.steps.some(s => !s.stepId.trim() || !s.useCaseId)) return 'Every step needs a step ID and a use case.';
  }
  if (form.questions.split('\n').filter(q => q.trim()).length > 4) return 'Give at most 4 suggested questions.';
  return null;
}

/**
 * Register a use case, or change one. The common settings, where a strands agent
 * runs, a pipeline's steps and whether people ask it directly have their own inputs; the
 * rest (models, thresholds, judge and cache switches) are edited as JSON, as in
 * POST /registry.
 */
export default function UseCaseForm({ useCaseId, onDone, onCancel, showToast }: Props) {
  const isNew = useCaseId === null;
  const [form, setForm] = useState<FormState>(EMPTY);
  // The values as loaded, so an edit sends only what changed, including a field cleared
  const [loaded, setLoaded] = useState<FormState>(EMPTY);
  const [settings, setSettings] = useState('{}');
  const [stepChoices, setStepChoices] = useState<UseCase[]>([]);
  const [loading, setLoading] = useState(!isNew);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    // Any registered use case but a pipeline can be a step
    listUseCases()
      .then(all => setStepChoices(all.filter(uc => uc.runtime !== 'pipeline' && uc.useCaseId !== useCaseId)))
      .catch(() => setStepChoices([]));
    if (isNew) return;
    getUseCase(useCaseId)
      .then(uc => {
        const values = fromUseCase(uc);
        setForm(values);
        setLoaded(values);
        setSettings(JSON.stringify(otherSettings(uc), null, 2));
      })
      .catch(err => {
        showToast(`Failed to load ${useCaseId}: ${err instanceof Error ? err.message : String(err)}`, 'error');
        onCancel();
      })
      .finally(() => setLoading(false));
  }, [useCaseId]); // eslint-disable-line react-hooks/exhaustive-deps

  function setText(name: keyof Text, value: string) {
    setForm(f => ({ ...f, text: { ...f.text, [name]: value } }));
  }

  function setStep(index: number, change: Partial<PipelineStep>) {
    setForm(f => ({ ...f, steps: f.steps.map((s, i) => (i === index ? { ...s, ...change } : s)) }));
  }

  function addStep() {
    setForm(f => ({ ...f, steps: [...f.steps, { stepId: `step-${f.steps.length + 1}`, useCaseId: '', description: '' }] }));
  }

  function removeStep(index: number) {
    setForm(f => ({ ...f, steps: f.steps.filter((_, i) => i !== index) }));
  }

  function moveStep(index: number, by: -1 | 1) {
    setForm(f => {
      const steps = [...f.steps];
      [steps[index], steps[index + by]] = [steps[index + by], steps[index]];
      return { ...f, steps };
    });
  }

  async function handleSave() {
    let extra: Record<string, unknown>;
    try {
      extra = JSON.parse(settings || '{}') as Record<string, unknown>;
      if (typeof extra !== 'object' || extra === null || Array.isArray(extra)) throw new Error();
    } catch {
      showToast('Other settings must be a JSON object, such as {"enableLlmJudge": false}.', 'error');
      return;
    }
    const issue = problem(form);
    if (issue) {
      showToast(issue, 'error');
      return;
    }
    setSaving(true);
    try {
      const now = structured(form);
      if (isNew) {
        // Empty inputs are left out, so the registry's defaults apply
        const given = Object.fromEntries(Object.entries(form.text).filter(([, v]) => v.trim() !== ''));
        const chosen = Object.fromEntries(Object.entries(now).filter(([k, v]) =>
          !(k === 'userFacing' && v === true) && !(Array.isArray(v) && k === 'suggestedQuestions' && v.length === 0)
          && v !== ''));
        const body = { ...extra, ...given, ...chosen } as UseCase;
        await createUseCase(body);
        showToast(`${body.useCaseId} registered.`, 'success');
      } else {
        // Only what changed, so clearing a field clears it; a cleared name goes back to the ID
        const text = form.text;
        const changedText = Object.fromEntries(
          (Object.keys(text) as (keyof Text)[])
            .filter(k => k !== 'useCaseId' && text[k] !== loaded.text[k])
            .map(k => [k, k === 'displayName' && text[k].trim() === '' ? useCaseId : text[k]]),
        );
        const before = structured(loaded);
        const changedStructured = Object.fromEntries(
          Object.entries(now).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(before[k])),
        );
        await updateUseCase(useCaseId, { ...extra, ...changedText, ...changedStructured });
        showToast(`${useCaseId} saved.`, 'success');
      }
      onDone();
    } catch (err) {
      showToast(`Failed to save: ${err instanceof Error ? err.message : String(err)}`, 'error');
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <div className="loading-state">Loading use case…</div>;

  const { text } = form;

  return (
    <div className="screen" id="screen-use-case-form">
      <div className="page-container">
        <button className="btn-ghost back-btn" onClick={onCancel}>
          ← Back to use cases
        </button>
        <h1 className="page-title">{isNew ? 'Register a use case' : `Edit ${useCaseId}`}</h1>

        <div className="review-panel form-panel">
          <div className="form-group">
            <label htmlFor="uc-id">
              Use case ID
              <span className="label-hint">3–63 lowercase letters, numbers or hyphens. Can't be changed later.</span>
            </label>
            <input id="uc-id" value={text.useCaseId} disabled={!isNew || saving}
              onChange={e => setText('useCaseId', e.target.value)} placeholder="hr-assistant" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-name">Display name</label>
            <input id="uc-name" value={text.displayName} disabled={saving}
              onChange={e => setText('displayName', e.target.value)} placeholder="HR Policy Assistant" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-description">
              Description
              <span className="label-hint">Chat apps show it when a conversation starts</span>
            </label>
            <input id="uc-description" value={text.description} disabled={saving}
              onChange={e => setText('description', e.target.value)} />
          </div>
          <div className="form-group">
            <label htmlFor="uc-category">Category</label>
            <input id="uc-category" value={text.category} disabled={saving}
              onChange={e => setText('category', e.target.value)} placeholder="HR" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-runtime">Runtime</label>
            <select id="uc-runtime" value={text.runtime} disabled={saving}
              onChange={e => setText('runtime', e.target.value)}>
              {RUNTIMES.map(r => <option key={r} value={r}>{r}</option>)}
            </select>
          </div>

          {text.runtime === 'strands' && (
            <fieldset className="form-group">
              <legend>Where the agent runs</legend>
              <label className="choice">
                <input type="radio" name="agent-place" checked={form.agentPlace === 'container'} disabled={saving}
                  onChange={() => setForm(f => ({ ...f, agentPlace: 'container' }))} />
                The shared Strands container, with the deployment's tools
              </label>
              <label className="choice">
                <input type="radio" name="agent-place" checked={form.agentPlace === 'lambda'} disabled={saving}
                  onChange={() => setForm(f => ({ ...f, agentPlace: 'lambda' }))} />
                Its own agent Lambda
              </label>
              {form.agentPlace === 'lambda' && (
                <input aria-label="Agent Lambda function name" value={form.agentFunctionName} disabled={saving}
                  placeholder="genai-accelerator-research-assistant"
                  onChange={e => setForm(f => ({ ...f, agentFunctionName: e.target.value }))} />
              )}
            </fieldset>
          )}

          {text.runtime === 'pipeline' && (
            <fieldset className="form-group">
              <legend>Steps, in order</legend>
              {form.steps.map((step, i) => (
                <div className="step-row" key={i}>
                  <input aria-label={`Step ${i + 1} ID`} value={step.stepId} disabled={saving}
                    onChange={e => setStep(i, { stepId: e.target.value })} />
                  <select aria-label={`Step ${i + 1} use case`} value={step.useCaseId} disabled={saving}
                    onChange={e => setStep(i, { useCaseId: e.target.value })}>
                    <option value="">Choose a use case…</option>
                    {/* Keep a step's current use case even if it's no longer offered */}
                    {step.useCaseId && !stepChoices.some(uc => uc.useCaseId === step.useCaseId) && (
                      <option value={step.useCaseId}>{step.useCaseId}</option>
                    )}
                    {stepChoices.map(uc => (
                      <option key={uc.useCaseId} value={uc.useCaseId}>{uc.displayName ?? uc.useCaseId}</option>
                    ))}
                  </select>
                  <input aria-label={`Step ${i + 1} task`} value={step.description} disabled={saving}
                    placeholder="What this step does" onChange={e => setStep(i, { description: e.target.value })} />
                  <div className="step-actions">
                    <button className="btn-ghost" aria-label={`Move step ${i + 1} up`} disabled={saving || i === 0}
                      onClick={() => moveStep(i, -1)}>↑</button>
                    <button className="btn-ghost" aria-label={`Move step ${i + 1} down`}
                      disabled={saving || i === form.steps.length - 1} onClick={() => moveStep(i, 1)}>↓</button>
                    <button className="btn-ghost" aria-label={`Remove step ${i + 1}`} disabled={saving}
                      onClick={() => removeStep(i)}>×</button>
                  </div>
                </div>
              ))}
              <button className="btn-secondary" onClick={addStep} disabled={saving}>Add a step</button>
            </fieldset>
          )}

          <div className="form-group">
            <label htmlFor="uc-prompt">
              System prompt
              <span className="label-hint">Used when the use case has no promptId</span>
            </label>
            <textarea id="uc-prompt" rows={6} value={text.systemPrompt} disabled={saving}
              onChange={e => setText('systemPrompt', e.target.value)} placeholder="You are…" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-questions">
              Suggested questions
              <span className="label-hint">Up to 4, one per line. Chat apps offer them when a conversation starts.</span>
            </label>
            <textarea id="uc-questions" rows={4} value={form.questions} disabled={saving}
              onChange={e => setForm(f => ({ ...f, questions: e.target.value }))}
              placeholder="How many days of annual leave do I get?" />
          </div>
          <div className="form-group">
            <label className="choice">
              <input type="checkbox" checked={form.userFacing} disabled={saving}
                onChange={e => setForm(f => ({ ...f, userFacing: e.target.checked }))} />
              People ask this directly
            </label>
            <span className="label-hint">
              Clear this for a use case that only makes sense as a pipeline step or when another system calls it.
              Apps that let people choose an assistant leave it out; it can still be called by its ID.
            </span>
          </div>
          <div className="form-group">
            <label htmlFor="uc-settings">
              Other settings (JSON)
              <span className="label-hint">
                Any other registry field, such as knowledgeIndexName, modelId or enableLlmJudge.
                See the use case fields in the API reference.
              </span>
            </label>
            <textarea id="uc-settings" className="code" rows={10} value={settings} disabled={saving}
              onChange={e => setSettings(e.target.value)} />
          </div>
          <div className="review-actions">
            <button className="btn-primary" onClick={handleSave} disabled={saving || !text.useCaseId}>
              {saving ? 'Saving…' : isNew ? 'Register' : 'Save'}
            </button>
            <button className="btn-secondary" onClick={onCancel} disabled={saving}>
              Cancel
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
