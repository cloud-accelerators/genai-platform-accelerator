import { useState, useEffect } from 'react';
import { listReviews, getReview } from '../api';
import type { Review } from '../types';
import config from '../config';
import { isOwnReview, windowPassed } from '../reviewStatus';

interface Props {
  onOpenReview: (review: Review) => void;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

type LoadState = 'loading' | 'empty' | 'loaded';

// GET /hitl returns at most this many reviews, the newest first
const REVIEW_LIMIT = 50;

function scoreClass(score: number | null): string {
  if (score == null) return '';
  if (score >= 4) return 'score--high';
  if (score >= 3) return 'score--mid';
  return 'score--low';
}

function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}

function truncate(str: string, max: number): string {
  return str.length > max ? str.slice(0, max) + '…' : str;
}

/** The pending review queue; selecting a row opens that review. */
export default function ReviewList({ onOpenReview, showToast }: Props) {
  const [reviews, setReviews] = useState<Review[]>([]);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [openingId, setOpeningId] = useState<string | null>(null);

  async function load() {
    setLoadState('loading');
    try {
      const data = await listReviews();
      setReviews(data);
      setLoadState(data.length === 0 ? 'empty' : 'loaded');
    } catch (err) {
      showToast(
        `Failed to load reviews: ${err instanceof Error ? err.message : String(err)}`,
        'error',
      );
      setLoadState('empty');
    }
  }

  useEffect(() => {
    load();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function handleOpen(review: Review) {
    setOpeningId(review.reviewId);
    try {
      // Fetch full detail in case list returned summary-only fields
      const full = review.draftAnswer ? review : await getReview(review.reviewId);
      onOpenReview(full);
    } catch (err) {
      showToast(
        `Failed to load review: ${err instanceof Error ? err.message : String(err)}`,
        'error',
      );
    } finally {
      setOpeningId(null);
    }
  }

  return (
    <div className="screen" id="screen-list">
      <div className="page-container">
        <div className="page-header">
          <div>
            <h1 className="page-title">Pending Reviews</h1>
            <p className="page-subtitle">Low-confidence AI responses awaiting expert validation</p>
          </div>
          <div className="page-actions">
            <div className="stat-chip">
              <span>{loadState === 'loaded' ? reviews.length : '—'}</span> pending
            </div>
            <button className="btn-secondary" onClick={load} disabled={loadState === 'loading'}>
              Refresh
            </button>
          </div>
        </div>

        {loadState === 'loading' && (
          <div className="loading-state">Loading reviews…</div>
        )}

        {loadState === 'empty' && (
          <div className="empty-state">
            <div className="empty-icon">✓</div>
            <h2>All caught up</h2>
            <p>No pending reviews right now.</p>
          </div>
        )}

        {loadState === 'loaded' && reviews.length >= REVIEW_LIMIT && (
          <p className="page-note">
            Showing the newest {REVIEW_LIMIT} reviews waiting. Decide some to see older ones.
          </p>
        )}

        {loadState === 'loaded' && (
          <table className="data-table">
            <thead>
              <tr>
                <th>Query</th>
                <th>Use Case</th>
                <th>Judge Score</th>
                <th>Submitted</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {reviews.map(r => (
                <tr key={r.reviewId}>
                  <td className="col-query" title={r.query}>
                    {truncate(r.query ?? '', 80)}
                    {isOwnReview(r) && (
                      <span
                        className="review-tag"
                        title="Your own question: another reviewer must decide it"
                      >
                        Your question
                      </span>
                    )}
                  </td>
                  <td>
                    <span className="use-case-chip">{r.useCaseId ?? '—'}</span>
                  </td>
                  <td>
                    <span className={`score-badge ${scoreClass(r.judgeScore)}`}>
                      {r.judgeScore ?? '—'}/5
                    </span>
                  </td>
                  <td className="col-date">
                    {formatDate(r.createdAt)}
                    {windowPassed(r) && (
                      <span
                        className="review-tag review-tag--muted"
                        title={`Waiting more than ${config.hitlTimeoutHours} hours: the user is no longer waiting and won't be told the decision`}
                      >
                        Window passed
                      </span>
                    )}
                  </td>
                  <td>
                    <button
                      className="btn-review"
                      onClick={() => handleOpen(r)}
                      disabled={openingId === r.reviewId}
                    >
                      {openingId === r.reviewId ? 'Loading…' : isOwnReview(r) ? 'View →' : 'Review →'}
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
