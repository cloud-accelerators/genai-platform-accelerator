import { useState, useEffect, useCallback, useRef } from 'react';
import * as Auth from './auth';
import ReviewList from './components/ReviewList';
import ReviewDetail from './components/ReviewDetail';
import { getReview } from './api';
import type { Review } from './types';

const PENDING_REVIEW_KEY = 'hitl.pendingReviewId';

// Notification emails link to ?reviewId=<id>. The Cognito login redirect drops the
// query string, so the id is parked in sessionStorage until the user is signed in.
// Returns the id to open (if any) once signed in, clearing it from the URL and storage.
function takeDeepLinkReviewId(params: URLSearchParams): string | null {
  const fromUrl = params.get('reviewId');
  try {
    if (fromUrl) sessionStorage.setItem(PENDING_REVIEW_KEY, fromUrl);
    if (!Auth.getEmail()) return null;               // keep it for after login
    const id = fromUrl ?? sessionStorage.getItem(PENDING_REVIEW_KEY);
    sessionStorage.removeItem(PENDING_REVIEW_KEY);
    if (fromUrl) window.history.replaceState(null, '', window.location.pathname);
    return id;
  } catch {
    return Auth.getEmail() ? fromUrl : null;         // storage blocked — URL only
  }
}

type Screen = 'loading' | 'login' | 'list' | 'detail';

type ToastType = 'success' | 'error' | 'info';

interface ToastState {
  message: string;
  type: ToastType;
}

/** HITL reviewer app: Cognito sign-in, then the pending review queue and review detail. */
export default function App() {
  const [screen, setScreen] = useState<Screen>('loading');
  const [email, setEmail] = useState('');
  const [selectedReview, setSelectedReview] = useState<Review | null>(null);
  const [toast, setToast] = useState<ToastState | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    async function init() {
      const params = new URLSearchParams(window.location.search);
      const code = params.get('code');
      if (code) {
        try {
          await Auth.handleCallback(code);
        } catch (err) {
          triggerToast(
            `Authentication error: ${err instanceof Error ? err.message : String(err)}`,
            'error',
          );
          setScreen('login');
          return;
        }
      }
      const deepLinkId = takeDeepLinkReviewId(params);
      const userEmail = Auth.getEmail();
      if (!userEmail) {
        setScreen('login');
        return;
      }
      setEmail(userEmail);
      if (deepLinkId) {
        try {
          setSelectedReview(await getReview(deepLinkId));
          setScreen('detail');
          return;
        } catch (err) {
          triggerToast(
            `Could not open review ${deepLinkId}: ${err instanceof Error ? err.message : String(err)}`,
            'error',
          );
        }
      }
      setScreen('list');
    }
    init();
  }, []);

  const triggerToast = useCallback((message: string, type: ToastType = 'info') => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    setToast({ message, type });
    toastTimer.current = setTimeout(() => setToast(null), 3500);
  }, []);

  function openReview(review: Review) {
    setSelectedReview(review);
    setScreen('detail');
  }

  function backToList() {
    setSelectedReview(null);
    setScreen('list');
  }

  if (screen === 'loading') return null;

  return (
    <>
      {screen !== 'login' && (
        <header className="topbar">
          <div className="topbar-brand">
            <div className="brand-icon">⚡</div>
            <span className="brand-name">GenAI Accelerator</span>
            <span className="brand-sep">/</span>
            <span className="brand-section">Human Review</span>
          </div>
          <div className="topbar-user">
            <span>{email}</span>
            <button className="btn-ghost" onClick={() => Auth.signOut()}>
              Sign out
            </button>
          </div>
        </header>
      )}

      {screen === 'login' && (
        <div id="screen-login" className="screen">
          <div className="login-card">
            <div className="login-logo">⚡</div>
            <h1>Human Review Portal</h1>
            <p className="login-subtitle">
              Review AI-generated responses that require human validation before delivery.
            </p>
            <button className="btn-primary" onClick={() => Auth.startLogin()}>
              Sign in with SSO
            </button>
          </div>
        </div>
      )}

      {screen === 'list' && (
        <ReviewList onOpenReview={openReview} showToast={triggerToast} />
      )}

      {screen === 'detail' && selectedReview && (
        <ReviewDetail
          review={selectedReview}
          onBack={backToList}
          onSubmitted={backToList}
          showToast={triggerToast}
        />
      )}

      {toast && (
        <div className={`toast toast--visible toast--${toast.type}`} aria-live="polite">
          {toast.message}
        </div>
      )}
    </>
  );
}
