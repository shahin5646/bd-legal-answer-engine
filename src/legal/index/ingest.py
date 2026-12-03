"""Resumable corpus ingestion, Postgres upsert (0007 ON CONFLICT), and batch embedding (Phase 1)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import psycopg

from legal.index.chunker import chunk_act_sections
from legal.index.dedup import detect_near_duplicates
from legal.parse.bdlaws import (
    ParsedAct,
    ParseError,
    ParseReviewItem,
    parse_bdlaws_bytes,
    parse_bdlaws_html,
)


class BatchEmbedderProtocol(Protocol):
    """Minimal batch embedder interface matching OpenAIEmbedder."""

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Return embedding vectors for a batch of document texts."""
        ...


@dataclass
class IngestReport:
    """Summary of parsing and Postgres upsert."""

    listed_count: int
    parsed_count: int
    review_count: int
    inserted_acts: int
    skipped_unchanged: int
    total_chunks: int
    review_items: list[ParseReviewItem] = field(default_factory=list)


@dataclass
class EmbedReport:
    """Summary of resumable batch embedding."""

    embedded_count: int
    remaining_count: int
    stopped_reason: str = "completed"


def _parse_raw(raw_bytes: bytes, url: str) -> ParsedAct | ParseReviewItem:
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return parse_bdlaws_bytes(raw_bytes, source_url=url)
    try:
        return parse_bdlaws_html(raw_bytes.decode("utf-8"), source_url=url)
    except (UnicodeDecodeError, ParseError) as exc:
        return ParseReviewItem(source_url=url, reason=str(exc))


