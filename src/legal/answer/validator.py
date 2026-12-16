"""Per-sentence streaming citation, quote, figure, and repeal validator."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from legal.answer.fixed_texts import format_repeal_text
from legal.answer.schemas import AnswerSentence, CitationMetadata, RetrievedChunk
from legal.parse.bdlaws import bangla_to_arabic_digits, normalize_unicode_nfc

_WS_RE = re.compile(r"\s+")
_QUOTE_RE = re.compile(r'"([^"]{3,})"|“([^”]{3,})”')
_SEC_REF_RE = re.compile(
    r"\bsection\s+([0-9]+[A-Za-z]*)\s+of\s+(?:the\s+)?([A-Z][A-Za-z0-9\s,'’\-]+?(?:\d{4})?)(?=[,.;:\)]|$)",
    re.IGNORECASE,
)
_BARE_SEC_REF_RE = re.compile(r"\bsection\s+([0-9]+[A-Za-z]*)\b(?!\s+of\b)", re.IGNORECASE)
_FIGURE_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")
_REPEAL_WORD_RE = re.compile(r"\brepeal(?:ed|ing|s)?\b", re.IGNORECASE)


def _repeal_notice_for_chunk(chunk: RetrievedChunk) -> str:
    if (
        not chunk.metadata.repealing_instrument_identified
        or chunk.metadata.repealed_by_kind == "unknown"
    ):
        return "repeal notice found, repealing instrument not identified"
    return chunk.metadata.status_evidence or "repeal notice found"


def _collapse_ws(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


_EDGE_STRIP_CHARS = " \t\r\n,.;:\"'“”‘’"


def _normalize_for_quote_match(text: str) -> str:
    """Normalize NFC, curly/straight quotes, and whitespace for exact substring checks."""
    nfc = normalize_unicode_nfc(text)
    straight = (
        nfc.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
    )
    return _collapse_ws(straight)


def _strip_quote_edges(quote: str) -> str:
    """Strip whitespace, edge punctuation (, . ; :), and quotes from quote edges only."""
    return quote.strip(_EDGE_STRIP_CHARS)


@dataclass(frozen=True)
class ValidatedSentence:
    """A sentence that passed all checks, paired with metadata-only citations."""

    sentence_text: str
    citations: list[CitationMetadata]


@dataclass(frozen=True)
class StreamValidationResult:
    """Result of validating a sequence of generated sentences."""

    accepted: list[ValidatedSentence]
    withheld_reason: str | None = None
    repeal_intercept: str | None = None


def validate_sentence(
    sentence: AnswerSentence,
    chunk_map: dict[str, RetrievedChunk],
    *,
    allow_repealed_citation: bool = False,
) -> tuple[ValidatedSentence | None, str | None, str | None]:
    """Validate one sentence. Returns (validated, failure_reason, repeal_intercept)."""
    if not sentence.cited_chunk_ids:
        return None, "missing_citation", None

    cited_chunks: list[RetrievedChunk] = []
    for cid in sentence.cited_chunk_ids:
        chunk = chunk_map.get(cid)
        if chunk is None:
            return None, f"unknown_chunk_id:{cid}", None
        cited_chunks.append(chunk)

    # 1. Intercept repealed chunks unless caller explicitly allows repealed citations;
    #    even when allowed, reject any sentence that omits the repeal notice.
    for chunk in cited_chunks:
        if chunk.metadata.status == "repeal_notice_found":
            notice = _repeal_notice_for_chunk(chunk)
            if not allow_repealed_citation:
                return None, "repealed_chunk_cited", format_repeal_text(notice)
            if not _REPEAL_WORD_RE.search(sentence.sentence_text):
                return None, "missing_repeal_notice", format_repeal_text(notice)

    cited_texts_ws = [_normalize_for_quote_match(c.text) for c in cited_chunks]
    cited_texts_digits = [bangla_to_arabic_digits(t) for t in cited_texts_ws]

    # 2. Verify every quoted phrase appears verbatim in a cited chunk (NFC + whitespace/quote-normalized)
    for m in _QUOTE_RE.finditer(sentence.sentence_text):
        quote = _strip_quote_edges(_normalize_for_quote_match(m.group(1) or m.group(2)))
        if len(quote.split()) < 4:
            return None, f"quote_too_short:{quote}", None
        if not any(quote in ct for ct in cited_texts_ws):
            return None, f"fabricated_quote:{quote}", None

    # 3. Verify every "section N of Act X" reference matches a cited chunk's metadata
    for sec_num_raw, act_ref_raw in _SEC_REF_RE.findall(sentence.sentence_text):
        sec_num = bangla_to_arabic_digits(sec_num_raw).strip().lower()
        act_words = [
            w.lower()
            for w in re.findall(r"[A-Za-z0-9]+", act_ref_raw)
            if w.lower() not in {"the", "act", "ordinance", "of"}
        ]
        matched = False
        for chunk in cited_chunks:
            meta_sec = bangla_to_arabic_digits(chunk.metadata.section_number).strip().lower()
            meta_title_lower = chunk.metadata.act_title.lower()
            if meta_sec == sec_num and all(w in meta_title_lower for w in act_words):
                matched = True
                break
        if not matched:
            return None, f"wrong_section_ref:section {sec_num_raw} of {act_ref_raw.strip()}", None

    # 3b. Verify bare "section N" references match a cited chunk's section_number or appear in its text
    for sec_num_raw in _BARE_SEC_REF_RE.findall(sentence.sentence_text):
        sec_num = bangla_to_arabic_digits(sec_num_raw).strip().lower()
        in_meta = any(
            bangla_to_arabic_digits(c.metadata.section_number).strip().lower() == sec_num
            for c in cited_chunks
        )
        in_text = any(
            re.search(rf"\b(?:section|sec\.?)\s+{re.escape(sec_num)}\b", ct, re.IGNORECASE)
            for ct in cited_texts_digits
        )
        if not (in_meta or in_text):
            return None, f"wrong_section_ref:section {sec_num_raw}", None

    # 4. Verify every figure (year, amount, period, number) appears in a cited chunk or metadata
    norm_sentence = bangla_to_arabic_digits(sentence.sentence_text)
    for fig in _FIGURE_RE.findall(norm_sentence):
        in_text = any(
            re.search(rf"(?<!\d){re.escape(fig)}(?!\d)", ct)
            for ct in cited_texts_digits
        )
        in_meta = any(
            fig == bangla_to_arabic_digits(c.metadata.section_number)
            or (c.metadata.year is not None and fig == str(c.metadata.year))
            for c in cited_chunks
        )
        if not (in_text or in_meta):
            return None, f"wrong_figure:{fig}", None

    citations = [c.metadata for c in cited_chunks]
    return ValidatedSentence(sentence_text=sentence.sentence_text, citations=citations), None, None


def validate_stream(
    sentences: Sequence[AnswerSentence],
    chunks: Sequence[RetrievedChunk],
    *,
    allow_repealed_citation: bool = False,
) -> StreamValidationResult:
    """Validate sentences in order; withhold the first failing sentence and all subsequent ones."""
    chunk_map = {c.chunk_id: c for c in chunks}
    accepted: list[ValidatedSentence] = []

    for sent in sentences:
        validated, reason, repeal_msg = validate_sentence(
            sent,
            chunk_map,
            allow_repealed_citation=allow_repealed_citation,
        )
        if validated is None:
            return StreamValidationResult(
                accepted=accepted,
                withheld_reason=reason,
                repeal_intercept=repeal_msg,
            )
        accepted.append(validated)

    return StreamValidationResult(accepted=accepted)
