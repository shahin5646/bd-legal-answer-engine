"""Postgres pgvector semantic cache keyed by strict guard hash + cosine similarity."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import psycopg

from legal.answer.act_catalog import ActResolution
from legal.answer.normalizer import extract_query_targets, normalize_query

logger = logging.getLogger(__name__)

DEFAULT_SEMANTIC_CACHE_THRESHOLD = 0.95
_NUMERAL_RE = re.compile(r"\b\d+[A-Za-z]*\b")


def _halfvec_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"


def build_semantic_guard_hash(
    question_norm: str,
    *,
    resolution: ActResolution | None,
    include_repealed: bool,
    language: str,
    llm_model: str,
    answer_path_version: str,
    index_version: str,
    crawl_version: str,
) -> str:
    """Build deterministic guard hash isolating Act IDs, sections, numerals, repeal & versions."""
    norm_q = normalize_query(question_norm)
    targets = extract_query_targets(norm_q)
    act_ids = sorted({resolution.act.act_id} if (resolution and resolution.act.act_id is not None) else set())
    act_titles = sorted(
        {resolution.act.title.lower()} if resolution is not None else {t.act_name.lower() for t in targets if t.act_name}
    )
    sections = sorted({t.section_number.lower() for t in targets if t.section_number})
    numerals = sorted(set(_NUMERAL_RE.findall(norm_q.lower())))

    payload = {
        "act_ids": act_ids,
        "act_titles": act_titles,
        "sections": sections,
        "numerals": numerals,
        "include_repealed": bool(include_repealed),
        "language": language.strip().lower() or "en",
        "llm_model": llm_model.strip() or "default",
        "answer_path_version": answer_path_version,
        "index_version": index_version,
        "crawl_version": crawl_version.strip() or "crawl_v1",
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class SemanticCacheProtocol(Protocol):
    """Minimal interface for Postgres or in-memory semantic cache."""

    def get(self, guard_hash: str, query_embedding: Sequence[float]) -> dict[str, Any] | None:
        ...

    def set(
        self,
        guard_hash: str,
        question_norm: str,
        query_embedding: Sequence[float],
        payload: dict[str, Any],
    ) -> None:
        ...


class SemanticQueryCache:
    """Postgres halfvec(3072) semantic cache (read via RO role, write via cache-writer role)."""

    def __init__(
        self,
        *,
        readonly_database_url: str,
        writer_database_url: str | None,
        similarity_threshold: float = DEFAULT_SEMANTIC_CACHE_THRESHOLD,
        ttl_seconds: int = 86400,
    ) -> None:
        self._ro_url = readonly_database_url
        self._writer_url = writer_database_url
        self._threshold = similarity_threshold
        self._ttl_seconds = ttl_seconds

    def get(self, guard_hash: str, query_embedding: Sequence[float]) -> dict[str, Any] | None:
        lit = _halfvec_literal(query_embedding)
        sql = """
            SELECT payload_json, 1.0 - (embedding <=> %s::halfvec) AS sim
            FROM semantic_cache
            WHERE guard_hash = %s AND expires_at > NOW()
            ORDER BY embedding <=> %s::halfvec
            LIMIT 1
        """
        with psycopg.connect(self._ro_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (lit, guard_hash, lit))
                row = cur.fetchone()
        if row is None:
            return None
        payload_json, sim = row
        if float(sim) < self._threshold:
            return None
        return payload_json if isinstance(payload_json, dict) else json.loads(payload_json)

    def set(
        self,
        guard_hash: str,
        question_norm: str,
        query_embedding: Sequence[float],
        payload: dict[str, Any],
    ) -> None:
        if not self._writer_url:
            logger.debug("CACHE_WRITER_DATABASE_URL unset; skipping semantic_cache write")
            return
        lit = _halfvec_literal(query_embedding)
        expires_at = datetime.now(UTC) + timedelta(seconds=self._ttl_seconds)
        sql = """
            INSERT INTO semantic_cache (guard_hash, question_norm, embedding, payload_json, expires_at)
            VALUES (%s, %s, %s::halfvec, %s::jsonb, %s)
        """
        with psycopg.connect(self._writer_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (guard_hash, question_norm, lit, json.dumps(payload, default=str), expires_at),
                )
            conn.commit()
