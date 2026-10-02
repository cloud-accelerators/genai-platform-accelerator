import { useState, useEffect, useCallback, useRef } from 'react';
import * as Auth from './auth';
import ChatScreen from './components/ChatScreen';

type AppScreen = 'loading' | 'login' | 'chat';

type ToastType = 'success' | 'error' | 'info';

interface ToastState {
  message: string;
  type: ToastType;
}

/** CFO dashboard app: Cognito sign-in, then the chat screen. */
export default function App() {
  const [screen, setScreen] = useState<AppScreen>('loading');
  const [email, setEmail] = useState('');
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
      const userEmail = Auth.getEmail();
      if (userEmail) {
        setEmail(userEmail);
        setScreen('chat');
      } else {
        setScreen('login');
      }
    }
    init();
  }, []);

  const triggerToast = useCallback((message: string, type: ToastType = 'info') => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    setToast({ message, type });
    toastTimer.current = setTimeout(() => setToast(null), 4000);
  }, []);

  if (screen === 'loading') return null;

  return (
    <>
      {screen === 'login' && (
        <div id="screen-login" className="screen">
          <div className="login-card">
            <div className="login-logo">⚡</div>
            <h1>CFO AI Assistant</h1>
            <p className="login-subtitle">
              Ask questions about financial reports, budget variances, policy documents, and
              business data.
            </p>
            <button className="btn-primary" onClick={() => Auth.startLogin()}>
              Sign in with SSO
            </button>
          </div>
        </div>
      )}

      {screen === 'chat' && (
        <ChatScreen email={email} showToast={triggerToast} onSignOut={() => Auth.signOut()} />
      )}

      {toast && (
        <div className={`toast toast--visible toast--${toast.type}`} aria-live="polite">
          {toast.message}
        </div>
      )}
    </>
  );
}
