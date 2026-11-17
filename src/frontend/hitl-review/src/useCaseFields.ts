import type { Choices, UseCase } from './types';

type Runtime = UseCase['runtime'];

/** How a setting is edited. */
export type FieldKind =
  | 'text'
  | 'textarea'
  | 'number'
  | 'select'
  /** On or off, with the registry's default when left alone. */
  | 'checkbox'
  /** The deployment's default, on, or off. */
  | 'tristate'
  /** A comma-separated list. */
  | 'list';

/** One registry setting the form edits. */
export interface FieldSpec {
  key: string;
  label: string;
  kind: FieldKind;
  section: Section;
  /** Shown under the label. */
  hint?: string;
  /** Shown in an empty input: what applies when it's left empty. */
  placeholder?: string;
  /** For a select: value and label; '' is the deployment's default. */
  options?: [string, string][];
  /** For a checkbox: its value when the use case doesn't set it. */
  defaultOn?: boolean;
  /** For a number: the allowed range. */
  min?: number;
  max?: number;
  step?: number;
  /** Only shown for these runtimes. */
  runtimes?: Runtime[];
  /** A setting that names an AWS resource: chosen by name from this list when the registry sends it. */
  choices?: keyof Choices;
  /**
   * Shown only when this says so, given the form's other values and the deployment's
   * defaults: such as the cache match only while the cache is on. A hidden setting keeps
   * its value; it's hidden because it has no effect.
   */
  shownWhen?: (values: Record<string, FieldValue>, defaults: Defaults | undefined) => boolean;
  /** For a number: what 0 means, shown after it, such as "no cap". */
  zeroMeans?: string;
}

/** The form's sections, in order. */
export const SECTIONS = [
  'Instructions',
  'How it answers',
  'Knowledge',
  'Answer quality',
  'Cache and conversation',
  'Cost',
] as const;
export type Section = (typeof SECTIONS)[number];

const ANSWERING: Runtime[] = ['simple-rag', 'strands'];

/** Whether a checkbox is ticked. */
const ticked = (key: string) => (values: Record<string, FieldValue>) => values[key] === true;

/** Whether a deployment-default-or-on-or-off setting comes out on. */
function effectivelyOn(key: string, values: Record<string, FieldValue>, defaults: Defaults | undefined): boolean {
  const value = values[key];
  if (value === 'on') return true;
  if (value === 'off') return false;
  return defaults?.[key] !== false;
}

/** Whether a text setting is filled in. */
const filled = (key: string) => (values: Record<string, FieldValue>) => String(values[key] ?? '').trim() !== '';

/**
 * Every registry setting with its own input, apart from the ID, name,
 * description, category, runtime, a strands agent's Lambda, a pipeline's steps
 * and the chat app settings, which the form lays out itself.
 */
