import { useState, useEffect, useRef } from 'react';
import { startDeletion, listDeletions } from '../api';
import { DELETION_STEPS, type Deletion, type UseCase } from '../types';

/** What each step deletes, in words. */
const STEP_LABELS: Record<string, string> = {
  index:           'Index',
  documents:       'Documents',
  correctionFiles: 'Reviewed answers',
  evaluation:      'Golden dataset and evaluation files',
  cache:           'Cached answers',
  conversations:   'Conversations and their memory',
  ingestion:       'Ingestion records',
  registry:        'Use case record',
};

/** How often the progress is read while a deletion runs. */
const POLL_MS = 3000;

interface Props {
  useCase: UseCase;
  /** The deletion already under way or failed, if there is one, to show its progress. */
  resume?: boolean;
  onClose: (deleted: boolean) => void;
}

/**
 * Deleting a deregistered use case for good: what goes and what stays, the ID
 * typed to confirm, then the deletion's progress, step by step, as it runs in
 * the background.
 */
export default function DeleteUseCase({ useCase, resume = false, onClose }: Props) {
  const id = useCase.useCaseId;
  const [typed, setTyped] = useState('');
  const [deletion, setDeletion] = useState<Deletion | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  async function poll() {
    try {
      const [latest] = await listDeletions(id);
      if (latest) setDeletion(latest);
      if (!latest || latest.status === 'RUNNING') timer.current = setTimeout(poll, POLL_MS);
    } catch (err) {
      setProblem(`Couldn't read the progress: ${err instanceof Error ? err.message : String(err)}`);
    }
  }

  useEffect(() => {
    if (resume) poll();
    return () => { if (timer.current) clearTimeout(timer.current); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function start() {
    setStarting(true);
    setProblem(null);
    try {
      setDeletion(await startDeletion(id));
      timer.current = setTimeout(poll, POLL_MS);
    } catch (err) {
      setProblem(err instanceof Error ? err.message : String(err));
    } finally {
      setStarting(false);
    }
  }

  const done = new Set(deletion?.done ?? []);
  const finished = deletion?.status === 'COMPLETE';
  const failed = deletion?.status === 'FAILED';

  return (
    <div className="modal-backdrop">
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="delete-title">
        <h2 id="delete-title">Delete {useCase.displayName ?? id} permanently</h2>

        {!deletion || failed ? (
          <>
            {failed && (
              <p className="field-error" role="alert">
                The last deletion stopped: {deletion?.error ?? 'unknown error'}. Delete again to finish it.
              </p>
            )}
            {useCase.indexSharedWith?.length ? (
              <p className="field-error" role="alert">
                {useCase.indexSharedWith.length === 1
                  ? `${useCase.indexSharedWith[0]} searches the same index, so it also answers from this use case's `
                    + 'documents, and stops finding them once they\'re deleted. The index itself is kept for it.'
                  : `${useCase.indexSharedWith.join(', ')} search the same index, so they also answer from this use `
                    + 'case\'s documents, and stop finding them once they\'re deleted. The index itself is kept for them.'}
              </p>
            ) : null}
            <p>This deletes, for good:</p>
            <ul className="modal-list">
              <li>its documents and its index, or its own chunks if another use case shares the index</li>
              <li>its reviewed answers, and their files</li>
              <li>its golden dataset and evaluation files</li>
              <li>its cached answers and ingestion records</li>
              <li>its users' conversations with it, and the AgentCore Memory taken from them</li>
            </ul>
            <p>
              Its reviews and their decisions are kept, its audit records until they expire, and its evaluation
              scores in CloudWatch for 15 months. A record of
              this deletion is kept too. The ID can then be registered again, starting empty.
            </p>
            <label htmlFor="delete-confirm">Type <strong>{id}</strong> to confirm</label>
            <input id="delete-confirm" value={typed} autoComplete="off" disabled={starting}
              onChange={e => setTyped(e.target.value)} />
            {problem && <p className="field-error" role="alert">{problem}</p>}
            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => onClose(false)} disabled={starting}>Cancel</button>
              <button className="btn-danger" onClick={start} disabled={typed !== id || starting}>
                {starting ? 'Starting…' : 'Delete permanently'}
              </button>
            </div>
          </>
        ) : (
          <>
            <p role="status">
              {finished ? `${id} has been deleted.` : `Deleting ${id}. You can close this; it carries on.`}
            </p>
            <ol className="modal-steps">
              {DELETION_STEPS.map(step => (
                <li key={step} className={done.has(step) ? 'step-done' : ''}>
                  {done.has(step) ? '✓ ' : ''}{STEP_LABELS[step]}
                  {deletion.counts?.[step] !== undefined && ` (${deletion.counts[step]})`}
                  {step === 'index' && deletion.indexShared && ' — shared, only its own chunks'}
                </li>
              ))}
            </ol>
            {problem && <p className="field-error" role="alert">{problem}</p>}
            <div className="modal-actions">
              <button className="btn-primary" onClick={() => onClose(finished)}>Close</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
