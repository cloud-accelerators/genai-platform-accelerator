import { useState, useEffect, type ReactNode } from 'react';
import {
  getUseCase, createUseCase, updateUseCase, listUseCasesAndDefaults, listDocuments, getGoldenDataset,
} from '../api';
import { RUNTIMES, type Choice, type Choices, type PipelineStep, type ToolSource, type UseCase } from '../types';
import Lookup from './Lookup';
import {
  FIELDS, SECTIONS, STANDARD_MODELS, apiValue, defaultText, fieldValue, inheritedText, isSetHere, isShown, numberProblem, overMaximumWarning, sectionNote,
  type Defaults, type FieldSpec, type FieldValue,
} from '../useCaseFields';

interface Props {
  /** The use case to change, or null to register a new one. */
  useCaseId: string | null;
  /** For a new use case: the registered one to start from, whose settings are copied. */
  copyFrom?: string | null;
  /** Called after a save, with the use case's ID. */
  onDone: (useCaseId: string) => void;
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
    // A new agent starts with no tools, so it gets one only when someone chooses it.
    // A managed agent without allowedTools has none; it never had every tool.
    tools: uc.allowedTools ? (uc.allowedTools.includes(EVERY_TOOL) ? 'every' : 'chosen')
      : (uc.useCaseId && uc.runtime !== 'managed-agent' ? 'every' : 'chosen'),
    toolText: (uc.allowedTools ?? []).filter(t => t !== EVERY_TOOL).join(', '),
    toolsSaved: Boolean(uc.allowedTools) || uc.runtime === 'managed-agent',
  };
}

/** Whether the form's use case is an agent in the shared Strands container. */
function inContainer(form: FormState): boolean {
  return form.basics.runtime === 'strands' && form.agentPlace === 'container';
}

/** Whether allowedTools applies: an agent in the shared container, or a managed agent (Gateway tools only). */
function takesTools(form: FormState): boolean {
  return inContainer(form) || form.basics.runtime === 'managed-agent';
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
    ...(takesTools(form) && { allowedTools: form.tools === 'every' ? [EVERY_TOOL] : tagList(form.toolText) }),
  };
}

/** A problem to fix before saving, and the ID of the input it's about, if there is one. */
interface Issue {
  message: string;
  target?: string;
}

/** A use case already using this ID, if any. */
function holder(id: string, existing: UseCase[]): UseCase | undefined {
  return id ? existing.find(uc => uc.useCaseId === id) : undefined;
}

/** Why a new use case can't take this ID: one registered, or one being deleted, has it. */
function idTaken(id: string, existing: UseCase[]): string | null {
  const found = holder(id, existing);
  if (!found) return null;
  if (found.active !== false) return `${id} is already registered: choose another ID.`;
  if (found.deletionId) return `${id} is being deleted: wait for the deletion to finish, or choose another ID.`;
  return null;
}

/**
 * A note under a new use case's ID when a deregistered use case has it: registering
 * would bring back that one's documents, reviewed answers and conversations.
 */
function idNote(id: string, existing: UseCase[]) {
  const found = holder(id, existing);
  if (!found || found.active !== false || found.deletionId) return null;
  return (
    <span className="label-hint warning" role="note">
      {id} is deregistered. Registering it here brings back its documents, reviewed answers, conversations and
      cached answers, with these settings; a different index or vector store finds its documents only once
      they're ingested again. To bring it back as it was, re-register it from the Deregistered list; to start
      empty, delete it permanently there first.
    </span>
  );
}

/**
 * A problem with the form to fix before saving, or null. For a change, `saved` is the
 * form as it was loaded: a saved number above its maximum can be kept.
 */
