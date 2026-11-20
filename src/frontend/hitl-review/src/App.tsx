import { useState, useEffect, useCallback, useRef } from 'react';
import * as Auth from './auth';
import ReviewList from './components/ReviewList';
import ReviewDetail from './components/ReviewDetail';
import UseCaseList, { DEFAULT_VIEW, type ListView } from './components/UseCaseList';
import UseCaseForm from './components/UseCaseForm';
import UseCaseDocuments from './components/UseCaseDocuments';
import { getReview } from './api';
import { currentRoles, type Roles } from './roles';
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

type Screen = 'loading' | 'login' | 'no-role' | 'list' | 'detail' | 'use-cases' | 'use-case-form'
  | 'use-case-documents';

type ToastType = 'success' | 'error' | 'info';

interface ToastState {
  message: string;
  type: ToastType;
}

/**
 * Admin console: Cognito sign-in, then the review queue for reviewers and the use
 * case registry for administrators. Tabs follow the user's groups; the API checks
 * every request itself.
 */
export default function App() {
  const [screen, setScreen] = useState<Screen>('loading');
  const [email, setEmail] = useState('');
  const [roles, setRoles] = useState<Roles>({ admin: false, reviewer: false });
  const [selectedReview, setSelectedReview] = useState<Review | null>(null);
  const [editingUseCase, setEditingUseCase] = useState<string | null>(null);
  // A new use case's form, started from this registered one
  const [copyingUseCase, setCopyingUseCase] = useState<string | null>(null);
  // Kept while the form is open, so the list comes back searched and sorted as it was
  const [listView, setListView] = useState<ListView>(DEFAULT_VIEW);
  const [savedUseCase, setSavedUseCase] = useState<string | null>(null);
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
      const userRoles = currentRoles();
      setRoles(userRoles);
      if (!userRoles.reviewer) {
        // Neither a reviewer nor an administrator (administrators count as reviewers)
        setScreen('no-role');
        return;
      }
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
    // Errors stay until dismissed, so there's time to read them
    if (type !== 'error') toastTimer.current = setTimeout(() => setToast(null), 3500);
  }, []);

  function openReview(review: Review) {
    setSelectedReview(review);
    setScreen('detail');
  }

  function backToList() {
    setSelectedReview(null);
    setScreen('list');
  }

  function openUseCaseForm(useCaseId: string | null, copyFrom: string | null = null) {
    setEditingUseCase(useCaseId);
    setCopyingUseCase(copyFrom);
    setSavedUseCase(null);
    setScreen('use-case-form');
  }

  if (screen === 'loading') return null;

  const reviewsTab = screen === 'list' || screen === 'detail';
  const useCasesTab = screen === 'use-cases' || screen === 'use-case-form' || screen === 'use-case-documents';

  return (
    <>
      {screen !== 'login' && (
        <header className="topbar">
          <div className="topbar-brand">
            <div className="brand-icon">⚡</div>
            <span className="brand-name">GenAI Platform Accelerator</span>
            <span className="brand-sep">/</span>
            <span className="brand-section">Admin Console</span>
            {roles.admin && (
              <nav className="tabs" aria-label="Sections">
                <button className={`tab${reviewsTab ? ' tab--active' : ''}`} aria-current={reviewsTab ? 'page' : undefined}
                  onClick={backToList}>
                  Reviews
                </button>
                <button className={`tab${useCasesTab ? ' tab--active' : ''}`} aria-current={useCasesTab ? 'page' : undefined}
                  onClick={() => setScreen('use-cases')}>
                  Use cases
                </button>
              </nav>
            )}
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
            <h1>HITL and Admin Portal</h1>
            <p className="login-subtitle">
              Review AI answers that need a human check, and manage use cases and their documents.
            </p>
            <button className="btn-primary" onClick={() => Auth.startLogin()}>
              Sign in with SSO
            </button>
          </div>
        </div>
      )}

      {screen === 'no-role' && (
        <div className="screen">
          <div className="page-container">
            <div className="empty-state">
              <h2>No access yet</h2>
              <p>
                Your account isn&apos;t in a reviewer or administrator group. Ask an administrator to add
                you, then sign out and sign in again.
              </p>
            </div>
          </div>
        </div>
      )}

      {screen === 'use-cases' && (
        <UseCaseList onNew={() => openUseCaseForm(null)} onEdit={id => openUseCaseForm(id)}
          onCopy={id => openUseCaseForm(null, id)}
          onDocuments={id => { setEditingUseCase(id); setScreen('use-case-documents'); }}
          showToast={triggerToast}
          view={listView} onViewChange={setListView} highlight={savedUseCase} />
      )}

      {screen === 'use-case-form' && (
        <UseCaseForm
          useCaseId={editingUseCase}
          copyFrom={copyingUseCase}
          onDone={id => { setSavedUseCase(id); setScreen('use-cases'); }}
          onCancel={() => setScreen('use-cases')}
          showToast={triggerToast}
        />
      )}

      {screen === 'use-case-documents' && editingUseCase && (
        <UseCaseDocuments useCaseId={editingUseCase} onBack={() => setScreen('use-cases')} showToast={triggerToast} />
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
        <div
          className={`toast toast--visible toast--${toast.type}`}
          role={toast.type === 'error' ? 'alert' : 'status'}
        >
          <span>{toast.message}</span>
          {toast.type === 'error' && (
            <button className="toast-close" aria-label="Dismiss" onClick={() => setToast(null)}>
              ×
            </button>
          )}
        </div>
      )}
    </>
  );
}
