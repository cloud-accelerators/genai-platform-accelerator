import { useState, useEffect } from 'react';
import { getUseCase, createUseCase, updateUseCase, listUseCases } from '../api';
import { RUNTIMES, type PipelineStep, type UseCase } from '../types';
import {
  FIELDS, SECTIONS, apiValue, fieldValue, numberProblem, type FieldSpec, type FieldValue,
} from '../useCaseFields';

interface Props {
  /** The use case to change, or null to register a new one. */
  useCaseId: string | null;
  onDone: () => void;
  onCancel: () => void;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

// Laid out by the form itself, apart from the FIELDS table
const BASICS = ['useCaseId', 'displayName', 'description', 'category', 'tags', 'runtime'] as const;
const STRUCTURED = ['suggestedQuestions', 'userFacing', 'strandsAgentFunctionName', 'pipeline'];
// Set by the registry, never sent back
const READ_ONLY = ['active', 'createdAt', 'createdBy', 'createdByName', 'updatedAt', 'updatedBy', 'updatedByName'];
const KNOWN = new Set<string>([...BASICS, ...STRUCTURED, ...READ_ONLY, ...FIELDS.map(f => f.key)]);

type Basics = Record<(typeof BASICS)[number], string>;

/** Everything the form edits, apart from the advanced JSON. */
interface FormState {
  basics: Basics;
  values: Record<string, FieldValue>;
  /** Suggested questions, one per line. */
  questions: string;
  userFacing: boolean;
  /** strands: where the agent runs. */
  agentPlace: 'container' | 'lambda';
  agentFunctionName: string;
  steps: PipelineStep[];
}

function fromUseCase(uc: Partial<UseCase>): FormState {
  return {
    basics: {
      useCaseId: uc.useCaseId ?? '',
      displayName: uc.displayName ?? '',
      description: uc.description ?? '',
      category: uc.category ?? '',
      tags: (uc.tags ?? []).join(', '),
      runtime: uc.runtime ?? 'simple-rag',
    },
    values: Object.fromEntries(FIELDS.map(f => [f.key, fieldValue(f, uc)])),
    questions: (uc.suggestedQuestions ?? []).join('\n'),
    userFacing: uc.userFacing !== false,
    agentPlace: uc.strandsAgentFunctionName ? 'lambda' : 'container',
    agentFunctionName: uc.strandsAgentFunctionName ?? '',
    steps: (uc.pipeline ?? []).map(s => ({ ...s })),
  };
}

const EMPTY = fromUseCase({});

function otherSettings(useCase: UseCase): Record<string, unknown> {
  return Object.fromEntries(Object.entries(useCase).filter(([k]) => !KNOWN.has(k)));
}

function tagList(text: string): string[] {
  return text.split(',').map(t => t.trim()).filter(Boolean);
}

/** The structured settings as the registry stores them, for the use case's runtime. */
function structured(form: FormState): Record<string, unknown> {
  return {
    suggestedQuestions: form.questions.split('\n').map(q => q.trim()).filter(Boolean),
    userFacing: form.userFacing,
    ...(form.basics.runtime === 'strands' && {
      strandsAgentFunctionName: form.agentPlace === 'lambda' ? form.agentFunctionName.trim() : '',
    }),
    ...(form.basics.runtime === 'pipeline' && { pipeline: form.steps }),
  };
}

/** A problem with the form to fix before saving, or null. */
function problem(form: FormState): string | null {
  for (const spec of FIELDS) {
    const issue = numberProblem(spec, form.values[spec.key]);
    if (issue) return issue;
  }
  if (form.basics.runtime === 'strands' && form.agentPlace === 'lambda' && !form.agentFunctionName.trim()) {
    return "Enter the agent Lambda's function name, or choose the shared container.";
  }
  if (form.basics.runtime === 'pipeline') {
    if (form.steps.length === 0) return 'A pipeline needs at least one step.';
    if (form.steps.some(s => !s.stepId.trim() || !s.useCaseId)) return 'Every step needs a step ID and a use case.';
  }
  if (form.questions.split('\n').filter(q => q.trim()).length > 4) return 'Give at most 4 suggested questions.';
  return null;
}

/** The body to register a new use case: only what's set, so the registry's defaults apply to the rest. */
function createBody(form: FormState, extra: Record<string, unknown>): UseCase {
  const body: Record<string, unknown> = { ...extra };
  const { tags, ...text } = form.basics;
  for (const [key, value] of Object.entries(text)) if (value.trim() !== '') body[key] = value;
  if (tagList(tags).length) body.tags = tagList(tags);
  for (const spec of FIELDS) {
    const value = apiValue(spec, form.values[spec.key]);
    if (value !== undefined && !(spec.kind === 'checkbox' && value === spec.defaultOn)) body[spec.key] = value;
  }
  const chosen = structured(form);
  if ((chosen.suggestedQuestions as string[]).length) body.suggestedQuestions = chosen.suggestedQuestions;
  if (chosen.userFacing === false) body.userFacing = false;
  if (chosen.strandsAgentFunctionName) body.strandsAgentFunctionName = chosen.strandsAgentFunctionName;
  if (chosen.pipeline) body.pipeline = chosen.pipeline;
  return body as UseCase;
}

/**
 * The body to change a use case: only what changed. A setting emptied goes back
 * to the deployment's default (null removes it), and a cleared name to the ID.
 */
function changeBody(id: string, form: FormState, loaded: FormState, extra: Record<string, unknown>) {
  const body: Record<string, unknown> = { ...extra };
  for (const key of ['displayName', 'description', 'category', 'runtime'] as const) {
    if (form.basics[key] !== loaded.basics[key]) {
      body[key] = key === 'displayName' && form.basics[key].trim() === '' ? id : form.basics[key];
    }
  }
  if (form.basics.tags !== loaded.basics.tags) body.tags = tagList(form.basics.tags);
  for (const spec of FIELDS) {
    const now = apiValue(spec, form.values[spec.key]);
    const before = apiValue(spec, loaded.values[spec.key]);
    if (JSON.stringify(now) !== JSON.stringify(before)) body[spec.key] = now === undefined ? null : now;
  }
  const now = structured(form);
  const before = structured(loaded);
  for (const [key, value] of Object.entries(now)) {
    if (JSON.stringify(value) !== JSON.stringify(before[key])) body[key] = value;
  }
  return body;
}

/** One setting's input, by its kind. */
function Field({ spec, value, disabled, onChange }: {
  spec: FieldSpec; value: FieldValue; disabled: boolean; onChange: (value: FieldValue) => void;
}) {
  const id = `uc-${spec.key}`;
  const hint = spec.hint && <span className="label-hint">{spec.hint}</span>;
  if (spec.kind === 'checkbox') {
    return (
      <div className="form-group">
        <label className="choice">
          <input id={id} type="checkbox" checked={value === true} disabled={disabled}
            onChange={e => onChange(e.target.checked)} />
          {spec.label}
        </label>
        {hint}
      </div>
    );
  }
  const options = spec.kind === 'tristate'
    ? [['', 'Deployment default'], ['on', 'On'], ['off', 'Off']]
    : spec.options;
  return (
    <div className="form-group">
      <label htmlFor={id}>{spec.label}{hint}</label>
      {options ? (
        <select id={id} value={String(value)} disabled={disabled} onChange={e => onChange(e.target.value)}>
          {options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select>
      ) : spec.kind === 'textarea' ? (
        <textarea id={id} rows={6} value={String(value)} disabled={disabled} placeholder={spec.placeholder}
          onChange={e => onChange(e.target.value)} />
      ) : (
        <input id={id} type={spec.kind === 'number' ? 'number' : 'text'} value={String(value)} disabled={disabled}
          placeholder={spec.placeholder} min={spec.min} max={spec.max} step={spec.step}
          onChange={e => onChange(e.target.value)} />
      )}
    </div>
  );
}

/**
 * Register a use case, or change one. Every registry setting has its own input,
 * grouped by what it controls; one left empty uses the deployment's default.
 * Any field the form doesn't know is kept in the advanced JSON.
 */
export default function UseCaseForm({ useCaseId, onDone, onCancel, showToast }: Props) {
  const isNew = useCaseId === null;
  const [form, setForm] = useState<FormState>(EMPTY);
  // The values as loaded, so an edit sends only what changed
  const [loaded, setLoaded] = useState<FormState>(EMPTY);
  const [advanced, setAdvanced] = useState('{}');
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
        setAdvanced(JSON.stringify(otherSettings(uc), null, 2));
      })
      .catch(err => {
        showToast(`Failed to load ${useCaseId}: ${err instanceof Error ? err.message : String(err)}`, 'error');
        onCancel();
      })
      .finally(() => setLoading(false));
  }, [useCaseId]); // eslint-disable-line react-hooks/exhaustive-deps

  function setBasic(name: keyof Basics, value: string) {
    setForm(f => ({ ...f, basics: { ...f.basics, [name]: value } }));
  }

  function setValue(key: string, value: FieldValue) {
    setForm(f => ({ ...f, values: { ...f.values, [key]: value } }));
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
      extra = JSON.parse(advanced || '{}') as Record<string, unknown>;
      if (typeof extra !== 'object' || extra === null || Array.isArray(extra)) throw new Error();
    } catch {
      showToast('Advanced settings must be a JSON object, such as {"someField": "value"}.', 'error');
      return;
    }
    const issue = problem(form);
    if (issue) {
      showToast(issue, 'error');
      return;
    }
    setSaving(true);
    try {
      if (isNew) {
        const body = createBody(form, extra);
        await createUseCase(body);
        showToast(`${body.useCaseId} registered.`, 'success');
      } else {
        await updateUseCase(useCaseId, changeBody(useCaseId, form, loaded, extra));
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

  const { basics } = form;
  const runtime = basics.runtime as UseCase['runtime'];

  return (
    <div className="screen" id="screen-use-case-form">
      <div className="page-container">
        <button className="btn-ghost back-btn" onClick={onCancel}>
          ← Back to use cases
        </button>
        <h1 className="page-title">{isNew ? 'Register a use case' : `Edit ${useCaseId}`}</h1>

        <div className="review-panel form-panel">
          <h2 className="form-section">Basics</h2>
          <div className="form-group">
            <label htmlFor="uc-id">
              Use case ID
              <span className="label-hint">3–63 lowercase letters, numbers or hyphens. Can't be changed later.</span>
            </label>
            <input id="uc-id" value={basics.useCaseId} disabled={!isNew || saving}
              onChange={e => setBasic('useCaseId', e.target.value)} placeholder="hr-assistant" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-name">Display name</label>
            <input id="uc-name" value={basics.displayName} disabled={saving}
              onChange={e => setBasic('displayName', e.target.value)} placeholder="The use case ID" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-description">
              Description
              <span className="label-hint">Chat apps show it when a conversation starts</span>
            </label>
            <input id="uc-description" value={basics.description} disabled={saving}
              onChange={e => setBasic('description', e.target.value)} />
          </div>
          <div className="form-group">
            <label htmlFor="uc-category">Category</label>
            <input id="uc-category" value={basics.category} disabled={saving}
              onChange={e => setBasic('category', e.target.value)} placeholder="HR" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-tags">Tags<span className="label-hint">Separated by commas</span></label>
            <input id="uc-tags" value={basics.tags} disabled={saving}
              onChange={e => setBasic('tags', e.target.value)} placeholder="hr, policies" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-runtime">
              Runtime
              <span className="label-hint">
                simple-rag answers from documents; strands is an agent that can use tools; pipeline runs other use
                cases in order
              </span>
            </label>
            <select id="uc-runtime" value={basics.runtime} disabled={saving}
              onChange={e => setBasic('runtime', e.target.value)}>
              {RUNTIMES.map(r => <option key={r} value={r}>{r}</option>)}
            </select>
          </div>

          {runtime === 'strands' && (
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

          {runtime === 'pipeline' && (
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

          {SECTIONS.map(section => {
            const fields = FIELDS.filter(f => f.section === section && (!f.runtimes || f.runtimes.includes(runtime)));
            if (fields.length === 0) return null;
            return (
              <section key={section}>
                <h2 className="form-section">{section}</h2>
                {fields.map(spec => (
                  <Field key={spec.key} spec={spec} value={form.values[spec.key]} disabled={saving}
                    onChange={value => setValue(spec.key, value)} />
                ))}
              </section>
            );
          })}

          <h2 className="form-section">Chat apps</h2>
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

          <details className="form-advanced" open={advanced.trim() !== '{}'}>
            <summary>Advanced: other settings (JSON)</summary>
            <div className="form-group">
              <label htmlFor="uc-advanced">
                Other settings (JSON)
                <span className="label-hint">
                  Registry fields this form has no input for, such as ones added in a later version. Usually empty.
                </span>
              </label>
              <textarea id="uc-advanced" className="code" rows={6} value={advanced} disabled={saving}
                onChange={e => setAdvanced(e.target.value)} />
            </div>
          </details>

          <div className="review-actions">
            <button className="btn-primary" onClick={handleSave} disabled={saving || !basics.useCaseId}>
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
