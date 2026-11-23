import { useState, useEffect, useCallback, useRef } from 'react';
import {
  listDocuments, uploadDocument, deleteDocument, listReviewedAnswers, deleteReviewedAnswer, getUseCase,
} from '../api';
import type { DocumentStatus, ReviewedAnswer, UseCaseDocument } from '../types';
import GoldenDataset from './GoldenDataset';

interface Props {
  useCaseId: string;
  onBack: () => void;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

/** Statuses that change by themselves, so the list is refreshed while any is shown. */
const IN_PROGRESS: DocumentStatus[] = ['QUEUED', 'PROCESSING', 'SYNCING', 'WAITING_FOR_SYNC', 'DELETING'];
const REFRESH_MS = 5000;

const STATUS_TEXT: Record<DocumentStatus, string> = {
  QUEUED: 'Waiting',
  PROCESSING: 'Indexing',
  COMPLETE: 'Indexed',
  FAILED: 'Failed',
  SYNCING: 'Syncing',
  WAITING_FOR_SYNC: 'Waiting for sync',
  DELETING: 'Removing',
};

function statusClass(status: DocumentStatus): string {
  if (status === 'COMPLETE') return 'score--high';
  if (status === 'FAILED') return 'score--low';
  return 'score--mid';
}

function sizeText(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function when(iso?: string | null): string {
  return iso ? new Date(iso).toLocaleString() : '—';
}

const message = (err: unknown) => (err instanceof Error ? err.message : String(err));

/**
 * A use case's documents, reviewed answers and golden dataset: upload and delete
 * documents, see whether each is indexed, stop a reviewed answer being used, and
 * manage the questions the nightly evaluation asks.
 */
export default function UseCaseDocuments({ useCaseId, onBack, showToast }: Props) {
  const [documents, setDocuments] = useState<UseCaseDocument[] | null>(null);
  const [docsToken, setDocsToken] = useState<string | null>(null);
  const [fileTypes, setFileTypes] = useState<string[]>([]);
  const [maxBytes, setMaxBytes] = useState(0);
  const [answers, setAnswers] = useState<ReviewedAnswer[] | null>(null);
  const [answersToken, setAnswersToken] = useState<string | null>(null);
  const [uploading, setUploading] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  // The index it searches, and the other use cases searching it too, whose documents it also answers from
  const [index, setIndex] = useState<{ name: string; sharedWith: string[] } | null>(null);

  useEffect(() => {
    getUseCase(useCaseId)
      .then(uc => setIndex({ name: String(uc.knowledgeIndexName || useCaseId), sharedWith: uc.indexSharedWith ?? [] }))
      .catch(() => setIndex(null));
  }, [useCaseId]);

  const loadDocuments = useCallback(async () => {
    try {
      const page = await listDocuments(useCaseId);
      setDocuments(page.documents);
      setDocsToken(page.nextToken);
      setFileTypes(page.fileTypes);
      setMaxBytes(page.maxUploadBytes);
      setLoadError(null);
    } catch (err) {
      setLoadError(message(err));
    }
  }, [useCaseId]);

  const loadAnswers = useCallback(async () => {
    try {
      const page = await listReviewedAnswers(useCaseId);
      setAnswers(page.corrections);
      setAnswersToken(page.nextToken);
    } catch (err) {
      setLoadError(message(err));
    }
  }, [useCaseId]);

  useEffect(() => {
    loadDocuments();
    loadAnswers();
  }, [loadDocuments, loadAnswers]);

  // Refresh while documents are being indexed or removed
  const working = (documents ?? []).some(d => IN_PROGRESS.includes(d.status)) || uploading.length > 0;
  useEffect(() => {
    if (!working) return undefined;
    const timer = setInterval(loadDocuments, REFRESH_MS);
    return () => clearInterval(timer);
  }, [working, loadDocuments]);

  async function moreDocuments() {
    try {
      const page = await listDocuments(useCaseId, docsToken);
      setDocuments(d => [...(d ?? []), ...page.documents]);
      setDocsToken(page.nextToken);
    } catch (err) {
      showToast(message(err), 'error');
    }
  }

  async function moreAnswers() {
    try {
      const page = await listReviewedAnswers(useCaseId, answersToken);
      setAnswers(a => [...(a ?? []), ...page.corrections]);
      setAnswersToken(page.nextToken);
    } catch (err) {
      showToast(message(err), 'error');
    }
  }

  async function upload(files: File[]) {
    const extension = (name: string) => (name.includes('.') ? name.split('.').pop()!.toLowerCase() : '');
    const wrongType = files.filter(f => !fileTypes.includes(extension(f.name)));
    const tooBig = files.filter(f => f.size > maxBytes || f.size === 0);
    if (wrongType.length || tooBig.length) {
      const problems = [
        ...wrongType.map(f => `${f.name}: this use case's documents can be ${fileTypes.map(t => `.${t}`).join(', ')}`),
        ...tooBig.map(f => `${f.name}: files can be up to ${sizeText(maxBytes)}, and not empty`),
      ];
      showToast(problems.join('. '), 'error');
      return;
    }
    const existing = new Set((documents ?? []).map(d => d.name));
    const replacing = files.filter(f => existing.has(f.name)).map(f => f.name);
    if (replacing.length && !window.confirm(`Replace ${replacing.join(', ')}? The new version is indexed in place of the old one.`)) {
      return;
    }
    setUploading(files.map(f => f.name));
    let done = 0;
    for (const file of files) {
      try {
        await uploadDocument(useCaseId, file);
        done += 1;
      } catch (err) {
        showToast(message(err), 'error');
      }
      setUploading(u => u.filter(n => n !== file.name));
    }
    if (done) showToast(`Uploaded ${done} file${done === 1 ? '' : 's'}. Indexing starts in a few seconds.`, 'success');
    await loadDocuments();
  }

  async function removeDocument(doc: UseCaseDocument) {
    if (!window.confirm(`Delete ${doc.name}? Answers stop using it within a minute or two.`)) return;
    setBusy(doc.name);
    try {
      await deleteDocument(useCaseId, doc.name);
      setDocuments(d => (d ?? []).filter(x => x.name !== doc.name));
      showToast(`Deleted ${doc.name}.`, 'success');
    } catch (err) {
      showToast(message(err), 'error');
    } finally {
      setBusy(null);
    }
  }

  async function removeAnswer(answer: ReviewedAnswer) {
    if (!window.confirm('Stop using this reviewed answer? Questions no longer find it. The review itself is kept.')) {
      return;
    }
    setBusy(answer.reviewId);
    try {
      await deleteReviewedAnswer(useCaseId, answer.reviewId);
      setAnswers(a => (a ?? []).filter(x => x.reviewId !== answer.reviewId));
      showToast('Reviewed answer removed.', 'success');
    } catch (err) {
      showToast(message(err), 'error');
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="screen">
      <div className="page-container">
        <button className="btn-ghost back-btn" onClick={onBack}>← Back to use cases</button>
        <div className="page-header">
          <div>
            <h1 className="page-title">Documents</h1>
            <p className="page-subtitle">
              <span className="use-case-chip">{useCaseId}</span>
              {index && index.sharedWith.length > 0 && (
                <span className="shared-index-tag"
                  title={`The ${index.name} index, also searched by ${index.sharedWith.join(', ')}`}>
                  Shared index
                </span>
              )}
            </p>
          </div>
          <div className="page-actions">
            <button className="btn-secondary" onClick={() => { loadDocuments(); loadAnswers(); }}>Refresh</button>
            <input ref={fileInput} type="file" multiple hidden aria-label="Files to upload"
              accept={fileTypes.map(t => `.${t}`).join(',')}
              onChange={e => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = '';
                if (files.length) upload(files);
              }} />
            <button className="btn-primary" onClick={() => fileInput.current?.click()}
              disabled={documents === null || uploading.length > 0}>
              {uploading.length ? `Uploading ${uploading.length}…` : 'Upload'}
            </button>
          </div>
        </div>

        {loadError && <div className="empty-state" role="alert"><p>{loadError}</p></div>}

        {index && index.sharedWith.length > 0 && (
          <p className="page-note" role="note">
            This use case searches the <strong>{index.name}</strong> index, which{' '}
            {index.sharedWith.join(', ')} {index.sharedWith.length === 1 ? 'searches' : 'search'} too. Its answers
            can come from their documents as well as the ones listed here, and theirs from these. Each use
            case&apos;s own documents are listed on its own Documents page.
          </p>
        )}

        {documents === null && !loadError && <div className="loading-state">Loading documents…</div>}

        {documents !== null && (
          <>
            {fileTypes.length > 0 && (
              <p className="page-note">
                Upload {fileTypes.map(t => `.${t}`).join(', ')} files of up to {sizeText(maxBytes)}. Each is
                indexed for this use case a few seconds after it&apos;s uploaded; uploading a file with the same
                name replaces it.
              </p>
            )}
            {documents.length === 0 ? (
              <div className="empty-state"><p>No documents yet. Upload some for this use case to answer from.</p></div>
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Name</th><th>Status</th><th>Chunks</th><th>Size</th><th>Uploaded</th>
                    <th><span className="visually-hidden">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {documents.map(doc => (
                    <tr key={doc.name}>
                      <td>{doc.name}</td>
                      <td>
                        <span className={`score-badge ${statusClass(doc.status)}`}
                          title={doc.errorMessage ?? undefined}>
                          {STATUS_TEXT[doc.status] ?? doc.status}
                        </span>
                        {doc.status === 'FAILED' && doc.errorMessage && (
                          <div className="col-sub">{doc.errorMessage}</div>
                        )}
                      </td>
                      <td>{doc.chunksIndexed ?? '—'}</td>
                      <td>{sizeText(doc.size)}</td>
                      <td className="col-date">
                        {when(doc.uploadedAt)}
                        {doc.uploadedBy && <div className="col-sub">{doc.uploadedBy}</div>}
                      </td>
                      <td className="col-actions">
                        <button className="btn-ghost" onClick={() => removeDocument(doc)} disabled={busy !== null}
                          aria-label={`Delete ${doc.name}`}>
                          {busy === doc.name ? 'Deleting…' : 'Delete'}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {docsToken && <button className="link-btn" onClick={moreDocuments}>Show more documents</button>}
          </>
        )}

        <h2 className="form-section">Reviewed answers</h2>
        <p className="page-note">
          Answers reviewers approved. Questions to this use case find them like documents.
        </p>
        {answers === null && !loadError && <div className="loading-state">Loading reviewed answers…</div>}
        {answers !== null && answers.length === 0 && (
          <div className="empty-state"><p>No reviewed answers.</p></div>
        )}
        {answers !== null && answers.length > 0 && (
          <table className="data-table">
            <thead>
              <tr>
                <th>Question</th><th>Approved answer</th><th>Reviewed</th>
                <th><span className="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {answers.map(a => (
                <tr key={a.reviewId}>
                  <td className="col-query" title={a.question}>{a.question}</td>
                  <td className="col-query" title={a.answer}>{a.answer}</td>
                  <td className="col-date">{when(a.reviewedAt)}</td>
                  <td className="col-actions">
                    <button className="btn-ghost" onClick={() => removeAnswer(a)} disabled={busy !== null}
                      aria-label={`Remove the reviewed answer to ${a.question}`}>
                      {busy === a.reviewId ? 'Removing…' : 'Remove'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {answersToken && <button className="link-btn" onClick={moreAnswers}>Show more reviewed answers</button>}

        <GoldenDataset useCaseId={useCaseId} showToast={showToast} />
      </div>
    </div>
  );
}