function problem(form: FormState, existing: UseCase[] = [], saved?: FormState): Issue | null {
  if (!form.basics.useCaseId.trim()) return { message: 'Enter a use case ID.', target: 'uc-id' };
  const taken = idTaken(form.basics.useCaseId.trim(), existing);
  if (taken) return { message: taken, target: 'uc-id' };
  for (const spec of FIELDS) {
    const value = form.values[spec.key];
    if (saved && overMaximumWarning(spec, value, saved.values[spec.key])) continue;
    const issue = numberProblem(spec, value);
    if (issue) return { message: issue, target: `uc-${spec.key}` };
  }
  const modelSpec = FIELDS.find(f => f.key === 'modelId');
  if (modelSpec && isShown(modelSpec, form.basics.runtime as UseCase['runtime'], form.values, undefined)
      && !String(form.values.modelId ?? '').trim()) {
    return { message: 'Choose a model, or tick Use the default models.', target: 'uc-modelId' };
  }
  if (form.basics.runtime === 'strands' && form.agentPlace === 'lambda' && !form.agentFunctionName.trim()) {
    return { message: "Choose the agent's Lambda, or the shared container.", target: 'uc-agent-function' };
  }
  if (form.basics.runtime === 'pipeline') {
    if (form.steps.length === 0) return { message: 'A pipeline needs at least one step.', target: 'uc-add-step' };
    if (form.steps.some(s => !s.stepId.trim() || !s.useCaseId)) {
      return { message: 'Every step needs a step ID and a use case.', target: 'uc-add-step' };
    }
  }
  if (form.questions.split('\n').filter(q => q.trim()).length > 4) {
    return { message: 'Give at most 4 suggested questions.', target: 'uc-questions' };
  }
  if (form.access === 'groups' && tagList(form.groups).length === 0) {
    return { message: 'Name at least one allowed group, or choose All signed-in users.', target: 'uc-groups' };
  }
  if (form.access === 'groups' && tagList(form.groups).includes(EVERY_CALLER)) {
    return { message: `"${EVERY_CALLER}" isn't a group name: choose All signed-in users instead.`, target: 'uc-groups' };
  }
  if (takesTools(form) && form.tools === 'chosen') {
    const entries = tagList(form.toolText);
    if (entries.includes(EVERY_TOOL)) {
      return { message: `"${EVERY_TOOL}" isn't a tool source: choose All tools instead.`, target: 'uc-tools' };
    }
    if (form.basics.runtime === 'managed-agent') {
      const odd = entries.find(t => !/^gateway:.+/.test(t));
      if (odd) {
        return { message: `"${odd}" isn't a Gateway target: a managed agent can use gateway:<target name> only.`,
          target: 'uc-tools' };
      }
    }
    const odd = entries.find(t => !/^(gateway|mcp):.+/.test(t));
    if (odd) {
      return { message: `"${odd}" isn't a tool source: use gateway:<target name> or mcp:<server name>.`,
        target: 'uc-tools' };
    }
  }
  return null;
}

/** The input a registry refusal is about, when it starts with a setting's name. */
function refusalTarget(message: string): string | undefined {
  const key = message.match(/^(\w+)/)?.[1];
  if (key && FIELDS.some(f => f.key === key)) return `uc-${key}`;
  const own: Record<string, string> = {
    useCaseId: 'uc-id', allowedGroups: 'uc-groups', allowedTools: 'uc-tools', pipeline: 'uc-add-step',
    suggestedQuestions: 'uc-questions', strandsAgentFunctionName: 'uc-agent-function',
  };
  return key ? own[key] : undefined;
}

/** A problem shown under the input it's about. */
function FieldError({ issue, id }: { issue: Issue | null; id: string }) {
  return issue?.target === id ? <span className="field-error" role="alert">{issue.message}</span> : null;
}

/**
 * The settings as they're saved: with Use the default models ticked, the use
 * case sets no model of its own, whatever the hidden model inputs hold.
 */
function savedValues(form: FormState): Record<string, FieldValue> {
  return form.values[STANDARD_MODELS] === true ? { ...form.values, modelId: '', fallbackModelId: '' } : form.values;
}

