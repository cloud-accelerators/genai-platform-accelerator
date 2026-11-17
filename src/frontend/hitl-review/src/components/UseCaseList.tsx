import { useState, useEffect } from 'react';
import { listUseCases, deregisterUseCase } from '../api';
import type { UseCase } from '../types';

interface Props {
  onNew: () => void;
  onEdit: (useCaseId: string) => void;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

type LoadState = 'loading' | 'empty' | 'loaded';

/** Who can ask a use case, in words: everyone signed in, or its groups. */
function whoCanAsk(allowedGroups?: string[]): string {
  // No allowedGroups: registered before use cases said who can ask them, so open
  if (!allowedGroups || allowedGroups.includes('*')) return 'Everyone signed in';
  return allowedGroups.join(', ');
}

/** Every registered use case, for administrators to register, change or deregister. */
export default function UseCaseList({ onNew, onEdit, showToast }: Props) {
  const [useCases, setUseCases] = useState<UseCase[]>([]);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [busyId, setBusyId] = useState<string | null>(null);

  async function load() {
    setLoadState('loading');
    try {
      const data = await listUseCases();
      setUseCases(data);
      setLoadState(data.length === 0 ? 'empty' : 'loaded');
    } catch (err) {
      showToast(`Failed to load use cases: ${err instanceof Error ? err.message : String(err)}`, 'error');
      setLoadState('empty');
    }
  }

  useEffect(() => {
    load();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function handleDeregister(useCase: UseCase) {
    const name = useCase.displayName ?? useCase.useCaseId;
    if (!window.confirm(`Deregister ${name}? Users can no longer ask it. Registering ${useCase.useCaseId} again restores it.`)) {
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

  return (
    <div className="screen" id="screen-use-cases">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">Use Cases</h1>
            <p className="page-subtitle">Registered use cases and who last changed them</p>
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
          <table className="data-table">
            <thead>
              <tr>
                <th>Use Case</th>
                <th>Runtime</th>
                <th>Who Can Ask It</th>
                <th>Last Changed By</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {useCases.map(uc => (
                <tr key={uc.useCaseId}>
                  <td>
                    <div>{uc.displayName ?? uc.useCaseId}</div>
                    <span className="use-case-chip">{uc.useCaseId}</span>
                  </td>
                  <td>{uc.runtime}</td>
                  <td>{whoCanAsk(uc.allowedGroups)}</td>
                  <td className="col-date">
                    {uc.updatedByName ?? uc.updatedBy ?? uc.createdByName ?? uc.createdBy ?? '—'}
                  </td>
                  <td className="col-actions">
                    <button className="btn-review" onClick={() => onEdit(uc.useCaseId)} disabled={busyId !== null}>
                      Edit
                    </button>
                    <button
                      className="btn-ghost"
                      onClick={() => handleDeregister(uc)}
                      disabled={busyId !== null}
                    >
                      {busyId === uc.useCaseId ? 'Deregistering…' : 'Deregister'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
