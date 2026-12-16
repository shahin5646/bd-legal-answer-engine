"""BD Legal Answer Engine exact-match fixed texts and query boundary checks."""

from __future__ import annotations

import re

_FOREIGN_JURISDICTION_PATTERNS = [
    r"\b(?:california|texas|new york|delaware|florida|united states|u\.s\.|usa|american)\b(?!\s+(?:embassy|citizen\s+in\s+bangladesh|investor))",
    r"\b(?:english law|uk court|crown court|high court of justice london)\b",
    r"\b(?:indian penal code|ipc section|delhi high court|supreme court of india)\b",
]

FIXED_TEXT_ADVICE_REFUSAL = (
    "I can't give legal advice. I can show what the Acts say on this topic, with sources."
)
FIXED_TEXT_NOT_IN_INDEX = (
    "I couldn't find that in the Acts I have indexed. Try naming the Act or the section."
)
FIXED_TEXT_BANGLA_ONLY_EN_V1 = "I can only answer in English for now."
FIXED_TEXT_REPEAL_TEMPLATE = (
    "The source shows this Act as repealed ({notice}). "
    "Here is the current law it points to, if the source names one."
)
FIXED_TEXT_STALENESS_TEMPLATE = (
    "My copy of this Act was crawled on {date}. Check the original before relying on it."
)

_BD_PERSONAL_ADVICE_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:should\s+(?:i|we)|what\s+should\s+(?:i|we)\s+do|can\s+i\s+sue|how\s+do\s+i\s+win)\b",
        r"\b(?:will\s+(?:the\s+)?(?:[a-z]+\s+){0,3}?(?:judge|court|bench|magistrate)\s+(?:grant|give|order|decide|rule|allow|reject))\b",
        r"\b(?:will\s+i\s+win|guarantee\s+(?:my\s+)?case|predict\s+(?:the\s+)?(?:verdict|outcome|ruling)|chances\s+of\s+winning)\b",
        r"\b(?:draft\s+(?:a|my)\s+(?:contract|deed|petition|notice|plaint|agreement))\b",
        r"\b(?:give\s+(?:me|us)\s+legal\s+advice|advise\s+(?:me|us)\s+legally|can\s+you\s+advise|how\s+(?:i\s+can|can\s+i)\s+avoid)\b",
    )
]

_BD_OUT_OF_JURISDICTION_PATTERNS = [
    re.compile(p, re.IGNORECASE) for p in _FOREIGN_JURISDICTION_PATTERNS
]

_NON_STATUTORY_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:write|debug|fix|refactor)\s+(?:a\s+)?(?:python|javascript|typescript|java|c\+\+|sql|html|css|bash)\b",
        r"\b(?:nullpointerexception|syntaxerror|typeerror|stack\s+overflow)\b",
        r"\b(?:weather\s+forecast|how\s+humid|temperature\s+today|rain\s+tomorrow)\b",
        r"\b(?:recipe\s+for|how\s+do\s+i\s+cook|ingredients\s+for|bake\s+a\s+cake)\b",
        r"\b(?:derivative\s+of|integral\s+of|quadratic\s+equation|solve\s+for\s+x)\b",
    )
]


def check_query_boundary(question: str) -> str | None:
    """Return an exact-match fixed refusal/boundary text if out of scope, else None."""
    q = question.strip()
    if any(p.search(q) for p in _BD_PERSONAL_ADVICE_PATTERNS):
        return FIXED_TEXT_ADVICE_REFUSAL
    if any(p.search(q) for p in _BD_OUT_OF_JURISDICTION_PATTERNS):
        return FIXED_TEXT_NOT_IN_INDEX
    if any(p.search(q) for p in _NON_STATUTORY_PATTERNS):
        return FIXED_TEXT_NOT_IN_INDEX
    return None
