"""Query normalization, Bangla script detection, and follow-up rewriting."""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence

from legal.answer.schemas import HistoryTurn, QueryTarget
from legal.parse.bdlaws import bangla_to_arabic_digits, normalize_unicode_nfc

_BANGLA_SCRIPT_RE = re.compile(r"[\u0980-\u09FF]")
_WS_RE = re.compile(r"\s+")
_FOLLOWUP_HINT_RE = re.compile(
    r"\b(?:it|its|that\s+act|this\s+act|that\s+section|this\s+section|the\s+same|also|what\s+about)\b",
    re.IGNORECASE,
)
_SEC_KW = r"(?:sections?|sec\.?|s\.?)"
_SEC_NUM = r"([0-9]+[A-Za-z]*(?:\([0-9A-Za-z]+\))?)"
_ACT_TITLE_PATTERN = (
    r"((?:The\s+)?[A-Z][A-Za-z0-9,'’\-]+(?:\s+(?:of|and|for|the|in|on|to|\([A-Za-z0-9\s]+\)|[A-Za-z][A-Za-z0-9,'’\-]+))*?"
    r"\s+(?:Act|Ordinance)(?:,?\s*(\d{4}))?)"
)
_TARGET_RE = re.compile(
    rf"\b{_SEC_KW}\s+{_SEC_NUM}\s+(?:of\s+)?{_ACT_TITLE_PATTERN}"
    r"(?=[?.!,;:]|\s+(?:say|state|provide|require|define|impose|regarding|when|about|and|or)\b|$)",
    re.IGNORECASE,
)
_COMMA_SEC_ACT_RE = re.compile(
    rf"\b{_SEC_KW}\s+{_SEC_NUM}\s*,\s*{_ACT_TITLE_PATTERN}",
    re.IGNORECASE,
)
_PAREN_TARGET_RE = re.compile(
    rf"{_ACT_TITLE_PATTERN}\s*\(\s*{_SEC_KW}\s+{_SEC_NUM}\s*\)",
    re.IGNORECASE,
)
_ACT_COMMA_SEC_RE = re.compile(
    rf"{_ACT_TITLE_PATTERN}\s*,\s*{_SEC_KW}\s+{_SEC_NUM}\b",
    re.IGNORECASE,
)
_ACT_IN_SEC_RE = re.compile(
    rf"{_ACT_TITLE_PATTERN}[^?.!]*?\bin\s+{_SEC_KW}\s+{_SEC_NUM}\b",
    re.IGNORECASE,
)
_UNDER_ACT_SEC_RE = re.compile(
    rf"\bUnder\s+{_ACT_TITLE_PATTERN}\s*,\s*{_SEC_KW}\s+{_SEC_NUM}\b",
    re.IGNORECASE,
)
_ACT_ONLY_RE = re.compile(_ACT_TITLE_PATTERN)
_PLURAL_AND_RE = re.compile(
    rf"\b{_SEC_KW}\s+([0-9]+[A-Za-z]*)\s+and\s+([0-9]+[A-Za-z]*)\b",
    re.IGNORECASE,
)
_RANGE_TO_RE = re.compile(
    r"\bsections\s+([0-9]+)\s+to\s+([0-9]+)\b",
    re.IGNORECASE,
)
_ANAPHORIC_SEC_RE = re.compile(
    rf"\b{_SEC_KW}\s+{_SEC_NUM}\s+of\s+(?:it|that\s+act|this\s+act)\b",
    re.IGNORECASE,
)
_SUBSEC_SUFFIX_RE = re.compile(r"\([^)]*\)$")
_STANDALONE_SEC_RE = re.compile(rf"\b{_SEC_KW}\s+{_SEC_NUM}\b", re.IGNORECASE)
_NAMED_STATUTE_RE = re.compile(
    r"\b(?:"
    r"(?!this\b|that\b|same\b|such\b|said\b|the\b|an\b|any\b|which\b|what\b|every\b|each\b)"
    r"[a-z0-9,'’\-]+\s+(?:act|ordinance|code)\b"
    r"|president'?s\s+order\b"
    r"|(?:csa|dsa)\s*\d{4}\b"
    r")",
    re.IGNORECASE,
)


def _fuzzy_match_act_title(candidate: str, known_titles: Sequence[str] | None) -> str:
    if not known_titles:
        return candidate
    cand_l = candidate.lower()
    for t in known_titles:
        t_clean = _WS_RE.sub(" ", t).strip()
        if cand_l in t_clean.lower() or t_clean.lower() in cand_l:
            return t_clean
    matches = difflib.get_close_matches(candidate, list(known_titles), n=1, cutoff=0.72)
    return matches[0] if matches else candidate


def _add_target(
    targets: list[QueryTarget],
    seen: set[tuple[str, str]],
    act_raw: str,
    year_raw: str | None,
    sec_raw: str,
    known_act_titles: Sequence[str] | None = None,
) -> None:
    sec_norm = bangla_to_arabic_digits(sec_raw).strip()
    sec = _SUBSEC_SUFFIX_RE.sub("", sec_norm).strip()
    act_clean = _WS_RE.sub(" ", act_raw).strip(" ,.;:")
    if act_clean.lower().startswith("the "):
        act_clean = act_clean[4:]
    if year_raw is None:
        yr_m = re.search(r"(?:,\s*|\s+)(\d{4})$", act_clean)
        if yr_m:
            year_raw = yr_m.group(1)
    act_clean = _fuzzy_match_act_title(act_clean, known_act_titles)
    year = int(year_raw) if year_raw else None
    key = (sec.lower(), act_clean.lower())
    if act_clean and sec and key not in seen:
        seen.add(key)
        targets.append(QueryTarget(act_name=act_clean, year=year, section_number=sec))


