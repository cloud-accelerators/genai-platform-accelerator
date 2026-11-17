import { useState, useEffect, useRef, useCallback } from 'react';
import { listUseCases, sendQuery, listSessions, getSession, deleteSession } from '../api';
import config from '../config';
import type { UseCase, Message, SessionSummary, Turn } from '../types';

interface Props {
  email: string;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
  onSignOut: () => void;
}

/** How often an open conversation with answers in review checks for the reviewers' decisions. */
export const REVIEW_POLL_MS = 30_000;

// Shown when a use case has no description of its own
const DEFAULT_WELCOME = 'Ask a question to get started.';

let msgCounter = 0;
function nextId() {
  return String(++msgCounter);
}

function scoreClass(score: number | null | undefined): string {
  if (score == null) return '';
  if (score >= 4) return 'meta--score-high';
  if (score >= 3) return 'meta--score-mid';
  return 'meta--score-low';
}

/** When a conversation was last used: the time today, otherwise the date. */
function whenUsed(iso: string, now = new Date()): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return '';
  return when.toDateString() === now.toDateString()
    ? when.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
    : when.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
}

/** A conversation's turn as a chat message, with its review status. */
function turnMessage(t: Turn): Message {
  return {
    id: nextId(), role: t.role, content: t.content,
    ...(t.role === 'assistant' && {
      meta: { requestId: t.requestId, review: t.review, reviewerNotes: t.reviewerNotes },
    }),
  };
}

function renderMarkdown(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.*?)\*/g, '<em>$1</em>')
    .replace(/\n\n/g, '</p><p>')
    .replace(/\n/g, '<br>');
}