/** The body to register a new use case: only what's set, so the registry's defaults apply to the rest. */
function createBody(form: FormState): UseCase {
  const body: Record<string, unknown> = {};
  const { tags, ...text } = form.basics;
  for (const [key, value] of Object.entries(text)) if (value.trim() !== '') body[key] = value;
  if (tagList(tags).length) body.tags = tagList(tags);
  const values = savedValues(form);
  for (const spec of FIELDS) {
    if (spec.formOnly) continue;
    const value = apiValue(spec, values[spec.key]);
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
  const values = savedValues(form);
  const loadedValues = savedValues(loaded);
  for (const spec of FIELDS) {
    if (spec.formOnly) continue;
    const now = apiValue(spec, values[spec.key]);
    const before = apiValue(spec, loadedValues[spec.key]);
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
 * One setting's input, by its kind. `deployment` is the deployment's value in
 * words, shown when the use case doesn't set it, or null when it isn't known;
 * `deploymentValue` is the same value as the registry stores it.
 */
function Field({ spec, value, deployment, deploymentValue, resources, closed, disabled, error, note, warning,
  emptyLabel, missingLabel, onChange }: {
  spec: FieldSpec; value: FieldValue; deployment: string | null; deploymentValue: unknown;
  /** Shown under a checkbox, such as the models it stands for. */
  note?: string | null;
  /** Shown under a drop-down, such as a prompt router that can't be used. */
  warning?: string | null;
  /** For a drop-down, the empty choice's text, in place of the deployment's value. */
  emptyLabel?: string;
  /** For a drop-down, how a stored value that isn't listed is marked, in place of "not found". */
  missingLabel?: string;
  /** For a setting that names an AWS resource, the resources to choose from by name. */
  resources?: Choice[];
  /** The resources are every value the registry accepts, so no other ID can be typed. */
  closed?: boolean;
  disabled: boolean;
  error: Issue | null;
  onChange: (value: FieldValue) => void;
}) {
  const id = `uc-${spec.key}`;
  const hint = spec.hint && <span className="label-hint">{spec.hint}</span>;
  // A setting the deployment has a value for can go back to it; others are just emptied
  const inherits = deployment !== null && spec.kind !== 'checkbox';
  const reset = inherits && isSetHere(spec, value) && (
    <button type="button" className="link-btn" disabled={disabled} onClick={() => onChange('')}>
      Reset to {deployment || 'none'}
    </button>
  );
  if (resources) {
    return (
      <div className="form-group">
        <label htmlFor={id}>{spec.label}{hint}</label>
        <Lookup id={id} label={spec.label} value={String(value)} choices={resources} disabled={disabled}
          emptyLabel={emptyLabel ?? (spec.choices === 'prompts' ? 'None'
            // A model left empty is the deployment's default model: say so, as the list would otherwise read
            // as just one more model (the one exception to showing inherited values plainly)
            : spec.choices === 'models' || spec.choices === 'rerankModels'
              ? `${inheritedText(deployment)} (default)` : inheritedText(deployment))}
          emptyId={deploymentValue === '' ? undefined : deploymentValue} closed={closed}
          missingLabel={missingLabel} onChange={onChange} />
        {warning && <span className="label-hint warning">{warning}</span>}
        {reset}
        <FieldError issue={error} id={id} />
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
        {note && <span className="label-hint">{note}</span>}
        {/* A deployment master switch that's off overrides the use case */}
        {deployment === 'Off' && (
          <span className="label-hint warning">
            Off for the whole deployment, so off here too until turned on again in AppConfig.
          </span>
        )}
      </div>
    );
  }
  // A drop-down's empty choice is the deployment's value: it's labelled as such, and the
  // choice that equals it isn't listed again, so each value appears once
  const choices = spec.kind === 'tristate'
    ? [['on', 'On'], ['off', 'Off']]
    : (spec.options ?? []);
  const defaultChoice = deployment === null ? null
    : spec.kind === 'tristate' ? (deploymentValue ? 'on' : 'off') : String(deploymentValue);
  const options = spec.kind === 'tristate' || spec.options
    ? [['', inheritedText(deployment)], ...choices.filter(([v]) => v !== defaultChoice)]
    : undefined;
  const shown = options && value === defaultChoice ? '' : String(value);
  // Only a setting the deployment has a value for shows it; the others' hints say what applies
  const placeholder = spec.kind === 'number' || (spec.choices && spec.choices !== 'prompts')
    ? inheritedText(deployment) : undefined;
  return (
    <div className="form-group">
      <label htmlFor={id}>{spec.label}{hint}</label>
      {options ? (
        <select id={id} value={shown} disabled={disabled} onChange={e => onChange(e.target.value)}>
          {options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select>
      ) : spec.kind === 'textarea' ? (
        <textarea id={id} rows={6} value={String(value)} disabled={disabled}
          onChange={e => onChange(e.target.value)} />
      ) : (
        <input id={id} type={spec.kind === 'number' ? 'number' : 'text'} value={String(value)} disabled={disabled}
          placeholder={placeholder} min={spec.min} max={spec.max} step={spec.step}
          onChange={e => onChange(e.target.value)} />
      )}
      {warning && <span className="label-hint warning">{warning}</span>}
      {reset}
      <FieldError issue={error} id={id} />
    </div>
  );
}

/** A part of the form that folds away, with what it sets in its heading. */
function FormSection({ id, title, summary, open, onToggle, children }: {
  id: string; title: string; summary?: string; open: boolean; onToggle: () => void; children: ReactNode;
}) {
  return (
    <section id={id} className="form-fold">
      <h2 className="form-section">
        <button type="button" className="fold-btn" aria-expanded={open} aria-controls={`${id}-body`}
          onClick={onToggle}>
          <span className="fold-arrow" aria-hidden="true">{open ? '▾' : '▸'}</span>
          {title}
        </button>
        {summary && <span className="fold-summary">{summary}</span>}
      </h2>
      <div id={`${id}-body`} hidden={!open}>{children}</div>
    </section>
  );
}

/** The ID of a form section's element, from its title. */
const sectionId = (title: string) => `sec-${title.toLowerCase().replace(/[^a-z]+/g, '-')}`;

/**
 * Register a use case, or change one. Every registry setting has its own input,
 * grouped into sections that fold away; one left empty uses the deployment's
 * value, and a setting that has no effect, such as the cache match with the
 * cache off, is hidden.
 */
export default function UseCaseForm({ useCaseId, copyFrom = null, onDone, onCancel, showToast }: Props) {
  const isNew = useCaseId === null;
  const [form, setForm] = useState<FormState>(EMPTY);
  // The values as loaded, so an edit sends only what changed and leaving can warn of unsaved changes
  const [loaded, setLoaded] = useState<FormState>(EMPTY);
  const [stepChoices, setStepChoices] = useState<UseCase[]>([]);
  // Every registered or deregistered use case, so a new one's ID can be checked against them
  const [existing, setExisting] = useState<UseCase[]>([]);
  // The use case's own documents (its Documents page), which move with it to another index
  const [ownDocuments, setOwnDocuments] = useState<{ count: number; more: boolean } | null>(null);
  const [hasDataset, setHasDataset] = useState(false);
  const [defaults, setDefaults] = useState<Defaults | undefined>();
  const [choices, setChoices] = useState<Choices>({});
  const [loading, setLoading] = useState(!isNew || copyFrom !== null);
  const [saving, setSaving] = useState(false);
  const [issue, setIssue] = useState<Issue | null>(null);
  // Sections folded away by the user, or opened; unset ones follow initiallyOpen
  const [folds, setFolds] = useState<Record<string, boolean>>({});

  useEffect(() => {
    // Any registered use case but a pipeline can be a step; the defaults come with the list.
    // A new use case also gets the deregistered ones, to check its ID against.
    listUseCasesAndDefaults(isNew)
      .then(({ useCases: all, defaults: deployment, choices: resources }) => {
        setExisting(all);
        setStepChoices(all.filter(uc => uc.active !== false && uc.runtime !== 'pipeline'
          && uc.useCaseId !== useCaseId));
        setDefaults(deployment);
        setChoices(resources ?? {});
      })
      .catch(() => setStepChoices([]));
    // What moves with a change of index: the use case's own documents, and whether a golden dataset asks about them
    if (useCaseId !== null) {
      listDocuments(useCaseId)
        .then(page => setOwnDocuments({ count: page.documents.length, more: Boolean(page.nextToken) }))
        .catch(() => setOwnDocuments(null));
      getGoldenDataset(useCaseId)
        .then(view => setHasDataset(Boolean(view.dataset)))
        .catch(() => setHasDataset(false));
    }
    const source = useCaseId ?? copyFrom;
    if (source === null) return;
    getUseCase(source)
      .then(uc => {
        const values = fromUseCase(uc);
        if (isNew) {
          // A copy: a new ID to fill in, and what it can ask and use recorded as copied
          setForm({ ...values, basics: { ...values.basics, useCaseId: '', displayName: '' } });
        } else {
          setForm(values);
          setLoaded(values);
        }
      })
      .catch(err => {
        showToast(`Failed to load ${source}: ${err instanceof Error ? err.message : String(err)}`, 'error');
        onCancel();
      })
      .finally(() => setLoading(false));
  }, [useCaseId, copyFrom]); // eslint-disable-line react-hooks/exhaustive-deps

  const dirty = JSON.stringify(form) !== JSON.stringify(loaded);

  // Closing or reloading the tab with unsaved changes asks first
  useEffect(() => {
    if (!dirty || saving) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty, saving]);

  function leave() {
    if (dirty && !window.confirm('Leave without saving? Your changes will be lost.')) return;
    onCancel();
  }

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
  const managed = form.basics.runtime === 'managed-agent';
  // A managed agent can use Gateway targets only, including MCP servers added to the Gateway as targets
  const sources = (choices.toolSources ?? []).filter(c => !managed || c.id.startsWith('gateway:'));
  // The deployment's tool sources, and any saved one it no longer has, so it can be unticked
  const toolOptions: ToolSource[] = [
    ...sources,
    ...chosenTools.filter(t => !sources.some(c => c.id === t))
      .map(t => ({ id: t, name: `${t} (not found in this deployment)` })),
  ];
  const toolSummary = form.tools === 'every' ? 'all tools'
    : `${chosenTools.length || 'no'} tool source${chosenTools.length === 1 ? '' : 's'}`;

  const toolsFieldset = (
    <fieldset className="form-group" aria-label="Tools">
      <legend>Tools</legend>
      <p className="section-note">
        Document search is always included. Choose any other tools below.
        {managed && ' Managed agents reach MCP servers through the Gateway, as its targets.'}
      </p>
      {!isNew && !form.toolsSaved && !managed && (
        <p className="section-note">
          Registered before tools were recorded, so all tools are available. Saving records the choice.
        </p>
      )}
      <label className="choice">
        <input type="radio" name="tools" checked={form.tools === 'every'} disabled={saving}
          onChange={() => setForm(f => ({ ...f, tools: 'every' }))} />
        {managed ? 'All Gateway tools' : 'All tools'} (including ones added later)
      </label>
      <label className="choice">
        <input type="radio" name="tools" checked={form.tools === 'chosen'} disabled={saving}
          onChange={() => setForm(f => ({ ...f, tools: 'chosen' }))} />
        Selected tools
      </label>
      {form.tools === 'chosen' && (choices.toolSources ? (
        <>
          {toolOptions.map(option => (
            <label className="choice tool-source" key={option.id}>
              <input type="checkbox" checked={chosenTools.includes(option.id)} disabled={saving}
                onChange={() => toggleTool(option.id)} />
              <span>
                {option.name}
                {option.description && <span className="tool-detail">{option.description}</span>}
                <ToolSourceDetail source={option} />
              </span>
            </label>
          ))}
          {toolOptions.length === 0 && (
            <p className="section-note">
              {managed ? 'The deployment has no Gateway targets.' : 'The deployment has no Gateway targets or MCP servers.'}
            </p>
          )}
        </>
      ) : (
        <>
          <input id="uc-tools" aria-label="Tools" value={form.toolText} disabled={saving}
            onChange={e => setForm(f => ({ ...f, toolText: e.target.value }))} />
          <p className="section-note">
            Separated by commas, such as gateway:office-hours{managed ? '' : ', mcp:jira'}
          </p>
        </>
      ))}
      <FieldError issue={issue} id="uc-tools" />
    </fieldset>
  );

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

  const runtime = form.basics.runtime as UseCase['runtime'];
  // The deployment's models, by name, as Use the default models stands for them
  const modelText = (key: string) => {
    const spec = FIELDS.find(f => f.key === key);
    return spec ? defaultText(spec, defaults, choices) : null;
  };
  const standardModels = modelText('modelId')
    && [modelText('modelId'), modelText('fallbackModelId')].filter(Boolean).join(', falling back to ');

  // A prompt router is only ever a simple-rag use case's model, never its fallback (ADR-016)
  // The index: its own (named after the ID), another use case's on the same vector store, or a new name
  const ownIndex = (isNew ? form.basics.useCaseId : useCaseId) || '';
  const backendOf = (values: Record<string, unknown>) =>
    String(values.vectorStoreBackend || defaults?.vectorStoreBackend || '');
  const indexChoices = (): Choice[] => {
    const users = new Map<string, string[]>();
    for (const uc of existing) {
      if (uc.useCaseId === ownIndex || uc.active === false || backendOf(uc) !== backendOf(form.values)) continue;
      const index = String(uc.knowledgeIndexName || uc.useCaseId);
      if (index === ownIndex) continue;
      users.set(index, [...(users.get(index) ?? []), String(uc.displayName || uc.useCaseId)]);
    }
    const listed: Choice[] = [...users].sort(([a], [b]) => a.localeCompare(b))
      // Just the name: the Documents page's Shared index tag says who searches it
      .map(([index]) => ({ id: index, name: index }));
    // A named index no other use case uses yet, such as one typed earlier
    const saved = String(loaded.values.knowledgeIndexName ?? '');
    if (saved && saved !== ownIndex && !users.has(saved)) listed.unshift({ id: saved, name: saved });
    return listed;
  };
  const resourcesFor = (spec: FieldSpec): Choice[] | undefined => {
    if (spec.key === 'knowledgeIndexName') return indexChoices();
    // Settings name guardrails, models, prompts and functions; tool sources have their own section
    const listed = spec.choices && (choices[spec.choices] as Choice[] | undefined);
    if (spec.key !== 'modelId' || !listed || runtime !== 'simple-rag') return listed;
    return [...(choices.promptRouters ?? []), ...listed];
  };
  // Saving another index or vector store moves the use case's documents (knowledge-index Lambda)
  const indexChanged = (key: string) => !isNew && String(form.values[key] ?? '') !== String(loaded.values[key] ?? '');
  const moveNote = 'Saving moves only this use case\'s own documents (those on its Documents page) and reviewed '
    + 'answers to the chosen index, indexed again there within a few minutes; the old index is deleted if no other use '
    + 'case uses it. Documents other use cases uploaded stay with them, so Own index starts empty when this use case '
    + 'has none of its own: upload them on its Documents page after saving.'
    + (hasDataset ? ' The golden dataset still asks about the documents searched until now: upload documents or '
      + 'update the dataset before the nightly evaluation, or the scores drop.' : '');
  // What Own index holds: the use case's own documents, so none means an empty index
  const ownDocumentsText = ownDocuments === null ? ''
    : ownDocuments.count === 0 ? ', no documents yet'
    : `, ${ownDocuments.count}${ownDocuments.more ? '+' : ''} document${ownDocuments.count === 1 && !ownDocuments.more ? '' : 's'}`;
  const chosenModel = String(form.values.modelId ?? '');
  const routerWarning = chosenModel.startsWith('prompt-router:')
    && !(runtime === 'simple-rag' && (choices.promptRouters ?? []).some(r => r.id === chosenModel))
    ? `This prompt router can't be used: ${runtime === 'simple-rag'
        ? "it isn't configured in this deployment, or is switched off"
        : 'only simple-rag use cases route'}. Questions are answered with ${
        String(form.values.fallbackModelId ?? '') || modelText('modelId') || 'the default model'} instead.`
    : null;

  // The settings sections, each with only the settings that apply now
  const settingSections = SECTIONS.map(section => {
    const fields = FIELDS.filter(f => f.section === section && isShown(f, runtime, form.values, defaults));
    const setHere = fields.filter(f => isSetHere(f, form.values[f.key])).length;
    return { section, fields, setHere };
  }).filter(s => s.fields.length > 0);

  // Every section in order, for the jump links, and whether it starts open
  const sections: { title: string; initiallyOpen: boolean }[] = [
    { title: 'General', initiallyOpen: true },
    { title: 'Access', initiallyOpen: true },
    ...(runtime === 'strands' ? [{ title: 'Agent', initiallyOpen: true }] : []),
    ...(runtime === 'pipeline' ? [{ title: 'Pipeline steps', initiallyOpen: true }] : []),
    ...settingSections.map(({ section, setHere }) => ({
      title: section as string,
      // Open where the use case sets something, and the instructions for a new one
      initiallyOpen: setHere > 0 || (isNew && section === 'Prompt'),
    })),
    { title: 'Chat app display', initiallyOpen: form.questions.trim() !== '' || !form.userFacing },
  ];
  const isOpen = (title: string) => folds[title] ?? sections.find(x => x.title === title)?.initiallyOpen ?? true;
  const toggle = (title: string) => setFolds(f => ({ ...f, [title]: !isOpen(title) }));

  function jumpTo(title: string) {
    setFolds(f => ({ ...f, [title]: true }));
    setTimeout(() => document.getElementById(sectionId(title))?.scrollIntoView?.({ behavior: 'smooth' }));
  }

  function setAll(open: boolean) {
    setFolds(Object.fromEntries(sections.map(x => [x.title, open])));
  }

  /** Show a problem: under its input, in the save bar, with its section open and the input in view. */
  function showIssue(found: Issue) {
    setIssue(found);
    if (!found.target) return;
    const target = found.target;
    const owner = sections.find(x => document.getElementById(sectionId(x.title))?.querySelector(`#${target}`));
    if (owner) setFolds(f => ({ ...f, [owner.title]: true }));
    setTimeout(() => {
      const el = document.getElementById(target);
      el?.scrollIntoView?.({ block: 'center' });
      el?.focus();
    });
  }

  async function handleSave() {
    const found = problem(form, isNew ? existing : [], isNew ? undefined : loaded);
    if (found) {
      showIssue(found);
      return;
    }
    setIssue(null);
    setSaving(true);
    try {
      if (isNew) {
        const body = createBody(form);
        await createUseCase(body);
        showToast(`${body.useCaseId} registered.`, 'success');
        setLoaded(form);
        onDone(body.useCaseId);
      } else {
        await updateUseCase(useCaseId, changeBody(useCaseId, form, loaded));
        showToast(`${useCaseId} saved.`, 'success');
        setLoaded(form);
        onDone(useCaseId);
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      showIssue({ message: `Not saved: ${message}`, target: refusalTarget(message) });
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <div className="loading-state">Loading use case…</div>;

  const { basics } = form;
  const fold = (title: string, summary?: string) => ({
    id: sectionId(title), title, summary, open: isOpen(title), onToggle: () => toggle(title),
  });

  return (
    <div className="screen" id="screen-use-case-form">
      <div className="page-container">
        <button className="btn-ghost back-btn" onClick={leave}>
          ← Back to use cases
        </button>
        <h1 className="page-title">
          {!isNew ? `Edit ${useCaseId}` : copyFrom ? `Register a copy of ${copyFrom}` : 'Register a use case'}
        </h1>

        <nav className="form-jump" aria-label="Sections">
          {sections.map(x => (
            <button key={x.title} type="button" className="link-btn" onClick={() => jumpTo(x.title)}>{x.title}</button>
          ))}
          <span className="form-jump-all">
            <button type="button" className="link-btn" onClick={() => setAll(true)}>Expand all</button>
            <button type="button" className="link-btn" onClick={() => setAll(false)}>Collapse all</button>
          </span>
        </nav>

        <div className="review-panel form-panel">
          <FormSection {...fold('General')}>
            <div className="form-group">
              <label htmlFor="uc-id">
                Use case ID
                <span className="label-hint">
                  3–63 lowercase letters, numbers or hyphens, such as hr-assistant. Can't be changed later.
                </span>
              </label>
              <input id="uc-id" value={basics.useCaseId} disabled={!isNew || saving}
                onChange={e => setBasic('useCaseId', e.target.value)} />
              {isNew && idNote(basics.useCaseId.trim(), existing)}
              <FieldError issue={issue} id="uc-id" />
            </div>
            <div className="form-group">
              <label htmlFor="uc-name">
                Display name<span className="label-hint">Shown in apps. The use case ID if left empty.</span>
              </label>
              <input id="uc-name" value={basics.displayName} disabled={saving}
                onChange={e => setBasic('displayName', e.target.value)} />
            </div>
            <div className="form-group">
              <label htmlFor="uc-description">
                Description
                <span className="label-hint">Shown in chat apps when a conversation starts</span>
              </label>
              <input id="uc-description" value={basics.description} disabled={saving}
                onChange={e => setBasic('description', e.target.value)} />
            </div>
            <div className="form-group">
              <label htmlFor="uc-category">Category<span className="label-hint">For grouping, such as HR</span></label>
              <input id="uc-category" value={basics.category} disabled={saving}
                onChange={e => setBasic('category', e.target.value)} />
            </div>
            <div className="form-group">
              <label htmlFor="uc-tags">Tags<span className="label-hint">Separated by commas</span></label>
              <input id="uc-tags" value={basics.tags} disabled={saving}
                onChange={e => setBasic('tags', e.target.value)} />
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
          </FormSection>

          <FormSection {...fold('Access', form.access === 'everyone' ? 'All signed-in users'
            : tagList(form.groups).join(', ') || 'No groups yet')}>
            <fieldset className="form-group" aria-label="Access">
              {!isNew && !form.accessSaved && (
                <p className="section-note">
                  Registered before access was recorded, so open to all signed-in users. Saving records the
                  choice.
                </p>
              )}
              <label className="choice">
                <input type="radio" name="access" checked={form.access === 'everyone'} disabled={saving}
                  onChange={() => setForm(f => ({ ...f, access: 'everyone' }))} />
                All signed-in users
              </label>
              <label className="choice">
                <input type="radio" name="access" checked={form.access === 'groups'} disabled={saving}
                  onChange={() => setForm(f => ({ ...f, access: 'groups' }))} />
                Specific groups
              </label>
              {form.access === 'groups' && (
                <>
                  <input id="uc-groups" aria-label="Allowed groups" value={form.groups} disabled={saving}
                    onChange={e => setForm(f => ({ ...f, groups: e.target.value }))} />
                  <FieldError issue={issue} id="uc-groups" />
                  <p className="section-note">
                    Group names separated by commas, such as hr-staff, hr-managers. Administrators need one of these
                    groups too: the administrator role alone doesn't give access.
                    {runtime === 'pipeline' ? ' Callers also need access to every step.' : ''}
                  </p>
                </>
              )}
            </fieldset>
          </FormSection>

          {runtime === 'strands' && (
            <FormSection {...fold('Agent', form.agentPlace === 'lambda' ? 'Dedicated Lambda'
              : form.tools === 'every' ? 'Shared container, all tools'
                : `Shared container, ${chosenTools.length || 'no'} tool source${chosenTools.length === 1 ? '' : 's'}`)}>
              <fieldset className="form-group">
                <legend>Hosting</legend>
                <label className="choice">
                  <input type="radio" name="agent-place" checked={form.agentPlace === 'container'} disabled={saving}
                    onChange={() => setForm(f => ({ ...f, agentPlace: 'container' }))} />
                  Shared Strands container
                </label>
                <label className="choice">
                  <input type="radio" name="agent-place" checked={form.agentPlace === 'lambda'} disabled={saving}
                    onChange={() => setForm(f => ({ ...f, agentPlace: 'lambda' }))} />
                  Dedicated agent Lambda
                </label>
                {form.agentPlace === 'lambda' && (choices.agentFunctions ? (
                  <Lookup id="uc-agent-function" label="Agent Lambda" value={form.agentFunctionName}
                    choices={choices.agentFunctions} emptyLabel="Choose an agent Lambda…" disabled={saving}
                    onChange={name => setForm(f => ({ ...f, agentFunctionName: name }))} />
                ) : (
                  <input id="uc-agent-function" aria-label="Agent Lambda function name" value={form.agentFunctionName}
                    disabled={saving} onChange={e => setForm(f => ({ ...f, agentFunctionName: e.target.value }))} />
                ))}
                <FieldError issue={issue} id="uc-agent-function" />
              </fieldset>

              {inContainer(form) && toolsFieldset}
            </FormSection>
          )}

          {managed && (
            <FormSection {...fold('Tools', toolSummary.charAt(0).toUpperCase() + toolSummary.slice(1))}>
              {toolsFieldset}
            </FormSection>
          )}

          {runtime === 'pipeline' && (
            <FormSection {...fold('Pipeline steps', `${form.steps.length} step${form.steps.length === 1 ? '' : 's'}`)}>
              <fieldset className="form-group">
                <legend>Steps (run in order)</legend>
                <p className="section-note">
                  Each step uses its own model, prompt, documents, guardrail and limits, as when asked directly.
                  The judge, review, cache and budget settings below apply to the pipeline's final answer.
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
                <button id="uc-add-step" className="btn-secondary" onClick={addStep} disabled={saving}>
                  Add a step
                </button>
                <FieldError issue={issue} id="uc-add-step" />
              </fieldset>
            </FormSection>
          )}

          {settingSections.map(({ section, fields, setHere }) => {
            const note = sectionNote(section, runtime, form.agentPlace === 'lambda');
            return (
              <FormSection key={section} {...fold(section,
                setHere ? `${setHere} customised` : 'None customised')}>
                {note && <p className="section-note">{note}</p>}
                {fields.map(spec => (
                  <Field key={spec.key} spec={spec} value={form.values[spec.key]} disabled={saving} error={issue}
                    deployment={defaultText(spec, defaults, choices)} deploymentValue={defaults?.[spec.key]}
                    note={spec.key === STANDARD_MODELS ? standardModels : null}
                    warning={spec.key === 'modelId' ? routerWarning
                      : (spec.key === 'knowledgeIndexName' || spec.key === 'vectorStoreBackend')
                        && indexChanged(spec.key) ? moveNote
                        : isNew ? null : overMaximumWarning(spec, form.values[spec.key], loaded.values[spec.key])}
                    resources={resourcesFor(spec)}
                    emptyLabel={spec.key === 'knowledgeIndexName'
                      ? `Own index${ownDocumentsText}`
                      : undefined}
                    missingLabel={spec.key === 'knowledgeIndexName' ? 'no active use case uses this index' : undefined}
                    // An index is one of the use cases' own, never typed: a typo would make a new, empty one
                    closed={spec.key === 'knowledgeIndexName'
                      || Boolean(spec.choices && choices.closed?.includes(spec.choices))}
                    onChange={value => setValue(spec.key, value)} />
                ))}
              </FormSection>
            );
          })}

          <FormSection {...fold('Chat app display')}>
            <div className="form-group">
              <label htmlFor="uc-questions">
                Suggested questions
                <span className="label-hint">Up to 4, one per line, offered when a conversation starts</span>
              </label>
              <textarea id="uc-questions" rows={4} value={form.questions} disabled={saving}
                onChange={e => setForm(f => ({ ...f, questions: e.target.value }))} />
              <FieldError issue={issue} id="uc-questions" />
            </div>
            <div className="form-group">
              <label className="choice">
                <input type="checkbox" checked={form.userFacing} disabled={saving}
                  onChange={e => setForm(f => ({ ...f, userFacing: e.target.checked }))} />
                Show in chat apps
              </label>
              <span className="label-hint">
                Clear for a use case that's only a pipeline step or called by another system. Hidden from the list
                of assistants, but still callable by ID.
              </span>
            </div>
          </FormSection>

          <div className="form-actions">
            <button className="btn-primary" onClick={handleSave} disabled={saving}>
              {saving ? 'Saving…' : isNew ? 'Register' : 'Save'}
            </button>
            <button className="btn-secondary" onClick={leave} disabled={saving}>
              Cancel
            </button>
            {issue ? (
              <span className="form-actions-issue" role="status">{issue.message}</span>
            ) : dirty && (
              <span className="form-actions-note">Unsaved changes</span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}


/** What a tool source is and offers, in one muted line: its kind, its status if not ready, and its tools. */
function ToolSourceDetail({ source }: { source: ToolSource }) {
  const notReady = source.status && source.status !== 'READY' ? `not ready (${source.status.toLowerCase()})` : '';
  if (!source.kind && !notReady && !source.tools) return null;
  return (
    <span className="tool-detail">
      {[source.kind, notReady].filter(Boolean).join(' · ')}
      {source.tools && source.tools.length > 0 && (
        <>
          {source.kind || notReady ? ' · ' : ''}
          {source.tools.map((tool, i) => (
            <span key={tool.name}>
              {i > 0 && ', '}
              <span className="tool-name" title={tool.description}>{tool.name}</span>
            </span>
          ))}
        </>
      )}
      {source.tools && source.tools.length === 0 && ' · no tools'}
    </span>
  );
}
