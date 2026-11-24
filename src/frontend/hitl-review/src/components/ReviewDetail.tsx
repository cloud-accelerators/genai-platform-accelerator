import { useState } from 'react';
import { submitReview } from '../api';
import type { Review } from '../types';
import config from '../config';
import { isOwnReview, windowPassed } from '../reviewStatus';

interface Props {
  review: Review;
  onBack: () => void;
  onSubmitted: () => void;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

function scoreClass(score: number | null): string {
  if (score == null) return '';
  if (score >= 4) return 'score--high';
  if (score >= 3) return 'score--mid';
  return 'score--low';
}

/** One review: the query, draft answer and judge reasoning, with the approve/reject form. */
export default function ReviewDetail({ review, onBack, onSubmitted, showToast }: Props) {
  const [correctedAnswer, setCorrectedAnswer] = useState('');
  const [reviewerNotes, setReviewerNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(action: 'approve' | 'reject') {
    setSubmitting(true);
    try {
      await submitReview(review.reviewId, action, correctedAnswer, reviewerNotes);
      showToast(action === 'approve' ? 'Review approved.' : 'Review rejected.', 'success');
      onSubmitted();
    } catch (err) {
      showToast(
        `Failed to submit: ${err instanceof Error ? err.message : String(err)}`,
        'error',
      );
      setSubmitting(false);
    }
  }

  return (
    <div className="screen" id="screen-detail">
      <div className="page-container">
        <button className="btn-ghost back-btn" onClick={onBack}>
          ← Back to list
        </button>

        <div className="detail-grid">
          <div className="detail-main">
            <div className="detail-header">
              <div>
                <span className="detail-id">{review.reviewId}</span>
                <h1>{review.useCaseId ?? 'Unknown use case'}</h1>
              </div>
              <div className={`score-badge score-badge--lg ${scoreClass(review.judgeScore)}`}>
                Judge: {review.judgeScore ?? '—'}/5
              </div>
            </div>

            <section className="detail-section">
              <h2>Query</h2>
              <div className="content-box">{review.query ?? '(no query recorded)'}</div>
            </section>

            <section className="detail-section">
              <h2>AI Draft Answer</h2>
              <div className="content-box">{review.draftAnswer ?? '(no draft recorded)'}</div>
            </section>

            <section className="detail-section">
              <h2>Judge Reasoning</h2>
              <div className="content-box muted">
                {review.judgeReasoning ?? 'No reasoning provided.'}
              </div>
            </section>

            <section className="detail-section">
              <h2>Retrieved Sources</h2>
              <ul className="sources-list">
                {(review.sources ?? []).length === 0 ? (
                  <li className="muted">No sources recorded</li>
                ) : (
                  review.sources.map((s, i) => <li key={i}>{s}</li>)
                )}
              </ul>
            </section>
          </div>

          <aside className="detail-sidebar">
            {isOwnReview(review) ? (
              <div className="review-panel">
                <h2>Your Question</h2>
                <p className="review-notice">
                  This review is of your own question, so another reviewer must decide it. No one
                  decides their own, administrators included.
                </p>
              </div>
            ) : (
              <div className="review-panel">
                <h2>Your Decision</h2>

                {windowPassed(review) && (
                  <p className="review-notice">
                    This review has waited more than {config.hitlTimeoutHours} hours, so the user is no
                    longer waiting and won&apos;t be told the decision. It still counts: the user&apos;s
                    conversation shows it, and an approved answer still goes into the knowledge base.
                  </p>
                )}

                <div className="form-group">
                  <label>
                    Corrected Answer
                    <span className="label-hint">
                      Optional. Leave blank to approve the draft as it is. On approve, this answer
                      (or the draft) goes to the user and into the knowledge base; on reject it isn&apos;t used.
                    </span>
                  </label>
                  <textarea
                    rows={8}
                    value={correctedAnswer}
                    onChange={e => setCorrectedAnswer(e.target.value)}
                    placeholder="The full answer the user should get, only if the draft is wrong…"
                    disabled={submitting}
                  />
                </div>

                <div className="form-group">
                  <label>
                    Reviewer Notes
                    <span className="label-hint">Optional — surfaced in the feedback loop</span>
                  </label>
                  <textarea
                    rows={3}
                    value={reviewerNotes}
                    onChange={e => setReviewerNotes(e.target.value)}
                    placeholder="Add context or reasoning for this decision…"
                    disabled={submitting}
                  />
                </div>

                <div className="review-actions">
                  <button
                    className="btn-approve"
                    disabled={submitting}
                    onClick={() => handleSubmit('approve')}
                  >
                    Approve
                  </button>
                  <button
                    className="btn-reject"
                    disabled={submitting}
                    onClick={() => handleSubmit('reject')}
                  >
                    Reject
                  </button>
                </div>

                {submitting && <div className="submitting-state">Submitting…</div>}
              </div>
            )}
          </aside>
        </div>
      </div>
    </div>
  );
}
