import { useState, useEffect, useRef } from 'react';
import { listAllUseCases, deregisterUseCase, reregisterUseCase } from '../api';
import { RUNTIMES, type Deletion, type UseCase } from '../types';
import { FIELDS } from '../useCaseFields';
import DeleteUseCase from './DeleteUseCase';

/** How the list is searched, filtered and sorted; kept by the app, so it's the same on coming back. */
export interface ListView {
  /** Registered use cases, deregistered ones, or the record of those deleted for good. */
  status: 'active' | 'deregistered' | 'deleted';
  search: string;
  runtime: '' | UseCase['runtime'];
  /** '' for any, or who can ask: everyone signed in, or only named groups. */
  access: '' | 'everyone' | 'groups';
  category: string;
  sort: SortKey;
  descending: boolean;
}

type SortKey = 'name' | 'runtime' | 'category' | 'access' | 'changed';

export const DEFAULT_VIEW: ListView = {
  status: 'active', search: '', runtime: '', access: '', category: '', sort: 'name', descending: false,
};

interface Props {
  onNew: () => void;
  onEdit: (useCaseId: string) => void;
  /** Register a new use case starting from this one's settings. */
  onCopy?: (useCaseId: string) => void;
  /** Manage the use case's documents and reviewed answers. */
  onDocuments?: (useCaseId: string) => void;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
  view?: ListView;
  onViewChange?: (view: ListView) => void;
  /** The use case just saved, to highlight. */
  highlight?: string | null;
}

type LoadState = 'loading' | 'empty' | 'loaded';

/** Whether a use case is open to everyone signed in; one registered before allowedGroups existed is. */
function isOpen(uc: UseCase): boolean {
  return !uc.allowedGroups || uc.allowedGroups.includes('*');
}

/** Who can ask a use case, in words: everyone signed in, or its groups. */
function whoCanAsk(uc: UseCase): string {
  return isOpen(uc) ? 'All signed-in users' : (uc.allowedGroups ?? []).join(', ');
}

const nameOf = (uc: UseCase) => uc.displayName ?? uc.useCaseId;
const changedBy = (uc: UseCase) => uc.updatedByName ?? uc.updatedBy ?? uc.createdByName ?? uc.createdBy ?? '';
const changedAt = (uc: UseCase) => uc.updatedAt ?? uc.createdAt ?? '';

/** The value a column sorts by. */
const SORT_VALUE: Record<SortKey, (uc: UseCase) => string> = {
  name:     uc => nameOf(uc).toLowerCase(),
  runtime:  uc => uc.runtime,
  category: uc => (uc.category ?? '').toLowerCase(),
  access:   uc => (isOpen(uc) ? '' : whoCanAsk(uc)).toLowerCase(),
  changed:  changedAt,
};

/** Whether a use case matches the search: its name, ID, description, category, tags or groups. */
function matches(uc: UseCase, search: string): boolean {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  const text = [uc.useCaseId, uc.displayName, uc.description, uc.category, ...(uc.tags ?? []),
    ...(uc.allowedGroups ?? [])].filter(Boolean).join(' ').toLowerCase();
  return words.every(w => text.includes(w));
}

/** A date and time in the reader's locale, or '' when there's none. */
function when(iso: string): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

