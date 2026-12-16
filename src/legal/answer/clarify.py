"""HITL clarification question generator and answer merger using Groq."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from typing import Any

from legal.answer.act_catalog import (
    DEFAULT_ACT_CATALOG,
    CatalogAct,
    detect_repeal_intent,
    resolve_act,
)
from legal.answer.normalizer import normalize_query
from legal.answer.query_rewrite import _SECTION_RE, _YEAR_RE, GROQ_BASE_URL
from legal.answer.schemas import ClarificationAnswer, ClarifyQuestion, ClarifyResponse
from legal.core.boundaries import check_query_boundary

logger = logging.getLogger(__name__)

DEFAULT_CLARIFY_MODEL = "openai/gpt-oss-20b"
_STOPWORDS = frozenset(
    {
        "what",
        "which",
        "when",
        "where",
        "under",
        "about",
        "section",
        "bangladesh",
        "statute",
        "statutes",
        "penalty",
        "punishment",
        "law",
        "laws",
        "does",
        "with",
        "from",
        "that",
        "this",
    }
)

_CLARIFY_SYSTEM_PROMPT = (
    "You generate up to 2 short clarifying questions for a Bangladesh statute search engine. "
    "Questions must ONLY narrow which statute applies (Act name, year, or type of proceeding). "
    "NEVER ask about personal circumstances or give legal advice. "
    "If the question is already clear, return an empty questions list. "
    'Return strict JSON matching {"questions": [{"question": "...", "choices": ["..."]}]}.'
)

_MERGE_SYSTEM_PROMPT = (
    "Merge the original Bangladesh statute question with the user's clarification answers "
    "into one concise, standalone search question. "
    "Do NOT invent any Act name, year, or section number not present in the original question "
    "or the user's clarification answers. Preserve any repeal-related wording. "
    'Return strict JSON matching {"merged_query": "..."}.'
)


def find_candidate_acts(
    query: str,
    catalog: Sequence[CatalogAct],
    *,
    limit: int = 4,
) -> list[CatalogAct]:
    """Find catalog Acts whose title/aliases share meaningful tokens with the query."""
    tokens = {
        t
        for t in re.findall(r"[a-z]{4,}", normalize_query(query).lower())
        if t not in _STOPWORDS
    }
    if not tokens:
        return []

    scored: list[tuple[int, CatalogAct]] = []
    for act in catalog:
        haystack = " ".join([act.title.lower(), *(a.lower() for a in act.aliases)])
        hits = sum(1 for tok in tokens if tok in haystack)
        if hits > 0:
            scored.append((hits, act))

    scored.sort(key=lambda item: (-item[0], item[1].title))
    return [act for _, act in scored[:limit]]


def clarify_question(
    question: str,
    *,
    catalog: Sequence[CatalogAct] = DEFAULT_ACT_CATALOG,
    client: Any = None,
    api_key: str | None = None,
    model: str = DEFAULT_CLARIFY_MODEL,
    timeout_s: float = 4.0,
) -> ClarifyResponse:
    """Return up to 2 statute-narrowing clarifying questions (or boundary notice)."""
    trimmed = question.strip()
    if not trimmed:
        return ClarifyResponse(questions=[])

    boundary_msg = check_query_boundary(trimmed)
    if boundary_msg is not None:
        return ClarifyResponse(questions=[], boundary_notice=boundary_msg)

    candidates = find_candidate_acts(trimmed, catalog, limit=4)
    mc_question: ClarifyQuestion | None = None
    if len(candidates) >= 2:
        mc_question = ClarifyQuestion(
            id="q_act",
            question="Which Act does your question refer to?",
            choices=[c.title for c in candidates],
        )

    if client is None:
        if not api_key:
            return ClarifyResponse(questions=[mc_question] if mc_question else [])
        from openai import OpenAI

        client = OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, timeout=timeout_s)

    cand_hint = (
        f"\nCandidate Acts: {', '.join(c.title for c in candidates)}" if candidates else ""
    )
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": _CLARIFY_SYSTEM_PROMPT},
                {"role": "user", "content": f"Question: {trimmed}{cand_hint}"},
            ],
            reasoning_effort="low",
            max_tokens=220,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "clarify_questions",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {
                            "questions": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "question": {"type": "string"},
                                        "choices": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                    },
                                    "required": ["question", "choices"],
                                    "additionalProperties": False,
                                },
                            }
                        },
                        "required": ["questions"],
                        "additionalProperties": False,
                    },
                },
            },
            timeout=timeout_s,
        )
        content = resp.choices[0].message.content
        parsed = json.loads(content)
        raw_qs = parsed.get("questions", [])
        out: list[ClarifyQuestion] = []
        if mc_question is not None:
            out.append(mc_question)
        for idx, item in enumerate(raw_qs):
            if len(out) >= 2:
                break
            q_text = str(item.get("question", "")).strip()
            if not q_text:
                continue
            if mc_question is not None and "which act" in q_text.lower():
                continue
            choices = [str(ch).strip() for ch in item.get("choices", []) if str(ch).strip()]
            out.append(ClarifyQuestion(id=f"q_{idx + 1}", question=q_text, choices=choices))
        return ClarifyResponse(questions=out[:2])
    except Exception as exc:
        logger.warning("Clarify call failed (%s); returning candidate fallback", exc)
        return ClarifyResponse(questions=[mc_question] if mc_question else [])


def merge_clarifications(
    question: str,
    clarifications: Sequence[ClarificationAnswer],
    *,
    catalog: Sequence[CatalogAct] = DEFAULT_ACT_CATALOG,
    client: Any = None,
    api_key: str | None = None,
    model: str = DEFAULT_CLARIFY_MODEL,
    timeout_s: float = 4.0,
) -> str:
    """Merge question + HITL answers with rewriter guardrails and deterministic fallback."""
    base = question.strip()
    answers = [c.a.strip() for c in clarifications if c.a and c.a.strip()]
    if not answers:
        return base

    fallback = f"{base} (context: {'; '.join(answers)})"
    if client is None:
        if not api_key:
            return fallback
        from openai import OpenAI

        client = OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, timeout=timeout_s)

    pairs = "\n".join(f"- {c.q}: {c.a.strip()}" for c in clarifications if c.a and c.a.strip())
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": _MERGE_SYSTEM_PROMPT},
                {"role": "user", "content": f"Original: {base}\nClarifications:\n{pairs}"},
            ],
            reasoning_effort="low",
            max_tokens=160,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "merged_clarification",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {"merged_query": {"type": "string"}},
                        "required": ["merged_query"],
                        "additionalProperties": False,
                    },
                },
            },
            timeout=timeout_s,
        )
        parsed = json.loads(resp.choices[0].message.content)
        candidate = str(parsed.get("merged_query", "")).strip()
        if not candidate:
            return fallback
        allowed_source = f"{base} {' '.join(answers)}"
        cand_norm = normalize_query(candidate)
        orig_norm = normalize_query(allowed_source)
        if len(cand_norm) > max(200, len(orig_norm) * 2):
            return fallback
        if set(_YEAR_RE.findall(cand_norm)) - set(_YEAR_RE.findall(orig_norm)):
            return fallback
        if {s.lower() for s in _SECTION_RE.findall(cand_norm)} - {
            s.lower() for s in _SECTION_RE.findall(orig_norm)
        }:
            return fallback
        orig_act = resolve_act(orig_norm, catalog)
        cand_act = resolve_act(cand_norm, catalog)
        if cand_act is not None and (orig_act is None or cand_act.act.title != orig_act.act.title):
            return fallback
        orig_repeal, _ = detect_repeal_intent(orig_norm, catalog)
        if orig_repeal and not detect_repeal_intent(cand_norm, catalog)[0]:
            return fallback
        return candidate
    except Exception as exc:
        logger.warning("Clarification merge failed (%s); using deterministic fallback", exc)
        return fallback