export const FIELDS: FieldSpec[] = [
  // Instructions
  // The prompt comes first: choosing one hides the system prompt, which it replaces
  { key: 'promptId', label: 'Prompt Management prompt', kind: 'text', section: 'Instructions', runtimes: ANSWERING,
    choices: 'prompts',
    hint: 'Instructions from Bedrock Prompt Management. Leave empty to write the instructions below.' },
  { key: 'promptVersion', label: 'Prompt version', kind: 'text', section: 'Instructions', runtimes: ANSWERING,
    hint: 'Defaults to 1', shownWhen: filled('promptId') },
  { key: 'systemPrompt', label: 'System prompt', kind: 'textarea', section: 'Instructions', runtimes: ANSWERING,
    hint: 'The instructions the model follows', shownWhen: values => !filled('promptId')(values) },

  // Model
  { key: 'modelId', label: 'Model', kind: 'text', section: 'How it answers', runtimes: ANSWERING, choices: 'models',
    hint: 'A Bedrock model or inference profile ID' },
  { key: 'fallbackModelId', label: 'Fallback model', kind: 'text', section: 'How it answers', runtimes: ANSWERING,
    choices: 'models',
    hint: 'Tried when the model fails' },
  { key: 'maxTokens', label: 'Longest answer (tokens)', kind: 'number', section: 'How it answers', runtimes: ANSWERING,
    min: 1, step: 1 },

  // Knowledge
  { key: 'knowledgeIndexName', label: 'Knowledge index', kind: 'text', section: 'Knowledge', runtimes: ANSWERING,
    hint: "Where its documents are kept and searched. Defaults to the use case's ID; use cases that share "
      + 'documents can share an index.' },
  { key: 'vectorStoreBackend', label: 'Vector store', kind: 'select', section: 'Knowledge', runtimes: ANSWERING,
    hint: "A different backend from the deployment's; it must be one the deployment created",
    options: [['s3vectors', 'S3 Vectors'], ['bedrock-kb', 'Bedrock Knowledge Base']] },
  // A Knowledge Base splits documents its own way
  { key: 'chunkStrategy', label: 'How documents are split', kind: 'select', section: 'Knowledge', runtimes: ANSWERING,
    options: [['semantic', 'By sentence (semantic)'], ['fixed', 'Fixed size'], ['hierarchical', 'Hierarchical']],
    shownWhen: (values, defaults) => (values.vectorStoreBackend || defaults?.vectorStoreBackend) !== 'bedrock-kb' },
  { key: 'ragTopK', label: 'Passages retrieved', kind: 'number', section: 'How it answers', runtimes: ANSWERING,
    hint: 'How many passages each search of the documents returns', min: 1, step: 1 },

  // Answer quality
  { key: 'enableLlmJudge', label: 'Judge each answer', kind: 'checkbox', section: 'Answer quality', defaultOn: true,
    hint: 'A second model scores every answer from 1 to 5' },
  { key: 'judgeGroundingMode', label: 'What the judge checks', kind: 'select', section: 'Answer quality',
    hint: 'Grounded suits use cases that answer from documents; with no documents, every answer scores 1. '
      + "Coherence suits use cases that answer from the model's own knowledge: it checks relevance and sense, not facts.",
    options: [['grounded', 'Grounded: claims must be in the documents'],
      ['coherence', 'Coherence: relevant and sensible, not fact-checked']],
    shownWhen: ticked('enableLlmJudge') },
  { key: 'enableHitlEscalation', label: 'Send low-scoring answers to human review', kind: 'checkbox',
    section: 'Answer quality', defaultOn: true, shownWhen: ticked('enableLlmJudge') },
  { key: 'judgeConfidenceThreshold', label: 'Lowest score delivered without review', kind: 'number',
    section: 'Answer quality', min: 1, max: 6, step: 1,
    hint: 'Answers scoring below this go to human review. Higher is stricter; 6 sends every answer.',
    shownWhen: values => values.enableLlmJudge === true && values.enableHitlEscalation === true },
  { key: 'judgePromptId', label: 'Custom judge prompt', kind: 'text', section: 'Answer quality', choices: 'prompts',
    hint: 'A Bedrock Prompt Management prompt for the judge. Leave empty for the built-in one.',
    shownWhen: ticked('enableLlmJudge') },
  { key: 'judgePromptVersion', label: 'Judge prompt version', kind: 'text', section: 'Answer quality',
    hint: 'Defaults to 1', shownWhen: values => values.enableLlmJudge === true && filled('judgePromptId')(values) },
  { key: 'guardrailId', label: 'Guardrail', kind: 'text', section: 'How it answers', runtimes: ANSWERING,
    choices: 'guardrails',
    hint: "A different Bedrock guardrail from the deployment's" },

  // Cache and conversation
  { key: 'enableSemanticCache', label: 'Answer repeat questions from the cache', kind: 'checkbox',
    section: 'Cache and conversation', defaultOn: true },
  { key: 'similarityThreshold', label: 'How alike a question must be to use a cached answer', kind: 'number',
    section: 'Cache and conversation', min: 0, max: 1, step: 0.01,
    hint: 'From 0 to 1; higher needs a closer match', shownWhen: ticked('enableSemanticCache') },
  { key: 'enableConversationMemory', label: 'Remember the conversation', kind: 'tristate',
    section: 'Cache and conversation', hint: 'So follow-up questions make sense' },
  { key: 'maxConversationTurns', label: 'Turns remembered', kind: 'number', section: 'Cache and conversation',
    min: 1, step: 1,
    shownWhen: (values, defaults) => effectivelyOn('enableConversationMemory', values, defaults) },
  { key: 'enableStreaming', label: 'Stream answers as they are written', kind: 'tristate',
    section: 'Cache and conversation', runtimes: ['simple-rag'], hint: 'Over the WebSocket API' },

  // Cost
  { key: 'dailyTokenBudget', label: 'Daily token budget', kind: 'number', section: 'Cost', min: 0, step: 1,
    hint: "Tokens a day across all the use case's users; 0 means no cap", zeroMeans: 'no cap' },
];

