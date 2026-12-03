import { FormEvent, useEffect, useRef, useState } from "react";
import { readAskSseStream } from "./sse";
import type {
  CitationMetadata,
  CrawlerOps,
  DonePayload,
  HistoryTurn,
  StreamedSentence,
} from "./types";

interface Exchange {
  id: number;
  question: string;
  sentences: StreamedSentence[];
  notice: string | null;
  done: DonePayload | null;
  feedbackSent: -1 | 1 | null;
}

const DEFAULT_DISCLAIMER =
  "Not legal advice. Check the official source before relying on it.";

function formatRepealBadge(cit: CitationMetadata): string {
  if (cit.status !== "repeal_notice_found") {
    return "No repeal notice found as of crawl date";
  }
  if (
    cit.repealing_instrument_identified !== false &&
    cit.repealed_by &&
    cit.repealed_by_kind &&
    cit.repealed_by_kind !== "unknown"
  ) {
    return `repeal notice found, naming ${cit.repealed_by}, ${cit.repealed_by_kind}`;
  }
  return "repeal notice found, repealing instrument not identified";
}

export function App() {
  const [question, setQuestion] = useState("");
  const [allowRepealed, setAllowRepealed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exchanges, setExchanges] = useState<Exchange[]>([]);
  const [selectedCitation, setSelectedCitation] = useState<CitationMetadata | null>(
    null
  );
  const [ops, setOps] = useState<CrawlerOps | null>(null);
  const [showOps, setShowOps] = useState(false);
  const latestCardRef = useRef<HTMLElement | null>(null);

  const loadOps = () => {
    fetch("/api/ops/crawler")
      .then((res) => (res.ok ? res.json() : null))
      .then((data: CrawlerOps | null) => {
        if (data) setOps(data);
      })
      .catch(() => {
        // Ops banner falls back to static scope text when backend is offline.
      });
  };

  useEffect(() => {
    loadOps();
  }, []);

  useEffect(() => {
    latestCardRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [exchanges.length]);

  const buildHistory = (): HistoryTurn[] => {
    const turns: HistoryTurn[] = [];
    for (const ex of exchanges.slice(-3)) {
      turns.push({ role: "user", content: ex.question });
      const summary =
        ex.sentences.map((s) => s.sentence_text).join(" ") || ex.notice || "";
      if (summary) {
        turns.push({ role: "assistant", content: summary.slice(0, 2000) });
      }
    }
    return turns.slice(-3);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || loading) return;

    const exchangeId = Date.now();
    const history = buildHistory();
    setLoading(true);
    setError(null);
    setQuestion("");
    setExchanges((prev) => [
      ...prev,
      {
        id: exchangeId,
        question: trimmed,
        sentences: [],
        notice: null,
        done: null,
        feedbackSent: null,
      },
    ]);

    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: trimmed,
          history,
          allow_repealed: allowRepealed,
        }),
      });
      if (!res.ok || !res.body) {
        throw new Error(`Request failed (${res.status})`);
      }

      await readAskSseStream(res.body, {
        onSentence: (sent) => {
          setExchanges((prev) =>
            prev.map((ex) =>
              ex.id === exchangeId
                ? { ...ex, sentences: [...ex.sentences, sent] }
                : ex
            )
          );
        },
        onNotice: (notice) => {
          setExchanges((prev) =>
            prev.map((ex) =>
              ex.id === exchangeId ? { ...ex, notice: notice.text } : ex
            )
          );
        },
        onDone: (done) => {
          setExchanges((prev) =>
            prev.map((ex) => (ex.id === exchangeId ? { ...ex, done } : ex))
          );
        },
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to stream answer");
    } finally {
      setLoading(false);
    }
  };

  const handleFeedback = async (exchangeId: number, rating: 1 | -1) => {
    try {
      const res = await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answer_id: exchangeId, rating }),
      });
      if (res.ok) {
        setExchanges((prev) =>
          prev.map((ex) =>
            ex.id === exchangeId ? { ...ex, feedbackSent: rating } : ex
          )
        );
      }
    } catch {
      // Ignore transient feedback errors in UI.
    }
  };

  return (
    <div className="page">
      <header className="header">
        <h1>BD Legal Answer Engine</h1>
        <span>Bangladesh Statutes (Acts, Ordinances &amp; President&apos;s Orders)</span>
      </header>

      <div className="scope-banner" role="status">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <div>
            <strong>Scope &amp; Coverage:</strong> Answers come strictly from indexed{" "}
            <code>bdlaws.minlaw.gov.bd</code> statute text — not case law or legal advice.
            {ops ? (
              <>
                {" "}
                <strong>
                  {ops.acts_parsed === 100
                    ? `Searching the ${ops.acts_parsed}-Act sample`
                    : `Searching ${ops.acts_parsed} indexed Acts`}
                </strong>{" "}
                (crawled pages: {ops.crawl_pages}).
              </>
            ) : (
              " Connect the FastAPI backend to load live index coverage."
            )}
          </div>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setShowOps((v) => !v);
              loadOps();
            }}
          >
            {showOps ? "Hide Crawler Ops" : "Crawler Ops"}
          </button>
        </div>
        {showOps && ops && (
          <div style={{ marginTop: 10, display: "flex", flexWrap: "wrap", gap: 16 }}>
            <span>Pages/sec: <strong>{(ops.pages_per_sec ?? 0).toFixed(2)}</strong></span>
            <span>Error rate: <strong>{((ops.error_rate ?? 0) * 100).toFixed(1)}%</strong></span>
            <span>Queue length: <strong>{ops.queue_length ?? 0}</strong></span>
            <span>Delay: <strong>{ops.crawl_delay_seconds}s</strong></span>
            <span>Kill switch: <strong>{ops.kill_switch ? "ACTIVE" : "off"}</strong></span>
          </div>
        )}
      </div>

      <form className="ask-form" onSubmit={handleSubmit}>
        <div className="ask-row">
          <input
            className="ask-input"
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask about a Bangladesh statute section, definition, or repeal status..."
            aria-label="Legal question"
            disabled={loading}
          />
          <button className="btn" type="submit" disabled={loading || !question.trim()}>
            {loading ? "Streaming..." : "Ask"}
          </button>
          {exchanges.length > 0 && (
            <button
              className="btn btn-secondary"
              type="button"
              onClick={() => {
                setExchanges([]);
                setSelectedCitation(null);
              }}
              disabled={loading}
            >
              Clear
            </button>
          )}
        </div>
        <div className="controls-row">
          <label>
            <input
              type="checkbox"
              checked={allowRepealed}
              onChange={(e) => setAllowRepealed(e.target.checked)}
            />{" "}
            Include repealed statutes when explicitly needed
          </label>
          <span>Follow-up context turns: {Math.min(exchanges.length * 2, 3)} / 3</span>
        </div>
      </form>

      {error && (
        <div className="notice-box" role="alert">
          {error}
        </div>
      )}

      <div className={`workspace ${selectedCitation ? "has-drawer" : ""}`}>
        <main>
          {exchanges.map((ex, idx) => (
            <article
              key={ex.id}
              ref={idx === exchanges.length - 1 ? latestCardRef : null}
              className="card"
              style={{ marginBottom: 16 }}
            >
              <p className="turn-question">{ex.question}</p>

              {ex.sentences.map((s) => (
                <p key={s.index} className="sentence-line">
                  {s.sentence_text}
                  {s.citations.map((cit, i) => {
                    const isRepealed = cit.status === "repeal_notice_found";
                    return (
                      <button
                        key={`${cit.chunk_id}-${i}`}
                        type="button"
                        className={`cite-pill ${isRepealed ? "repealed" : ""}`}
                        onClick={() => setSelectedCitation(cit)}
                        title={`${cit.act_title} — Sec ${cit.section_number}`}
                      >
                        [{cit.act_title} — Sec {cit.section_number}]
                      </button>
                    );
                  })}
                </p>
              ))}

              {ex.notice && <div className="notice-box">{ex.notice}</div>}

              {ex.done && (
                <div className="meta-footer">
                  <div>
                    <span>
                      Mode: <strong>{ex.done.mode}</strong>
                      {ex.done.cache_hit ? " (cached)" : ""}
                      {ex.done.rewrite_used ? " · rewritten" : ""}
                    </span>
                    <div>{ex.done.not_legal_advice || DEFAULT_DISCLAIMER}</div>
                  </div>
                  <div className="feedback-group">
                    <button
                      type="button"
                      className="btn btn-secondary"
                      disabled={ex.feedbackSent !== null}
                      onClick={() => handleFeedback(ex.id, 1)}
                    >
                      {ex.feedbackSent === 1 ? "Helpful ✓" : "Thumbs up"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      disabled={ex.feedbackSent !== null}
                      onClick={() => handleFeedback(ex.id, -1)}
                    >
                      {ex.feedbackSent === -1 ? "Noted ✓" : "Thumbs down"}
                    </button>
                  </div>
                </div>
              )}
            </article>
          ))}
        </main>

        {selectedCitation && (
          <aside className="card" aria-label="Source citation drawer">
            <div className="drawer-header">
              <strong>Source Citation</strong>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setSelectedCitation(null)}
              >
                Close
              </button>
            </div>

            <p>
              <span
                className={`badge ${
                  selectedCitation.status === "repeal_notice_found"
                    ? "repealed"
                    : "current"
                }`}
              >
                {formatRepealBadge(selectedCitation)}
              </span>
            </p>

            <h3>{selectedCitation.act_title}</h3>
            <p>
              <strong>Section:</strong> {selectedCitation.section_number}
              {selectedCitation.section_heading
                ? ` — ${selectedCitation.section_heading}`
                : ""}
            </p>
            <p>
              <strong>Act / Year:</strong>{" "}
              {selectedCitation.act_no ? `No. ${selectedCitation.act_no}` : "—"}{" "}
              {selectedCitation.year ? `(${selectedCitation.year})` : ""}
            </p>

            {selectedCitation.section_text !== undefined &&
              selectedCitation.section_text !== null && (
                <div className="section-text-block">
                  <strong>Section text:</strong>
                  <pre className="section-text">{selectedCitation.section_text}</pre>
                </div>
              )}

            {selectedCitation.amendment_notes && (
              <div className="amendment-notes">
                <strong>Amendment notes:</strong>
                <pre className="section-notes">{selectedCitation.amendment_notes}</pre>
              </div>
            )}

            {selectedCitation.status_evidence && (
              <p className="notice-box">
                <strong>Source notice:</strong> {selectedCitation.status_evidence}
                {selectedCitation.repealed_by
                  ? ` (Repealed by ${selectedCitation.repealed_by}${
                      selectedCitation.repealed_by_kind
                        ? `, ${selectedCitation.repealed_by_kind}`
                        : ""
                    })`
                  : ""}
              </p>
            )}

            <p>
              <strong>Crawled:</strong>{" "}
              {selectedCitation.crawled_at.slice(0, 10)}
            </p>
            <p>
              <a
                href={selectedCitation.source_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                View official bdlaws source
              </a>
            </p>
            <p className="meta-footer">{DEFAULT_DISCLAIMER}</p>
          </aside>
        )}
      </div>
    </div>
  );
}

export default App;
