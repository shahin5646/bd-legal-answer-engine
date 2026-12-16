import { FormEvent, KeyboardEvent, useEffect, useRef } from "react";
import type { ClarifyQuestion, ContextPreview } from "../types";

interface ComposerProps {
  question: string;
  loading: boolean;
  docked: boolean;
  contextPreview: ContextPreview | null;
  clarifyLoading: boolean;
  clarifyQuestions: ClarifyQuestion[];
  clarifyAnswers: Record<string, string>;
  clarifyNotice: string | null;
  onChangeQuestion: (value: string) => void;
  onSubmit: () => void;
  onStop: () => void;
  onClarify: () => void;
  onChangeClarifyAnswer: (id: string, value: string) => void;
  onSkipClarify: (id: string) => void;
  onSubmitClarified: () => void;
  onCancelClarify: () => void;
}

export function Composer({
  question,
  loading,
  docked,
  contextPreview,
  clarifyLoading,
  clarifyQuestions,
  clarifyAnswers,
  clarifyNotice,
  onChangeQuestion,
  onSubmit,
  onStop,
  onClarify,
  onChangeClarifyAnswer,
  onSkipClarify,
  onSubmitClarified,
  onCancelClarify,
}: ComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 192)}px`;
  }, [question]);

  const handleFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (loading) {
      onStop();
      return;
    }
    if (question.trim()) {
      onSubmit();
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!loading && question.trim()) {
        onSubmit();
      }
    }
  };

  const turnsUsed = contextPreview?.turns_used ?? 0;
  const turnsCap = contextPreview?.turns_cap ?? 3;
  const carriesContext = contextPreview?.carries_context ?? false;

  return (
    <div className={`composer-shell ${docked ? "is-docked" : "is-centered"}`}>
      {clarifyNotice && (
        <div className="notice-box callout-abstain" role="status">
          {clarifyNotice}
        </div>
      )}

      {clarifyQuestions.length > 0 && (
        <div className="clarify-panel" role="region" aria-label="Clarifying questions">
          <div className="clarify-header">
            <strong>Narrow down the statute</strong>
            <button
              type="button"
              className="btn-ghost"
              onClick={onCancelClarify}
            >
              Cancel
            </button>
          </div>
          {clarifyQuestions.map((cq) => {
            const val = clarifyAnswers[cq.id] ?? "";
            return (
              <div key={cq.id} className="clarify-item">
                <div className="clarify-q-row">
                  <span>{cq.question}</span>
                  <button
                    type="button"
                    className="action-btn"
                    onClick={() => onSkipClarify(cq.id)}
                  >
                    Skip
                  </button>
                </div>
                {cq.choices.length > 0 && (
                  <div className="clarify-choices">
                    {cq.choices.map((choice) => (
                      <button
                        key={choice}
                        type="button"
                        className={`clarify-choice ${val === choice ? "is-selected" : ""}`}
                        onClick={() => onChangeClarifyAnswer(cq.id, choice)}
                      >
                        {choice}
                      </button>
                    ))}
                  </div>
                )}
                <input
                  type="text"
                  className="clarify-input"
                  aria-label={cq.question}
                  placeholder="Type your answer or skip..."
                  value={val}
                  onChange={(e) => onChangeClarifyAnswer(cq.id, e.target.value)}
                />
              </div>
            );
          })}
          <div className="clarify-actions">
            <button
              type="button"
              className="btn-send"
              onClick={onSubmitClarified}
            >
              Submit with answers
            </button>
          </div>
        </div>
      )}

      <form className="composer-card" onSubmit={handleFormSubmit}>
        <textarea
          ref={textareaRef}
          className="composer-textarea"
          rows={1}
          value={question}
          onChange={(e) => onChangeQuestion(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Ask about a Bangladesh statute section, definition, or repeal status..."
          aria-label="Legal question"
        />
        <div className="composer-bottom">
          <div className="composer-controls">
            <div className="context-indicator" role="status" aria-label="Context indicator">
              <span className="context-bar" aria-hidden="true">
                {[0, 1, 2].map((idx) => (
                  <span
                    key={idx}
                    className={`context-seg ${idx < turnsUsed ? "is-filled" : ""}`}
                  />
                ))}
              </span>
              <span className="context-count">
                Context {turnsUsed}/{turnsCap}
              </span>
              <span className="context-mode-label">
                {carriesContext
                  ? "Follow-up: uses previous turn"
                  : "New topic: starts fresh"}
              </span>
              {contextPreview?.include_repealed &&
                contextPreview.repeal_reason &&
                contextPreview.repeal_reason !== "manual_always_include" && (
                  <span className="status-chip subtle">Repealed: auto</span>
                )}
            </div>
          </div>
          <div className="composer-btns">
            {!loading && (
              <button
                type="button"
                className="btn-ghost"
                disabled={!question.trim() || clarifyLoading}
                onClick={onClarify}
                aria-label="Ask me to clarify"
              >
                {clarifyLoading ? "Clarifying..." : "Ask me to clarify"}
              </button>
            )}
            {loading ? (
              <button
                type="button"
                className="btn-stop"
                onClick={onStop}
                aria-label="Stop"
              >
                Stop
              </button>
            ) : (
              <button
                type="submit"
                className="btn-send"
                disabled={!question.trim()}
                aria-label="Ask"
              >
                Ask
              </button>
            )}
          </div>
        </div>
      </form>
      <p className="composer-disclaimer">
        Answers come from indexed statute text. Not legal advice.
      </p>
    </div>
  );
}