/** Chat with a chosen use case, showing judge score, cache and escalation status for each answer. */
export default function ChatScreen({ email, showToast, onSignOut }: Props) {
  const [useCases, setUseCases] = useState<UseCase[]>([]);
  const [selectedUseCaseId, setSelectedUseCaseId] = useState(config.defaultUseCaseId);
  const [chatTitle, setChatTitle] = useState('Use case chat');
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [inputValue, setInputValue] = useState('');
  const [isThinking, setIsThinking] = useState(false);
  const [loadError, setLoadError] = useState(false);
  // The caller's past conversations, newest first; null until loaded, or if they couldn't be
  const [sessions, setSessions] = useState<SessionSummary[] | null>(null);
  const [sessionsError, setSessionsError] = useState(false);
  // Counts conversations, so an answer that arrives after the user has moved on
  // to another conversation or use case isn't shown in the new one
  const conversation = useRef(0);

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    listUseCases()
      .then(items => {
        if (items.length === 0) return;
        setUseCases(items);
        // Open on the configured use case if it exists, otherwise the first one
        const start = items.find(uc => uc.useCaseId === config.defaultUseCaseId) ?? items[0];
        setSelectedUseCaseId(start.useCaseId);
        setChatTitle(start.displayName ?? start.useCaseId);
      })
      .catch(err => {
        // Say why, rather than looking like an empty registry: a refusal (403) or an outage
        setLoadError(true);
        showToast(`Couldn't load the use cases: ${err instanceof Error ? err.message : String(err)}`, 'error');
      });
  }, []);

  const refreshSessions = useCallback(() => {
    listSessions()
      .then(items => { setSessions(items); setSessionsError(false); })
      .catch(() => setSessionsError(true));
  }, []);

  useEffect(refreshSessions, [refreshSessions]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isThinking]);

  // While answers in this conversation wait for review, check for the decisions
  const waiting = messages.some(m => m.meta?.review === 'PENDING');
  const messagesNow = useRef(messages);
  messagesNow.current = messages;
  useEffect(() => {
    if (!waiting || !sessionId) return;
    const checking = conversation.current;
    const timer = setInterval(() => {
      getSession(sessionId)
        .then(session => {
          if (checking !== conversation.current) return;
          const decided = new Map(session.turns
            .filter(t => t.requestId && t.review && t.review !== 'PENDING')
            .map(t => [t.requestId, t]));
          const pending = (m: Message) =>
            m.meta?.review === 'PENDING' && m.meta.requestId ? decided.get(m.meta.requestId) : undefined;
          if (!messagesNow.current.some(pending)) return;
          setMessages(prev => prev.map(m => {
            const t = pending(m);
            return t ? { ...m, content: t.content,
                         meta: { ...m.meta, escalated: false, review: t.review, reviewerNotes: t.reviewerNotes } }
                     : m;
          }));
          showToast('An expert has reviewed your question.', 'info');
        })
        .catch(() => { /* try again at the next check */ });
    }, REVIEW_POLL_MS);
    return () => clearInterval(timer);
  }, [waiting, sessionId, showToast]);

  const startNewChat = useCallback(() => {
    conversation.current += 1;
    setIsThinking(false);
    setIsLoading(false);
    setMessages([]);
    setSessionId(null);
    setInputValue('');
    inputRef.current?.focus();
  }, []);

  async function openSession(s: SessionSummary) {
    if (s.sessionId === sessionId) return;
    const useCase = useCases.find(uc => uc.useCaseId === s.useCaseId);
    if (!useCase) {
      showToast('That assistant is no longer available, so its conversation can\'t be continued.', 'info');
      return;
    }
    startNewChat();
    const opening = conversation.current;
    setSelectedUseCaseId(useCase.useCaseId);
    setChatTitle(useCase.displayName ?? useCase.useCaseId);
    setIsThinking(true);
    try {
      const session = await getSession(s.sessionId);
      if (opening !== conversation.current) return;   // the user has moved on
      setSessionId(session.sessionId);
      setMessages(session.turns.map(turnMessage));
    } catch (err) {
      if (opening !== conversation.current) return;
      const message = err instanceof Error ? err.message : String(err);
      showToast(message.startsWith('404')
        ? 'That conversation has expired or been deleted.'
        : `Couldn't open the conversation: ${message}`, 'error');
      refreshSessions();
    } finally {
      if (opening === conversation.current) setIsThinking(false);
    }
  }

  async function removeSession(s: SessionSummary) {
    if (!window.confirm(`Delete "${s.title}"? This deletes the conversation and what the assistant remembered from it, and can't be undone.`)) return;
    try {
      await deleteSession(s.sessionId);
      setSessions(prev => prev?.filter(x => x.sessionId !== s.sessionId) ?? null);
      if (s.sessionId === sessionId) startNewChat();
      showToast('Conversation deleted.', 'success');
    } catch (err) {
      showToast(`Couldn't delete the conversation: ${err instanceof Error ? err.message : String(err)}`, 'error');
    }
  }

  function handleUseCaseChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const id = e.target.value;
    const label = e.target.options[e.target.selectedIndex].text;
    setSelectedUseCaseId(id);
    setChatTitle(label);
    startNewChat();
  }

  async function handleSend(overrideQuery?: string) {
    const query = (overrideQuery ?? inputValue).trim();
    if (!query || isLoading) return;

    setInputValue('');
    resetInputHeight();
    setIsLoading(true);

    setMessages(prev => [
      ...prev,
      { id: nextId(), role: 'user', content: query },
    ]);
    setIsThinking(true);
    const asked = conversation.current;

    try {
      const result = await sendQuery(selectedUseCaseId, query, sessionId);
      if (asked !== conversation.current) return;   // the user has started another conversation
      setIsThinking(false);

      if (result.sessionId) setSessionId(result.sessionId);
      // A new conversation joins the list, and a continued one moves to the top
      refreshSessions();

      setMessages(prev => [
        ...prev,
        {
          id: nextId(),
          role: 'assistant',
          content: result.answer ?? '(no answer returned)',
          meta: {
            judgeScore: result.judgeScore,
            cached: result.cached,
            escalated: result.escalated,
            sources: result.sources ?? [],
            requestId: result.requestId,
            ...(result.escalated && { review: 'PENDING' as const }),
          },
        },
      ]);

      if (result.escalated) {
        showToast(
          'This response has low confidence and has been escalated for human review.',
          'info',
        );
      }
    } catch (err) {
      if (asked !== conversation.current) return;
      setIsThinking(false);
      setMessages(prev => [
        ...prev,
        {
          id: nextId(),
          role: 'assistant',
          content: `Something went wrong: ${err instanceof Error ? err.message : String(err)}`,
        },
      ]);
      showToast(`Query failed: ${err instanceof Error ? err.message : String(err)}`, 'error');
    } finally {
      if (asked === conversation.current) {
        setIsLoading(false);
        inputRef.current?.focus();
      }
    }
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  }

  function handleInputChange(e: React.ChangeEvent<HTMLTextAreaElement>) {
    setInputValue(e.target.value);
    const el = e.target;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }

  function resetInputHeight() {
    if (inputRef.current) inputRef.current.style.height = 'auto';
  }

  function handleSuggestion(q: string) {
    setInputValue(q);
    inputRef.current?.focus();
    handleSend(q);
  }

  const showWelcome = messages.length === 0 && !isThinking;
  // The welcome text and suggested questions come from the use case's registry record
  const selected = useCases.find(uc => uc.useCaseId === selectedUseCaseId);
  const suggestions = selected?.suggestedQuestions ?? [];

  return (
    <div id="screen-chat" className="screen">
      {/* Sidebar */}
      <aside className="sidebar">
        <div className="sidebar-header">
          <div className="brand">
            <span className="brand-icon">⚡</span>
            <span className="brand-name">Use case chat</span>
          </div>
        </div>

        <div className="sidebar-section">
          <div className="sidebar-label">Use Case</div>
          <select
            className="use-case-select"
            value={selectedUseCaseId}
            onChange={handleUseCaseChange}
            title="Select an AI use case"
          >
            {useCases.length === 0 ? (
              <option value={config.defaultUseCaseId}>
                {loadError ? "Couldn't load use cases" : 'No use cases registered'}
              </option>
            ) : (
              useCases.map(uc => (
                <option key={uc.useCaseId} value={uc.useCaseId}>
                  {uc.displayName ?? uc.useCaseId}
                </option>
              ))
            )}
          </select>
        </div>

        <div className="sidebar-section">
          <button className="btn-new-chat" onClick={startNewChat}>
            + New conversation
          </button>
        </div>

        <div className="sidebar-section sidebar-section--conversations">
          <div className="sidebar-label">Conversations</div>
          {sessionsError && <div className="sessions-note">Couldn't load your conversations</div>}
          {sessions?.length === 0 && <div className="sessions-note">None yet</div>}
          <ul className="sessions">
            {sessions?.map(s => {
              const useCase = useCases.find(uc => uc.useCaseId === s.useCaseId);
              return (
                <li key={s.sessionId} className={`session${s.sessionId === sessionId ? ' session--active' : ''}`}>
                  <button className="session-open" onClick={() => openSession(s)}
                    title={useCase ? s.title : `${s.title} (this assistant is no longer available)`}>
                    <span className="session-title">{s.title || 'Untitled'}</span>
                    <span className="session-meta">
                      {useCase?.displayName ?? s.useCaseId} · {whenUsed(s.updatedAt)}
                    </span>
                  </button>
                  <button className="session-delete" onClick={() => removeSession(s)}
                    aria-label={`Delete conversation: ${s.title}`} title="Delete conversation">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d="M3 6h18" />
                      <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                      <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
                      <path d="M10 11v6M14 11v6" />
                    </svg>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>

        <div className="sidebar-footer">
          <div className="user-row">
            <span className="user-icon">👤</span>
            <span className="user-email" title={email}>{email}</span>
            <button className="btn-icon" onClick={onSignOut} title="Sign out">⏎</button>
          </div>
        </div>
      </aside>

      {/* Chat area */}
      <div className="chat-area">
        <div className="chat-header">
          <h1>{chatTitle}</h1>
        </div>

        {/* Welcome screen */}
        {showWelcome && (
          <div className="welcome-message">
            <div className="welcome-icon">💬</div>
            <h2>How can I help?</h2>
            <p>{selected?.description || DEFAULT_WELCOME}</p>
            {suggestions.length > 0 && (
              <div className="suggested-queries">
                {suggestions.map(q => (
                  <button key={q} className="suggestion" onClick={() => handleSuggestion(q)}>
                    {q}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Message thread */}
        {!showWelcome && (
          <div className="messages">
            {messages.map(msg => (
              <div key={msg.id} className={`message message--${msg.role}`}>
                {msg.role === 'user' ? (
                  <div className="bubble bubble--user">
                    <div className="message-text">{msg.content}</div>
                  </div>
                ) : (
                  <div className="bubble bubble--assistant">
                    <div
                      className="message-text"
                      dangerouslySetInnerHTML={{ __html: `<p>${renderMarkdown(msg.content)}</p>` }}
                    />

                    {msg.meta?.sources && msg.meta.sources.length > 0 && (
                      <div className="sources">
                        <div className="sources-label">Sources</div>
                        <div className="sources-chips">
                          {msg.meta.sources.map((s, i) => (
                            <span key={i} className="source-chip" title={s}>{s}</span>
                          ))}
                        </div>
                      </div>
                    )}

                    {msg.meta?.review === 'REJECTED' && msg.meta.reviewerNotes && (
                      <div className="reviewer-notes">Reviewer's note: {msg.meta.reviewerNotes}</div>
                    )}

                    {(msg.meta?.judgeScore != null ||
                      msg.meta?.cached ||
                      msg.meta?.escalated ||
                      msg.meta?.review ||
                      msg.meta?.requestId) && (
                      <div className="message-meta">
                        {msg.meta.judgeScore != null && (
                          <span
                            className={`meta-chip ${scoreClass(msg.meta.judgeScore)}`}
                            title="LLM Judge confidence score"
                          >
                            ⚖ {msg.meta.judgeScore}/5
                          </span>
                        )}
                        {msg.meta.cached && (
                          <span className="meta-chip meta--cache" title="Served from semantic cache">
                            ⚡ cached
                          </span>
                        )}
                        {(msg.meta.review === 'PENDING' || (msg.meta.escalated && !msg.meta.review)) && (
                          <span className="meta-chip meta--hitl" title="Waiting for an expert to review it">
                            👤 in review
                          </span>
                        )}
                        {msg.meta.review === 'APPROVED' && (
                          <span className="meta-chip meta--reviewed"
                            title={msg.meta.reviewerNotes ? `Reviewer's note: ${msg.meta.reviewerNotes}` : 'Checked by an expert'}>
                            ✓ expert-reviewed
                          </span>
                        )}
                        {msg.meta.review === 'REJECTED' && (
                          <span className="meta-chip meta--rejected" title="An expert couldn't confirm an answer">
                            ✗ not confirmed
                          </span>
                        )}
                        {msg.meta.requestId && (
                          <span className="meta-chip meta--id" title="Request ID">
                            # {msg.meta.requestId}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}

            {isThinking && (
              <div className="message message--assistant">
                <div className="bubble bubble--assistant">
                  <div className="thinking">
                    <span /><span /><span />
                  </div>
                </div>
              </div>
            )}

            <div ref={messagesEndRef} />
          </div>
        )}

        {/* Input area */}
        <div className="chat-input-area">
          <div className="input-row">
            <textarea
              ref={inputRef}
              className="query-input"
              rows={1}
              placeholder="Ask a question…"
              maxLength={4000}
              value={inputValue}
              onChange={handleInputChange}
              onKeyDown={handleKeyDown}
              disabled={isLoading}
              aria-label="Query input"
            />
            <button
              className="btn-send"
              disabled={!inputValue.trim() || isLoading}
              onClick={() => handleSend()}
              aria-label="Send"
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <line x1="22" y1="2" x2="11" y2="13" />
                <polygon points="22 2 15 22 11 13 2 9 22 2" />
              </svg>
            </button>
          </div>
          <div className="input-footer">
            <span className="char-count">
              {inputValue.length > 3500 ? `${inputValue.length} / 4000` : ''}
            </span>
            <span className="input-hint">Shift+Enter for new line · Enter to send</span>
          </div>
        </div>
      </div>
    </div>
  );
}
