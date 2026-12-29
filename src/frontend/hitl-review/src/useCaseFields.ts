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
  /**
   * A choice the form offers that the registry doesn't store, such as using the
   * default models: worked out from the use case, and never sent.
   */
  formOnly?: (useCase: Partial<UseCase>) => FieldValue;
  /** For a number: the allowed range. */
  min?: number;
  max?: number;
  step?: number;
  /** Only shown for these runtimes. */
  runtimes?: Runtime[];
  /** A setting that names an AWS resource: chosen by name from this list when the registry sends it. */
  choices?: Exclude<keyof Choices, 'closed'>;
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
  'Prompt',
  'Model',
  'Knowledge Base',
  'Safety and review',
  'Cache and memory',
  'Budget',
] as const;
export type Section = (typeof SECTIONS)[number];

const ANSWERING: Runtime[] = ['simple-rag', 'strands', 'managed-agent'];

/** The form's choice to use the deployment's models rather than the use case's own. */
export const STANDARD_MODELS = 'useStandardModels';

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
  // Prompt
  // The prompt comes first: choosing one hides the system prompt, which it replaces
  { key: 'promptId', label: 'Managed prompt', kind: 'text', section: 'Prompt', runtimes: ANSWERING,
    choices: 'prompts',
    hint: 'A prompt from Bedrock Prompt Management. Leave empty to write the system prompt here.' },
  { key: 'promptVersion', label: 'Prompt version', kind: 'text', section: 'Prompt', runtimes: ANSWERING,
    hint: 'Version 1 if left empty', shownWhen: filled('promptId') },
  { key: 'systemPrompt', label: 'System prompt', kind: 'textarea', section: 'Prompt', runtimes: ANSWERING,
    hint: 'The instructions the model follows', shownWhen: values => !filled('promptId')(values) },

  // Model
  // Ticked, the use case sets no model of its own and follows the deployment's,
  // including changes made to them in AppConfig
  { key: STANDARD_MODELS, label: 'Use the default models', kind: 'checkbox', section: 'Model',
    runtimes: ANSWERING, defaultOn: true, formOnly: useCase => !useCase.modelId && !useCase.fallbackModelId },
  { key: 'modelId', label: 'Model', kind: 'text', section: 'Model', runtimes: ANSWERING, choices: 'models',
    hint: 'A Bedrock model or inference profile ID', shownWhen: values => values[STANDARD_MODELS] !== true },
  { key: 'fallbackModelId', label: 'Fallback model', kind: 'text', section: 'Model', runtimes: ANSWERING,
    choices: 'models', hint: 'Tried when the model fails, and used first while it keeps failing',
    shownWhen: values => values[STANDARD_MODELS] !== true },
  { key: 'maxTokens', label: 'Max answer length (tokens)', kind: 'number', section: 'Model', runtimes: ANSWERING,
    min: 1, max: 8192, step: 1 },

  // Knowledge
  { key: 'knowledgeIndexName', label: 'Index name', kind: 'text', section: 'Knowledge Base', runtimes: ANSWERING,
    hint: 'Where documents are kept and searched. Own index holds only this use case\'s own documents; another '
      + 'use case\'s index answers from that use case\'s documents too.' },
  { key: 'vectorStoreBackend', label: 'Vector store', kind: 'select', section: 'Knowledge Base', runtimes: ANSWERING,
    hint: 'One of the backends this deployment created. Only OpenSearch Serverless also searches by keyword, '
      + 'which finds exact names, codes and IDs.',
    options: [['s3vectors', 'S3 Vectors'], ['opensearch', 'OpenSearch Serverless'],
      ['bedrock-kb', 'Bedrock Knowledge Base']] },
  // A Knowledge Base splits documents its own way
  { key: 'chunkStrategy', label: 'Chunking strategy', kind: 'select', section: 'Knowledge Base', runtimes: ANSWERING,
    options: [['semantic', 'By sentence (semantic)'], ['fixed', 'Fixed size'], ['hierarchical', 'Hierarchical']],
    shownWhen: (values, defaults) => (values.vectorStoreBackend || defaults?.vectorStoreBackend) !== 'bedrock-kb' },
  { key: 'ragTopK', label: 'Passages per search', kind: 'number', section: 'Knowledge Base', runtimes: ANSWERING,
    hint: 'How many passages each search of the documents returns', min: 1, max: 50, step: 1 },
  // Only OpenSearch Serverless searches by keyword, so a use case on it can only turn it off
  { key: 'enableKeywordSearch', label: 'Keyword search', kind: 'checkbox', section: 'Knowledge Base',
    runtimes: ANSWERING, defaultOn: true,
    shownWhen: (values, defaults) => (values.vectorStoreBackend || defaults?.vectorStoreBackend) === 'opensearch',
    hint: 'Each search also looks for the question\'s words, so a passage with an exact name, code or ID is found. '
      + 'Turn off for questions in everyday words, where the words alone find the wrong passages.' },
  // Only a deployment with a rerank model reranks, so a use case can only turn it off
  { key: 'enableReranking', label: 'Reranking', kind: 'checkbox', section: 'Knowledge Base', runtimes: ANSWERING,
    defaultOn: true, shownWhen: (_values, defaults) => defaults?.enableReranking === true,
    hint: 'A rerank model puts the passages each search finds in order of how well they answer the question, '
      + 'and the best reach the model. Turn off for short answers the search already ranks well.' },
  { key: 'rerankModelId', label: 'Rerank model', kind: 'text', section: 'Knowledge Base', runtimes: ANSWERING,
    choices: 'rerankModels', hint: 'One of the rerank models this deployment allows',
    shownWhen: (values, defaults) => defaults?.enableReranking === true && values.enableReranking !== false },

  // Answer quality
  { key: 'guardrailId', label: 'Guardrail', kind: 'text', section: 'Safety and review', runtimes: ANSWERING,
    choices: 'guardrails',
    hint: 'The Bedrock guardrail that screens questions and answers' },
  { key: 'enableContentCheck', label: 'Content check', kind: 'checkbox', section: 'Safety and review',
    runtimes: ANSWERING, defaultOn: false,
    hint: 'Checks document passages and tool results for text written to steer the model, and leaves out any that '
      + "fail. Each check costs a little and adds some delay. A managed agent's Gateway tools aren't checked." },
  { key: 'enableLlmJudge', label: 'LLM judge', kind: 'checkbox', section: 'Safety and review', defaultOn: true,
    hint: 'A second model scores every answer from 1 to 5' },
  { key: 'judgeGroundingMode', label: 'Judge mode', kind: 'select', section: 'Safety and review',
    hint: 'Grounded suits use cases that answer from documents; with no documents, every answer scores 1. '
      + "Coherence suits use cases that answer from the model's own knowledge: relevance and sense, not facts.",
    options: [['grounded', 'Grounded: claims must be in the documents'],
      ['coherence', 'Coherence: relevant and sensible, not fact-checked']],
    shownWhen: ticked('enableLlmJudge') },
  { key: 'enableHitlEscalation', label: 'Human review', kind: 'checkbox',
    section: 'Safety and review', defaultOn: true, shownWhen: ticked('enableLlmJudge'),
    hint: 'Answers scoring below the review threshold go to a reviewer' },
  { key: 'judgeConfidenceThreshold', label: 'Review threshold (1–6)', kind: 'number',
    section: 'Safety and review', min: 1, max: 6, step: 1,
    hint: 'Answers scoring below this go to human review. Higher is stricter; 6 sends every answer.',
    shownWhen: values => values.enableLlmJudge === true && values.enableHitlEscalation === true },
  { key: 'judgePromptId', label: 'Judge prompt', kind: 'text', section: 'Safety and review', choices: 'prompts',
    hint: 'A Bedrock Prompt Management prompt for the judge. Leave empty for the built-in prompt.',
    shownWhen: ticked('enableLlmJudge') },
  { key: 'judgePromptVersion', label: 'Judge prompt version', kind: 'text', section: 'Safety and review',
    hint: 'Version 1 if left empty', shownWhen: values => values.enableLlmJudge === true && filled('judgePromptId')(values) },

  // Cache and conversation
  { key: 'enableSemanticCache', label: 'Semantic cache', kind: 'checkbox',
    section: 'Cache and memory', defaultOn: true },
  { key: 'similarityThreshold', label: 'Cache match threshold (0–1)', kind: 'number',
    section: 'Cache and memory', min: 0, max: 1, step: 0.01,
    hint: 'How alike a question must be to a cached one; higher needs a closer match', shownWhen: ticked('enableSemanticCache') },
  { key: 'enableConversationMemory', label: 'Conversation memory', kind: 'tristate',
    section: 'Cache and memory', hint: 'So follow-up questions make sense' },
  { key: 'maxConversationTurns', label: 'Turns kept', kind: 'number', section: 'Cache and memory',
    min: 1, max: 50, step: 1,
    shownWhen: (values, defaults) => effectivelyOn('enableConversationMemory', values, defaults) },
  { key: 'enableStreaming', label: 'Streaming', kind: 'checkbox', defaultOn: false,
    section: 'Cache and memory', runtimes: ['simple-rag'], hint: 'Answers sent as they are written, over the WebSocket API. Only when Human review or LLM judge is off' },

  // Cost
  { key: 'dailyTokenBudget', label: 'Daily token budget', kind: 'number', section: 'Budget', min: 0, step: 1,
    hint: 'Tokens a day across all users; 0 means no cap', zeroMeans: 'no cap' },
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
  if (spec.formOnly) return spec.formOnly(useCase);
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

