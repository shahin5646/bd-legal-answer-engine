"""Experimental Groq-backed query rewriter with strict code-enforced guardrails."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from legal.answer.act_catalog import DEFAULT_ACT_CATALOG, CatalogAct, resolve_act
from legal.answer.normalizer import normalize_query

logger = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_REWRITE_MODEL = "openai/gpt-oss-120b"

REWRITE_SYSTEM_PROMPT = (
    "You rewrite legal search queries for Bangladesh statutes. "
    "Normalize wording, expand abbreviations, translate Bangla or mixed Bangla-English "
    "into plain English, and make vague questions more specific. "
    "NEVER add, swap, or update an Act name, year, or section number that is not in the "
    "original message. Do NOT decide whether a law is repealed or current. "
    "If the question is already clear, return it unchanged. "
    'Return strict JSON matching {"rewritten_query": "..."}.'
)

_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
_SECTION_RE = re.compile(r"(?:\b(?:sections?|sec\.?|s\.?)|ধারা)\s*([0-9]+[A-Za-z]*)\b", re.IGNORECASE)
_NAMED_ACT_PHRASE_RE = re.compile(
    r"\b(?:"
    r"(?!this\b|that\b|same\b|such\b|said\b|the\b|an\b|any\b|which\b|what\b|every\b|each\b)"
    r"[a-z0-9,'’\-]+(?:\s+(?:of|and|for|the|in|on|to|[a-z0-9,'’\-]+)){0,6}\s+(?:act|ordinance|code)\b"
    r"|president'?s\s+order\b"
    r")",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RewriteResult:
    """Outcome of a single query rewrite attempt."""

    rewritten: str | None
    used: bool
    reason: str
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0


def _validate_rewrite(
    original: str,
    candidate: str,
    *,
    catalog: Sequence[CatalogAct],
) -> str | None:
    """Return rejection reason if candidate violates guardrails, else None."""
    cleaned = candidate.strip()
    if not cleaned:
        return "empty_output"

    max_len = max(200, len(original) * 2)
    if len(cleaned) > max_len:
        return "length_cap_exceeded"

    orig_norm = normalize_query(original)
    cand_norm = normalize_query(cleaned)

    orig_years = set(_YEAR_RE.findall(orig_norm))
    cand_years = set(_YEAR_RE.findall(cand_norm))
    if cand_years - orig_years:
        return "guardrail_invented_year"

    orig_secs = {s.lower() for s in _SECTION_RE.findall(orig_norm)}
    cand_secs = {s.lower() for s in _SECTION_RE.findall(cand_norm)}
    if cand_secs - orig_secs:
        return "guardrail_invented_section"

    orig_act = resolve_act(orig_norm, catalog)
    cand_act = resolve_act(cand_norm, catalog)
    if cand_act is not None:
        if orig_act is None or cand_act.act.title != orig_act.act.title:
            return "guardrail_invented_act"

    orig_lower = orig_norm.lower()
    for match in _NAMED_ACT_PHRASE_RE.finditer(cand_norm):
        phrase = match.group(0).strip().lower()
        if phrase not in orig_lower:
            return "guardrail_invented_act"

    return None


def rewrite_query(
    original: str,
    history: list[str],
    *,
    client: Any = None,
    api_key: str | None = None,
    model: str = DEFAULT_REWRITE_MODEL,
    timeout_s: float = 4.0,
    catalog: Sequence[CatalogAct] = DEFAULT_ACT_CATALOG,
) -> RewriteResult:
    """Rewrite a user query via Groq with low reasoning effort and strict guardrails."""
    t0 = time.perf_counter()
    if not original.strip():
        return RewriteResult(rewritten=original, used=False, reason="empty_input")

    if client is None:
        if not api_key:
            return RewriteResult(rewritten=original, used=False, reason="missing_groq_api_key")
        from openai import OpenAI

        client = OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, timeout=timeout_s)

    user_parts: list[str] = []
    if history:
        trimmed = [h.strip() for h in history[-3:] if h.strip()]
        if trimmed:
            user_parts.append("Recent turns:\n" + "\n".join(f"- {h}" for h in trimmed))
    user_parts.append(f"Original query: {original}")
    user_msg = "\n\n".join(user_parts)

    tokens_in = 0
    tokens_out = 0
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": REWRITE_SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            reasoning_effort="low",
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "query_rewrite",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {"rewritten_query": {"type": "string"}},
                        "required": ["rewritten_query"],
                        "additionalProperties": False,
                    },
                },
            },
            timeout=timeout_s,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        usage = getattr(resp, "usage", None)
        if usage is not None:
            tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
            tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)

        content = resp.choices[0].message.content
        if not isinstance(content, str) or not content.strip():
            raise ValueError("empty response content")
        parsed = json.loads(content)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("rewritten_query"), str):
            raise ValueError("missing rewritten_query string")
        candidate = parsed["rewritten_query"].strip()
    except TimeoutError:
        latency_ms = (time.perf_counter() - t0) * 1000.0
        logger.warning("Query rewrite failed: timeout after %.1fms", latency_ms)
        return RewriteResult(
            rewritten=original,
            used=False,
            reason="timeout",
            latency_ms=latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
    except Exception as exc:
        latency_ms = (time.perf_counter() - t0) * 1000.0
        exc_name = type(exc).__name__
        status_code = getattr(exc, "status_code", None)
        if "Timeout" in exc_name:
            reason = "timeout"
        elif status_code == 429 or "RateLimit" in exc_name:
            reason = "rate_limit_429"
        elif isinstance(exc, (json.JSONDecodeError, ValueError, KeyError, TypeError, AttributeError)):
            reason = "malformed_output"
        else:
            reason = f"error:{exc_name}"
        logger.warning("Query rewrite fallback (%s): %s", reason, exc)
        return RewriteResult(
            rewritten=original,
            used=False,
            reason=reason,
            latency_ms=latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )

    rejection = _validate_rewrite(original, candidate, catalog=catalog)
    if rejection is not None:
        logger.warning("Query rewrite rejected (%s); keeping original", rejection)
        return RewriteResult(
            rewritten=original,
            used=False,
            reason=rejection,
            latency_ms=latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )

    if candidate == original.strip():
        return RewriteResult(
            rewritten=original,
            used=False,
            reason="unchanged",
            latency_ms=latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )

    return RewriteResult(
        rewritten=candidate,
        used=True,
        reason="rewritten",
        latency_ms=latency_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )
