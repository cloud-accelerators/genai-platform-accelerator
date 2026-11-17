import { useState, useEffect } from 'react';
import { getUseCase, createUseCase, updateUseCase, listUseCasesAndDefaults } from '../api';
import { RUNTIMES, type Choice, type Choices, type PipelineStep, type UseCase } from '../types';
import Lookup from './Lookup';
import {
  FIELDS, SECTIONS, apiValue, defaultText, fieldValue, numberProblem, sectionNote,
  type Defaults, type FieldSpec, type FieldValue,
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

type Basics = Record<(typeof BASICS)[number], string>;

/** Everything the form edits. */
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
  /** Who can ask it: every signed-in user, or only members of `groups`. */
  access: 'everyone' | 'groups';
  /** Group names, separated by commas. */
  groups: string;
  /** Whether the record has allowedGroups; a use case registered before it existed hasn't, and is open. */
  accessSaved: boolean;
  /** An agent in the shared container: every tool, or only those in `toolText`. */
  tools: 'every' | 'chosen';
  /** The allowedTools entries chosen, such as gateway:office-hours, separated by commas. */
  toolText: string;
  /** Whether the record has allowedTools; an agent registered before it existed hasn't, and has every tool. */
  toolsSaved: boolean;
}

/** The allowedGroups value that opens a use case to every signed-in user. */
const EVERY_CALLER = '*';
/** The allowedTools value that gives an agent every tool. */
const EVERY_TOOL = '*';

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
    // A new use case starts on named groups, so it's open only when someone chooses that
    access: uc.allowedGroups ? (uc.allowedGroups.includes(EVERY_CALLER) ? 'everyone' : 'groups')
      : (uc.useCaseId ? 'everyone' : 'groups'),
    groups: (uc.allowedGroups ?? []).filter(g => g !== EVERY_CALLER).join(', '),
    accessSaved: Boolean(uc.allowedGroups),
    // A new agent starts with no tools, so it gets one only when someone chooses it
    tools: uc.allowedTools ? (uc.allowedTools.includes(EVERY_TOOL) ? 'every' : 'chosen')
      : (uc.useCaseId ? 'every' : 'chosen'),
    toolText: (uc.allowedTools ?? []).filter(t => t !== EVERY_TOOL).join(', '),
    toolsSaved: Boolean(uc.allowedTools),
  };
}

/** Whether the form's use case is an agent in the shared Strands container, where allowedTools applies. */
function inContainer(form: FormState): boolean {
  return form.basics.runtime === 'strands' && form.agentPlace === 'container';
}

const EMPTY = fromUseCase({});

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
    allowedGroups: form.access === 'everyone' ? [EVERY_CALLER] : tagList(form.groups),
    ...(inContainer(form) && { allowedTools: form.tools === 'every' ? [EVERY_TOOL] : tagList(form.toolText) }),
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
  if (form.access === 'groups' && tagList(form.groups).length === 0) {
    return 'Name at least one group who can ask it, or choose everyone signed in.';
  }
  if (form.access === 'groups' && tagList(form.groups).includes(EVERY_CALLER)) {
    return `"${EVERY_CALLER}" isn't a group name: choose everyone signed in instead.`;
  }
  if (inContainer(form) && form.tools === 'chosen') {
    const entries = tagList(form.toolText);
    if (entries.includes(EVERY_TOOL)) return `"${EVERY_TOOL}" isn't a tool source: choose every tool instead.`;
    const odd = entries.find(t => !/^(gateway|mcp):.+/.test(t));
    if (odd) return `"${odd}" isn't a tool source: use gateway:<target name> or mcp:<server name>.`;
  }
  return null;
}

/** The body to register a new use case: only what's set, so the registry's defaults apply to the rest. */
function createBody(form: FormState): UseCase {
  const body: Record<string, unknown> = {};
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
  body.allowedGroups = chosen.allowedGroups;
  if (chosen.allowedTools) body.allowedTools = chosen.allowedTools;
  return body as UseCase;
}

/**
 * The body to change a use case: only what changed. A setting emptied goes back
 * to the deployment's default (null removes it), and a cleared name to the ID.
 */
function changeBody(id: string, form: FormState, loaded: FormState) {
  const body: Record<string, unknown> = {};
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
  // Saving one registered before allowedGroups existed records who can ask it
  if (!loaded.accessSaved) body.allowedGroups = now.allowedGroups;
  // And for an agent registered before allowedTools existed, which tools it may use
  if (!loaded.toolsSaved && now.allowedTools) body.allowedTools = now.allowedTools;
  return body;
}

/**
 * One setting's input, by its kind. `deployment` is the deployment's default in
 * words, shown where the input is left empty, or null when it isn't known;
 * `deploymentValue` is the same default as the registry stores it.
 */