def ingest_raw_pages_to_postgres(
    pages: Sequence[tuple[str, Path]],
    *,
    database_url: str,
    index_version: str = "bakeoff_openai_3_large_v2_nfc",
    domain: str = "bdlaws.minlaw.gov.bd",
    recrawl_days: int = 7,
) -> IngestReport:
    """Parse raw HTML files and idempotently upsert crawl_pages/acts/sections/chunks."""
    parsed_acts: list[tuple[str, Path, bytes, ParsedAct]] = []
    review_items: list[ParseReviewItem] = []

    for url, raw_path in pages:
        if not raw_path.exists():
            review_items.append(ParseReviewItem(source_url=url, reason="raw_file_missing"))
            continue
        raw_bytes = raw_path.read_bytes()
        res = _parse_raw(raw_bytes, url)
        if isinstance(res, ParseReviewItem):
            review_items.append(res)
        else:
            parsed_acts.append((url, raw_path, raw_bytes, res))

    dedup_inputs = [
        (url, f"{act.title}\n" + "\n".join(sec.body for sec in act.sections))
        for url, _, _, act in parsed_acts
    ]
    dedup_report = detect_near_duplicates(dedup_inputs, max_distance=3)

    now = datetime.now(UTC)
    next_fetch = now + timedelta(days=recrawl_days)
    inserted_acts = 0
    skipped_unchanged = 0
    total_chunks = 0

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            for url, raw_path, raw_bytes, act in parsed_acts:
                content_hash = hashlib.sha256(raw_bytes).hexdigest()
                dedup_entry = dedup_report.entries[url]
                cur.execute(
                    """
                    INSERT INTO crawl_pages (
                        url, domain, status_code, content_hash, simhash,
                        canonical_url, fetched_at, next_fetch_at, raw_path
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (url, content_hash) DO NOTHING
                    RETURNING url
                    """,
                    (
                        url,
                        domain,
                        200,
                        content_hash,
                        dedup_entry.simhash,
                        dedup_entry.canonical_url,
                        now,
                        next_fetch,
                        str(raw_path),
                    ),
                )
                if cur.fetchone() is None:
                    skipped_unchanged += 1
                    continue

                cur.execute(
                    """
                    INSERT INTO acts (
                        source_url, title, act_no, year, enacted_on, kind,
                        language, status, status_evidence, repealed_by, repealed_by_kind, crawled_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        url,
                        act.title,
                        act.act_no,
                        act.year,
                        act.enacted_on,
                        act.kind,
                        act.language,
                        act.status,
                        act.status_evidence,
                        act.repealed_by,
                        act.repealed_by_kind,
                        now,
                    ),
                )
                act_id = int(cur.fetchone()[0])
                inserted_acts += 1

                section_ids: list[int] = []
                for sec in act.sections:
                    cur.execute(
                        """
                        INSERT INTO sections (act_id, number, heading, body, amendment_notes, position)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (act_id, sec.number, sec.heading, sec.body, sec.amendment_notes, sec.position),
                    )
                    section_ids.append(int(cur.fetchone()[0]))

                chunks = chunk_act_sections(act, act_id=act_id, section_ids=section_ids)
                for chunk in chunks:
                    cur.execute(
                        """
                        INSERT INTO chunks (id, section_id, act_id, part_index, text, index_version)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            chunk.id,
                            chunk.section_id,
                            chunk.act_id,
                            chunk.part_index,
                            chunk.text,
                            index_version,
                        ),
                    )
                    total_chunks += 1
        conn.commit()

    return IngestReport(
        listed_count=len(pages),
        parsed_count=len(parsed_acts),
        review_count=len(review_items),
        inserted_acts=inserted_acts,
        skipped_unchanged=skipped_unchanged,
        total_chunks=total_chunks,
        review_items=review_items,
    )


def embed_missing_english_chunks(
    *,
    database_url: str,
    embedder: BatchEmbedderProtocol,
    languages: Sequence[str] = ("en",),
    batch_size: int = 64,
) -> EmbedReport:
    """Resumably embed chunks missing embedding_openai_3_large, committing per batch."""
    embedded = 0
    stopped_reason = "completed"
    lang_list = list(languages)

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.id, c.text
                FROM chunks c
                JOIN acts a ON a.id = c.act_id
                WHERE a.language = ANY(%s)
                  AND c.embedding_openai_3_large IS NULL
                ORDER BY c.id
                """,
                (lang_list,),
            )
            pending: list[tuple[str, str]] = [(str(r[0]), str(r[1])) for r in cur.fetchall()]

            for start in range(0, len(pending), max(1, batch_size)):
                batch = pending[start : start + max(1, batch_size)]
                texts = [t for _, t in batch]
                try:
                    vecs = embedder.embed_documents(texts)
                except Exception as exc:
                    stopped_reason = f"stopped:{type(exc).__name__}"
                    break
                for (cid, _), vec in zip(batch, vecs, strict=True):
                    vec_literal = "[" + ",".join(f"{float(v):.8f}" for v in vec) + "]"
                    cur.execute(
                        "UPDATE chunks SET embedding_openai_3_large = %s::halfvec(3072) WHERE id = %s",
                        (vec_literal, cid),
                    )
                    embedded += 1
                conn.commit()

            cur.execute(
                """
                SELECT count(*)
                FROM chunks c
                JOIN acts a ON a.id = c.act_id
                WHERE a.language = ANY(%s)
                  AND c.embedding_openai_3_large IS NULL
                """,
                (lang_list,),
            )
            remaining = int(cur.fetchone()[0])

    return EmbedReport(
        embedded_count=embedded,
        remaining_count=remaining,
        stopped_reason=stopped_reason,
    )


def build_openai_batch_embedder(settings: Any) -> Any:
    """Construct SpendLedger-guarded OpenAIEmbedder from Settings."""
    from legal.answer.embedders import OpenAIEmbedder
    from legal.core.ledger import ModelPrice, SpendLedger

    prices = (
        {settings.embedding_model: ModelPrice(input_per_1m=settings.openai_embed_price_per_1m)}
        if settings.openai_embed_price_per_1m is not None
        else {}
    )
    ledger = SpendLedger(
        Path(settings.spend_ledger_path),
        prices=prices,
        daily_cap_usd=settings.daily_spend_cap_usd,
        balance_floor_usd=settings.spend_floor_usd,
    )
    ledger.require_price(settings.embedding_model)
    return OpenAIEmbedder(
        api_key=settings.openai_api_key or "",
        base_url=settings.openai_base_url or "https://api.openai.com/v1",
        model=settings.embedding_model,
        ledger=ledger,
    )
