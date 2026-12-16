import { useState, type ReactNode } from "react";
import type { CitationMetadata } from "../types";

export function formatRepealBadge(cit: CitationMetadata): string {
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

function renderHighlightedText(text: string, quotes: string[]): ReactNode {
  const cleaned = quotes
    .map((q) => q.replace(/^[\s,.;:"'“”‘’]+|[\s,.;:"'“”‘’]+$/g, "").trim())
    .filter((q) => q.length >= 12);

  if (cleaned.length === 0) {
    return text;
  }

  const lowerText = text.toLowerCase();
  for (const quote of cleaned) {
    const idx = lowerText.indexOf(quote.toLowerCase());
    if (idx !== -1) {
      const before = text.slice(0, idx);
      const match = text.slice(idx, idx + quote.length);
      const after = text.slice(idx + quote.length);
      return (
        <>
          {before}
          <mark className="quote-highlight">{match}</mark>
          {after}
        </>
      );
    }
  }
  return text;
}

interface SourcesPanelProps {
  citation: CitationMetadata;
  highlightQuotes: string[];
  onClose: () => void;
}

export function SourcesPanel({
  citation,
  highlightQuotes,
  onClose,
}: SourcesPanelProps) {
  const [copiedCitation, setCopiedCitation] = useState(false);

  const handleCopyCitation = async () => {
    const formatted = `${citation.act_title}, s. ${citation.section_number}`;
    try {
      await navigator.clipboard.writeText(formatted);
      setCopiedCitation(true);
      setTimeout(() => setCopiedCitation(false), 1800);
    } catch {
      // Clipboard unavailable in restricted contexts
    }
  };

  return (
    <aside className="sources-panel" aria-label="Source citation drawer">
      <div className="drawer-header">
        <strong>Source Citation</strong>
        <div className="drawer-header-actions">
          <button
            type="button"
            className="btn-ghost"
            onClick={() => void handleCopyCitation()}
          >
            {copiedCitation ? "Copied ✓" : "Copy citation"}
          </button>
          <button
            type="button"
            className="btn-ghost"
            onClick={onClose}
            aria-label="Close"
          >
            Close
          </button>
        </div>
      </div>

      <p className="sources-badge-row">
        <span
          className={`badge ${
            citation.status === "repeal_notice_found" ? "repealed" : "current"
          }`}
        >
          {formatRepealBadge(citation)}
        </span>
      </p>

      <h3 className="sources-title">{citation.act_title}</h3>
      <p className="sources-meta">
        <strong>Section:</strong> {citation.section_number}
        {citation.section_heading ? ` — ${citation.section_heading}` : ""}
      </p>
      <p className="sources-meta">
        <strong>Act / Year:</strong>{" "}
        {citation.act_no ? `No. ${citation.act_no}` : "—"}{" "}
        {citation.year ? `(${citation.year})` : ""}
      </p>

      {citation.section_text !== undefined && citation.section_text !== null && (
        <div className="section-text-block">
          <strong>Section text:</strong>
          <pre className="section-text">
            {renderHighlightedText(citation.section_text, highlightQuotes)}
          </pre>
        </div>
      )}

      {citation.amendment_notes && (
        <details className="amendment-notes" open>
          <summary>
            <strong>Amendment notes</strong>
          </summary>
          <pre className="section-notes">{citation.amendment_notes}</pre>
        </details>
      )}

      {citation.status_evidence && (
        <p className="notice-box callout-repeal">
          <strong>Source notice:</strong> {citation.status_evidence}
          {citation.repealed_by
            ? ` (Repealed by ${citation.repealed_by}${
                citation.repealed_by_kind ? `, ${citation.repealed_by_kind}` : ""
              })`
            : ""}
        </p>
      )}

      <p className="sources-meta">
        <strong>Crawled:</strong> {citation.crawled_at.slice(0, 10)}
      </p>
      <p className="sources-link-row">
        <a
          href={citation.source_url}
          target="_blank"
          rel="noopener noreferrer"
        >
          View official bdlaws source
        </a>
      </p>
    </aside>
  );
}