/** Whether a setting is shown, for the use case's runtime and the form's other values. */
export function isShown(spec: FieldSpec, runtime: Runtime, values: Record<string, FieldValue>,
                        defaults: Defaults | undefined): boolean {
  if (spec.runtimes && !spec.runtimes.includes(runtime)) return false;
  return spec.shownWhen ? spec.shownWhen(values, defaults) : true;
}

/** Whether the use case sets this itself, rather than taking the deployment's or registry's value. */
export function isSetHere(spec: FieldSpec, value: FieldValue): boolean {
  if (spec.kind === 'checkbox') return value !== (spec.defaultOn ?? false);
  return value !== '' && value !== undefined;
}

/** The setting as the form holds it: text for inputs, true or false for checkboxes. */
export type FieldValue = string | boolean;

/** The form value for a setting from a use case. */
export function fieldValue(spec: FieldSpec, useCase: Partial<UseCase>): FieldValue {
  const value = useCase[spec.key];
  switch (spec.kind) {
    case 'checkbox':
      return value === undefined ? spec.defaultOn ?? false : value === true;
    case 'tristate':
      return value === true ? 'on' : value === false ? 'off' : '';
    case 'list':
      return Array.isArray(value) ? value.join(', ') : '';
    default:
      return value === undefined || value === null ? '' : String(value);
  }
}

/** The deployment's defaults from the registry: what a use case gets for a setting it leaves out. */
export type Defaults = Record<string, unknown>;

/**
 * The deployment's default for a setting, in words, or null when it isn't known
 * (the registry didn't send it, or the setting has none).
 */
export function defaultText(spec: FieldSpec, defaults: Defaults | undefined, choices?: Choices): string | null {
  if (!defaults || !(spec.key in defaults)) return null;
  const value = defaults[spec.key];
  // A resource the default names is shown by its name
  const named = spec.choices && choices?.[spec.choices]?.find(c => c.id === value);
  if (named) return named.name;
  if (typeof value === 'boolean') return value ? 'On' : 'Off';
  if (spec.options) {
    const label = spec.options.find(([v]) => v === value)?.[1];
    if (label) return label;
  }
  if (value === 0 && spec.zeroMeans) return `0 (${spec.zeroMeans})`;
  return value === null ? '' : String(value);
}

/** What an empty input shows: the deployment's value, labelled as such, or that it uses the deployment's. */
export function inheritedText(deployment: string | null): string {
  if (deployment === null) return 'Deployment default';
  return deployment === '' ? 'Deployment: none' : `Deployment: ${deployment}`;
}

/** The registry value for a form value; undefined when it's left to the default. */
export function apiValue(spec: FieldSpec, value: FieldValue): unknown {
  switch (spec.kind) {
    case 'checkbox':
      return value;
    case 'tristate':
      return value === 'on' ? true : value === 'off' ? false : undefined;
    case 'number':
      return value === '' ? undefined : Number(value);
    case 'list': {
      const items = String(value).split(',').map(v => v.trim()).filter(Boolean);
      return items.length ? items : undefined;
    }
    default:
      return String(value).trim() === '' ? undefined : value;
  }
}

/** A problem with a number field to fix before saving, or null. */
export function numberProblem(spec: FieldSpec, value: FieldValue): string | null {
  if (spec.kind !== 'number' || value === '') return null;
  const n = Number(value);
  if (!Number.isFinite(n)) return `${spec.label} must be a number.`;
  if ((spec.min !== undefined && n < spec.min) || (spec.max !== undefined && n > spec.max)) {
    return `${spec.label} must be ${spec.max === undefined ? `at least ${spec.min}` : `from ${spec.min} to ${spec.max}`}.`;
  }
  if (spec.step === 1 && !Number.isInteger(n)) return `${spec.label} must be a whole number.`;
  return null;
}

/**
 * A note shown at the top of a section, where the settings in it work
 * differently for the use case's runtime, or null.
 */
export function sectionNote(section: Section, runtime: Runtime, ownLambda: boolean): string | null {
  if (runtime === 'strands' && ownLambda
      && (section === 'Instructions' || section === 'How it answers' || section === 'Knowledge')) {
    return "This agent runs in its own Lambda: these settings are passed to it, but take effect only if its code uses them.";
  }
  return null;
}