function Field({ spec, value, deployment, deploymentValue, resources, disabled, onChange }: {
  spec: FieldSpec; value: FieldValue; deployment: string | null; deploymentValue: unknown;
  /** For a setting that names an AWS resource, the resources to choose from by name. */
  resources?: Choice[];
  disabled: boolean;
  onChange: (value: FieldValue) => void;
}) {
  const id = `uc-${spec.key}`;
  const hint = spec.hint && <span className="label-hint">{spec.hint}</span>;
  if (resources) {
    return (
      <div className="form-group">
        <label htmlFor={id}>{spec.label}{hint}</label>
        <Lookup id={id} label={spec.label} value={String(value)} choices={resources} disabled={disabled}
          emptyLabel={deployment || (deploymentValue === '' ? 'None' : 'Deployment default')}
          emptyId={deploymentValue === '' ? undefined : deploymentValue} onChange={onChange} />
      </div>
    );
  }
  if (spec.kind === 'checkbox') {
    return (
      <div className="form-group">
        <label className="choice">
          <input id={id} type="checkbox" checked={value === true} disabled={disabled}
            onChange={e => onChange(e.target.checked)} />
          {spec.label}
        </label>
        {hint}
        {/* A deployment master switch that's off overrides the use case */}
        {deployment === 'Off' && (
          <span className="label-hint warning">
            Off for the whole deployment, so it stays off here until it's turned on again in AppConfig.
          </span>
        )}
      </div>
    );
  }
  // A drop-down's empty choice is the default: it shows the default itself, and the
  // choice that equals it isn't listed again, so each value appears once
  const choices = spec.kind === 'tristate'
    ? [['on', 'On'], ['off', 'Off']]
    : (spec.options ?? []).filter(([v]) => v !== '');
  const defaultChoice = deployment === null ? null
    : spec.kind === 'tristate' ? (deploymentValue ? 'on' : 'off') : String(deploymentValue);
  const options = spec.kind === 'tristate' || spec.options
    ? [['', deployment ?? 'Deployment default'], ...choices.filter(([v]) => v !== defaultChoice)]
    : undefined;
  const shown = options && value === defaultChoice ? '' : String(value);
  const placeholder = deployment ?? spec.placeholder;
  return (
    <div className="form-group">
      <label htmlFor={id}>{spec.label}{hint}</label>
      {options ? (
        <select id={id} value={shown} disabled={disabled} onChange={e => onChange(e.target.value)}>
          {options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select>
      ) : spec.kind === 'textarea' ? (
        <textarea id={id} rows={6} value={String(value)} disabled={disabled} placeholder={placeholder}
          onChange={e => onChange(e.target.value)} />
      ) : (
        <input id={id} type={spec.kind === 'number' ? 'number' : 'text'} value={String(value)} disabled={disabled}
          placeholder={placeholder} min={spec.min} max={spec.max} step={spec.step}
          onChange={e => onChange(e.target.value)} />
      )}
    </div>
  );
}

/**
 * Register a use case, or change one. Every registry setting has its own input,
 * grouped by what it controls; one left empty uses the deployment's default.
 */
export default function UseCaseForm({ useCaseId, onDone, onCancel, showToast }: Props) {
  const isNew = useCaseId === null;
  const [form, setForm] = useState<FormState>(EMPTY);
  // The values as loaded, so an edit sends only what changed
  const [loaded, setLoaded] = useState<FormState>(EMPTY);
  const [stepChoices, setStepChoices] = useState<UseCase[]>([]);
  const [defaults, setDefaults] = useState<Defaults | undefined>();
  const [choices, setChoices] = useState<Choices>({});
  const [loading, setLoading] = useState(!isNew);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    // Any registered use case but a pipeline can be a step; the defaults come with the list
    listUseCasesAndDefaults()
      .then(({ useCases: all, defaults: deployment, choices: resources }) => {
        setStepChoices(all.filter(uc => uc.runtime !== 'pipeline' && uc.useCaseId !== useCaseId));
        setDefaults(deployment);
        setChoices(resources ?? {});
      })
      .catch(() => setStepChoices([]));
    if (isNew) return;
    getUseCase(useCaseId)
      .then(uc => {
        const values = fromUseCase(uc);
        setForm(values);
        setLoaded(values);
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

  const chosenTools = tagList(form.toolText);
  // The deployment's tool sources, and any saved one it no longer has, so it can be unticked
  const toolOptions: Choice[] = [
    ...(choices.toolSources ?? []),
    ...chosenTools.filter(t => !(choices.toolSources ?? []).some(c => c.id === t))
      .map(t => ({ id: t, name: `${t} (not found in this deployment)` })),
  ];

  function toggleTool(id: string) {
    setForm(f => {
      const now = tagList(f.toolText);
      const next = now.includes(id) ? now.filter(t => t !== id) : [...now, id];
      return { ...f, toolText: next.join(', ') };
    });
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
    const issue = problem(form);
    if (issue) {
      showToast(issue, 'error');
      return;
    }
    setSaving(true);
    try {
      if (isNew) {
        const body = createBody(form);
        await createUseCase(body);
        showToast(`${body.useCaseId} registered.`, 'success');
      } else {
        await updateUseCase(useCaseId, changeBody(useCaseId, form, loaded));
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
                The shared Strands container
              </label>
              <label className="choice">
                <input type="radio" name="agent-place" checked={form.agentPlace === 'lambda'} disabled={saving}
                  onChange={() => setForm(f => ({ ...f, agentPlace: 'lambda' }))} />
                Its own agent Lambda
              </label>
              {form.agentPlace === 'lambda' && (choices.agentFunctions ? (
                <Lookup id="uc-agent-function" label="Agent Lambda" value={form.agentFunctionName}
                  choices={choices.agentFunctions} emptyLabel="Choose an agent Lambda…" disabled={saving}
                  onChange={name => setForm(f => ({ ...f, agentFunctionName: name }))} />
              ) : (
                <input aria-label="Agent Lambda function name" value={form.agentFunctionName} disabled={saving}
                  placeholder="genai-accelerator-research-assistant"
                  onChange={e => setForm(f => ({ ...f, agentFunctionName: e.target.value }))} />
              ))}
            </fieldset>
          )}

          {inContainer(form) && (
            <fieldset className="form-group" aria-label="Tools it may use">
              <legend>Tools it may use</legend>
              {!isNew && !form.toolsSaved && (
                <p className="section-note">
                  Registered before agents said which tools they use, so it has every tool. Saving records your
                  choice.
                </p>
              )}
              <label className="choice">
                <input type="radio" name="tools" checked={form.tools === 'every'} disabled={saving}
                  onChange={() => setForm(f => ({ ...f, tools: 'every' }))} />
                Every tool the deployment has, including ones added later
              </label>
              <label className="choice">
                <input type="radio" name="tools" checked={form.tools === 'chosen'} disabled={saving}
                  onChange={() => setForm(f => ({ ...f, tools: 'chosen' }))} />
                Only these
              </label>
              {form.tools === 'chosen' && (choices.toolSources ? (
                <>
                  {toolOptions.map(option => (
                    <label className="choice" key={option.id}>
                      <input type="checkbox" checked={chosenTools.includes(option.id)} disabled={saving}
                        onChange={() => toggleTool(option.id)} />
                      {option.name}{option.description ? ` — ${option.description}` : ''}
                    </label>
                  ))}
                  {toolOptions.length === 0 && (
                    <p className="section-note">The deployment has no Gateway targets or MCP servers.</p>
                  )}
                </>
              ) : (
                <input aria-label="Tools it may use" value={form.toolText} disabled={saving}
                  placeholder="gateway:office-hours, mcp:jira"
                  onChange={e => setForm(f => ({ ...f, toolText: e.target.value }))} />
              ))}
              <p className="section-note">
                The knowledge base search is always available. Choose none for an agent that only answers from its
                documents or the model's own knowledge.
              </p>
            </fieldset>
          )}

          {runtime === 'pipeline' && (
            <fieldset className="form-group">
              <legend>Steps, in order</legend>
              <p className="section-note">
                Each step runs with its own model, instructions, documents, guardrail and limits, as when it's asked
                directly. The judge, review, cache and budget settings below apply to the pipeline's final answer.
              </p>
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

          <h2 className="form-section">Who can ask it</h2>
          <fieldset className="form-group" aria-label="Who can ask it">
            {!isNew && !form.accessSaved && (
              <p className="section-note">
                Registered before use cases said who can ask them, so it's open to everyone signed in. Saving
                records your choice.
              </p>
            )}
            <label className="choice">
              <input type="radio" name="access" checked={form.access === 'everyone'} disabled={saving}
                onChange={() => setForm(f => ({ ...f, access: 'everyone' }))} />
              Everyone signed in
            </label>
            <label className="choice">
              <input type="radio" name="access" checked={form.access === 'groups'} disabled={saving}
                onChange={() => setForm(f => ({ ...f, access: 'groups' }))} />
              Only members of these groups
            </label>
            {form.access === 'groups' && (
              <>
                <input aria-label="Groups who can ask it" value={form.groups} disabled={saving}
                  placeholder="hr-staff, hr-managers"
                  onChange={e => setForm(f => ({ ...f, groups: e.target.value }))} />
                <p className="section-note">
                  Separated by commas. Administrators aren't let in by their role: add yourself to one of these
                  groups to ask it.{runtime === 'pipeline' ? " Callers also need access to every step." : ''}
                </p>
              </>
            )}
          </fieldset>

          {SECTIONS.map(section => {
            const fields = FIELDS.filter(f => f.section === section && (!f.runtimes || f.runtimes.includes(runtime)));
            if (fields.length === 0) return null;
            const note = sectionNote(section, runtime, form.agentPlace === 'lambda');
            return (
              <section key={section}>
                <h2 className="form-section">{section}</h2>
                {note && <p className="section-note">{note}</p>}
                {fields.map(spec => (
                  <Field key={spec.key} spec={spec} value={form.values[spec.key]} disabled={saving}
                    deployment={defaultText(spec, defaults, choices)} deploymentValue={defaults?.[spec.key]}
                    resources={spec.choices && choices[spec.choices]}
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