def extract_query_targets(
    query_text: str,
    *,
    known_act_titles: Sequence[str] | None = None,
) -> list[QueryTarget]:
    """Rule-based extraction of statutory Act + section targets (no LLM)."""
    norm_q = normalize_query(query_text)
    if re.search(r"\b(?:President'?s\s+Order|article|rule)\b|ধারা", norm_q, re.IGNORECASE):
        return []

    targets: list[QueryTarget] = []
    seen: set[tuple[str, str]] = set()

    if " — " in norm_q:
        prior_part, current_part = norm_q.split(" — ", 1)
        prior_acts = _ACT_ONLY_RE.findall(prior_part)
        if prior_acts:
            prior_act, prior_year = prior_acts[-1]
            for sec_raw in _ANAPHORIC_SEC_RE.findall(current_part):
                _add_target(targets, seen, prior_act, prior_year or None, sec_raw, known_act_titles)

    for sec_raw, act_raw, year_raw in _TARGET_RE.findall(norm_q):
        _add_target(targets, seen, act_raw, year_raw or None, sec_raw, known_act_titles)

    for sec_raw, act_raw, year_raw in _COMMA_SEC_ACT_RE.findall(norm_q):
        _add_target(targets, seen, act_raw, year_raw or None, sec_raw, known_act_titles)

    for act_raw, year_raw, sec_raw in _PAREN_TARGET_RE.findall(norm_q):
        _add_target(targets, seen, act_raw, year_raw or None, sec_raw, known_act_titles)

    for act_raw, year_raw, sec_raw in _ACT_COMMA_SEC_RE.findall(norm_q):
        _add_target(targets, seen, act_raw, year_raw or None, sec_raw, known_act_titles)

    for act_raw, year_raw, sec_raw in _ACT_IN_SEC_RE.findall(norm_q):
        _add_target(targets, seen, act_raw, year_raw or None, sec_raw, known_act_titles)

    for act_raw, year_raw, sec_raw in _UNDER_ACT_SEC_RE.findall(norm_q):
        _add_target(targets, seen, act_raw, year_raw or None, sec_raw, known_act_titles)

    acts_in_q = _ACT_ONLY_RE.findall(norm_q)
    if acts_in_q:
        act_raw, year_raw = acts_in_q[0]
        for sec_a, sec_b in _PLURAL_AND_RE.findall(norm_q):
            _add_target(targets, seen, act_raw, year_raw or None, sec_a, known_act_titles)
            _add_target(targets, seen, act_raw, year_raw or None, sec_b, known_act_titles)
        for lo_s, hi_s in _RANGE_TO_RE.findall(norm_q):
            lo, hi = int(lo_s), int(hi_s)
            if 0 <= hi - lo <= 20:
                for n in range(lo, hi + 1):
                    _add_target(targets, seen, act_raw, year_raw or None, str(n), known_act_titles)

    # Fuzzy DB title fallback when known_act_titles matched an Act without Act|Ordinance suffix.
    if not targets and known_act_titles:
        secs = _STANDALONE_SEC_RE.findall(norm_q)
        if secs:
            norm_lower = norm_q.lower()
            for title in known_act_titles:
                t_clean = _WS_RE.sub(" ", title).strip()
                t_base = re.sub(r",?\s*\d{4}$", "", t_clean).strip()
                if len(t_base) >= 8 and t_base.lower() in norm_lower:
                    for s in secs:
                        _add_target(targets, seen, t_clean, None, s, known_act_titles)
                    break

    return targets


def normalize_query(text: str) -> str:
    """Normalize query text per D19: NFC Unicode, Bangla-to-Arabic digits, collapsed whitespace."""
    nfc = normalize_unicode_nfc(text)
    digits = bangla_to_arabic_digits(nfc)
    return _WS_RE.sub(" ", digits).strip()


def is_bangla_query(text: str) -> bool:
    """Return True if the query contains Bangla script characters."""
    return bool(_BANGLA_SCRIPT_RE.search(text))


def names_an_act(question: str) -> bool:
    """Return True if the question explicitly names a statute/Act rather than an anaphor."""
    norm_q = normalize_query(question)
    return bool(_NAMED_STATUTE_RE.search(norm_q))


def is_elliptical_followup(question: str) -> bool:
    """Return True only when a message is an elliptical follow-up (no Act named)."""
    norm_q = normalize_query(question)
    if not norm_q or names_an_act(norm_q):
        return False
    return (
        len(norm_q.split()) <= 4
        or bool(_FOLLOWUP_HINT_RE.search(norm_q))
        or bool(_STANDALONE_SEC_RE.search(norm_q))
    )


def rewrite_followup(question: str, history: list[HistoryTurn]) -> str:
    """Resolve short or anaphoric follow-ups against the most recent user turn."""
    norm_q = normalize_query(question)
    if not history or not is_elliptical_followup(norm_q):
        return norm_q

    prior_users = [normalize_query(t.content) for t in history if t.role == "user"]
    if not prior_users:
        return norm_q

    anchor = prior_users[-1]
    if not names_an_act(anchor):
        for prev in reversed(prior_users[-3:]):
            if names_an_act(prev):
                anchor = prev
                break

    return f"{anchor} — {norm_q}"
