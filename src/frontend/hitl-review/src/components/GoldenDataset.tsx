import { useState, useEffect, useCallback, useRef } from 'react';
import { ApiError, getGoldenDataset, uploadGoldenDataset, deleteGoldenDataset, runEvaluation } from '../api';
import type { GoldenDatasetView } from '../types';

interface Props {
  useCaseId: string;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

/** The four metrics, in the order the runbook explains them. */
const METRICS: [string, string][] = [
  ['faithfulness', 'Faithfulness'],
  ['answer_relevancy', 'Answer relevancy'],
  ['context_precision', 'Context precision'],
  ['context_recall', 'Context recall'],
];

const message = (err: unknown) => (err instanceof Error ? err.message : String(err));

function when(iso?: string | null): string {
  return iso ? new Date(iso).toLocaleString() : '—';
}

/** The dataset as a JSONL file, as it's uploaded. */
function download(view: GoldenDatasetView) {
  const text = (view.dataset?.questions ?? []).map(q => JSON.stringify(q)).join('\n') + '\n';
  const url = URL.createObjectURL(new Blob([text], { type: 'application/jsonl' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `${view.useCaseId}-golden-dataset.jsonl`;
  link.click();
  URL.revokeObjectURL(url);
}

/**
 * A use case's golden dataset for the nightly evaluation: its questions, the
 * last evaluation's scores against their thresholds, and upload, download,
 * delete and "run now".
 */
export default function GoldenDataset({ useCaseId, showToast }: Props) {
  const [view, setView] = useState<GoldenDatasetView | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<'upload' | 'delete' | 'run' | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      setView(await getGoldenDataset(useCaseId));
      setLoadError(null);
    } catch (err) {
      setLoadError(message(err));
    }
  }, [useCaseId]);

  useEffect(() => { load(); }, [load]);

  async function upload(file: File) {
    setProblems([]);
    setWarnings([]);
    if (!file.name.toLowerCase().endsWith('.jsonl')) {
      setProblems(['Choose a .jsonl file: one JSON object per line, each with a question and its ground_truth.']);
      return;
    }
    if (view && (file.size === 0 || file.size > view.maxUploadBytes)) {
      setProblems([`The file must be from 1 byte to ${Math.round(view.maxUploadBytes / 1024)} KB.`]);
      return;
    }
    if (view?.dataset && !window.confirm(`Replace the ${view.dataset.count} questions now in the golden dataset?`)) {
      return;
    }
    setBusy('upload');
    try {
      const saved = await uploadGoldenDataset(useCaseId, file);
      setWarnings(saved.warnings);
      showToast(`Golden dataset saved: ${saved.count} question${saved.count === 1 ? '' : 's'}.`, 'success');
      await load();
    } catch (err) {
      const listed = err instanceof ApiError ? err.details?.problems : undefined;
      setProblems(listed?.length ? listed : [message(err)]);
      showToast(err instanceof ApiError && listed?.length ? 'The golden dataset wasn’t saved.' : message(err), 'error');
    } finally {
      setBusy(null);
    }
  }

  async function remove() {
    if (!window.confirm('Delete the golden dataset? The use case stops being evaluated each night.')) return;
    setBusy('delete');
    try {
      await deleteGoldenDataset(useCaseId);
      showToast('Golden dataset deleted.', 'success');
      await load();
    } catch (err) {
      showToast(message(err), 'error');
    } finally {
      setBusy(null);
    }
  }

  async function run() {
    setBusy('run');
    try {
      await runEvaluation(useCaseId);
      showToast('Evaluation started. It takes a few minutes; choose Refresh to see the result.', 'info');
    } catch (err) {
      showToast(message(err), 'error');
    } finally {
      setBusy(null);
    }
  }

  const last = view?.lastEvaluation;

  return (
    <section aria-labelledby="golden-title">
      <h2 className="form-section" id="golden-title">Golden dataset</h2>
      <p className="page-note">
        Questions with their correct answers, asked of this use case every night to score what it finds and
        answers. Without one, the use case isn&apos;t evaluated.
      </p>

      {loadError && <div className="empty-state" role="alert"><p>{loadError}</p></div>}
      {view === null && !loadError && <div className="loading-state">Loading the golden dataset…</div>}

      {view !== null && !view.evaluable && (
        <div className="empty-state"><p>{view.notEvaluableReason}</p></div>
      )}

      {view !== null && view.evaluable && (
        <>
          <div className="page-actions">
            <input ref={fileInput} type="file" hidden aria-label="Golden dataset file" accept=".jsonl"
              onChange={e => {
                const chosen = e.target.files?.[0];
                e.target.value = '';
                if (chosen) upload(chosen);
              }} />
            <button className="btn-primary" onClick={() => fileInput.current?.click()} disabled={busy !== null}>
              {busy === 'upload' ? 'Uploading…' : view.dataset ? 'Replace dataset' : 'Upload dataset'}
            </button>
            {view.dataset && (
              <>
                <button className="btn-secondary" onClick={run} disabled={busy !== null}>
                  {busy === 'run' ? 'Starting…' : 'Run evaluation now'}
                </button>
                <button className="btn-secondary" onClick={() => download(view)} disabled={busy !== null}>
                  Download
                </button>
                <button className="btn-ghost" onClick={remove} disabled={busy !== null}>
                  {busy === 'delete' ? 'Deleting…' : 'Delete dataset'}
                </button>
              </>
            )}
            <button className="btn-ghost" onClick={load} disabled={busy !== null}>Refresh</button>
          </div>

          {problems.length > 0 && (
            <div className="field-error" role="alert">
              <p>The file wasn&apos;t saved; the dataset is unchanged:</p>
              <ul>{problems.map(p => <li key={p}>{p}</li>)}</ul>
            </div>
          )}
          {warnings.length > 0 && (
            <ul className="page-note">{warnings.map(w => <li key={w}>{w}</li>)}</ul>
          )}

          {!view.dataset ? (
            <div className="empty-state">
              <p>
                No golden dataset. Upload a .jsonl file of up to {view.maxQuestions} lines, each
                like {'{"question": "…", "ground_truth": "…"}'}, with questions this use case&apos;s documents answer.
              </p>
            </div>
          ) : (
            <>
              <p className="page-note">
                {view.dataset.count} question{view.dataset.count === 1 ? '' : 's'}, uploaded {when(view.dataset.uploadedAt)}
                {view.dataset.uploadedBy ? ` by ${view.dataset.uploadedBy}` : ''}.
              </p>
              <h3 className="form-subsection">Last evaluation</h3>
              {!last && <p className="page-note">Not evaluated yet. It runs each night, or choose Run evaluation now.</p>}
              {last?.status === 'failed' && (
                <p className="field-error" role="alert">
                  The evaluation of {when(last.evaluatedAt)} failed: {last.error}
                </p>
              )}
              {last?.status === 'completed' && (
                <>
                  <p className="page-note">
                    {when(last.evaluatedAt)}, answered with {last.model ?? '—'} and scored by {last.judgeModel ?? '—'}
                    {last.questionsFailed ? `; ${last.questionsFailed} question(s) got no answer` : ''}.
                  </p>
                  <table className="data-table">
                    <thead><tr><th>Metric</th><th>Score</th><th>Alarm below</th></tr></thead>
                    <tbody>
                      {METRICS.map(([key, label]) => {
                        const score = last.ragasScores?.[key];
                        const threshold = last.thresholds?.[key];
                        const low = score !== undefined && threshold !== undefined && score < threshold;
                        return (
                          <tr key={key}>
                            <td>{label}</td>
                            <td>
                              {score === undefined ? 'Not scored' : (
                                <span className={`score-badge ${low ? 'score--low' : 'score--high'}`}>
                                  {score.toFixed(2)}
                                </span>
                              )}
                            </td>
                            <td>{threshold?.toFixed(2) ?? '—'}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </>
              )}
              <h3 className="form-subsection">Questions</h3>
              <table className="data-table">
                <thead><tr><th>Question</th><th>Correct answer</th></tr></thead>
                <tbody>
                  {view.dataset.questions.map((q, i) => (
                    <tr key={i}>
                      <td className="col-query" title={q.question}>{q.question}</td>
                      <td className="col-query" title={q.ground_truth}>{q.ground_truth ?? 'None: context recall isn’t scored'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </>
      )}
    </section>
  );
}
