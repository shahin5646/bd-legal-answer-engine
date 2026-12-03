"""URL canonicalization, domain extraction, and soft-404 detection."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_LEGAL_TRACKING_PARAMS = {"ref", "fbclid", "gclid", "src"}

_SOFT_404_PATTERNS = [
    r"\b404\s+not\s+found\b",
    r"\b404\s*-\s*not\s+found\b",
    r"\bpage\s+not\s+found\b",
    r"\bpage\s+could\s+not\s+be\s+found\b",
    r"\brequested\s+page\s+not\s+found\b",
    r"\bno\s+page\s+found\b",
    r"\barticle\s+not\s+found\b",
    r"\bcontent\s+not\s+found\b",
    r"\bthis\s+page\s+does\s+not\s+exist\b",
    r"\bthe\s+page\s+cannot\s+be\s+found\b",
    r"\bthe\s+page\s+you\s+requested\s+cannot\s+be\s+found\b",
    r"\bwe\s+couldn'?t\s+find\s+(?:that|the)\s+page\b",
    r"\bwe\s+can'?t\s+seem\s+to\s+find\s+the\s+page\b",
    r"\bpage\s+is\s+unavailable\b",
    r"\bpage\s+not\s+available\b",
    r"\bresource\s+not\s+found\b",
    r"\boops!?(?:\s+404)?\b",
    r"\bsorry,?\s+an\s+error\s+has\s+occur(?:r)?ed\b",
    r"\bpage\s+you\s+(?:are\s+looking\s+for|requested)\s+(?:does\s+not\s+exist|cannot\s+be\s+found|could\s+not\s+be\s+found)\b",
    r"\bthe\s+requested\s+url\s+was\s+not\s+found\b",
    r"\bdocument\s+not\s+found\b",
    r"\bobject\s+not\s+found",
    r"\berror\s+404\b",
    r"\b404\s+error\b",
]


def extract_domain(url: str) -> str:
    """Return lowercase registered netloc without leading 'www.'."""
    try:
        netloc = urlparse(url).netloc.lower()
        return netloc.removeprefix("www.") or "unknown"
    except Exception:
        return "unknown"


def canonicalize_url(url: str, *, strip_lang: bool = False) -> str | None:
    """Normalise a URL (scheme, host, trailing slash, tracking params, fragment)."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned:
        return None

    try:
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return None

        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        filtered = [
            (k, v)
            for k, v in pairs
            if not k.lower().startswith("utm_")
            and k.lower() not in _LEGAL_TRACKING_PARAMS
            and not (strip_lang and k.lower() == "lang")
        ]
        new_query = urlencode(sorted(filtered))
        netloc = parsed.netloc.lower().removeprefix("www.")
        path = parsed.path.rstrip("/") if parsed.path not in {"", "/"} else "/"

        return urlunparse(
            (parsed.scheme.lower(), netloc, path, parsed.params, new_query, "")
        )
    except Exception:
        return None


def is_soft_404(text: str) -> bool:
    """Detect whether text indicates a 'soft 404' page (HTTP 200 with error/missing page text)."""
    if not text:
        return False
    sample = text[:2000].lower()
    for pattern in _SOFT_404_PATTERNS:
        if re.search(pattern, sample, re.IGNORECASE):
            return True
    return False