/** What an empty input shows: the value it takes from the deployment, as it is. */
export function inheritedText(deployment: string | null): string {
  if (deployment === null) return 'Not set';
  return deployment === '' ? 'None' : deployment;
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

/** A warning for a saved number that's above its maximum, which can be kept but not set again, or null. */
export function overMaximumWarning(spec: FieldSpec, value: FieldValue, saved: FieldValue): string | null {
  if (spec.kind !== 'number' || spec.max === undefined || value === '' || value !== saved) return null;
  if (!(Number(value) > spec.max)) return null;
  return `Above the maximum of ${spec.max}. This value still works and can be kept, but a new one can't be above ${spec.max}.`;
}

/**
 * A note shown at the top of a section, where the settings in it work
 * differently for the use case's runtime, or null.
 */
export function sectionNote(section: Section, runtime: Runtime, ownLambda: boolean): string | null {
  if (runtime === 'strands' && ownLambda
      && (section === 'Prompt' || section === 'Model' || section === 'Knowledge Base')) {
    return "Dedicated agent Lambda: these settings are passed to the agent's code, and take effect only if that code uses them.";
  }
  if (runtime === 'managed-agent' && section === 'Knowledge Base') {
    return 'The agent searches these documents with the platform\'s search tool.';
  }
  return null;
}
