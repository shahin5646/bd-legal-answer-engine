import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Composer } from "./components/Composer";
import { Sidebar } from "./components/Sidebar";
import { SourcesPanel } from "./components/SourcesPanel";
import { readAskSseStream } from "./sse";
import {
  loadConversations,
  loadInitialTheme,
  saveConversations,
  saveTheme,
} from "./storage";
import type {
  CitationMetadata,
  ClarificationAnswer,
  ClarifyQuestion,
  ClarifyResponse,
  ContextPreview,
  Conversation,
  CrawlerOps,
  Exchange,
  ExchangeError,
  HistoryTurn,
  ThemeMode,
} from "./types";

const EXAMPLE_QUESTIONS = [
  "How many witnesses are required under section 11 of The Special Marriage Act, 1872?",
  "Under section 3 of The Explosive Substances Act, 1908, what conduct is punishable?",
  "What does DSA 2018 say?",
  "What does the cyber law say about hacking?",
];

function makeConversationId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `conv_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

function createEmptyConversation(): Conversation {
  return {
    id: makeConversationId(),
    title: "New chat",
    updatedAt: Date.now(),
    exchanges: [],
  };
}

function extractQuotedPhrases(sentences: { sentence_text: string }[]): string[] {
  const quotes: string[] = [];
  const re = /"([^"]{3,})"|“([^”]{3,})”/g;
  for (const s of sentences) {
    let m: RegExpExecArray | null;
    while ((m = re.exec(s.sentence_text)) !== null) {
      const q = (m[1] || m[2] || "").trim();
      if (q) quotes.push(q);
    }
  }
  return quotes;
}

function statusLabelForExchange(ex: Exchange): string {
  if (ex.aborted) return "Stopped";
  if (ex.error) return "Error";
  if (!ex.done) return "";
  switch (ex.done.mode) {
    case "answered":
      return "✓ Grounded";
    case "withheld":
      if (ex.notice && /repealed/i.test(ex.notice)) {
        return "Repeal notice";
      }
      return "Withheld";
    case "abstained":
      return "Out of coverage";
    case "refused":
      return "Refused";
    default:
      return ex.done.mode;
  }
}

export function App() {
  const initialConversations = useMemo(() => {
    const loaded = loadConversations();
    return loaded.length > 0 ? loaded : [createEmptyConversation()];
  }, []);

  const [conversations, setConversations] = useState<Conversation[]>(
    initialConversations
  );
  const [activeId, setActiveId] = useState<string>(initialConversations[0].id);
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(false);
  const [theme, setTheme] = useState<ThemeMode>(loadInitialTheme);

  const [question, setQuestion] = useState("");
  const [allowRepealed, setAllowRepealed] = useState(false);
  const [streamingConvId, setStreamingConvId] = useState<string | null>(null);
  const [streamingExchangeId, setStreamingExchangeId] = useState<number | null>(
    null
  );
  const [selectedCitation, setSelectedCitation] = useState<{
    citation: CitationMetadata;
    quotes: string[];
  } | null>(null);
  const [copiedId, setCopiedId] = useState<number | null>(null);

  const [ops, setOps] = useState<CrawlerOps | null>(null);
  const [showScopePopover, setShowScopePopover] = useState(false);
  const [showMenuPopover, setShowMenuPopover] = useState(false);
  const [showJumpButton, setShowJumpButton] = useState(false);
  const [contextPreview, setContextPreview] = useState<ContextPreview | null>(null);
  const [clarifyLoading, setClarifyLoading] = useState(false);
  const [clarifyQuestions, setClarifyQuestions] = useState<ClarifyQuestion[]>([]);
  const [clarifyAnswers, setClarifyAnswers] = useState<Record<string, string>>({});
  const [clarifyNotice, setClarifyNotice] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const threadRef = useRef<HTMLDivElement | null>(null);
  const userScrolledUpRef = useRef(false);

  const activeConversation = useMemo(
    () =>
      conversations.find((c) => c.id === activeId) ?? conversations[0],
    [conversations, activeId]
  );
  const exchanges = activeConversation?.exchanges ?? [];
  const isDocked = exchanges.length > 0;
  const isLoading = streamingConvId === activeConversation?.id;

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    saveTheme(theme);
  }, [theme]);

  useEffect(() => {
    saveConversations(conversations);
  }, [conversations]);

  const loadOps = useCallback(() => {
    fetch("/api/ops/crawler")
      .then((res) => (res.ok ? res.json() : null))
      .then((data: CrawlerOps | null) => {
        if (data) setOps(data);
      })
      .catch(() => {
        // Scope badge falls back cleanly when backend is offline.
      });
  }, []);

  useEffect(() => {
    loadOps();
  }, [loadOps]);

  useEffect(() => {
    const history = buildHistoryFromExchanges(exchanges);
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      fetch("/api/context/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          draft: question,
          history,
          allow_repealed: allowRepealed,
        }),
        signal: controller.signal,
      })
        .then((res) => (res.ok ? res.json() : null))
        .then((data: ContextPreview | null) => {
          if (data) setContextPreview(data);
        })
        .catch(() => {
          // Preview falls back gracefully when offline or aborted.
        });
    }, 300);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [question, exchanges, allowRepealed]);

  const scrollToBottom = useCallback((behavior: ScrollBehavior = "smooth") => {
    const el = threadRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior });
    userScrolledUpRef.current = false;
    setShowJumpButton(false);
  }, []);

  useEffect(() => {
    if (!userScrolledUpRef.current && isDocked) {
      scrollToBottom("auto");
    }
  }, [exchanges, isDocked, scrollToBottom]);

  const handleThreadScroll = () => {
    const el = threadRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const scrolledUp = distanceFromBottom > 72;
    userScrolledUpRef.current = scrolledUp;
    setShowJumpButton(scrolledUp);
  };

  const updateConversation = useCallback(
    (convId: string, updater: (conv: Conversation) => Conversation) => {
      setConversations((prev) =>
        prev.map((c) => (c.id === convId ? updater(c) : c))
      );
    },
    []
  );

  const buildHistoryFromExchanges = (items: Exchange[]): HistoryTurn[] => {
    const turns: HistoryTurn[] = [];
    for (const ex of items.slice(-3)) {
      if (ex.error) continue;
      turns.push({ role: "user", content: ex.question });
      const summary =
        ex.sentences.map((s) => s.sentence_text).join(" ") || ex.notice || "";
      if (summary) {
        turns.push({ role: "assistant", content: summary.slice(0, 2000) });
      }
    }
    return turns.slice(-3);
  };

  const classifyHttpError = async (res: Response): Promise<ExchangeError> => {
    let detail = "";
    try {
      const text = await res.text();
      detail = text.slice(0, 240);
    } catch {
      detail = "";
    }
    if (res.status === 429) {
      return {
        kind: "rate_limit",
        message: "Rate limit reached (429). Please wait a moment and retry.",
      };
    }
    if (res.status === 402 || /spend\s*cap/i.test(detail)) {
      return {
        kind: "spend_cap",
        message: "Daily spend cap reached. Try again later or adjust DAILY_SPEND_CAP_USD.",
      };
    }
    if (res.status === 503) {
      return {
        kind: "not_ready",
        message: "Backend service is not ready (503). Check Postgres/Redis and retry.",
      };
    }
    return {
      kind: "server",
      message: `Request failed (${res.status}).${detail ? ` ${detail}` : ""}`,
    };
  };

  const classifyFetchFailure = async (err: unknown): Promise<ExchangeError> => {
    try {
      const readyRes = await fetch("/ready");
      if (readyRes.status === 503) {
        return {
          kind: "not_ready",
          message: "Backend not ready (/ready returned 503). Please check dependencies and retry.",
        };
      }
    } catch {
      // Backend unreachable.
    }
    return {
      kind: "network",
      message:
        err instanceof Error && err.message
          ? `Network error: ${err.message}`
          : "Network error while contacting the backend.",
    };
  };

  const sendQuestion = async (
    rawText: string,
    options?: { replaceExchangeId?: number; clarifications?: ClarificationAnswer[] }
  ) => {
    const trimmed = rawText.trim();
    if (!trimmed || !activeConversation || streamingConvId !== null) return;

    const convId = activeConversation.id;
    const exchangeId = options?.replaceExchangeId ?? Date.now();
    const priorExchanges = options?.replaceExchangeId
      ? activeConversation.exchanges.filter((e) => e.id !== options.replaceExchangeId)
      : activeConversation.exchanges;
    const history = buildHistoryFromExchanges(priorExchanges);

    const freshExchange: Exchange = {
      id: exchangeId,
      question: trimmed,
      sentences: [],
      notice: null,
      done: null,
      feedbackSent: null,
      error: null,
      aborted: false,
    };

    if (!options?.replaceExchangeId) {
      setQuestion("");
    }
    userScrolledUpRef.current = false;
    setShowJumpButton(false);
    setStreamingConvId(convId);
    setStreamingExchangeId(exchangeId);

    updateConversation(convId, (c) => {
      const nextTitle =
        c.exchanges.length === 0 && c.title === "New chat"
          ? trimmed.slice(0, 48)
          : c.title;
      const nextExchanges = options?.replaceExchangeId
        ? c.exchanges.map((ex) => (ex.id === exchangeId ? freshExchange : ex))
        : [...c.exchanges, freshExchange];
      return {
        ...c,
        title: nextTitle,
        updatedAt: Date.now(),
        exchanges: nextExchanges,
      };
    });

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: trimmed,
          history,
          allow_repealed: allowRepealed,
          repealed_mode: allowRepealed ? "always" : "auto",
          clarifications: options?.clarifications ?? [],
        }),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        const errInfo = await classifyHttpError(res);
        updateConversation(convId, (c) => ({
          ...c,
          exchanges: c.exchanges.map((ex) =>
            ex.id === exchangeId ? { ...ex, error: errInfo } : ex
          ),
        }));
        return;
      }

      await readAskSseStream(
        res.body,
        {
          onSentence: (sent) => {
            updateConversation(convId, (c) => ({
              ...c,
              exchanges: c.exchanges.map((ex) =>
                ex.id === exchangeId
                  ? { ...ex, sentences: [...ex.sentences, sent] }
                  : ex
              ),
            }));
          },
          onNotice: (notice) => {
            updateConversation(convId, (c) => ({
              ...c,
              exchanges: c.exchanges.map((ex) =>
                ex.id === exchangeId ? { ...ex, notice: notice.text } : ex
              ),
            }));
          },
          onDone: (done) => {
            const spendCapHit =
              done.withheld_reason?.toLowerCase().includes("spendcap") ?? false;
            updateConversation(convId, (c) => ({
              ...c,
              exchanges: c.exchanges.map((ex) =>
                ex.id === exchangeId
                  ? {
                      ...ex,
                      done,
                      error: spendCapHit
                        ? {
                            kind: "spend_cap",
                            message:
                              "Daily spend cap reached. Try again later or raise DAILY_SPEND_CAP_USD.",
                          }
                        : null,
                    }
                  : ex
              ),
            }));
          },
        },
        controller.signal
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        updateConversation(convId, (c) => ({
          ...c,
          exchanges: c.exchanges.map((ex) =>
            ex.id === exchangeId ? { ...ex, aborted: true } : ex
          ),
        }));
      } else {
        const errInfo = await classifyFetchFailure(err);
        updateConversation(convId, (c) => ({
          ...c,
          exchanges: c.exchanges.map((ex) =>
            ex.id === exchangeId ? { ...ex, error: errInfo } : ex
          ),
        }));
      }
    } finally {
      abortRef.current = null;
      setStreamingConvId(null);
      setStreamingExchangeId(null);
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
  };

  const handleClarify = async () => {
    const trimmed = question.trim();
    if (!trimmed || clarifyLoading || isLoading) return;
    setClarifyLoading(true);
    setClarifyNotice(null);
    try {
      const res = await fetch("/api/clarify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: trimmed }),
      });
      if (!res.ok) {
        setClarifyNotice(`Clarification unavailable (${res.status}). You can ask directly.`);
        return;
      }
      const data = (await res.json()) as ClarifyResponse;
      if (data.boundary_notice) {
        setClarifyNotice(data.boundary_notice);
        setClarifyQuestions([]);
        return;
      }
      if (!data.questions || data.questions.length === 0) {
        setClarifyNotice("Your question is already specific enough — click Ask to run it.");
        setClarifyQuestions([]);
        return;
      }
      setClarifyQuestions(data.questions);
      setClarifyAnswers({});
    } catch {
      setClarifyNotice("Unable to reach clarification service. You can ask directly.");
    } finally {
      setClarifyLoading(false);
    }
  };

  const handleSkipClarify = (id: string) => {
    setClarifyQuestions((prev) => prev.filter((q) => q.id !== id));
    setClarifyAnswers((prev) => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
  };

  const handleSubmitClarified = () => {
    const clarifications: ClarificationAnswer[] = clarifyQuestions
      .map((q) => ({ q: q.question, a: (clarifyAnswers[q.id] ?? "").trim() }))
      .filter((c) => c.a.length > 0);
    setClarifyQuestions([]);
    setClarifyAnswers({});
    setClarifyNotice(null);
    void sendQuestion(question, { clarifications });
  };

  const handleCancelClarify = () => {
    setClarifyQuestions([]);
    setClarifyAnswers({});
    setClarifyNotice(null);
  };

  const handleNewChat = () => {
    if (streamingConvId !== null) {
      abortRef.current?.abort();
    }
    const fresh = createEmptyConversation();
    setConversations((prev) => [fresh, ...prev]);
    setActiveId(fresh.id);
    setSelectedCitation(null);
    setQuestion("");
    setSidebarOpen(false);
  };

  const handleSelectConversation = (id: string) => {
    setActiveId(id);
    setSelectedCitation(null);
    setSidebarOpen(false);
  };

  const handleRenameConversation = (id: string, title: string) => {
    updateConversation(id, (c) => ({ ...c, title }));
  };

  const handleDeleteConversation = (id: string) => {
    setConversations((prev) => {
      const remaining = prev.filter((c) => c.id !== id);
      if (remaining.length === 0) {
        const fresh = createEmptyConversation();
        setActiveId(fresh.id);
        return [fresh];
      }
      if (activeId === id) {
        setActiveId(remaining[0].id);
      }
      return remaining;
    });
    setSelectedCitation(null);
  };

  const handleFeedback = async (exchangeId: number, rating: 1 | -1) => {
    if (!activeConversation) return;
    const convId = activeConversation.id;
    try {
      const res = await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answer_id: exchangeId, rating }),
      });
      if (res.ok) {
        updateConversation(convId, (c) => ({
          ...c,
          exchanges: c.exchanges.map((ex) =>
            ex.id === exchangeId ? { ...ex, feedbackSent: rating } : ex
          ),
        }));
      }
    } catch {
      // Ignore transient feedback errors in UI.
    }
  };

  const handleCopyAnswer = async (ex: Exchange) => {
    const text =
      ex.sentences.map((s) => s.sentence_text).join(" ") || ex.notice || "";
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(ex.id);
      window.setTimeout(() => setCopiedId((cur) => (cur === ex.id ? null : cur)), 1500);
    } catch {
      // Clipboard API may be unavailable in restricted contexts.
    }
  };

  const scopeBadgeText = ops
    ? ops.acts_parsed === 100
      ? "100-Act sample"
      : `${ops.acts_parsed} indexed Acts`
    : "Scope";

  return (
    <div className="app-shell">
      <Sidebar
        open={sidebarOpen}
        conversations={conversations}
        activeId={activeConversation?.id ?? ""}
        onClose={() => setSidebarOpen(false)}
        onNewChat={handleNewChat}
        onSelect={handleSelectConversation}
        onRename={handleRenameConversation}
        onDelete={handleDeleteConversation}
      />

      <div className="main-shell">
        <header className="top-header">
          <div className="header-left">
            <button
              type="button"
              className="icon-btn"
              onClick={() => setSidebarOpen((v) => !v)}
              aria-label="Toggle conversations"
              aria-expanded={sidebarOpen}
            >
              ☰
            </button>
            <h1 className="brand-title">BD Legal Answer Engine</h1>
          </div>

          <div className="header-right">
            <div className="popover-anchor">
              <button
                type="button"
                className="scope-badge"
                onClick={() => {
                  setShowScopePopover((v) => !v);
                  setShowMenuPopover(false);
                  loadOps();
                }}
                aria-expanded={showScopePopover}
                aria-label="Scope and coverage"
              >
                {scopeBadgeText}
              </button>
              {showScopePopover && (
                <div className="popover-card scope-banner" role="dialog" aria-label="Scope details">
                  <p>
                    <strong>Scope &amp; Coverage:</strong> Answers come strictly from
                    indexed <code>bdlaws.minlaw.gov.bd</code> statute text — not case law
                    or legal advice.
                  </p>
                  <p>
                    {ops ? (
                      <>
                        <strong>
                          {ops.acts_parsed === 100
                            ? `Searching the ${ops.acts_parsed}-Act sample`
                            : `Searching ${ops.acts_parsed} indexed Acts`}
                        </strong>{" "}
                        (crawled pages: {ops.crawl_pages}).
                      </>
                    ) : (
                      "Connect the FastAPI backend to load live index coverage."
                    )}
                  </p>
                </div>
              )}
            </div>

            <button
              type="button"
              className="btn-ghost"
              onClick={handleNewChat}
            >
              New chat
            </button>

            <button
              type="button"
              className="icon-btn"
              onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
              aria-label="Toggle theme"
              title={`Switch to ${theme === "light" ? "dark" : "light"} mode`}
            >
              {theme === "light" ? "☾" : "☀"}
            </button>

            <div className="popover-anchor">
              <button
                type="button"
                className="btn-ghost"
                onClick={() => {
                  setShowMenuPopover((v) => !v);
                  setShowScopePopover(false);
                  loadOps();
                }}
                aria-expanded={showMenuPopover}
                aria-label="Crawler Ops and settings"
              >
                Crawler Ops
              </button>
              {showMenuPopover && (
                <div className="popover-card menu-popover" role="dialog" aria-label="Crawler Ops and settings">
                  <div className="popover-section">
                    <strong>Crawler Ops</strong>
                    {ops ? (
                      <div className="ops-grid">
                        <span>Pages/sec: <strong>{(ops.pages_per_sec ?? 0).toFixed(2)}</strong></span>
                        <span>Error rate: <strong>{((ops.error_rate ?? 0) * 100).toFixed(1)}%</strong></span>
                        <span>Queue length: <strong>{ops.queue_length ?? 0}</strong></span>
                        <span>Delay: <strong>{ops.crawl_delay_seconds}s</strong></span>
                        <span>Kill switch: <strong>{ops.kill_switch ? "ACTIVE" : "off"}</strong></span>
                      </div>
                    ) : (
                      <p className="muted-sm">Backend metrics unavailable.</p>
                    )}
                  </div>
                  <div className="popover-section">
                    <strong>Settings</strong>
                    <div className="popover-toggle">
                      <span>Repealed statutes:</span>
                    </div>
                    <div className="popover-radio-row" role="radiogroup" aria-label="Repealed statutes mode">
                      <label className="popover-toggle">
                        <input
                          type="radio"
                          name="repealed-mode"
                          checked={!allowRepealed}
                          onChange={() => setAllowRepealed(false)}
                        />
                        <span>Auto (default)</span>
                      </label>
                      <label className="popover-toggle">
                        <input
                          type="radio"
                          name="repealed-mode"
                          checked={allowRepealed}
                          onChange={() => setAllowRepealed(true)}
                        />
                        <span>Always include</span>
                      </label>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        </header>

        <div className={`workspace-grid ${selectedCitation ? "has-drawer" : ""}`}>
          <div
            className="chat-column"
            data-layout-state={isDocked ? "docked" : "centered"}
          >
            {!isDocked ? (
              <div className="empty-stage">
                <div className="empty-hero">
                  <h2>Ask about Bangladesh statutes</h2>
                  <p className="empty-subtitle">
                    Grounded in indexed statute text with section citations — not case
                    law or legal advice.
                  </p>
                  <div className="chip-grid" role="list" aria-label="Example questions">
                    {EXAMPLE_QUESTIONS.map((q) => (
                      <button
                        key={q}
                        type="button"
                        role="listitem"
                        className="example-chip"
                        onClick={() => void sendQuestion(q)}
                      >
                        {q}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="composer-container">
                  <Composer
                    question={question}
                    loading={isLoading}
                    docked={false}
                    contextPreview={contextPreview}
                    clarifyLoading={clarifyLoading}
                    clarifyQuestions={clarifyQuestions}
                    clarifyAnswers={clarifyAnswers}
                    clarifyNotice={clarifyNotice}
                    onChangeQuestion={setQuestion}
                    onSubmit={() => void sendQuestion(question)}
                    onStop={handleStop}
                    onClarify={() => void handleClarify()}
                    onChangeClarifyAnswer={(id, val) =>
                      setClarifyAnswers((prev) => ({ ...prev, [id]: val }))
                    }
                    onSkipClarify={handleSkipClarify}
                    onSubmitClarified={handleSubmitClarified}
                    onCancelClarify={handleCancelClarify}
                  />
                </div>
              </div>
            ) : (
              <>
                <main
                  ref={threadRef}
                  className="chat-thread"
                  onScroll={handleThreadScroll}
                  aria-live="polite"
                >
                  <div className="thread-inner">
                    {exchanges.map((ex) => {
                      const isThisStreaming =
                        isLoading && streamingExchangeId === ex.id;
                      const quotes = extractQuotedPhrases(ex.sentences);
                      const statusLabel = statusLabelForExchange(ex);
                      const isRepealNotice =
                        ex.notice !== null &&
                        (/repeal/i.test(ex.notice) ||
                          ex.done?.mode === "withheld");
                      const isAbstain = ex.done?.mode === "abstained";
                      const isRefusal = ex.done?.mode === "refused";

                      // Number unique citations in order of appearance within this answer.
                      const citationIndexMap = new Map<string, number>();
                      let nextCitNumber = 1;
                      for (const s of ex.sentences) {
                        for (const cit of s.citations) {
                          if (!citationIndexMap.has(cit.chunk_id)) {
                            citationIndexMap.set(cit.chunk_id, nextCitNumber++);
                          }
                        }
                      }

                      return (
                        <article key={ex.id} className="turn-group">
                          <div className="msg-user-row">
                            <div className="msg-user-bubble">{ex.question}</div>
                          </div>

                          <div className="msg-assistant">
                            {isThisStreaming && (
                              <div className="progress-line" role="status">
                                {ex.sentences.length === 0
                                  ? "Searching indexed statutes…"
                                  : "Streaming validated answer…"}
                              </div>
                            )}

                            {ex.notice && isRepealNotice && !isAbstain && !isRefusal && (
                              <div className="notice-box callout-repeal" role="note">
                                {ex.notice}
                              </div>
                            )}

                            {ex.sentences.map((s, sIdx) => {
                              const isLastSentence = sIdx === ex.sentences.length - 1;
                              return (
                                <p key={s.index} className="sentence-line">
                                  {s.sentence_text}
                                  {s.citations.map((cit, i) => {
                                    const num =
                                      citationIndexMap.get(cit.chunk_id) ?? i + 1;
                                    const isRepealed =
                                      cit.status === "repeal_notice_found";
                                    return (
                                      <button
                                        key={`${cit.chunk_id}-${i}`}
                                        type="button"
                                        className={`cite-pill ${
                                          isRepealed ? "repealed" : ""
                                        }`}
                                        onClick={() =>
                                          setSelectedCitation({ citation: cit, quotes })
                                        }
                                        title={`${cit.act_title} — Sec ${cit.section_number}`}
                                        aria-label={`Source ${num}: ${cit.act_title} section ${cit.section_number}`}
                                      >
                                        [{num}]
                                      </button>
                                    );
                                  })}
                                  {isThisStreaming && isLastSentence && (
                                    <span className="stream-cursor" aria-hidden="true">
                                      ▋
                                    </span>
                                  )}
                                </p>
                              );
                            })}

                            {ex.notice && (isAbstain || isRefusal) && (
                              <div
                                className={`notice-box ${
                                  isRefusal ? "callout-refusal" : "callout-abstain"
                                }`}
                                role="status"
                              >
                                <p>{ex.notice}</p>
                                {isAbstain && (
                                  <p className="callout-hint">
                                    Try naming the Act or section number.
                                  </p>
                                )}
                              </div>
                            )}

                            {ex.error && (
                              <div className="notice-box callout-error" role="alert">
                                <span>{ex.error.message}</span>
                                <button
                                  type="button"
                                  className="btn-ghost"
                                  onClick={() =>
                                    void sendQuestion(ex.question, {
                                      replaceExchangeId: ex.id,
                                    })
                                  }
                                >
                                  Retry
                                </button>
                              </div>
                            )}

                            {(ex.done || ex.aborted) && (
                              <div className="assistant-footer">
                                <div className="status-pills">
                                  {statusLabel && (
                                    <span
                                      className={`status-chip ${
                                        statusLabel === "Repeal notice" ||
                                        statusLabel === "Withheld"
                                          ? "warn"
                                          : statusLabel === "Out of coverage" ||
                                              statusLabel === "Refused" ||
                                              statusLabel === "Stopped"
                                            ? "subtle"
                                            : ""
                                      }`}
                                    >
                                      {statusLabel}
                                    </span>
                                  )}
                                  {ex.done?.cache_hit && (
                                    <span className="status-chip subtle">Cached</span>
                                  )}
                                  {ex.done?.used_context && (
                                    <span className="status-chip subtle">Used previous context</span>
                                  )}
                                  {ex.done?.rewrite_used && (
                                    <span className="status-chip subtle">Rewritten</span>
                                  )}
                                  {ex.done?.include_repealed && ex.done?.repeal_reason && (
                                    <span className="status-chip subtle">
                                      Including repealed statutes (matched: {ex.done.repeal_reason})
                                    </span>
                                  )}
                                </div>

                                <div className="msg-actions">
                                  <button
                                    type="button"
                                    className="action-btn"
                                    onClick={() => void handleCopyAnswer(ex)}
                                  >
                                    {copiedId === ex.id ? "Copied" : "Copy"}
                                  </button>
                                  <button
                                    type="button"
                                    className="action-btn"
                                    disabled={isLoading}
                                    onClick={() =>
                                      void sendQuestion(ex.question, {
                                        replaceExchangeId: ex.id,
                                      })
                                    }
                                  >
                                    Regenerate
                                  </button>
                                  <button
                                    type="button"
                                    className="action-btn"
                                    disabled={ex.feedbackSent !== null}
                                    onClick={() => void handleFeedback(ex.id, 1)}
                                  >
                                    {ex.feedbackSent === 1 ? "Helpful ✓" : "Thumbs up"}
                                  </button>
                                  <button
                                    type="button"
                                    className="action-btn"
                                    disabled={ex.feedbackSent !== null}
                                    onClick={() => void handleFeedback(ex.id, -1)}
                                  >
                                    {ex.feedbackSent === -1 ? "Noted ✓" : "Thumbs down"}
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        </article>
                      );
                    })}
                  </div>
                </main>

                {showJumpButton && (
                  <button
                    type="button"
                    className="jump-latest-btn"
                    onClick={() => scrollToBottom("smooth")}
                  >
                    ↓ Jump to latest
                  </button>
                )}

                <div className="composer-container is-docked-wrap">
                  <Composer
                    question={question}
                    loading={isLoading}
                    docked={true}
                    contextPreview={contextPreview}
                    clarifyLoading={clarifyLoading}
                    clarifyQuestions={clarifyQuestions}
                    clarifyAnswers={clarifyAnswers}
                    clarifyNotice={clarifyNotice}
                    onChangeQuestion={setQuestion}
                    onSubmit={() => void sendQuestion(question)}
                    onStop={handleStop}
                    onClarify={() => void handleClarify()}
                    onChangeClarifyAnswer={(id, val) =>
                      setClarifyAnswers((prev) => ({ ...prev, [id]: val }))
                    }
                    onSkipClarify={handleSkipClarify}
                    onSubmitClarified={handleSubmitClarified}
                    onCancelClarify={handleCancelClarify}
                  />
                </div>
              </>
            )}
          </div>

          {selectedCitation && (
            <SourcesPanel
              citation={selectedCitation.citation}
              highlightQuotes={selectedCitation.quotes}
              onClose={() => setSelectedCitation(null)}
            />
          )}
        </div>
      </div>
    </div>
  );
}

export default App;
