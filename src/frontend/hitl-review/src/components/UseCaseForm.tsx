import { useState, useEffect } from 'react';
import { getUseCase, createUseCase, updateUseCase } from '../api';
import { RUNTIMES, type UseCase } from '../types';

interface Props {
  /** The use case to change, or null to register a new one. */
  useCaseId: string | null;
  onDone: () => void;
  onCancel: () => void;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

// Fields with their own inputs; every other setting goes in the JSON box
const FORM_FIELDS = ['useCaseId', 'displayName', 'description', 'category', 'runtime', 'systemPrompt'] as const;
// Set by the registry, never sent back
const READ_ONLY = ['active', 'createdAt', 'createdBy', 'createdByName', 'updatedAt', 'updatedBy', 'updatedByName'];

type Fields = Record<(typeof FORM_FIELDS)[number], string>;

const EMPTY: Fields = {
  useCaseId: '', displayName: '', description: '', category: '', runtime: 'simple-rag', systemPrompt: '',
};

function otherSettings(useCase: UseCase): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(useCase).filter(
      ([k]) => !(FORM_FIELDS as readonly string[]).includes(k) && !READ_ONLY.includes(k),
    ),
  );
}

/**
 * Register a use case, or change one. The common settings have their own inputs;
 * the rest (pipeline steps, models, thresholds, judge and cache switches) are
 * edited as JSON, as in POST /registry.
 */
export default function UseCaseForm({ useCaseId, onDone, onCancel, showToast }: Props) {
  const isNew = useCaseId === null;
  const [fields, setFields] = useState<Fields>(EMPTY);
  // The values as loaded, so an edit sends only what changed, including a field cleared
  const [loaded, setLoaded] = useState<Fields>(EMPTY);
  const [settings, setSettings] = useState('{}');
  const [loading, setLoading] = useState(!isNew);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (isNew) return;
    getUseCase(useCaseId)
      .then(uc => {
        const values: Fields = {
          useCaseId: uc.useCaseId,
          displayName: uc.displayName ?? '',
          description: uc.description ?? '',
          category: uc.category ?? '',
          runtime: uc.runtime,
          systemPrompt: uc.systemPrompt ?? '',
        };
        setFields(values);
        setLoaded(values);
        setSettings(JSON.stringify(otherSettings(uc), null, 2));
      })
      .catch(err => {
        showToast(`Failed to load ${useCaseId}: ${err instanceof Error ? err.message : String(err)}`, 'error');
        onCancel();
      })
      .finally(() => setLoading(false));
  }, [useCaseId]); // eslint-disable-line react-hooks/exhaustive-deps

  function set(name: keyof Fields, value: string) {
    setFields(f => ({ ...f, [name]: value }));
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
    setSaving(true);
    try {
      if (isNew) {
        // Empty inputs are left out, so the registry's defaults apply
        const given = Object.fromEntries(Object.entries(fields).filter(([, v]) => v.trim() !== ''));
        const body = { ...extra, ...given } as UseCase;
        await createUseCase(body);
        showToast(`${body.useCaseId} registered.`, 'success');
      } else {
        // Only what changed, so clearing a field clears it; a cleared name goes back to the ID
        const changed = Object.fromEntries(
          (Object.keys(fields) as (keyof Fields)[])
            .filter(k => k !== 'useCaseId' && fields[k] !== loaded[k])
            .map(k => [k, k === 'displayName' && fields[k].trim() === '' ? useCaseId : fields[k]]),
        );
        await updateUseCase(useCaseId, { ...extra, ...changed });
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
            <input id="uc-id" value={fields.useCaseId} disabled={!isNew || saving}
              onChange={e => set('useCaseId', e.target.value)} placeholder="hr-assistant" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-name">Display name</label>
            <input id="uc-name" value={fields.displayName} disabled={saving}
              onChange={e => set('displayName', e.target.value)} placeholder="HR Policy Assistant" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-description">Description</label>
            <input id="uc-description" value={fields.description} disabled={saving}
              onChange={e => set('description', e.target.value)} />
          </div>
          <div className="form-group">
            <label htmlFor="uc-category">Category</label>
            <input id="uc-category" value={fields.category} disabled={saving}
              onChange={e => set('category', e.target.value)} placeholder="HR" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-runtime">Runtime</label>
            <select id="uc-runtime" value={fields.runtime} disabled={saving}
              onChange={e => set('runtime', e.target.value)}>
              {RUNTIMES.map(r => <option key={r} value={r}>{r}</option>)}
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="uc-prompt">
              System prompt
              <span className="label-hint">Used when the use case has no promptId</span>
            </label>
            <textarea id="uc-prompt" rows={6} value={fields.systemPrompt} disabled={saving}
              onChange={e => set('systemPrompt', e.target.value)} placeholder="You are…" />
          </div>
          <div className="form-group">
            <label htmlFor="uc-settings">
              Other settings (JSON)
              <span className="label-hint">
                Any other registry field, such as pipeline, knowledgeIndexName, modelId or enableLlmJudge.
                See the use case fields in the API reference.
              </span>
            </label>
            <textarea id="uc-settings" className="code" rows={10} value={settings} disabled={saving}
              onChange={e => setSettings(e.target.value)} />
          </div>
          <div className="review-actions">
            <button className="btn-primary" onClick={handleSave} disabled={saving || !fields.useCaseId}>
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