/** Every registered use case, for administrators to find, register, change, copy or deregister. */
export default function UseCaseList({
  onNew, onEdit, onCopy, onDocuments, showToast, view: givenView, onViewChange, highlight = null,
}: Props) {
  const [allUseCases, setUseCases] = useState<UseCase[]>([]);
  const [deletions, setDeletions] = useState<Deletion[]>([]);
  // The use case being deleted for good, and whether to show a deletion already under way
  const [deleting, setDeleting] = useState<{ useCase: UseCase; resume: boolean } | null>(null);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [busyId, setBusyId] = useState<string | null>(null);
  // Kept here when the app doesn't keep it
  const [ownView, setOwnView] = useState<ListView>(DEFAULT_VIEW);
  const view = givenView ?? ownView;
  const highlighted = useRef<HTMLTableRowElement | null>(null);

  function setView(change: Partial<ListView>) {
    const next = { ...view, ...change };
    if (onViewChange) onViewChange(next);
    else setOwnView(next);
  }

  async function load() {
    setLoadState('loading');
    try {
      const data = await listAllUseCases();
      setUseCases(data.useCases);
      setDeletions(data.deletions ?? []);
      setLoadState(data.useCases.length === 0 && !(data.deletions ?? []).length ? 'empty' : 'loaded');
    } catch (err) {
      showToast(`Failed to load use cases: ${err instanceof Error ? err.message : String(err)}`, 'error');
      setLoadState('empty');
    }
  }

  useEffect(() => {
    load();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (loadState === 'loaded') highlighted.current?.scrollIntoView?.({ block: 'center' });
  }, [loadState]);

  async function handleDeregister(useCase: UseCase) {
    const name = nameOf(useCase);
    if (!window.confirm(`Deregister ${name}? Users lose access straight away. Nothing is deleted: re-register it from the Deregistered list to restore it.`)) {
      return;
    }
    setBusyId(useCase.useCaseId);
    try {
      await deregisterUseCase(useCase.useCaseId);
      showToast(`${name} deregistered.`, 'success');
      await load();
    } catch (err) {
      showToast(`Failed to deregister: ${err instanceof Error ? err.message : String(err)}`, 'error');
    } finally {
      setBusyId(null);
    }
  }

  // A view kept from before the status filter existed shows registered use cases
  const status = view.status ?? 'active';
  const useCases = allUseCases.filter(uc => (status === 'deregistered') === (uc.active === false));
  async function handleReregister(useCase: UseCase) {
    const name = nameOf(useCase);
    if (!window.confirm(`Re-register ${name}? The users it's open to can ask it again, with its settings, documents and conversations.`)) {
      return;
    }
    setBusyId(useCase.useCaseId);
    try {
      await reregisterUseCase(useCase.useCaseId);
      showToast(`${name} re-registered.`, 'success');
      await load();
    } catch (err) {
      showToast(`Failed to re-register: ${err instanceof Error ? err.message : String(err)}`, 'error');
    } finally {
      setBusyId(null);
    }
  }

  const categories = [...new Set(useCases.map(uc => uc.category).filter((c): c is string => Boolean(c)))].sort();
  const filtered = useCases.filter(uc =>
    matches(uc, view.search)
    && (!view.runtime || uc.runtime === view.runtime)
    && (!view.access || (view.access === 'everyone') === isOpen(uc))
    && (!view.category || uc.category === view.category));
  const value = SORT_VALUE[view.sort];
  const shown = [...filtered].sort((a, b) => {
    const order = value(a).localeCompare(value(b)) || a.useCaseId.localeCompare(b.useCaseId);
    return view.descending ? -order : order;
  });
  const filtering = view.search || view.runtime || view.access || view.category;
  const deletedShown = deletions.filter(d => matches({ useCaseId: d.deletedUseCaseId, runtime: 'simple-rag' }, view.search));

  function sortBy(key: SortKey) {
    setView(view.sort === key ? { descending: !view.descending } : { sort: key, descending: key === 'changed' });
  }

  /** A column heading that sorts by the column; a function, not a component, so it isn't remounted. */
  function header(label: string, sortKey: SortKey) {
    const active = view.sort === sortKey;
    return (
      <th key={sortKey} aria-sort={active ? (view.descending ? 'descending' : 'ascending') : 'none'}>
        <button type="button" className="sort-btn" onClick={() => sortBy(sortKey)}>
          {label}
          <span className="sort-arrow" aria-hidden="true">{active ? (view.descending ? '▼' : '▲') : '↕'}</span>
        </button>
      </th>
    );
  }

  return (
    <div className="screen" id="screen-use-cases">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">Use Cases</h1>
            <p className="page-subtitle">Registered use cases and their latest changes</p>
          </div>
          <div className="page-actions">
            <button className="btn-secondary" onClick={load} disabled={loadState === 'loading'}>
              Refresh
            </button>
            <button className="btn-primary" onClick={onNew}>
              Register a use case
            </button>
          </div>
        </div>

        {loadState === 'loading' && <div className="loading-state">Loading use cases…</div>}

        {loadState === 'empty' && (
          <div className="empty-state">
            <h2>No use cases yet</h2>
            <p>Register one to make it available to users.</p>
          </div>
        )}

        {loadState === 'loaded' && (
          <>
            <div className="list-filters">
              <select aria-label="Status" value={status}
                onChange={e => setView({ status: e.target.value as ListView['status'] })}>
                <option value="active">Registered</option>
                <option value="deregistered">Deregistered</option>
                <option value="deleted">Deleted</option>
              </select>
              <input type="search" aria-label="Search use cases" value={view.search}
                placeholder="Search name, ID, description, category, tag or group"
                onChange={e => setView({ search: e.target.value })} />
              <select aria-label="Runtime" value={view.runtime}
                onChange={e => setView({ runtime: e.target.value as ListView['runtime'] })}>
                <option value="">Any runtime</option>
                {RUNTIMES.map(r => <option key={r} value={r}>{r}</option>)}
              </select>
              <select aria-label="Access" value={view.access}
                onChange={e => setView({ access: e.target.value as ListView['access'] })}>
                <option value="">Any access</option>
                <option value="everyone">All signed-in users</option>
                <option value="groups">Specific groups</option>
              </select>
              {categories.length > 0 && (
                <select aria-label="Category" value={view.category}
                  onChange={e => setView({ category: e.target.value })}>
                  <option value="">Any category</option>
                  {categories.map(c => <option key={c} value={c}>{c}</option>)}
                </select>
              )}
              {filtering && (
                <button type="button" className="link-btn"
                  onClick={() => setView({ search: '', runtime: '', access: '', category: '' })}>
                  Clear filters
                </button>
              )}
              <span className="list-count" role="status">
                {status === 'deleted'
                  ? `${deletedShown.length} deletion${deletedShown.length === 1 ? '' : 's'}`
                  : <>{filtering ? `${shown.length} of ${useCases.length}` : `${useCases.length}`} use case
                    {useCases.length === 1 && !filtering ? '' : 's'}</>}
              </span>
            </div>

            {status === 'deleted' ? (
              deletedShown.length === 0 ? (
                <div className="empty-state">
                  <h2>No use cases deleted</h2>
                  <p>Deregistered use cases can be deleted for good from the Deregistered list.</p>
                </div>
              ) : (
                <table className="data-table">
                  <thead>
                    <tr><th>Use case</th><th>Deleted by</th><th>Started</th><th>Status</th></tr>
                  </thead>
                  <tbody>
                    {deletedShown.map(d => (
                      <tr key={d.deletionId}>
                        <td><span className="use-case-chip">{d.deletedUseCaseId}</span></td>
                        <td>{d.requestedByName ?? d.requestedBy ?? '—'}</td>
                        <td className="col-date">{when(d.startedAt)}</td>
                        <td>{d.status === 'COMPLETE' ? 'Deleted' : d.status === 'FAILED' ? 'Failed' : 'Deleting…'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )
            ) : shown.length === 0 ? (
              <div className="empty-state">
                <h2>No use cases match</h2>
                <p>Change the search or filters to see more.</p>
              </div>
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    {header('Name', 'name')}
                    {header('Runtime', 'runtime')}
                    {header('Category', 'category')}
                    {header('Access', 'access')}
                    {header('Last Changed', 'changed')}
                    <th><span className="visually-hidden">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map(uc => (
                    <tr key={uc.useCaseId} ref={uc.useCaseId === highlight ? highlighted : undefined}
                      className={`row-link${uc.useCaseId === highlight ? ' row-highlight' : ''}`}
                      onClick={e => {
                        // A click on a button in the row is that button's, not the row's
                        if (!(e.target as HTMLElement).closest('button') && busyId === null) onEdit(uc.useCaseId);
                      }}>
                      <td>
                        <div>{nameOf(uc)}</div>
                        <span className="use-case-chip">{uc.useCaseId}</span>
                        {uc.promptRouterProblem && (
                          <span className="col-sub warning" title={uc.promptRouterProblem}>
                            Prompt router can't be used: answering with another model
                          </span>
                        )}
                        {uc.overMaximum && (
                          <span className="col-sub warning">
                            Above the maximum: {Object.keys(uc.overMaximum)
                              .map(key => FIELDS.find(f => f.key === key)?.label ?? key).join(', ')}
                          </span>
                        )}
                      </td>
                      <td>{uc.runtime}</td>
                      <td>{uc.category || '—'}</td>
                      <td>{whoCanAsk(uc)}</td>
                      <td className="col-date">
                        <div>{changedBy(uc) || '—'}</div>
                        {changedAt(uc) && <span className="col-sub">{when(changedAt(uc))}</span>}
                      </td>
                      <td className="col-actions">
                        <button className="btn-review" onClick={() => onEdit(uc.useCaseId)} disabled={busyId !== null}>
                          Edit
                        </button>
                        {onDocuments && (
                          <button className="btn-ghost" onClick={() => onDocuments(uc.useCaseId)}
                            disabled={busyId !== null} aria-label={`Documents of ${uc.useCaseId}`}>
                            Documents
                          </button>
                        )}
                        {onCopy && (
                          <button className="btn-ghost" onClick={() => onCopy(uc.useCaseId)} disabled={busyId !== null}
                            aria-label={`Copy ${uc.useCaseId}`}>
                            Copy
                          </button>
                        )}
                        {uc.active === false && !uc.deletionId && (
                          <button className="btn-ghost" disabled={busyId !== null}
                            aria-label={`Re-register ${uc.useCaseId}`} onClick={() => handleReregister(uc)}>
                            {busyId === uc.useCaseId ? 'Re-registering…' : 'Re-register'}
                          </button>
                        )}
                        {uc.active === false ? (
                          <button className="btn-ghost danger" disabled={busyId !== null}
                            aria-label={`Delete ${uc.useCaseId} permanently`}
                            onClick={() => setDeleting({ useCase: uc, resume: Boolean(uc.deletionId) })}>
                            {uc.deletionId ? 'Deletion progress' : 'Delete permanently'}
                          </button>
                        ) : (
                          <button
                            className="btn-ghost"
                            onClick={() => handleDeregister(uc)}
                            disabled={busyId !== null}
                          >
                            {busyId === uc.useCaseId ? 'Deregistering…' : 'Deregister'}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </div>
      {deleting && (
        <DeleteUseCase useCase={deleting.useCase} resume={deleting.resume}
          onClose={deleted => {
            setDeleting(null);
            if (deleted) showToast(`${deleting.useCase.useCaseId} deleted.`, 'success');
            load();
          }} />
      )}
    </div>
  );
}
